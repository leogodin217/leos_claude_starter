"""Who a session is: its launch record, its plan, its repo (design control-scripts D3, D9).

`launch` writes `<state_dir>/sessions/<name>.json`. A session started before the kit has no record:
one is derived from its live tmux session (worktree, start time, FACTORY_PLAN or the one controlled
plan whose status folder holds `<name>.md`), and saved by the first command that is not a dry run.
"""

from __future__ import annotations

import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterator

from . import plans, state
from .config import Config, Repo


class SessionError(Exception):
    pass


@dataclass
class Record:
    name: str
    plan: str             # the plan's short name
    repo: str
    worktree: str
    branch: str
    brief: str            # the sprint's base brief
    continuation: str | None
    tmux: str
    started: float
    origin: str           # "launch" or "derived"
    ended: float | None = None  # set when relaunch, land or end stops the session
    lead: str | None = None     # the worker session that started it and that it reports to; None: control
    model: str | None = None    # what launch was told instead of [launch] command's own
    effort: str | None = None


def record_path(cfg: Config, name: str) -> Path:
    return cfg.state_dir / "sessions" / f"{name}.json"


def load(cfg: Config, name: str) -> Record | None:
    data = state.read_json(record_path(cfg, name))
    if data is None:
        return None
    try:
        return Record(**data)
    except TypeError as exc:
        raise SessionError(f"{record_path(cfg, name)} is not a session record: {exc}") from None


def save(cfg: Config, rec: Record) -> None:
    state.write_json(record_path(cfg, rec.name), asdict(rec))


# ---------------------------------------------------------------- git and tmux, read only


def git(cwd: Path | str, *args: str) -> subprocess.CompletedProcess:
    """A git call; a timeout is a failed call (exit 124), never an exception."""
    cmd = ["git", "-C", str(cwd), *args]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", "timed out after 60 s")


def git_out(cwd: Path | str, *args: str) -> str | None:
    r = git(cwd, *args)
    return r.stdout.strip() if r.returncode == 0 else None


def tmux(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["tmux", *args], capture_output=True, text=True, timeout=10)


def tmux_alive(session: str) -> bool:
    try:
        return tmux("has-session", "-t", f"={session}").returncode == 0
    except OSError:
        return False


def tmux_env(session: str) -> dict[str, str]:
    """The tmux session's own environment (what `new-session -e` set)."""
    r = tmux("show-environment", "-t", f"={session}")
    out = {}
    for line in r.stdout.splitlines() if r.returncode == 0 else []:
        if "=" in line and not line.startswith("-"):
            k, v = line.split("=", 1)
            out[k] = v
    return out


def is_workers(session: str) -> bool:
    """A tmux session control started: no command stops one without FACTORY_ROLE=worker."""
    return tmux_env(session).get("FACTORY_ROLE") == "worker"


def pane_dead(session: str) -> bool:
    """Every pane of the session has exited (remain-on-exit keeps it on screen)."""
    r = tmux("list-panes", "-t", f"={session}:", "-F", "#{pane_dead}")
    panes = r.stdout.split() if r.returncode == 0 else []
    return bool(panes) and all(p == "1" for p in panes)


def plan_of(cfg: Config, name: str, env: dict[str, str]) -> str | None:
    """A session's plan: FACTORY_PLAN in its tmux environment, else its record's, else the controlled plan
    whose status folder holds <name>.md (D3)."""
    if env.get("FACTORY_PLAN"):
        return env["FACTORY_PLAN"]
    rec = state.read_json(record_path(cfg, name))
    if rec and rec.get("plan"):
        return rec["plan"]
    holders = [plan for folder, plan in cfg.status_folders() if plan and (folder / f"{name}.md").is_file()]
    return holders[0] if len(holders) == 1 else None


@dataclass
class Running:
    name: str
    plan: str | None
    worktree: str
    branch: str | None


def _workers(cfg: Config) -> Iterator[tuple[str, str, str | None]]:
    """(name, tmux session, plan) of each worker session running now: a live tmux session <prefix><name> with
    FACTORY_ROLE=worker whose pane has not exited (design D11: a session idle for hours still needs a watcher, so tmux
    decides, not heartbeats)."""
    for name in sorted(state._tmux_sessions(cfg.tmux_prefix)):
        session = f"{cfg.tmux_prefix}{name}"
        env = tmux_env(session)
        if env.get("FACTORY_ROLE") == "worker" and not pane_dead(session):
            yield name, session, plan_of(cfg, name, env)


def workers_of(cfg: Config, plan: str) -> list[str]:
    """The names of the plan's running workers, without asking git: for the hooks."""
    return [name for name, _, of in _workers(cfg) if of == plan]


def running_workers(cfg: Config) -> list[Running]:
    """Every running worker with its plan, worktree and branch."""
    out = []
    for name, session, plan in _workers(cfg):
        r = tmux("display-message", "-p", "-t", f"={session}:", "#{session_path}")
        path = r.stdout.strip() if r.returncode == 0 else ""
        out.append(Running(name, plan, path, branch_of(Path(path)) if path else None))
    return out


