"""Entries: one short plain-word note when something lands, breaks or is promised, and one for each step of the road ahead,
written by control straight after reading the report; a brief is written from them later (docs/sprints/center/k3-entries.md).

`<state_dir>/entries/<id>.json`, one file each. An entry whose source is `landing:<session>` waits for that landing:
`land` refuses without one, and after the merge puts the pull request's number in its place (`settle`).
"""

from __future__ import annotations

import fcntl
import re
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from . import briefs, copies, plans, questions, records, state, statements, surprises, words
from .config import Config

SCHEMA = "entry/1"
FIELDS = {
    "done": ("title", "detail"),
    "problem": ("what", "cost", "again", "state", "left", "ask", "road"),
    "promise": ("said", "rows", "state", "proof", "note", "missed", "beyond", "nothing_else", "asked", "weight", "ask", "data"),
    "step": ("what", "state", "session", "ask"),
}
"""What the writer of each kind may give, beside COMMON; the first field is the one the id is made from."""
COMMON = ("kind", "plan", "sources")
FAULTS = {"done": briefs.done_faults, "problem": briefs.problem_faults, "promise": briefs.promise_faults,
          "step": briefs.step_faults}
LANDING = "landing:"
START = "start"
"""In place of a step's id: before the first step of the road."""
SOURCES = {
    "pr": re.compile(r"pr:[\w-]+#\d+"), "landing": re.compile(r"landing:\S+"),
    "ruling": re.compile(r"ruling:\d{4}-\d\d-\d\d \d\d:\d\d"), "finding": re.compile(r"finding:\S+"),
    "report": re.compile(r"report:\S+"), "file": re.compile(r"file:\S.*"),
}
SOURCE_FORMS = ("pr:<repo>#<n>, landing:<session>, ruling:<YYYY-MM-DD HH:MM>, finding:<slug>, report:<session> or "
                "file:<path>")


class EntryError(Exception):
    """A refusal; `problems` names each thing that is wrong."""

    def __init__(self, *problems: str):
        super().__init__("; ".join(problems))
        self.problems = list(problems)


def _iso(ts: float | None = None) -> str:
    return datetime.fromtimestamp(time.time() if ts is None else ts).astimezone().isoformat(timespec="seconds")


def _landings(sources) -> list[str]:
    return [s for s in sources if isinstance(s, str) and s.startswith(LANDING)] if isinstance(sources, list) else []


# ---------------------------------------------------------------- the store


