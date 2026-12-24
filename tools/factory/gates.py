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
from typing import Iterator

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
    out = [(f"{e['id']}:{why[0]}", f"{e['id']}: {why[1]}") for e in r.promises
           if e["plan"] == plan and (why := comparing.why_open(r, e)) and why[0] != "surprises"]
    return out + [(s["key"], f"[{s['key']}] {name}: {s['text']}") for name, found in r.unsettled.items() for s in found if plan in s["plans"]]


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
    kept = {c["id"]: c for c in entries.kept_copies(cfg)}
    reasons: list[Reason] = []
    files, results = {}, []
    for name, path in going.items():
        sha = _sha(path) if path.is_file() else None
        with _copy_in(cfg, path) as folder:
            files[name] = {"path": str(path), "sha256": sha, "files": _files(folder)}
            if name not in has["sets"]:
                if not any(comparing.has_landed(e) and s["name"] == name and "old" not in s
                           for e in comparing.Records(cfg).promises for s in e["data"]["sets"]):
                    results.append(_note(cfg, name, by, "new", f"{name} is new in this release, and no promise says that it comes"))
                say(f"{name}: new")
                continue
            base = kept.get(has["sets"][name])
            if base is None:
                reasons.append((f"{name}:failed", f"{name}: the copy that readers have is gone from the kit"))
            elif base["files"] == files[name]["files"]:
                say(f"{name}: the same files as in {has['tag']}")
            else:
                try:
                    results.append(comparing.compare(cfg, name, folder, by, base)[0])
                    say(f"{name}: compared, {len(results[-1]['surprises'])} surprise(s)")
                except comparing.CompareError as exc:
                    reasons.append((f"{name}:failed", f"{name}: could not be compared: {exc}"))
    results += [_note(cfg, name, by, "gone", f"{name} is not in this release, and readers have it from {has['tag']}")
                for name in sorted(set(has["sets"]) - set(going))]
    open_ = {s["key"] for found in entries.unsettled(cfg).values() for s in found}
    reasons += [(s["key"], f"[{s['key']}] {r['set']}: {s['text']}" + (f"  [{', '.join(s['entries'])}]" if s["entries"] else "  [no promise states it]"))
                for r in results for s in r["surprises"] if s["key"] in open_]
    rec = {"tag": tag, "at": surprises.iso(), "against": has["tag"], "ok": not reasons or said is not None or cfg.comparison.release == "warn",
           "reasons": [text for _, text in reasons], "owner": said, "files": files, "results": [r["id"] for r in results]}
    state.write_json(cfg.releases_dir / f"{tag}.json", rec)
    return rec


def _note(cfg: Config, name: str, by: str, what: str, text: str) -> dict:
    """Keep that a dataset comes or goes: a surprise no program has to find."""
    s = {"key": surprises.key(surprises.UNSTATED, name, what), "kind": surprises.UNSTATED, "text": text, "entries": []}
    return surprises.store(cfg, name, by, None, [], [], [s], None)[0]


def released(cfg: Config, tag: str, given: list[str]) -> dict:
    """The release is out: keep the copies that readers have now, in place of those before. Refused for other content than the check
    said yes to; the first one there is has nothing to be held against."""
    _needs(cfg)
    _tag(cfg, tag)
    going, rec = packs(given), _record(cfg, tag)
    first = copies.readers_have(cfg) is None
    if not first and not (rec and rec["ok"]):
        raise GateError(f"{tag} was not checked, or the check said no: factory data check --release {tag} PACK...")
    if not first and (other := sorted(set(going) ^ set(rec["files"]))):
        raise GateError(f"the check of {tag} was about other datasets: {', '.join(other)}")
    sets = {}
    with entries._lock(cfg):  # copies are taken under it (copies._sweep)
        for name, path in going.items():
            with _copy_in(cfg, path) as folder:
                if not first and _files(folder) != rec["files"][name]["files"]:
                    raise GateError(f"{path} is not the {name} that was checked")
                sets[name] = copies.keep(cfg, name, str(folder), origin=str(path))
        now = {"tag": tag, "at": surprises.iso(), "sets": sets}
        state.write_json(cfg.state_dir / copies.READERS, now)
    return now


def to_record(cfg: Config) -> list[str]:
    """What orient reminds control of: a release that got its yes and was never recorded as out."""
    has = copies.readers_have(cfg)
    if cfg.comparison is None or has is None:
        return []
    found = [r for p in cfg.releases_dir.glob("*.json") if (r := state.read_json(p)) and r["ok"] and r["tag"] != has["tag"]
             and briefs.when(r["at"]) >= briefs.when(has["at"])]
    return [f"{r['tag']} may go out since {r['at'][:16].replace('T', ' ')}: once it is public, factory data released {r['tag']} "
            + " ".join(f"{n}={f['path']}" for n, f in r["files"].items()) for r in sorted(found, key=lambda r: briefs.when(r["at"]))]


# ---------------------------------------------------------------- the guard's question


def may_go_out(cfg: Config, verb: str, tag: str | None, given: list[str | None], cwd: Path | None) -> str | None:
    """Why `gh release <verb> <tag> <files>` may not run; None when it may. What only running the command would tell is refused."""
    ask = "factory data check --release TAG PACK... says whether it may go out"
    if tag is None:
        return f"the tag of the release cannot be read from the command: write it out ({ask})"
    if not fnmatchcase(tag, cfg.comparison.tags):
        return None
    rec = _record(cfg, tag)
    if rec is None:
        return f"the data of {tag} was not checked: {ask}"
    if not rec["ok"]:
        return f"the check of {tag} said no, for {len(rec['reasons'])} reason(s): {rec['reasons'][0]}"
    good = {f["sha256"]: name for name, f in rec["files"].items() if f["sha256"]}
    for g in given:
        if g is None:
            return "a file of the release cannot be read from the command: write its path out, or set the variable in the same command"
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
