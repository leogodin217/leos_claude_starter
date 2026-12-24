"""Old data against new, by the program the configuration names: which promises count, one run of it, the night's round, and what
is open for each dataset (docs/sprints/center/d5-nightly-comparison.md). The kit opens no dataset.

The program is called as `<command> STATEMENT.json... --old DIR --new DIR --set NAME --json FILE`. Exit 0 or 1 with a result
(`comparison/1`) in FILE; anything else means that nothing was compared, and its stderr says why.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import tempfile
from pathlib import Path
from typing import Callable

from . import briefs, entries, questions, state, statements, surprises
from .config import Config

LIMIT_S = 300
"""For one comparison. The program has its own limits; this one is for a program that hangs."""
NOBODY = "Nobody said that anything would change"
ROWS = 6
"""Rows in a proposal: what a page has room for."""


class CompareError(Exception):
    """Why nothing was compared."""


# ---------------------------------------------------------------- the records, read once


class Records:
    """What the kit knows of promises about data: read once, so that one answer rests on one state."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.promises = [e for e in entries.load_all(cfg) if "data" in e]
        self.copies = {c["id"]: c for c in entries.kept_copies(cfg)}
        self.unsettled = entries.unsettled(cfg)
        self.plans = {p.short_name for p in cfg.controlled_plans()}
        self.questions = state.registered(cfg)
        self.asked = {key: i for i, q in self.questions.items() if q["state"] in questions.UNSETTLED for key in (q.get("about") or {}).get("keys", [])}
        """By the key of a surprise: the question that asks the owner about it, while it is not settled."""

    def question(self, e: dict) -> str | None:
        """The question this promise names, while it is not settled."""
        i = questions.current(self.questions, e.get("ask", ""))
        return i if i in self.questions and self.questions[i]["state"] in questions.UNSETTLED else None

    def old(self, e: dict, name: str) -> dict | None:
        """The copy of a dataset this promise began with; None when it is new, or its copy is not kept any more."""
        return self.copies.get(next((s.get("old") for s in e["data"]["sets"] if s["name"] == name), None))

    def about(self, name: str) -> list[dict]:
        return [e for e in self.promises if name in datasets(e)]

    def open_of(self, e: dict) -> list[dict]:
        """The surprises on main told under this promise that are not settled."""
        return [s for found in self.unsettled.values() for s in found if e["id"] in s["entries"] and "release" not in s]

    def watched(self, e: dict, name: str) -> bool:
        """Main is held against this promise: it has landed and is not finished, or its plan is open and its old copy still kept."""
        return has_landed(e) and any("old" in s for s in e["data"]["sets"] if s["name"] == name) and bool(
            why_open(self, e) or (e["plan"] in self.plans and self.old(e, name)))

    def wanted(self) -> list[str]:
        """The datasets to compare tonight."""
        return sorted({name for e in self.promises for name in datasets(e) if self.watched(e, name)})


def datasets(e: dict) -> list[str]:
    return [s["name"] for s in e["data"]["sets"]]


def has_landed(e: dict) -> bool:
    return any(s.startswith("pr:") for s in e["sources"]) and not any(s.startswith(entries.LANDING) for s in e["sources"])


def held_against(r: Records, name: str, base: dict | None = None, carried: Callable[[dict], bool] | None = None) -> tuple[dict, list[dict], list[dict]]:
    """The old copy, the promises that are held against the new one, and those left out, each with the reason. `base`: the old
    copy, when it is given (what readers have, and `carried` says of a promise whether its change is in it); else the earliest that a
    promise main is held against began with."""
    mine = r.about(name)
    if base is None:
        began = [c for e in mine if r.watched(e, name) and (c := r.old(e, name))]
        if not began:
            raise CompareError(f"no promise about {name} that has landed still has its old copy")
        base = min(began, key=lambda c: (briefs.when(c["taken"]), c["id"]))
    if base["missing"]:
        raise CompareError(f"the old copy {base['id']} is not whole any more")
    held, left = [], []
    for e in mine:
        if why := _why_not(r, e, name, base, carried):
            left.append({"entry": e["id"], "said": e["said"], "why": why})
        else:
            held.append(e)
    return base, held, left


