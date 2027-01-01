#!/usr/bin/env python3
"""SubagentStart hook: inject the worker protocol into subagents.

Subagents do not inherit CLAUDE.md. A spawned agent (especially a built-in like
Explore) therefore starts blind to the repo's rules: what it may run, what it may
not touch, how it reports. This hook injects `.claude/worker-protocol.md` as
`additionalContext` at the start of every subagent's run, so the rules ride along
regardless of how the agent was spawned or what its spawn prompt says.

The protocol file is the single source: this hook reads it rather than restating
it.

SubagentStart is context-only (it cannot block). It prints a
hookSpecificOutput.additionalContext JSON object and exits 0; on any failure to
read the protocol it exits 0 silently rather than breaking the subagent.
Register with matcher "*".
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

PROTOCOL_RELPATH = ".claude/worker-protocol.md"


def _project_dir() -> Path:
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env:
        return Path(env)
    # No .resolve(): this file may be a symlink into the starter, and resolving
    # it would anchor the fallback in the starter's tree, not the adopting repo's.
    return Path(os.path.abspath(__file__)).parent.parent.parent


def main() -> int:
    try:
        text = (_project_dir() / PROTOCOL_RELPATH).read_text()
    except OSError:
        return 0
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "SubagentStart",
                    "additionalContext": text,
                }
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
