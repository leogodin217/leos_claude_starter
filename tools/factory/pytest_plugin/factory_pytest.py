"""Factory kit pytest plugin: every pytest session appends one line to the factory timing log.

Load it with `PYTEST_PLUGINS=factory_pytest` and this folder on `PYTHONPATH` (the folder holds only this
module, so it adds nothing else to the path). Turn it off for one run with `-p no:factory_pytest`.

The plugin starts a watcher at session start (the kit's `factory.pytest_runs.watch`, run by `$FACTORY_PYTHON`,
default /usr/bin/python3, in a session of its own). The watcher resolves the log, the repo and the session
while the tests run; at session end the plugin hands it the counts, the failures' exceptions and the slowest
tests, and waits at most FINISH_WAIT_S for it to write. A run killed outright (a signal, a timeout, a memory
watchdog) never reaches session end: the watcher sees the pid go and writes the line as killed.

Under pytest-xdist only the controller records; workers classify their own failures (the exception exists
only there) into files in a folder the controller names in `workerinput`, so a crashed worker's failures are
still read. An inner session in the same process (pytester's inline runs) records nothing.

Fail open: every hook swallows its errors and hands them to the watcher, which notes them as the kit notes
its other errors (`factory check`). Nothing is printed and the exit status is never touched.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parents[2]  # tools/, which holds the factory package
WATCH = ("import sys; sys.path.insert(0, sys.argv[1]); from factory.pytest_runs import watch;"
         " sys.exit(watch())")
FINISH_WAIT_S = 5.0
SLOWEST = 20
MAX_ENDS = 50  # distinct exception names kept; the rest count as "other"
DIR_KEY = "factory_pytest_dir"
TIMEOUT = re.compile(r"Timeout \(?>[\d.]+s")  # pytest-timeout's pytest.fail: "Timeout (>300.0s) from pytest-timeout."

_active = None  # the recorder of this process's outer session


def _process_start() -> tuple[float, str | None]:
    """This process's start (epoch seconds, to a clock tick, 10 ms) and its start-time field, which tells a live
    process from a reused pid. The age comes from boot-time clocks only, so a wall clock set since the boot
    does not move it. Falls back to now."""
    try:
        ticks = Path("/proc/self/stat").read_text().rpartition(")")[2].split()[19]
        age = time.clock_gettime(time.CLOCK_BOOTTIME) - int(ticks) / os.sysconf("SC_CLK_TCK")
        return time.time() - age, ticks
    except (OSError, ValueError, IndexError, AttributeError):
        return time.time(), None


def _classify(call, report) -> tuple[str, bool]:
    """What a failed phase ended in, and whether that is a check that caught something: an assert, or pytest's
    Failed (pytest.fail, pytest.raises that saw nothing). pytest-timeout's Failed is a timeout, not a check."""
    exc = call.excinfo
    if exc is None:
        return "XPASS(strict)", True
    if exc.errisinstance(pytest.fail.Exception):
        if TIMEOUT.match(str(exc.value)):
            return "Timeout", False
        return "Failed", True
    return exc.typename, exc.errisinstance(AssertionError)


