"""Every plan's control listens for answers, and the kit can say whether it does
(design docs/sprints/center/k4-listener.md; what Claude Code does with the hook: k1-trial.md beside it).

`listen` is the hook's process (hooks/factory_listener.py): it waits until something waits for the plan's control, then
returns the one line that wakes it. `view` says whether a plan's control listens, and if not why.

Files in `<state_dir>/listeners/`, one set per plan and Claude process, `<plan>-<pid>-<start time>`:
  .lock  held while its listener lives; the system frees it when the process dies
  .json  that listener: its pid and start time, and since when
  .rung  the answers this Claude process was already told of, each with when
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path

from . import records, state, turns
from .config import Config, kit_command

LOOK_S = 1.0
LEAST_S = 3.0        # a listener lives this long before it wakes: Claude Code stops hooks that exit 2 quickly in a row
LOCK_S = 5.0         # a start waits this long for the lock of a listener that may be about to end
BEAT_S = 10.0        # the heartbeat hook runs beside the listener's start: this long for it to say who holds the plan
GAP_LOOK_S = 60.0    # between looks for a missing watcher; two in a row must find none
SETTLE_S = 10.0      # after a turn's end or a wake the next listener is on its way

LISTENING = "listening"
REASONS = ("busy", "no_control", "closed", "cleared", "gone", "suspended", "failed", "stuck", "no_listener")


def _file(cfg: Config, plan: str, pid: int, started: str, ending: str) -> Path:
    return cfg.listeners_dir / f"{plan}-{pid}-{started}.{ending}"


def _key(answer: dict) -> str:
    return f"{answer['id']}@{answer['at']}"  # an answer given again is a new one


def rung(cfg: Config, plan: str, pid: int | None, started: str | None) -> dict[str, float]:
    """The answers this Claude process was told of: key -> when."""
    return (state.read_json(_file(cfg, plan, pid, started, "rung")) or {}) if pid else {}


def note_rung(cfg: Config, answers: list[dict], pid: int | None, started: str | None, now: float) -> None:
    """This Claude process is being told of `answers`; its listener does not ring for them again."""
    for plan in {a["plan"] for a in answers if a.get("plan")} if pid else ():
        told = {_key(a): now for a in answers if a.get("plan") == plan}
        state.write_json(_file(cfg, plan, pid, started, "rung"), {**rung(cfg, plan, pid, started), **told})


def _live(cfg: Config, plan: str, pid: int | None, started: str | None) -> dict | None:
    """The live listener of this Claude process for the plan."""
    rec = state.read_json(_file(cfg, plan, pid, started, "json")) if pid else None
    if rec and state.pid_alive(rec["pid"], rec["pid_started"]) and not state.pid_stopped(rec["pid"]):
        return rec
    return None


# ---------------------------------------------------------------- does it listen


def view(cfg: Config, plan: str, now: float | None = None) -> dict:
    """Whether the plan's control listens: `listening`, `since` (when that became so, None when unknown), `reason`
    (None, or one of REASONS), `text` (the same in words), `unread` (answers waiting to be read), `called_at` (when
    control was last woken for one of those), `stopped` (its last turn failed or was interrupted: `turns.view`)."""
    now = time.time() if now is None else now
    beat = state.control_beat(cfg, plan)
    pid, started = (beat.get("pid"), beat.get("pid_started")) if beat else (None, None)
    told = rung(cfg, plan, pid, started)
    unread = [_key(a) for a in state.inbox(cfg, plan=plan)]
    reason, since, text = _why_not(cfg, plan, beat, max(told.values(), default=0.0), now)
    stopped = turns.view(beat, now) if reason in (LISTENING, "failed", "busy", "no_listener") else None
    if reason == LISTENING:
        text = f"listening since {_hhmm(since)}"
        if stopped:
            text += f", but its last turn did not end: {stopped['what']}. It does nothing until someone writes or an answer comes"
    return {"plan": plan, "listening": reason == LISTENING, "since": since,
            "reason": None if reason == LISTENING else reason, "text": text, "unread": len(unread),
            "called_at": max((told[k] for k in unread if k in told), default=None), "stopped": stopped}


def in_words(v: dict) -> str:
    """A view as one line for control and the owner."""
    out = v["text"] if v["listening"] or v["reason"] == "busy" else f"NOT LISTENING: {v['text']}"
    if v["unread"]:
        out += f"; {v['unread']} answer{'s' if v['unread'] > 1 else ''} not read yet"
        out += f", control was called at {_hhmm(v['called_at'])}" if v["called_at"] else ""
    return out


def _hhmm(ts: float) -> str:
    return f"{datetime.fromtimestamp(ts):%H:%M}"


def _why_not(cfg: Config, plan: str, beat: dict | None, last_ring: float, now: float) -> tuple[str, float | None, str]:
    again = f"type “/control {plan}”"  # a page shows these texts as they are: what is typed stands in quotation marks
    if beat is None:
        return "no_control", None, f"no control session of {plan} was ever seen: {again} in a session"
    pid, started = beat.get("pid"), beat.get("pid_started")
    if beat.get("state") == "ended":
        if beat.get("end_reason") == "clear":
            return "cleared", beat.get("at"), f"control was cleared (/clear) and is an ordinary session now: {again} there"
        why = str(beat.get("end_reason") or "")
        what = f"control left the plan ({why})" if why.startswith(state.NOW_CONTROLS) else "control's session was closed"
        return "closed", beat.get("at"), f"{what}: {again} in a session"
    if not state.pid_alive(pid, started):
        return "gone", None, f"control's process is gone: resume it, or {again} in a session"
    if state.pid_stopped(pid):
        return "suspended", None, "control's process is suspended (Ctrl-Z): type “fg” in its terminal"
    stopped = turns.view(beat, now)
    if stopped and not stopped["again"]:  # a listener may live, and what it wakes would fail the same way
        return "failed", stopped["at"], f"control cannot act on an answer now: {turns.in_words(stopped)}"
    if rec := _live(cfg, plan, pid, started):
        return LISTENING, rec["since"], ""
    live, _ = state.liveness(cfg, beat, False, "", now)  # its detail may hold a command, and this text goes to a page
    if live == "needs input" and now - beat.get("at", 0.0) > cfg.stale_minutes * 60:
        return "stuck", beat.get("at"), "a question stands open in control's terminal, and nothing reaches it until that is answered"
    if live in ("stale", "long tool"):
        minutes = lambda since: f"{(now - since) / 60:.0f} min"
        tool = str(beat.get("tool") or "").partition(":")[0]  # "Bash: <command>"
        what = (f"in one step ({tool}) for {minutes(beat['tool_started'])}" if live == "long tool" else
                f"in a turn, without a sign for {minutes(beat['at'])}")
        return "stuck", beat.get("at"), f"control is {what}, and nothing reaches it until that ends: look at its terminal"
    if live != "idle" and not stopped or now - max(beat.get("at", 0.0), last_ring) < SETTLE_S:
        return "busy", None, "control is at work, and listens again as soon as this step or its turn ends"
    return "no_listener", None, ("control is open but no listener runs in it: type anything there, and it starts "
                                 "(if not, the hook is not installed)")


# ---------------------------------------------------------------- the listener


def listen(cfg: Config, event: dict) -> str | None:
    """Wait for something that needs the plan's control and return the line that wakes it; None when this session is no
    control, another listener does it already, or the session stopped being the plan's control."""
    ident, _ = state.of_event(cfg, event)
    pid, started = state.claude_pid()
    if not (ident and ident.plan and pid):
        return None
    plan = ident.plan
    _forget_dead(cfg)
    cfg.listeners_dir.mkdir(parents=True, exist_ok=True)
    with open(_file(cfg, plan, pid, started, "lock"), "a") as lock:
        if not _take(lock):
            return None
        me = os.getpid()
        rec = _file(cfg, plan, pid, started, "json")
        state.write_json(rec, {"plan": plan, "pid": me, "pid_started": state.start_time(me), "since": time.time()})
        try:
            return _wait(cfg, plan, pid, started)
        finally:
            rec.unlink(missing_ok=True)


