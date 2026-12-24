"""Where the thing is that a question is about, and how the owner tries it: `try` on a question and on a brief's decision
(design docs/sprints/center/k12-where-and-how.md).

`{"where": "<a web address or a whole path>", "steps": [{"do", "where" or "run", "see"}]}`. `faults` judges its form and reads
nothing; `not_there` looks on this machine, once, when the question is asked.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
from urllib.parse import urlsplit

from . import words

NOTHING = "nothing"
"""In place of the object: control says that there is nothing to look at. It is not stored."""
FORM = ('{"where": "<a web address or a whole path>", "steps": [{"do": "<a sentence>", "run": "cd <folder> && <command>", "see": "<what one then '
        'sees>"}, {"do": "<a sentence>", "where": "<what to open>"}]}')
ASKS = (f"can the owner look at, open or run what this is about? Then say where it is and how, for someone who has done nothing yet: "
        f'{FORM}. Else: "{NOTHING}"')
STEPS, SENTENCE, COPIED = 8, 200, 300
"""The most steps, characters of a sentence, and characters of a place or a command."""

_ADDRESS = re.compile(r"https?://", re.I)
_PLACEHOLDER = re.compile(r"\bpath/to/|\bYOUR_\w+")
_HOLE = re.compile(r"<[A-Za-z](?:[^<>|&;]*[^<>|&;\s])?>|…|(?<!\S)\.\.\.(?!\S)")
_QUOTED = re.compile(r"""'[^']*'|"[^"]*\"""")
"""In a command, what is quoted may hold `<b>` or `...` and mean it."""
_CD = re.compile(r"""cd ((?:[^\s&;|<>'"\\$`]|\\.|'[^']*'|"[^"\\$`]*")+)(?: *&& *(\S.*))?""")
_COMMAND = re.compile(r"""(?:\w+=(?:'[^']*'|"[^"]*"|[^\s'"`(])* +)*([\w.~/+-]+)(?=$|[\s;&|<>])""")
"""The first command after its assignments; no match where only a shell can tell, as after `X=$(...)`."""
_POINTS = re.compile(r"(?<![\w/.~])(?:~|/(?:home|mnt|tmp|srv|opt|usr|var|etc|root|Users)(?:/[\w.-]+)*)/[\w.-]+|\bhttps?://\S+|\blocalhost:\d+"
                     r"|\b(?:see|look|judge) for yourself\b|\b(?:have|take) a look\b|\bbefore you (?:answer|decide|choose)\b"
                     r"|\b(?:try|open|run|read|watch|play|look at|listen to) (?:it|them) yourself\b", re.I)
"""What a text holds when it sends its reader to a thing: a path, an address, or words such as "before you answer"."""


def is_address(text: str) -> bool:
    return bool(_ADDRESS.match(text))


# ---------------------------------------------------------------- its form


def _line_faults(x, most: int) -> list[str]:
    if not isinstance(x, str) or not x.strip():
        return ["missing"]
    if not x.isprintable():
        return ["must be one line of visible characters"]
    return [f"{len(x)} characters, of {most} at most"] if len(x) > most else []


def _copied_faults(x, command: bool = False) -> list[str]:
    if bad := _line_faults(x, COPIED):
        return bad
    m = _PLACEHOLDER.search(x) or _HOLE.search(_QUOTED.sub("''", x) if command else x)
    return [f"{m.group()!r} is a placeholder: give the real thing"] if m else []


def _place_faults(x) -> list[str]:
    if bad := _copied_faults(x):
        return bad
    if is_address(x):
        try:
            at = urlsplit(x)
            good = bool(at.hostname) and at.username is None and not re.search(r"\s", x)
        except ValueError:
            good = False
        return [] if good else [f"{x!r} is not a web address that opens"]
    if x.startswith(("/", "~/")):
        return []
    return [f"{x!r} is neither a web address (http or https) nor a whole path: begin a path with / or ~/"]


def _parts(run: str) -> tuple[str, str] | None:
    """The folder a command goes to first, `~` written out, and what it does there; None when it does not begin so."""
    m = _CD.fullmatch(run.strip())
    folder = shlex.split(m[1])[0] if m else ""
    home = bool(m) and (m[1] == "~" or m[1].startswith("~/"))  # a quoted ~ is a folder of that name
    if not home and not folder.startswith("/"):
        return None
    return os.path.expanduser(folder) if home else folder, m[2] or ""


