#!/usr/bin/env python3
"""PreToolUse hook (matcher "Bash"): the factory's rules that a script can check.

The rules live in the project's factory config (`[[guard.rules]]`: pattern or check, message,
roles), so they change without a restart. A pattern is a regex on the command; a check names a
reading in factory/guards.py for what a pattern cannot say (`check = "rm"`: the rm rule), and its
refusal names the case before the rule's message. A rule with no roles applies to every factory session;
otherwise only to sessions whose role is listed ("worker" or "control"). Subagents run inside
their session's process, so they get its rules too.

Sessions that are not factory sessions are never touched. It fails open: a missing or broken
config allows the call, so a bad edit cannot freeze the factory. The failure is recorded in
~/.local/state/factory/errors.json, which `factory check`, `factory status` and the page report. On a block it returns one
line of reason; on an allow it prints nothing and adds no context.
"""

import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), ".."))


def check(cfg, ident, command: str, cwd: str | None = None) -> str | None:
    from factory import guards
    for rule in cfg.guard:
        if rule.roles and ident.role not in rule.roles:
            continue
        if rule.check:
            fn = guards.CHECKS.get(rule.check)
            if fn is None:
                from factory import state
                state.record_error("factory_guard", f"rule check {rule.check!r} is not a known check")
            elif reason := fn(cfg, command, cwd):
                return f"{reason}. {rule.message}"
            continue
        if not rule.pattern:  # an empty pattern would match every command
            from factory import state
            state.record_error("factory_guard", "a rule has neither a pattern nor a check")
            continue
        try:
            if re.search(rule.pattern, command):
                return rule.message
        except re.error as exc:
            from factory import state
            state.record_error("factory_guard", f"rule pattern {rule.pattern!r} is invalid: {exc}")
    return None


def main() -> int:
    try:
        event = json.load(sys.stdin)
        if event.get("tool_name") != "Bash":
            return 0
        from factory import config, state

        cfg = config.load()
        ident = state.identify(cfg, event.get("session_id"))
        if not ident:
            return 0
        reason = check(cfg, ident, (event.get("tool_input") or {}).get("command", ""), event.get("cwd"))
    except Exception as exc:  # fail open, but leave a trace `factory check` and the page show
        try:
            from factory import state
            state.record_error("factory_guard", f"{type(exc).__name__}: {exc}")
        except Exception:
            pass
        return 0
    if reason:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": f"factory rule: {reason}",
        }}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