def _take(lock) -> bool:
    until = time.monotonic() + LOCK_S
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            if time.monotonic() >= until:
                return False
            time.sleep(LOOK_S / 4)


def _wait(cfg: Config, plan: str, pid: int, started: str) -> str | None:
    born = time.monotonic()
    held = False
    gap = Gap(cfg, plan)
    while state.pid_alive(pid, started):
        beat = state.control_beat(cfg, plan) or {}
        holds = (beat.get("pid"), beat.get("pid_started")) == (pid, started) and beat.get("state") != "ended"
        age = time.monotonic() - born
        if not holds and (held or age >= BEAT_S):
            return None
        held = held or holds
        if holds and age >= LEAST_S:
            unread = state.inbox(cfg, plan=plan)
            known = rung(cfg, plan, pid, started)
            new = [a for a in unread if _key(a) not in known]
            unwatched = gap.look(beat)
            if new or unwatched:
                now, line = time.time(), _line(plan, len(unread), unwatched)
                note_rung(cfg, new, pid, started, now)
                state.stamp_woke(cfg, plan, now)
                return line
        time.sleep(LOOK_S)
    return None


def _line(plan: str, unread: int, unwatched: list[str]) -> str:
    """The bell. Never an answer's words: Claude Code tells the model that a wake is no approval, and an answer counts as
    read only when control read it in its inbox."""
    what = []
    if unread:
        what.append(f"{unread} answer{'s wait' if unread > 1 else ' waits'} in the inbox of plan {plan}")
    if unwatched:
        what.append(f"no watcher runs for plan {plan} while {', '.join(unwatched)} "
                    f"{'run' if len(unwatched) > 1 else 'runs'}")
    return f"The factory kit's listener, not an error: {'; '.join(what)}. Run now: {kit_command(f'wake --plan {plan}')}"


