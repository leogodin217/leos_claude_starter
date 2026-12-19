"""`factory check-goldens <name> [--allowed FILE]`: every golden move on a session's branch, judged against
the sprint's allowed moves (design control-scripts D7). Read only.

The base is `git merge-base <main> HEAD` in the worktree (no fetch); only commits are judged. A move is
each changed scalar leaf of a JSON golden, keyed by its path (`reference/tables/firings/content`), or
each changed file of a `file` golden; an added or removed golden is one move. All globs are fnmatch
(`*` spans folders).

The allowed file (`<control>/allowed/<branch>.toml` by default):

    sprint = "schedules"            # optional; must be the branch when given
    repo = "composite"              # the session's repo
    plan = "835468897"              # optional: the accepted plan's commit, shown
    [[move]]
    cause = "settle commit: one settle pass a pool"
    paths = ["tests/goldens/worlds/nhs.json"]
    keys = ["*/tables/firings/*", "*/sidecar"]   # optional: leaves of a JSON golden
    expect = "move"                 # "move" (predicted; reported when unmoved) or "may"

An entry with keys matches only leaf moves; one without matches every move in its paths.
Exit: 0 every move allowed; 1 a move not allowed; 2 a missing or invalid allowed file, or a JSON golden
that does not parse.
"""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path

from .config import Repo
from .records import Resolved, git, git_out

EXPECTS = ("move", "may")


class GoldenError(Exception):
    """Exit 2: the allowed file is missing or invalid, or a golden cannot be read."""


@dataclass(frozen=True)
class Move:
    file: str
    key: str | None  # a JSON leaf's path; None for the whole file
    kind: str        # "changed", "added", "removed"


@dataclass
class Entry:
    cause: str
    paths: list[str]
    keys: list[str]
    expect: str
    matched: int = 0

    def matches(self, m: Move) -> bool:
        if not any(fnmatch(m.file, p) for p in self.paths):
            return False
        return not self.keys or (m.key is not None and any(fnmatch(m.key, k) for k in self.keys))


@dataclass
class Result:
    code: int
    base: str
    allowed: list[tuple[Move, str]] = field(default_factory=list)
    not_allowed: list[Move] = field(default_factory=list)
    unmoved: list[Entry] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)

    @property
    def summary(self) -> str:
        return (f"{len(self.allowed)} golden moves allowed, {len(self.not_allowed)} not allowed, "
                f"{len(self.unmoved)} predicted but unmoved (base {self.base[:9]})")


# ---------------------------------------------------------------- moves


def _leaves(x, prefix: str = "") -> dict[str, object]:
    if isinstance(x, dict):
        out = {}
        for k, v in x.items():
            out.update(_leaves(v, f"{prefix}/{k}" if prefix else str(k)))
        return out
    if isinstance(x, list):
        out = {}
        for i, v in enumerate(x):
            out.update(_leaves(v, f"{prefix}/{i}" if prefix else str(i)))
        return out
    return {prefix: x}


def _json_at(worktree: Path, commit: str, path: str) -> dict:
    r = git(worktree, "show", f"{commit}:{path}")
    if r.returncode != 0:
        raise GoldenError(f"cannot read {path} at {commit[:9]}: {r.stderr.strip()}")
    try:
        return json.loads(r.stdout)
    except ValueError as exc:
        raise GoldenError(f"{path} at {commit[:9]} is not valid JSON: {exc}") from None


def moves(repo: Repo, worktree: Path) -> tuple[str, list[Move]]:
    base = git_out(worktree, "merge-base", repo.main, "HEAD")
    if not base:
        raise GoldenError(f"no merge base of {repo.main} and HEAD in {worktree}")
    r = git(worktree, "diff", "--name-status", "--no-renames", base, "HEAD")
    if r.returncode != 0:
        raise GoldenError(f"git diff failed in {worktree}: {r.stderr.strip()}")
    out: list[Move] = []
    for line in r.stdout.splitlines():
        status, _, path = line.partition("\t")
        golden = next((g for g in repo.goldens if fnmatch(path, g.glob)), None)
        if golden is None:
            continue
        if status.startswith("A") or status.startswith("D"):
            out.append(Move(path, None, "added" if status.startswith("A") else "removed"))
        elif golden.format == "file":
            out.append(Move(path, None, "changed"))
        else:
            before, after = _leaves(_json_at(worktree, base, path)), _leaves(_json_at(worktree, "HEAD", path))
            for key in sorted(before.keys() | after.keys()):
                if key not in after:
                    out.append(Move(path, key, "removed"))
                elif key not in before:
                    out.append(Move(path, key, "added"))
                elif before[key] != after[key]:
                    out.append(Move(path, key, "changed"))
    return base, out


# ---------------------------------------------------------------- the allowed file