def led_by(cfg: Config, lead: str) -> list[str]:
    """The running sessions that the worker `lead` started."""
    return [name for name, _, _ in _workers(cfg) if (state.read_json(record_path(cfg, name)) or {}).get("lead") == lead]


def repo_of(cfg: Config, worktree: Path) -> Repo | None:
    """The configured repo whose main checkout's .git is the worktree's common git dir."""
    common = git_out(worktree, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not common:
        return None
    for r in cfg.repos:
        if r.path and (r.path / ".git").resolve() == Path(common).resolve():
            return r
    return None


def branch_of(worktree: Path) -> str | None:
    b = git_out(worktree, "rev-parse", "--abbrev-ref", "HEAD")
    return None if b in (None, "HEAD") else b


# ---------------------------------------------------------------- resolving a session


@dataclass
class Resolved:
    record: Record
    plan: plans.Plan
    repo: Repo
    derived: bool  # not saved yet: the first command that is not a dry run saves it

    @property
    def worktree(self) -> Path:
        return Path(self.record.worktree)

    @property
    def status_file(self) -> Path:
        return self.plan.control / "status" / f"{self.record.name}.md"


def derive(cfg: Config, name: str) -> Record:
    """A record for a session started before the kit, from its live tmux session."""
    session = f"{cfg.tmux_prefix}{name}"
    if not tmux_alive(session):
        raise SessionError(f"session {name}: no record in {record_path(cfg, name).parent} and no tmux session {session}")
    r = tmux("display-message", "-p", "-t", f"={session}:", "#{session_path}\t#{session_created}")
    try:
        path, created = r.stdout.strip().split("\t")
        started = float(created)
    except ValueError:
        raise SessionError(f"session {name}: tmux did not give {session}'s folder and start time") from None
    env = tmux_env(session)
    if env.get("FACTORY_ROLE") != "worker":
        raise SessionError(f"session {name}: tmux session {session} is not control's (no FACTORY_ROLE=worker)")
    plan_name = env.get("FACTORY_PLAN")
    if not plan_name:
        holders = [p for p in cfg.controlled_plans()
                   if (p.control / "status" / f"{name}.md").is_file()]
        if len(holders) != 1:
            raise SessionError(f"session {name}: no FACTORY_PLAN, and {len(holders)} controlled plans hold status/{name}.md")
        plan_name = holders[0].short_name or holders[0].slug
    try:
        plan = cfg.plan(plan_name)
    except plans.PlanError as exc:
        raise SessionError(f"session {name}: {exc}") from None
    worktree = Path(path)
    repo = repo_of(cfg, worktree)
    if repo is None:
        raise SessionError(f"session {name}: {worktree} belongs to no configured repo")
    branch = branch_of(worktree)
    if branch is None:
        raise SessionError(f"session {name}: {worktree} is not on a branch")
    return Record(name=name, plan=plan.short_name, repo=repo.name, worktree=str(worktree), branch=branch,
                  brief=str(plan.control / "briefs" / f"{branch}.md"), continuation=None, tmux=session,
                  started=started, origin="derived")


def resolve(cfg: Config, name: str) -> Resolved:
    rec = load(cfg, name)
    derived = rec is None
    if rec is None:
        rec = derive(cfg, name)
    try:
        plan = cfg.plan(rec.plan)
    except plans.PlanError as exc:
        raise SessionError(f"session {name}: {exc}") from None
    repo = cfg.repo(rec.repo)
    if repo is None:
        raise SessionError(f"session {name}: repo {rec.repo!r} is not in [[repos]]")
    return Resolved(rec, plan, repo, derived)


def close_status(path: Path, now: float | None = None) -> None:
    """phase: done, waiting on: nothing, ask: none, updated now; every other line kept."""
    now = time.time() if now is None else now
    stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(now))
    lines = path.read_text().splitlines() if path.is_file() else [f"session: {path.stem}"]
    want = {"phase": "done", "waiting on": "nothing", "ask": "none"}
    out = []
    for line in lines:
        key = line.split(":", 1)[0].strip()
        if key in want:
            out.append(f"{key}: {want.pop(key)}")
        elif "updated:" in line:
            out.append(_replace_updated(line, stamp))
        else:
            out.append(line)
    out += [f"{k}: {v}" for k, v in want.items()]
    if not any("updated:" in line for line in out):
        out.append(f"updated: {stamp}")
    state.write_text(path, "\n".join(out) + "\n")


def _replace_updated(line: str, stamp: str) -> str:
    head, _, tail = line.partition("updated:")
    rest = tail.strip()
    # "updated: 2026-12-19 14:50" possibly followed by more fields after two spaces
    parts = rest.split("  ", 1)
    return f"{head}updated: {stamp}" + (f"  {parts[1]}" if len(parts) > 1 else "")


def is_closed(path: Path) -> bool:
    st = state.parse_status(path.read_text()) if path.is_file() else {}
    return st.get("phase") == "done" and st.get("waiting on") == "nothing" and st.get("ask") == "none"
