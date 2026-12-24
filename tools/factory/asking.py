"""A question about an entry, in one step: what a comparison found and control cannot settle becomes a registered question, the
entry names it, and the owner's answer to it is their word (docs/sprints/center/k13-what-the-pages-need.md).

`draft` fills the question from the entry and from what the comparison found; control gives what only it can know. `name_it` puts
the question's id on the entry. `ruled` puts the answer there, once control records what follows from it.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import briefs, comparing, entries, questions, state, surprises
from .config import Config

OPTIONS = [{"id": questions.FINE, "label": "Fine", "result": "It stays as it is now, and nothing more is done."},
           {"id": "back", "label": "Not what I meant", "result": "Control has it put right, and the next comparison shows whether it was."}]
SHOWN = 5
"""Surprises, and rows, that a question shows. One that covers more says where all are listed."""


@dataclass
class Draft:
    entry: dict
    fields: dict     # what changes on the entry
    question: dict
    keys: list[str]  # the surprises that a yes settles
    sources: list[str]
    replace: str | None  # an earlier question about this entry that is not settled

    @property
    def about(self) -> dict:
        return {"entry": self.entry["id"], "keys": self.keys}


# ---------------------------------------------------------------- asking


def draft(cfg: Config, ident: str, given: dict, keys: list[str], asker: str | None) -> Draft:
    """The question about an entry, filled where `given` leaves something out. `given` is a question, and under `entry` it may hold
    fields of the entry, as `entry set` takes them; what the comparison proposes stands where it holds none. `keys`: the surprises it
    asks about; by default all that are told under this promise."""
    given = dict(given)
    fields = given.pop("entry", None) or {}
    if not isinstance(fields, dict):
        raise entries.EntryError("entry: an object of the entry's fields, as factory entry set takes them")
    if odd := [k for k in ("ask", "sources", "data") if k in fields]:
        raise entries.EntryError(f"entry: {', '.join(odd)}: not here (factory entry set)")
    e = entries.find(cfg, ident)
    if e["kind"] not in ("promise", "problem"):
        raise entries.EntryError(f"{e['id']} is a {e['kind']}: a question is about a promise, or about the problem that tells what no promise states")
    if "on_landing" in e:
        raise entries.EntryError(f"{e['id']}: a change of it waits for its landing: ask when that is done")
    there = [s for found in entries.unsettled(cfg).values() for s in found]
    if keys:
        found = entries.pick(there, e, keys)
    elif e["kind"] == "promise":
        found = [s for s in there if e["id"] in s["entries"]]
    else:
        raise entries.EntryError(f"{e['id']} is a problem: name the surprises it tells (--key; factory data list)")
    if e["kind"] == "promise":
        fields = _promise(cfg, e, fields, found)
    whole = {**e, **fields}
    question = _filled(cfg, e, whole, given, found, asker or f"{state.CONTROL_PREFIX}{e['plan']}")
    return Draft(e, fields, question, [s["key"] for s in found], _results(cfg, found), _earlier(cfg, e))


def _promise(cfg: Config, e: dict, fields: dict, found: list[dict]) -> dict:
    """What changes on a promise: what the comparison proposes while nobody has said how it came, with control's own words over
    it. Something of it must wait for a word, or there is nothing to ask."""
    r, base = comparing.Records(cfg), {}
    if "data" in e:
        why = comparing.why_open(r, e)
        if why and why[0] in comparing.NOT_YET:
            raise entries.EntryError(f"{e['id']}: {why[1]}")
        if e["state"] in briefs.UNDONE or e["state"] == "kept" and found:
            base = comparing.proposal(cfg, e["id"])
    under = {**e, **base}
    for k in briefs.ASIDE:  # reworded, it keeps its rows
        if isinstance(fields.get(k), dict) and isinstance(under.get(k), dict):
            fields = {**fields, k: {x: v for x, v in {**under[k], **fields[k]}.items() if v is not None}}
    fields = {**base, **fields}
    whole = {**e, **fields}
    if bad := briefs.promise_faults({k: v for k, v in whole.items() if v is not None}):
        raise entries.EntryError(*(f"entry: {f}" for f in bad))
    if not briefs.waiting(whole):
        raise entries.EntryError(f"{e['id']}: nothing of it waits for a word, so there is nothing to ask: it is "
                                 f"{whole['state'].replace('_', ' ')}, and what did not come as it said (missed) or what else moved (beyond) "
                                 "is not there, or has its reason")
    return fields


def _filled(cfg: Config, e: dict, whole: dict, given: dict, found: list[dict], asker: str) -> dict:
    """The question with everything the records say. What is not theirs to say stays missing, and is named by the check of
    every question: what is recommended and why, what else it touches, where to look."""
    if e["kind"] == "promise":
        parts = [whole[k] for k in briefs.ASIDE if briefs.waits(whole, k)]
        what = " ".join(_sentence(p["what"]) for p in parts)
        why = " ".join([f"The work is done. It had said: {_sentence(whole['said'])}", *(_sentence(p["detail"]) for p in parts)])
        rows = [*whole["rows"], *(r for p in parts for r in p.get("shows") or [])]
    else:
        what, rows = _sentence(whole["what"]), []
        why = f"Data that people read has changed, and nobody had said that it would. {_sentence(whole['cost'])}"
    # one that no comparison found is a landing without a statement: its text names the pull request
    shown = [_row(r) for r in rows[:SHOWN]] + [_sentence(s["text"] if s["result"] else f"{s['set']} was changed without a word beforehand")
                                               for s in found[:SHOWN]]
    more = len(found) - SHOWN
    given = {k: v for k, v in given.items() if v not in questions.EMPTY}
    q = {"weight": "large", "question": f"{what} Is that fine?", "why_now": why, "options": OPTIONS,
         "evidence": list(dict.fromkeys(shown)) + ([f"And {more} more of that kind."] if more > 0 else []),
         "waiting_costs": _waiting(cfg, found), "discuss": asker,
         "sources": list(dict.fromkeys([*_results(cfg, found), *e["sources"]])), **given}
    options = q["options"] if isinstance(q["options"], list) else []
    if options and questions.FINE not in [o.get("id") for o in options if isinstance(o, dict)]:
        raise entries.EntryError(f"options: one must have the id {questions.FINE}: it is the one by which the owner accepts what is there")
    if more > 0 and not q.get("whole_list"):
        raise entries.EntryError(f"{len(found)} surprises are more than a question shows ({SHOWN}): ask about some of them (--key), or say how many "
                                 "things it settles and where all are listed (decides, whole_list)")
    if q["weight"] == "small" and "say" not in q:  # the answer that is accepted
        q |= {"say": o["label"] for o in options if isinstance(o, dict) and o.get("id") == q.get("recommended") and "label" in o}
    return q


def _sentence(text: str) -> str:
    text = text.strip()
    return text if text[-1:] in ".!?" else f"{text}."


def _row(r: dict) -> str:
    return _sentence(f"{r['what']}: {r['before']}, now {r['now']}" if r.get("before") else f"{r['what']}: {r['now']}")


def _waiting(cfg: Config, found: list[dict]) -> str:
    """What it costs to leave it open, as this project has set its gates."""
    c = cfg.comparison if found else None
    held = [text for how, text in ((c.close, "the plan that made it cannot close"), (c.release, "the data does not go out to its readers"))
            if how == "hold"] if c else []
    return "Every brief tells it again until you have answered." + (f" Until then {' and '.join(held)}." if held else "")


def _results(cfg: Config, found: list[dict]) -> list[str]:
    """The files that show what was found."""
    files = [cfg.releases_dir / f"{s['release']}.json" if "release" in s else surprises.path(cfg, {"set": s["set"], "id": s["result"]})
             for s in found if s["result"]]
    return list(dict.fromkeys(f"file:{f}" for f in files))


def _earlier(cfg: Config, e: dict) -> str | None:
    """The question the entry names now, which this one takes the place of. One about something else is not closed by the way."""
    asked = state.registered(cfg)
    q = asked.get(questions.current(asked, e.get("ask", "")))
    if q is None or q["state"] not in questions.UNSETTLED:
        return None
    if (q.get("about") or {}).get("entry") != e["id"]:
        raise entries.EntryError(f"{e['id']} names question {q['id']} already, and that one is {q['state'].replace('_', ' ')}: settle or withdraw it "
                                 "first, or name the new one with --replace")
    return q["id"]


def check(cfg: Config, d: Draft) -> list[str]:
    """What would keep the entry from taking its fields, before anything is stored."""
    try:
        entries.check_change(cfg, d.entry["id"], d.fields, d.sources)
    except entries.EntryError as exc:
        return [f"entry: {p}" for p in exc.problems]
    return []


def name_it(cfg: Config, d: Draft, ask: str) -> dict:
    """Put the fields and the question's id on the entry; a problem waits for the owner from now on."""
    fields = {**d.fields, "ask": ask, **({"state": "needs_you"} if d.entry["kind"] == "problem" else {})}
    try:
        return entries.change(cfg, d.entry["id"], fields, d.sources)
    except entries.EntryError as exc:
        raise entries.EntryError(f"question {ask} is registered, and {d.entry['id']} does not name it yet: the same command again does it",
                                 *exc.problems) from None


