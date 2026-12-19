"""`factory report <name>`: a session's last "Control session:" text (replaces lastreport.py).

The transcript is the one the session's heartbeat names, or else the newest transcript in the
worktree's project folder (~/.claude/projects/<the worktree's path, every other character a dash>).
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from . import state
from .config import Config

CLAUDE_PROJECTS = Path(os.environ.get("FACTORY_CLAUDE_PROJECTS", "~/.claude/projects")).expanduser()
MARK = "Control session:"


@dataclass
class Report:
    transcript: Path
    at: str      # the message's timestamp
    text: str    # the whole text block that holds the mark


def project_folder(worktree: Path | str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", str(worktree))


def transcript(cfg: Config, name: str, worktree: Path | str) -> Path | None:
    beat = state.read_json(cfg.beats_dir / f"{name}.json") or {}
    t = beat.get("transcript")
    if t and Path(t).is_file():
        return Path(t)
    d = CLAUDE_PROJECTS / project_folder(worktree)
    found = sorted(d.glob("*.jsonl"), key=lambda p: p.stat().st_mtime) if d.is_dir() else []
    return found[-1] if found else None


def last_report(path: Path) -> Report | None:
    last = None
    with open(path, errors="replace") as f:
        for line in f:
            try:
                x = json.loads(line)
            except ValueError:
                continue
            if x.get("type") != "assistant":
                continue
            content = (x.get("message") or {}).get("content") or []
            for part in content if isinstance(content, list) else []:
                if isinstance(part, dict) and part.get("type") == "text" and MARK in part.get("text", ""):
                    last = Report(path, x.get("timestamp", ""), part["text"])
    return last


def find(cfg: Config, name: str, worktree: Path | str) -> Report | None:
    t = transcript(cfg, name, worktree)
    return last_report(t) if t else None


def names(rep: Report | None, verdict: str, sha: str) -> str | None:
    """The prefix of `sha` (7+ hex digits) the report gives after `verdict`, or None."""
    if rep is None:
        return None
    for m in re.finditer(rf"{re.escape(verdict)}\W{{0,3}}\s*([0-9a-f]{{7,40}})\b", rep.text):
        if sha.startswith(m.group(1)):
            return m.group(1)
    return None
