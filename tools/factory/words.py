"""Plain words: what a text the owner reads may not hold (rule 1 of the daily brief). One list for briefs, entries and
questions for the owner; a project adds its own record words with `[brief] words`."""

from __future__ import annotations

import re
from typing import Iterable, Iterator

RECORD_WORDS = ("golden", "emit", "bundle", "sidecar", "digest", "freeze", "worktree", "re-vendor")
CODES = re.compile(r"\bPR ?#?\d+|#\d+|\b[0-9a-f]{8,}\b", re.I)
ITEM = re.compile(r"\b[A-PRTUW-Z]\d[a-z]?\b")
"""An item code (A1, K3, F2b). Not Q, S or V: Q4, S3 and V2 are ordinary words."""
NOT_SHOWN = {"id", "sources", "session", "discuss", "ask", "decision", "road", "recommended", "recommended_by", "state",
             "proof", "weight", "entry", "sets", "set", "table", "columns", "where", "measure"}
"""Fields that hold a name, an id or a query, not text of the page."""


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


def faults(x, own: Iterable[str]) -> list[str]:
    """Each word of the records in the texts of `x`, with its field; `own` are the project's (Config.brief_words)."""
    words = re.compile(rf"\b(?:{'|'.join(map(re.escape, [*RECORD_WORDS, *own]))})s?\b", re.I)
    return [f"{label} uses {m.group()!r}".strip() for label, text in shown(x) for r in (CODES, ITEM, words)
            if (m := r.search(text))]
