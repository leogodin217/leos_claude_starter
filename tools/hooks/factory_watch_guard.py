#!/usr/bin/env python3
"""Stop hook: control may not end a turn unwatched (design control-scripts D11).

Register it on Stop for every session. It does nothing outside a control session (control of plan P is
the session named control-P: the `/control P` prompt, FACTORY_ROLE=control with FACTORY_PLAN, or that
name). In control of P, when a worker of P runs (a live tmux session with FACTORY_ROLE=worker whose pane
has not exited) and no `factory watch` for P, or for every plan, is alive, it blocks the turn's end once,
naming the sessions and the exact commands. When the hook is already active (the turn went on after a
block and still ends unwatched) it allows the stop and records the gap in the factory's error record,
which `factory check`, `factory status` and the page show; blocking again could loop a session that
cannot start a watcher.

It fails open: on any error it allows the stop and records the failure the same way. On an allow it
prints nothing.
"""

import json
import os
import sys

KIT = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..")
sys.path.insert(0, KIT)


def decide(cfg, ident, stop_hook_active: bool) -> str | None:
    """The block's reason, or None to allow (recording a gap when the hook is already active)."""
    from factory import records, state

    plan = ident.plan if ident and ident.role == "control" else None
    if not plan:
        return None
    running = [r.name for r in records.running_workers(cfg) if r.plan == plan]
    if not running or state.live_watchers(cfg, plan):
        return None
    if stop_hook_active:
        state.record_error("factory_watch_guard",
                           f"control of plan {plan} ended a turn with no watcher while {', '.join(running)} ran")
        return None
    tools = os.path.realpath(KIT)
    return (f"factory: no watcher for plan {plan} while {', '.join(running)} "
            f"{'runs' if len(running) == 1 else 'run'}. Before ending the turn, start one as a background task "
            f"(the Bash tool's run_in_background, never with &): "
            f"cd {tools} && python3 -m factory watch --plan {plan} --timeout 60 ; "
            f"then at once: cd {tools} && python3 -m factory status --plan {plan}")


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