class _Recorder:
    """One process's part. `worker_dir` set: an xdist worker, which writes its own facts there; otherwise the
    controller (or a run without xdist), which keeps them and runs the watcher."""

    def __init__(self, config, worker_dir: str | None):
        self.config = config
        self.worker_dir = worker_dir
        self.start, self.pid_start = _process_start()
        self.errors: list[str] = []
        self.ends: dict[tuple, tuple[str, bool]] = {}  # (nodeid, when) -> (exception, by assertion)
        self.collected = self.deselected = None
        # The folder xdist workers write to, named by this process so the watcher can remove it after a kill.
        self.dir = os.path.join(tempfile.gettempdir(), f"factory-pytest-{os.getpid()}-{self.pid_start}")
        self.dir_made = False
        self.workers: int | None = None
        self.crashed: set[str] = set()
        self.counts = dict.fromkeys(("passed", "failed", "errors", "skipped", "xfailed", "xpassed"), 0)
        self.failed: list[tuple] = []
        self.durations: dict[str, float] = {}
        self.watcher: subprocess.Popen | None = None
        self.sent = False

    def safe(self, fn, *args):
        try:
            fn(*args)
        except Exception as exc:
            error = f"{fn.__name__}: {type(exc).__name__}: {exc}"[:300]
            if not self.worker_dir:
                self.errors.append(error)
                return
            try:
                self._worker_write({"error": error})
            except Exception:
                pass

    # ---------------------------------------------------------------- every process that runs tests

    def _worker_write(self, fact: dict) -> None:
        with open(os.path.join(self.worker_dir, f"{os.getpid()}.jsonl"), "a") as f:
            f.write(json.dumps(fact) + "\n")

    def _ended(self, item, call, report) -> None:
        end, by_assertion = _classify(call, report)
        if self.worker_dir:
            self._worker_write({"key": [report.nodeid, report.when], "end": end, "assertion": by_assertion})
        else:
            self.ends[(report.nodeid, report.when)] = (end, by_assertion)

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_makereport(self, item, call):
        outcome = yield
        try:
            report = outcome.get_result()
        except BaseException:
            return
        if report.failed:
            self.safe(self._ended, item, call, report)

    def pytest_deselected(self, items):
        self.deselected = (self.deselected or 0) + len(items)

    def _collection_finish(self, session) -> None:
        self.collected = len(session.items) + (self.deselected or 0)
        if self.worker_dir:
            self._worker_write({"collected": self.collected, "deselected": self.deselected or 0})

    def pytest_collection_finish(self, session):
        self.safe(self._collection_finish, session)

    # ---------------------------------------------------------------- the controller

    def _sessionstart(self, session) -> None:
        exe = os.environ.get("FACTORY_PYTHON") or "/usr/bin/python3"
        if not os.access(exe, os.X_OK):
            exe = sys.executable
        self.watcher = subprocess.Popen(
            [exe, "-I", "-c", WATCH, str(KIT)], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
        self._send({"pid": os.getpid(), "pid_start": self.pid_start, "start": self.start,
                    "cwd": os.getcwd(), "xdist_dir": self.dir,
                    "command": shlex.join(["pytest", *self.config.invocation_params.args])})

    def _send(self, msg: dict) -> None:
        try:
            self.watcher.stdin.write((json.dumps(msg) + "\n").encode())
            self.watcher.stdin.flush()
        except (BrokenPipeError, OSError):
            pass  # the watcher is gone; it noted why

    def pytest_sessionstart(self, session):
        if not self.worker_dir:
            self.safe(self._sessionstart, session)

    def _configure_node(self, node) -> None:
        if not self.dir_made:
            os.mkdir(self.dir, 0o700)
            self.dir_made = True
        node.workerinput[DIR_KEY] = self.dir
        n = self.config.getoption("numprocesses", None)  # an int by now, -n auto resolved
        self.workers = n if isinstance(n, int) else None

    @pytest.hookimpl(optionalhook=True)
    def pytest_configure_node(self, node):
        self.safe(self._configure_node, node)

    @pytest.hookimpl(optionalhook=True)
    def pytest_handlecrashitem(self, crashitem, report, sched):
        self.crashed.add(crashitem)

    def _collectreport(self, report) -> None:
        if report.skipped:  # a module that skips itself: pytest's summary counts it as skipped
            self.counts["skipped"] += 1
        elif report.failed:
            self.counts["errors"] += 1
            self.failed.append((report.nodeid, "collect"))
            self.ends[(report.nodeid, "collect")] = ("collection error", False)

    def pytest_collectreport(self, report):
        if not self.worker_dir:
            self.safe(self._collectreport, report)

    def _logreport(self, r) -> None:
        subtest = type(r).__name__ == "SubtestReport"  # pytest 9: within its test's call, which is timed
        if not subtest:
            self.durations[r.nodeid] = self.durations.get(r.nodeid, 0.0) + (r.duration or 0.0)
        if subtest and not r.failed:
            return  # pytest's summary counts passed subtests apart; a failed one is a failed test
        xfail = hasattr(r, "wasxfail")
        if r.when not in ("setup", "teardown"):  # "call", or "???" for a test whose xdist worker crashed
            key = ("xfailed" if r.skipped else "xpassed") if xfail and not r.failed else r.outcome
        elif r.failed:
            key = "errors"
        elif r.skipped:
            key = "xfailed" if xfail else "skipped"
        else:
            return
        if key not in self.counts:
            return  # another plugin's outcome (pytest-rerunfailures' "rerun"): not in pytest's own counts
        self.counts[key] += 1
        if r.failed:
            self.failed.append((r.nodeid, r.when))

    def pytest_runtest_logreport(self, report):
        if not self.worker_dir:
            self.safe(self._logreport, report)

    def _read_workers(self) -> None:
        for f in sorted(Path(self.dir).glob("*.jsonl")):
            for line in f.read_text().splitlines():
                try:
                    fact = json.loads(line)
                except ValueError:
                    continue  # a worker killed mid-write
                if "key" in fact:
                    self.ends[tuple(fact["key"])] = (fact["end"], fact["assertion"])
                elif "error" in fact:
                    self.errors.append(f"worker {f.stem}: {fact['error']}")
                else:  # every worker collects the whole suite
                    self.collected = max(self.collected or 0, fact["collected"])
                    self.deselected = max(self.deselected or 0, fact["deselected"])

    def _results(self, exitstatus) -> dict:
        if self.dir_made:
            self.safe(self._read_workers)
        failures = {"assertion": 0, "error": 0}
        ends: dict[str, int] = {}
        for nodeid, when in self.failed:
            end, by_assertion = self.ends.get((nodeid, when)) or (
                ("worker crashed", False) if nodeid in self.crashed else ("unknown", False))
            failures["assertion" if by_assertion else "error"] += 1
            if end not in ends and len(ends) >= MAX_ENDS:
                end = "other"
            ends[end] = ends.get(end, 0) + 1
        slowest = sorted(self.durations.items(), key=lambda kv: -kv[1])[:SLOWEST]
        return {"exit": None if exitstatus is None else int(exitstatus), "end": time.time(),
                "workers": self.workers, "collected": self.collected,
                "deselected": self.deselected or 0, **self.counts, "failures": failures, "ends": ends,
                "slowest": [[nodeid, round(s, 3)] for nodeid, s in slowest]}

    def finish(self, exitstatus) -> None:
        """Hand the results to the watcher (once) and give it FINISH_WAIT_S to write them."""
        if self.watcher is None or self.sent:
            return
        self.sent = True
        results = {}
        try:
            results = self._results(exitstatus)
        except Exception as exc:
            self.errors.append(f"results: {type(exc).__name__}: {exc}"[:300])
        self._send({**results, "plugin_errors": self.errors})
        try:
            self.watcher.stdin.close()
        except OSError:
            pass
        try:
            self.watcher.wait(FINISH_WAIT_S)
        except BaseException:  # too slow, or Ctrl-C while waiting: stop waiting, exit as without the plugin
            self.watcher.returncode = 0  # it goes on on its own: no "still running" ResourceWarning at exit

    @pytest.hookimpl(hookwrapper=True, tryfirst=True)
    def pytest_sessionfinish(self, session, exitstatus):
        yield  # every other plugin's sessionfinish first: they may still change the exit status
        if not self.worker_dir:
            self.safe(self.finish, session.exitstatus)

    def cleanup(self) -> None:
        if not self.worker_dir:
            self.finish(None)  # a session that never finished (a usage error after start)
            if self.dir_made:
                shutil.rmtree(self.dir, ignore_errors=True)


def pytest_configure(config):
    global _active
    try:
        if _active is not None:
            return
        workerinput = getattr(config, "workerinput", None)
        worker_dir = workerinput.get(DIR_KEY) if workerinput is not None else None
        if workerinput is not None and not worker_dir:
            return  # a worker of a controller without this plugin
        _active = _Recorder(config, worker_dir)
        config.pluginmanager.register(_active, "factory_pytest_recorder")
    except Exception:
        _active = None


def pytest_unconfigure(config):
    global _active
    if _active is None or _active.config is not config:
        return
    try:
        _active.cleanup()
    except Exception:
        pass
    _active = None
