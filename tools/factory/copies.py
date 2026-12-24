"""The old copy of a dataset, kept so that a change can be compared (docs/sprints/center/d1-statements.md, part 2).

`<state_dir>/copies/<dataset>-<fingerprint>/` holds the files, read only; `<...>.json` beside it says from where, when,
and every file's sha256. The same content is one copy, whoever asks for it. entries.py takes one while it stores a
promise, and says which promises hold it.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
from datetime import datetime
from pathlib import Path

from . import state
from .config import Config

ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*-[0-9a-f]{12}")
KEEP_FREE = 10 * 1000**3
"""Bytes a new copy must leave free on the disk."""


class CopyError(Exception):
    pass


def _now() -> str:
    return datetime.fromtimestamp(time.time()).astimezone().isoformat(timespec="seconds")


def folder(cfg: Config, ident: str) -> Path:
    return cfg.copies_dir / ident


def _record(cfg: Config, ident: str) -> Path:
    return cfg.copies_dir / f"{ident}.json"


def load(cfg: Config, ident: str) -> dict | None:
    """A copy's record, or None when there is none of that id. A removed one has `removed`."""
    return state.read_json(_record(cfg, ident)) if ID.fullmatch(ident) else None


def load_all(cfg: Config) -> list[dict]:
    """The copies that were not removed, oldest first."""
    out = []
    for p in cfg.copies_dir.glob("*.json"):
        r = state.read_json(p)
        if not isinstance(r, dict):
            raise CopyError(f"{p} cannot be read")
        if not r.get("removed"):
            out.append(r)
    return sorted(out, key=lambda r: (r["taken"], r["id"]))


# ---------------------------------------------------------------- taking one


def _files(source: Path) -> dict[str, Path]:
    """The files of a dataset by their name in the copy: a folder's, or the one file."""
    if source.is_file():
        return {source.name: source}
    def unreadable(exc: OSError):
        raise exc

    out = {}
    for at, folders, files in os.walk(source, onerror=unreadable):
        for p in (Path(at, n) for n in sorted(folders + files)):
            if p.is_symlink() and p.is_dir() or not (p.is_dir() or p.is_file()):
                raise CopyError(f"{p} is a link to a folder, or no file: name a folder of plain files")
            if p.is_file():
                out[str(p.relative_to(source))] = p
    return out


def _sha(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def whole(cfg: Config, r: dict) -> bool:
    """Every file of the copy is there."""
    return all((folder(cfg, r["id"]) / n).is_file() for n in r["files"])


def same_place(cfg: Config, ident: str, old: str) -> bool:
    """`old` is the path the kept copy `ident` was taken from."""
    r = load(cfg, ident)
    return r is not None and not r.get("removed") and r["from"] == str(_source(old))


def _source(old: str) -> Path:
    try:
        return Path(old).expanduser()
    except RuntimeError as exc:  # ~somebody who is not there
        raise CopyError(f"{old}: {exc}") from None


def fault(cfg: Config, name: str, old: str) -> str | None:
    """Why `old`, a path or the id of a kept copy, cannot be dataset `name`'s old copy; None when it can."""
    if ID.fullmatch(old):
        r = load(cfg, old)
        gone = r is None or r["name"] != name or r.get("removed") or not whole(cfg, r)
        return f"no copy {old} of {name} is kept (factory copy list)" if gone else None
    try:
        path = _source(old)
        if not path.is_absolute():
            return f"{old} is not a full path"
        return None if path.exists() and _files(path) else f"nothing is at {old}"
    except (CopyError, OSError) as exc:
        return str(exc)


READERS = "readers.json"
"""In the state folder: what readers have, `{"tag", "at", "since", "sets": {"<dataset>": "<copy id>"}, "carries": {"<dataset>": ["<promise>"]}}`
(gates.py writes it). `since`: when the first release was recorded; `carries`: the promises whose change is in it."""


def readers_have(cfg: Config) -> dict | None:
    """The last release that was recorded; None before the first."""
    path = cfg.state_dir / READERS
    if not path.exists():
        return None
    r = state.read_json(path)
    if not isinstance(r, dict) or not isinstance(r.get("sets"), dict):
        raise CopyError(f"{path} cannot be read: it says what readers have")
    return r


def keep(cfg: Config, name: str, old: str, origin: str | None = None) -> str:
    """Keep what is at `old`; the copy's id. An id is kept already, and so is content that is there. `origin`: where it is
    from, when `old` is only a place it was unpacked in."""
    if ID.fullmatch(old):
        return old
    source = _source(old)
    try:
        files = _files(source)
        shas = {n: _sha(p) for n, p in files.items()}
        ident = f"{name}-{hashlib.sha256(json.dumps(shas, sort_keys=True).encode()).hexdigest()[:12]}"
        there = load(cfg, ident)
        if there and not there.get("removed") and whole(cfg, there) and all(
                _sha(folder(cfg, ident) / n) == sha for n, sha in shas.items()):
            return ident
        size = sum(p.stat().st_size for p in files.values())
        cfg.copies_dir.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(cfg.copies_dir).free
        if free - size < KEEP_FREE:
            raise CopyError(f"{old} is {size / 1e6:,.0f} MB, and the disk has {free / 1e9:,.1f} GB free: a copy must "
                            f"leave {KEEP_FREE / 1e9:.0f}")
        _sweep(cfg)
        part = cfg.copies_dir / f".{ident}.part"
        for n, p in files.items():
            (part / n).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, part / n)
            if _sha(part / n) != shas[n]:
                _delete(part)
                raise CopyError(f"{p} changed while it was copied: try again when nobody writes it")
        if _files(source).keys() != files.keys():
            _delete(part)
            raise CopyError(f"{old} got or lost a file while it was copied: try again when nobody writes it")
        for p in [*part.rglob("*"), part]:
            p.chmod(0o555 if p.is_dir() else 0o444)
        _delete(folder(cfg, ident))  # a damaged one
        # The record first: a death between the two shows as a copy that is missing, never as files nobody knows of.
        state.write_json(_record(cfg, ident), {
            "id": ident, "name": name, "from": origin or str(source), "bytes": size, "files": shas, "taken": _now()})
        part.rename(folder(cfg, ident))
    except OSError as exc:
        raise CopyError(f"cannot copy {old}: {exc}") from None
    return ident


# ---------------------------------------------------------------- removing one


def _delete(path: Path) -> None:
    if path.is_dir():
        for p in [path, *path.rglob("*")]:
            if p.is_dir():
                p.chmod(0o755)
        shutil.rmtree(path)


def _sweep(cfg: Config) -> None:
    """Delete what a copy or a removal that died left (under the entries' lock nobody else is at it)."""
    for p in [*cfg.copies_dir.glob(".*.part"), *cfg.copies_dir.glob(".*.gone")]:
        _delete(p)


def remove(cfg: Config, ident: str) -> dict:
    """Delete a copy's files; its record stays. Whether it may go is the caller's to ask (entries.remove_copy). The
    folder is moved aside first, so that a removal that dies leaves no half copy in its place."""
    r = {**load(cfg, ident), "removed": _now()}
    if folder(cfg, ident).is_dir():
        _sweep(cfg)
        folder(cfg, ident).rename(cfg.copies_dir / f".{ident}.gone")
    state.write_json(_record(cfg, ident), r)
    _sweep(cfg)
    return r
