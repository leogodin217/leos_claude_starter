"""The owner's brief: one JSON file, checked, stored and printed as text (docs/sprints/center/k3-entries.md; the format
and its rules: vault note *daily brief: one file that the control center reads*).

`done_faults`, `problem_faults`, `promise_faults` and `step_faults` judge one entry of a brief; entries.py asks the
same functions, so an entry that was accepted fits a brief.
"""

from __future__ import annotations

import fcntl
import json
import re
import time
from datetime import datetime
from pathlib import Path

from . import questions, records, state, statements, trying, words
from .config import Config

SCHEMA = "brief/1"
PARTS = ("decisions", "problems", "done", "also_landed", "promises", "road", "working_now")
SOURCED = PARTS[:5]
PROBLEM_STATES = {"needs_you": "Needs you", "not_started": "Not started", "in_progress": "In progress",
                  "handled": "Handled"}
"""Each state and its heading, in the order the text tells them."""
PROMISE_STATES = {"kept": "Kept", "more_moved": "Kept, and something else moved",
                  "answers_changed": "Kept, but the answers changed", "missed": "Done, but not as it said", "not_done": "Not done yet",
                  "not_decided": "Not decided yet"}
UNDONE = ("not_done", "not_decided")
ASIDE = ("missed", "beyond")
"""On a promise: what did not come as it said, and what else moved. Each is `{what, detail}`, and waits for a word on it: `because`
(control explains it) or `word` (the owner's)."""
PROOFS = {"compared": "compared by someone other than the session that did the work",
          "fingerprint": "from the session's own fingerprints", "reported": "from the session's report"}

STEP_STATES = ("now", "next", "later", "yours")
"""A step of the road in a brief. One that is STEP_DONE has left it."""
STEP_DONE = "done"

PR = re.compile(r"pr:([\w-]+)#(\d+)")


class BriefError(Exception):
    pass


def when(text: str) -> datetime:
    """A time as briefs and entries write it; one without an offset is local. ValueError when it is not a time."""
    if not isinstance(text, str):
        raise ValueError(f"{text!r} is not a time")
    try:
        return datetime.fromisoformat(text).astimezone()
    except OverflowError as exc:
        raise ValueError(f"{text} is not a time: {exc}") from None


# ---------------------------------------------------------------- one entry of a brief


def text_faults(x: dict, *keys: str) -> list[str]:
    return [f"no {k}" if x.get(k) is None or isinstance(x[k], str) else f"{k} is not text" for k in keys
            if not isinstance(x.get(k), str) or not x[k].strip()]


def _choice(x: dict, key: str, allowed) -> list[str]:
    return [] if x.get(key) in tuple(allowed) else [f"{key} {x.get(key)!r} is not one of {', '.join(allowed)}"]


def _optional(x: dict, texts: tuple[str, ...], flags: tuple[str, ...] = ()) -> list[str]:
    """The faults of parts that may be left out, or be null: a page draws each one that is there."""
    there = [k for k in (*texts, *flags) if x.get(k) is not None]
    return text_faults(x, *(k for k in there if k in texts)) + [f"{k} is not true or false" for k in there
                                                                if k in flags and not isinstance(x[k], bool)]


def _list_faults(x: dict, key: str, needs: tuple[str, ...], may: str) -> list[str]:
    """The faults of an optional list of objects, each with the texts `needs` and maybe the text `may`."""
    found = x.get(key)
    if found is None:
        return []
    if not isinstance(found, list) or not all(isinstance(r, dict) for r in found):
        return [f"{key} is not a list of {{{', '.join((*needs, may))}}}"]
    return [f"{key} has {f}" for r in found for f in text_faults(r, *needs) + _optional(r, (may,))]


def done_faults(x: dict) -> list[str]:
    return text_faults(x, "title", "detail")


def problem_faults(x: dict) -> list[str]:
    return (text_faults(x, "what", "cost", "again", *(["left"] if "left" in x else [])) + _choice(x, "state", PROBLEM_STATES)
            + _optional(x, ("decision", "road")))


