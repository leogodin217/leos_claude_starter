"""pytest sessions in the timing log: the watcher the pytest plugin starts, and the views over its lines.

The plugin (factory/pytest_plugin/factory_pytest.py) runs `watch()` at session start, in a session of its own,
and writes it two JSON lines on stdin: at the start the session's pid, start time, cwd and command; at the end
its results. In between the watcher resolves the log, the repo and the session, so the run waits for none of
that. A pytest that dies before its end (a signal, a timeout, a memory watchdog) closes the pipe without
results, or is found gone: the watcher then writes the session as killed, at the time it saw it go.

Inside a gate run (FACTORY_GATE_RUN, while the gate's running record exists) the session's record goes to the
gate run (`timing.take_pytest`); otherwise it is a line of kind "pytest", with `parent` the gate run's id when
the gate's line was already written.

A mutant run (FACTORY_MUTANT=<name>, optionally FACTORY_MUTANT_EXPECT=killed|survives) gets an outcome:
killed (exit 1 and some failure by assertion, none by MemoryError, a timeout or a crashed worker), survived
(exit 0) or crashed (anything else: killed outright, an error without an assertion, a collection error).
"""

from __future__ import annotations

import json
import os
import select
import shutil
import statistics
import sys
import time
import uuid
from pathlib import Path

from . import config as _config
from . import state, timing

POLL_S = 1.0
COUNTS = ("collected", "passed", "failed", "errors", "skipped", "xfailed", "xpassed", "deselected")
SESSION_FIELDS = ("id", "command", "cwd", "start", "end", "wall_s", "exit", "killed", "workers", *COUNTS,
                  "failures", "ends", "slowest", "mutant")
"""A session's own fields: all of a gate run's `pytest` entry; a pytest line adds the run's identity."""
CRASH_ENDS = {"MemoryError", "Timeout", "worker crashed"}
EXPECT = {"killed": "killed", "survives": "survived"}


# ---------------------------------------------------------------- the watcher


class _Lines:
    """Lines from a pipe without read-ahead hiding one from select."""

    def __init__(self, fd: int):
        self.fd, self.buf = fd, b""

    def next(self, timeout: float) -> tuple[bool, dict | None]:
        """(ended, message): a whole line read, or ended (EOF) with None; (False, None) on timeout."""
        while b"\n" not in self.buf:
            if not select.select([self.fd], [], [], timeout)[0]:
                return False, None
            chunk = os.read(self.fd, 65536)
            if not chunk:
                return True, None
            self.buf += chunk
        line, _, self.buf = self.buf.partition(b"\n")
        return False, json.loads(line)


def _wait(lines: _Lines, pid: int, pid_start: str | None) -> dict | None:
    """The plugin's results, or None when the pytest process ended without sending them."""
    while True:
        ended, msg = lines.next(POLL_S)
        if msg is not None:
            return msg
        if ended or not state.pid_alive(pid, pid_start):
            return None


def mutant(results: dict | None, exit_code: int | None) -> dict | None:
    name = os.environ.get("FACTORY_MUTANT")
    if not name:
        return None
    expect = os.environ.get("FACTORY_MUTANT_EXPECT") or None
    failures = (results or {}).get("failures") or {}
    ends = set((results or {}).get("ends") or {})
    if exit_code == 0:
        outcome = "survived"
    elif exit_code == 1 and failures.get("assertion") and not ends & CRASH_ENDS:
        outcome = "killed"
    else:
        outcome = "crashed"
    if expect and expect not in EXPECT:
        state.record_error("pytest timing", f"FACTORY_MUTANT_EXPECT={expect!r} is neither killed nor survives")
    return {"name": name, "expect": expect, "outcome": outcome,
            "as_expected": EXPECT[expect] == outcome if expect in EXPECT else None}


def session_record(start: dict, results: dict | None, now: float) -> dict:
    """The session's own fields (SESSION_FIELDS), from the plugin's start message and its results (None: it
    was killed before its end, at `now`)."""
    r = results or {}
    end = r.get("end") or now
    exit_code = r.get("exit") if results else None
    return {"id": uuid.uuid4().hex[:16], "command": start.get("command"), "cwd": start.get("cwd"),
           "start": start["start"], "end": end, "wall_s": round(end - start["start"], 3), "exit": exit_code,
           "killed": results is None, "workers": r.get("workers"), **{k: r.get(k) for k in COUNTS},
           "failures": r.get("failures"), "ends": r.get("ends"), "slowest": r.get("slowest") or [],
           "mutant": mutant(results, exit_code)}


def write(log: Path, identity: dict, rec: dict, gate_run: str | None) -> None:
    """Into the gate run while its line is not written yet; else a line of its own."""
    with timing._Locked(log):
        if gate_run and (timing.running_dir(log) / f"{gate_run}.json").exists():
            state.write_json(timing.pytest_dir(log, gate_run) / f"{rec['id']}.json", rec)
        else:
            timing._append_unlocked(log, [{**identity, **rec, "parent": gate_run}])


