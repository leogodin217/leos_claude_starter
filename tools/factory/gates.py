"""The two gates about data: closing a plan, and a dataset release (docs/sprints/center/d5-nightly-comparison.md, section 5).

Each is a question with a yes or no and its reasons (`factory data check`). What makes sure it is asked: the note tool holds the
closing of a plan (`closing_faults`), and the guard `release` holds `gh release create` and `upload` (`may_go_out`). The setting `warn`
tells the reasons and holds nothing.
"""

from __future__ import annotations

import glob
import hashlib
import os
import posixpath
import shutil
import tarfile
import tempfile
from contextlib import contextmanager
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Callable, Iterator

from . import briefs, comparing, copies, entries, plans, state, statements, surprises
from .config import Config

PACKS = (".tar.gz", ".tgz", ".tar")


class GateError(Exception):
    """Why the question cannot be answered, or a step may not be taken."""


Reason = tuple[str, str]
"""A code that stays the same while the reason does, and the reason in words."""


# ---------------------------------------------------------------- closing a plan


def closing(cfg: Config, plan: str) -> list[Reason]:
    """Everything about a plan's data that is not settled, whatever the owner let it close with."""
    r = comparing.Records(cfg)
    out = [(f"{e['id']}:{why[0]}:{entries.landed(cfg, e)}", f"{e['id']}: {why[1]}") for e in r.promises
           if e["plan"] == plan and (why := comparing.why_open(r, e)) and why[0] != "surprises"]
    return out + [(s["key"], f"[{s['key']}] {name}: {s['text']}") for name, found in r.unsettled.items() for s in found
                  if plan in s["plans"] and "release" not in s]


def _let_through(cfg: Config, plan: str) -> dict:
    return state.read_json(cfg.closings_dir / f"{plan}.json") or {"covers": []}


def closing_left(cfg: Config, plan: str) -> list[Reason]:
    """What holds the closing of a plan: `closing` without what the owner let through."""
    covers = _let_through(cfg, plan)["covers"]
    return [r for r in closing(cfg, plan) if r[0] not in covers]


def let_close(cfg: Config, plan: str, ask: str) -> dict:
    """The owner lets a plan close with what is open now; what comes later is not covered."""
    said = entries.owners_word(cfg, ask, plan)
    reasons = closing(cfg, plan)
    rec = {**said, "at": surprises.iso(), "covers": [code for code, _ in reasons], "reasons": [text for _, text in reasons]}
    state.write_json(cfg.closings_dir / f"{plan}.json", rec)
    return rec


def closing_faults(cfg: Config, plan: str) -> tuple[list[str], bool]:
    """For the note tool: why a plan's note should not be closed, and whether that holds it."""
    if cfg.comparison is None:
        return [], False
    return [text for _, text in closing_left(cfg, plan)], cfg.comparison.close == "hold"


def plan_name(cfg: Config, name: str) -> str:
    """The short name of a controlled plan, or of a closed one that entries know."""
    try:
        return cfg.plan(name).short_name
    except plans.PlanError:
        if name in {e["plan"] for e in entries.load_all(cfg)}:
            return name
        raise


def closed_unsettled(cfg: Config) -> list[str]:
    """For `factory check`: the plans that were closed around the gate, by an edit of the note."""
    if cfg.comparison is None or cfg.comparison.close != "hold":
        return []
    try:
        there = {p.short_name for p in cfg.controlled_plans()}
        known = {e["plan"] for e in entries.load_all(cfg) if "data" in e} | {p for found in entries.unsettled(cfg).values() for s in found for p in s["plans"]}
        return [f"plan {p} is closed, and {len(left)} thing(s) about its data are not settled: factory data check --plan {p}"
                for p in sorted(known - there) if (left := closing_left(cfg, p))]
    except (entries.EntryError, copies.CopyError, surprises.StoreError, OSError) as exc:
        return [f"whether closed plans left data unsettled cannot be read: {exc}"]


# ---------------------------------------------------------------- the packs of a release


