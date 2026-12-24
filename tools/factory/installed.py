"""Whether Claude Code runs the kit's hooks: the settings block in docs/factory.md (§ Installing the hooks) held against the
owner's Claude settings. The guide's block is the one list of them. Read only: nobody but the owner's word changes settings.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .config import KIT

GUIDE = KIT.parent / "docs" / "factory.md"
# Machine-level, like the error record: a practice factory names the settings its own sessions are started with.
SETTINGS = Path(os.environ.get("FACTORY_SETTINGS", "~/.claude/settings.json")).expanduser()

_SCRIPT = re.compile(r"(\S*)/tools/hooks/(factory_\w+\.py)")


def block(guide: Path = GUIDE) -> dict:
    """The settings block: {"hooks": {event: [{"matcher", "hooks": [...]}]}}."""
    return json.loads(re.search(r"^## Installing the hooks\n.*?^```json\n(.*?)^```", guide.read_text(), re.S | re.M).group(1))


def _hooks(settings: dict) -> dict[tuple[str, str], list[dict]]:
    """(event, script) -> how the kit's script is registered there: its fields, the matcher among them."""
    out: dict[tuple[str, str], list[dict]] = {}
    for event, groups in (settings.get("hooks") or {}).items():
        for group in groups:
            for h in group.get("hooks") or []:
                if m := _SCRIPT.search(str(h.get("command") or "")):
                    folder = Path(os.path.expandvars(m[1].strip("\"'"))).expanduser()
                    out.setdefault((event, m[2]), []).append({
                        **h, "command": h["command"].replace(m[1], "<kit>"), "kit": folder,
                        "matcher": "*" if group.get("matcher") in (None, "", "*") else group["matcher"]})
    return out


def problems(settings_file: Path | None = None) -> list[str]:
    """What the settings lack, or hold otherwise than the block says: one line per script and fault."""
    path = SETTINGS if settings_file is None else settings_file
    try:
        settings = json.loads(path.read_text())
        have = _hooks(settings)
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        return [f"no hook of the kit runs: cannot read {path} ({type(exc).__name__}: {exc})"]
    want = _hooks(block())
    faults: dict[tuple[str, tuple[str, str]], list[str]] = {}
    for key in [*want, *(k for k in have if k not in want)]:
        event, script = key
        for fault in _faults(want.get(key), have.get(key, [])):
            faults.setdefault((script, fault), []).append(event)
    out = [f"hook {script} {what} on {', '.join(events)}{more} ({path}; the block: docs/factory.md, Installing the hooks)"
           for (script, (what, more)), events in faults.items()]
    return (["every hook is switched off: disableAllHooks"] if settings.get("disableAllHooks") else []) + out


def _faults(want: list[dict] | None, have: list[dict]) -> list[tuple[str, str]]:
    """Each fault as the words before and after the events it is on."""
    if want is None:
        return [("is", ", where the kit has no use for it")]
    if not have:
        return [("is missing", "")]
    if len(have) > len(want):
        return [("is there more than once", "")]
    (w,), (h,) = want, have
    out = [("differs", f": {k} is {_shown(h.get(k))}, not {_shown(w.get(k))}")
           for k in sorted({*w, *h} - {"kit"}) if h.get(k) != w.get(k)]
    if h["kit"].resolve() not in (w["kit"].resolve(), KIT.parent):
        out.append(("runs from another copy of the kit", f": {h['kit']}"))
    return out


def _shown(x) -> str:
    return "not set" if x is None else json.dumps(x)