def load_allowed(path: Path, repo: str, branch: str) -> tuple[dict, list[Entry]]:
    try:
        raw = tomllib.loads(path.read_text())
    except OSError:
        raise GoldenError(f"no allowed file {path}") from None
    except tomllib.TOMLDecodeError as exc:
        raise GoldenError(f"{path}: {exc}") from None
    unknown = set(raw) - {"sprint", "repo", "plan", "move"}
    if unknown:
        raise GoldenError(f"{path}: unknown keys {', '.join(sorted(unknown))}")
    if raw.get("repo") != repo:
        raise GoldenError(f"{path}: repo is {raw.get('repo')!r}, the session's repo is {repo!r}")
    if "sprint" in raw and raw["sprint"] != branch:
        raise GoldenError(f"{path}: sprint is {raw['sprint']!r}, the session's branch is {branch!r}")
    entries = []
    for i, m in enumerate(raw.get("move", []), 1):
        where = f"{path}: move {i}"
        if not isinstance(m, dict):
            raise GoldenError(f"{where} is not a table")
        bad = set(m) - {"cause", "paths", "keys", "expect"}
        if bad:
            raise GoldenError(f"{where}: unknown keys {', '.join(sorted(bad))}")
        cause, paths, keys, expect = m.get("cause"), m.get("paths"), m.get("keys", []), m.get("expect", "move")
        if not isinstance(cause, str) or not cause.strip():
            raise GoldenError(f"{where} needs a cause")
        if not isinstance(paths, list) or not paths or not all(isinstance(p, str) and p for p in paths):
            raise GoldenError(f"{where} needs paths, a list of globs")
        if not isinstance(keys, list) or not all(isinstance(k, str) and k for k in keys):
            raise GoldenError(f"{where}: keys must be a list of globs")
        if expect not in EXPECTS:
            raise GoldenError(f"{where}: expect {expect!r} is not one of {', '.join(EXPECTS)}")
        entries.append(Entry(cause.strip(), paths, keys, expect))
    return raw, entries


# ---------------------------------------------------------------- judging


def judge(found: list[Move], entries: list[Entry]) -> tuple[list[tuple[Move, str]], list[Move], list[Entry]]:
    allowed, not_allowed = [], []
    for m in found:
        hits = [e for e in entries if e.matches(m)]
        for e in hits:
            e.matched += 1
        if hits:
            allowed.append((m, hits[0].cause))
        else:
            not_allowed.append(m)
    unmoved = [e for e in entries if e.expect == "move" and not e.matched]
    return allowed, not_allowed, unmoved


def _mark(m: Move, leaf: str) -> str:
    return {"added": "+", "removed": "-"}.get(m.kind, "") + leaf


def _grouped(items: list[tuple[Move, str]]) -> list[str]:
    """By file; a JSON file's leaves under one parent on one line, with their cause."""
    lines: list[str] = []
    by_file: dict[str, list[tuple[Move, str]]] = {}
    for m, cause in items:
        by_file.setdefault(m.file, []).append((m, cause))
    for f, ms in by_file.items():
        whole = [(m, c) for m, c in ms if m.key is None]
        for m, c in whole:
            lines.append(f"  {f}: {m.kind}" + (f"   [{c}]" if c else ""))
        leaves = [(m, c) for m, c in ms if m.key is not None]
        if not leaves:
            continue
        lines.append(f"  {f}")
        groups: dict[tuple[str, str], list[str]] = {}
        for m, c in leaves:
            parent, _, leaf = m.key.rpartition("/")
            groups.setdefault((parent, c), []).append(_mark(m, leaf))
        for (parent, c), names in groups.items():
            lines.append(f"    {parent or '(top)'}: {', '.join(names)}" + (f"   [{c}]" if c else ""))
    return lines


def check(res: Resolved, allowed_path: Path | None = None) -> Result:
    rec, repo = res.record, res.repo
    path = allowed_path or res.plan.control / "allowed" / f"{rec.branch}.toml"
    head = git_out(res.worktree, "rev-parse", "HEAD") or "?"
    lines = [f"check-goldens {rec.name}: {repo.name}, branch {rec.branch}, worktree {rec.worktree}"]
    try:
        raw, entries = load_allowed(path, repo.name, rec.branch)
        base, found = moves(repo, res.worktree)
    except GoldenError as exc:
        lines.append(f"ERROR: {exc}")
        return Result(2, "", lines=lines)
    plan = f", plan {raw['plan']}" if raw.get("plan") else ""
    lines.append(f"base {base[:9]} (merge-base {repo.main} HEAD), head {head[:9]}")
    lines.append(f"allowed file {path} ({len(entries)} entries{plan})")
    if git_out(res.worktree, "status", "--porcelain"):
        lines.append("note: the worktree has uncommitted changes; only commits are judged")
    allowed, not_allowed, unmoved = judge(found, entries)
    lines.append(f"\nALLOWED ({len(allowed)} moves)")
    lines += _grouped(allowed)
    lines.append(f"\nNOT ALLOWED ({len(not_allowed)} moves)")
    lines += _grouped([(m, "") for m in not_allowed])
    lines.append(f"\nPREDICTED BUT UNMOVED ({len(unmoved)})")
    for e in unmoved:
        keys = f" keys {', '.join(e.keys)}" if e.keys else ""
        lines.append(f"  [{e.cause}] {', '.join(e.paths)}{keys}")
    code = 1 if not_allowed else 0
    lines.append(f"\nresult: {'every move allowed' if not code else f'{len(not_allowed)} moves not allowed'}")
    return Result(code, base, allowed, not_allowed, unmoved, lines)
