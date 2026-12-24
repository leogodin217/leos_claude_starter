"""What a question for the owner holds, what it lacks, and how it reads (design docs/sprints/center/k2-questions.md).

The fields have the names a brief's `decisions` have, so a brief writer copies them as they are. Nothing here reads
or writes a file: the store is in state.py.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Iterable

from . import trying, words

NEEDS = {
    "large": ("question", "why_now", "try", "options", "recommended", "because", "evidence", "touches", "waiting_costs",
              "discuss", "sources"),
    "small": ("question", "try", "decides", "recommended", "because", "say", "sources"),
}
"""What each weight cannot do without. `try` may say that there is nothing to look at (trying.NOTHING)."""

TEXTS = ("question", "why_now", "recommended", "because", "say", "waiting_costs", "discuss", "recommended_by", "short",
         "letter", "invented", "touches", "whole_list")
LISTS = ("evidence", "sources")
FIELDS = ("weight", "options", "road", "decides", "try", *TEXTS, *LISTS)
OPTION_TEXTS = ("id", "label", "result")
OPTION_FIELDS = (*OPTION_TEXTS, "fact", "also", "no_work", "road")

OPEN, ANSWERED, PICKED_UP, RULED = "open", "answered", "picked_up", "ruled"
WITHDRAWN, REPLACED = "withdrawn", "replaced"
UNSETTLED = (OPEN, ANSWERED, PICKED_UP)

FINE = "fine"
"""On a question about an entry (`about`): the option by which the owner accepts what is there."""

FULL, SHORT, LINE = "full", "short", "line"
"""Where a question comes from: JSON with every field, today's flags, a worker's `ask:` status line."""

OWNER_PAGE, STATUS_PAGE, COMMAND_LINE = "owner-page", "status-page", "command-line"
PAGES = (OWNER_PAGE, STATUS_PAGE)

EMPTY = (None, "", [], {})
"""A field given as one of these counts as not given."""

_ID = re.compile(r"[a-z0-9][a-z0-9-]*")
_CHOICE = re.compile(r"\{([^{}|]*)\|[^{}]*\}")


# ---------------------------------------------------------------- what is wrong with a question


def _is_text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def given(q: dict) -> dict:
    return {k: trying.given(v) if k == "try" else v for k, v in q.items() if v not in EMPTY}


def to_store(q: dict) -> dict:
    """A question without problems as it is kept: `try` is where a thing is and how to try it, or is not there."""
    q = given(q)
    t = q.pop("try")
    return q if t == trying.NOTHING else {**q, "try": trying.whole(t)}


def problems(q, own_words: Iterable[str] = (), as_found: Iterable[str] = ()) -> list[str]:
    """Everything that keeps `q` from being a full question, each naming its field; empty when it is one. Its texts
    are in plain words, as a brief's are; `own_words` are the project's record words. `as_found`: texts of a comparison, which
    nobody can say in other words without hiding what a yes settles."""
    if not isinstance(q, dict):
        return ["the question must be a JSON object"]
    q = given(q)
    bad = []
    for k in q:
        if k in ("id", "ask"):
            bad.append(f"{k}: the kit gives a question its id; leave it out")
        elif k not in FIELDS:
            bad.append(f"{k}: not a field of a question")
    weight = q.get("weight")
    if not isinstance(weight, str) or weight not in NEEDS:
        bad.append("weight: say large (needs thought) or small (an answer to accept)")
    else:
        bad += [f"{k}: missing (a {weight} question needs it)" + (f": {trying.ASKS}" if k == "try" else "")
                for k in NEEDS[weight] if k not in q]
    bad += [f"{k}: must be a text" for k in TEXTS if k in q and not _is_text(q[k])]
    for k in LISTS:
        if k in q and not (isinstance(q[k], list) and all(_is_text(x) for x in q[k])):
            bad.append(f"{k}: must be a list of texts")
    bad += size_faults(q)
    if "try" in q:
        bad += trying.denied(q) if q["try"] == trying.NOTHING else trying.faults(q["try"])
    if "road" in q and not is_road(q["road"], ("to",)):
        bad.append('road: must be {"to": "<a step of the road>"}')
    if "options" in q:
        bad += _option_problems(q)
    elif _is_text(q.get("recommended")) and not _ID.fullmatch(q["recommended"]):
        bad.append("recommended: without options it is the id of the accepted answer, such as yes; the answer itself"
                   " goes in say")
    if "options" not in q and _is_text(q.get("letter")):
        bad += letter_faults(q["letter"], [])
    texts = {k: v for k, v in q.items() if k in FIELDS}
    return bad + words.faults(texts, own_words, as_found) + words.clock_faults(texts, as_found)


def size_faults(q: dict) -> list[str]:
    """A question that settles many things says where all of them are listed, and is never a small one: one yes to it is
    not a small yes. `decides`: how many things it settles that the owner could want to answer differently."""
    n = 1 if q.get("decides") is None else q["decides"]
    if not isinstance(n, int) or isinstance(n, bool) or n < 1:
        return ["decides: must be a whole number from 1: how many things it settles that could be answered differently"]
    bad = []
    if n > 1 and q.get("weight") == "small":
        bad.append(f"decides: {n} things are not one small yes: make it large, with an option for a part of them or for none")
    if n > 1 and not q.get("whole_list"):
        bad.append(f"whole_list: missing: say where all {n} are listed (file:<path>)")
    if _is_text(q.get("whole_list")) and not re.fullmatch(r"file:\S.*", q["whole_list"]):
        bad.append(f"whole_list: {q['whole_list']!r} is not file:<path>")
    return bad


def is_road(value, ends: tuple[str, ...]) -> bool:
    return isinstance(value, dict) and bool(value) and set(value) <= set(ends) and all(_is_text(x) for x in value.values())


def _option_problems(q: dict) -> list[str]:
    options = q["options"]
    if not isinstance(options, list) or not all(isinstance(o, dict) for o in options):
        return ["options: must be a list of objects with id, label and result"]
    bad = []
    if len(options) < 2:
        bad.append("options: one option is no choice; give two or more")
    ids = []
    for n, o in enumerate(options, 1):
        name = f"option {o['id'] if _is_text(o.get('id')) else n}"
        bad += [f"{name}: no {k}" for k in OPTION_TEXTS if not _is_text(o.get(k))]
        bad += [f"{name}: {k} is not a field of an option" for k in o if k not in OPTION_FIELDS]
        bad += [f"{name}: {k} must be a text" for k in ("fact", "also") if k in o and not _is_text(o[k])]
        if "no_work" in o and not isinstance(o["no_work"], bool):
            bad.append(f"{name}: no_work must be true or false")
        if "road" in o and not is_road(o["road"], ("from", "to")):
            bad.append(f'{name}: road must be {{"from": "<a step>", "to": "<a step>"}}')
        if _is_text(o.get("id")):
            if not _ID.fullmatch(o["id"]):
                bad.append(f"{name}: an id is lower-case letters, digits and dashes")
            if o["id"] in ids:
                bad.append(f"{name}: two options have this id")
            ids.append(o["id"])
    if _is_text(q.get("recommended")) and q["recommended"] not in ids:
        bad.append(f"recommended: {q['recommended']!r} is none of the options ({', '.join(ids)})")
    best = next((o.get("label") for o in options if o.get("id") == q.get("recommended")), None)
    if q.get("weight") == "small" and _is_text(best) and _is_text(q.get("say")) and q["say"] != best:
        bad.append(f"say: accepting it stores the recommended option's label, {best!r}: give both the same words")
    return bad + (letter_faults(q["letter"], ids) if _is_text(q.get("letter")) else [])


def letter_faults(letter: str, ids: list[str]) -> list[str]:
    """`letter` holds each option as `{id|words}`, and nothing else in that form."""
    named = _CHOICE.findall(letter)
    return ([f"letter: does not offer option {i}" for i in ids if i not in named]
            + [f"letter: offers {i!r}, which is no option" for i in named if i not in ids])


# ---------------------------------------------------------------- one question, as everything reads it


def state_of(ask: dict, answer: dict | None, ruling: dict | None) -> str:
    closed = ask.get("closed")
    if closed:
        return closed.get("how", WITHDRAWN) if isinstance(closed, dict) else WITHDRAWN
    if ruling:
        return RULED
    if answer:
        return PICKED_UP if answer.get("seen") else ANSWERED
    return OPEN


def view(ask: dict, form: str, answer: dict | None, ruling: dict | None, in_status: bool) -> dict:
    """A stored ask (or a status line as one) with its answer, ruling and state, in the one shape of design §4.
    `in_status`: a running session's `ask:` line says it now. `about`, where the kit filled it from an entry (asking.py): that
    entry, and the keys of the surprises it asks about."""
    options = [o if isinstance(o, dict) else {"id": str(n), "label": str(o), "result": ""}
               for n, o in enumerate(ask.get("options") or [], 1)]
    closed = ask.get("closed")
    return {
        **{k: ask[k] for k in (*FIELDS, "about") if k in ask},
        "id": ask["id"], "form": form, "state": state_of(ask, answer, ruling), "in_status": in_status,
        "session": ask.get("session", ""), "plan": ask.get("plan"), "created": ask.get("created"),
        "replaces": ask.get("replaces"), "weight": ask.get("weight"), "question": ask.get("question", ""),
        "options": options, "recommended": ask.get("recommended"),
        "recommendation": ask.get("recommendation", ""), "impact": ask.get("impact", ""),
        "answered": answer is not None,
        "answer": None if answer is None else {
            "text": answer["answer"], "option": answer.get("option"),
            "words": answer["words"] if "words" in answer else answer["answer"],
            "from": answer.get("from"), "by": answer.get("by"), "at": answer.get("at"),
            "picked_up_at": answer.get("seen_at")},
        "ruling": {k: ruling.get(k) for k in ("at", "text")} if ruling else None,
        "closed": None if not closed else {
            k: (closed if isinstance(closed, dict) else {"how": WITHDRAWN}).get(k)
            for k in ("at", "how", "reason", "replaced_by")},
    }


def current(by_id: dict[str, dict], ident: str) -> str:
    """The question that stands where `ident` was asked: itself, or the last of those that took its place."""
    while (q := by_id.get(ident)) and q["state"] == REPLACED and q["closed"]["replaced_by"]:
        ident = q["closed"]["replaced_by"]
    return ident


def choices(ask: dict) -> dict[str, str]:
    """What an answer may choose: id -> the words it stands for. A small question without options has one, its
    recommended answer."""
    if ask.get("options"):
        return {o["id"]: o["label"] for o in ask["options"]}
    if ask.get("recommended") and ask.get("say"):
        return {ask["recommended"]: ask["say"]}
    return {}


def answer_text(ask: dict, option: str | None, words: str) -> str:
    """The whole answer as text: what the option says, then the owner's own words."""
    if option is None:
        return words
    chosen = choices(ask)[option].strip()
    if not words:
        return chosen
    return f"{chosen}{'' if chosen[-1:] in '.!?' else '.'} {words}"


