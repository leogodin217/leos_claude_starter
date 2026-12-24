"""Plain words: what a text the owner reads may not hold (rule 1 of the daily brief). One list for briefs, entries and
questions for the owner; a project adds its own record words with `[brief] words`. And whole characters (`halves`), in
every text that is stored."""

from __future__ import annotations

import re
from typing import Iterable, Iterator

RECORD_WORDS = ("golden", "emit", "bundle", "sidecar", "digest", "freeze", "worktree", "re-vendor")
CODES = re.compile(r"\bPR ?#?\d+|#\d+|\b[0-9a-f]{8,}\b", re.I)
ITEM = re.compile(r"\b[A-PRTUW-Z]\d[a-z]?\b")
"""An item code (A1, K3, F2b). Not Q, S or V: Q4, S3 and V2 are ordinary words."""
NOT_SHOWN = {"id", "sources", "session", "discuss", "ask", "decision", "road", "recommended", "recommended_by", "state",
             "proof", "weight", "entry", "sets", "set", "table", "columns", "where", "measure", "query", "plan", "whole_list", "run"}
"""Fields that hold a name, an id, a place, a command or a query, not text of the page."""


def shown(x, label: str = "") -> Iterator[tuple[str, str]]:
    """Every text of `x` a page shows, each with the name of its field."""
    if isinstance(x, dict):
        for k, v in x.items():
            if k not in NOT_SHOWN:
                yield from shown(v, f"{label} {k}".strip())
    elif isinstance(x, list):
        for v in x:
            yield from shown(v, label)
    elif isinstance(x, str):
        yield label, re.sub(r"\{[\w-]+\|", "{", x)  # a letter's {option-id|words}


CLOCK = re.compile(r"\b(?:this (?:morning|afternoon|evening)|last night|tonight|yesterday|tomorrow)\b", re.I)


def clock_faults(x, but: Iterable[str] = ()) -> list[str]:
    """Each text of `x` that leans on the hour it is written; `but`: as in `faults`."""
    return [f"{label} says {m.group()!r}: name the day, it is read on another one".strip() for label, text in shown(x)
            if text not in but and (m := CLOCK.search(text))]


def faults(x, own: Iterable[str], but: Iterable[str] = ()) -> list[str]:
    """Each word of the records in the texts of `x`, with its field; `own` are the project's (Config.brief_words). `but`: texts
    that were checked when they were written and are copied, so a word added since does not count."""
    words = re.compile(rf"\b(?:{'|'.join(map(re.escape, [*RECORD_WORDS, *own]))})s?\b", re.I)
    return [f"{label} uses {m.group()!r}".strip() for label, text in shown(x) if text not in but for r in (CODES, ITEM, words)
            if (m := r.search(text))]


def halves(x, label: str = "") -> list[str]:
    """Each text of `x` that holds half a character (a lone surrogate), with its place. JSON allows one, as `"\\ud83d"`,
    and every command that later prints the text would crash on it."""
    if isinstance(x, dict):
        return [f for k, v in x.items() for f in (*halves(k, f"{label} a field's name".strip()),
                                                  *halves(v, f"{label} {k}".strip()))]
    if isinstance(x, list):
        return [f for n, v in enumerate(x, 1) for f in halves(v, f"{label} {n}".strip())]
    if isinstance(x, str) and any("\ud800" <= c <= "\udfff" for c in x):
        return [f"{label}: holds half a character (an emoji cut in two): send the text whole"]
    return []