def step_faults(x: dict) -> list[str]:
    return text_faults(x, "what") + _choice(x, "state", (*STEP_STATES, STEP_DONE))


def promise_faults(x: dict) -> list[str]:
    bad = text_faults(x, "said") + _choice(x, "state", PROMISE_STATES) + _choice(x, "proof", PROOFS)
    undone, rows, beyond = x.get("state") in UNDONE, x.get("rows"), x.get("beyond")
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        bad.append("rows is not a list of {what, now, before}")
        rows = []
    elif not rows and not undone:
        bad.append("no rows: show one a reader recognises")
    for r in rows:
        bad += [f"a row has {f}" for f in text_faults(r, "what", "now", *(["before"] if "before" in r else []))]
    if undone and any("before" in r for r in rows):
        bad.append("shows a change that has not happened (a row with before)")
    if beyond is not None:
        bad += _beyond_faults(beyond)
    if undone:
        bad += [f"{says}, but nothing is done yet ({k})" for k, says in (
            ("beyond", "says that something moved"), ("asked", "shows answers from new data")) if x.get(k)]
    bad += _optional(x, ("note", "decision", "ask"), ("nothing_else",)) +_list_faults(x, "asked", ("ask", "before", "now"), "note")
    if x.get("weight") is not None:
        bad += _choice(x, "weight", ("large", "small"))
    missed = x.get("missed")
    if (x.get("state") == "missed") != (missed is not None):
        bad.append("missed says what did not come as it said, and goes with the state missed: " + ("give it" if missed is None else "the state is another"))
    elif missed is not None:
        bad += [f"missed has {f}" for f in text_faults(missed, "what", "detail", *(k for k in ("word", "because") if k in missed))] \
            if isinstance(missed, dict) else ["missed is not {what, detail, ...}"]
    if x.get("state") in ("more_moved", "answers_changed") and not beyond:
        bad.append("does not say what else moved (beyond)")
    if x.get("nothing_else") and (beyond or x.get("state") != "kept"):
        bad.append("says nothing else moved, but it is not kept and complete")
    return bad + (statements.faults(x["data"]) if "data" in x else [])


def _beyond_faults(x) -> list[str]:
    """What else moved: `shows` are its rows, `back` is the decision it becomes when the owner sends it back."""
    if not isinstance(x, dict):
        return ["beyond is not {what, detail, ...}"]
    bad = text_faults(x, "what", "detail") + _optional(x, ("word", "because"), ("needs_word",))
    bad += _list_faults(x, "shows", ("what", "now"), "before")
    back = x.get("back")
    if back is not None and not isinstance(back, dict):
        bad.append("back is not a decision")
    elif back:
        found = _options_shape(back) or _drawn_faults(back)
        found += text_faults(back, "question") if "question" in back else []  # without one it is asked by what moved; null would hide that
        if not found and back.get("options") and back.get("recommended") not in [None, *(o["id"] for o in back["options"])]:
            found = ["the recommendation is not one of its options"]
        bad += [f"back: {f}" for f in found]
    return [f"beyond has {f}" if f.startswith("no ") else f"beyond: {f}" for f in bad]


def waits(promise: dict, part: str) -> bool:
    """That part of ASIDE is there and has no word on it yet."""
    return bool((x := promise.get(part)) and not x.get("word") and not x.get("because"))


def waiting(promise: dict) -> str | None:
    """Which of ASIDE still waits for a word; None when nothing does."""
    return next((k for k in ASIDE if waits(promise, k)), None)


def _options_shape(d: dict) -> list[str]:
    """Whether the options and the evidence, where there are any, are lists that can be read."""
    options, evidence, bad = d.get("options"), d.get("evidence"), []
    if options is not None and not (
            isinstance(options, list) and all(isinstance(o, dict) and not text_faults(o, "id", "label") for o in options)):
        bad.append("options is not a list of {id, label, result}")
    if evidence is not None and not (isinstance(evidence, list) and all(isinstance(e, str) for e in evidence)):
        bad.append("evidence is not a list of facts")
    return bad


