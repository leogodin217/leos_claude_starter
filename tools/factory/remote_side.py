"""What `factory remote` runs on the other machine (docs/factory.md, § A second machine). The kit is copied there with it;
nothing else of the factory lives there: no Claude, no plan, no session.

Everything is below ~/.factory: `kit/<hash>/` copies of the kit, `gate` the machine's own gate with its locks, `repos/<name>.git`
the commits that were sent, `runs/<id>/` one folder per run (request.json, state.json, log, result.json, and `tree`, the commit's
files, while it runs), `state/` its timing log.

A run belongs to no connection: `start` leaves a supervisor behind in a session of its own, which outlives the ssh that
started it. A run without a result whose supervisor is gone was lost (the machine went down): neither a pass nor a failure.
"""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from . import state

KEEP_DAYS = 7
LOOK_S = 0.5
STOP_S = 15.0  # between asking a run to stop and killing it


def home() -> Path:
    return Path.home() / ".factory"


def folder(run_id: str) -> Path:
    if not run_id.isalnum():
        raise SystemExit(f"no run id: {run_id!r}")
    return home() / "runs" / run_id


def start() -> int:
    """Register the run on stdin and leave its supervisor running."""
    req = json.load(sys.stdin)
    d = folder(req["id"])
    _forget_old()
    d.mkdir(parents=True)
    state.write_json(d / "request.json", req)
    with open(d / "log", "ab") as log:
        p = subprocess.Popen([sys.executable, "-m", "factory.remote_side", "supervise", req["id"]], stdin=subprocess.DEVNULL,
                             stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    state.write_json(d / "state.json", {"pid": p.pid, "pid_started": state.start_time(p.pid), "at": time.time()})
    print("started")
    return 0


class _Stopped(Exception):
    pass


def supervise(run_id: str) -> int:
    d = folder(run_id)
    req = state.read_json(d / "request.json")
    repo, tree = home() / "repos" / f"{req['repo']}.git", d / "tree"
    result: dict = {}

    def stop(*_):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        raise _Stopped
    signal.signal(signal.SIGTERM, stop)
    env = {**os.environ, "PATH": f"{Path.home() / '.local/bin'}:{os.environ.get('PATH', '')}"}
    try:
        for cmd, cwd in ((["git", "-C", str(repo), "worktree", "add", "-q", "--detach", str(tree), req["sha"]], repo),
                         (["bash", "-c", req["sync"]], tree)):
            with _RepoLock(repo) if cwd == repo else open(os.devnull):
                code = subprocess.run(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL).returncode
            if code:
                result = {"setup": f"{' '.join(cmd)} exited {code}"}
                return 0
        kit = Path(__file__).resolve().parents[1]
        env.update(req["env"], FACTORY_KIT=str(kit), FACTORY_TIMING_ID=run_id, FACTORY_CONFIG=str(home() / "factory.toml"),
                   PYTEST_PLUGINS="factory_pytest", PYTHONPATH=str(kit / "factory" / "pytest_plugin"))
        code = subprocess.run([str(home() / "gate"), *req["gate"], *req["cmd"]], cwd=tree / req["subdir"], env=env,
                              stdin=subprocess.DEVNULL).returncode
        result = {"exit": 128 - code if code < 0 else code, "line": _line(run_id)}
    except _Stopped:
        result = {"stopped": True}
    except OSError as exc:
        result = {"setup": f"{type(exc).__name__}: {exc}"}
    finally:
        shutil.rmtree(tree, ignore_errors=True)
        with _RepoLock(repo):
            subprocess.run(["git", "-C", str(repo), "worktree", "prune"], check=False)
        sys.stdout.flush()
        state.write_json(d / "result.json", {**result, "at": time.time()})  # last: who sees it has the whole log
    return 0


class _RepoLock:
    """git's worktree commands on one repo, one at a time."""

    def __init__(self, repo: Path):
        self.path = repo.with_suffix(".lock")

    def __enter__(self):
        self.f = open(self.path, "w")
        fcntl.flock(self.f, fcntl.LOCK_EX)

    def __exit__(self, *_):
        self.f.close()


def _line(run_id: str) -> dict | None:
    """The run's own line of this machine's timing log."""
    from . import config, timing
    lines = [r for r in timing.read(config.load(home() / "factory.toml").timing_log) if r.get("id") == run_id]
    return lines[-1] if lines else None


def look(run_id: str) -> dict:
    """{"state": "running" | "done" | "lost" | "unknown", ...the result}."""
    d = folder(run_id)
    if not d.is_dir():
        return {"state": "unknown"}
    for last in (False, True):  # a result written between the two looks
        if (res := state.read_json(d / "result.json")) is not None:
            return {"state": "done", **res}
        st = state.read_json(d / "state.json")
        if st is None or state.pid_alive(st["pid"], st["pid_started"]):
            return {"state": "running"}
        if not last:
            time.sleep(LOOK_S)
    return {"state": "lost"}


def follow(run_id: str, offset: int) -> int:
    """The run's output from byte `offset` on, until the run is over."""
    out = sys.stdout.buffer
    with open(folder(run_id) / "log", "rb") as f:
        f.seek(offset)
        over = False
        while True:
            if chunk := f.read(65536):
                out.write(chunk)
                out.flush()
            elif over:
                return 0
            else:
                over = look(run_id)["state"] != "running"
                if not over:
                    time.sleep(LOOK_S)


def stop(run_id: str) -> int:
    st = state.read_json(folder(run_id) / "state.json")
    if st and state.pid_alive(st["pid"], st["pid_started"]):
        os.killpg(st["pid"], signal.SIGTERM)  # the supervisor leads the group of all it started
        until = time.monotonic() + STOP_S
        while time.monotonic() < until and look(run_id)["state"] == "running":
            time.sleep(LOOK_S)
        if look(run_id)["state"] == "running":
            os.killpg(st["pid"], signal.SIGKILL)
    print(json.dumps(look(run_id)))
    return 0


def runs() -> int:
    """The runs under way here, oldest first, each with what it is and since when."""
    out = []
    base = home() / "runs"
    for d in base.iterdir() if base.is_dir() else []:
        req, st = state.read_json(d / "request.json"), state.read_json(d / "state.json")
        if req and st and look(d.name)["state"] == "running":
            out.append({**{k: req[k] for k in ("id", "repo", "sha", "cmd")}, "session": req["env"].get("FACTORY_SESSION"),
                        "since": st["at"]})
    print(json.dumps(sorted(out, key=lambda r: r["since"])))
    return 0


def _forget_old() -> None:
    base = home() / "runs"
    for d in base.iterdir() if base.is_dir() else []:
        if d.stat().st_mtime < time.time() - KEEP_DAYS * 86400 and look(d.name)["state"] != "running":
            shutil.rmtree(d, ignore_errors=True)


def main(argv: list[str]) -> int:
    what, *rest = argv
    if what == "start":
        return start()
    if what == "runs":
        return runs()
    if what == "look":
        print(json.dumps(look(rest[0])))
        return 0
    if what == "follow":
        return follow(rest[0], int(rest[1]))
    return {"supervise": supervise, "stop": stop}[what](rest[0])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