def accepts(v: dict) -> bool:
    """The answer to a question about an entry takes what is there as it is. Words alone say yes or no to a reader only."""
    return bool(v.get("about") and v["answer"] and v["answer"]["option"] == FINE)


def as_word(v: dict) -> str:
    """The owner's word as an entry and a brief have it: a sentence to them, with its day. When no answer is stored it is
    control that quotes them, and the sentence says so."""
    at = datetime.fromtimestamp((v["answer"] or v["ruling"])["at"])
    day = f"{at.day} {at:%B}"
    if v["answer"] is None:
        return f"Control wrote down on {day} what you said: “{v['ruling']['text']}”"
    said = v["answer"]["words"]
    if accepts(v):
        return f"You accepted it on {day}" + (f": “{said}”" if said else ".")
    return f"You said on {day}: “{v['answer']['text']}”"


# ---------------------------------------------------------------- as text


def origin(answer: dict) -> str:
    """Where an answer came from, for a reader."""
    source, by = answer.get("from"), answer.get("by")
    if source == OWNER_PAGE:
        return "the owner's page"
    if source == STATUS_PAGE:
        return "the status page"
    if source == COMMAND_LINE:
        return f"the command line, by {by}" if by else "the command line, outside any session"
    return "a source that was not recorded"


def answered_by(answer: dict) -> str:
    """The start of "… answered <session>": the owner only where a page says so."""
    if answer.get("from") in PAGES:
        return "Owner answered"
    if answer.get("from") == COMMAND_LINE:
        return f"{answer.get('by') or 'The command line'} answered"
    return "Answered"