def _drawn_faults(d: dict) -> list[str]:
    """What is wrong with the parts a decision may be without, once its options can be read."""
    bad = _optional(d, ("short", "letter", "why_now", "because", "say", "waiting_costs", "discuss", "recommended_by", "invented", "touches",
                        "whole_list"))
    if d.get("road") is not None and not questions.is_road(d["road"], ("to",)):
        bad.append('road is not {"to": "<a step of the road>"}')
    options = d.get("options") or []
    for o in options:
        found = _optional(o, ("result", "fact", "also"), ("no_work",))
        if o.get("road") is not None and not questions.is_road(o["road"], ("from", "to")):
            found.append('road is not {"from": "<a step>", "to": "<a step>"}')
        bad += [f"option {o['id']}: {f}" for f in found]
    ids = [o["id"] for o in options]
    if len(set(ids)) != len(ids):
        bad.append("two options share an id")
    if isinstance(d.get("letter"), str):
        bad += questions.letter_faults(d["letter"], ids)
    return bad + (trying.faults(d["try"]) if d.get("try") is not None else [])


def _decision_faults(d: dict) -> list[str]:
    bad = text_faults(d, "id", "question", "recommended", "because")
    bad += _choice(d, "weight", ("large", "small")) + questions.size_faults(d)
    options, evidence = d.get("options"), d.get("evidence")
    if d.get("weight") != "large":
        bad += text_faults(d, "say") + (_options_shape(d) or _drawn_faults(d))
    else:
        bad += text_faults(d, "why_now", "waiting_costs", "discuss")
        if not isinstance(options, list) or not options or not all(isinstance(o, dict) for o in options):
            return bad + ["no options"]
        bad += [f"an option has {f}" for o in options for f in text_faults(o, "id", "label", "result")]
        if not isinstance(evidence, list) or not evidence or not all(isinstance(e, str) for e in evidence):
            bad.append("no evidence")
        if d.get("recommended") not in [o.get("id") for o in options]:
            bad.append("the recommendation is not one of its options")
        if not _options_shape(d):
            bad += _drawn_faults(d)
    return list(dict.fromkeys(bad))


FAULTS = {
    "decisions": _decision_faults, "problems": problem_faults, "done": done_faults, "promises": promise_faults,
    "also_landed": lambda x: text_faults(x, "what"),
    "road": lambda x: text_faults(x, "what", *(k for k in ("id", "plan") if k in x)) + _choice(x, "state", STEP_STATES)
    + _optional(x, ("session", "decision")),
    "working_now": lambda x: text_faults(x, "session", "what"),
}
NAMES = {"decisions": "decision", "problems": "problem", "promises": "promise"}
TELLS = {"problems": ("problem",), "done": ("done", "step"), "also_landed": ("done", "step"), "promises": ("promise",)}
"""Which kinds of entry each part tells (its `entry`). A step is told there once it is done; until then the road has it."""


# ---------------------------------------------------------------- the whole brief


def shape(b) -> list[str]:
    """What must hold before anything else can be read."""
    if not isinstance(b, dict):
        return ["a brief is a JSON object"]
    bad = [] if b.get("schema") == SCHEMA else [f"schema {b.get('schema')!r} is not {SCHEMA}"]
    bad += text_faults(b, "headline", "written_by")
    try:
        start, end = when(b["covers"]["from"]), when(b["covers"]["to"])
        written = when(b["written_at"])
        if not start < end <= written:
            bad.append("covers must run from an earlier to a later time, and end no later than written_at")
    except (KeyError, TypeError, ValueError):
        bad.append("written_at, covers.from and covers.to must be times (2026-01-31T07:30)")
    for part in PARTS:
        if not isinstance(b.get(part), list) or not all(isinstance(x, dict) for x in b[part]):
            bad.append(f"{part} is not a list of entries")
    missing = b.get("missing", [])
    if not isinstance(missing, list) or not all(isinstance(m, str) and m.strip() for m in missing):
        bad.append("missing is not a list of sentences")
    invented = b.get("invented") or []
    if not all(isinstance(t, str) and t.strip() for t in (invented if isinstance(invented, list) else [invented])):
        bad.append("invented is not a sentence or a list of them")
    return bad + words.halves(b)


