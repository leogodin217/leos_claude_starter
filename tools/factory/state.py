"""Factory state on disk: who the session is, its heartbeat, its status, decisions and answers.

Two writers, never the same file:
- the session (the model) rewrites `<status_dir>/<name>.md` with "key: value" lines;
- the hooks write `<state_dir>/beats/<name>.json`, so liveness never depends on the model remembering.

Everything here is a read or an atomic rewrite, so any step can be repeated safely.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from . import plans as _plans
from . import questions, turns
from . import words as plain
from .config import Config

# ---------------------------------------------------------------- files


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path)


def write_text(path: Path, text: str) -> None:
    """Replace a file atomically (temp file in the same folder, then rename), keeping its mode."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.chmod(tmp, path.stat().st_mode & 0o777 if path.exists() else 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------- identity


CONTROL_PREFIX = "control-"
"""Control of plan P is the session named control-P (design D11): beats and the identity cache are per name."""


@dataclass
class Identity:
    name: str
    role: str  # "worker" or "control"

    @property
    def plan(self) -> str | None:
        """The plan a control session controls (from its name control-<P>); None for a worker."""
        if self.role == "control" and self.name.startswith(CONTROL_PREFIX):
            return self.name[len(CONTROL_PREFIX):]
        return None


def _tmux_session_name() -> str | None:
    if not os.environ.get("TMUX"):
        return None
    cmd = ["tmux", "display-message", "-p"]
    if os.environ.get("TMUX_PANE"):
        cmd += ["-t", os.environ["TMUX_PANE"]]
    try:
        out = subprocess.run(cmd + ["#S"], capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout.strip() or None


def identify(cfg: Config, session_id: str | None) -> Identity | None:
    """The factory session this process belongs to, or None for any other session.

    In order (design D11): the answer cached per Claude session id (so tmux is asked once per session, and
    the `/control` marker holds); `$FACTORY_ROLE=control` with `$FACTORY_PLAN` (control of that plan);
    `$FACTORY_SESSION`; a tmux session called `<tmux_prefix><name>`. A name `control-<P>` has the control
    role unless `$FACTORY_ROLE` says otherwise.
    """
    cache = cfg.ids_dir / session_id if session_id else None
    if cache is not None:
        try:
            line = cache.read_text().strip()
            if line == "-":
                return None
            name, role = line.split("\t")
            return Identity(name, role)
        except (OSError, ValueError):
            pass

    env_role = os.environ.get("FACTORY_ROLE")
    name = None
    if env_role == "control" and os.environ.get("FACTORY_PLAN"):
        name = CONTROL_PREFIX + os.environ["FACTORY_PLAN"]
    name = name or os.environ.get("FACTORY_SESSION")
    if not name:
        tmux = _tmux_session_name()
        if tmux and tmux.startswith(cfg.tmux_prefix):
            name = tmux[len(cfg.tmux_prefix):]
    ident = None
    if name:
        role = env_role or (
            "control" if is_control(cfg, name) else "worker"
        )
        ident = Identity(name, role)

    if cache is not None:
        _cache_identity(cache, ident)
    return ident


def _cache_identity(cache: Path, ident: Identity | None) -> None:
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(f"{ident.name}\t{ident.role}\n" if ident else "-\n")
    except OSError:
        pass


def control_args(prompt: str) -> list[str] | None:
    """The words after `/control` when the prompt invokes it, typed or as Claude Code's expanded command tags;
    None otherwise."""
    if re.search(r"<command-name>/?control</command-name>", prompt):
        a = re.search(r"<command-args>(.*?)</command-args>", prompt, re.S)
        rest = a.group(1) if a else ""
    elif m := re.match(r"\s*/control(?=\s|$)(.*)", prompt, re.S):
        rest = m.group(1)
    else:
        return None
    return rest.split()


def mark_control(cfg: Config, session_id: str | None, prompt: str) -> Identity | None:
    """On the prompt `/control [plan]`, record this session as control of that plan (or of the only controlled
    plan when none is named) and return its identity; None for any other prompt, a worker
    (`$FACTORY_ROLE=worker`), a trial (`--dry-run`: it acts as nobody's control), or a plan that does not
    resolve. The identity cache keeps it for the session."""
    args = control_args(prompt or "")
    if args is None or "--dry-run" in args or not session_id or os.environ.get("FACTORY_ROLE") == "worker":
        return None
    words = [w for w in args if not w.startswith("-")]
    try:
        plan = cfg.plan(words[0] if words else None)
    except _plans.PlanError:
        return None
    ident = Identity(CONTROL_PREFIX + (plan.short_name or plan.slug), "control")
    _cache_identity(cfg.ids_dir / session_id, ident)
    return ident


def of_event(cfg: Config, event: dict) -> tuple[Identity | None, bool]:
    """(the session a hook's event comes from, whether it takes its plan over: `/control [plan]` was typed).

    `/clear` ends the control role, however the session came by it: the new conversation does not hold the skill.
    The identity cache keeps that for the new session id, until `/control` is typed there."""
    sid = event.get("session_id")
    if event.get("hook_event_name") == "UserPromptSubmit":
        if ident := mark_control(cfg, sid, event.get("prompt") or ""):
            return ident, True
    ident = identify(cfg, sid)
    if ident and ident.role == "control" and event.get("source") == "clear" and sid:
        _cache_identity(cfg.ids_dir / sid, None)
        return None, False
    return ident, False


# ---------------------------------------------------------------- processes


def _stat(pid: int) -> list[str] | None:
    try:
        raw = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    # comm may contain spaces; it is wrapped in the last parentheses.
    head, _, tail = raw.rpartition(")")
    return [head.split("(", 1)[1]] + tail.split()


def claude_pid(start: int | None = None) -> tuple[int | None, str | None]:
    """Walk up from `start` (default: our parent) to the Claude Code process.

    Returns its pid and start time, so a reader can tell a live process from a reused pid.
    """
    pid = start or os.getppid()
    while True:
        st = _stat(pid)
        if st is None:
            return None, None
        comm = st[0]
        if comm.startswith("tmux"):
            return None, None  # the server keeps the command line it was started with, often a session's
        if comm == "claude" or re.search(r"(^|/)claude(\s|$)", _cmdline(pid)):
            return pid, st[20]  # field 22 of /proc/pid/stat: start time
        ppid = int(st[2])
        if ppid <= 1:
            return None, None
        pid = ppid


def calling_session(cfg: Config) -> str | None:
    """The Claude session this command runs in, from the processes above it: its name by heartbeat, environment or
    tmux, or "unnamed session"; None when no Claude process is above."""
    pid, started = claude_pid()
    if pid is None:
        return None
    for p in cfg.beats_dir.glob("*.json"):
        beat = read_json(p) or {}
        if beat.get("pid") == pid and beat.get("pid_started") == started:
            return p.stem
    ident = identify(cfg, None)
    return ident.name if ident else "unnamed session"


def pid_alive(pid: int | None, started: str | None) -> bool | None:
    if not pid:
        return None
    st = _stat(pid)
    if st is None or st[1] in "ZX":  # a zombie keeps its entry until its parent looks
        return False
    return started is None or st[20] == started


def start_time(pid: int) -> str | None:
    """When the process started, in the form `pid_alive` compares."""
    st = _stat(pid)
    return st[20] if st else None


def pid_stopped(pid: int) -> bool:
    """Stopped by Ctrl-Z or a signal: there, and doing nothing."""
    st = _stat(pid)
    return st is not None and st[1] in "Tt"


def _children_map() -> dict[int, list[int]]:
    """ppid -> child pids, from one pass over /proc."""
    out: dict[int, list[int]] = {}
    for d in Path("/proc").iterdir():
        if d.name.isdigit() and (st := _stat(int(d.name))):
            out.setdefault(int(st[2]), []).append(int(d.name))
    return out


def _cmdline(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace").strip()
    except OSError:
        return ""


def _started_epoch(pid: int) -> float | None:
    st = _stat(pid)
    if not st:
        return None
    try:
        btime = next(int(l.split()[1]) for l in Path("/proc/stat").read_text().splitlines() if l.startswith("btime"))
    except (OSError, StopIteration, ValueError):
        return None
    return btime + int(st[20]) / os.sysconf("SC_CLK_TCK")


def background_shells(pid: int | None, children: dict[int, list[int]],
                      watchers: frozenset[int] = frozenset()) -> tuple[list[tuple[str, float]], list[tuple[str, float]]]:
    """Bash calls of this Claude process still running: (command, started epoch), oldest first; apart from them those that
    run nothing but one of `watchers` (the pids of live `factory watch` processes), which wait for as long as it takes.

    Claude Code runs each Bash call, background ones included, as a child
    `bash -c source ~/.claude/shell-snapshots/...`; the command itself is that shell's child.
    """
    def only_watches(p: int) -> bool:
        below = children.get(p, [])
        return p in watchers or bool(below) and all(map(only_watches, below))

    out, watching = [], []
    for c in children.get(pid or -1, []):
        cmd = _cmdline(c)
        if "shell-snapshots" not in cmd:
            continue  # MCP servers and other helpers
        grand = sorted(children.get(c, []), key=only_watches)  # a command beside a watcher is the one to show
        shown = _cmdline(grand[0]) if grand else "shell"
        (watching if only_watches(c) else out).append((shown[:160], _started_epoch(c) or time.time()))
    return sorted(out, key=lambda x: x[1]), sorted(watching, key=lambda x: x[1])


# ---------------------------------------------------------------- watchers (design D11)


def register_watcher(cfg: Config, plan: str | None, now: float | None = None) -> Path:
    """Register this process as a running `factory watch` for `plan` (None: every plan) in
    `<state_dir>/watchers/<pid>.json`, with the Claude process it runs in: its end wakes that one and no other. The
    caller removes the file when it stops. Files of watchers no longer alive (killed, so they could not remove theirs)
    are removed here."""
    for w in _watcher_files(cfg):
        if not w[1]:
            w[0].unlink(missing_ok=True)
    pid = os.getpid()
    st = _stat(pid)
    path = cfg.watchers_dir / f"{pid}.json"
    claude, claude_started = claude_pid()
    write_json(path, {"pid": pid, "pid_started": st[20] if st else None, "plan": plan, "claude": claude,
                      "claude_started": claude_started, "since": time.time() if now is None else now})
    return path


def _watcher_files(cfg: Config) -> list[tuple[Path, dict | None]]:
    """(file, record) per registered watcher; record None when it is no longer alive."""
    out = []
    for p in sorted(cfg.watchers_dir.glob("*.json")) if cfg.watchers_dir.is_dir() else []:
        w = read_json(p)
        alive = bool(w) and pid_alive(w.get("pid"), w.get("pid_started")) is True
        out.append((p, w if alive else None))
    return out


def live_watchers(cfg: Config, plan: str | None = None) -> list[dict]:
    """Watchers alive (pid and start time); with `plan`, those that wake its control on it: for the plan or unfiltered, and
    run by the process that holds the plan. One left by a dead or a replaced control wakes nobody who could act."""
    return [w for _, w in _watcher_files(cfg) if w and (plan is None or w.get("plan") in (None, plan) and
                                                       wakes_control(cfg, plan, w.get("claude"), w.get("claude_started")))]


# ---------------------------------------------------------------- wakes (design D11, amended 2026-12-20)


def stamp_woke(cfg: Config, plan: str, now: float | None = None) -> None:
    """A watcher of `plan` exited on a change: control must run `factory wake --plan <plan>` before its turn ends."""
    write_json(cfg.woke_dir / f"{plan}.json", {"at": time.time() if now is None else now})


def unread_wake(cfg: Config, plan: str) -> tuple[float, float | None] | None:
    """(when the plan's watcher last woke, when its last wake ran or None) while the watcher's wake is newer than
    the last `factory wake`; None when every wake was read."""
    woke = (read_json(cfg.woke_dir / f"{plan}.json") or {}).get("at")
    read = (read_json(cfg.wakes_dir / f"{plan}.json") or {}).get("at")
    if woke is None or (read is not None and read >= woke):
        return None
    return woke, read


def nudged(cfg: Config, plan: str, session_id: str | None) -> dict:
    """What this control session was already told, once each: `wake`, the woke stamp the watch guard blocked for; while
    a gap in watching lasts, `gap` (the guard blocked for it) and `rung` (the listener rang for it)."""
    rec = read_json(cfg.nudges_dir / f"{plan}.json") or {}
    return rec if rec.get("session_id") == session_id else {"session_id": session_id}


def nudge(cfg: Config, plan: str, session_id: str | None, **told) -> None:
    write_json(cfg.nudges_dir / f"{plan}.json", {**nudged(cfg, plan, session_id), **told})


def close_gap(cfg: Config, plan: str) -> None:
    """The plan is watched, or needs no watcher: the next gap is a new one."""
    path = cfg.nudges_dir / f"{plan}.json"
    rec = read_json(path) or {}
    if "gap" in rec or "rung" in rec:
        write_json(path, {k: v for k, v in rec.items() if k not in ("gap", "rung")})


# ---------------------------------------------------------------- heartbeat

EVENT_STATE = {
    "SessionStart": "idle",
    "UserPromptSubmit": "working",
    "PreToolUse": "in-tool",
    "PostToolUse": "working",
    "PostToolUseFailure": "working",
    "Stop": "idle",
    "StopFailure": "idle",
    "Interrupt": "idle",
    "Notification": "needs-input",
    "SessionEnd": "ended",
}
NEWS = ("auth_success", "quota_auto_resume_fired")
"""Notifications that ask nobody anything."""
OF_TOOLS = ("PreToolUse", "PostToolUse", "PostToolUseFailure")
TURN_ENDS = ("Stop", "StopFailure", "Interrupt", "SessionEnd")


def _tool_summary(tool: str | None, tool_input: dict | None) -> str | None:
    if not tool:
        return None
    detail = ""
    if isinstance(tool_input, dict):
        for key in ("command", "description", "file_path", "pattern", "prompt"):
            if tool_input.get(key):
                detail = str(tool_input[key]).splitlines()[0]
                break
    return f"{tool}: {detail[:160]}" if detail else tool


def _is_idle_prompt(event: dict) -> bool:
    kind = str(event.get("notification_type") or "")
    if kind:
        return kind == "idle_prompt"
    return "waiting for your input" in str(event.get("message") or "").lower()


def control_beat(cfg: Config, plan: str) -> dict | None:
    """The heartbeat of the plan's control. It is also the record of which session that is: the one that typed
    `/control P` last, until it ends or its process dies; then the next one with the role that does something."""
    return read_json(cfg.beats_dir / f"{CONTROL_PREFIX}{plan}.json")


def wakes_control(cfg: Config, plan: str, pid: int | None, started: str | None) -> bool:
    """Whether a background task that ends in this Claude process wakes the plan's control: the process lives and holds the
    plan, or no control of it was ever seen."""
    beat = control_beat(cfg, plan)
    return bool(pid_alive(pid, started)) and (not beat or (beat.get("pid"), beat.get("pid_started")) == (pid, started))


def not_its_control(cfg: Config, plan: str) -> str | None:
    """Why this command may not mark the plan's answers as read: a live session elsewhere is its control, and would never
    hear of them. None when it may."""
    beat = control_beat(cfg, plan)
    if not held_by_another(beat, None, *claude_pid()):
        return None
    return (f"the control of plan {plan} is another session (pid {beat['pid']}, in {beat.get('cwd')}), and what waits for it "
            "is not marked as read from here. If this session was its control, that one took over: do nothing more for "
            "the plan")


def held_by_another(beat: dict | None, session_id: str | None, pid: int | None, started: str | None) -> bool:
    """Whether a session in another live process holds the plan of this control heartbeat."""
    return bool(beat and beat.get("session_id") not in (None, session_id) and beat.get("state") != "ended"
                and (beat.get("pid"), beat.get("pid_started")) != (pid, started)
                and pid_alive(beat.get("pid"), beat.get("pid_started")))


@contextlib.contextmanager
def _control_lock(cfg: Config):
    """Around every change of a control's heartbeat: two sessions write there, and an older one's event under way must not
    undo a takeover. Not re-entrant."""
    cfg.beats_dir.mkdir(parents=True, exist_ok=True)
    with open(cfg.beats_dir / "control.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


NOW_CONTROLS = "its session is "
"""Begins the end_reason of a control whose session took another plan."""


def _leave_plans(cfg: Config, reason: str, now: float, but_name: str | None = None, but_session: str | None = None) -> None:
    """This Claude process no longer controls any plan, except as `but_name` or in the conversation `but_session`."""
    pid, started = claude_pid()
    for p in cfg.beats_dir.glob(f"{CONTROL_PREFIX}*.json") if pid else []:
        beat = read_json(p) or {}
        if p.stem != but_name and (but_session is None or beat.get("session_id") != but_session) \
                and (beat.get("pid"), beat.get("pid_started")) == (pid, started) and beat.get("state") != "ended":
            write_json(p, {**beat, "state": "ended", "end_reason": reason, "at": now})


def start_conversation(cfg: Config, event: dict) -> None:
    """At SessionStart: whatever another conversation of this process controlled has ended. Its SessionEnd said so before,
    unless that hook did not get to run: Claude Code gives it little time."""
    if event.get("hook_event_name") == "SessionStart" and event.get("session_id"):
        with _control_lock(cfg):
            _leave_plans(cfg, event.get("source") or "", time.time(), but_session=event["session_id"])


def record_beat(cfg: Config, ident: Identity, event: dict, now: float | None = None, takes_over: bool = False) -> dict:
    """Fold one hook event into the session's beat file and return it (`_record_beat`); a control's under its lock."""
    with _control_lock(cfg) if ident.role == "control" else contextlib.nullcontext():
        return _record_beat(cfg, ident, event, time.time() if now is None else now, takes_over)


def _record_beat(cfg: Config, ident: Identity, event: dict, now: float, takes_over: bool) -> dict:
    """A control's beat takes events of the session that holds the plan only (`control_beat`); `takes_over`: this event
    makes the session that one.

    `turn_started`: when the turn under way began; None once its end was told; missing while no hook saw its start.
    `prompt_id`: the prompt that turn began with. One typed into a turn under way carries the same id.
    `cut_short`: how the last turn ended when it failed or was interrupted (`turns.cut_short`), until the session works again."""
    path = cfg.beats_dir / f"{ident.name}.json"
    beat = read_json(path) or {}
    name = event.get("hook_event_name", "")
    pid, started = claude_pid()
    new_session = beat.get("session_id") != event.get("session_id")
    if ident.role == "control" and takes_over:
        _leave_plans(cfg, f"{NOW_CONTROLS}{ident.name} now", now, but_name=ident.name)
    elif ident.role == "control" and new_session and (
            held_by_another(beat, event.get("session_id"), pid, started)
            # the end of the conversation before `/clear`, told after the new one took over
            or name == "SessionEnd" and beat.get("state", "ended") != "ended"):
        return beat
    prompt = event.get("prompt_id")
    if name in ("StopFailure", "Interrupt") and (event.get("agent_id") or not new_session and beat.get("turn_started")
                                                 and prompt and beat.get("prompt_id") not in (None, prompt)):
        return beat  # of a helper; or told late, and the next turn is under way already
    cut = None if new_session else beat.get("cut_short")
    if cut and (event.get("agent_id") or name in OF_TOOLS and prompt and prompt == cut["prompt"]):
        # a helper of the session goes on, or a command that ran beside: the turn stays cut short
        if name in OF_TOOLS and beat.get("state") == "needs-input":
            beat["state"] = "idle"  # what the helper asked was answered
        beat["at"] = now
        write_json(path, beat)
        return beat
    # Events not listed (SubagentStop: internal agents also stop after the turn ends) keep the state.
    state = EVENT_STATE.get(name, beat.get("state", "working"))
    if name == "Notification" and _is_idle_prompt(event):
        state = "idle"  # "waiting for your input" after a minute idle is not a question
    elif name == "Notification" and event.get("notification_type") in NEWS:
        state = beat.get("state", state)
    compacted = name == "SessionStart" and event.get("source") == "compact" and not new_session
    if compacted:
        state = beat.get("state", state)  # the conversation was shortened, mostly in the middle of a turn

    if ident.role == "control" and held_by_another(beat, event.get("session_id"), pid, started):
        # a new control of the plan takes over (D1); orient names the older one so the owner can close it
        beat["previous"] = {k: beat.get(k) for k in ("session_id", "pid", "pid_started", "cwd", "at")}
    # The process is the one this event came from, read at every event: a session resumed in a new process keeps
    # its session id, and an old pid would show it dead.
    if pid or new_session:
        beat.update(pid=pid, pid_started=started)

    if new_session:
        beat.pop("turn_started", None)
    if name in TURN_ENDS or name == "SessionStart" and not compacted:
        beat["turn_started"] = None
    elif name == "UserPromptSubmit":
        if not beat.get("turn_started") or not prompt or beat.get("prompt_id") != prompt:
            beat.update(turn_started=now, prompt_id=prompt)
    elif name in OF_TOOLS and beat.get("turn_started", now) is None:
        beat.update(turn_started=now, prompt_id=prompt)  # it works again and no prompt was told: a hook refused its end
    if name in (*TURN_ENDS, *OF_TOOLS, "UserPromptSubmit") or name == "SessionStart" and not compacted or new_session:
        beat["cut_short"] = turns.cut_short(event, now)
    elif cut and (cut["kind"] == turns.LOGIN and event.get("notification_type") == "auth_success"
                  or cut["kind"] == turns.REFUSED and compacted):  # what it lacked was done
        beat["cut_short"] = None

    beat.update(
        session=ident.name,
        role=ident.role,
        plan=ident.plan or os.environ.get("FACTORY_PLAN") or beat.get("plan"),
        session_id=event.get("session_id"),
        transcript=event.get("transcript_path"),
        cwd=event.get("cwd"),
        event=name,
        state=state,
        at=now,
    )
    if name == "PreToolUse":
        beat["tool"] = _tool_summary(event.get("tool_name"), event.get("tool_input"))
        beat["tool_started"] = now
    elif name in ("PostToolUse", "PostToolUseFailure", "UserPromptSubmit", *TURN_ENDS):
        beat["tool"] = None
        beat["tool_started"] = None
    if name == "Notification":
        beat["message"] = event.get("message")
        beat["notification_type"] = event.get("notification_type")
    elif name in ("UserPromptSubmit", "StopFailure", "Interrupt", *OF_TOOLS):
        beat["message"] = None
    if name == "SessionEnd":
        beat["end_reason"] = event.get("reason")
    write_json(path, beat)
    return beat


# ---------------------------------------------------------------- the quiet switch

# Machine-level, like the gate that reads it: while the file exists, the gate admits one parallel
# suite at a time at 6 workers (tools/factory/gate).
QUIET = Path(os.environ.get("FACTORY_QUIET", "~/.local/state/factory/quiet")).expanduser()


def set_quiet(on: bool) -> None:
    if not on:
        QUIET.unlink(missing_ok=True)
    elif not QUIET.exists():  # a second "on" keeps the first one's time
        QUIET.parent.mkdir(parents=True, exist_ok=True)
        QUIET.touch()


def quiet() -> dict | None:
    """{"since": <time>} while the machine is quiet, else None. The file's existence is the switch."""
    try:
        return {"since": QUIET.stat().st_mtime}
    except FileNotFoundError:
        return None


# ---------------------------------------------------------------- errors and checks

# Machine-level, so a hook can record that it could not even load the project config.
ERRORS = Path(os.environ.get("FACTORY_ERRORS", "~/.local/state/factory/errors.json")).expanduser()


def record_error(source: str, message: str, now: float | None = None) -> None:
    """Remember a hook's failure. The same message again only bumps its count and time."""
    now = time.time() if now is None else now
    try:
        data = read_json(ERRORS) or {}
        key = f"{source}: {message}"[:300]
        e = data.get(key) or {"source": source, "message": message[:300], "first": now, "count": 0}
        e["last"] = now
        e["count"] += 1
        data[key] = e
        write_json(ERRORS, data)
    except Exception:
        pass


def recent_errors(within_hours: float = 24, now: float | None = None) -> list[dict]:
    now = time.time() if now is None else now
    data = read_json(ERRORS) or {}
    return sorted((e for e in data.values() if now - e.get("last", 0) < within_hours * 3600),
                  key=lambda e: -e["last"])


def check(cfg: Config) -> list[str]:
    """Problems that would make the factory blind or a guard silently absent."""
    from . import config as _config
    from . import installed
    problems = installed.problems()
    try:
        _config.load(cfg.path)
    except _config.ConfigError as exc:
        problems.append(f"config does not load (hooks are allowing everything): {exc}")
    from .guards import CHECKS
    for i, rule in enumerate(cfg.guard, 1):
        if bool(rule.pattern) == bool(rule.check):
            problems.append(f"guard rule {i} needs a pattern or a check (one of them), so it never blocks")
        elif rule.check and rule.check not in CHECKS:
            problems.append(f"guard rule {i} names no known check ({rule.check!r}; known: "
                            f"{', '.join(sorted(CHECKS))}), so it never blocks")
        elif rule.pattern:
            try:
                re.compile(rule.pattern)
            except re.error as exc:
                problems.append(f"guard rule {i} is not a valid pattern, so it never blocks: {exc}")
    for d, _ in cfg.status_folders():
        if not d.is_dir():
            problems.append(f"status folder missing: {d}")
    for f, _ in cfg.decision_files():
        if not f.is_file():
            problems.append(f"decisions file missing: {f}")
    if cfg.plans_dir and not cfg.plans_dir.is_dir():
        problems.append(f"plans folder missing: {cfg.plans_dir}")
    problems += _plans.control_check(cfg.notes(cfg.plans_dir))
    if cfg.policy and not cfg.policy.is_file():
        problems.append(f"policy file missing: {cfg.policy}")
    if cfg.nightly is not None:
        from .nightly import problems as nightly_problems
        problems += nightly_problems(cfg.nightly)
    if cfg.comparison is not None:
        from . import gates
        problems += [f"comparison: there is no {c}" for c in cfg.comparison.command if c.startswith("/") and not Path(c).exists()]
        problems += gates.closed_unsettled(cfg)
    for e in recent_errors():
        problems.append(f"{e['source']} failed {e['count']}x, last {datetime.fromtimestamp(e['last']):%Y-%m-%d %H:%M}: {e['message']}")
    return problems


# ---------------------------------------------------------------- status files

_FIELD = re.compile(r"([a-z][a-z ]{0,24}):\s")


def parse_status(text: str) -> dict[str, str]:
    """Parse "key: value" lines; one line may hold several fields split by 2+ spaces."""
    out: dict[str, str] = {}
    last = None
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = re.split(r"\s{2,}(?=[a-z][a-z ]{0,24}:\s)", line.strip())
        m0 = _FIELD.match(parts[0])
        if not m0 and last:  # a continuation line
            out[last] += " " + line.strip()
            continue
        for part in parts:
            m = _FIELD.match(part)
            if m:
                last = m.group(1).strip()
                out[last] = part[m.end():].strip()
    return out


def _tmux_sessions(prefix: str) -> set[str]:
    try:
        out = subprocess.run(
            ["tmux", "list-sessions", "-F", "#S"], capture_output=True, text=True, timeout=3
        )
    except (OSError, subprocess.TimeoutExpired):
        return set()
    return {s[len(prefix):] for s in out.stdout.split() if s.startswith(prefix)}


def _screen_tail(prefix: str, name: str, lines: int = 40) -> str:
    try:
        out = subprocess.run(
            ["tmux", "capture-pane", "-p", "-t", f"{prefix}{name}", "-S", f"-{lines}"],
            capture_output=True, text=True, timeout=3,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return out.stdout


@dataclass
class Session:
    name: str
    status: dict[str, str] = field(default_factory=dict)
    status_mtime: float | None = None
    beat: dict | None = None
    source: str = ""
    in_tmux: bool = False
    liveness: str = "unknown"
    detail: str = ""
    plan: str | None = None   # its launch record's plan, else its beat's, else the plan whose folder holds its status
    background: tuple[str, float] | None = None  # its oldest Bash call still running after its turn: (command, started)
    watching: bool = False    # its turn is over and nothing of it runs but its `factory watch`
    stopped: dict | None = None  # its last turn failed or was interrupted, and nothing began since (`turns.view`)
    lead: str | None = None   # the worker session that started it, from its launch record


_TRUST = re.compile(r"trust (this|the files in this) (folder|repository|directory|project|workspace)", re.I)
TRUST_ASKED = "Claude Code asks whether to trust this folder; the owner must answer it in its terminal"


def asks_trust(screen: str) -> bool:
    """The screen stands at Claude Code's question whether to trust the folder. Nobody but the owner answers it."""
    return bool(_TRUST.search(screen)) and "No, exit" in screen


_BUSY = re.compile(r"\b(agents?|tests?|gate|make|checks?|suite|runs?|build)\b", re.I)


def _ends_with_message(screen: str, words: str) -> bool:
    """The last thing in the conversation on this screen is a message of Claude Code's own that says `words`: behind its
    mark, first or after a " · ", as in "∷ Please run /login · API Error: 401 …" or "  ⎿  Not logged in · Please run
    /login" (2.1.358). While a session works its spinner line stands last, and a prompt or a message comes after."""
    lines = screen.splitlines()
    box = [i for i, line in enumerate(lines) if line.startswith("─" * 10)][-2:]  # around the input box
    talk = lines[:box[0]] if len(box) == 2 else lines
    last = max((i for i, line in enumerate(talk) if line[:1].strip()), default=0)  # what belongs to it is indented
    if any(re.match(r"\s+⎿\s+Interrupted\b", line) for line in talk[last:]):
        return False  # by Esc, in the middle of what stands above
    own = re.compile(r"(?:[^\w\s❯]|  ⎿)\s+(?:.* · )?" + re.escape(words))
    return any(own.match(line) for line in talk[last:])


def liveness(cfg: Config, beat: dict | None, in_tmux: bool, screen: str, now: float,
             shells: list[tuple[str, float]] | None = None,
             status: dict | None = None, status_mtime: float | None = None,
             watching_since: float | None = None) -> tuple[str, str]:
    """Classify a session: what its heartbeat, its processes and its status say, then its screen.

    The words of `screen_patterns` count when Claude Code itself says them at the end of a turn that never ended properly,
    and otherwise only when the session gives no sign of life: it may just be reading or writing them."""
    live, detail = _liveness(cfg, beat, in_tmux, screen, now, shells, status, status_mtime, watching_since)
    shown = [p for p in cfg.screen_patterns if p and p in screen]
    if shown and live in ("stale", "no heartbeat"):
        return "blocked", f"screen shows {shown[0]!r}; {detail}"
    turn_ended = beat is not None and beat.get("turn_started", now) is None
    if live not in ("ended", "dead", "not running", "needs input") and not turn_ended:
        for words in shown:
            if _ends_with_message(screen, words):
                return "blocked", f"screen shows {words!r}"
    return live, detail


def _liveness(cfg: Config, beat: dict | None, in_tmux: bool, screen: str, now: float,
              shells: list[tuple[str, float]] | None, status: dict | None, status_mtime: float | None,
              watching_since: float | None) -> tuple[str, str]:
    """A turn that failed is *paused* when Claude Code goes on by itself, and else *blocked*, whatever else still runs. One
    that was interrupted leaves the session idle, and its status file then tells of the turn before.

    A session whose turn has ended can still be busy: a Bash call running in the background (seen as a child shell of
    its process), or a background agent (only its status says so). Its `factory watch` (`watching_since`) is no such call:
    it never runs too long, and says nothing about a turn under way."""
    # asked before the first hook runs: what a heartbeat says is then of an earlier session of the name
    if in_tmux and asks_trust(screen) and (beat is None or beat.get("state") == "ended" or not
                                           pid_alive(beat.get("pid"), beat.get("pid_started"))):
        return "needs input", TRUST_ASKED
    if beat is None:
        return ("no heartbeat", "running in tmux; hooks not reporting") if in_tmux else ("not running", "")
    state = beat.get("state")
    if state == "ended":
        return "ended", beat.get("end_reason") or ""
    alive = pid_alive(beat.get("pid"), beat.get("pid_started"))
    if alive is False:
        return "dead", f"process {beat.get('pid')} is gone; last event {beat.get('event')}"
    age = (now - beat.get("at", now)) / 60
    if state == "needs-input":
        return "needs input", beat.get("message") or ""
    stopped = turns.view(beat, now)
    if stopped and stopped["how"] == turns.FAILED:
        said = beat["cut_short"]["said"] if stopped["what"] in (turns.OTHER[0], turns.FAILURES[turns.REFUSED][0]) else ""
        return "paused" if stopped["goes_on"] else "blocked", turns.in_words(stopped) + (f" ({said})" if said else "")
    also = f"; {turns.in_words(stopped)}" if stopped else ""
    if state == "in-tool":
        ran = (now - (beat.get("tool_started") or now)) / 60
        if ran > cfg.tool_budget_minutes:
            return "long tool", f"{beat.get('tool')} for {ran:.0f} min"
        return "in tool", f"{beat.get('tool')} for {ran:.0f} min"
    if state in ("idle", "working") and shells:
        cmd, started = shells[0]
        ran = (now - started) / 60
        more = f" (+{len(shells) - 1} more)" if len(shells) > 1 else ""
        if ran > cfg.tool_budget_minutes:
            return "long tool", f"background {cmd} for {ran:.0f} min{more}"
        return "background", f"{cmd} for {ran:.0f} min{more}{also}"
    waiting = (status or {}).get("waiting on", "")
    fresh = status_mtime is not None and now - status_mtime < cfg.tool_budget_minutes * 60
    if state in ("idle", "working") and not stopped and fresh and _BUSY.search(waiting) and "control" not in waiting.lower():
        return "background", f"per its status: waiting on {waiting}"
    if state == "working" and age > cfg.stale_minutes:
        return "stale", f"no event for {age:.0f} min"
    if state == "idle" and watching_since:
        return "background", f"its watcher for {(now - watching_since) / 60:.0f} min{also}"
    if state == "idle":
        return "idle", f"for {age:.0f} min{also}"
    return "working", f"last event {age:.0f} min ago"


# States control must look at. "no heartbeat" is left out: until the hooks are registered it is
# every session's state; it shows as a warning, not an alarm.
ATTENTION = {"blocked", "dead", "long tool", "stale", "needs input"}


# What only the owner can end, whoever leads the session: a login, credit, the trust question.
OWNERS = {"blocked", "needs input"}


def sessions(cfg: Config, now: float | None = None, screens: bool = True) -> list[Session]:
    now = time.time() if now is None else now
    found: dict[str, Session] = {}
    for d, plan in cfg.status_folders():
        for p in d.glob("*.md") if d.is_dir() else []:
            try:
                mtime = p.stat().st_mtime
                s = found.setdefault(p.stem, Session(p.stem))
                if s.status_mtime and s.status_mtime >= mtime:
                    continue  # the same name in two folders: the newer file wins
                s.status = parse_status(p.read_text())
                s.status_mtime = mtime
                s.source = d.parent.name if d.name == "status" else d.name
                s.plan = plan
            except OSError:
                pass
    if cfg.beats_dir.is_dir():
        for p in cfg.beats_dir.glob("*.json"):
            s = found.setdefault(p.stem, Session(p.stem))
            s.beat = read_json(p)
            s.plan = (s.beat or {}).get("plan") or s.plan
    live = _tmux_sessions(cfg.tmux_prefix)
    for name in live:
        found.setdefault(name, Session(name)).in_tmux = True
    for s in found.values():
        rec = read_json(cfg.state_dir / "sessions" / f"{s.name}.json")
        if rec and rec.get("plan"):
            s.plan = rec["plan"]
            s.lead = rec.get("lead")
    children: dict[int, list[int]] | None = None
    watchers = frozenset(w["pid"] for _, w in _watcher_files(cfg) if w)
    for s in found.values():
        screen = _screen_tail(cfg.tmux_prefix, s.name) if (screens and s.in_tmux) else ""
        shells, watching = [], []
        if s.beat and s.beat.get("state") in ("idle", "working") and pid_alive(s.beat.get("pid"), s.beat.get("pid_started")):
            children = _children_map() if children is None else children
            shells, watching = background_shells(s.beat.get("pid"), children, watchers)
        s.background = next(iter(shells + watching), None)
        s.watching = bool(watching) and not shells and s.beat["state"] == "idle"
        s.liveness, s.detail = liveness(cfg, s.beat, s.in_tmux, screen, now, shells, s.status, s.status_mtime,
                                        watching[0][1] if watching else None)
        s.stopped = turns.view(s.beat, now) if s.liveness not in ("ended", "dead") else None
    return sorted(found.values(), key=lambda s: -(s.status_mtime or (s.beat or {}).get("at") or 0))


def is_running(s: Session) -> bool:
    """The session's process is (as far as we can tell) still there."""
    if s.beat is not None:
        return s.liveness not in ("ended", "dead", "not running")
    return s.in_tmux


def led(sess: list[Session]) -> set[str]:
    """The sessions that another worker started and looks after. Once that one no longer runs, they are control's."""
    running = {s.name for s in sess if is_running(s)}
    return {s.name for s in sess if s.lead in running}


def is_current(s: Session, now: float, days: float = 2) -> bool:
    """Live, or touched recently: what a status view shows by default. A state that needs attention keeps a
    session shown, except "dead" out of tmux: its process is gone, and after `days` it is history, not a
    problem (a forge session killed without its last event stayed red on the page for days)."""
    if s.in_tmux or (s.liveness in ATTENTION and s.liveness != "dead"):
        return True
    latest = max(s.status_mtime or 0, (s.beat or {}).get("at") or 0)
    return now - latest < days * 86400


# ---------------------------------------------------------------- decisions

_DECISION = re.compile(r"^- (\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2})?)\s+(.*)")


def decisions(cfg: Config, limit: int = 50) -> list[dict]:
    """Rulings, newest first. One per "- <date> <text>" line in the decisions file."""
    out: list[dict] = []
    for f, plan in cfg.decision_files():
        if not f.is_file():
            continue
        label = f.parent.name
        last = None
        for line in f.read_text().splitlines():
            m = _DECISION.match(line)
            if m:
                last = {"at": m.group(1), "text": m.group(2), "source": label, "plan": plan}
                out.append(last)
            elif line.startswith("  ") and last:
                last["text"] += " " + line.strip()
            else:
                last = None
    for a in answers(cfg):
        out.append({
            "at": datetime.fromtimestamp(a["at"]).strftime("%Y-%m-%d %H:%M"),
            "text": f"{questions.answered_by(a)} {a['session']}: {a['answer']} (asked: {a['ask']})",
            "source": "answer", "plan": a.get("plan"),
        })
    out.sort(key=lambda d: d["at"], reverse=True)
    return out[:limit]


# ---------------------------------------------------------------- asks and answers


class AskError(Exception):
    """A question that cannot be asked, answered or closed; `state` is the question's, None when there is none, and
    `problems` names each thing that is wrong."""

    def __init__(self, message: str, state: str | None = None, problems: list[str] | None = None):
        super().__init__(message)
        self.state = state
        self.problems = problems or [message]


@contextlib.contextmanager
def asks_lock(cfg: Config):
    """Held around every read-then-write of asks, answers and rulings, so an answer written meanwhile is not
    overwritten. Not re-entrant."""
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    with open(cfg.state_dir / "asks.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def is_control(cfg: Config, session: str) -> bool:
    return session in cfg.control_sessions or session.startswith(CONTROL_PREFIX)


def ask_id(session: str, ask: str) -> str:
    return hashlib.sha1(f"{session}\n{ask}".encode()).hexdigest()[:12]


def _records(folder: Path) -> list[dict]:
    out = [read_json(p) for p in sorted(folder.glob("*.json"))] if folder.is_dir() else []
    return [r for r in out if r]


def answers(cfg: Config) -> list[dict]:
    return _records(cfg.answers_dir)


_NO_ASK = re.compile(r"^(none|no|n/a|-)\b", re.I)


def asks(cfg: Config, sess: list[Session], past: bool = False) -> list[dict]:
    """Every question with its state, as `questions.view` gives it: the `ask:` field of each running session, then
    the stored asks, oldest first. Each carries its plan: the session's, or the one it was raised with. A status
    line whose session has moved on is there while its answer is unread; with `past`, every answered or ruled one."""
    plan_of = {s.name: s.plan for s in sess}
    answer_of = {a["id"]: a for a in answers(cfg)}
    ruling_of = {r["id"]: r for r in _records(cfg.rulings_dir)}
    stored = []
    for p in cfg.asks_dir.glob("*.json") if cfg.asks_dir.is_dir() else []:
        if a := read_json(p):
            stored.append({**a, "id": a.get("id", p.stem), "plan": a.get("plan") or plan_of.get(a.get("session", ""))})
    stored.sort(key=lambda a: (a.get("created") or 0, a["id"]))
    known = {a["id"] for a in stored}
    said, in_status = set(), []
    for s in sess:
        # A finished session's ask is history: control ruled on it or the session moved on.
        text = s.status.get("ask", "").strip() if is_running(s) else ""
        if text and not _NO_ASK.match(text):
            said.add(ask_id(s.name, text))
            if ask_id(s.name, text) not in known:
                in_status.append({"id": ask_id(s.name, text), "session": s.name, "question": text, "plan": s.plan})
    known |= said
    for r in (*answer_of.values(), *ruling_of.values()):
        if r["id"] not in known and (past or r.get("seen") is False and r["id"] not in ruling_of):
            known.add(r["id"])
            in_status.append({"id": r["id"], "session": r["session"], "question": r["ask"], "plan": r.get("plan")})
    forms = [(a, questions.LINE) for a in in_status]
    forms += [(a, questions.FULL if a.get("weight") else questions.SHORT) for a in stored]
    return [questions.view(a, form, answer_of.get(a["id"]), ruling_of.get(a["id"]), a["id"] in said) for a, form in forms]


def registered(cfg: Config) -> dict[str, dict]:
    """The questions by id, without looking at the running sessions: an unanswered `ask:` line is not among them."""
    return {v["id"]: v for v in asks(cfg, [], past=True)}


def _answerable(v: dict) -> bool:
    """A page may still answer it. A worker's status line can be answered, read or not, until the worker rewrites it."""
    if v["form"] == questions.LINE:
        return v["in_status"] and v["state"] in (questions.OPEN, questions.ANSWERED, questions.PICKED_UP)
    return v["state"] in (questions.OPEN, questions.ANSWERED)


def open_asks(cfg: Config, sess: list[Session]) -> list[dict]:
    """Decisions needed: the questions the owner can still answer."""
    return [v for v in asks(cfg, sess) if _answerable(v)]


def find_ask(cfg: Config, sess: list[Session], wanted: str, plan: str | None = None) -> dict:
    """The question `wanted` names: its id, or a prefix that only one question has (of several, the only one still
    open). With `plan`, among that plan's."""
    found = [v for v in asks(cfg, sess, past=True)
             if wanted and v["id"].startswith(wanted) and (plan is None or v["plan"] == plan)]
    for narrower in ([v for v in found if v["id"] == wanted], [v for v in found if _answerable(v)]):
        if len(found) > 1 and len(narrower) == 1:
            found = narrower
    if len(found) != 1:
        raise AskError(f"no single question matches {wanted!r}" + (f" in plan {plan}" if plan else ""))
    return found[0]


def _why_closed(v: dict) -> str:
    at = lambda t: f" {datetime.fromtimestamp(t):%Y-%m-%d %H:%M}" if t else ""
    if v["state"] == questions.RULED:
        return f"a ruling was recorded{at(v['ruling']['at'])}: {v['ruling']['text']}"
    if v["form"] == questions.LINE:
        return f"{v['session']} no longer asks it"
    if v["state"] == questions.PICKED_UP:
        return f"control picked up the answer{at(v['answer']['picked_up_at'])}: {v['answer']['text']}"
    if v["state"] == questions.REPLACED:
        return f"it was replaced{at(v['closed']['at'])} by {v['closed']['replaced_by']}"
    return f"it was withdrawn{at(v['closed']['at'])}: {v['closed']['reason'] or '-'}"


def refuse_unread(v: dict) -> None:
    """No question is closed over an answer control has not read."""
    if v["state"] == questions.ANSWERED:
        raise AskError(f"question {v['id']} has an answer nobody has read yet: `factory inbox"
                       f"{' --plan ' + v['plan'] if v['plan'] else ''} --mark-seen`, then again", v["state"])


def register_ask(cfg: Config, sess: list[Session], content: dict, session: str, plan: str | None,
                 replace: str | None = None, now: float | None = None) -> str:
    """Store a question and return its id. A stored question's content never changes (design D2): the same content
    again is the same question, other content under the same open question replaces it, and so does `replace`."""
    now = time.time() if now is None else now
    content = {**content, "session": session, "plan": plan}
    with asks_lock(cfg):
        by_id = {v["id"]: v for v in asks(cfg, sess, past=True)}
        live, new, n = None, None, 1
        while new is None:  # the same words asked again after a ruling or a withdrawal are a new question
            i = ask_id(session, content["question"] + (f"\n#{n}" if n > 1 else ""))
            v = by_id.get(i)
            if v is None or (v["form"] == questions.LINE and v["state"] == questions.OPEN):
                new = i
            elif v["state"] in (questions.OPEN, questions.ANSWERED) or (
                    v["state"] == questions.PICKED_UP and v["form"] != questions.LINE):
                live = v
            n += 1
        old = find_ask(cfg, sess, replace, plan) if replace else live
        if live:
            stored = read_json(cfg.asks_dir / f"{live['id']}.json") or {}
            if {k: x for k, x in stored.items() if k not in ("id", "created", "replaces")} == content:
                if stored.get("replaces") == old["id"] and not old["closed"]:  # stopped before it closed the old one
                    _closable(old)
                    _close(cfg, old, {"at": now, "how": questions.REPLACED, "replaced_by": live["id"]})
                if old["id"] in (live["id"], stored.get("replaces")):
                    return live["id"]
        if old:
            if live and live["id"] != old["id"]:
                raise AskError(f"the same question is open as {live['id']}; withdraw it first", live["state"])
            _closable(old)
        write_json(cfg.asks_dir / f"{new}.json", {"id": new, **content, "created": now,
                                                  **({"replaces": old["id"]} if old else {})})
        if old:
            _close(cfg, old, {"at": now, "how": questions.REPLACED, "replaced_by": new})
    return new


def _closable(v: dict) -> None:
    if v["form"] == questions.LINE:
        raise AskError(f"question {v['id']} is the `ask:` line of {v['session']}'s status file; the session rewrites it",
                       v["state"])
    refuse_unread(v)
    if v["state"] not in (questions.OPEN, questions.PICKED_UP):
        raise AskError(f"question {v['id']} is closed: {_why_closed(v)}", v["state"])


def _close(cfg: Config, v: dict, closed: dict) -> None:
    path = cfg.asks_dir / f"{v['id']}.json"
    write_json(path, {**(read_json(path) or {}), "closed": closed})


def withdraw_ask(cfg: Config, sess: list[Session], wanted: str, plan: str | None, reason: str,
                 now: float | None = None) -> str:
    now = time.time() if now is None else now
    with asks_lock(cfg):
        v = find_ask(cfg, sess, wanted, plan)
        if half := plain.halves({"reason": reason}):
            raise AskError(half[0], v["state"])
        _closable(v)
        _close(cfg, v, {"at": now, "how": questions.WITHDRAWN, "reason": reason})
    return v["id"]


def answer_ask(cfg: Config, sess: list[Session], wanted: str, plan: str | None = None, words: str = "",
               option: str | None = None, source: str | None = None, by: str | None = None) -> dict:
    """Answer the question `wanted` names and return the answer; AskError, with the question's state, when it
    cannot be answered."""
    words = words.strip()
    with asks_lock(cfg):
        v = find_ask(cfg, sess, wanted, plan)
        if not _answerable(v):
            raise AskError(f"question {v['id']} takes no answer any more: {_why_closed(v)}", v["state"])
        if option is None and not words:
            raise AskError("an answer needs an option, words, or both", v["state"])
        if half := plain.halves({"words": words}):
            raise AskError(half[0], v["state"])
        if option is not None and option not in questions.choices(v):
            raise AskError(f"question {v['id']} has no option {option!r}"
                           f" (it has: {', '.join(questions.choices(v)) or 'none'})", v["state"])
        if by and v["state"] == questions.ANSWERED and v["answer"]["from"] in questions.PAGES:
            raise AskError(f"the owner answered question {v['id']} on {questions.origin(v['answer'])} and nobody has read"
                           f" it yet: {v['answer']['text']}", v["state"])
        return write_answer(cfg, v, words, option=option, source=source, by=by)


def write_answer(cfg: Config, ask: dict, words: str, now: float | None = None, option: str | None = None,
                 source: str | None = None, by: str | None = None) -> dict:
    """Record an answer, stamped with the ask's plan (design D12: it holds after the session's record is gone) and
    with where it came from. Re-answering the same ask replaces the earlier answer."""
    now = time.time() if now is None else now
    words = words.strip()
    rec = {
        "id": ask["id"], "session": ask["session"], "ask": ask["question"],
        "answer": questions.answer_text(ask, option, words), "option": option, "words": words or None,
        "from": source, "by": by, "at": now, "seen": False, "plan": ask.get("plan"),
    }
    write_json(cfg.answers_dir / f"{ask['id']}.json", rec)
    return rec


def inbox(cfg: Config, mark_seen: bool = False, plan: str | None = None) -> list[dict]:
    """Answers control has not picked up yet; with `plan`, only that plan's (an answer without a plan shows
    only in an unfiltered inbox)."""
    with asks_lock(cfg) if mark_seen else contextlib.nullcontext():
        out = [a for a in answers(cfg) if not a.get("seen") and (plan is None or a.get("plan") == plan)]
        for a in out if mark_seen else []:
            a.update(seen=True, seen_at=time.time())
            write_json(cfg.answers_dir / f"{a['id']}.json", a)
    return out


def session_dict(s: Session) -> dict:
    d = asdict(s)
    if s.beat:
        d["beat"] = {"turn_started": None, **{k: v for k, v in s.beat.items() if k not in ("pid_started",)}}
    return d