def _sha(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def packs(given: list[str]) -> dict[str, Path]:
    """The datasets that go out, by name: `<name>.tar.gz`, or `NAME=PATH` for a pack or folder of another name."""
    out: dict[str, Path] = {}
    for g in given:
        name, _, at = g.partition("=") if statements.NAME.fullmatch(g.partition("=")[0]) and "=" in g else ("", "", g)
        path = Path(at).expanduser().absolute()
        name = name or next((path.name[:-len(end)] for end in PACKS if path.name.endswith(end)), path.name if path.is_dir() else "")
        if not path.exists():
            raise GateError(f"nothing is at {path}")
        if path.is_file() and not path.name.endswith(PACKS):
            raise GateError(f"{path} is no pack ({', '.join(PACKS)}) and no folder")
        if not statements.NAME.fullmatch(name):
            raise GateError(f"{path}: say which dataset it is: NAME={g}")
        if name in out:
            raise GateError(f"two of them are {name}")
        out[name] = path
    if not out:
        raise GateError("name the packs that go out")
    return out


@contextmanager
def _copy_in(cfg: Config, path: Path) -> Iterator[Path]:
    """The folder of the copy: the one given, or what lies under `[comparison] pack` in a pack, unpacked for as long as it is needed."""
    if path.is_dir():
        yield path
        return
    cfg.releases_dir.mkdir(parents=True, exist_ok=True)
    inside = posixpath.normpath(cfg.comparison.pack) + "/"
    with tempfile.TemporaryDirectory(dir=cfg.releases_dir, prefix=".unpacked-") as d:
        try:
            with tarfile.open(path) as tar:
                for m in tar:
                    at = posixpath.normpath(m.name)
                    if m.isfile() and at.startswith(inside):  # normalised: no `..` is left behind the prefix
                        to = Path(d, at[len(inside):])
                        to.parent.mkdir(parents=True, exist_ok=True)
                        with open(to, "wb") as f:
                            shutil.copyfileobj(tar.extractfile(m), f)
        except (tarfile.TarError, EOFError, OSError) as exc:
            raise GateError(f"{path} cannot be unpacked: {exc}") from None
        if not any(Path(d).iterdir()):
            raise GateError(f"{path} holds no {inside}")
        yield Path(d)


def _files(folder: Path) -> dict[str, str]:
    return {str(p.relative_to(folder)): _sha(p) for p in sorted(folder.rglob("*")) if p.is_file()}


# ---------------------------------------------------------------- a release


def _needs(cfg: Config) -> None:
    if cfg.comparison is None:
        raise GateError(f"{cfg.path} names no comparison ([comparison])")


def _tag(cfg: Config, tag: str) -> str:
    if "/" in tag or not fnmatchcase(tag, cfg.comparison.tags):
        raise GateError(f"{tag} is no dataset release ({cfg.comparison.tags})")
    return tag


def _record(cfg: Config, tag: str) -> dict | None:
    return state.read_json(cfg.releases_dir / f"{tag}.json")


def check_release(cfg: Config, tag: str, given: list[str], ask: str | None = None, say=print) -> dict:
    """Hold each pack against what readers have, now, and keep the answer for the guard: which files may go out, or why not."""
    _needs(cfg)
    _tag(cfg, tag)
    going, by = packs(given), f"the check of {tag}"
    said = entries.owners_word(cfg, ask, None) if ask else None
    has = copies.readers_have(cfg)
    if has is None:
        raise GateError("the kit does not know what readers have: record the release that is out now, once (factory data released TAG PACK...)")
    r = comparing.Records(cfg)
    reasons: list[str] = []
    files, results = {}, []

    def comes_or_goes(name: str, text: str) -> None:
        s = {"key": surprises.key(surprises.UNSTATED, name, text), "kind": surprises.UNSTATED, "text": text, "entries": []}
        results.append(surprises.record(name, by, surprises.iso(), None, [], [], [s], None))

    for name, path in going.items():
        sha = _sha(path) if path.is_file() else None
        with _copy_in(cfg, path) as folder:
            files[name] = {"path": str(path), "sha256": sha, "files": _files(folder)}
            if name not in has["sets"]:
                if not any(map(_says_new(name), r.promises)):
                    comes_or_goes(name, f"{name} is new in {tag}, and no promise says that it comes")
                say(f"{name}: new")
                continue
            base = r.copies.get(has["sets"][name])
            if base is None:
                reasons.append(f"{name}: the copy that readers have is gone from the kit")
            elif base["files"] == files[name]["files"]:
                say(f"{name}: the same files as in {has['tag']}")
            else:
                try:
                    held = comparing.held_against(r, name, base, carried=lambda e: _carried(cfg, has, name, e))
                    results.append(comparing.compare_pair(cfg, name, folder, by, surprises.iso(), *held))
                    say(f"{name}: compared, {len(results[-1]['surprises'])} surprise(s)")
                    if beside := results[-1]["promises"] and surprises.beside_the_rows(results[-1]["result"]["besides"]):
                        say(f"  beside its rows, told and held against nobody: {'; '.join(beside)}")
                except comparing.CompareError as exc:
                    reasons.append(f"{name}: could not be compared: {exc}")
    for name in sorted(set(has["sets"]) - set(going)):
        comes_or_goes(name, f"{name} is not in {tag}, and readers have it from {has['tag']}")

    earlier = {s["key"]: s["since"] for x in (_record(cfg, tag) or {}).get("results", []) for s in x["surprises"]}
    done = {s["key"] for e in entries.load_all(cfg) for s in e.get("settled", [])}
    for x in results:
        x["id"] = f"{tag}-{x['set']}"
        for s in x["surprises"]:
            s["since"] = earlier.get(s["key"], x["first"])
            if s["key"] not in done:
                reasons.append(f"[{s['key']}] {x['set']}: {s['text']}" + (f"  [{', '.join(s['entries'])}]" if s["entries"] else "  [no promise states it]"))
    rec = {"tag": tag, "at": surprises.iso(), "against": has["tag"], "ok": not reasons or said is not None or cfg.comparison.release == "warn",
           "reasons": reasons, "owner": said, "files": files, "results": results}
    state.write_json(cfg.releases_dir / f"{tag}.json", rec)
    return rec


def _says_new(name: str) -> Callable[[dict], bool]:
    """Whether a promise that landed says that this dataset is a new one."""
    return lambda e: comparing.has_landed(e) and any(s["name"] == name and "old" not in s for s in e["data"]["sets"])


def _carried(cfg: Config, has: dict, name: str, e: dict) -> bool:
    """What readers have holds this promise's change already: its release was checked and showed it, or it landed before the first
    release that the kit has on record."""
    landed = entries.landed(cfg, e)
    return e["id"] in has["carries"].get(name, []) or (landed is not None and briefs.when(landed) <= briefs.when(has["since"]))


def released(cfg: Config, tag: str, given: list[str]) -> dict:
    """The release is out: keep the copies that readers have now, in place of those before. Refused for other content than the check
    said yes to; the first one there is has nothing to be held against."""
    _needs(cfg)
    _tag(cfg, tag)
    going, rec, has = packs(given), _record(cfg, tag), copies.readers_have(cfg)
    first = has is None
    if not first and not (rec and rec["ok"] and _against_now(rec, has)):
        raise GateError(f"{tag} was not checked against {has['tag']}, or the check said no: factory data check --release {tag} PACK...")
    if not first and (other := sorted(set(going) ^ set(rec["files"]))):
        raise GateError(f"the check of {tag} was about other datasets: {', '.join(other)}")
    shown = {} if first else {x["set"]: [i for i, p in zip(x["promises"], x["result"]["promises"]) if p["state"] != "not_done"]
                              for x in rec["results"] if x["result"]}
    before = {} if first else has["carries"]
    sets = {}
    with entries._lock(cfg):  # copies are taken under it (copies._sweep)
        for name, path in going.items():
            with _copy_in(cfg, path) as folder:
                if not first and _files(folder) != rec["files"][name]["files"]:
                    raise GateError(f"{path} is not the {name} that was checked")
                sets[name] = copies.keep(cfg, name, str(folder), origin=str(path))
        at = surprises.iso()
        now = {"tag": tag, "at": at, "since": at if first else has["since"], "sets": sets,
               "carries": {name: sorted({*before.get(name, []), *shown.get(name, [])}) for name in sets}}
        state.write_json(cfg.state_dir / copies.READERS, now)
    return now


def _against_now(rec: dict, has: dict) -> bool:
    """A check speaks while readers have what it was made against, or have this very release."""
    return rec["against"] == has["tag"] or rec["tag"] == has["tag"]


def to_record(cfg: Config) -> list[str]:
    """What orient reminds control of: a release that got its yes and was never recorded as out."""
    has = copies.readers_have(cfg)
    if cfg.comparison is None or has is None:
        return []
    return [f"{r['tag']} may go out since {r['at'][:16].replace('T', ' ')}: once it is public, factory data released {r['tag']} "
            + " ".join(f"{n}={f['path']}" for n, f in r["files"].items()) for r in surprises.checks(cfg)
            if r["ok"] and r["against"] == has["tag"] and r["tag"] != has["tag"]]


# ---------------------------------------------------------------- the guard's question


def is_dataset_tag(cfg: Config, tag: str | None) -> bool:
    """A tag that cannot be read may be one."""
    return tag is None or fnmatchcase(tag, cfg.comparison.tags)


def may_go_out(cfg: Config, tag: str | None, given: list[str | None], cwd: Path | None, before: list[str]) -> str | None:
    """Why `gh release create` or `upload <tag> <files>` may not run; None when it may. What only running the command would tell is
    refused. `before`: the commands that the same text runs first, which could change the files after this look at them."""
    ask = "factory data check --release TAG PACK... says whether it may go out"
    if tag is None:
        return f"the tag of the release cannot be read from the command: write it out ({ask})"
    if not is_dataset_tag(cfg, tag):
        return None
    rec = _record(cfg, tag)
    if rec is None:
        return f"the data of {tag} was not checked: {ask}"
    if not rec["ok"]:
        return f"the check of {tag} said no, for {len(rec['reasons'])} reason(s): {rec['reasons'][0]}"
    has = copies.readers_have(cfg)
    if has is None or not _against_now(rec, has):
        return f"the check of {tag} was made against {rec['against']}, and readers have something else now: {ask}"
    if before:
        return f"{before[0]} runs first in the same command, and could change the files that were checked: run the release as a command of its own"
    good = {f["sha256"] for f in rec["files"].values()}
    for g in given:
        if g is None:
            return "a file of the release cannot be read from the command: write each path out, or set the variable in the same command"
        if cwd is None and not os.path.isabs(g):
            return f"where {g} lies cannot be read from the command: write its whole path"
        at = os.path.join(cwd or "/", g)
        found = [Path(at)] if os.path.exists(at) else [Path(p) for p in sorted(glob.glob(at))] or [Path(at.rpartition("#")[0])]  # file#label
        for p in found:
            if not p.is_file():
                return f"nothing is at {g}, so it cannot be held against the check of {tag}"
            if _sha(p) not in good:
                return f"{p.name} is not a file that the check of {tag} said yes to: {ask}"
    return None