def landings(cfg: Config, b: dict) -> tuple[dict[str, dict], list[str]]:
    """What landed in the brief's period, `<repo>#<n>` for each merge on each told repo's main with its title, time and
    branch, and what went wrong."""
    found, bad = {}, []
    for r in cfg.told_repos():
        log = records.git(r.path, "log", f"origin/{r.main}", "--first-parent", "--merges", "--format=%ct %s%n%b%x00",
                          f"--since={when(b['covers']['from']).isoformat()}",
                          f"--until={when(b['covers']['to']).isoformat()}")
        if log.returncode:
            bad.append(f"{r.name}: cannot read what landed in {r.path}: {log.stderr.strip()[:200]}")
        for one in log.stdout.split("\0"):
            if m := re.match(r"(\d+) Merge pull request #(\d+)(?: from [^/\s]+/(\S+))?[^\n]*\n(.*)", one.strip() + "\n", re.S):
                found[f"{r.name}#{m[2]}"] = {"title": m[4].strip().split("\n")[0], "at": float(m[1]), "branch": m[3]}
    return found, bad


def _told(parts) -> set[str]:
    return {f"{r}#{n}" for r, n in PR.findall(json.dumps(parts))}


def faults(cfg: Config, b) -> list[str]:
    """Every fault of a brief that shows without asking what landed."""
    bad = shape(b)
    if bad:
        return bad
    asks, copied = state.registered(cfg), set()
    for part in PARTS:
        for x in b[part]:
            name = named(part, x)
            own = _record_texts(cfg, asks, x)
            copied |= own
            found = FAULTS[part](x) + words.faults(x, cfg.brief_words, own)
            sources = x.get("sources")
            if part in SOURCED and not (isinstance(sources, list) and sources
                                        and all(isinstance(s, str) for s in sources)):
                found.append("no source")
            bad += [f"{name}: {f}" for f in found]
    bad += [f"{k}: {f}" for k in ("headline", "missing") for f in words.faults(b.get(k), cfg.brief_words)]
    asked = [d.get("id") for d in b["decisions"]]
    if len({str(i) for i in asked}) != len(asked):
        bad.append("two decisions share an id")
    bad += [f"problem {p.get('id')}: needs you, but no decision asks" for p in b["problems"]
            if p.get("state") == "needs_you" and p.get("decision") not in asked]
    bad += [f"promise {p.get('id')}: decision {p['decision']!r} is none of this brief's" for p in b["promises"]
            if p.get("decision") is not None and p["decision"] not in asked]
    ahead = [r.get("id") for r in b["road"]]  # a list: what a writer gives may be no text, and have no hash
    bad += [f"{named(part, x)}: road {i!r} is no step of the road" for part in ("decisions", "problems") for x in b[part]
            for i in on_road(x) if i not in ahead]
    known = {r.name for r in cfg.told_repos()}
    bad += [f"source pr:{x}: no repo of that name in the configuration" for x in sorted(_told(b))
            if x.split("#")[0] not in known and f"pr:{x}" not in copied]
    waiting = set(re.findall(r'"(landing:[^"]*)"', json.dumps(b)))
    return bad + [f"source {x}: it has not landed" for x in sorted(waiting)]


def on_road(x: dict) -> list:
    """The steps that a problem (the one it blocks), or a decision and its options (where the work belongs), name."""
    options = x["options"] if isinstance(x.get("options"), list) else []
    spots = [y["road"] for y in (x, *options) if isinstance(y, dict) and y.get("road") is not None]
    return [i for s in spots for i in (s.values() if isinstance(s, dict) else [s])]


