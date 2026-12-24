"""`factory check-goldens <name> [--allowed FILE]`: every golden move on a session's branch, judged against
the sprint's allowed moves (design control-scripts D7). Read only.

The base is `git merge-base <main> HEAD` in the worktree (no fetch); only commits are judged. A move is
each changed scalar leaf of a JSON golden, keyed by its path (`reference/tables/firings/content`), or
each changed file of a `file` golden; an added or removed golden is one move. All globs are fnmatch
(`*` spans folders; `**/`, and `*/` as a whole folder, also match no folder: `*/sidecar` takes `sidecar`).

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
A repo that declares no goldens (`goldens = []`) has no moves and needs no allowed file: without one at
the default path it passes with "no goldens declared for <repo>"; one that is there is still read.
Exit: 0 every move allowed; 1 a move not allowed; 2 a missing or invalid allowed file, or a JSON golden
that does not parse.
"""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass, field
from fnmatch import fnmatch
from itertools import product
from pathlib import Path

from .config import Repo
from .records import Resolved, git, git_out

EXPECTS = ("move", "may")


# A `**/`, or a `*/` that is a whole folder (at the start or after a `/`): either may match no folder at all.
_NO_FOLDER = re.compile(r"\*\*/|(?:^|(?<=/))\*/")


def glob_match(path: str, pattern: str) -> bool:
    """fnmatch, where `*` spans folders, and where each `**/` (B17), and each `*/` that is a whole folder,
    may also match no folder at all: `tests/goldens/**/*.json` matches `tests/goldens/a.json`, and the key
    `*/sidecar` matches `sidecar` (an example world's golden keeps its sidecar at the top level). `a*/b`
    still needs its folder."""
    seps = _NO_FOLDER.findall(pattern)
    parts = _NO_FOLDER.split(pattern)
    for keep in product((True, False), repeat=len(seps)):
        candidate = parts[0] + "".join((sep if k else "") + rest for k, sep, rest in zip(keep, seps, parts[1:]))
        if fnmatch(path, candidate):
            return True
    return False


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
        if not any(glob_match(m.file, p) for p in self.paths):
            return False
        return not self.keys or (m.key is not None and any(glob_match(m.key, k) for k in self.keys))


@dataclass
class Result:
    code: int
    base: str
    allowed: list[tuple[Move, str]] = field(default_factory=list)
    not_allowed: list[Move] = field(default_factory=list)
    unmoved: list[Entry] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)
    no_goldens: str = ""  # the repo's name when it declares no goldens

    @property
    def summary(self) -> str:
        if self.no_goldens:
            return f"no goldens declared for {self.no_goldens} (base {self.base[:9]})"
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
        golden = next((g for g in repo.goldens if glob_match(path, g.glob)), None)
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


def _data(repo: Repo, found: list[Move]) -> dict[str, list[str]]:
    """The published datasets the moves are of, each with its golden files (`data = true`, config.Golden)."""
    out: dict[str, list[str]] = {}
    for file in sorted({m.file for m in found if any(g.data and glob_match(m.file, g.glob) for g in repo.goldens)}):
        out.setdefault(Path(file).stem, []).append(file)
    return out


def data_moves(repo: Repo, worktree: Path) -> dict[str, tuple[str, float]]:
    """The published datasets this branch changes: `{name: (its golden files, when a commit of the branch first moved one)}`."""
    if not any(g.data for g in repo.goldens):
        return {}
    base, found = moves(repo, worktree)
    out = {}
    for name, files in sorted(_data(repo, found).items()):
        # --full-history: a merge that took main's file would hide the branch's own move before it.
        times = git_out(worktree, "log", "--full-history", "--format=%at", f"{base}..HEAD", "--", *files)
        # A move made in a merge commit is in no commit's own changes: then the branch's tip dates it.
        out[name] = (", ".join(files), min(map(float, (times or git_out(worktree, "log", "-1", "--format=%at")).split())))
    return out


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
    """By file, then by cause (named once); a JSON golden's leaves under one parent on one line, and
    sibling parents with the same leaves on one line: `fork/tables/firings/branches/{trunk, trunk@a}`."""
    lines: list[str] = []
    by_file: dict[str, dict[str, list[Move]]] = {}
    for m, cause in items:
        by_file.setdefault(m.file, {}).setdefault(cause, []).append(m)
    for f, causes in by_file.items():
        for cause, ms in causes.items():
            label = f"   [{cause}]" if cause else ""
            whole = [m for m in ms if m.key is None]
            if whole:
                lines.append(f"  {f}: {', '.join(m.kind for m in whole)}{label}")
            leaves = [m for m in ms if m.key is not None]
            if not leaves:
                continue
            lines.append(f"  {f}{label}")
            parents: dict[str, list[str]] = {}
            for m in leaves:
                parent, _, leaf = m.key.rpartition("/")
                parents.setdefault(parent, []).append(_mark(m, leaf))
            siblings: dict[tuple[str, str], list[str]] = {}
            for parent, names in parents.items():
                head, _, last = parent.rpartition("/")
                siblings.setdefault((head if head else "\0" + parent, ", ".join(names)), []).append(last)
            for (head, names), lasts in siblings.items():
                if head.startswith("\0") or len(lasts) == 1:
                    where = head[1:] if head.startswith("\0") else f"{head}/{lasts[0]}"
                else:
                    where = f"{head}/{{{', '.join(lasts)}}}"
                lines.append(f"    {where or '(top)'}: {names}")
    return lines


def check(res: Resolved, allowed_path: Path | None = None) -> Result:
    rec, repo = res.record, res.repo
    path = allowed_path or res.plan.control / "allowed" / f"{rec.branch}.toml"
    head = git_out(res.worktree, "rev-parse", "HEAD") or "?"
    lines = [f"check-goldens {rec.name}: {repo.name}, branch {rec.branch}, worktree {rec.worktree}"]
    # Nothing can move in a repo with no goldens, so the default allowed file may be absent; a named one
    # must exist, and one that is there is checked as always.
    skip = not repo.goldens and allowed_path is None and not path.exists()
    try:
        raw, entries = ({}, []) if skip else load_allowed(path, repo.name, rec.branch)
        base, found = moves(repo, res.worktree)
    except GoldenError as exc:
        lines.append(f"ERROR: {exc}")
        return Result(2, "", lines=lines)
    plan = f", plan {raw['plan']}" if raw.get("plan") else ""
    lines.append(f"base {base[:9]} (merge-base {repo.main} HEAD), head {head[:9]}")
    if skip:
        lines.append(f"no goldens declared for {repo.name}: no allowed file needed")
    else:
        lines.append(f"allowed file {path} ({len(entries)} entries{plan})")
    if git_out(res.worktree, "status", "--porcelain"):
        lines.append("note: the worktree has uncommitted changes; only commits are judged")
    if data := sorted(_data(repo, found)):
        lines.append(f"published data that changes: {', '.join(data)} (each needs a promise with a statement: factory entry)")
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
    none = "" if repo.goldens else repo.name
    verdict = f"no goldens declared for {none}" if none else (
        "every move allowed" if not code else f"{len(not_allowed)} moves not allowed")
    lines.append(f"\nresult: {verdict}")
    return Result(code, base, allowed, not_allowed, unmoved, lines, no_goldens=none)