def _why_not(r: Records, e: dict, name: str, base: dict, carried: Callable[[dict], bool] | None) -> str | None:
    """Why a promise does not count between `base` and today's data; None when it does."""
    if not has_landed(e):
        return "it has not landed"
    if not any("old" in s for s in e["data"]["sets"] if s["name"] == name):
        return "it says that the dataset is new"
    if carried:
        return "its change is in the copy that readers have" if carried(e) else None
    began, taken = r.old(e, name), briefs.when(base["taken"])
    if began and briefs.when(began["taken"]) >= taken:
        return None
    if (landed := entries.landed(r.cfg, e)) is None:
        return "it began with an earlier copy, and nothing says when it landed"
    return None if briefs.when(landed) > taken else "it landed before the old copy was taken, so its change is in both"


# ---------------------------------------------------------------- one comparison


def _statement(e: dict, name: str) -> dict:
    """The promise as the program takes it: it knows no `unit`, so the kit puts that back into the result."""
    data = e["data"]
    if "numbers" in data:
        data = {**data, "numbers": [{k: v for k, v in n.items() if k != "unit"} for n in data["numbers"]]}
    return {"id": e["id"], "said": e["said"], "data": data}


def _run(command: list[str], folder: Path, out: Path) -> None:
    """Run the program, and stop it with everything it started when it hangs."""
    try:
        p = subprocess.Popen(command, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                             text=True, errors="replace", start_new_session=True)
    except OSError as exc:
        raise CompareError(f"{command[0]} cannot be started: {exc.strerror}") from None
    try:
        err = p.communicate(timeout=LIMIT_S)[1]
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.communicate()
        raise CompareError(f"it took longer than {LIMIT_S} s and was stopped") from None
    if p.returncode not in (0, 1) or not out.is_file():
        raise CompareError((err.strip().splitlines() or [f"it ended with {p.returncode} and gave no result"])[-1][:500])


def ask(cfg: Config, name: str, old: Path, held: list[dict], new: Path) -> dict:
    """The program's result on one pair of copies, with the units of its numbers."""
    given = [_statement(e, name) for e in held] or [
        {"said": NOBODY, "data": {"sets": [{"name": name}], "changes": [], "rest": "same"}}]
    with tempfile.TemporaryDirectory(prefix="factory-compare-") as d:
        folder, files = Path(d), []
        for n, x in enumerate(given):
            files.append(folder / f"{n}.json")
            files[-1].write_text(json.dumps(x))
        out = folder / "result.json"
        _run([*cfg.comparison.command, *map(str, files), "--old", str(old), "--new", str(new), "--set", name, "--json", str(out)], folder, out)
        r = state.read_json(out)
    asked = [x.get("id") for x in given]
    if not isinstance(r, dict) or r.get("schema") != surprises.SCHEMA or r.get("set") != name \
            or [p.get("entry") for p in r.get("promises") or [] if isinstance(p, dict)] != asked:
        raise CompareError(f"its answer is not a {surprises.SCHEMA} about {name} and these promises")
    for p, e in zip(r["promises"], held):
        _put_units(p, surprises.units(e["data"], name))
    return r


def _put_units(p: dict, units: list[str | None]) -> None:
    """Give a promise's numbers their units back, in the rows for the page too."""
    said = {}
    for n, unit in zip(p.get("numbers", []), units):
        if unit:
            n["unit"] = unit
            said[n["what"]] = {k: statements.amount(n[k], unit) for k in ("before", "now") if n.get(k) is not None}
    for rows in (p.get("rows"), (p.get("patch") or {}).get("rows")):
        for row in rows or []:
            row.update({k: v for k, v in said.get(row.get("what"), {}).items() if k in row})