def named(part: str, x: dict) -> str:
    """An item of a brief, for a fault."""
    return f"{NAMES.get(part, part)} {x.get('id') or str(x.get('what', ''))[:30]}"


def _record_texts(cfg: Config, asks: dict[str, dict], x: dict) -> set[str]:
    """The texts of the question or entries an item names: they were judged when they were written, and what is copied from
    them stays right when a word or a repo leaves the configuration later."""
    ask = x.get("ask")
    found = [asks.get(ask) if isinstance(ask, str) else None, *(_entry(cfg, i) for i in told_entries(x))]
    return set(_texts([r for r in found if r]))


def _texts(x) -> list[str]:
    return [x] if isinstance(x, str) else [t for v in (x.values() if isinstance(x, dict) else x if isinstance(x, list) else [])
                                           for t in _texts(v)]


def _entry(cfg: Config, ident) -> dict:
    """A stored entry that was not withdrawn, or {}."""
    if not isinstance(ident, str) or not re.fullmatch(r"[a-z0-9-]+", ident):
        return {}
    e = state.read_json(cfg.entries_dir / f"{ident}.json") or {}
    return {} if e.get("withdrawn") else e


def _ask_faults(d: dict, asked: dict[str, dict]) -> list[str]:
    """What keeps the page from passing this decision's answer on: the question it names is not there, or it says or
    offers something else, so that a button would store what the owner did not read."""
    ask = d.get("ask")
    if ask in (None, ""):
        return []
    q = asked.get(ask) if isinstance(ask, str) else None
    if q is None:
        return [f"ask {ask!r}: there is no such question (factory asks --all lists them)"]
    if q["form"] != questions.FULL:
        return [f"ask {ask}: that question is not registered in full (factory ask --file), so it has no answers to choose"]
    if q["state"] == questions.REPLACED:
        return [f"ask {ask}: question {questions.current(asked, ask)} took its place: name that one, and say what it says"]
    if q["state"] == questions.WITHDRAWN:
        return [f"ask {ask}: that question was withdrawn: {q['closed']['reason']}"]
    bad = [f"{k} is {d.get(k)!r}, but question {ask} has {q[k]!r}" for k in ("question", "recommended") if d.get(k) != q[k]]
    if d.get("weight") == "small" and d.get("say") != (stored := questions.choices(q)[q["recommended"]]):
        bad.append(f"say is {d.get('say')!r}, but accepting question {ask} stores {stored!r}")
    if d.get("try") != q.get("try"):
        bad.append(f"try is not that of question {ask}, which says where the thing is and how to try it: copy it whole" if "try" in q
                   else f"try: question {ask} has none")
    here, there = _offers(d.get("options")), _offers(q["options"])
    return bad + ([f"it offers {here}, but question {ask} offers {there}"] if here != there else [])


def _word_faults(cfg: Config, p: dict, b: dict, asked: dict[str, dict]) -> list[str]:
    """What keeps a promise from its question, whose answer is the owner's word on it: the page sends it where `decision`, or the
    decision with the same `ask`, says."""
    ask, of = p.get("ask"), {d.get("id"): d.get("ask") for d in b["decisions"] if isinstance(d.get("id"), str)}
    entry = _entry(cfg, p.get("entry"))
    stands = asked.get(questions.current(asked, entry["ask"])) if "ask" in entry else None
    if waiting(p) and stands and stands["state"] in questions.UNSETTLED and ask != stands["id"]:
        return [f"its entry's question {stands['id']} asks for the word it waits for: name it (ask), and the decision that asks it"]
    if ask is None:
        return []
    if not isinstance(ask, str) or ask not in asked:
        return [f"ask {ask!r}: there is no such question (factory asks --all lists them)"]
    if asked[ask]["state"] in questions.UNSETTLED and ask not in of.values():
        return [f"ask {ask}: no decision of this brief asks it"]
    if isinstance(p.get("decision"), str) and of.get(p["decision"], ask) != ask:
        return [f"decision {p['decision']!r} does not ask {ask}"]
    return []


