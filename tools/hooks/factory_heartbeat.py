#!/usr/bin/env python3
"""Hook for every lifecycle event: write the factory session's heartbeat.

Register it for SessionStart, UserPromptSubmit, PreToolUse, PostToolUse, Stop, SubagentStop,
Notification and SessionEnd (matcher "*" where one applies). It prints nothing and always
exits 0, so it adds no context and can never block a session.

It does nothing unless the session is a factory session: `$FACTORY_SESSION` is set, or the
session runs in a tmux session named `<tmux_prefix><name>` (see tools/factory/config.py), or the
session was started with the prompt `/control [plan]`: that records it as control of the plan
(`control-<plan>`), unless `$FACTORY_ROLE=worker`.
The beat lands in `<state_dir>/beats/<name>.json`; `python3 -m factory status` reads it.
"""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), ".."))


def main() -> None:
    try:
        event = json.load(sys.stdin)
        from factory import config, state

        cfg = config.load()
        ident = None
        if event.get("hook_event_name") == "UserPromptSubmit":
            # `/control [plan]` makes this session control of that plan (design D11); not in a worker
            ident = state.mark_control(cfg, event.get("session_id"), event.get("prompt") or "")
        ident = ident or state.identify(cfg, event.get("session_id"))
        if ident:
            state.record_beat(cfg, ident, event)
    except Exception as exc:  # never break a session over a heartbeat; leave a trace instead
        try:
            from factory import state

            state.record_error("factory_heartbeat", f"{type(exc).__name__}: {exc}")
        except Exception:
            pass


if __name__ == "__main__":
    main()
    sys.exit(0)
