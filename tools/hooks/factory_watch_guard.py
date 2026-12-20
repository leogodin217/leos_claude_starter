#!/usr/bin/env python3
"""Stop hook: control may not end a turn unwatched, nor with its watcher's wake unread (design control-scripts D11,
amended 2026-12-20).

Register it on Stop for every session. It does nothing outside a control session (control of plan P is
the session named control-P: the `/control P` prompt, FACTORY_ROLE=control with FACTORY_PLAN, or that
name). In control of P it blocks the turn's end once, naming the exact commands, when
- a watcher of P exited on a change (its woke stamp) after the plan's last `factory wake` (its wake stamp): the
  wake was not read; or
- a worker of P runs (a live tmux session with FACTORY_ROLE=worker whose pane has not exited) and no
  `factory watch` for P, or for every plan, is alive.
When both apply, one block names both. When the hook is already active (the turn went on after a block and
still ends so) it allows the stop and records each gap in the factory's error record, which `factory check`,
`factory status` and the page show; blocking again could loop a session that cannot run the commands.

It fails open: on any error it allows the stop and records the failure the same way. On an allow it
prints nothing.
"""

import json
import os
import sys

KIT = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..")
sys.path.insert(0, KIT)


def decide(cfg, ident, stop_hook_active: bool) -> str | None:
    """The block's reason, or None to allow (recording each gap when the hook is already active)."""
    from datetime import datetime

    from factory import records, state

    plan = ident.plan if ident and ident.role == "control" else None
    if not plan:
        return None
    hhmm = lambda ts: datetime.fromtimestamp(ts).strftime("%H:%M")
    unread = state.unread_wake(cfg, plan)
    running = [r.name for r in records.running_workers(cfg) if r.plan == plan]
    unwatched = bool(running) and not state.live_watchers(cfg, plan)
    if not unread and not unwatched:
        return None
    if unread:
        woke, read = unread
        since = f"the last wake ran at {hhmm(read)}, before it" if read else "no wake has run since"
    if stop_hook_active:
        if unread:
            state.record_error("factory_watch_guard", f"control of plan {plan} ended a turn without factory wake "
                                                      f"after its watcher woke at {hhmm(woke)} ({since})")
        if unwatched:
            state.record_error("factory_watch_guard",
                               f"control of plan {plan} ended a turn with no watcher while {', '.join(running)} ran")
        return None
    tools = os.path.realpath(KIT)
    cmd = lambda args: f"cd {tools} && python3 -m factory {args}"
    said, todo = [], []
    if unread:
        said.append(f"plan {plan}'s watcher woke at {hhmm(woke)} and {since}: what it woke on is unread")
        todo.append(f"run {cmd(f'wake --plan {plan}')} and act on what it prints")
    if unwatched:
        said.append(f"no watcher for plan {plan} while {', '.join(running)} "
                    f"{'runs' if len(running) == 1 else 'run'}")
        todo.append(f"start one as a background task (the Bash tool's run_in_background, never with &): "
                    f"{cmd(f'watch --plan {plan} --timeout 60')} ; then at once: {cmd(f'status --plan {plan}')}")
    return f"factory: {'; and '.join(said)}. Before ending the turn, {'; then '.join(todo)}"


def main() -> int:
    try:
        event = json.load(sys.stdin)
        from factory import config, state

        cfg = config.load()
        reason = decide(cfg, state.identify(cfg, event.get("session_id")), bool(event.get("stop_hook_active")))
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
