"""What a comparison of old and new data found that nobody said beforehand, or that is not as it was said: read from its
result, kept, and recognised when a later one finds it again (docs/sprints/center/d5-nightly-comparison.md).

`<state_dir>/comparisons/<dataset>/<id>.json` is one kept result: the comparison's own (`result`), who made it, against which old
copy, with which promises, its surprises, and from when to when it was found. A comparison that finds the same as the newest one
only moves its `last`. `last.json` beside them is the last attempt, also when it gave no result. `new/` is the new copy while something
in it is not settled. Whether a surprise is settled stands on an entry (entries.explain).
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shutil
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from . import state, statements
from .config import Config

SCHEMA = "comparison/1"
MISSED, MOVED, ANSWER, UNSTATED = "missed", "moved", "answer", "unstated"
STATES = ("kept", "missed", "more_moved", "answers_changed", "not_done")
"""What a comparison proposes."""
COMPARED, NO_COPY, FAILED = "compared", "no copy", "failed"
"""How an attempt ended."""
LAST = "last.json"
NEW = "new"


class StoreError(Exception):
    pass


class BadResult(Exception):
    """An answer that is not of the form the kit reads."""


def iso(ts: float | None = None) -> str:
    return datetime.fromtimestamp(time.time() if ts is None else ts).astimezone().isoformat(timespec="seconds")


def key(*parts) -> str:
    """The same for the same finding, whichever night finds it."""
    return hashlib.sha1(json.dumps(parts, sort_keys=True, ensure_ascii=True).encode()).hexdigest()[:8]


# ---------------------------------------------------------------- reading a result


def read(result: dict, held: list[dict]) -> list[dict]:
    """The surprises of a result, `{"key", "kind", "text", "entries"}`. `held`: the promises it was asked about, in the same order;
    with none, the comparison was asked whether anything differs at all, and whatever does is unstated."""
    try:
        of, name, out = [e["id"] for e in held], result["set"], []
        for ident, p, e in zip(of, result["promises"], held):
            out += [{**s, "entries": [ident]} for s in _of_promise(name, ident, p, units(e["data"], name))]
        for m in result["moved"]:
            if m["told_under"]:  # none: a promise lets the rest move
                shown = [[r.get("what"), r.get("before"), r.get("now")] for r in m["shows"]]
                columns = sorted([c["name"], c.get("rows")] for c in m.get("columns", []))
                out.append({"key": key(MOVED, name, m["kind"], m["table"], columns, m["rows"], m.get("came"), m.get("went"), m.get("what"), m.get("now"), shown),
                            "kind": MOVED if of else UNSTATED, "text": m["text"], "entries": [of[n] for n in m["told_under"]] if of else []})
        if not of:
            out += _descriptions(name, result["besides"])
        return out
    except (KeyError, TypeError, IndexError, AttributeError, ValueError) as exc:
        raise BadResult(f"{type(exc).__name__}: {exc}") from None


def units(data: dict, name: str) -> list[str | None]:
    """The unit of each number that is about the dataset, in the order in which a comparison gives them."""
    return [n.get("unit") for n in data.get("numbers", []) if n.get("set", name) == name]


def _of_promise(name: str, ident: str, p: dict, units: list) -> list[dict]:
    """What is not as this promise said, and what answer is another one."""
    if p["state"] not in STATES or not isinstance(p["why"], list) or not all({"what", "now"} <= set(r) for r in p["rows"]):
        raise ValueError(f"promise {ident} has no state, reasons or rows")
    if p["state"] == "not_done":
        return [{"key": key("nothing", name, ident), "kind": MISSED, "text": "Nothing of what it said would change has changed"}]
    out = []

    def missed(part: str, x: dict, found, text: str) -> None:
        text = text if x["status"] == "missed" else x.get("because") or "it could not be measured"
        out.append({"key": key(part, name, ident, x["what"], x["status"], found), "kind": MISSED, "text": f"{x['what']}: {text}"})

    for x in p["changes"]:
        if x["status"] in ("missed", "not_measured", "cannot_tell"):
            missed("change", x, x.get("count"), f"{x.get('count', 0):,} rows, {statements.expected(x['expect'])}" if x["status"] == "missed" else "")
    for x, unit in zip(p["numbers"], units, strict=True):
        if x["status"] != "met":
            missed("number", x, x["now"], f"{statements.amount(x['now'], unit)}, {statements.expected(x['expect'], unit)}" if x["status"] == "missed" else "")
    for x in p["same"]:
        if x["status"] != "met":
            missed("same", x, x.get("moved"), f"should stay, and {x.get('moved', 0):,} moved")
    for x in p["asked"]:
        if x["status"] in ("changed", "no_more"):
            now = f"now {x['now']}" if x["status"] == "changed" else f"and it cannot be asked any more ({x.get('because')})"
            out.append({"key": key("answer", name, ident, x["ask"], x["status"], x["now"]), "kind": ANSWER, "text": f"{x['ask']} {x['before']}, {now}"})
    return out


def _descriptions(name: str, besides: dict) -> list[dict]:
    """Texts beside the rows that differ although nobody said that anything would. A promise has no words for them, so they are
    asked about only where there is none."""
    texts, facts = besides["texts"], besides["facts"]["changed"]
    found = [f"{texts[k]} {w}" for k, w in (("changed", "changed"), ("new", "new"), ("gone", "gone")) if texts[k]]
    if not found and not facts:
        return []
    return [{"key": key("descriptions", name, texts, facts), "kind": UNSTATED, "entries": [],
             "text": f"Its descriptions differ ({', '.join(found) or 'none'}; {facts} other facts about its columns)"}]


# ---------------------------------------------------------------- the store


@contextmanager
def _lock(cfg: Config):
    cfg.comparisons_dir.mkdir(parents=True, exist_ok=True)
    with open(cfg.comparisons_dir / ".lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def names(cfg: Config) -> list[str]:
    """The datasets something was tried with."""
    return sorted(p.name for p in cfg.comparisons_dir.glob("*") if p.is_dir())


def path(cfg: Config, r: dict) -> Path:
    return cfg.comparisons_dir / r["set"] / f"{r['id']}.json"


def kept(cfg: Config, name: str) -> list[dict]:
    """The kept results of a dataset, the last found first."""
    out = []
    for p in (cfg.comparisons_dir / name).glob(f"{name}-*.json"):
        r = state.read_json(p)
        if not isinstance(r, dict) or not isinstance(r.get("surprises"), list):
            raise StoreError(f"{p} cannot be read")
        out.append(r)
    return sorted(out, key=lambda r: (datetime.fromisoformat(r["last"]), r["id"]), reverse=True)


def last_attempt(cfg: Config, name: str) -> dict | None:
    return state.read_json(cfg.comparisons_dir / name / LAST)


def attempt(cfg: Config, name: str, by: str, how: str, why: str | None = None) -> dict:
    """Note how the last try to compare a dataset ended."""
    a = {"set": name, "at": iso(), "by": by, "how": how, "why": why}
    state.write_json(cfg.comparisons_dir / name / LAST, a)
    return a


def _finding(r: dict) -> tuple:
    """What makes two results the same one, found twice."""
    states = [p["state"] for p in r["result"]["promises"]] if r["result"] else []
    return r["old"], r["promises"], states, sorted(s["key"] for s in r["surprises"])


def store(cfg: Config, name: str, by: str, old: str | None, promises: list[str], left_out: list[dict], found: list[dict],
          result: dict | None) -> tuple[dict, bool]:
    """Keep a result, and whether it is another one than the newest. `result` is None for what no program compares: a dataset
    that comes or goes with a release."""
    with _lock(cfg):
        now = iso()
        r = {"id": "", "set": name, "by": by, "first": now, "last": now, "times": 1, "old": old, "promises": promises,
             "left_out": left_out, "surprises": found, "result": result}
        newest = next(iter(kept(cfg, name)), None)
        again = newest is not None and _finding(newest) == _finding(r)
        if again:
            r = {**r, "id": newest["id"], "first": newest["first"], "times": newest["times"] + 1}
        else:
            base, n = f"{name}-{datetime.now():%Y%m%d-%H%M%S}", 1
            r["id"] = base
            while path(cfg, r).exists():
                n += 1
                r["id"] = f"{base}-{n}"
        state.write_json(path(cfg, r), r)
        attempt(cfg, name, by, COMPARED)
        return r, not again


def new_copy(cfg: Config, name: str) -> Path | None:
    p = cfg.comparisons_dir / name / NEW
    return p if p.is_dir() else None


def take_copy(cfg: Config, name: str, new: Path) -> None:
    """Move a new copy here, in place of the one before."""
    with _lock(cfg):
        there, aside = cfg.comparisons_dir / name / NEW, cfg.comparisons_dir / name / f".{NEW}.part"
        shutil.rmtree(aside, ignore_errors=True)
        shutil.move(new, aside)  # another disk copies: a death half way leaves no copy that looks whole
        drop_copy(cfg, name)
        os.rename(aside, there)


def drop_copy(cfg: Config, name: str) -> None:
    if there := new_copy(cfg, name):
        shutil.rmtree(there)


# ---------------------------------------------------------------- what stands now


def standing(cfg: Config, name: str, live: set[str]) -> list[dict]:
    """The surprises of a dataset as last found, settled or not, each with `since`, `by` and `result`. The newest result speaks for the
    promises it was asked about, an older one for those that no newer one was. `live`: the ids of the entries that were not
    taken back."""
    results, judged, out = kept(cfg, name), set(), {}
    for n, r in enumerate(results):
        for s in r["surprises"]:
            mine = [i for i in s["entries"] if i in live]
            if s["entries"] and not mine and s["kind"] != MOVED:
                continue  # it was about what a promise said, and the promise was taken back
            if s["key"] in out or (n and not set(mine) - judged):
                continue
            since = r["first"]
            for older in results[n + 1:]:
                if s["key"] not in [x["key"] for x in older["surprises"]]:
                    break
                since = older["first"]
            out[s["key"]] = {**s, "set": name, "entries": mine, "since": since, "by": r["by"], "result": r["id"]}
        judged |= set(r["promises"])
    return list(out.values())


def judged_in(cfg: Config, name: str, ident: str) -> dict | None:
    """The newest result that was asked about this promise."""
    return next((r for r in kept(cfg, name) if ident in r["promises"]), None)
