#!/usr/bin/env python3
"""SessionStart hook: remind the owner of untriaged nightly signals.

Prints, only when the project's nightly store holds untriaged signals, a JSON object whose
`systemMessage` the owner sees and whose `additionalContext` tells the model, in two lines:

    nightly: 3 untriaged signals (1 severe) in composite, forge; last night 2026-12-15 fail (6/7 checks exit 0).
    triage: PYTHONPATH=<tools> python3 -m factory signals

Silent otherwise, and silent in any session started with $FACTORY_ROLE set (control's workers and
control itself): triage is the owner's. Fails open and quiet; a failure is recorded for
`factory check`. Register it on SessionStart in ~/.claude/settings.json.
"""

import json
import os
import sys

TOOLS = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..")
sys.path.insert(0, TOOLS)


def reminder() -> str | None:
    if os.environ.get("FACTORY_ROLE"):
        return None
    from factory import config, signals
    from factory.nightly import last_run

    cfg = config.load()
    if cfg.nightly is None:
        return None
    open_ = signals.untriaged(cfg.nightly.store)
    if not open_:
        return None
    line = f"nightly: {signals.summary_line(open_)}"
    last = last_run(cfg.nightly.store)
    if last:
        if last.get("status") == "skipped":
            line += f"; last night {last['night']} skipped"
        else:
            checks = last.get("checks", [])
            ok = sum(1 for c in checks if c.get("exit") == 0)
            line += f"; last night {last['night']} {last.get('status') or 'running'} ({ok}/{len(checks)} checks exit 0)"
    return f"{line}.\ntriage: PYTHONPATH={os.path.realpath(TOOLS)} python3 -m factory signals"


def main() -> None:
    try:
        json.load(sys.stdin)
    except ValueError:
        pass
    try:
        text = reminder()
    except Exception as exc:  # never break a session start; leave a trace for `factory check`
        try:
            from factory import state

            state.record_error("factory_signals", f"{type(exc).__name__}: {exc}")
        except Exception:
            pass
        return
    if text:
        print(json.dumps({"systemMessage": text,
                          "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}))


if __name__ == "__main__":
    main()
    sys.exit(0)
