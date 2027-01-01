"""`factory handover [--plan P] --note T`: control brings its state up to date and a fresh control session takes the plan
over (docs/factory.md, § Control hands over).

A control session lives for hours and Claude Code does not shorten a conversation when the owner turned that off: at the
model's limit it stops in the middle of its work ("Prompt is too long"), and nobody watches the workers. So the kit reads
how large the conversation is, and from `[control] handover_tokens` on, `factory wake` and the Stop hook tell control to
hand over. What is only in the conversation goes into STATE.md and the notes; everything else is on disk already.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import time
from datetime import datetime
from pathlib import Path

from . import launching, plans, procedures, records, state
from .config import Config, kit_command
from .steps import DONE, Failed, Procedure, Step, sh

TAIL = 2 * 1024 * 1024  # the longest stretch without a usage in a control's transcript was 190 KB (2026-12-28)
AGAIN = 50_000          # the Stop hook says it once, and again each time the conversation grew by this much
APART_S = 3600.0        # between two handovers of a plan: sessions that only start each other would never stop
TAKES_S = 90            # a new control holds the plan about a second after its start (tried, 2.1.358)


# ---------------------------------------------------------------- how large the conversation is


def size(transcript: str | None) -> int | None:
    """The tokens of the conversation at its last answer, from the usage Claude Code writes beside each; None when that is
    not known, as after it was shortened (/compact) and before the next answer."""
    try:
        with open(Path(transcript or ""), "rb") as f:
            f.seek(max(0, f.seek(0, 2) - TAIL))
            lines = f.read().splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        try:
            x = json.loads(line)
        except ValueError:  # the first, cut in two, or one being written
            continue
        if not isinstance(x, dict) or x.get("isSidechain"):
            continue
        if x.get("subtype") == "compact_boundary":
            return None
        message = x.get("message")
        usage = message.get("usage") if x.get("type") == "assistant" and isinstance(message, dict) else None
        if not isinstance(usage, dict) or x.get("isApiErrorMessage"):
            continue
        return sum(usage.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens",
                                               "output_tokens"))
    return None


def due(cfg: Config, transcript: str | None) -> int | None:
    """The conversation's size when it has reached the size at which control hands over, else None."""
    if cfg.handover_tokens is None:
        return None
    n = size(transcript)
    return n if n is not None and n >= cfg.handover_tokens else None


def k(tokens: int) -> str:
    return f"{tokens // 1000}k"


def what_to_do(cfg: Config, plan: str, tokens: int) -> str:
    return (f"this conversation holds {k(tokens)} tokens, and control hands over from {k(cfg.handover_tokens)} on: take on "
            "nothing new, finish what is in hand, bring STATE.md up to date, then run "
            f"{kit_command(f'handover --plan {plan}')} --note \"<what is written nowhere else>\" (the control skill, "
            "Handing over)")


def wake_line(cfg: Config, plan: str) -> str | None:
    """How large control's conversation is, for `factory wake`; None when no size is configured or known."""
    if cfg.handover_tokens is None:
        return None
    n = size((state.control_beat(cfg, plan) or {}).get("transcript"))
    if n is None:
        return None
    if n >= cfg.handover_tokens:
        return f"HAND OVER: {what_to_do(cfg, plan, n)}"
    return f"your conversation: {k(n)} tokens; you hand over from {k(cfg.handover_tokens)} on"


def worker_line(cfg: Config, ident: state.Identity, event: dict) -> str | None:
    """What a worker is told after a command once its conversation has reached the size from which it hands over, and again
    each time it grew by AGAIN; it may work for hours in one turn, so the turn's end would be too late."""
    if event.get("hook_event_name") != "PostToolUse" or event.get("agent_id") or os.environ.get("FACTORY_ROLE") != "worker":
        return None
    n = due(cfg, event.get("transcript_path"))
    path = cfg.nudges_dir / f"worker-{ident.name}.json"
    if n is None:
        path.unlink(missing_ok=True)  # not there yet, or shortened since: then it is told anew
        return None
    told = state.read_json(path) or {}
    if told.get("session_id") == event.get("session_id") and n < told["tokens"] + AGAIN:
        return None
    state.write_json(path, {"session_id": event.get("session_id"), "tokens": n})
    return (f"factory: this conversation holds {k(n)} tokens, and a session hands over from {k(cfg.handover_tokens)} on: take "
            "on nothing new, come to a clean commit, write down what only you know where your skill says, and report it. A "
            "fresh session goes on")


