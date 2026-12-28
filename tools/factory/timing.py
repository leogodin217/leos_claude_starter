"""The timing log: one JSON line per long run through the machine gate, and the report over it.

The gate (tools/factory/gate, installed by copy where sessions call it) runs every command through
`gate_main`, which runs the command as its child, samples the RSS of the child's whole process tree,
and appends one line to the log when the command ends. A command killed for memory is a crash, not a
failure: it is run once more, and the crash and the re-run are two lines (`_crash`). A run whose wrapper is itself killed still
lands in the log: the wrapper keeps `<log>.running/<id>.json` fresh while it runs, and any reader
folds an entry whose wrapper is gone into the log as `killed`.

The command runs with FACTORY_GATE_RUN=<id>. A pytest session inside it (the kit's pytest plugin) writes no
line of its own: it leaves its record in `<log>.running/<id>.pytest/`, and the run's line carries them all
as `pytest` (`take_pytest`).

Line schema, version 1 (`kind` and `parent` leave room for other kinds of line):
  kind "run":    one gate run (fields in `_start_record`, `pytest` the sessions inside it)
  kind "export": one export a nightly check measured (world, config, wall_s, max_proc_rss_kb, thp, parent)
  kind "pytest": one pytest session outside any gate run (factory/pytest_runs.py; `parent` a gate run's id
                 when the gate's line was already written)
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import select
import shlex
import signal
import statistics
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from . import config as _config
from . import state

THP_PATH = Path("/sys/kernel/mm/transparent_hugepage/enabled")
_PAGE_KB = os.sysconf("SC_PAGE_SIZE") // 1024
SAMPLE_S = 1.0
REFRESH_S = 10.0
TEE_DRAIN_S = 5.0  # after the command ended: what is left in the pipe, or a process left behind that still writes


def thp() -> str | None:
    """The bracketed transparent-huge-pages setting ("always", "madvise" or "never")."""
    try:
        m = re.search(r"\[(\w+)\]", THP_PATH.read_text())
    except OSError:
        return None
    return m.group(1) if m else None


# ---------------------------------------------------------------- the log


def running_dir(log: Path) -> Path:
    return log.parent / f"{log.name}.running"


class _Locked:
    """flock on the log's lock file, so appends and folds never interleave."""

    def __init__(self, log: Path):
        log.parent.mkdir(parents=True, exist_ok=True)
        self.fd = os.open(log.parent / f".{log.name}.lock", os.O_CREAT | os.O_RDWR, 0o644)

    def __enter__(self):
        fcntl.flock(self.fd, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        fcntl.flock(self.fd, fcntl.LOCK_UN)
        os.close(self.fd)


def _append_unlocked(log: Path, records: list[dict]) -> None:
    data = "".join(json.dumps(r, sort_keys=True) + "\n" for r in records).encode()
    fd = os.open(log, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o644)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)


def append(log: Path, records: list[dict]) -> None:
    if records:
        with _Locked(log):
            _append_unlocked(log, records)


def pytest_dir(log: Path, run_id: str) -> Path:
    """Where the pytest sessions of gate run `run_id` leave their records until the run's line is written."""
    return running_dir(log) / f"{run_id}.pytest"


def take_pytest(log: Path, run_id: str) -> list[dict]:
    """The pytest sessions' records of gate run `run_id`, oldest first, removed. Hold the log's lock."""
    d = pytest_dir(log, run_id)
    out = []
    for f in sorted(d.glob("*.json")):
        if (rec := state.read_json(f)) is not None:
            out.append(rec)
        f.unlink()
    if d.is_dir():
        d.rmdir()
    return sorted(out, key=lambda r: r.get("start") or 0)