def _step_faults(s: dict) -> list[str]:
    bad = [f"{k} is not a field of a step (do, where, run, see)" for k in s if k not in ("do", "where", "run", "see")]
    bad += [f"{k}: {f}" for k in ("do", "see") if k == "do" or k in s for f in _line_faults(s.get(k), SENTENCE)]
    if "where" in s:
        bad += [f"where: {f}" for f in _place_faults(s["where"])]
    if "run" in s:
        found = _copied_faults(s["run"], command=True)
        if not found and _parts(s["run"]) is None:
            found = [f"{s['run']!r} works only where the step before it ended: begin with the folder, cd /a/whole/path && ..."]
        bad += [f"run: {f}" for f in found]
    if "where" in s and "run" in s:
        bad.append("opens a thing (where) and runs a command (run): make two steps")
    return bad


def given(t):
    """`t` without the fields of its steps that are null: they count as not given, as in the rest of a question."""
    if not isinstance(t, dict) or not isinstance(t.get("steps"), list):
        return t
    return {**t, "steps": [{k: v for k, v in s.items() if v is not None} if isinstance(s, dict) else s for s in t["steps"]]}


def faults(t) -> list[str]:
    """What is wrong with the form of `try`, without a look at this machine."""
    if not isinstance(t, dict):
        return [f"try: must be {FORM}"]
    bad = [f"try: {k} is not a field of it (where, steps)" for k in t if k not in ("where", "steps")]
    bad += [f"try where: {f}" for f in _place_faults(t.get("where"))]
    steps = t.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= STEPS or not all(isinstance(s, dict) for s in steps):
        return [*bad, f"try steps: must be a list of 1 to {STEPS} steps, each with do"]
    return bad + [f"try step {n}: {f}" for n, s in enumerate(steps, 1) for f in _step_faults(s)]


def denied(q: dict) -> list[str]:
    """Where a question whose `try` says "nothing" sends the owner to something all the same."""
    texts = {k: v for k, v in q.items() if k != "try"}
    return [f'{label} says {m.group()!r}, and try says "{NOTHING}": give try the place and the steps, or say it without that'
            for label, text in words.shown(texts) if (m := _POINTS.search(text))]


# ---------------------------------------------------------------- on this machine


def whole(t: dict) -> dict:
    """With `~` written out in every path: it is pasted into other programs than a shell too."""
    out = {**t, "where": os.path.expanduser(t["where"])}
    return {**out, "steps": [{**s, "where": os.path.expanduser(s["where"])} if "where" in s else s for s in t["steps"]]}


def not_there(t: dict) -> list[str]:
    """What a `try` of the right form names and this machine has not. An address is not called: a step may be what starts it."""
    places = [("try where", t["where"]), *((f"try step {n} where", s["where"]) for n, s in enumerate(t["steps"], 1) if "where" in s)]
    bad = [f"{label}: there is no {x} on this machine" for label, x in places
           if not is_address(x) and not os.path.exists(os.path.expanduser(x))]
    for n, s in enumerate(t["steps"], 1):
        if "run" not in s:
            continue
        folder, command = _parts(s["run"])
        if not os.path.isdir(folder):
            bad.append(f"try step {n} run: there is no folder {folder} on this machine")
        elif (m := _COMMAND.match(command)) and not _runs(folder, m[1]):
            bad.append(f"try step {n} run: {m[1]!r} is no command in {folder}")
    return bad


def _runs(folder: str, name: str) -> bool:
    """Whether a shell in `folder` would find the command `name`; it is not run."""
    return subprocess.run(["bash", "-c", 'cd -- "$1" && type -t -- "$2"', "bash", folder, os.path.expanduser(name)],
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=10).returncode == 0


# ---------------------------------------------------------------- as text


def lines(t: dict) -> list[str]:
    """For a terminal."""
    out = [f"where it is: {t['where']}"]
    for n, s in enumerate(t["steps"], 1):
        out.append(f"  {n}. {s['do']}")
        out += [f"     {label}: {s[k]}" for k, label in (("where", "open"), ("run", "run"), ("see", "then")) if k in s]
    return out


def markdown(t: dict) -> list[str]:
    """For a brief."""
    copied = lambda x: x if is_address(x) else f"`` {x} ``" if "`" in x else f"`{x}`"
    return [f"Where it is: {copied(t['where'])}", "",
            *(f"{n}. {s['do']}" + "".join(f" {copied(s[k])}" for k in ("where", "run") if k in s)
              + (f" *Then:* {s['see']}" if "see" in s else "") for n, s in enumerate(t["steps"], 1))]