# ---------------------------------------------------------------- the handover


def note_path(plan: plans.Plan) -> Path:
    return plan.control / "HANDOVER.md"


def _record(cfg: Config, short: str) -> Path:
    return cfg.state_dir / "handovers" / f"{short}.json"


def _pane_pid(session: str) -> int | None:
    try:
        out = sh(["tmux", "display-message", "-p", "-t", f"={session}:", "#{pane_pid}"], timeout=5).strip()
    except Failed:
        return None
    return int(out) if out.isdigit() else None


def _still_running(cfg: Config, pid: int) -> list[str]:
    """The background commands of this control, its watcher and this very command left out. They die or go unheard with it."""
    children = state._children_map()
    above, p = set(), os.getpid()
    while p > 1 and p != pid and (st := state._stat(p)):
        above.add(p)
        p = int(st[2])
    children[pid] = [c for c in children.get(pid, []) if c not in above]
    watchers = frozenset(w["pid"] for w in state.live_watchers(cfg))
    return [cmd for cmd, _ in state.background_shells(pid, children, watchers)[0]]


def _state_check(p: Procedure, cfg: Config, plan: plans.Plan) -> None:
    path = plan.control / "STATE.md"
    if not path.is_file():
        p.check(False, f"{path} does not exist")
        return
    saved = path.stat().st_mtime
    read = (state.read_json(cfg.wakes_dir / f"{plan.short_name}.json") or {}).get("at") or 0.0
    decided = plan.control / "DECISIONS.md"
    ruled = decided.stat().st_mtime if decided.is_file() else 0.0
    ok = saved >= max(read, ruled)
    p.check(ok, f"{path} was saved after the last wake and the last ruling" if ok else
            f"{path} is older than the last {'wake' if read > ruled else 'ruling'}: bring it up to date and save it")


