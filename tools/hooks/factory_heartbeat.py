#!/usr/bin/env python3
"""Hook for every lifecycle event: write the factory session's heartbeat.

Register it as the settings block in docs/factory.md says: for SessionStart, UserPromptSubmit, PreToolUse, PostToolUse,
PostToolUseFailure, Notification, Stop, StopFailure, Interrupt, SubagentStop and SessionEnd. It always exits 0 and can never
block a session. It prints nothing, but for one line to a worker whose conversation has grown so large that it is to hand
over (factory/handover.py, worker_line).

It does nothing unless the session is a factory session: `$FACTORY_SESSION` is set, or the
session runs in a tmux session named `<tmux_prefix><name>` (see tools/factory/config.py), or the
session was started with the prompt `/control [plan]`: that records it as control of the plan
(`control-<plan>`), unless `$FACTORY_ROLE=worker`. A `/clear` ends that, until `/control` is typed again.
Of several controls of one plan only the one that holds it writes the beat (`state.control_beat`).
The beat lands in `<state_dir>/beats/<name>.json`; `python3 -m factory status` reads it.
"""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), ".."))


def main() -> None:
    try:
        event = json.load(sys.stdin)
        from factory import config, handover, state

        cfg = config.load()
        state.start_conversation(cfg, event)
        ident, takes_over = state.of_event(cfg, event)
        if ident:
            state.record_beat(cfg, ident, event, takes_over=takes_over)
            if line := handover.worker_line(cfg, ident, event):
                print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": line}}))
    except Exception as exc:  # never break a session over a heartbeat; leave a trace instead
        try:
            from factory import state

            state.record_error("factory_heartbeat", f"{type(exc).__name__}: {exc}")
        except Exception:
            pass


if __name__ == "__main__":
    main()
    sys.exit(0)
