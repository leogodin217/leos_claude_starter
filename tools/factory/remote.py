"""`factory remote run -- <command>`: a heavy command at this worktree's commit, on another machine (docs/factory.md, § A
second machine). Its output comes here as it is written, its exit code is this command's, and its line goes into this machine's timing log
with the machine's name as `host`, the commit, and this worktree and session.

It runs committed work only: the commit is what was tested. When the machine cannot be reached nothing was started, and the
caller runs the command here instead. When the connection breaks, the run goes on there and is picked up again.
"""

from __future__ import annotations

import codecs
import hashlib
import json
import os
import shlex
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

from . import state, timing
from .config import Config, Machine

NOT_STARTED, LOST, STILL_RUNS = 75, 76, 74
"""Exit codes that are not the command's: nothing ran, run it here; it ran and nobody knows how it ended; it still runs."""
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "ServerAliveInterval=10", "-o", "ServerAliveCountMax=3"]
PATIENCE_S = 600.0  # without contact to a run that was started
RETRY_S = 5.0
KIT = Path(__file__).resolve().parents[1]


class Unreachable(Exception):
    pass


class RemoteError(Exception):
    """The machine answered and could not do it."""


def _ssh(m: Machine, command: str, stdin: str | None = None, timeout: float = 60) -> str:
    try:
        r = subprocess.run([*SSH, m.ssh, command], input=stdin, stdin=subprocess.DEVNULL if stdin is None else None,
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise Unreachable(f"no answer in {timeout:.0f} s") from None
    if r.returncode == 255:  # ssh's own
        raise Unreachable(r.stderr.strip().splitlines()[-1] if r.stderr.strip() else "ssh failed")
    if r.returncode:
        raise RemoteError(f"{command[:80]} exited {r.returncode}: {r.stderr.strip()[-300:]}")
    return r.stdout


def _kit_files() -> list[Path]:
    base = KIT / "factory"
    return sorted([*base.glob("*.py"), base / "gate", *(base / "pytest_plugin").glob("*.py")])


def _kit_hash() -> str:
    h = hashlib.sha1()
    for f in _kit_files():
        h.update(f"{f.relative_to(KIT)}\0".encode() + f.read_bytes())
    return h.hexdigest()[:12]


def _side(what: str) -> str:
    return f"cd ~/.factory/kit/{_kit_hash()} && python3 -m factory.remote_side {what}"


def _install(m: Machine, repo: str) -> None:
    """This kit, the gate, the config and the repo's store there, when they are missing."""
    kit = f".factory/kit/{_kit_hash()}"
    git = f".factory/repos/{repo}.git"
    said = _ssh(m, f"test -e {kit}/ready && echo kit; test -d {git}/refs && echo repo; true").split()
    if "kit" not in said:
        new = f"{kit}.{uuid.uuid4().hex[:8]}"
        _ssh(m, f"mkdir -p {new} .factory/runs .factory/repos")
        files = [str(f.relative_to(KIT)) for f in _kit_files()]
        r = subprocess.run(["rsync", "-a", "--files-from=-", "-e", shlex.join(SSH), f"{KIT}/", f"{m.ssh}:{new}/"],
                           input="\n".join(files), capture_output=True, text=True)
        if r.returncode:
            raise RemoteError(f"copying the kit: {r.stderr.strip()[-300:]}")
        # mv, never a copy onto the gate: a run that waits reads the file it started with
        _ssh(m, f"touch {new}/ready && (mv -T {new} {kit} 2>/dev/null || rm -r {new}) && cp {kit}/factory/gate .factory/gate.new && "
                "chmod +x .factory/gate.new && mv .factory/gate.new .factory/gate && cat > .factory/factory.toml",
             stdin='[project]\nname = "remote"\n[paths]\nstate_dir = "state"\n')
    if "repo" not in said:
        _ssh(m, f"git init -q --bare {git}")


def _record(cfg: Config, run_id: str) -> Path:
    return cfg.state_dir / "remote" / f"{run_id}.json"


def _git(*args: str) -> str:
    r = subprocess.run(["git", *args], capture_output=True, text=True)
    if r.returncode:
        raise RemoteError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout.strip()


def machine(cfg: Config, name: str | None) -> Machine:
    found = [m for m in cfg.machines if name in (None, m.name)]
    if len(found) != 1:
        raise RemoteError(f"{'no' if not found else 'more than one'} machine {name or 'is configured'}"
                          f" ([[machines]] in {cfg.path}: {', '.join(m.name for m in cfg.machines) or 'none'})")
    return found[0]


def _say(text: str) -> None:
    print(f"factory remote: {text}", file=sys.stderr, flush=True)


def run(cfg: Config, on: str | None, gate: list[str], cmd: list[str]) -> int:
    if not cmd:
        _say("give the command after --")
        return 2
    try:
        m = machine(cfg, on)
        info = timing.repo_info(Path.cwd(), [], cfg)
        if info["commit"] is None:
            raise RemoteError("this folder is in no git worktree")
        repo, sha = info["repo"], info["commit"]
        if repo not in m.sync:
            raise RemoteError(f"machine {m.name} has no sync command for {repo} ([machines.sync] in {cfg.path})")
        if dirty := _git("status", "--porcelain"):
            raise RemoteError(f"{len(dirty.splitlines())} file(s) here are not committed, and only a commit is sent: {dirty.splitlines()[0]}")
    except RemoteError as exc:
        _say(f"REFUSED: {exc}")
        return 2
    run_id = uuid.uuid4().hex[:16]
    env = {"FACTORY_SESSION": timing._session_name() or "", "GATE_SERIES": os.environ.get("GATE_SERIES", "")}
    req = {"id": run_id, "repo": repo, "sha": sha, "subdir": _git("rev-parse", "--show-prefix"), "cmd": cmd, "gate": gate,
           "sync": m.sync[repo], "env": {k: v for k, v in env.items() if v}}
    try:
        _install(m, repo)
        r = subprocess.run(["git", "push", "-q", f"{m.ssh}:.factory/repos/{repo}.git", f"{sha}:refs/factory/{sha}"],
                           capture_output=True, text=True, env={**os.environ, "GIT_SSH_COMMAND": shlex.join(SSH)})
        if r.returncode:
            raise RemoteError(f"sending the commit: {r.stderr.strip()[-300:]}")
        state.write_json(_record(cfg, run_id), {"id": run_id, "machine": m.name, "cwd": os.getcwd(), "cmd": cmd, **info,
                                                "session": env["FACTORY_SESSION"] or None, "at": time.time()})
    except (Unreachable, RemoteError) as exc:
        _say(f"NOT STARTED on {m.name}: {exc}. Run it here instead.")
        return NOT_STARTED
    try:
        _ssh(m, _side("start"), stdin=json.dumps(req))
    except Unreachable:
        pass  # the answer was lost, and perhaps not the run: looking tells
    except RemoteError as exc:
        _say(f"NOT STARTED on {m.name}: {exc}. Run it here instead.")
        return NOT_STARTED
    _say(f"{shlex.join(cmd)} at {repo} {sha[:9]} on {m.name}, run {run_id} (if this ends early: factory remote wait {run_id})")
    return _see_through(cfg, m, run_id)


def wait(cfg: Config, run_id: str) -> int:
    rec = state.read_json(_record(cfg, run_id))
    if rec is None:
        _say(f"no run {run_id} was started from here")
        return 2
    return _see_through(cfg, machine(cfg, rec["machine"]), run_id)


def _see_through(cfg: Config, m: Machine, run_id: str) -> int:
    """Its output from the start, until it is over; its exit code. Told to stop, it stops the run there too."""
    def told(*_):
        raise KeyboardInterrupt
    before = signal.signal(signal.SIGTERM, told)
    seen, last, text = 0, time.monotonic(), codecs.getincrementaldecoder("utf-8")("replace")
    try:
        while True:
            p = subprocess.Popen([*SSH, m.ssh, _side(f"follow {run_id} {seen}")], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            try:
                while chunk := p.stdout.read1(65536):
                    seen, last = seen + len(chunk), time.monotonic()
                    sys.stdout.write(text.decode(chunk))
                    sys.stdout.flush()
            finally:
                p.kill()
                p.wait()
            try:
                res = json.loads(_ssh(m, _side(f"look {run_id}")))
                last = time.monotonic()
                if res["state"] != "running":
                    return _over(cfg, m, run_id, res)
            except (Unreachable, RemoteError) as exc:
                if time.monotonic() - last > PATIENCE_S:
                    _say(f"NO CONTACT with {m.name} for {PATIENCE_S / 60:.0f} min ({exc}). Run {run_id} may still go on there: "
                         f"factory remote wait {run_id}. It is neither a pass nor a failure.")
                    return STILL_RUNS
            time.sleep(RETRY_S)
    except KeyboardInterrupt:
        try:
            _ssh(m, _side(f"stop {run_id}"))
            _say(f"stopped run {run_id} on {m.name}")
        except (Unreachable, RemoteError) as exc:
            _say(f"run {run_id} on {m.name} could not be stopped ({exc}): factory remote stop {run_id}")
        return 130
    finally:
        signal.signal(signal.SIGTERM, before)


def _over(cfg: Config, m: Machine, run_id: str, res: dict) -> int:
    if res["state"] == "unknown":
        _say(f"NOT STARTED on {m.name}: it knows no run {run_id}. Run it here instead.")
        return NOT_STARTED
    if res["state"] != "done":
        _say(f"LOST: {m.name} knows no end of run {run_id} (it went down, or the run was killed). Neither a pass nor a "
             "failure: run it again.")
        return LOST
    if res.get("stopped"):
        _say(f"run {run_id} was stopped")
        return 130
    if "setup" in res:
        _say(f"NOT STARTED on {m.name}: {res['setup']} (its output is above). Run it here instead.")
        return NOT_STARTED
    _take_line(cfg, m, run_id, res.get("line"))
    return res["exit"]


def _take_line(cfg: Config, m: Machine, run_id: str, line: dict | None) -> None:
    """The run's line in this machine's log, once, as a run of this worktree and session on that machine."""
    path = _record(cfg, run_id)
    rec = state.read_json(path) or {}
    if rec.get("logged"):
        return
    if line is None:
        _say(f"{m.name} wrote no timing line for run {run_id}, so it counts for no landing")
        return
    timing.append(cfg.timing_log, [{**line, "host": m.name, **{k: rec.get(k) for k in
                                                               ("repo", "worktree", "commit", "branch", "cwd", "session")}}])
    state.write_json(path, {**rec, "logged": time.time()})


def stop(cfg: Config, run_id: str) -> int:
    rec = state.read_json(_record(cfg, run_id))
    if rec is None:
        _say(f"no run {run_id} was started from here")
        return 2
    try:
        print(_ssh(machine(cfg, rec["machine"]), _side(f"stop {run_id}")).strip())
    except (Unreachable, RemoteError) as exc:
        _say(str(exc))
        return 1
    return 0


def status(cfg: Config, as_json: bool) -> int:
    """Each machine: whether it answers, and what of ours runs or waits there."""
    out = []
    for m in cfg.machines:
        row = {"machine": m.name, "reachable": True, "why": None, "lands": m.lands, "runs": []}
        try:
            if _ssh(m, f"test -e .factory/kit/{_kit_hash()}/ready && echo kit; true").strip():
                row["runs"] = json.loads(_ssh(m, _side("runs")))
        except (Unreachable, RemoteError) as exc:
            row.update(reachable=not isinstance(exc, Unreachable), why=str(exc))
        out.append(row)
    if as_json:
        print(json.dumps(out, indent=1))
        return 0
    for row in out:
        print(f"{row['machine']}: " + (f"NOT REACHABLE ({row['why']}): run heavy work here" if not row["reachable"] else
              row["why"] or f"up, {len(row['runs'])} run(s) of ours running or waiting"
              + ("" if row["lands"] else "; its passes do not count for a landing")))
        for r in row["runs"]:
            print(f"  {r['id']}  {(time.time() - r['since']) / 60:.0f} min  {r['repo']} {r['sha'][:9]}  {shlex.join(r['cmd'])}  "
                  f"({r['session'] or 'no session'})")
    if not out:
        print(f"no [[machines]] in {cfg.path}")
    return 0 if all(r["reachable"] for r in out) else 1
