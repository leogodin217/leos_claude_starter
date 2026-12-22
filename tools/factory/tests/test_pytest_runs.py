"""The pytest plugin and its watcher on a fixture repo, and the views over pytest lines.

The plugin runs under a pytest with pytest-xdist: $FACTORY_TEST_PYTHON, or the one uv keeps in its cache
(`uv run --offline --no-project --with pytest --with pytest-xdist`). Without either these tests fail: a skip
would leave the gate proving nothing about the plugin.
"""

from __future__ import annotations

import contextlib
import functools
import io
import json
import os
import re
import subprocess
import sys
import textwrap
import time
import unittest

from factory import cli, pytest_runs, timing
from factory.tests._support import TOOLS, GateProject

PLUGIN_DIR = TOOLS / "factory" / "pytest_plugin"

FILES = {
    "tests/test_ok.py": """
        import time
        import pytest
        def test_slow(): time.sleep(0.25)
        def test_fast(): pass
        def test_skipped(): pytest.skip("no")
        def test_other(): pass
        """,
    "tests/test_bad.py": """
        import pytest
        def test_assert(): assert 1 == 2
        def test_fail(): pytest.fail("no")
        def test_type(): raise TypeError("x")
        @pytest.fixture
        def broken(): raise ValueError("setup")
        def test_setup(broken): pass
        """,
    "tests/test_kill.py": """
        import os, signal, time
        def test_slow(): time.sleep(0.3)
        def test_killed(): os.kill(os.getpid(), signal.SIGKILL)
        """,
    "tests/test_mix.py": """
        import pytest
        @pytest.mark.xfail
        def test_xfailed(): assert 0
        @pytest.mark.xfail
        def test_xpassed(): pass
        def test_said_timeout(): pytest.fail("Timeout waiting for the queue")
        """,
    "tests/test_skipped_module.py": """
        import pytest
        pytest.skip("not here", allow_module_level=True)
        """,
    "tests/test_subtests.py": """
        def test_parts(subtests):
            for i in range(3):
                with subtests.test(i=i):
                    assert i != 1
        """,
    "tests/test_kill_controller.py": """
        import os, signal
        def test_kill_controller(): os.kill(os.getppid(), signal.SIGKILL)
        """,
    "tests/test_inner.py": """
        def test_inner(pytester):
            pytester.makepyfile(test_x="def test_x(): pass")
            pytester.runpytest().assert_outcomes(passed=1)
        """,
}


@functools.cache
def pytest_python() -> str:
    if os.environ.get("FACTORY_TEST_PYTHON"):
        return os.environ["FACTORY_TEST_PYTHON"]
    r = subprocess.run(["uv", "run", "--offline", "--no-project", "--with", "pytest", "--with", "pytest-xdist",
                        "python", "-c", "import sys; print(sys.executable)"],
                       capture_output=True, text=True, timeout=120, cwd=TOOLS)
    if r.returncode != 0:
        raise RuntimeError(f"the plugin's tests need a pytest with pytest-xdist: set FACTORY_TEST_PYTHON, or have uv"
                           f" with both in its cache\n{r.stderr}")
    return r.stdout.strip()


def _summary(out: str) -> str:
    """pytest -q's last line, without the time."""
    return out.strip().splitlines()[-1].rpartition(" in ")[0]


def _timeless(out: str) -> str:
    return re.sub(r"0x[0-9a-f]+", "0x", re.sub(r" in [\d.]+s", " in Ns", out))


