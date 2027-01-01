"""`factory report <name>`: a session's last "Control session:" text (replaces lastreport.py).

The transcript is the one the session's heartbeat names, or else the newest transcript in the
worktree's project folder (~/.claude/projects/<the worktree's path, every other character a dash>).
land and relaunch read instead the latest report that gives their verdict for the sha (`naming`).
"""

from __future__ import annotations

import hashlib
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


def reports(path: Path) -> list[Report]:
    """Every text block of the transcript that holds the mark, oldest first."""
    out = []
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
                    out.append(Report(path, x.get("timestamp", ""), part["text"]))
    return out


def last_report(path: Path) -> Report | None:
    found = reports(path)
    return found[-1] if found else None


def find(cfg: Config, name: str, worktree: Path | str) -> Report | None:
    t = transcript(cfg, name, worktree)
    return last_report(t) if t else None


def key(rep: Report | None) -> str | None:
    """What tells one report from another: a wake's stamp and a watcher compare it."""
    if rep is None:
        return None
    return hashlib.sha1(f"{rep.transcript}\n{rep.at}\n{rep.text}".encode()).hexdigest()[:16]


_KEYS: dict[Path, tuple[tuple[int, int], str | None]] = {}


def last_key(beat: dict | None) -> str | None:
    """`key` of the last report in the transcript the heartbeat names. A transcript that did not grow is not read again:
    a watcher asks every few seconds."""
    path = Path((beat or {}).get("transcript") or "/nonexistent")
    try:
        st = path.stat()
        now = (st.st_mtime_ns, st.st_size)
        if path not in _KEYS or _KEYS[path][0] != now:
            _KEYS[path] = (now, key(last_report(path)))
    except OSError:
        return None
    return _KEYS[path][1]


def first_line(rep: Report) -> str:
    """The report's text from the mark to the end of that line."""
    return rep.text[rep.text.index(MARK):].splitlines()[0].strip() if MARK in rep.text else rep.text.strip()


def naming(cfg: Config, name: str, worktree: Path | str, verdict: str, sha: str
           ) -> tuple[Report | None, str | None, list[Report]]:
    """The latest report that gives `verdict` with a prefix of `sha`, that prefix, and every report after it
    (D8 amendment 2026-12-20: a later report, such as one saying the sprint folder is removed, does not hide
    it). When none gives it: (None, None, every report)."""
    t = transcript(cfg, name, worktree)
    found = reports(t) if t else []
    for i in range(len(found) - 1, -1, -1):
        prefix = names(found[i], verdict, sha)
        if prefix:
            return found[i], prefix, found[i + 1:]
    return None, None, found


def names(rep: Report | None, verdict: str, sha: str) -> str | None:
    """The prefix of `sha` (7+ hex digits) the report gives after `verdict`, or None."""
    if rep is None:
        return None
    for m in re.finditer(rf"{re.escape(verdict)}\W{{0,3}}\s*([0-9a-f]{{7,40}})\b", rep.text):
        if sha.startswith(m.group(1)):
            return m.group(1)
    return None