def _offers(options) -> str:
    """The options' ids and labels as one text, in the order of the ids: a page may show them in another."""
    if not isinstance(options, list) or not all(isinstance(o, dict) for o in options):
        return repr(options) if options else "nothing"
    return "; ".join(sorted(f"{o.get('id')} = {o.get('label')}" for o in options)) or "nothing"


def warnings(cfg: Config, b: dict) -> list[str]:
    """What the writer of a brief without faults should know before storing it."""
    asked = state.registered(cfg)
    unasked = [d["id"] for d in b["decisions"] if not d.get("ask")]
    unasked += [f"promise {p.get('id')}" for p in b["promises"] if not p.get("ask") and not p.get("decision") and (
        waits(p, "missed") or waits(p, "beyond") and p["beyond"].get("needs_word") is not False)]  # it waits for the owner's word
    out = [f"cannot be answered from the page, for want of an ask: {', '.join(unasked)}"] if unasked else []
    return out + [f"decision {d['id']}: its question is {asked[d['ask']]['state'].replace('_', ' ')}, so it takes no "
                  "answer any more" for d in b["decisions"]
                  if d.get("ask") and asked[d["ask"]]["state"] in (questions.PICKED_UP, questions.RULED)] + _gap(cfg, b)


def _gap(cfg: Config, b: dict) -> list[str]:
    """The time between the end of what the briefs written before this one cover, and its start."""
    before = [load(cfg, n)["covers"]["to"] for n in names(cfg) if n < name_of(b)]
    end, start = max(before, key=when, default=None), b["covers"]["from"]
    if end is None or when(start) <= when(end):
        return []
    return [f"a gap: the briefs before it end at {end}, this one starts at {start}, and what happened between is told in none "
            f"(factory entry list --since {end})"]


def is_ahead(step: dict) -> bool:
    return step["state"] != STEP_DONE


def is_landing(step: dict) -> bool:
    """It is done with the landing it waits for. `land` may be between the merge and the entries, and a merge by hand settles none:
    a brief written then tells it as done, and whether the merge is there the writer's records say (entries._as_landed)."""
    return step.get("on_landing", {}).get("state") == STEP_DONE


def told_entries(x: dict) -> list:
    """The ids of the entries this part of a brief tells: its `entry` is one, or a list when it tells several."""
    named = x.get("entry", [])
    return named if isinstance(named, list) else [named]


def _entry_faults(cfg: Config, part: str, x: dict) -> list[str]:
    if "entry" not in x:
        return []
    if part == "promises" and not isinstance(x["entry"], str):  # its state and rows are one entry's
        return ["entry is not one entry's id"]
    told = [(i, _entry(cfg, i)) for i in told_entries(x)]
    return [f"no {TELLS[part][0]} has the entry {i!r}" for i, e in told if e.get("kind") not in TELLS[part]] + [
        f"the step {i!r} is not done" for i, e in told if e.get("kind") == "step" and is_ahead(e) and not is_landing(e)]


def check(cfg: Config, b) -> tuple[list[str], int]:
    """Every fault of a brief, and how many landings its period had."""
    if bad := shape(b):
        return bad, 0
    bad = faults(cfg, b)
    asked = state.registered(cfg)
    bad += [f"decision {d.get('id')}: {f}" for d in b["decisions"] for f in _ask_faults(d, asked)]
    bad += [f"promise {p.get('id')}: {f}" for p in b["promises"] for f in _word_faults(cfg, p, b, asked)]
    # Everything that landed in the period is somewhere in the brief (rule 2).
    landed, unread = landings(cfg, b)
    # The entry it names is what lets go of the old copy (entries.kept_copies).
    bad += [f"{named(part, x)}: {f}" for part in TELLS for x in b[part] for f in _entry_faults(cfg, part, x)]
    bad += unread + [f"landed but not told: {x}" for x in sorted(set(landed) - _told(b))]
    # Finished work belongs to this period, unless its entry was written or corrected after the one it landed in. A promise may
    # be proven later than its work landed.
    bad += [f"told but not landed in the period: {pr}" for pr in sorted(
        {pr for x in b["done"] + b["also_landed"] for pr in _told(x) - _told([_entry(cfg, i) for i in told_entries(x)])} - set(landed))]
    return bad, len(landed)