def compare_pair(cfg: Config, name: str, new: Path, by: str, made: str, base: dict, held: list[dict], left: list[dict]) -> dict:
    """One comparison, as it is kept. It stores nothing."""
    result = ask(cfg, name, Path(base["path"]), held, new)
    try:
        found = surprises.read(result, held)
    except surprises.BadResult as exc:
        raise CompareError(f"its answer cannot be read: {exc}") from None
    return surprises.record(name, by, made, base["id"], [e["id"] for e in held], left, found, result)


def compare(cfg: Config, name: str, new: Path, by: str, made: str | None = None) -> tuple[dict, bool]:
    """Compare a dataset of main with the copy at `new` and keep what comes out; the kept result, and whether it is another one than
    before. `made`: when that copy was made, at the earliest; by its oldest file when nobody says. CompareError when nothing was
    compared, which is noted too."""
    try:
        if cfg.comparison is None:
            raise CompareError(f"{cfg.path} names no comparison ([comparison])")
        files = [p for p in new.rglob("*") if p.is_file()]
        if not files:
            raise CompareError(f"no folder with files is at {new}")
        made = made or surprises.iso(min(p.stat().st_mtime for p in files))
        return surprises.store(cfg, compare_pair(cfg, name, new, by, made, *held_against(Records(cfg), name)))
    except CompareError as exc:
        surprises.attempt(cfg, name, by, surprises.FAILED, str(exc))
        raise


# ---------------------------------------------------------------- the night


def night(cfg: Config, published: Path, label: str, began: float, say=print) -> list[dict]:
    """Compare every dataset that is wanted with the copy the night published, `<published>/<dataset>/`. What each gave, or why nothing.
    It keeps the new copy of a dataset with something to explain, and clears the others away. It raises nothing. `began`: from
    before the night looked at main, so work that landed later is not taken for compared."""
    by, out = f"the night of {label}", []
    try:
        wanted = Records(cfg).wanted()
    except Exception as exc:  # the night goes on, whatever is wrong with the records
        out.append({"set": None, "how": surprises.FAILED, "why": f"{type(exc).__name__}: {exc}"})
        say(f"nightly [comparison] FAILED: {out[0]['why']}")
        return out
    for name in wanted:
        new = published / name
        try:
            if not new.is_dir():
                aside = next((p for p in sorted(published.glob(f"*/{name}")) if p.is_dir()), None)
                why = f"its run failed (what it left is in {aside})" if aside else "its run failed, or this check does not make it"
                one = surprises.attempt(cfg, name, by, surprises.NO_COPY, why)
            else:
                r, another = compare(cfg, name, new, by, surprises.iso(began))
                left = [s for s in entries.unsettled(cfg).get(name, []) if "release" not in s]
                if not left:
                    surprises.drop_copy(cfg, name)
                elif another or not surprises.new_copy(cfg, name):
                    surprises.take_copy(cfg, name, new, r["id"])
                one = {"set": name, "how": surprises.COMPARED, "why": None, "result": r["id"], "unsettled": len(left)}
        except CompareError as exc:
            one = {"set": name, "how": surprises.FAILED, "why": str(exc)}
        except Exception as exc:
            state.record_error("comparison", f"{name}: {type(exc).__name__}: {exc}")
            one = {"set": name, "how": surprises.FAILED, "why": f"{type(exc).__name__}: {exc}"}
        out.append(one)
        say(f"nightly [comparison] {name}: " + (f"{one['unsettled']} unsettled ({one['result']})" if one["how"] == surprises.COMPARED else f"{one['how']}: {one['why']}"))
    keep = {x["set"] for x in out if x["how"] == surprises.FAILED}
    try:
        for p in published.iterdir() if published.is_dir() else []:
            if p.is_dir() and p.name not in keep and any(x.is_file() for x in p.iterdir()):  # a folder of folders is what the check set apart
                shutil.rmtree(p, ignore_errors=True)
    except OSError as exc:  # what stays goes with the night's folder
        say(f"nightly [comparison] {published} was not cleared: {exc}")
    return out


# ---------------------------------------------------------------- what is open