class PluginProject(GateProject):
    def setUp(self):
        super().setUp()
        self.repo = self.make_repo(self.root / "repo", {k: textwrap.dedent(v) for k, v in FILES.items()})
        self.git(self.repo, "checkout", "-q", "-b", "feat")

    def plugin_env(self, **env) -> dict:
        # TMPDIR: the watcher sweeps dead runs' folders beside its own; never the machine's /tmp from a test
        return self.env(**{"PYTEST_PLUGINS": "factory_pytest", "PYTHONPATH": str(PLUGIN_DIR),
                           "FACTORY_PYTHON": sys.executable, "FACTORY_SESSION": "s1", "TMPDIR": str(self.root), **env})

    def pytest(self, *args, plugin=True, **env):
        cmd = [pytest_python(), "-m", "pytest", "-p", "no:cacheprovider", *args]
        return subprocess.run(cmd + ([] if plugin else ["-p", "no:factory_pytest"]), cwd=self.repo,
                              env=self.plugin_env(**env), capture_output=True, text=True, timeout=120)

    def same_run(self, *args, **env):
        """Run with the plugin and without it: the exit status and the output (times aside) are the same."""
        a, b = self.pytest(*args, **env), self.pytest(*args, plugin=False, **env)
        self.assertEqual((a.returncode, _timeless(a.stdout), _timeless(a.stderr)),
                         (b.returncode, _timeless(b.stdout), _timeless(b.stderr)))
        return a

    def noted(self) -> list[str]:
        return [e["source"] + ": " + e["message"] for e in json.loads(self.errors.read_text()).values()] \
            if self.errors.exists() else []

    def line(self) -> dict:
        """The one line in the log, once the watcher wrote it (a killed run's: within a second of the death)."""
        deadline = time.time() + 10
        while not self.lines() and time.time() < deadline:
            time.sleep(0.1)
        (line,) = self.lines()
        return line