@contextmanager
def _lock(cfg: Config):
    """One writer at a time: a landing in the background changes entries while control writes others."""
    cfg.entries_dir.mkdir(parents=True, exist_ok=True)
    with open(cfg.entries_dir / ".lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def load_all(cfg: Config, taken_back: bool = False) -> list[dict]:
    """Every entry that was not withdrawn, or those that were. A file that cannot be read is an error, never an entry left out."""
    out = []
    for p in sorted(cfg.entries_dir.glob("*.json")):
        e = state.read_json(p)
        if not isinstance(e, dict) or e.get("schema") != SCHEMA:
            raise EntryError(f"{p} is not an entry ({SCHEMA})")
        if bool(e.get("withdrawn")) == taken_back:
            out.append(e)
    return out


def _save(cfg: Config, e: dict) -> None:
    state.write_json(_path(cfg, e["id"]), e)


def _path(cfg: Config, ident: str) -> Path:
    return cfg.entries_dir / f"{ident}.json"


def find(cfg: Config, ident: str) -> dict:
    """The entry of this id, or the only one whose id begins so."""
    if not ident:
        raise EntryError("no entry is named")
    found = load_all(cfg)
    match = [e for e in found if e["id"] == ident] or [e for e in found if e["id"].startswith(ident)]
    if len(match) != 1:
        raise EntryError(f"no single entry matches {ident!r}" + (f" ({len(match)} do)" if match else ""))
    return match[0]


# ---------------------------------------------------------------- the check


def _given(e: dict) -> dict:
    """What its writer gave, without what the kit keeps."""
    return {k: v for k, v in e.items() if k in COMMON or k in FIELDS[e["kind"]]}


def _source_faults(cfg: Config, sources) -> list[str]:
    if not isinstance(sources, list) or not sources:
        return [f"no sources: a list of {SOURCE_FORMS}"]
    known, bad = [r.name for r in cfg.told_repos()], []
    for s in sources:
        form = SOURCES.get(s.split(":")[0]) if isinstance(s, str) else None
        if form is None or not form.fullmatch(s):
            bad.append(f"source {s!r} is not {SOURCE_FORMS}")
        elif s.startswith("pr:") and s[3:].split("#")[0] not in known:
            bad.append(f"source {s}: no repo of that name in the configuration (known: {', '.join(known) or 'none'})")
    return bad


def _landing_plan(cfg: Config, source: str) -> tuple[str | None, str | None]:
    """The plan of the session a `landing:` source names, and what is wrong with it."""
    name = source[len(LANDING):]
    try:
        res = records.resolve(cfg, name)
    except records.SessionError as exc:
        return None, f"source {source}: {exc}"
    done = _landed(cfg).get(_work(res.record))
    if not res.worktree.exists() or (done and done["at"] >= res.record.started):  # an older one was other work
        return None, f"source {source}: its work has landed, or its worktree is gone: name the pull request (pr:<repo>#<n>)"
    return res.plan.short_name, None


def _ask_faults(cfg: Config, e: dict, plan: str) -> list[str]:
    """The question an entry names is there, is this plan's, and, when the entry needs the owner, still waits."""
    q = next((q for q in state.asks(cfg, state.sessions(cfg, screens=False), past=True) if q["id"] == e["ask"]), None)
    if q is None or q["plan"] != plan:
        whose = f", it is of plan {q['plan']}" if q else ""
        return [f"ask {e['ask']}: plan {plan} has no question of that id{whose} (factory asks --plan {plan} lists them)"]
    if e.get("state") == "needs_you" and q["state"] in (questions.RULED, questions.WITHDRAWN, questions.REPLACED):
        by = f" by {questions.current(state.registered(cfg), e['ask'])}" if q["state"] == questions.REPLACED else ""
        return [f"ask {e['ask']}: that question is {q['state']}{by}, so it asks the owner nothing: name the one that does, "
                "or give another state"]
    return []


def _session_faults(cfg: Config, name) -> list[str]:
    """Who works on a step is a session the kit can find: a misspelt one would never be seen at work."""
    if bad := briefs.text_faults({"session": name}, "session"):
        return bad
    if state.is_control(cfg, name):
        return [f"session {name}: control directs the work: name the session that does it, or none"]
    if records.load(cfg, name) or records.tmux_alive(f"{cfg.tmux_prefix}{name}"):
        return []
    return [f"session {name}: the kit knows none of that name: launch it first, then name it"]


def _step_faults(cfg: Config, label: str, ident, plan: str) -> list[str]:
    """`ident` is a step on the road of `plan`."""
    if any(e["id"] == ident and e["kind"] == "step" and e["plan"] == plan for e in load_all(cfg)):
        return []
    return [f"{label} {ident!r}: plan {plan} has no step of that id (factory entry list --kind step --plan {plan})"]


def road_faults(cfg: Config, q: dict, plan: str) -> list[str]:
    """Each step that a question or one of its options names (`road`) and that is not there."""
    options = q["options"] if isinstance(q.get("options"), list) else []
    return [f for x in (q, *options) if isinstance(x, dict) and isinstance(x.get("road"), dict)
            for ident in x["road"].values() for f in _step_faults(cfg, "road", ident, plan)]


def _data_faults(cfg: Config, e: dict, stored: dict | None) -> list[str]:
    """A statement (`data`) is made before the work, and its old copies can be kept. `stored`: the entry as it is."""
    was = stored or {}
    if e.get("data") == was.get("data"):
        return []
    bad = []
    if any(x.get("state") not in briefs.UNDONE for x in (e, stored or e)):
        bad.append("data says beforehand what will change: it is given and changed only while the promise is not_decided "
                   "or not_done")
    named = [s for x in (e, was) if isinstance(x.get("sources"), list) for s in x["sources"]]
    if any(isinstance(s, str) and s.startswith("pr:") for s in named):
        bad.append("data says beforehand what will change, and this promise names work that has landed")
    if "data" in e and not statements.faults(e["data"]):
        bad += [f"old copy of {s['name']}: {fault}" for s in e["data"]["sets"] if "old" in s
                and (fault := copies.fault(cfg, s["name"], s["old"]))]
    return bad


def _kept_old(cfg: Config, data, was) -> dict:
    """A changed statement that names the path its old copy was taken from means that copy, not what is there today."""
    if statements.faults(data) or not was:
        return data
    had = {s["name"]: s.get("old") for s in was["sets"]}
    try:
        return {**data, "sets": [{**s, "old": had[s["name"]]} if "old" in s and had.get(s["name"])
                                 and copies.same_place(cfg, had[s["name"]], s["old"]) else s for s in data["sets"]]}
    except copies.CopyError as exc:
        raise EntryError(str(exc)) from None


def _under_way(cfg: Config, sources: list) -> list[str]:
    """Those of `sources` whose landing has begun and has not reached the entries: its checks are past. (One that ended
    before entries were asked for has only its last step, the decision.)"""
    begun = [records.load(cfg, p.stem) for p in (cfg.state_dir / "landings").glob("*.json")
             if (steps := (state.read_json(p) or {}).get("steps")) and not {"entries", "decision"} & set(steps)]
    return [s for s in _landings(sources) if any(rec and _is(cfg, s, rec) for rec in begun)]


def _not_late(cfg: Config, e: dict, before: list, changed: bool) -> None:
    """No statement slips past the check of a landing that has begun."""
    late = _under_way(cfg, [*e["sources"], *before] if changed else [s for s in e["sources"] if s not in before])
    if late:
        raise EntryError(f"data says beforehand what will change, and {', '.join(late)} is under way")


def _with_copies(cfg: Config, e: dict) -> dict:
    """The checked entry with its statement written out and its old copies kept, each named by its id."""
    if "data" not in e:
        return e
    try:
        sets = [{**s, "old": copies.keep(cfg, s["name"], s["old"])} if "old" in s else s for s in e["data"]["sets"]]
    except copies.CopyError as exc:
        raise EntryError(str(exc)) from None
    return {**e, "data": {**statements.written_out(e["data"]), "sets": sets}}


def _checked(cfg: Config, e: dict, plan_name: str | None = None, stored: dict | None = None) -> dict:
    """The entry with its plan's short name, or EntryError with everything that is wrong. `stored`: the entry as it is,
    judged when it was written: its plan may be closed since, and its question settled or gone."""
    kind = e.get("kind")
    if not isinstance(kind, str) or kind not in FIELDS:
        raise EntryError(f"kind {kind!r} is not one of {', '.join(FIELDS)} (a question is an ask: factory ask)")
    bad = [f"{kind} has no field {k!r}: it has {', '.join(FIELDS[kind])}, sources and plan" for k in e
           if k not in COMMON and k not in FIELDS[kind]]
    bad += FAULTS[kind](e) + words.halves(e)
    bad += briefs.text_faults(e, *(k for k in ("plan", "note") if k in e))
    texts = {k: v for k, v in e.items() if k in FIELDS[kind]}
    bad += [f"{k} is still '...'" for k, v in texts.items() if v == "..."]
    was = [(stored or {}).get(k) for k in briefs.ASIDE]
    owners = {x["word"] for x in was if isinstance(x, dict) and "word" in x}  # copied from an answer, it is said as the owner said it
    bad += words.faults(texts, cfg.brief_words, owners)
    bad += words.clock_faults(texts, owners)
    if "ask" in e:
        bad += briefs.text_faults(e, "ask")
    elif e.get("state") == "needs_you":
        bad.append("needs you, but names no question: ask it first (factory ask), then give its id as ask")
    bad += _source_faults(cfg, e.get("sources"))
    if kind == "promise":
        bad += _data_faults(cfg, e, stored)
    landing = [_landing_plan(cfg, s) for s in _landings(e.get("sources"))]
    bad += [fault for _, fault in landing if fault]
    of_landing = next((p for p, _ in landing if p), None)
    same = lambda *keys: stored is not None and all(e.get(k) == stored.get(k) for k in keys)
    plan = e["plan"] if same("plan") else None
    named = e.get("plan") if isinstance(e.get("plan"), str) else None
    try:
        plan = plan or cfg.plan(named or plan_name or of_landing).short_name
    except plans.PlanError as exc:
        bad.append(f"plan: {exc}")
    if plan and of_landing and plan != of_landing:
        bad.append(f"plan {plan}, but the session it names is of plan {of_landing}")
    if plan and isinstance(e.get("ask"), str) and e["ask"].strip() and not (
            same("plan", "ask") and (same("state") or e.get("state") != "needs_you")):  # a worker's `ask:` line goes once it is answered
        bad += _ask_faults(cfg, e, plan)
    if plan and "road" in e and not same("plan", "road"):
        bad += _step_faults(cfg, "road", e["road"], plan)
    if "session" in e and not same("session"):
        bad += _session_faults(cfg, e["session"])
    if bad:
        raise EntryError(*dict.fromkeys(bad))
    return {**e, "plan": plan}


# ---------------------------------------------------------------- writing


def check(cfg: Config, given: dict, plan_name: str | None = None) -> dict:
    """The entry as `add` would take it, or EntryError with everything that is wrong. Stores and copies nothing."""
    if not isinstance(given, dict):
        raise EntryError("an entry is a JSON object")
    return _checked(cfg, given, plan_name)


def check_change(cfg: Config, ident: str, patch: dict, sources: list[str]) -> None:
    """EntryError with everything that would keep `change` from taking these fields now."""
    given = _given(find(cfg, ident))
    whole = {**given, **patch, "sources": list(dict.fromkeys([*given["sources"], *sources]))}
    _checked(cfg, {k: v for k, v in whole.items() if v is not None}, stored=given)


def add(cfg: Config, given: dict, plan_name: str | None = None, after: str | None = None) -> dict:
    """Check and store a new entry, and keep the old copies its statement names. The same entry again on the same day
    is the one that is there. A step comes last on its plan's road, or straight after the step `after`."""
    with _lock(cfg):  # the check too: a landing that settles meanwhile would leave this entry waiting for ever
        e = check(cfg, given, plan_name)
        after = _anchor(cfg, e, after)
        if "data" in e:
            _not_late(cfg, e, [], True)
        e = _with_copies(cfg, e)
        now = _iso()
        first = e[FIELDS[e["kind"]][0]]
        base = "-".join([now[:10].replace("-", ""), *re.findall(r"[a-z0-9]+", first.lower())[:6]])
        for old in load_all(cfg):
            if re.fullmatch(rf"{re.escape(base)}(-\d+)?", old["id"]) and _given(old) == e:
                _place(cfg, old, _anchor(cfg, old, after))
                return old
        ident, n = base, 1
        while _path(cfg, ident).exists():
            n += 1
            ident = f"{base}-{n}"
        e = {"schema": SCHEMA, "id": ident, **e, "written": now, "at": now, "changes": []}
        _note_landing(cfg, e, [])
        _save(cfg, e)
        _place(cfg, e, after)
    return e


def _apply(e: dict, patch: dict, at: str) -> None:
    """Put a change into the entry, keeping what it replaces."""
    was = {k: e.get(k) for k in patch if e.get(k) != patch[k]}
    for k, v in patch.items():
        e.pop(k, None) if v is None else e.__setitem__(k, v)
    e["changes"].append({"at": at, "was": was})
    e["at"] = at
    if {"state", *briefs.ASIDE} & set(was):  # put right, or told anew: what the owner did not accept is not what is there now
        e.pop("not_accepted", None)


def _prs(sources: list[str]) -> list[str]:
    return [s for s in sources if s.startswith("pr:")]


def _note_landing(cfg: Config, e: dict, before: list[str], merged_at: str | None = None) -> None:
    """Keep on a promise when its last pull request was merged: a comparison has to know whether a copy was made before or after
    (`landed`). `merged_at`: the merge of one that just landed; one named by hand is looked up on its repo's main."""
    if e["kind"] != "promise":
        return
    if not _prs(e["sources"]):
        e.pop("landed", None)
        return
    if any(s in before for s in _prs(e["sources"])) and "landed" not in e:
        return  # one before is not dated either: `landed` looks again
    times = [merged_at] if merged_at else [_merged(cfg, s) for s in _prs(e["sources"]) if s not in before]
    if None in times:  # half of the dates would be a wrong one
        e.pop("landed", None)
    elif times := [*times, *([e["landed"]] if "landed" in e else [])]:
        e["landed"] = max(times, key=briefs.when)


def landed(cfg: Config, e: dict) -> str | None:
    """When a promise's last pull request was merged; looked up again while it is not on record, since main may not have been
    fetched when it was named. None when one of them cannot be found."""
    times = [e["landed"]] if "landed" in e else [_merged(cfg, s) for s in _prs(e["sources"])]
    return None if None in times or not times else max(times, key=briefs.when)


def _merged(cfg: Config, source: str) -> str | None:
    """When a pull request was merged, by the main branch of its repo; None when it is not there (not fetched, or merged another way)."""
    name, number = source[len("pr:"):].split("#")
    repo = next((r for r in cfg.told_repos() if r.name == name), None)
    at = repo and records.git_out(repo.path, "log", f"origin/{repo.main}", "--first-parent", "--merges", "-1", "--format=%ct",
                                  f"--grep=^Merge pull request #{number} ")
    return _iso(float(at)) if at else None


def _after(given: dict, waits: dict) -> dict:
    """What the writer gave, with the change that waits; a source added while it waited stays."""
    return {**given, **waits, "sources": list(dict.fromkeys(given["sources"] + waits["sources"]))}


def change(cfg: Config, ident: str, patch: dict, sources: list[str], after: str | None = None) -> dict:
    """Change an entry: the fields of `patch` replace its own (None removes), `sources` are added, and the whole is
    checked. A change that names a landing waits for it in `on_landing`, unless the entry itself still waits. A second
    one adds to the first. A change that does not wait has the last word on its fields over one that does, and the
    entry is checked as it will be after the landing too. `after` moves a step on the road, at once."""
    if not isinstance(patch, dict):
        raise EntryError("a change is a JSON object of fields")
    if "kind" in patch:
        raise EntryError("an entry's kind does not change: withdraw it and add another")
    with _lock(cfg):
        e = find(cfg, ident)
        cancel = "on_landing" in patch and patch["on_landing"] is None
        patch = {k: v for k, v in patch.items() if not (cancel and k == "on_landing")}
        given, waits = _given(e), {} if cancel else e.get("on_landing", {})
        whole = {**given, **patch}
        if waits and _landings([*sources, *_landings(patch.get("sources"))]):  # more to the change that waits
            whole = {**_after(given, waits), **patch}
        if sources:
            old = whole.get("sources")
            if not isinstance(old, list):
                raise EntryError("sources is not a list")
            whole["sources"] = old + [s for s in sources if s not in old]
        if "data" in patch and patch["data"] is not None:
            whole["data"] = _kept_old(cfg, patch["data"], given.get("data"))
        if "state" in waits and whole.get("data") != given.get("data"):
            raise EntryError("data says beforehand what will change, and the work is done: a change waits for its landing")
        whole = _checked(cfg, {k: v for k, v in whole.items() if v is not None}, stored=given)
        stating = whole.get("data") != given.get("data")
        if stating or "data" in whole:
            _not_late(cfg, whole, given["sources"] + waits.get("sources", []), stating)
        if stating:
            if _landings(whole["sources"]) and not _landings(given["sources"]):
                raise EntryError("a statement does not wait for a landing: give data first, then name the landing")
            whole = _with_copies(cfg, whole)
        diff = {k: whole.get(k) for k in {**given, **whole} if whole.get(k) != given.get(k)}
        will_wait = bool(_landings(whole["sources"]) and not _landings(given["sources"]))
        after = _anchor(cfg, e if will_wait else {**e, "plan": whole["plan"]}, after)
        if not diff and not cancel:
            _place(cfg, e, after)
            return e
        if cancel:
            e.pop("on_landing", None)
        if will_wait:
            e["on_landing"] = diff
        elif diff:
            _apply(e, diff, _iso())
            _note_landing(cfg, e, given["sources"])
            if waits:
                e["on_landing"] = waits = {k: v for k, v in waits.items() if k == "sources" or k not in diff}
                then = {k: v for k, v in _after(_given(e), waits).items() if v is not None}
                try:
                    _checked(cfg, then, stored=then)
                except EntryError as exc:
                    raise EntryError(*(f"after the landing it waits for: {p}" for p in exc.problems),
                                     'change it together with what waits, or call that off first ({"on_landing": null})'
                                     ) from None
        _save(cfg, e)
        _place(cfg, e, after)
    return e


def withdraw(cfg: Config, ident: str, reason: str) -> dict:
    if not reason.strip():
        raise EntryError("say why it is withdrawn")
    if half := words.halves({"reason": reason}):
        raise EntryError(*half)
    with _lock(cfg):
        e = find(cfg, ident)
        e["withdrawn"] = {"at": _iso(), "reason": reason.strip()}
        _save(cfg, e)
    return e


# ---------------------------------------------------------------- the road


ROAD = ".road"
"""In the entries' folder: the order of each plan's steps, `{"<plan>": ["<id>", ...]}`. Written under the lock. Finished
steps stay in it, so that one may still be named as the one before."""


def _order(cfg: Config) -> dict[str, list[str]]:
    """The plans stand in the order in which each got its first step."""
    path = cfg.entries_dir / ROAD
    order = state.read_json(path) if path.exists() else {}
    if not isinstance(order, dict):
        raise EntryError(f"{path} cannot be read: it holds the order of the steps")
    return order


def _anchor(cfg: Config, e: dict, after: str | None) -> str | None:
    """The id of the step that `e` shall follow, or START, or None when nothing was said."""
    if after is None:
        return None
    if e["kind"] != "step":
        raise EntryError(f"--after gives a step its place on the road, and this is a {e['kind']}")
    if after == START:
        return START
    a = find(cfg, after)
    if a["kind"] != "step" or a["plan"] != e["plan"] or a["id"] == e.get("id"):
        raise EntryError(f"--after {after}: {a['id']} is not another step of plan {e['plan']}")
    return a["id"]


def _place(cfg: Config, e: dict, after: str | None) -> None:
    """Put a stored step where it belongs: a new one last, unless `after` says where."""
    if e["kind"] != "step":
        return
    order = _order(cfg)
    ids = order.get(e["plan"], [])
    if after is None and e["id"] in ids:
        return
    ids = [i for i in ids if i != e["id"]]
    ids.insert(0 if after == START else ids.index(after) + 1 if after in ids else len(ids), e["id"])
    state.write_json(cfg.entries_dir / ROAD, {**order, e["plan"]: ids})


def _with_places(cfg: Config, found: list[dict]) -> None:
    """Give each step that is still ahead its `place` on its plan's road, from 1."""
    order, count = _order(cfg), {}
    rank = lambda e: (ids.index(e["id"]) if e["id"] in (ids := order.get(e["plan"], [])) else len(ids), e["written"], e["id"])
    for e in sorted((e for e in found if e["kind"] == "step" and is_open(e) and not _landings(e["sources"])), key=rank):
        e["place"] = count[e["plan"]] = count.get(e["plan"], 0) + 1


def road(cfg: Config, found: list[dict]) -> list[dict]:
    """The steps still ahead among what `select` found, in order: one plan's after the other's, the plan whose road is the
    oldest first."""
    order = list(_order(cfg))
    return sorted((e for e in found if "place" in e),
                  key=lambda e: (order.index(e["plan"]) if e["plan"] in order else len(order), e["plan"], e["place"]))


def at_work(cfg: Config, step: dict, running: list[str]) -> str | None:
    """Which of the running sessions works on a step: the one it names, or the one that went on with its work (a relaunch
    keeps the branch)."""
    name = step.get("session")
    if name is None or name in running:
        return name
    was = records.load(cfg, name)
    return next((r for r in running if was and (now := records.load(cfg, r)) and (now.repo, now.branch) == (was.repo, was.branch)), None)


# ---------------------------------------------------------------- statements and the copies they hold


def stated(e: dict) -> str | None:
    """When the entry's statement took its present form; None without one."""
    if "data" not in e:
        return None
    return next((c["at"] for c in reversed(e["changes"]) if "data" in c["was"]), e["written"])


def _told(cfg: Config, e: dict) -> bool:
    """A stored brief tells this promise as done, and its period reaches the promise's last change (to the minute, as
    briefs write times)."""
    changed = briefs.when(e["at"]).replace(second=0)
    for name in briefs.names(cfg):
        b = briefs.load(cfg, name)
        if briefs.when(b["covers"]["to"]) >= changed and any(
                p.get("entry") == e["id"] and p["state"] not in briefs.UNDONE for p in b["promises"]):
            return True
    return False


def _waits_for(cfg: Config, e: dict, open_: set[str]) -> str | None:
    """What must happen before this promise lets go of its old copies; None when nothing. `open_`: the entries with a surprise
    that is not settled."""
    if e["state"] in briefs.UNDONE:
        return "the work is not done, or nobody compared it"
    if "on_landing" in e:
        return "a change waits for its landing"
    if "not_accepted" in e:
        return "the owner has not accepted how it came"
    if is_open(e):
        return f"what {'missed' if briefs.waiting(e) == 'missed' else 'else moved'} waits for the owner's word"
    if e["id"] in open_:
        return "what its comparison found is not settled (factory data list)"
    return None if _told(cfg, e) else "no brief tells it yet (a brief's promise names its entry)"


def kept_copies(cfg: Config) -> list[dict]:
    """Every kept copy with the promises that hold it, and whether it may go."""
    promises = [e for e in load_all(cfg) if "data" in e]
    has = copies.readers_have(cfg) or {"tag": None, "sets": {}}
    tag, out_there, out = has["tag"], has["sets"], []
    open_ = {i for found in unsettled(cfg).values() for s in found for i in s["entries"]}
    for r in copies.load_all(cfg):
        held = [{"entry": e["id"], "waits_for": _waits_for(cfg, e, open_)} for e in promises
                if any(s.get("old") == r["id"] for s in e["data"]["sets"])]
        out.append({**r, "path": str(copies.folder(cfg, r["id"])), "missing": not copies.whole(cfg, r),
                    "free": all(h["waits_for"] is None for h in held) and r["id"] not in out_there.values(),
                    "readers_have": tag if r["id"] in out_there.values() else None, "held_by": held})
    return out


def remove_copy(cfg: Config, ident: str) -> dict:
    """Remove a copy no promise needs any more. Its record stays."""
    with _lock(cfg):
        c = next((c for c in kept_copies(cfg) if c["id"] == ident), None)
        if c is None:
            raise EntryError(f"no copy {ident} is kept (factory copy list)")
        if not c["free"]:
            raise EntryError(*(f"{h['entry']} holds it: {h['waits_for']}" for h in c["held_by"] if h["waits_for"]),
                             *([f"readers have it: it went out with {c['readers_have']}"] if c["readers_have"] else []))
        return copies.remove(cfg, ident)


# ---------------------------------------------------------------- what a comparison found, and what became of it


def unsettled(cfg: Config) -> dict[str, list[dict]]:
    """Per dataset, each surprise that no entry explains and the owner did not accept, with the `plans` it belongs to. None: it
    is nobody's, and any control's to settle."""
    found = load_all(cfg)
    plan_of, done = {e["id"]: e["plan"] for e in found}, {s["key"] for e in found for s in e.get("settled", [])}
    out: dict[str, dict[str, dict]] = {}
    try:
        there = [s for name in surprises.names(cfg) for s in surprises.standing(cfg, name, set(plan_of))] + surprises.of_release(cfg, set(plan_of))
    except (surprises.StoreError, copies.CopyError) as exc:
        raise EntryError(str(exc)) from None
    there = [{**s, "plans": sorted({plan_of[i] for i in s["entries"]})} for s in there] + _unstated_landings(cfg, found)
    for s in there:
        if s["key"] not in done:
            out.setdefault(s["set"], {}).setdefault(s["key"], s)  # found on main and in a release: once
    return {name: list(found.values()) for name, found in sorted(out.items())}


def _unstated_landings(cfg: Config, found: list[dict]) -> list[dict]:
    """Published data that landed work changed while no promise says how: `land --override`, or a promise that was taken back
    after its work had landed."""
    said = {(s["name"], pr) for e in found if "data" in e for s in e["data"]["sets"] for pr in _prs(e["sources"])}
    out, back = [], []
    for p in sorted((cfg.state_dir / "landings").glob("*.json")):
        j, rec = state.read_json(p) or {}, records.load(cfg, p.stem)
        data = j.get("data", {})
        if rec and "merge" in j.get("steps", {}):
            out += [(name, f"pr:{rec.repo}#{data.get('pr')}", rec.plan, _iso(j["steps"]["merge"]["at"]), "landed without a statement")
                    for name in data.get("unstated", [])]
    for e in load_all(cfg, taken_back=True):
        back += [(s["name"], pr, e["plan"], e["withdrawn"]["at"], f"landed, and its promise {e['id']} was taken back")
                 for s in e.get("data", {}).get("sets", []) for pr in _prs(e["sources"]) if (s["name"], pr) not in said]
    return [{"key": surprises.key(surprises.UNSTATED, name, pr), "kind": surprises.UNSTATED, "text": f"{name} was changed by {pr}, which {how}",
             "entries": [], "set": name, "since": at, "by": pr, "result": None, "plans": [plan]}
            for name, pr, plan, at, how in dict.fromkeys([*out, *back])]


def owners_word(cfg: Config, ask: str, plan: str | None) -> dict:
    """What the owner said to a question, `{"ask", "word", "from"}`, copied from the answer. When they answered in the conversation there
    is no answer to copy, only the ruling in which control quotes them, and `from` says that. `plan`: whose question it must be."""
    q = next((q for q in state.asks(cfg, [], past=True) if q["id"] == ask), None)
    if q is None or (plan and q["plan"] != plan):
        raise EntryError(f"ask {ask}: " + (f"plan {plan} has" if plan else "there is") + " no question of that id (factory asks --all lists them)")
    if q["state"] != questions.RULED:
        raise EntryError(f"ask {q['id']}: that question is {q['state'].replace('_', ' ')}: the owner answers it, and you record what follows "
                         f"(factory record --ask {q['id']} \"<ruling>\"), first")
    if q["answer"] and q["answer"]["by"]:
        raise EntryError(f"ask {q['id']}: {q['answer']['by']} answered it, and that is not the owner's word")
    if q["answer"]:
        return {"ask": q["id"], "word": q["answer"]["text"], "from": questions.origin(q["answer"])}
    return {"ask": q["id"], "word": q["ruling"]["text"], "from": "control's ruling: no answer is stored, so control says that the owner said it"}


def pick(there: list[dict], e: dict, keys: list[str]) -> list[dict]:
    """The surprises of `there` (not settled) that `keys` name, each to be settled on this entry; EntryError names each that is not."""
    found, bad = [], []
    for k in dict.fromkeys(keys):
        match = [s for s in there if k and s["key"].startswith(k)]
        if len(match) != 1:
            bad.append(f"no single unsettled surprise has the key {k!r} (factory data list)")
        elif match[0]["entries"] and e["id"] not in match[0]["entries"]:
            bad.append(f"{k} is told under {' and '.join(match[0]['entries'])}: settle it there")
        elif not match[0]["entries"] and e["kind"] == "promise" and match[0]["set"] not in [s["name"] for s in e.get("data", {}).get("sets", [])]:
            bad.append(f"no promise states {k}, and {e['id']} says nothing about {match[0]['set']}: write the problem (factory entry add), "
                       "and settle it there")
        elif match[0] not in found:
            found.append(match[0])
    if bad:
        raise EntryError(*bad)
    return found


def _settle(e: dict, found: list[dict], how: dict, by: str | None) -> None:
    e["settled"] = [*e.get("settled", []), *({k: s[k] for k in ("key", "set", "kind", "text", "result")} | how | {"at": _iso(), "by": by}
                                             for s in found)]


def _asked_as_it_is(e: dict, part: str) -> bool:
    """That part of a promise has not changed since the promise began to name its question."""
    last = lambda k: max((n for n, c in enumerate(e["changes"]) if k in c["was"]), default=-1)
    return last(part) <= last("ask")


def _put_word(e: dict, q: dict, accepted: bool) -> bool:
    """The owner's answer to the question `q`, which this promise names, is their word on what waits there as they were asked about
    it. One that does not accept it keeps the promise open (`not_accepted`). Whether their word is on all of it."""
    if waits := [k for k in briefs.ASIDE if briefs.waits(e, k) and _asked_as_it_is(e, k)]:
        _apply(e, {k: {**e[k], "word": questions.as_word(q)} for k in waits}, _iso())
        if not accepted:
            e["not_accepted"] = q["id"]
    if accepted:
        e.pop("not_accepted", None)
    return not briefs.waiting(e)


def _drop_copies(cfg: Config, found: list[dict]) -> None:
    """Nobody has to look into what is settled any more."""
    for name in {s["set"] for s in found}:
        surprises.drop_copy(cfg, name, unless=lambda: name in unsettled(cfg))


def answered(cfg: Config, ident: str, ask: str, keys: list[str], accepted: bool) -> tuple[bool, int]:
    """Put the owner's answer to `ask`, ruled on, on the entry that names it: as their word on what waits for one, and, when they
    accepted it, as what settles the surprises `keys`. Whether their word is on all that waited, and how many of the keys were
    open."""
    with _lock(cfg):
        e = find(cfg, ident)
        found = [s for x in unsettled(cfg).values() for s in x if s["key"] in keys]
        if accepted and found:
            _settle(e, found, owners_word(cfg, ask, e["plan"]), None)
        word = e["kind"] == "promise" and _put_word(e, state.registered(cfg)[ask], accepted)
        _save(cfg, e)
    if accepted:
        _drop_copies(cfg, found)
    return word, len(found)


def explain(cfg: Config, ident: str, keys: list[str], because: str | None, ask: str | None, by: str | None) -> dict:
    """Settle surprises on an entry: with the reason (`because`), or with the owner's word on the question `ask`, which is then their
    word on what the promise names it for, too: then `keys` may be empty. The entry is the promise a surprise is told under, or,
    where no promise states it, a problem."""
    if (because is None) == (ask is None):
        raise EntryError("give the reason (--because), or the question on which the owner accepted it (--ask)")
    if because is not None and (bad := ["the reason is empty"] if not because.strip() else
                                words.halves({"because": because}) + words.faults({"because": because}, cfg.brief_words)
                                + words.clock_faults({"because": because})):
        raise EntryError(*bad)
    with _lock(cfg):
        e = find(cfg, ident)
        if e["kind"] not in ("promise", "problem"):
            raise EntryError(f"{e['id']} is a {e['kind']}: a surprise is settled on its promise, or on the problem that tells it")
        how = {"because": because.strip()} if because is not None else owners_word(cfg, ask, e["plan"])
        found = pick([s for x in unsettled(cfg).values() for s in x], e, keys)
        asked = state.registered(cfg)
        its_own = ask is not None and e["kind"] == "promise" and questions.current(asked, e.get("ask", "")) == ask
        if not found and not its_own:
            raise EntryError("name what is settled: the key of each surprise (factory data list)")
        if found:
            _settle(e, found, how, by)
        if its_own and not _put_word(e, asked[ask], True) and not found:
            raise EntryError(f"{e['id']}: what waits there was changed after question {ask} was asked, so the owner has not seen it: ask again")
        _save(cfg, e)
    _drop_copies(cfg, found)
    return e


# ---------------------------------------------------------------- landings


def naming(cfg: Config, landing: records.Record) -> list[dict]:
    """The entries that name this landing, themselves or in a change that waits."""
    return [e for e in load_all(cfg)
            if any(_is(cfg, s, landing) for s in e["sources"] + e.get("on_landing", {}).get("sources", []))]


def telling(cfg: Config, landing: records.Record) -> list[dict]:
    """Those of `naming` that say what the landing makes true. A step that stays ahead does not: no brief tells its sources."""
    after = lambda e: e.get("on_landing", {}).get("state", e.get("state"))
    return [e for e in naming(cfg, landing) if e["kind"] != "step" or after(e) == briefs.STEP_DONE]


def _is(cfg: Config, source: str, landing: records.Record) -> bool:
    """`source` names the landing of this session, or of one before it on the same branch (a relaunch gives the
    work a new session; the entry stays true)."""
    if not source.startswith(LANDING):
        return False
    name = source[len(LANDING):]
    rec = landing if name == landing.name else records.load(cfg, name)
    return rec is not None and (rec.repo, rec.branch) == (landing.repo, landing.branch)


def settle(cfg: Config, landing: records.Record, pr: str, merged_at: float) -> list[str]:
    """The landing happened: `pr` takes the place of `landing:<session>`, waiting changes are applied, and what no
    longer waits is true as of the merge. The ids of the entries that named it."""
    with _lock(cfg):
        named = naming(cfg, landing)
        for e in named:
            _settle_one(cfg, e, landing, pr, merged_at)
            _save(cfg, e)
        state.write_json(cfg.entries_dir / LANDED, {**_landed(cfg), _work(landing): {"pr": pr, "at": time.time()}})
    return [e["id"] for e in named]


def _settle_one(cfg: Config, e: dict, landing: records.Record, pr: str, merged_at: float) -> None:
    at, before = _iso(merged_at), e["sources"]

    def swap(sources: list[str]) -> list[str]:
        return list(dict.fromkeys(pr if _is(cfg, s, landing) else s for s in sources))

    waiting = e.get("on_landing")
    if waiting:
        waiting["sources"] = swap(waiting["sources"])
        if not _landings(waiting["sources"]):
            del e["on_landing"]
            _apply(e, {**waiting, "sources": _after(e, waiting)["sources"]}, at)
    if _landings(e["sources"]):
        e["sources"] = swap(e["sources"])
        if not _landings(e["sources"]):
            e["at"] = at
    if pr in e["sources"] and pr not in before:
        _note_landing(cfg, e, before, at)


def _as_landed(cfg: Config, found: list[dict], merged: dict[str, dict]) -> None:
    """Give the entries of a landing that is on main but not in its entries yet (`land` is between two steps, or runs after a
    merge by hand) the form they will get: their date will be the merge's, so a later brief would not look at them. `merged`:
    briefs.landings. A merge from before the session started was other work on a branch of the same name."""
    names = {s[len(LANDING):] for e in found for s in e["sources"] + e.get("on_landing", {}).get("sources", []) if s.startswith(LANDING)}
    for landing in filter(None, (records.load(cfg, n) for n in sorted(names))):
        for pr, m in merged.items():
            if pr.split("#")[0] == landing.repo and m["branch"] == landing.branch and m["at"] >= landing.started:
                for e in found:
                    _settle_one(cfg, e, landing, f"pr:{pr}", m["at"])


LANDED = ".landed"
"""In the entries' folder: each work whose landing was settled, `{"<repo>/<branch>": {"pr", "at"}}`. Written under the
lock, so no entry can come to wait for a landing that is past."""


def _work(rec: records.Record) -> str:
    return f"{rec.repo}/{rec.branch}"


def _landed(cfg: Config) -> dict:
    return state.read_json(cfg.entries_dir / LANDED) or {}


def settled(cfg: Config, landing: records.Record, pr: str) -> bool:
    """`settle` ran for this pull request already."""
    return _landed(cfg).get(_work(landing), {}).get("pr") == pr


def how_to_write(session: str) -> str:
    """What `land` prints when no entry names the landing."""
    return ("write what is now true, in the owner's words, then land again:\n"
            "factory entry add - <<'END'\n"
            f'{{"kind": "done", "title": "...", "detail": "...", "sources": ["{LANDING}{session}"]}}\n'
            "END\n"
            "or, when it settles a problem, a promise or a step that has an entry (factory entry list --open):\n"
            f"factory entry set <id> --state <state> --source {LANDING}{session}\n"
            "with --file - and JSON on stdin for the other fields that are no longer true")


def unstated(cfg: Config, landing: records.Record, changed: dict[str, tuple[str, float]]) -> list[str]:
    """What is missing for each published dataset the landing changes (goldens.data_moves): a promise that names the
    landing and states the dataset, from before the branch first moved it."""
    made = [(s["name"], e) for e in naming(cfg, landing) if "data" in e for s in e["data"]["sets"]]
    bad = []
    for name, (file, moved) in changed.items():
        mine = [e for n, e in made if n == name]
        if not mine:
            bad.append(f"{name} changes ({file}), and no promise that names this landing says beforehand what will "
                       f"change in it (data; docs/factory.md, Statements): factory entry set <promise> --source "
                       f"{LANDING}{landing.name}, or, when none was made, --override \"<why>\"")
        bad += [f"{name}: {e['id']} was stated {stated(e)[:16]}, after the branch first moved the data "
                f"({_iso(moved)[:16]}): a statement made after the result is none (--override \"<why>\")"
                for e in mine if briefs.when(stated(e)).timestamp() > moved]
    return bad


# ---------------------------------------------------------------- reading


def is_open(e: dict) -> bool:
    """Told again in every brief until it is settled (rule 8)."""
    if e["kind"] == "problem":  # `left` or not: what somebody will still do keeps it from being handled
        return e["state"] != "handled"
    if e["kind"] == "step":
        return briefs.is_ahead(e)
    if e["kind"] == "promise":
        return e["state"] in briefs.UNDONE or briefs.waiting(e) is not None or "not_accepted" in e
    return False


def select(cfg: Config, since: datetime | None = None, open_too: bool = False, kind: str | None = None,
           plan: str | None = None, until: datetime | None = None, merged: dict[str, dict] | None = None) -> dict[str, list[dict]]:
    """`entries`, newest first, and apart from them `waiting`: those whose landing has not happened. `since` keeps what
    became true or changed from then on; `open_too` keeps, or adds to that, what is open whatever its age. `until` leaves
    out what was settled after it. `merged`: see `_as_landed`."""
    stored = load_all(cfg)
    if merged:
        _as_landed(cfg, stored, merged)
    _with_places(cfg, stored)
    found = [{**e, "open": is_open(e), **({"stated": stated(e)} if "data" in e else {})} for e in stored
             if (kind is None or e["kind"] == kind) and (plan is None or e["plan"] == plan)]
    asked = state.registered(cfg)
    for e in found:  # a replaced question's entry follows; its file keeps the id it was written with
        if "ask" in e and (now := questions.current(asked, e["ask"])) != e["ask"]:
            e.update(ask=now, ask_was=e["ask"])
    found.sort(key=lambda e: (briefs.when(e["at"]), e["id"]), reverse=True)
    if until is not None:
        found = [e for e in found if e["open"] or briefs.when(e["at"]) <= until]
    keep = lambda e: (since is None and not open_too) or (since is not None and briefs.when(e["at"]) >= since) \
        or (open_too and e["open"])
    return {"entries": [e for e in found if not _landings(e["sources"]) and keep(e)],
            "waiting": [e for e in found if _landings(e["sources"])]}


def as_text(e: dict) -> str:
    first = e[FIELDS[e["kind"]][0]]
    rest = {"done": e.get("detail"), "problem": f"Cost: {e.get('cost')} Again? {e.get('again')}"
            + (f" Still wrong: {e['left']}" if "left" in e else ""), "promise": e.get("note"),
            "step": f"Worked on by {e['session']}." if "session" in e else None}[e["kind"]]
    head = f"{e['at'][:16].replace('T', ' ')}  {e['kind']}" + (f", {e['state'].replace('_', ' ')}" if "state" in e else "")
    head += f", step {e['place']} of its road" if "place" in e else ""
    waits = e.get("on_landing")
    return "\n".join([f"{head}  [{e['plan']}]  {e['id']}", f"    {first}" + (f"  {rest}" if rest else ""),
                      f"    {', '.join(e['sources'])}"]
                     + ([f"    asks {e['ask']}, which took the place of {e['ask_was']}"] if "ask_was" in e else [])
                     + [f"    {line}" for line in (statements.text(e["data"]) if "data" in e else [])]
                     + [f"    {k}: {e[k]['what']} {e[k].get('word') or e[k].get('because') or 'Waits for a word.'}" for k in briefs.ASIDE if e.get(k)]
                     + (["    the owner has not accepted it: it stays open"] if "not_accepted" in e else [])
                     + [f"    settled {s['key']}: {s['text']}: {s.get('word') or s['because']}" for s in e.get("settled", [])]
                     + ([f"    blocks the step {e['road']}"] if "road" in e else [])
                     + ([f"    waits for {', '.join(_landings(waits['sources']))}: then {', '.join(sorted(waits))} change"]
                        if waits else []))