# ---------------------------------------------------------------- as text


def _low(s: str) -> str:
    return s[0].lower() + s[1:]


def _size(d: dict) -> str:
    """How large a decision is, before anybody says yes to it."""
    many = (d.get("decides") or 1) > 1
    return ((f" It settles {d['decides']} things at once; the whole list: {d['whole_list'].removeprefix('file:')}." if many else "")
            + (f" *It also touches:* {d['touches']}" if d.get("touches") else ""))


def _more(d: dict) -> str:
    """What else a small decision has: nobody accepts an answer without seeing how large it is and what the others are."""
    others = [o["label"] for o in d.get("options") or [] if o.get("id") != d["recommended"] and o.get("label")]
    return ("".join(f" {e}" for e in d.get("evidence") or []) + (f" *Or: {'; '.join(others)}.*" if others else "") + _size(d)
            + (f" *Recommended by {d['recommended_by']}.*" if d.get("recommended_by") else ""))


def text(b: dict) -> str:
    """A checked brief as prose (markdown)."""
    day = when(b["written_at"])
    out = [f"# {day:%A} {day.day} {day:%B}, {day:%H:%M}", "", b["headline"], "", "## Needs you", ""]
    for n, d in enumerate((d for d in b["decisions"] if d["weight"] == "large"), 1):
        out += [f"**{n}. {d['question']}** {d['why_now']}{_size(d)}", ""]
        out += [*trying.markdown(d["try"]), ""] if d.get("try") else []
        out += [f"- **{o['label']}**{' (recommended)' if o['id'] == d['recommended'] else ''}: {o['result']}"
                for o in d["options"]]
        by = f" *Recommended by {d.get('recommended_by') or 'control'}.*"
        out += ["", f"Why: {d['because']}{by} {' '.join(d['evidence'])}", "", f"If you wait: {d['waiting_costs']}", ""]
    small = [d for d in b["decisions"] if d["weight"] == "small"]
    if small:
        out += ["**Small ones, each with an answer you can accept:**", ""]
        for d in small:
            out.append(f"- {d['question']} *{d['say']}* {d['because']}{_more(d)}")
            out += ["", *(f"  {line}".rstrip() for line in trying.markdown(d["try"])), ""] if d.get("try") else []
        out += [""] if out[-1] else []
    out += ["## What went wrong", ""]
    for st, head in PROBLEM_STATES.items():
        out += [f"- **{head}.** {p['what']} *Cost:* {p['cost']} *Again?* {p['again']}"
                + (f" *Still wrong:* {p['left']}" if "left" in p else "")
                for p in b["problems"] if p["state"] == st]
    out += ["", "## What got done", ""] + [f"- **{x['title'].rstrip('.')}.** {x['detail']}" for x in b["done"]]
    if b["also_landed"]:
        out += [f"- Also: {'; '.join(_low(x['what']) for x in b['also_landed'])}."]
    out += ["", "## Did it do what it promised?", ""]
    for p in b["promises"]:
        rows = "; ".join(f"{r['what']}: " + (f"{r['before']}, now {r['now']}" if "before" in r else r["now"])
                         for r in p["rows"])
        rows = f" {rows}." if rows else ""
        note = f" {p['note']}" if p.get("note") else ""
        more = "".join(f" **{x['what'].rstrip('.')}.** {x['detail']} {x.get('word') or x.get('because') or 'Waits for your word.'}"
                       for x in (p.get(k) for k in ASIDE) if x)
        out += [f"- **{PROMISE_STATES[p['state']]}:** {p['said']}{rows}{note}{more} ({PROOFS[p['proof']]})"]
    out += ["", "## The road to the release", ""]
    for plan in (plans := list(dict.fromkeys(r.get("plan") for r in b["road"]))):
        if len(plans) > 1:
            out += [*([""] if out[-1] else []), f"Plan {plan}:", ""]
        out += [f"{n}. {r['what']}{' (now)' if r['state'] == 'now' else ''}"
                for n, r in enumerate((r for r in b["road"] if r.get("plan") == plan), 1)]
    if b["working_now"]:
        out += ["", "Working now: " + "; ".join(f"{w['session']} ({_low(w['what'])})" for w in b["working_now"]) + "."]
    if b.get("missing"):
        out += ["", "## Not in the records", "", *(f"- {m}" for m in b["missing"])]
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- stored