# ---------------------------------------------------------------- the owner's answer


def ruled(cfg: Config, ask: str, dry_run: bool = False) -> list[str]:
    """Control has recorded what follows from the answer to `ask`: the answer becomes the owner's word on every entry that names the
    question, and a yes settles the surprises it was about. What became of it, one line for each entry."""
    asked = state.registered(cfg)
    q = asked.get(ask)
    about = (q or {}).get("about") or {}
    named = [e for e in entries.load_all(cfg) if "ask" in e and questions.current(asked, e["ask"]) == ask
             and (e["id"] == about.get("entry") or e["kind"] == "promise" and briefs.waiting(e))]
    if not named:
        return []
    ids = ", ".join(e["id"] for e in named)
    if q["answer"] is None:
        return [f"{ids}: no answer is stored, so the kit does not know whether the owner accepts it: factory data settle <entry> <key> --ask {ask}"]
    if q["answer"]["by"]:
        return [f"{ids}: {q['answer']['by']} answered it, and that is not the owner's word: it still waits"]
    yes = questions.accepts(q)
    if dry_run:
        return [f"would put the owner's answer on {ids}" + (f", and settle {len(about['keys'])} surprise(s)" if yes and about["keys"] else "")]
    out = []
    for e in named:
        n = entries.answered(cfg, e["id"], ask, about.get("keys", []) if e["id"] == about.get("entry") else [], yes)
        out.append(f"{e['id']}: the owner's answer is on it" + ("" if not n else f", and {n} surprise(s) settled" if yes else
                   f"; {n} surprise(s) stay open: put it right, and the next comparison no longer finds them, or, when the owner's words accept it, "
                   f"factory data settle {e['id']} <key> --ask {ask}"))
    return out
