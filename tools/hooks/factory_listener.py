#!/usr/bin/env python3
"""Background hook: a plan's control hears of the owner's answers within seconds (design
docs/sprints/center/k4-listener.md).

Register it on SessionStart, UserPromptSubmit and Stop with `"asyncRewake": true` and `"timeout": 2000000`: without the
timeout Claude Code stops it after ten minutes and says nothing. In a control session one process waits per Claude
process and plan; it exits 2 when something waits for control, which wakes the session with the one line it prints. In any
other session it exits 0 at once.

It fails open: an error ends it and is recorded, which `factory check` and the page show; `factory listening` then says
that control does not listen.
"""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), ".."))


def main() -> int:
    try:
        event = json.load(sys.stdin)
        from factory import config, listening

        line = listening.listen(config.load(), event)
    except Exception as exc:
        try:
            from factory import state

            state.record_error("factory_listener", f"{type(exc).__name__}: {exc}")
        except Exception:
            pass
        return 0
    if line is None:
        return 0
    print(line, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