def fold_orphans(log: Path) -> int:
    """Move every running entry whose wrapper is gone into the log as killed. Returns how many."""
    rdir = running_dir(log)
    if not rdir.is_dir():
        return 0
    folded = 0
    for f in sorted(rdir.glob("*.json")):
        rec = state.read_json(f)
        if rec is not None and state.pid_alive(rec.get("pid"), rec.get("pid_start")):
            continue
        with _Locked(log):
            try:
                rec = json.loads(f.read_text())
            except FileNotFoundError:
                continue  # finished or folded meanwhile
            except ValueError:
                f.unlink(missing_ok=True)
                continue
            if state.pid_alive(rec.get("pid"), rec.get("pid_start")):
                continue
            rec.update(end=rec.get("last_seen"), exit=None, killed=True, pytest=take_pytest(log, rec["id"]))
            rec["wall_s"] = round(rec["end"] - rec["start"], 3) if rec.get("end") and rec.get("start") else None
            for k in ("pid", "pid_start", "last_seen"):
                rec.pop(k, None)
            _append_unlocked(log, [rec])
            f.unlink()
            folded += 1
    return folded


def read(log: Path, fold: bool = True) -> list[dict]:
    """Every line of the log (after folding orphans, unless `fold` is False: a reader that writes nothing),
    oldest first; unreadable lines skipped."""
    if fold:
        fold_orphans(log)
    out = []
    try:
        text = log.read_text()
    except OSError:
        return out
    for line in text.splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


# ---------------------------------------------------------------- repo identity