NOT_YET = ("not landed", "not compared")
"""Codes of `why_open`: nobody can say yet how it came."""


def why_open(r: Records, e: dict) -> tuple[str, str] | None:
    """Why a promise about data is not finished: a short code that stays the same, and the reason. None when it is."""
    if not has_landed(e):
        return "not landed", "its work has not landed (to close the plan without it, take it back or give it to another plan)"
    if (landed := entries.landed(r.cfg, e)) is None:
        return "not compared", "nothing says when its work was merged, so nobody knows whether it was compared since: fetch the main branch of its repo"
    for name in (s["name"] for s in e["data"]["sets"] if "old" in s):
        k = surprises.judged_in(r.cfg, name, e["id"])
        if (k is None or briefs.when(k["made"]) < briefs.when(landed)) and not _by_hand(r.cfg, e, landed):
            last = surprises.last_attempt(r.cfg, name)
            tried = f"; {last['by']}: {last['how']}, {last['why']}" if last and last["how"] != surprises.COMPARED else ""
            return "not compared", (f"nobody compared {name}{' since its work landed last' if k else ''}{tried} (the night does when it makes that "
                                    f"data, or factory data compare {name} --new DIR; by hand: proof compared, and a file: source that shows it)")
    if e["state"] in briefs.UNDONE:
        return "undecided", f"its state is still {e['state'].replace('_', ' ')} (factory data show {datasets(e)[0]} --patch {e['id']})"
    if part := briefs.waiting(e):
        whose = f"the owner's answer to question {i}" if (i := r.question(e)) else f"a word: because, or the owner's (factory ask --about {e['id']})"
        return part, f"{'what did not come as it said' if part == 'missed' else 'what else moved'} waits for {whose}"
    if i := e.get("not_accepted"):
        return "not accepted", (f"the owner has not accepted how it came (question {i}): put it right and say how it stands then, or, when their words "
                                f"accept it, factory data settle {e['id']} --ask {i}")
    if found := r.open_of(e):
        return "surprises", f"{len(found)} surprise(s) not settled"
    return None


def _by_hand(cfg: Config, e: dict, landed: str) -> bool:
    """Somebody compared it outside the kit since it landed, and says what shows it. A result of the kit's own shows one dataset,
    and is found there."""
    ours = (f"file:{cfg.comparisons_dir}/", f"file:{cfg.releases_dir}/")
    shown = [s for s in e["sources"] if s.startswith("file:") and not s.startswith(ours)]
    return e["state"] not in briefs.UNDONE and e["proof"] == "compared" and bool(shown) and briefs.when(_decided(e)) >= briefs.when(landed)


def _decided(e: dict) -> str:
    """When the entry last got a state, a proof or a file that shows it."""
    now = e["sources"]
    for c in reversed(e["changes"]):
        before = c["was"].get("sources", now) or []
        if {"state", "proof"} & set(c["was"]) or any(s.startswith("file:") and s not in before for s in now):
            return c["at"]
        now = before
    return e["written"]