def short_lines(v: dict) -> list[str]:
    """What follows the question where many are listed: how much it settles, and its options or the answer it asks to accept."""
    if v["form"] != FULL:
        return []
    many = [f"settles {v['decides']} things at once: {v['whole_list']}"] if v.get("decides", 1) > 1 else []
    if not v["options"]:
        return [*many, f"recommended: {v['say']}"]
    return many + ["options: " + "; ".join(f"{o['id']} = {o['label']}{' (recommended)' if o['id'] == v['recommended'] else ''}"
                                    for o in v["options"])]


def lines(v: dict) -> list[str]:
    """The whole question under its first line, as `factory asks` prints it."""
    out = [f"why now: {v['why_now']}"] if v.get("why_now") else []
    if v.get("decides"):
        out.append(f"settles: {v['decides']}" + (f" things at once: {v['whole_list']}" if v["decides"] > 1 else " thing"))
    if v.get("touches"):
        out.append(f"also touches: {v['touches']}")
    if v.get("try"):
        out += trying.lines(v["try"])
    for o in v["options"]:
        best = " (recommended)" if o["id"] == v["recommended"] else ""
        out.append(f"{o['id']}: {o['label']}{best}" + (f". {o['result']}" if o["result"] else ""))
    if v.get("say"):
        out.append(f"recommended: {v['say']}")
    if v.get("because"):
        out.append(f"because: {v['because']}" + (f" (recommended by {v['recommended_by']})" if v.get("recommended_by") else ""))
    out += [f"evidence: {x}" for x in v.get("evidence") or []]
    for key, label in (("recommendation", "recommendation"), ("impact", "impact"), ("waiting_costs", "waiting costs"),
                       ("discuss", "discuss with")):
        if v.get(key):
            out.append(f"{label}: {v[key]}")
    if v.get("sources"):
        out.append(f"sources: {', '.join(v['sources'])}")
    if v.get("about"):
        out.append(f"about: {v['about']['entry']}" + (f", surprises {', '.join(v['about']['keys'])}" if v["about"]["keys"] else ""))
    if v["answer"]:
        out.append(f"answer: {v['answer']['text']} (from {origin(v['answer'])})")
    if v["ruling"]:
        out.append(f"ruling: {v['ruling']['text']}")
    if v["closed"]:
        c = v["closed"]
        out.append(f"replaced by {c['replaced_by']}" if c["how"] == REPLACED else f"withdrawn: {c['reason'] or '-'}")
    return out
