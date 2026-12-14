"""The timing log: one JSON line per long run through the machine gate, and the report over it.

The gate (tools/factory/gate, installed by copy where sessions call it) runs every command through
`gate_main`, which runs the command as its child, samples the RSS of the child's whole process tree,
and appends one line to the log when the command ends. A run whose wrapper is itself killed still
lands in the log: the wrapper keeps `<log>.running/<id>.json` fresh while it runs, and any reader
folds an entry whose wrapper is gone into the log as `killed`.

Line schema, version 1 (`kind` and `parent` leave room for other kinds of line):
  kind "run":    one gate run (fields in `_start_record`)
  kind "export": one export a nightly check measured (world, config, wall_s, max_proc_rss_kb, thp, parent)
  kind "test":   reserved for pytest per-test durations; nothing writes it yet
"""

from __future__ import annotations

import fcntl
import json
import os
import re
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
            rec.update(end=rec.get("last_seen"), exit=None, killed=True)
            rec["wall_s"] = round(rec["end"] - rec["start"], 3) if rec.get("end") and rec.get("start") else None
            for k in ("pid", "pid_start", "last_seen"):
                rec.pop(k, None)
            _append_unlocked(log, [rec])
            f.unlink()
            folded += 1
    return folded


def read(log: Path) -> list[dict]:
    """Every line of the log (after folding orphans), oldest first; unreadable lines skipped."""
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


# ---------------------------------------------------------------- the wrapper


def _start_record(mode: str, queued: float | None, cmd: list[str]) -> tuple[dict, Path]:
    cfg = _config.load()
    log = cfg.timing_log
    fold_orphans(log)
    now = time.time()
    rec = {
        "v": 1, "kind": "run", "id": os.environ.get("FACTORY_TIMING_ID") or uuid.uuid4().hex[:16],
        "source": "gate", "series": os.environ.get("GATE_SERIES") or shlex.join(cmd),
        "command": shlex.join(cmd), "cwd": os.getcwd(), "mode": mode, "session": _session_name(),
        "queued": queued, "start": now, "wait_s": round(now - queued, 3) if queued else None,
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


def gate_main(argv: list[str]) -> int:
    """`gate_main(["--mode", m, "--queued", t, "--", *cmd])`: run cmd, log it, return its exit code."""
    mode, queued, cmd = _split(argv)
    if not cmd:
        return 0
    rec = log = None
    try:
        rec, log = _start_record(mode, queued, cmd)
        _write_running(log, rec, 0)
    except Exception as exc:  # timing never stops a run; it leaves a trace for `factory check`
        state.record_error("gate timing", f"{type(exc).__name__}: {exc}")
        rec = None

    proc_box: list[subprocess.Popen] = []

    def forward(sig, _frame):
        if proc_box:
            try:
                proc_box[0].send_signal(sig)
            except OSError:
                pass

    # The terminal sends SIGINT/SIGQUIT to the whole foreground group, the command included:
    # the wrapper only outlives it to log. Handlers (not SIG_IGN) are reset by exec in the child.
    for sig in (signal.SIGINT, signal.SIGQUIT):
        signal.signal(sig, lambda *_: None)
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, forward)

    try:
        proc = subprocess.Popen(cmd, close_fds=False)  # the gate's lock fds stay inherited, as before
    except OSError as exc:
        print(f"gate: {cmd[0]}: {exc.strerror}", file=sys.stderr)
        code = 127 if isinstance(exc, FileNotFoundError) else 126
        _finish(rec, log, code, 0, 0)
        return code
    proc_box.append(proc)

    sampler = None
    if rec is not None:
        sampler = _Sampler(proc.pid, lambda peak: _safe(_write_running, log, rec, peak))
        sampler.start()
    _, status, usage = os.wait4(proc.pid, 0)
    proc.returncode = status  # Popen must not wait again
    code = os.waitstatus_to_exitcode(status)
    sig = -code if code < 0 else None
    code = 128 + sig if sig else code
    peak = 0
    if sampler is not None:
        sampler.done.set()
        sampler.join(timeout=5)
        peak = sampler.peak
    _finish(rec, log, code, peak, usage.ru_maxrss, sig)
    return code


def _safe(fn, *args):
    try:
        fn(*args)
    except Exception as exc:
        state.record_error("gate timing", f"{type(exc).__name__}: {exc}")


def _finish(rec, log, code, peak, max_proc, sig=None) -> None:
    if rec is None:
        return

    def done():
        end = time.time()
        rec.update(end=end, wall_s=round(end - rec["start"], 3), exit=code, signal=sig, killed=False,
                   peak_rss_kb=max(peak, max_proc), max_proc_rss_kb=max_proc)
        with _Locked(log):
            _append_unlocked(log, [rec])
            (running_dir(log) / f"{rec['id']}.json").unlink(missing_ok=True)

    _safe(done)


# ---------------------------------------------------------------- the report


def peak_of(rec: dict) -> int | None:
    return rec.get("peak_rss_kb") or rec.get("max_proc_rss_kb")


def ok(rec: dict) -> bool:
    return rec.get("exit") == 0 and not rec.get("killed")


def series(lines: list[dict], kind: str | None = None, repo: str | None = None) -> dict[tuple, list[dict]]:
    """(kind, repo, series) -> its lines, oldest first."""
    out: dict[tuple, list[dict]] = {}
    for r in sorted(lines, key=lambda r: r.get("start") or r.get("end") or 0):
        if kind and r.get("kind") != kind or repo and r.get("repo") != repo:
            continue
        out.setdefault((r.get("kind"), r.get("repo"), r.get("series")), []).append(r)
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
    for (k, rp, name), recs in series(lines, kind, repo).items():
        last = recs[-1]
        before = [r for r in recs[:-1] if ok(r)][-window:]
        mw = median([r.get("wall_s") for r in before])
        mp = median([peak_of(r) for r in before])
        dw, dp = change_pct(last.get("wall_s"), mw), change_pct(peak_of(last), mp)
        rows.append({
            "kind": k, "repo": rp, "series": name, "runs": len(recs), "points": len(before),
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


def format_report(rows: list[dict]) -> str:
    out = [f"{'kind':<7} {'repo':<16} {'series':<60} {'n':>3} {'exit':>6} {'wall':>7} {'median':>7} {'chg':>5}"
           f" {'peak':>6} {'median':>6} {'chg':>5} thp"]
    for r in rows:
        out.append(
            f"{(r['kind'] or '-'):<7} {(r['repo'] or '-')[:16]:<16} {(r['series'] or '-')[-60:]:<60} {r['runs']:>3}"
            f" {str(r['last_exit']):>6} {_fmt_s(r['last_wall_s']):>7} {_fmt_s(r['median_wall_s']):>7}"
            f" {_fmt_pct(r['wall_change_pct']):>5} {_fmt_kb(r['last_peak_kb']):>6} {_fmt_kb(r['median_peak_kb']):>6}"
            f" {_fmt_pct(r['peak_change_pct']):>5} {r['thp'] or '-'}{'  DRIFT' if r['drift'] else ''}")
    return "\n".join(out)