class PluginTests(PluginProject):
    def test_a_passing_run_writes_one_line_and_changes_nothing(self):
        r = self.same_run("tests/test_ok.py", "-k", "not other")
        line = self.line()
        self.assertEqual(r.returncode, 0)
        self.assertEqual((line["v"], line["kind"], line["source"], line["parent"]), (1, "pytest", "pytest", None))
        self.assertEqual((line["repo"], line["branch"], line["worktree"], line["commit"], line["session"]),
                         ("repo", "feat", str(self.repo), self.git(self.repo, "rev-parse", "HEAD"), "s1"))
        self.assertEqual(line["command"], "pytest -p no:cacheprovider tests/test_ok.py -k 'not other'")
        self.assertEqual({k: line[k] for k in pytest_runs.COUNTS},
                         {"collected": 4, "passed": 2, "failed": 0, "errors": 0, "skipped": 1, "xfailed": 0,
                          "xpassed": 0, "deselected": 1})
        self.assertEqual((line["exit"], line["killed"], line["workers"]), (0, False, None))
        self.assertEqual((line["failures"], line["ends"]), ({"assertion": 0, "error": 0}, {}))
        self.assertGreater(line["wall_s"], 0.25)
        self.assertEqual(line["slowest"][0][0], "tests/test_ok.py::test_slow")
        self.assertGreaterEqual(line["slowest"][0][1], 0.25)
        self.assertEqual(len(line["slowest"]), 3)
        self.assertEqual(self.noted(), [])

    def test_a_failing_run_tells_assertion_failures_from_errors(self):
        r = self.same_run("tests/test_bad.py")
        line = self.line()
        self.assertEqual((r.returncode, line["exit"], line["failed"], line["errors"]), (1, 1, 3, 1))
        self.assertEqual(line["failures"], {"assertion": 2, "error": 2})
        self.assertEqual(line["ends"], {"AssertionError": 1, "Failed": 1, "TypeError": 1, "ValueError": 1})

    def test_under_xdist_the_controller_writes_one_line_with_the_workers_facts(self):
        r = self.same_run("-n", "2", "tests/test_ok.py", "tests/test_bad.py", "-k", "not other")
        line = self.line()
        self.assertEqual((r.returncode, line["workers"]), (1, 2))
        self.assertEqual({k: line[k] for k in ("collected", "deselected", "passed", "failed", "errors", "skipped")},
                         {"collected": 8, "deselected": 1, "passed": 2, "failed": 3, "errors": 1, "skipped": 1})
        self.assertEqual(line["failures"], {"assertion": 2, "error": 2}, "classified on the workers")
        self.assertEqual(line["slowest"][0][0], "tests/test_ok.py::test_slow")
        self.assertGreaterEqual(line["slowest"][0][1], 0.25)
        self.assertEqual(self.noted(), [])

    def test_the_counts_are_pytests_own(self):
        r = self.same_run("-q", "tests/test_mix.py", "tests/test_skipped_module.py", "tests/test_subtests.py")
        self.assertEqual(_summary(r.stdout), "3 failed, 1 skipped, 1 xfailed, 1 xpassed, 2 subtests passed")
        line = self.line()
        self.assertEqual({k: line[k] for k in ("passed", "failed", "skipped", "xfailed", "xpassed", "errors")},
                         {"passed": 0, "failed": 3, "skipped": 1, "xfailed": 1, "xpassed": 1, "errors": 0})
        self.assertEqual(line["ends"]["Failed"], 1, "a test's own 'Timeout ...' is not pytest-timeout's")

    def test_a_slow_watcher_is_left_running_on_its_own(self):
        slow = self.root / "slow-python"
        slow.write_text("#!/bin/sh\nsleep 7\n")
        slow.chmod(0o755)
        # pytest in-process; then any Popen left without a return code, which Python warns about when it is
        # finalized ("subprocess N is still running", an error under -W error), is counted on stderr.
        driver = ("import gc, subprocess, sys, pytest; code = pytest.main(sys.argv[1:]); gc.collect();"
                  " left = [p for p in gc.get_objects() if isinstance(p, subprocess.Popen) and p.returncode is None];"
                  " print('Popen objects left running:', len(left), file=sys.stderr); sys.exit(code)")
        env = self.plugin_env(FACTORY_PYTHON=str(slow))
        runs = []
        for plugin in ([], ["-p", "no:factory_pytest"]):
            t = time.time()
            runs.append(subprocess.run([pytest_python(), "-X", "dev", "-W", "error", "-c", driver, "-p",
                                        "no:cacheprovider", "tests/test_ok.py", *plugin], cwd=self.repo, env=env,
                                       capture_output=True, text=True, timeout=120))
            self.assertLess(time.time() - t, 20, "the plugin waits for the watcher at most FINISH_WAIT_S")
        (a, b) = runs
        self.assertEqual((a.returncode, _timeless(a.stdout), a.stderr), (b.returncode, _timeless(b.stdout), b.stderr))

    def test_a_killed_xdist_controller_leaves_no_workers_folder(self):
        tmp = self.root / "tmp"
        tmp.mkdir()
        r = self.pytest("-n", "1", "tests/test_kill_controller.py", TMPDIR=str(tmp))
        self.assertEqual(r.returncode, -9)
        self.assertTrue(self.line()["killed"])
        self.assertEqual(list(tmp.glob("factory-pytest-*")), [])

    def test_a_killed_xdist_controller_leaves_no_folder_without_a_config_either(self):
        tmp = self.root / "tmp"
        tmp.mkdir()
        r = self.pytest("-n", "1", "tests/test_kill_controller.py", TMPDIR=str(tmp),
                        FACTORY_CONFIG=str(self.root / "missing.toml"))
        self.assertEqual(r.returncode, -9)
        deadline = time.time() + 10
        while list(tmp.glob("factory-pytest-*")) and time.time() < deadline:
            time.sleep(0.1)
        self.assertEqual(list(tmp.glob("factory-pytest-*")), [])

    def test_the_next_run_removes_the_folders_of_runs_killed_with_their_watcher_and_only_those(self):
        tmp = self.root / "tmp"
        tmp.mkdir()
        (self.repo / "tests" / "test_tree_kill.py").write_text(textwrap.dedent("""
            import os, signal
            def test_tree_kill():  # as a tree kill: the controller's other child, the watcher, then the controller
                ppid = os.getppid()
                for c in open(f"/proc/{ppid}/task/{ppid}/children").read().split():
                    if "pytest_runs" in open(f"/proc/{c}/cmdline").read():
                        os.kill(int(c), signal.SIGKILL)
                os.kill(ppid, signal.SIGKILL)
            """))
        r = self.pytest("-n", "1", "tests/test_tree_kill.py", TMPDIR=str(tmp))
        self.assertEqual(r.returncode, -9)
        time.sleep(1.5)
        (left,) = tmp.glob("factory-pytest-*")
        self.assertEqual(self.lines(), [], "the watcher died with the run: no line, and the folder stays")
        ticks = open("/proc/self/stat").read().rpartition(")")[2].split()[19]
        alive = tmp / f"factory-pytest-{os.getpid()}-{ticks}"
        reused = tmp / f"factory-pytest-{os.getpid()}-{int(ticks) + 1}"
        other = tmp / "factory-pytest-notes"
        for d in (alive, reused, other):
            d.mkdir()
        (alive / "1.jsonl").write_text("{}\n")
        self.assertEqual(self.pytest("tests/test_ok.py", TMPDIR=str(tmp)).returncode, 0)
        self.line()
        self.assertEqual(sorted(d.name for d in tmp.glob("factory-pytest-*")), sorted([alive.name, other.name]),
                         f"{left.name} (killed) and {reused.name} (its pid now another process's) are gone")
        self.assertEqual((alive / "1.jsonl").read_text(), "{}\n")

    def test_an_inner_session_in_the_same_process_writes_nothing(self):
        r = self.pytest("-p", "pytester", "tests/test_inner.py")
        line = self.line()
        self.assertEqual((r.returncode, line["passed"], line["command"]),
                         (0, 1, "pytest -p no:cacheprovider -p pytester tests/test_inner.py"))

    def test_a_run_killed_outright_is_written_as_killed(self):
        r = self.pytest("tests/test_kill.py")
        self.assertEqual(r.returncode, -9)
        line = self.line()
        self.assertEqual((line["killed"], line["exit"], line["passed"]), (True, None, None))
        self.assertGreater(line["wall_s"], 0.3)


