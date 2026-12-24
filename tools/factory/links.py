"""The web address of a session, for "Discuss" on a page: what Claude Code calls Remote Control (docs/sprints/center/k13-what-the-pages-need.md).

Claude Code keeps a record of each of its running processes in `~/.claude/sessions/<pid>.json`. Its `bridgeSessionId` is there while
Remote Control is on: tried on 2.1.358, it comes with the connection, stays the same after `/clear`, is null a second after
"Disconnect", is another one after the next connection, and the file goes when the process ends properly. A process that is killed leaves
its file, and Linux gives its pid away again. So the record counts only when its process lives, was started when the heartbeat's was,
and is in the same conversation.

Not used: the variable CLAUDE_CODE_BRIDGE_SESSION_ID, which Claude Code's documentation names. A session started from another one
inherits that one's, and would be given a link to it.
"""

from __future__ import annotations

import re
from pathlib import Path

from . import state

SESSIONS = Path("~/.claude/sessions").expanduser()
ADDRESS = "https://claude.ai/code/"
_ID = re.compile(r"session_[A-Za-z0-9]+")


def of(beat: dict | None) -> str | None:
    """Where the session of this heartbeat can be opened in a browser; None when it cannot, or when nobody can be sure."""
    if not beat or beat.get("state") == "ended" or not beat.get("pid_started") or not state.pid_alive(beat.get("pid"), beat["pid_started"]):
        return None
    rec = state.read_json(SESSIONS / f"{beat['pid']}.json")
    if not isinstance(rec, dict) or (rec.get("pid"), str(rec.get("procStart")), rec.get("sessionId")) != (
            beat["pid"], beat["pid_started"], beat.get("session_id")):
        return None
    ident = rec.get("bridgeSessionId")
    return ADDRESS + ident if isinstance(ident, str) and _ID.fullmatch(ident) else None