def repo_info(cwd: Path, cmd: list[str], cfg: _config.Config | None) -> dict:
    """repo (main checkout's name, or its nightly repo name), worktree, commit, branch."""
    where = cwd
    if cmd and Path(cmd[0]).name == "make":
        for prev, arg in zip(cmd, cmd[1:]):
            if prev == "-C":
                where = (cwd / arg).resolve()
    try:
        out = subprocess.run(
            ["git", "-C", str(where), "rev-parse", "--path-format=absolute", "--git-common-dir",
             "--show-toplevel", "HEAD", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {"repo": None, "worktree": None, "commit": None, "branch": None}
    lines = out.stdout.split()
    if out.returncode != 0 or len(lines) < 4:
        return {"repo": None, "worktree": None, "commit": None, "branch": None}
    common, top, commit, branch = lines[:4]
    common_p = Path(common)
    main = common_p.parent if common_p.name == ".git" else common_p
    name = main.name
    if cfg and cfg.nightly:
        for r in cfg.nightly.repos:
            if r.path and r.path.resolve() == main.resolve():
                name = r.name
    return {"repo": name, "worktree": top, "commit": commit, "branch": None if branch == "HEAD" else branch}


def _session_name() -> str | None:
    if os.environ.get("FACTORY_SESSION"):
        return os.environ["FACTORY_SESSION"]
    return state._tmux_session_name()


# ---------------------------------------------------------------- process tree


def tree_rss_kb(root: int) -> int:
    """Summed RSS of `root` and every descendant (kB). Shared pages count once per process."""
    children = state._children_map()
    total, todo, seen = 0, [root], set()
    while todo:
        pid = todo.pop()
        if pid in seen:
            continue
        seen.add(pid)
        try:
            total += int(Path(f"/proc/{pid}/statm").read_text().split()[1]) * _PAGE_KB
        except (OSError, IndexError, ValueError):
            pass
        todo.extend(children.get(pid, []))
    return total


class _Sampler(threading.Thread):
    def __init__(self, pid: int, on_refresh):
        super().__init__(daemon=True)
        self.pid, self.on_refresh = pid, on_refresh
        self.peak = 0
        self.done = threading.Event()

    def run(self):
        last_refresh = time.time()
        wait = 0.2
        while not self.done.wait(wait):
            wait = SAMPLE_S
            try:
                self.peak = max(self.peak, tree_rss_kb(self.pid))
            except Exception:
                pass
            if time.time() - last_refresh >= REFRESH_S:
                last_refresh = time.time()
                self.on_refresh(self.peak)


# ---------------------------------------------------------------- a crash or a failure

KERNEL_LOG = Path(os.environ.get("FACTORY_KMSG", "/dev/kmsg"))
RERUN_NOTE = "gate: running the command once more"
_OOM_KILL = re.compile(r"Killed process \d+ \((.*?)\).*?anon-rss:(\d+)kB.*?oom_score_adj:(-?\d+)")
_ANSI = re.compile(rb"\x1b\[[0-9;]*m")
_PYTEST_END = re.compile(rb"^(?:=+ )?((?:\d+ [a-z]+(?:, )?)+) in \d[\d.]*s\b")
_FAILED = re.compile(rb"(\d+) (?:failed|errors?)\b")
_WORKER_CRASH = re.compile(rb"^worker '\w+' crashed while running ")


class _KernelLog:
    """The kernel log from now on. An OOM kill is this run's when it names this run's oom_score_adj:
    the gate gives each slot its own value and every process of the run inherits it. The pid cannot
    tell: on WSL2 the kernel logs the pid of an outer namespace."""

    def __init__(self):
        self.adj = int(Path("/proc/self/oom_score_adj").read_text())
        self.fd = os.open(KERNEL_LOG, os.O_RDONLY | os.O_NONBLOCK)
        os.lseek(self.fd, 0, os.SEEK_END)

    def oom_kill(self) -> str | None:
        """The run's first OOM kill since the start, described; None without one. Closes the log."""
        data = b""
        while True:
            try:
                chunk = os.read(self.fd, 8192)  # /dev/kmsg returns one record per read
            except BrokenPipeError:
                continue  # records were overwritten before they were read; go on with the oldest left
            except BlockingIOError:
                break
            if not chunk:
                break
            data += chunk
        os.close(self.fd)
        for comm, rss, adj in _OOM_KILL.findall(data.decode(errors="replace")):
            if self.adj != 0 and int(adj) == self.adj:  # 0 is every ungated process's value
                return f"the kernel's OOM killer killed {comm} at {int(rss) / 1048576:.1f} GiB"
        return None


class _Tee(threading.Thread):
    """Passes the command's stdout on unchanged and counts pytest's failed tests and crashed workers."""

    def __init__(self, pipe):
        super().__init__(daemon=True)
        self.pipe, self.fd = pipe, pipe.fileno()
        self.failed = self.crashed = 0
        self.ended = threading.Event()

    def run(self):
        rest = b""
        while True:
            if not select.select([self.fd], [], [], 0.5)[0]:
                if self.ended.is_set():
                    break  # the command is gone; a process it left behind still holds the pipe
                continue
            chunk = os.read(self.fd, 65536)
            if not chunk:
                break
            try:
                view = memoryview(chunk)
                while view:
                    view = view[os.write(1, view):]
            except OSError:
                break  # our reader is gone: closing the pipe tells the command, as without the tee
            *lines, rest = (rest + chunk).split(b"\n")
            rest = rest[-4096:]
            for line in lines:
                self._count(line)
        self._count(rest)
        self.pipe.close()

    def _count(self, line: bytes) -> None:
        line = _ANSI.sub(b"", line)
        if m := _PYTEST_END.match(line):
            self.failed += sum(int(n) for n in _FAILED.findall(m[1]))
        elif _WORKER_CRASH.match(line):
            self.crashed += 1


def _crash(cmd: list[str], code: int, kernel: _KernelLog | None, tee: _Tee | None) -> str | None:
    """Why this ending is a crash (killed for memory), or None.

    The kernel's own record decides: make turns a killed pytest into exit 2, and pytest turns a killed
    xdist worker into a failed test and exit 1. Exit 137 alone also counts, except from `timeout`,
    whose -k gives the same code. A run in which any test really failed is a failure, whatever else
    was killed: pytest counts each crashed worker's test as failed, so only the surplus is real."""
    oom = kernel.oom_kill() if kernel else None
    if code in (0, 128 + signal.SIGHUP, 128 + signal.SIGINT, 128 + signal.SIGTERM):
        return None
    if tee and tee.failed > tee.crashed:
        return None
    if oom:
        return oom
    return "exit 137" if code == 137 and Path(cmd[0]).name != "timeout" else None


def last_attempt(output: str) -> str:
    """A gate run's captured output without the attempt that crashed, if it was run once more."""
    return output.rpartition(RERUN_NOTE)[2]


# ---------------------------------------------------------------- the wrapper


def _start_record(mode: str, queued: float | None, cmd: list[str], run_id: str,
                  rerun_of: str | None) -> tuple[dict, Path]:
    cfg = _config.load()
    log = cfg.timing_log
    fold_orphans(log)
    now = time.time()
    rec = {
        "v": 1, "kind": "run", "id": run_id, "rerun_of": rerun_of,
        "source": "gate", "series": os.environ.get("GATE_SERIES") or shlex.join(cmd),
        "command": shlex.join(cmd), "cwd": os.getcwd(), "mode": mode, "session": _session_name(),
        "queued": queued, "start": now, "wait_s": round(now - queued, 3) if queued else None,
        "auto_workers": os.environ.get("PYTEST_XDIST_AUTO_NUM_WORKERS"),  # 6 when the gate is quiet
        "thp": thp(), "parent": None,
        **repo_info(Path.cwd(), cmd, cfg),
    }
    return rec, log


def _write_running(log: Path, rec: dict, peak: int) -> None:
    st = state._stat(os.getpid())
    state.write_json(running_dir(log) / f"{rec['id']}.json",
                     {**rec, "pid": os.getpid(), "pid_start": st[20] if st else None,
                      "last_seen": time.time(), "peak_rss_kb": peak})


def _split(argv: list[str]) -> tuple[str, float | None, list[str]]:
    mode, queued = "slot", None
    if "--" in argv:
        i = argv.index("--")
        opts, cmd = argv[:i], argv[i + 1:]
    else:
        opts, cmd = [], argv
    for k, v in zip(opts, opts[1:]):
        if k == "--mode":
            mode = v
        elif k == "--queued":
            try:
                queued = float(v)
            except ValueError:
                pass
    return mode, queued, cmd


class _Control:
    """The signals of one gate run. A run that was told to stop is never run again."""

    def __init__(self):
        self.proc: subprocess.Popen | None = None
        self.signalled = False
        self.parent = os.getppid()
        # The terminal sends SIGINT/SIGQUIT to the whole foreground group, the command included:
        # the wrapper only outlives it to log. Handlers (not SIG_IGN) are reset by exec in the child.
        for sig in (signal.SIGINT, signal.SIGQUIT):
            signal.signal(sig, self._note)
        for sig in (signal.SIGTERM, signal.SIGHUP):
            signal.signal(sig, self._forward)

    def _note(self, *_):
        self.signalled = True

    def _forward(self, sig, _frame):
        self.signalled = True
        if self.proc:
            try:
                self.proc.send_signal(sig)
            except OSError:
                pass

    def stopped(self) -> bool:
        """Signalled, or the gate that started us is gone: nobody waits for the result."""
        return self.signalled or os.getppid() != self.parent


def _tee_target() -> dict:
    """Popen's streams for a counted stdout; none (inherit) on a terminal, which the command may ask about."""
    try:
        out = os.fstat(1)
        if os.isatty(1):
            return {}
    except OSError:
        return {}
    try:
        err = os.fstat(2)
        same = (out.st_dev, out.st_ino) == (err.st_dev, err.st_ino)
    except OSError:
        same = False
    # With 2>&1 both go through the one pipe, so their lines keep their order.
    return {"stdout": subprocess.PIPE, "stderr": subprocess.STDOUT if same else None}


def gate_main(argv: list[str]) -> int:
    """`gate_main(["--mode", m, "--queued", t, "--", *cmd])`: run cmd, log it, return its exit code.
    A command killed for memory is run once more; the second ending stands, whatever it is."""
    mode, queued, cmd = _split(argv)
    if not cmd:
        return 0
    run_id = os.environ.get("FACTORY_TIMING_ID") or uuid.uuid4().hex[:16]
    ctl = _Control()
    code, crash = _attempt(cmd, mode, queued, ctl, run_id)
    if crash:
        print(f"gate: killed for memory ({crash}): a crash, not a failure\n{RERUN_NOTE}", file=sys.stderr, flush=True)
        # The re-run keeps the run's id: it is the run of record for whoever looks the id up.
        code, crash = _attempt(cmd, mode, None, ctl, run_id, rerun_of=f"{run_id}-crash")
        if crash:
            print(f"gate: killed for memory again ({crash}); not run a third time", file=sys.stderr)
    return code


def _attempt(cmd: list[str], mode: str, queued: float | None, ctl: _Control, run_id: str,
             rerun_of: str | None = None) -> tuple[int, str | None]:
    """Run cmd once and log it: its exit code, and why it crashed (None when it was told to stop)."""
    rec = log = kernel = None
    try:
        rec, log = _start_record(mode, queued, cmd, run_id, rerun_of)
        _write_running(log, rec, 0)
    except Exception as exc:  # timing never stops a run; it leaves a trace for `factory check`
        state.record_error("gate timing", f"{type(exc).__name__}: {exc}")
        rec = None
    try:
        kernel = _KernelLog()
    except (OSError, ValueError) as exc:
        state.record_error("gate kernel log", f"only exit 137 counts as a crash: {type(exc).__name__}: {exc}")

    try:
        proc = subprocess.Popen(cmd, close_fds=False, env={**os.environ, "FACTORY_GATE_RUN": run_id},
                                **_tee_target())  # the gate's lock fds stay inherited
    except OSError as exc:
        print(f"gate: {cmd[0]}: {exc.strerror}", file=sys.stderr)
        code = 127 if isinstance(exc, FileNotFoundError) else 126
        _finish(rec, log, code, 0, 0)
        return code, None
    ctl.proc = proc
    if ctl.signalled:  # the signal came before there was a command to forward it to
        proc.send_signal(signal.SIGTERM)

    tee = sampler = None
    if proc.stdout is not None:
        tee = _Tee(proc.stdout)
        tee.start()
    if rec is not None:
        sampler = _Sampler(proc.pid, lambda peak: _safe(_write_running, log, rec, peak))
        sampler.start()
    _, status, usage = os.wait4(proc.pid, 0)
    proc.returncode = status  # Popen must not wait again
    code = os.waitstatus_to_exitcode(status)
    sig = -code if code < 0 else None
    code = 128 + sig if sig else code
    if tee is not None:
        tee.ended.set()
        tee.join(TEE_DRAIN_S)
    peak = 0
    if sampler is not None:
        sampler.done.set()
        sampler.join(timeout=5)
        peak = sampler.peak
    crash = _crash(cmd, code, kernel, tee)
    if ctl.stopped():
        crash = None
    _finish(rec, log, code, peak, usage.ru_maxrss, sig, crash,
            f"{run_id}-crash" if crash and rerun_of is None else run_id)
    return code, crash


def _safe(fn, *args):
    try:
        fn(*args)
    except Exception as exc:
        state.record_error("gate timing", f"{type(exc).__name__}: {exc}")


def _finish(rec, log, code, peak, max_proc, sig=None, crash=None, line_id=None) -> None:
    if rec is None:
        return

    def done():
        end = time.time()
        line = {**rec, "id": line_id or rec["id"], "end": end, "wall_s": round(end - rec["start"], 3),
                "exit": code, "signal": sig, "killed": False, "crash": crash,
                "peak_rss_kb": max(peak, max_proc), "max_proc_rss_kb": max_proc}
        with _Locked(log):
            line["pytest"] = take_pytest(log, rec["id"])
            _append_unlocked(log, [line])
            (running_dir(log) / f"{rec['id']}.json").unlink(missing_ok=True)

    _safe(done)


# ---------------------------------------------------------------- the report


def peak_of(rec: dict) -> int | None:
    return rec.get("peak_rss_kb") or rec.get("max_proc_rss_kb")


def ok(rec: dict) -> bool:
    return rec.get("exit") == 0 and not rec.get("killed")


def series_mode(r: dict) -> str | None:
    """The mode that is part of a line's series: a gate run named by its own command is one series per mode
    (slot, parallel, exclusive), so a target that gains workers starts a new series. A run named by
    $GATE_SERIES (its series is not its command) and every other kind of line has none: the name alone."""
    return r.get("mode") if r.get("kind") == "run" and r.get("series") == r.get("command") else None


def series(lines: list[dict], kind: str | None = None, repo: str | None = None) -> dict[tuple, list[dict]]:
    """(kind, repo, series, mode) -> its lines, oldest first; mode as `series_mode`. pytest lines have no series
    (`pytest_runs` reports them). A run on another machine (`host`, remote.py) is a series of its own: times of two machines are
    never compared."""
    out: dict[tuple, list[dict]] = {}
    for r in sorted(lines, key=lambda r: r.get("start") or r.get("end") or 0):
        if r.get("kind") == "pytest" or kind and r.get("kind") != kind or repo and r.get("repo") != repo:
            continue
        name = f"{r.get('series')} @{r['host']}" if r.get("host") else r.get("series")
        out.setdefault((r.get("kind"), r.get("repo"), name, series_mode(r)), []).append(r)
    return out


def median(values: list[float]) -> float | None:
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


def change_pct(value: float | None, ref: float | None) -> float | None:
    if value is None or not ref:
        return None
    return (value - ref) / ref * 100


def report_rows(lines: list[dict], window: int, drift_pct: float, kind: str | None = None,
                repo: str | None = None) -> list[dict]:
    rows = []
    for (k, rp, name, mode), recs in series(lines, kind, repo).items():
        last = recs[-1]
        before = [r for r in recs[:-1] if ok(r)][-window:]
        mw = median([r.get("wall_s") for r in before])
        mp = median([peak_of(r) for r in before])
        dw, dp = change_pct(last.get("wall_s"), mw), change_pct(peak_of(last), mp)
        rows.append({
            "kind": k, "repo": rp, "series": name, "mode": mode, "runs": len(recs), "points": len(before),
            "last_exit": "killed" if last.get("killed") else last.get("exit"),
            "last_wall_s": last.get("wall_s"), "median_wall_s": mw, "wall_change_pct": dw,
            "last_peak_kb": peak_of(last), "median_peak_kb": mp, "peak_change_pct": dp,
            "thp": last.get("thp"),
            "drift": ok(last) and any(d is not None and d > drift_pct for d in (dw, dp)),
        })
    return rows


def _fmt_s(s):
    return "-" if s is None else f"{s:.0f}s" if s < 600 else f"{s / 60:.1f}m"


def _fmt_kb(kb):
    return "-" if kb is None else f"{kb / 1048576:.2f}G"


def _fmt_pct(p):
    return "" if p is None else f"{p:+.0f}%"


def series_label(row: dict) -> str:
    """A report row's series as shown: its name, and its mode when the mode is part of the series."""
    name = row["series"] or "-"
    return f"{name} [{row['mode']}]" if row.get("mode") else name


def format_report(rows: list[dict]) -> str:
    out = [f"{'kind':<7} {'repo':<16} {'series':<60} {'n':>3} {'exit':>6} {'wall':>7} {'median':>7} {'chg':>5}"
           f" {'peak':>6} {'median':>6} {'chg':>5} thp"]
    for r in rows:
        out.append(
            f"{(r['kind'] or '-'):<7} {(r['repo'] or '-')[:16]:<16} {series_label(r)[-60:]:<60} {r['runs']:>3}"
            f" {str(r['last_exit']):>6} {_fmt_s(r['last_wall_s']):>7} {_fmt_s(r['median_wall_s']):>7}"
            f" {_fmt_pct(r['wall_change_pct']):>5} {_fmt_kb(r['last_peak_kb']):>6} {_fmt_kb(r['median_peak_kb']):>6}"
            f" {_fmt_pct(r['peak_change_pct']):>5} {r['thp'] or '-'}{'  DRIFT' if r['drift'] else ''}")
    return "\n".join(out)
