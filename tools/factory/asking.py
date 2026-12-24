"""A question about an entry, in one step: what a comparison found and control cannot settle becomes a registered question, the
entry names it, and the owner's answer to it is their word (docs/sprints/center/k13-what-the-pages-need.md).

`draft` fills the question from the entry and from what the comparison found; control gives what only it can know. `name_it` puts
the question's id on the entry. `ruled` puts the answer there, once control records what follows from it.
"""

from __future__ import annotations

import fcntl
from contextlib import contextmanager
from dataclasses import dataclass

from . import briefs, comparing, entries, questions, state, surprises
from .config import Config

SHOWN = 5
"""Surprises, and rows, that a question shows. One that covers more says where all are listed."""
NOT_HERE = ("ask", "sources", "data", "kind", "plan", "on_landing")
"""Fields of an entry that a question does not change."""
PARTS = {"missed": (surprises.MISSED,), "beyond": (surprises.MOVED, surprises.ANSWER, surprises.UNSTATED)}
"""Which surprises each part of a promise tells."""


@dataclass
class Draft:
    entry: dict
    fields: dict         # what changes on the entry
    question: dict
    keys: list[str]      # the surprises that a yes settles
    as_found: list[str]  # their texts in the question: a comparison's, not held to control's plain words
    sources: list[str]
    replace: str | None  # the question it takes the place of

    @property
    def about(self) -> dict:
        return {"entry": self.entry["id"], "keys": self.keys}


# ---------------------------------------------------------------- asking