def overview(cfg: Config, plan: str | None = None, all_: bool = False) -> list[dict]:
    """One object per dataset that something is open about (`all_`: every one), oldest trouble first: its unsettled surprises, the
    promises that wait and why, the last result and the last attempt. A surprise, and a promise that waits for a word, has `ask`: the
    question that asks the owner about it, or None. `plan`: what is that plan's or nobody's."""
    r, out = Records(cfg), []
    wanted = r.wanted()
    for name in sorted({*r.unsettled, *surprises.names(cfg), *(n for e in r.promises for n in datasets(e))}):
        found = [{**s, "ask": r.asked.get(s["key"])} for s in r.unsettled.get(name, []) if plan is None or not s["plans"] or plan in s["plans"]]
        waiting = [{"entry": e["id"], "plan": e["plan"], "said": e["said"], "code": why[0], "why": why[1],
                    "ask": r.question(e) if why[0] in briefs.ASIDE else None} for e in r.about(name)
                   if (plan is None or e["plan"] == plan) and (why := why_open(r, e))]
        newest, new, last = next(iter(surprises.kept(cfg, name)), None), surprises.new_copy(cfg, name), surprises.last_attempt(cfg, name)
        # A night that could not look, although nothing was open: not for data that no night ever made (its promise was compared by hand).
        blind = (name in wanted and last and last["how"] != surprises.COMPARED and (last["how"] == surprises.FAILED or newest)
                 and (plan is None or plan in {e["plan"] for e in r.about(name)}))
        if not (found or waiting or blind or all_):
            continue
        out.append({"set": name, "since": min((s["since"] for s in found), key=briefs.when, default=None), "unsettled": found, "waiting": waiting,
                    "result": newest and {k: newest[k] for k in ("id", "by", "made", "first", "last", "times", "old", "promises", "left_out")}
                    | {"file": str(surprises.path(cfg, newest))},
                    "new_copy": new and str(new), "last_attempt": last})
    return sorted(out, key=lambda x: (x["since"] is None, briefs.when(x["since"]) if x["since"] else 0, x["set"]))


def _day(at: str) -> str:
    return at[:16].replace("T", " ")


def overview_lines(found: list[dict]) -> list[str]:
    out = []
    for x in found:
        r = x["result"]
        out.append(f"{x['set']}: " + (f"{len(x['unsettled'])} unsettled since {_day(x['since'])}" if x["unsettled"] else "nothing unsettled")
                   + (f"  (compared by {r['by']}: {r['id']})" if r else ""))
        out += [f"  [{s['key']}] {s['kind']}{' in ' + s['release'] if 'release' in s else ''}: {s['text']}"
                + (f"  [{', '.join(s['entries'])}]" if s["entries"] else "  [no promise states it]")
                + (f"  asked: {s['ask']}" if s["ask"] else "") for s in x["unsettled"]]
        out += [f"  {w['entry']}: {w['why']}" for w in x["waiting"]]
        if (a := x["last_attempt"]) and a["how"] != surprises.COMPARED:
            out.append(f"  {a['by']} ({_day(a['at'])}): {a['how']}, {a['why']}")
    return out


SHOWN = 5


def for_control(cfg: Config, plan: str) -> list[str]:
    """What orient and wake tell a plan's control: the surprises and what waits for its word, not what only waits for a night. What the
    owner is asked about is one line for each question."""
    out, states = [], state.registered(cfg)
    for x in overview(cfg, plan):
        told = [f"  [{s['key']}] {s['text'][:150]}" for s in x["unsettled"] if not s["ask"]]
        told = told[:SHOWN] + ([f"  and {len(told) - SHOWN} more"] if len(told) > SHOWN else [])
        asked = [s["ask"] for s in x["unsettled"] if s["ask"]]
        told += [f"  {asked.count(i)} surprise(s) in question {i}, which waits for {'your ruling' if states[i]['state'] == questions.PICKED_UP else 'the owner'}"
                 for i in dict.fromkeys(asked)]
        told += [f"  {w['entry']}: {w['why']}" for w in x["waiting"] if w["code"] in ("undecided", "not accepted", *briefs.ASIDE) and not w["ask"]]
        if (a := x["last_attempt"]) and a["how"] != surprises.COMPARED:
            told.append(f"  not compared by {a['by']}: {a['how']}, {a['why'][:200]}")
        if told:
            out += [f"{x['set']}: " + (f"{len(x['unsettled'])} unsettled since {_day(x['since'])}" if x["unsettled"] else "no surprise is open"), *told]
    return out


# ---------------------------------------------------------------- one result


def find(cfg: Config, wanted: str) -> dict:
    """A kept result by its id, those of the checks of releases among them, or the newest of a dataset on main."""
    if one := next((r for c in surprises.checks(cfg) for r in c["results"] if r["id"] == wanted), None):
        return one
    for name in surprises.names(cfg):
        found = surprises.kept(cfg, name)
        if one := next((r for r in found if wanted == r["id"]), None) or (found[0] if found and wanted == name else None):
            return one
    raise CompareError(f"no result {wanted!r} is kept (factory data list --all)")