def handover(cfg: Config, plan_name: str | None, notes: list[str], override: str | None, dry_run: bool) -> int:
    p = Procedure(f"handover of {plan_name or 'the plan'}", dry_run)
    launching.worker_check(p, "hand over a plan")
    try:
        plan = cfg.plan(plan_name)
    except plans.PlanError as exc:
        p.check(False, str(exc))
        return p.refuse()
    short = plan.short_name
    name = f"{state.CONTROL_PREFIX}{short}"
    beat = state.control_beat(cfg, short) or {}
    pid, started = state.claude_pid()
    holds = bool(pid) and beat.get("state") != "ended" and (beat.get("pid"), beat.get("pid_started")) == (pid, started)
    p.check(holds, f"this session is the control of {short}" if holds else
            f"this session is not the control of {short}: only that one hands it over")
    said = [n.strip() for n in notes if n.strip()]
    p.check(bool(said), "a note for the next control" if said else
            "no --note: say what the next control must know and no file says, or that there is nothing")
    if holds:
        busy = _still_running(cfg, pid)
        p.check(not busy, "no background command of this session runs" if not busy else
                f"a background command of this session still runs, and nobody would hear of its end: {'; '.join(busy)}")
    _state_check(p, cfg, plan)
    last = (state.read_json(_record(cfg, short)) or {}).get("at")
    apart = last is None or time.time() - last >= APART_S
    p.check(apart or bool(override), "the last handover is more than an hour ago, or there was none" if apart else
            f"the last handover was at {datetime.fromtimestamp(last):%H:%M}, less than an hour ago"
            + (f"; overridden: {override}" if override else " (--override \"<reason>\" when it has to be)"))
    exe = shutil.which(cfg.launch.command[0]) if cfg.launch else None
    p.check(bool(exe), f"claude is {exe}" if exe else "[launch] command names no program that is found")
    if p.refused:
        return p.refuse()

    session, retired = f"{cfg.tmux_prefix}{name}", f"retired-{cfg.tmux_prefix}{name}"
    cwd = beat.get("cwd") or str(cfg.path.parent)
    cmd = ["tmux", "new-session", "-d", "-s", session, "-e", "FACTORY_ROLE=control", "-e", f"FACTORY_PLAN={short}",
           "-e", f"FACTORY_CONFIG={cfg.path}", "-c", cwd, "-x", "200", "-y", "50", exe, *cfg.launch.command[1:],
           "--remote-control", name, f"/control {short}"]
    line = (f"Control handed over to a fresh session, tmux {session}" + (f" (less than an hour after the last: {override})"
                                                                       if not apart else ""))

    def write_note():
        state.write_text(note_path(plan), "\n".join([
            f"# Handover of plan {short}", "",
            f"Written {datetime.now():%Y-%m-%d %H:%M} by the control before you (session {beat.get('session_id')}), for the "
            "control that takes over. What is not in STATE.md or DECISIONS.md:", "",
            *(f"- {n}" for n in said), ""]))
        return f"wrote {note_path(plan)}"

    def make_room():
        """The name is the plan's control's, so the owner always finds it there. One earlier control stays readable."""
        if records.tmux_alive(retired) and _pane_pid(retired) == pid:  # its successor died, and it went on
            if records.tmux_alive(session):
                sh(["tmux", "kill-session", "-t", f"={session}"])
            return f"this session stays {retired}"
        if records.tmux_alive(retired):
            sh(["tmux", "kill-session", "-t", f"={retired}"])
        if not records.tmux_alive(session):
            return "nothing in the way"
        sh(["tmux", "rename-session", "-t", f"={session}", retired])
        return f"{session} is {retired} now, to be read until the next handover"

    def start():
        sh(cmd)
        sh(["tmux", "set-window-option", "-t", f"={session}:", "remain-on-exit", "on"])
        return f"started {session}"

    def taken_over():
        for _ in range(TAKES_S):
            now = state.control_beat(cfg, short) or {}
            if now.get("session_id") != beat.get("session_id") and now.get("state") != "ended":
                return f"session {now.get('session_id')} holds plan {short}"
            if state.asks_trust(state._screen_tail(cfg.tmux_prefix, name)):
                break
            time.sleep(1)
        shown = [x for x in state._screen_tail(cfg.tmux_prefix, name).splitlines() if x.strip()][-6:]
        sh(["tmux", "kill-session", "-t", f"={session}"])
        raise Failed(f"the new session did not take the plan over within {TAKES_S} s, and was stopped. YOU ARE STILL THE "
                     f"CONTROL of {short}: go on, and tell the owner. Its screen: " + " / ".join(shown))

    def write_down():
        state.write_json(_record(cfg, short), {"at": time.time(), "from": beat.get("session_id"), "tmux": session})
        return procedures.append_decision(plan, line)

    code = p.run([
        Step("note", "write the note for the next control", f"(in the kit) write {note_path(plan)}", write_note),
        Step("room", f"free the name {session}", f"(in the kit) tmux: rename {session} to {retired}; an earlier one of that "
             "name is stopped", make_room),
        Step("start", "start the next control", shlex.join(cmd), start),
        Step("taken", "wait until it holds the plan", f"(in the kit) read {cfg.beats_dir / f'{name}.json'}", taken_over),
        Step("decision", "append the DECISIONS line", f"(in the kit) append to {plan.control / 'DECISIONS.md'}: \"{line}\"",
             write_down),
    ])
    if code == DONE and not dry_run:
        print(f"HANDED OVER. {short} has a new control, and this session does nothing more for it. Tell the owner where it is: "
              f"tmux attach -t {session}, or \"{name}\" on claude.ai/code.")
    return code