@contextmanager
def lock(cfg: Config):
    """Around the whole step, from the draft to the entry that names the question: two at once would leave two questions open and
    one of them named by nobody."""
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    with open(cfg.state_dir / "about.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def draft(cfg: Config, ident: str, given: dict, keys: list[str], asker: str | None, replace: str | None = None) -> Draft:
    """The question about an entry, filled where `given` leaves something out. `given` is a question, and under `entry` it may hold
    fields of the entry, as `entry set` takes them; what the comparison proposes stands where it holds none. `keys`: the surprises it
    asks about; by default all that are told under this promise. `replace`: a question named to be replaced."""
    given = dict(given)
    fields = given.pop("entry", None) or {}
    if not isinstance(fields, dict):
        raise entries.EntryError("entry: an object of the entry's fields, as factory entry set takes them")
    if odd := [k for k in NOT_HERE if k in fields]:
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
    elif bad := briefs.problem_faults({**e, **fields}):
        raise entries.EntryError(*(f"entry: {f}" for f in bad))
    # one that no comparison found is a landing without a statement: its text names the pull request
    as_found = [_sentence(s["text"] if s["result"] else f"{s['set']} was changed without a word beforehand") for s in found[:SHOWN]]
    question = _filled(cfg, e, {**e, **fields}, given, found, as_found, asker or f"{state.CONTROL_PREFIX}{e['plan']}")
    return Draft(e, fields, question, [s["key"] for s in found], as_found, _results(cfg, found), _earlier(cfg, e, replace))


def _promise(cfg: Config, e: dict, fields: dict, found: list[dict]) -> dict:
    """What changes on a promise: what the comparison proposes for what nobody has given a word on, with control's own words over
    it. Something of it must wait for a word, or there is nothing to ask."""
    base = {}
    if "data" in e:
        why = comparing.why_open(comparing.Records(cfg), e)
        if why and why[0] in comparing.NOT_YET:
            raise entries.EntryError(f"{e['id']}: {why[1]}")
        if e["state"] in briefs.UNDONE or found and not briefs.waiting(e):
            base = _proposed(cfg, e, found)
    under = {**e, **base}
    for k in briefs.ASIDE:
        if isinstance(fields.get(k), dict) and isinstance(under.get(k), dict):
            fields = {**fields, k: _reworded(under[k], fields[k])}
    fields = {**base, **fields}
    whole = {**e, **fields}
    if bad := briefs.promise_faults({k: v for k, v in whole.items() if v is not None}):
        raise entries.EntryError(*(f"entry: {f}" for f in bad))
    if not briefs.waiting(whole):
        raise entries.EntryError(f"{e['id']}: nothing of it waits for a word, so there is nothing to ask: it is "
                                 f"{whole['state'].replace('_', ' ')}, and what did not come as it said (missed) or what else moved (beyond) "
                                 "is not there, or has its word. Something new goes into entry, in new words")
    return fields


def _proposed(cfg: Config, e: dict, found: list[dict]) -> dict:
    """What the comparison proposes, without the parts that have a word already and nothing new; and null for what the promise says
    and the comparison does not find any more."""
    try:
        base = comparing.proposal(cfg, e["id"])
    except comparing.CompareError:
        if e["state"] in briefs.UNDONE:
            raise
        return {}  # compared by hand, or found by the check of a release only: control says what it is
    kinds = {s["kind"] for s in found}
    for k, mine in PARTS.items():
        if e.get(k) and not kinds & set(mine):
            base.pop(k, None)
    if "missed" in e and base.get("state", e["state"]) != "missed":
        base["missed"] = None
    if "nothing_else" in e and "nothing_else" not in base:
        base["nothing_else"] = None
    return base


def _reworded(was: dict, now: dict) -> dict:
    """A part in control's words: what it leaves out stays, its rows above all. Other words on a part that has its word already tell
    something new, and take nothing of it along."""
    out = {**was, **now}
    if (was.get("word") or was.get("because")) and any(out.get(k) != was.get(k) for k in ("what", "detail")):
        out = {k: out.get(k) for k in {*now, "what", "detail"}}
    return {k: v for k, v in out.items() if v is not None}


def _filled(cfg: Config, e: dict, whole: dict, given: dict, found: list[dict], as_found: list[str], asker: str) -> dict:
    """The question with everything the records say. What is not theirs to say stays missing, and is named by the check of
    every question: what is recommended and why, what else it touches, where to look. What a yes settles is always shown."""
    if e["kind"] == "promise":
        parts = [whole[k] for k in briefs.ASIDE if briefs.waits(whole, k)]
        what = " ".join(_sentence(p["what"]) for p in parts)
        why = " ".join([f"The work is done. It had said: {_sentence(whole['said'])}", *(_sentence(p["detail"]) for p in parts)])
        rows = [*whole["rows"], *((whole["beyond"].get("shows") or []) if briefs.waits(whole, "beyond") else [])]
    else:
        what, rows = _sentence(whole["what"]), []
        why = f"Data that people read has changed, and nobody had said that it would. {_sentence(whole['cost'])}"
    more = len(found) - SHOWN
    given = {k: v for k, v in given.items() if v not in questions.EMPTY}
    options = [{"id": questions.FINE, "label": "Fine", "result": "It stays as it is now, and nothing more is done."},
               {"id": "back", "label": "Not what I meant", "result": "Control has it put right"
                                                                     + (", and the next comparison shows whether it was." if found else ".")}]
    q = {"weight": "large", "question": f"{what} Is that fine?", "why_now": why, "options": options, "evidence": [_row(r) for r in rows[:SHOWN]],
         "waiting_costs": _waiting(cfg, found), "discuss": asker,
         "sources": list(dict.fromkeys([*_results(cfg, found), *e["sources"]])), **given}
    if isinstance(q["evidence"], list) and all(isinstance(x, str) for x in q["evidence"]):
        q["evidence"] = list(dict.fromkeys([*q["evidence"], *as_found, *([f"And {more} more of that kind."] if more > 0 else [])]))
    options = q["options"] if isinstance(q["options"], list) else []
    if options and questions.FINE not in [o.get("id") for o in options if isinstance(o, dict)]:
        raise entries.EntryError(f"options: one must have the id {questions.FINE}: it is the one by which the owner accepts what is there")
    if more > 0 and not ("whole_list" in q and "decides" in q):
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


def _earlier(cfg: Config, e: dict, replace: str | None) -> str | None:
    """The question this one takes the place of: the one that asks about this entry and is not settled. One about something else is
    not closed by the way, and an answer that control has read and not ruled on is not thrown away."""
    asked = state.registered(cfg)
    named = asked.get(questions.current(asked, e.get("ask", "")))
    of = [q for q in asked.values() if (q.get("about") or {}).get("entry") == e["id"] and q["state"] in questions.UNSETTLED]
    q = named if named and named["state"] in questions.UNSETTLED else of[-1] if of else None
    if q is None:
        return replace
    if replace and not q["id"].startswith(replace):
        raise entries.EntryError(f"{e['id']} has question {q['id']} already, which is not settled: the new one takes the place of that one, not of {replace}")
    if q["state"] == questions.PICKED_UP:
        raise entries.EntryError(f"question {q['id']} has the owner's answer, and no ruling yet: record that first (factory record --ask {q['id']} \"<ruling>\")")
    if q not in of and not replace:
        raise entries.EntryError(f"{e['id']} names question {q['id']} already, and that one is {q['state'].replace('_', ' ')} and about something else: "
                                 f"settle or withdraw it first, or say --replace {q['id']}")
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
    """Control has recorded what follows from the answer to `ask`: the answer becomes the owner's word on the entry it was asked
    about, or, when the question does not say about which, on each promise that names it; and a yes settles the surprises it was
    about. What became of it, one line for each entry; also when nothing did, so that no answer is lost in silence."""
    asked = state.registered(cfg)
    q = asked.get(ask) or {}
    about = q.get("about")
    named = [e for e in entries.load_all(cfg) if "ask" in e and questions.current(asked, e["ask"]) == ask
             and (e["id"] == about["entry"] if about else e["kind"] == "promise" and briefs.waiting(e))]
    if not named:
        return [f"{about['entry']} does not name question {ask} (any more), so the answer is not on it: write there what it means "
                "(factory entry set), and settle its surprises (factory data settle)"] if about else []
    ids = ", ".join(e["id"] for e in named)
    keys = about["keys"] if about else []
    by_hand = f"factory data settle {named[0]['id']}{' <key>...' if keys else ''} --ask {ask}"
    if q["answer"] is None:
        return [f"{ids}: no answer is stored, so the kit does not know whether the owner accepts it: when they do, {by_hand}"]
    if q["answer"]["by"]:
        return [f"{ids}: {q['answer']['by']} answered it, and that is not the owner's word: it still waits"]
    yes = questions.accepts(q)
    if dry_run:
        return [f"would put the owner's answer on {ids}" + (f", and settle {len(keys)} surprise(s)" if yes and keys else "")]
    return [_became(e, *entries.answered(cfg, e["id"], ask, keys, yes), yes, by_hand) for e in named]


def _became(e: dict, word: bool, n: int, yes: bool, by_hand: str) -> str:
    """One line on what an answer did to its entry."""
    if e["kind"] == "problem":
        said = f"{e['id']} waited for this answer: say how it stands now (factory entry set {e['id']} --state ...)"
    elif word:
        said = f"{e['id']}: the owner's answer is on it"
    else:
        said = f"{e['id']}: the answer is NOT on it: what waits there was changed after the question was asked, so the owner has not seen it (ask again)"
    if yes:
        return said + (f"; {n} surprise(s) settled" if n else "")
    return said + f"; it stays open{f' with {n} surprise(s)' if n else ''} until it is put right, or, when the owner's words accept it, {by_hand}"