WORST = ("missed", "more_moved", "answers_changed", "kept")


def proposal(cfg: Config, ident: str) -> dict:
    """The fields `factory entry set` takes for a promise, from the newest result on each of its datasets. Control words them for the
    owner. Without a state while one of its datasets has no result."""
    r = Records(cfg)
    e = next((e for e in r.promises if e["id"] == ident), None)
    if e is None:
        raise CompareError(f"{ident} is no promise with a statement about data")
    sets = [s["name"] for s in e["data"]["sets"] if "old" in s]
    found = [(k, k["result"]["promises"][k["promises"].index(ident)]) for name in sets if (k := surprises.judged_in(cfg, name, ident))]
    if not found:
        raise CompareError(f"nothing was compared for {ident} yet")
    patches, states = [p.get("patch") or {} for _, p in found], [p["state"] for _, p in found]
    out = {"proof": "compared", "rows": [row for p in patches for row in p.get("rows", [])][:ROWS] or e["rows"]}
    whole = len(found) == len(sets)
    if whole:
        out["state"] = "not_done" if set(states) == {"not_done"} else next(s for s in WORST if s in ["missed" if x == "not_done" else x for x in states])
        if out["state"] == "not_done":
            return {"state": "not_done"}
    if out.get("state") == "missed" and (missed := [s["text"] for k, _ in found for s in k["surprises"] if ident in s["entries"] and s["kind"] == surprises.MISSED]):
        out["missed"] = {"what": missed[0], "detail": f"Also: {'; '.join(missed[1:])}." if missed[1:] else "Everything else came as it said."}
    if beyond := [p["beyond"] for p in patches if p.get("beyond")]:
        out["beyond"] = {**beyond[0], "detail": " ".join([beyond[0]["detail"], *(f"{b['what']} {b['detail']}" for b in beyond[1:])])}
    if whole and out["state"] == "kept" and all(p.get("nothing_else") for p in patches):
        out["nothing_else"] = True
    if asked := [a for p in patches for a in p.get("asked", [])]:
        out["asked"] = asked
    return out


def result_lines(cfg: Config, k: dict) -> list[str]:
    """One kept result as text for control."""
    r, done = k["result"], {s["key"]: s for e in entries.load_all(cfg) for s in e.get("settled", [])}
    out = [f"{k['set']}, compared by {k['by']}  [{k['id']}]", f"found from {_day(k['first'])} to {_day(k['last'])}, {k['times']} time(s)",
           *([f"file: {at}"] if (at := surprises.path(cfg, k)).is_file() else [])]  # a release's stands in its check
    if r:
        out += [f"old copy: {r['old']['path']}", f"new copy: {surprises.new_copy(cfg, k['set'], k['id']) or r['new']['path'] + ' (may be gone)'}"]
    for ident, p in zip(k["promises"], r["promises"] if r else []):
        out += ["", f"{p['said']}  [{ident}]", f"  proposed: {p['state']}" + (f", because {'; '.join(p['why'])}" if p["why"] else "")]
        out += [f"  {x['what']}: {x.get('before', 'not there')} -> {x['now']}" for x in p["rows"]]
    out += ["", f"surprises: {len(k['surprises'])}"]
    for s in k["surprises"]:
        out.append(f"  [{s['key']}] {s['kind']}: {s['text']}")
        if s["key"] in done:
            out.append(f"      settled {_day(done[s['key']]['at'])}: {done[s['key']].get('word') or done[s['key']]['because']}")
    if k["promises"] and (said := surprises.beside_the_rows(r["besides"])):
        out.append(f"  beside the rows, told and held against nobody: {'; '.join(said)}")
    out += [f"  not held against it: {x['said']} [{x['entry']}]: {x['why']}" for x in k["left_out"]]
    out += [f"\nwhat to write: factory data show {k['set']} --patch {i}" for i in k["promises"]]
    return out