def name_of(b: dict) -> str:
    return f"{when(b['written_at']):%Y-%m-%dT%H%M}"


def names(cfg: Config) -> list[str]:
    """The stored briefs' names (`2026-12-23T0738`), newest first."""
    return sorted((p.stem for p in cfg.briefs_dir.glob("*.json")), reverse=True)


def load(cfg: Config, name: str) -> dict:
    path = cfg.briefs_dir / f"{name}.json"
    if name not in names(cfg):
        raise BriefError(f"no brief {name}: the newest is {next(iter(names(cfg)), 'none')}")
    b = state.read_json(path)
    if b is None:
        raise BriefError(f"{path} cannot be read")
    return b


def add(cfg: Config, b: dict) -> str:
    """Store a brief that passed its check; its name, the time it was written."""
    name = name_of(b)
    if name in names(cfg):
        if load(cfg, name) != b:
            raise BriefError(f"brief {name} is there already, and it differs: a brief is not edited; write a new one")
        return name
    state.write_json(cfg.briefs_dir / f"{name}.json", b)
    return name


def summary(cfg: Config, name: str, b: dict) -> dict:
    return {"name": name, "read_at": read_at(cfg, name), **{k: b[k] for k in ("written_at", "written_by", "covers", "headline")},
            "counts": {k: len(b[k]) for k in ("decisions", "problems", "done", "promises")}}


# ---------------------------------------------------------------- read


def _reads(cfg: Config, name: str) -> list[dict]:
    """Every click, oldest first: `{"at", "read"}`."""
    return (state.read_json(cfg.reads_dir / f"{name}.json") or {}).get("clicks", [])


def read_at(cfg: Config, name: str) -> str | None:
    """When the owner said that they had read this brief; None when they have not, or took it back."""
    last = next(iter(_reads(cfg, name)[-1:]), {})
    return last["at"] if last.get("read") else None


def mark(cfg: Config, name: str, read: bool) -> str | None:
    """Record that the owner read a brief, or takes that back; when it was read. The same click again changes nothing."""
    load(cfg, name)
    cfg.reads_dir.mkdir(parents=True, exist_ok=True)
    with open(cfg.reads_dir / ".lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        if bool(read_at(cfg, name)) != read:
            now = datetime.fromtimestamp(time.time()).astimezone().isoformat(timespec="seconds")
            state.write_json(cfg.reads_dir / f"{name}.json",
                             {"brief": name, "clicks": [*_reads(cfg, name), {"at": now, "read": read}]})
        return read_at(cfg, name)


def unread_from(cfg: Config) -> datetime | None:
    """The point up to which the owner has read everything: from the beginning of the first brief to the end of each read
    one that reaches back to where the ones before it end. So what a brief left unread tells is told again, and so is what
    happened between two briefs. None when no brief is stored."""
    spans = sorted((when(b["covers"]["from"]), when(b["covers"]["to"]), read_at(cfg, n) is not None)
                   for n in names(cfg) for b in [load(cfg, n)])
    point = spans[0][0] if spans else None
    for start, end, read in spans:
        if read and start <= point:
            point = max(point, end)
    return point