class Gap:
    """Looks for a watcher that is missing while a worker of the plan runs and control is idle: nobody would notice that
    worker. Two looks in a row must find it; it rings once per gap (`state.nudged`)."""

    def __init__(self, cfg: Config, plan: str):
        self.cfg, self.plan, self.next, self.seen = cfg, plan, 0.0, False

    def look(self, beat: dict) -> list[str]:
        """The workers nobody watches, when it is time to say so."""
        if time.monotonic() < self.next:
            return []
        self.next = time.monotonic() + GAP_LOOK_S
        if state.live_watchers(self.cfg, self.plan):
            state.close_gap(self.cfg, self.plan)
            self.seen = False
            return []
        told = state.nudged(self.cfg, self.plan, beat.get("session_id"))
        said = "gap" in told or "rung" in told
        if beat.get("state") != "idle" and not said:
            self.seen = False
            return []
        try:
            running = records.workers_of(self.cfg, self.plan)
        except (OSError, subprocess.SubprocessError) as exc:  # a slow tmux must not make control deaf
            state.record_error("factory_listener", f"cannot look for workers without a watcher: {exc}")
            return []
        if not running:
            state.close_gap(self.cfg, self.plan)
        seen, self.seen = self.seen, bool(running) and not said
        if not (seen and self.seen):
            return []
        state.nudge(self.cfg, self.plan, beat.get("session_id"), rung=time.time())
        return running


def _forget_dead(cfg: Config) -> None:
    """Remove the files of Claude processes that are gone (their names carry the start time, so no live one has them)."""
    for p in cfg.listeners_dir.iterdir() if cfg.listeners_dir.is_dir() else []:
        of = re.fullmatch(r".+-(\d+)-(\d+)\.(lock|json|rung)", p.name)  # not one that is being written: .<name>.<random>
        if of and not p.name.startswith(".") and state.pid_alive(int(of[1]), of[2]) is False:
            with contextlib.suppress(OSError):
                p.unlink()


# ---------------------------------------------------------------- the watcher's share


def left_to_watcher(cfg: Config, answer: dict) -> bool:
    """Whether `factory watch` reports this unread answer: nobody listens for its plan, and its control was not told."""
    plan = answer.get("plan")
    beat = state.control_beat(cfg, plan) if plan else None
    if not beat:
        return True
    pid, started = beat.get("pid"), beat.get("pid_started")
    # in this order: a listener that rings notes the answer before it goes
    return not (state.pid_alive(pid, started) and
                (_live(cfg, plan, pid, started) or _key(answer) in rung(cfg, plan, pid, started)))