def watch() -> int:
    """The watcher's main (see the module docstring). Every error is noted, never raised."""
    try:
        lines = _Lines(sys.stdin.fileno())
        _, start = lines.next(60.0)
        if start is None:
            return 0
        cfg = _config.load()
        identity = {"v": 1, "kind": "pytest", "source": "pytest", "session": timing._session_name(),
                    **timing.repo_info(Path(start["cwd"]), [], cfg)}
        results = _wait(lines, start["pid"], start.get("pid_start"))
        if results is None and start.get("xdist_dir"):  # killed: the plugin could not remove its workers' folder
            shutil.rmtree(start["xdist_dir"], ignore_errors=True)
        for error in (results or {}).pop("plugin_errors", []):
            state.record_error("pytest plugin", error)
        rec = session_record(start, results, time.time())
        write(cfg.timing_log, identity, rec, os.environ.get("FACTORY_GATE_RUN"))
    except Exception as exc:
        state.record_error("pytest timing", f"{type(exc).__name__}: {exc}")
    return 0


# ---------------------------------------------------------------- the views


def sessions(lines: list[dict]) -> list[dict]:
    """Every pytest session in the log, with its run's repo and branch and `gated`, oldest first."""
    out = []
    for r in lines:
        if r.get("kind") == "pytest":
            out.append({**r, "gated": False})
        elif r.get("kind") == "run":
            for s in r.get("pytest") or []:
                out.append({**s, "repo": r.get("repo"), "branch": r.get("branch"), "gated": True})
    return sorted(out, key=lambda s: s.get("start") or 0)


def union_s(spans: list[tuple[float, float]]) -> float:
    """Seconds covered by the spans, overlaps counted once."""
    total, reach = 0.0, None
    for a, b in sorted(spans):
        if reach is None or a > reach:
            total += b - a
            reach = b
        elif b > reach:
            total += b - reach
            reach = b
    return total


def _span(r: dict) -> tuple[float, float] | None:
    return (r["start"], r["end"]) if r.get("start") and r.get("end") else None


def branch_rows(lines: list[dict], repo: str | None = None) -> list[dict]:
    """Per (repo, branch): wall time in pytest sessions, in mutant runs among them, in gate runs, and in either
    (pytest or gated), each with overlaps counted once; the first start and last end."""
    groups: dict[tuple, dict] = {}

    def group(r):
        return groups.setdefault((r.get("repo"), r.get("branch")), {"pytest": [], "mutant": [], "gated": []})

    for s in sessions(lines):
        if (span := _span(s)) and (not repo or s.get("repo") == repo):
            group(s)["pytest"].append(span)
            if s.get("mutant"):
                group(s)["mutant"].append(span)
    for r in lines:
        if r.get("kind") == "run" and r.get("source") == "gate" and (span := _span(r)) \
                and (not repo or r.get("repo") == repo):
            group(r)["gated"].append(span)
    rows = []
    for (rp, br), g in groups.items():
        every = g["pytest"] + g["gated"]
        rows.append({"repo": rp, "branch": br, "sessions": len(g["pytest"]), "pytest_s": union_s(g["pytest"]),
                     "mutants": len(g["mutant"]), "mutant_s": union_s(g["mutant"]),
                     "gated_runs": len(g["gated"]), "gated_s": union_s(g["gated"]), "either_s": union_s(every),
                     "first": min(a for a, _ in every), "last": max(b for _, b in every)})
    return sorted(rows, key=lambda r: -r["last"])


def slowest_rows(lines: list[dict], repo: str, window: int, top: int = 20) -> tuple[list[dict], int]:
    """The slowest tests over the repo's last `window` sessions that ended (a killed one has no durations): each
    test id's median, max and last duration over the sessions whose slowest list names it (a test below a
    session's 20 slowest is not counted there); and how many sessions that was."""
    recent = [s for s in sessions(lines) if s.get("repo") == repo and not s.get("killed")][-window:]
    seen: dict[str, list[float]] = {}
    for s in recent:
        for nodeid, secs in s.get("slowest") or []:
            seen.setdefault(nodeid, []).append(secs)
    rows = [{"test": t, "sessions": len(v), "median_s": statistics.median(v), "max_s": max(v), "last_s": v[-1]}
            for t, v in seen.items()]
    return sorted(rows, key=lambda r: (-r["median_s"], r["test"]))[:top], len(recent)


def _when(t: float) -> str:
    return time.strftime("%m-%d %H:%M", time.localtime(t))


def format_branches(rows: list[dict]) -> str:
    out = [f"{'repo':<16} {'branch':<32} {'pytest':>7} {'n':>4} {'mutants':>7} {'n':>4} {'gated':>7} {'n':>4}"
           f" {'either':>7}  span"]
    for r in rows:
        f = timing._fmt_s
        out.append(f"{(r['repo'] or '-')[:16]:<16} {(r['branch'] or '-')[:32]:<32} {f(r['pytest_s']):>7}"
                   f" {r['sessions']:>4} {f(r['mutant_s']):>7} {r['mutants']:>4} {f(r['gated_s']):>7}"
                   f" {r['gated_runs']:>4} {f(r['either_s']):>7}  {_when(r['first'])} to {_when(r['last'])}")
    return "\n".join(out)


def format_slowest(rows: list[dict]) -> str:
    out = [f"{'median':>8} {'max':>8} {'last':>8} {'n':>3}  test"]
    for r in rows:
        out.append(f"{r['median_s']:>7.2f}s {r['max_s']:>7.2f}s {r['last_s']:>7.2f}s {r['sessions']:>3}  {r['test']}")
    return "\n".join(out)