class GatedTests(PluginProject):
    def test_inside_a_gate_run_the_session_joins_the_gates_line(self):
        r = subprocess.run([str(self.gate), pytest_python(), "-m", "pytest", "-p", "no:cacheprovider",
                            "tests/test_ok.py"], cwd=self.repo, env=self.plugin_env(), capture_output=True,
                           text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        line = self.line()
        self.assertEqual((line["kind"], line["source"]), ("run", "gate"), "no line of the session's own")
        (session,) = line["pytest"]
        self.assertEqual(set(session), set(pytest_runs.SESSION_FIELDS))
        self.assertEqual((session["passed"], session["exit"]), (3, 0))
        tick = 0.011  # the session's start is the process's, to a clock tick
        self.assertTrue(line["start"] - tick <= session["start"] < session["end"] <= line["end"], (line, session))
        self.assertFalse(list(timing.running_dir(self.cfg.timing_log).iterdir()))

    def test_a_gate_without_a_running_record_gets_a_line_naming_it(self):
        self.pytest("tests/test_ok.py", FACTORY_GATE_RUN="abc")
        line = self.line()
        self.assertEqual((line["kind"], line["parent"], line["passed"]), ("pytest", "abc", 3))

    def test_a_gate_line_without_pytest_carries_an_empty_list(self):
        r = subprocess.run([str(self.gate), sys.executable, "-c", "pass"], cwd=self.root, env=self.env(),
                           timeout=60)
        self.assertEqual((r.returncode, self.line()["pytest"]), (0, []))


class FailOpenTests(PluginProject):
    extra_toml = """
        [timing]
        log = "blocker/timing.jsonl"
        """

    def test_an_unwritable_log_leaves_the_run_alone_and_is_noted(self):
        (self.root / "blocker").write_text("a file where the log's folder should be")
        self.same_run("tests/test_bad.py")
        self.same_run("-n", "2", "tests/test_ok.py")
        self.assertTrue(any(n.startswith("pytest timing: ") for n in self.noted()), self.noted())

    def test_no_config_leaves_the_run_alone_and_is_noted(self):
        self.same_run("tests/test_ok.py", FACTORY_CONFIG=str(self.root / "missing.toml"))
        self.assertTrue(any("missing.toml" in n for n in self.noted()), self.noted())


# ---------------------------------------------------------------- the views


def _pytest_line(start, end, branch="b", repo="r", slowest=()):
    return {"kind": "pytest", "repo": repo, "branch": branch, "start": start, "end": end,
            "slowest": [list(s) for s in slowest]}


def _gate_line(start, end, branch="b", repo="r", sessions=()):
    return {"kind": "run", "source": "gate", "repo": repo, "branch": branch, "start": start, "end": end,
            "pytest": [{"start": a, "end": b, "slowest": []} for a, b in sessions]}


class ViewTests(unittest.TestCase):
    LINES = [
        _pytest_line(100, 110), _pytest_line(105, 115),  # overlapping: 15 s, not 20
        {**_pytest_line(200, 230), "dropped": {"name": "m"}},  # a field the kit no longer writes: still read
        _gate_line(300, 340, sessions=[(301, 339)]),  # gated 40 s, of which 38 in pytest
        _gate_line(320, 350),  # overlaps the first gate run: gated 50 s in all
        _pytest_line(100, 200, branch="other"),
        {"kind": "export", "repo": "r", "branch": "b", "start": 0, "end": 1000},
    ]

    def test_branch_time_counts_overlaps_once_and_gated_sessions_as_pytest(self):
        rows = {r["branch"]: r for r in pytest_runs.branch_rows(self.LINES)}
        b = rows["b"]
        self.assertEqual((b["sessions"], b["pytest_s"]), (4, 15 + 30 + 38))
        self.assertEqual((b["gated_runs"], b["gated_s"], b["either_s"]), (2, 50, 15 + 30 + 50))
        self.assertEqual((b["first"], b["last"]), (100, 350))
        self.assertEqual(rows["other"]["pytest_s"], 100)
        self.assertEqual([r["branch"] for r in pytest_runs.branch_rows(self.LINES, repo="nope")], [])

    def test_slowest_over_the_repos_recent_sessions(self):
        lines = [_pytest_line(i, i + 1, slowest=[("t::a", float(i)), ("t::b", 2.5)]) for i in range(1, 6)]
        lines.append(_pytest_line(0, 1, repo="x", slowest=[("t::z", 99.0)]))
        rows, n = pytest_runs.slowest_rows(lines, "r", window=3)
        self.assertEqual(n, 3)
        self.assertEqual([(r["test"], r["sessions"], r["median_s"], r["max_s"], r["last_s"]) for r in rows],
                         [("t::a", 3, 4.0, 5.0, 5.0), ("t::b", 3, 2.5, 2.5, 2.5)])

    def test_the_series_report_leaves_pytest_lines_out(self):
        lines = [_pytest_line(1, 2), {"kind": "run", "repo": "r", "series": "s", "start": 1, "end": 2,
                                      "wall_s": 1, "exit": 0}]
        self.assertEqual([r["series"] for r in timing.report_rows(lines, 10, 20.0)], ["s"])


class CommandTests(PluginProject):
    def factory(self, *args) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["--config", str(self.cfg_path), "timings", *args]), 0)
        return out.getvalue()

    def test_timings_pytest_and_slowest_read_the_plugins_lines(self):
        self.pytest("tests/test_ok.py")
        (row,) = json.loads(self.factory("--pytest", "--json"))
        self.assertEqual((row["repo"], row["branch"], row["sessions"], row["gated_runs"]), ("repo", "feat", 1, 0))
        self.assertIn("feat", self.factory("--pytest"))
        rows = json.loads(self.factory("--slowest", "repo", "--json"))
        self.assertEqual(rows[0]["test"], "tests/test_ok.py::test_slow")
        self.assertIn("tests/test_ok.py::test_slow", self.factory("--slowest", "repo"))
        self.assertIn("no pytest sessions of nope", self.factory("--slowest", "nope"))


if __name__ == "__main__":
    unittest.main()
