#!/usr/bin/env python3
"""Stop hook: control may not end a turn unwatched, nor with its watcher's wake unread (design control-scripts D11,
amended 2026-12-20).

Register it on Stop for every session. It does nothing outside a control session (control of plan P is
the session named control-P: the `/control P` prompt, FACTORY_ROLE=control with FACTORY_PLAN, or that
name; of several, the one that holds the plan). In control of P it blocks the turn's end, naming the exact
commands, when
- a watcher or the listener of P woke control (the woke stamp) after the plan's last `factory wake` (its wake
  stamp): the wake was not read. Once per wake; or
- a worker of P runs (a live tmux session with FACTORY_ROLE=worker whose pane has not exited) and no
  `factory watch` for P, or for every plan, is alive in this session's process. Once per gap: until a watcher ran properly, or no worker runs.
- its conversation has reached `[control] handover_tokens`: it is told to hand over (factory/handover.py). Once, and again
  each time the conversation grew by handover.AGAIN; what it still waits for, such as a landing, may end first.
When several apply, one block names them all. What it blocked for is on record (`state.nudged`); a turn that ends so again is
allowed, and each gap goes into the factory's error record, which `factory check`, `factory status` and the page show.
So a session that cannot run the commands is never looped, and a woken turn is held to its wake like any other
(Claude Code sets `stop_hook_active` in every woken turn, so that field says nothing here).

It fails open: on any error it allows the stop and records the failure the same way. On an allow it
prints nothing.
"""

import json
import os
import sys
import time

KIT = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..")
sys.path.insert(0, KIT)


def decide(cfg, ident, session_id: str | None, transcript: str | None = None) -> str | None:
    """The block's reason, or None to allow (recording what control was already blocked for)."""
    from datetime import datetime

    from factory import handover, records, state

    plan = ident.plan if ident and ident.role == "control" else None
    if not plan or state.held_by_another(state.control_beat(cfg, plan), session_id, *state.claude_pid()):
        return None
    hhmm = lambda ts: datetime.fromtimestamp(ts).strftime("%H:%M")
    unread = state.unread_wake(cfg, plan)
    running = records.workers_of(cfg, plan)
    unwatched = bool(running) and not state.live_watchers(cfg, plan)
    if not unwatched:
        state.close_gap(cfg, plan)
    told = state.nudged(cfg, plan, session_id)
    tokens = handover.due(cfg, transcript)
    if tokens and "tokens" in told and tokens < told["tokens"] + handover.AGAIN:
        tokens = None
    if tokens:
        state.nudge(cfg, plan, session_id, tokens=tokens)
    large = f"{handover.what_to_do(cfg, plan, tokens)}. While something you wait for still runs, you may end the turn" \
        if tokens else None
    unseen = _wake_and_watch(cfg, plan, session_id, told, unread, unwatched, running, hhmm)
    reasons = [r for r in (unseen, large) if r]
    return f"factory: {'. Also: '.join(reasons)}" if reasons else None


def _wake_and_watch(cfg, plan, session_id, told, unread, unwatched, running, hhmm) -> str | None:
    """What to say of a wake that was not read and of workers nobody watches; None when there is nothing, or it was said."""
    from factory import state

    if not unread and not unwatched:
        return None
    if unread:
        woke, read = unread
        since = f"the last wake ran at {hhmm(read)}, before it" if read else "no wake has run since"
    if (not unread or told.get("wake") == woke) and (not unwatched or "gap" in told):
        if unread:
            state.record_error("factory_watch_guard", f"control of plan {plan} ended a turn without factory wake "
                                                      f"after it was woken at {hhmm(woke)} ({since})")
        if unwatched:
            state.record_error("factory_watch_guard",
                               f"control of plan {plan} ended a turn with no watcher while {', '.join(running)} ran")
        return None
    state.nudge(cfg, plan, session_id, **({"wake": woke} if unread else {}), **({"gap": time.time()} if unwatched else {}))
    tools = os.path.realpath(KIT)
    cmd = lambda args: f"cd {tools} && python3 -m factory {args}"
    said, todo = [], []
    if unread:
        said.append(f"control of plan {plan} was woken at {hhmm(woke)} and {since}: what it was woken for is unread")
        todo.append(f"run {cmd(f'wake --plan {plan}')} and act on what it prints")
    if unwatched:
        said.append(f"no watcher for plan {plan} while {', '.join(running)} "
                    f"{'runs' if len(running) == 1 else 'run'}")
        todo.append(f"start one as a background task (the Bash tool's run_in_background, never with &): "
                    f"{cmd(f'watch --plan {plan}')} ; then at once: {cmd(f'status --plan {plan}')}")
    return f"{'; and '.join(said)}. Before ending the turn, {'; then '.join(todo)}"


def main() -> int:
    try:
        event = json.load(sys.stdin)
        from factory import config, state

        cfg = config.load()
        reason = decide(cfg, state.identify(cfg, event.get("session_id")), event.get("session_id"),
                        event.get("transcript_path"))
    except Exception as exc:  # fail open, but leave a trace `factory check` and the page show
        try:
            from factory import state
            state.record_error("factory_watch_guard", f"{type(exc).__name__}: {exc}")
        except Exception:
            pass
        return 0
    if reason:
        print(json.dumps({"decision": "block", "reason": reason}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
