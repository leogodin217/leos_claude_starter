"""Factory configuration: three layers, resolved in order.

1. Workflow (this package): code and defaults. Nothing project-specific.
2. Project: a TOML file (for example `factory.toml` in the project's coordinating repo).
3. Machine: `~/.config/factory.json`, mapping project names to their TOML file:

       {"default": "fabulexa", "projects": {"fabulexa": "/home/me/projects/eco/factory.toml"}}

The project file is found from, in order: an explicit path, `$FACTORY_CONFIG`, the project
named by `$FACTORY_PROJECT` (or the machine default) in the machine registry.
"""

from __future__ import annotations

import json
import os
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path

MACHINE_REGISTRY = Path("~/.config/factory.json").expanduser()
NOTE_REGISTRY = Path("~/.config/note.json").expanduser()


KIT = Path(__file__).resolve().parent.parent


def kit_command(args: str) -> str:
    """The exact shell command for a kit command, for whoever is told to run it."""
    return f"cd {KIT} && python3 -m factory {args}"


class ConfigError(Exception):
    pass


@dataclass
class GuardRule:
    pattern: str      # a Python regex on the Bash command; "" when the rule names a check
    message: str
    roles: list[str]  # "worker", "control"; empty means every factory session
    check: str = ""   # a named check of factory/guards.py (CHECKS), for what a pattern cannot say


READERS = ("pytest", "clean-identity", "real-emit", "peaks")
"""How the nightly runner reads a check's output (factory/nightly.py)."""


@dataclass
class NightlyRepo:
    name: str
    path: Path   # the main checkout; the nightly worktree is <worktrees>/nightly-<name>
    sync: str    # shell command run in the nightly worktree after the reset


@dataclass
class NightlyCheck:
    repo: str
    name: str
    reader: str
    command: str          # bash; {tree} the nightly worktree, {out} the check's output dir
    timeout_min: float
    options: dict[str, str] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.repo}:{self.name}"


@dataclass
class Prune:
    """[nightly.review.prune]: one oversized document a night, left as a patch for control."""
    on: bool
    repo: str               # a [[nightly.repos]] name
    first: list[str]        # documents to take first, in order; then the largest over min_kb
    min_kb: float


@dataclass
class Review:
    """[nightly.review]: the nightly correctness review by `claude -p` (factory/review.py)."""
    on: bool
    repos: list[str]        # [[nightly.repos]] names whose merges it reads
    minutes: float          # per night, every review together
    tokens: int             # per night, every review together: input, cache and output tokens
    end_by: str             # "HH:MM": no review runs past this clock time
    memcap: Path            # the memcap script: the session and each command it runs are capped
    session_mb: int         # the claude process
    command_mb: int         # each command the review runs
    command_min: float
    model: str              # [launch]'s --model
    effort: str | None      # [launch]'s --effort
    sync: dict[str, str] = field(default_factory=dict)  # per repo: how its trees get a whole environment
    prune: Prune | None = None


@dataclass
class Nightly:
    store: Path
    worktrees: Path
    gate: Path
    at: str                 # "HH:MM": the timer's hour and the window's start
    latest_start: str       # a scheduled start after this is skipped
    keep_nights: int
    window: int             # rolling median over this many earlier points
    min_points: int
    drift_pct: float
    persist: int
    large_pct: float
    floor_wall_s: float
    floor_peak_mb: float
    coverage_drop_pt: float
    yield_s: float          # pause between checks, so a session waiting on the gate goes first
    repos: list[NightlyRepo]
    checks: list[NightlyCheck]
    review: Review | None = None

    def repo(self, name: str) -> NightlyRepo:
        return next(r for r in self.repos if r.name == name)


GATES = ("hold", "warn")
"""What a gate about data does with its reasons: refuse, or only tell them."""


@dataclass
class Comparison:
    """[comparison]: the program that holds statements about data against the old and the new copy (factory/comparing.py),
    where a night leaves the new copies, and what the two gates do (factory/gates.py)."""
    command: list[str]    # called with STATEMENT.json... --old DIR --new DIR --set NAME --json FILE
    check: str            # the nightly check ("repo:name") that publishes the new copies
    published: str        # where, one folder per dataset: "{out}/..."
    pack: str             # where in a release's pack the copy lies
    tags: str             # which releases carry datasets: a glob on the tag
    close: str            # closing a plan, one of GATES
    release: str          # a release, one of GATES


GOLDEN_FORMATS = ("json", "file")
"""How check-goldens counts moves: each changed scalar leaf of a JSON golden, or each changed file."""

CI_MODES = ("required", "local")


@dataclass
class Golden:
    glob: str     # fnmatch, relative to the repo root; `*` spans folders
    format: str   # one of GOLDEN_FORMATS
    data: bool = False  # each file is the fingerprint of one published dataset, named by the file's stem


@dataclass
class Repo:
    """A repo control lands work in ([[repos]]). A session's repo is the one whose main checkout's .git
    is its worktree's common git dir."""
    name: str
    path: Path            # the main checkout
    main: str             # its main branch
    system_prompt: Path | None  # relative to the main checkout; None: Claude's default system prompt
    ci: str               # "required": land waits for ci_check on the PR; "local": land merges on local gates
    ci_check: str         # the summary check that decides, for ci = "required"
    ci_wait_min: float
    land_gates: list[str]  # timing-log series that must have passed at the landed commit (ci = "local")
    goldens: list[Golden] = field(default_factory=list)


@dataclass
class ToldRepo:
    """A repo whose landings a brief must tell: every [[repos]] entry, and [[brief.repos]] for one `land` does not
    land in."""
    name: str
    path: Path   # the main checkout
    main: str    # its main branch


@dataclass
class Launch:
    command: list[str]    # the claude command line, before --system-prompt-file and the prompt


@dataclass
class Machine:
    """Another machine heavy commands may run on (remote.py)."""
    name: str
    ssh: str                # what ssh calls it
    sync: dict[str, str]    # per repo: what makes a fresh checkout ready to run
    lands: bool = False     # whether a passing run there counts as a land gate


@dataclass
class Config:
    name: str
    path: Path
    state_dir: Path          # written by the factory: beats, ids, answers, asks
    status_dirs: list[Path]  # written by sessions: <name>.md, "key: value" lines
    decisions: list[Path]    # one ruling per "- <date>" line
    plans_dir: Path | None
    plan_statuses: list[str]
    policy: Path | None
    tmux_prefix: str
    control_sessions: list[str]
    stale_minutes: float
    tool_budget_minutes: float
    screen_patterns: list[str]
    guard: list[GuardRule] = field(default_factory=list)
    timing_log: Path | None = None
    nightly: Nightly | None = None
    comparison: Comparison | None = None
    launch: Launch | None = None
    handover_tokens: int | None = None  # [control]: from this size of its conversation on, control hands over
    repos: list[Repo] = field(default_factory=list)
    machines: list[Machine] = field(default_factory=list)
    brief_words: list[str] = field(default_factory=list)       # [brief] words: record words a brief may not use
    brief_repos: list[ToldRepo] = field(default_factory=list)  # [[brief.repos]]: told beside `repos`
    vault: str | None = None       # [plans] vault: its name, and its folder from the note registry
    vault_path: Path | None = None
    _notes: dict = field(default_factory=dict, init=False, repr=False, compare=False)
    _active: list | None = field(default=None, init=False, repr=False, compare=False)

    def repo(self, name: str) -> Repo | None:
        return next((r for r in self.repos if r.name == name), None)

    def told_repos(self) -> list[ToldRepo]:
        """Every repo whose landings a brief must tell (docs/sprints/center/k3-entries.md, decision 5)."""
        return [ToldRepo(r.name, r.path, r.main) for r in self.repos] + self.brief_repos

    def notes(self, folder: Path | None) -> list:
        """The notes of a vault folder with their texts (plans.read_notes), read at first use and kept as long as this
        config: a command loads one, so it reads each note once. Not at load: the hooks load the config on every event and
        never need them. A command that changes a note reads that one itself."""
        if folder not in self._notes:
            from . import plans
            self._notes[folder] = plans.read_notes(folder)
        return self._notes[folder]

    def active_plans(self) -> list:
        """The plans with one of `plan_statuses`, the last updated first."""
        if self._active is None:
            from . import plans
            self._active = plans.of_status(self.notes(self.plans_dir), self.plan_statuses)
        return self._active

    def controlled_plans(self) -> list:
        """The active plans with a control folder."""
        return [p for p in self.active_plans() if p.control is not None]

    def plan(self, name: str | None):
        """The controlled plan `name` stands for (plans.resolve), or PlanError."""
        from . import plans
        return plans.resolve(self.controlled_plans(), name)

    def questions(self) -> list:
        """The vault's question notes; none without a vault."""
        return self.notes(self.vault_path / "questions") if self.vault_path else []

    def fresh(self) -> "Config":
        """This config with every note read again at next use: for a long-running reader (the page, a watcher), so a
        plan's Items, Status and a newly controlled plan show without a restart."""
        return replace(self)

    def status_folders(self) -> list[tuple[Path, str | None]]:
        """Every status folder with the plan it belongs to: each controlled plan's `status/` (design D2), then
        the configured folders that are no plan's (None)."""
        return self._joined("status", self.status_dirs)

    def decision_files(self) -> list[tuple[Path, str | None]]:
        """Every DECISIONS file with its plan, as status_folders."""
        return self._joined("DECISIONS.md", self.decisions)

    def _joined(self, name: str, configured: list[Path]) -> list[tuple[Path, str | None]]:
        out: dict[Path, tuple[Path, str | None]] = {}
        for p in self.controlled_plans():
            path = p.control / name
            out.setdefault(path.resolve(), (path, p.short_name or p.slug))
        for path in configured:
            out.setdefault(path.resolve(), (path, None))
        return list(out.values())

    @property
    def beats_dir(self) -> Path:
        return self.state_dir / "beats"

    @property
    def ids_dir(self) -> Path:
        return self.state_dir / "ids"

    @property
    def answers_dir(self) -> Path:
        return self.state_dir / "answers"

    @property
    def asks_dir(self) -> Path:
        return self.state_dir / "asks"

    @property
    def entries_dir(self) -> Path:
        return self.state_dir / "entries"

    @property
    def copies_dir(self) -> Path:
        """Old copies of datasets, kept until a brief told what changed (copies.py)."""
        return self.state_dir / "copies"

    @property
    def comparisons_dir(self) -> Path:
        """`<dataset>/`: what each comparison of old and new data found (surprises.py)."""
        return self.state_dir / "comparisons"

    @property
    def releases_dir(self) -> Path:
        """`<tag>.json`: what the check of a dataset release said, about which files (gates.py)."""
        return self.state_dir / "releases"

    @property
    def closings_dir(self) -> Path:
        """`<plan>.json`: what the owner let a plan close with (gates.py)."""
        return self.state_dir / "closings"

    @property
    def briefs_dir(self) -> Path:
        """The owner's briefs, `<when written>.json`; not a plan's `briefs/`, which holds its sessions' briefs."""
        return self.state_dir / "briefs"

    @property
    def reads_dir(self) -> Path:
        """Which briefs the owner has read, one file each (briefs.mark)."""
        return self.state_dir / "reads"

    @property
    def writer_dir(self) -> Path:
        """The last brief that was asked for: where it stands, what its writer was given and what it said (writer.py)."""
        return self.state_dir / "writer"

    @property
    def rulings_dir(self) -> Path:
        """Per question ruled on: the ruling `factory record --ask` wrote."""
        return self.state_dir / "rulings"

    @property
    def watchers_dir(self) -> Path:
        return self.state_dir / "watchers"

    @property
    def woke_dir(self) -> Path:
        """`<plan>.json`: when a watcher of the plan last exited on a change (design D11, amended)."""
        return self.state_dir / "woke"

    @property
    def long_background_file(self) -> Path:
        """Background commands past the tool budget a watcher already woke control for: {"<session> <started> <command>":
        when}. A watcher wakes once for each, not each time its session goes back to waiting on it."""
        return self.state_dir / "long-background.json"

    @property
    def listeners_dir(self) -> Path:
        """One lock, live record and list of announced answers per Claude process and plan (listening.py)."""
        return self.state_dir / "listeners"

    @property
    def nudges_dir(self) -> Path:
        """What each plan's control was already told once: an unread wake, a gap in watching (state.nudged)."""
        return self.state_dir / "nudges"

    @property
    def wakes_dir(self) -> Path:
        """`<plan>.json`: the plan's last `factory wake`: when, and what each session showed then."""
        return self.state_dir / "wakes"


def _path(value: str | None, base: Path) -> Path | None:
    if not value:
        return None
    p = Path(os.path.expandvars(value)).expanduser()
    return p if p.is_absolute() else (base / p).resolve()


def _vault_path(vault: str) -> Path:
    try:
        reg = json.loads(NOTE_REGISTRY.read_text())
        return Path(reg["vaults"][vault])
    except (OSError, ValueError, KeyError) as exc:
        raise ConfigError(f"vault {vault!r} not found in {NOTE_REGISTRY}") from exc


def _paths(value, base: Path) -> list[Path]:
    """A path or a list of paths; empty entries dropped."""
    values = value if isinstance(value, list) else [value]
    return [p for v in values if (p := _path(v, base)) is not None]


def find_config_path(explicit: str | os.PathLike | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser()
    if os.environ.get("FACTORY_CONFIG"):
        return Path(os.environ["FACTORY_CONFIG"]).expanduser()
    try:
        reg = json.loads(MACHINE_REGISTRY.read_text())
    except OSError as exc:
        raise ConfigError(
            f"no project config: pass --config, set FACTORY_CONFIG, or write {MACHINE_REGISTRY}"
        ) from exc
    except ValueError as exc:
        raise ConfigError(f"{MACHINE_REGISTRY} is not valid JSON") from exc
    name = os.environ.get("FACTORY_PROJECT") or reg.get("default")
    try:
        return Path(reg["projects"][name]).expanduser()
    except (KeyError, TypeError) as exc:
        raise ConfigError(f"project {name!r} is not in {MACHINE_REGISTRY}") from exc


def load(explicit: str | os.PathLike | None = None) -> Config:
    path = find_config_path(explicit)
    try:
        raw = tomllib.loads(path.read_text())
    except OSError as exc:
        raise ConfigError(f"cannot read {path}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    base = path.parent
    project = raw.get("project", {})
    paths = raw.get("paths", {})
    plans = raw.get("plans", {})
    sessions = raw.get("sessions", {})
    live = raw.get("liveness", {})

    name = project.get("name") or path.stem
    plans_dir = _path(plans.get("dir"), base)
    vault_path = _vault_path(plans["vault"]) if plans.get("vault") else None
    if plans_dir is None and vault_path is not None:
        plans_dir = vault_path / plans.get("folder", "plans")

    state_dir = _path(paths.get("state_dir"), base) or Path(
        f"~/.local/state/factory/{name}"
    ).expanduser()

    guard = [
        GuardRule(
            pattern=r.get("pattern", ""),
            message=r.get("message", "blocked by a factory rule"),
            roles=list(r.get("roles", [])),
            check=r.get("check", ""),
        )
        for r in raw.get("guard", {}).get("rules", [])
    ]

    repos = _repos(raw.get("repos", []), base, path)
    brief_words, brief_repos = _brief(raw.get("brief", {}), {r.name for r in repos}, base, path)
    nightly = _nightly(raw.get("nightly"), base, path, raw.get("launch"))
    return Config(
        launch=_launch(raw.get("launch"), path),
        handover_tokens=_handover_tokens(raw.get("control"), path),
        comparison=_comparison(raw.get("comparison"), nightly, path),
        repos=repos,
        machines=_machines(raw.get("machines", []), path),
        brief_words=brief_words,
        brief_repos=brief_repos,
        timing_log=_path(raw.get("timing", {}).get("log"), base) or state_dir / "timing.jsonl",
        nightly=nightly,
        name=name,
        path=path,
        state_dir=state_dir,
        status_dirs=_paths(paths.get("status_dirs", paths.get("status_dir")), base),
        decisions=_paths(paths.get("decisions"), base),
        plans_dir=plans_dir,
        plan_statuses=list(plans.get("statuses", ["active"])),
        policy=_path(paths.get("policy"), base),
        tmux_prefix=sessions.get("tmux_prefix", "claude-"),
        control_sessions=list(sessions.get("control", [])),
        stale_minutes=float(live.get("stale_minutes", 15)),
        tool_budget_minutes=float(live.get("tool_budget_minutes", 45)),
        screen_patterns=list(live.get("screen_patterns", ["Please run /login"])),
        guard=guard,
        vault=plans.get("vault"),
        vault_path=vault_path,
    )


def _launch(raw: dict | None, path: Path) -> Launch | None:
    if not raw:
        return None
    command = raw.get("command")
    if not isinstance(command, list) or not command or not all(isinstance(c, str) and c for c in command):
        raise ConfigError(f"{path}: launch.command must be a non-empty list of strings (the claude command line)")
    return Launch(command=command)


def _machines(raw: list, path: Path) -> list[Machine]:
    out = []
    for r in raw:
        sync = r.get("sync") if isinstance(r, dict) else None
        if not (isinstance(r, dict) and {"name", "ssh", "sync"} <= set(r) <= {"name", "ssh", "sync", "lands"}
                and all(isinstance(r[k], str) and r[k] and not r[k].startswith("-") for k in ("name", "ssh"))
                and isinstance(sync, dict) and all(isinstance(v, str) and v for v in sync.values())
                and isinstance(r.get("lands", False), bool)):
            raise ConfigError(f"{path}: each [[machines]] has name, ssh, a [machines.sync] table of repo = command, and may have "
                              "lands = true or false")
        out.append(Machine(**r))
    if len({m.name for m in out}) != len(out):
        raise ConfigError(f"{path}: two [[machines]] have one name")
    return out


def _handover_tokens(raw: dict | None, path: Path) -> int | None:
    if raw is None:
        return None
    n = raw.get("handover_tokens") if isinstance(raw, dict) and set(raw) == {"handover_tokens"} else None
    if type(n) is not int or n <= 0:
        raise ConfigError(f"{path}: [control] has exactly handover_tokens, a whole number above 0")
    return n


def _comparison(raw: dict | None, nightly: Nightly | None, path: Path) -> Comparison | None:
    if raw is None:
        return None
    where, keys = f"{path}: comparison", set(Comparison.__annotations__)
    if not isinstance(raw, dict) or set(raw) != keys:
        raise ConfigError(f"{where} has exactly {', '.join(Comparison.__annotations__)}")
    command = raw["command"]
    if not isinstance(command, list) or not command or not all(isinstance(c, str) and c for c in command):
        raise ConfigError(f"{where}.command must be a non-empty list of strings")
    if not all(isinstance(raw[k], str) and raw[k] for k in keys - {"command"}):
        raise ConfigError(f"{where}: {', '.join(k for k in Comparison.__annotations__ if k != 'command')} must be texts")
    if raw["check"] not in [c.key for c in nightly.checks] if nightly else True:
        raise ConfigError(f"{where}.check {raw['check']!r} is no nightly check (repo:name)")
    if not raw["published"].startswith("{out}/") or ".." in Path(raw["published"]).parts:
        raise ConfigError(f"{where}.published must be a folder in the check's own: {{out}}/<folder>")
    if Path(raw["pack"]).is_absolute() or ".." in Path(raw["pack"]).parts:
        raise ConfigError(f"{where}.pack must be a folder inside the pack")
    for k in ("close", "release"):
        if raw[k] not in GATES:
            raise ConfigError(f"{where}.{k} {raw[k]!r} is not one of {', '.join(GATES)}")
    return Comparison(**{**raw, "command": [os.path.expanduser(os.path.expandvars(c)) for c in command]})


REPO_KEYS = {"name", "path", "main", "system_prompt", "ci", "ci_check", "ci_wait_min", "land_gates", "goldens"}


def _repos(raw: list, base: Path, path: Path) -> list[Repo]:
    """[[repos]]: every key that decides a landing is written out; nothing on the landing path defaults."""
    repos = []
    for r in raw:
        where = f"{path}: repo {r.get('name', '?')}"
        unknown = set(r) - REPO_KEYS
        if unknown:
            raise ConfigError(f"{where}: unknown keys {', '.join(sorted(unknown))}")
        try:
            name, rpath, main, ci = r["name"], _path(r["path"], base), r["main"], r["ci"]
            raw_goldens = r["goldens"]
        except KeyError as exc:
            raise ConfigError(f"{where}: lacks {exc.args[0]!r}"
                              + (" (goldens = [] when the repo has none)" if exc.args[0] == "goldens" else "")) from None
        if ci not in CI_MODES:
            raise ConfigError(f"{where}: ci {ci!r} is not one of {', '.join(CI_MODES)}")
        if ci == "required" and (not r.get("ci_check") or "ci_wait_min" not in r):
            raise ConfigError(f"{where}: ci = \"required\" needs ci_check (the summary check) and ci_wait_min")
        gates = r.get("land_gates", [])
        if not isinstance(gates, list) or not all(isinstance(x, str) and x for x in gates):
            raise ConfigError(f"{where}: land_gates must be a list of timing-log series")
        if ci == "local" and not gates:
            raise ConfigError(f"{where}: ci = \"local\" needs land_gates (what land requires at the sha)")
        if ci == "required" and gates:
            raise ConfigError(f"{where}: land_gates is for ci = \"local\"; CI decides here")
        goldens = []
        for g in raw_goldens if isinstance(raw_goldens, list) else [None]:
            if (not isinstance(g, dict) or set(g) - {"data"} != {"glob", "format"} or g["format"] not in GOLDEN_FORMATS
                    or not g["glob"] or not isinstance(g.get("data", False), bool)):
                raise ConfigError(f"{where}: each golden is exactly a glob and a format ({', '.join(GOLDEN_FORMATS)}), "
                                  "and data = true when its files are the fingerprints of published datasets")
            goldens.append(Golden(glob=g["glob"], format=g["format"], data=g.get("data", False)))
        prompt = r.get("system_prompt")
        if prompt is not None and (not isinstance(prompt, str) or not prompt):
            raise ConfigError(f"{where}: system_prompt must be a path (leave it out for Claude's default prompt)")
        sp = Path(os.path.expandvars(prompt)).expanduser() if prompt else None
        repos.append(Repo(
            name=name, path=rpath, main=main,
            system_prompt=None if sp is None else sp if sp.is_absolute() else rpath / sp,
            ci=ci, ci_check=r.get("ci_check", ""), ci_wait_min=float(r.get("ci_wait_min", 0)),
            land_gates=list(gates), goldens=goldens,
        ))
    names = [r.name for r in repos]
    if len(set(names)) != len(names):
        raise ConfigError(f"{path}: two [[repos]] entries share a name")
    return repos


def _brief(raw: dict, landing: set[str], base: Path, path: Path) -> tuple[list[str], list[ToldRepo]]:
    """[brief]: the project's record words, and the repos to tell that are not in [[repos]] (`landing`)."""
    where = f"{path}: brief"
    if not isinstance(raw, dict):
        raise ConfigError(f"{where} must be a table")
    unknown = set(raw) - {"words", "repos"}
    if unknown:
        raise ConfigError(f"{where}: unknown keys {', '.join(sorted(unknown))}")
    words = raw.get("words", [])
    if not isinstance(words, list) or not all(isinstance(w, str) and w for w in words):
        raise ConfigError(f"{where}.words must be a list of words")
    repos, given = [], raw.get("repos", [])
    for r in given if isinstance(given, list) else [None]:
        if not isinstance(r, dict) or set(r) != {"name", "path", "main"} or not all(isinstance(v, str) and v for v in r.values()):
            raise ConfigError(f"{where}.repos: each entry is exactly a name, a path and a main")
        if r["name"] in landing | {x.name for x in repos}:
            raise ConfigError(f"{where}.repos: {r['name']} is there already (every [[repos]] entry is told)")
        repos.append(ToldRepo(r["name"], _path(r["path"], base), r["main"]))
    return list(words), repos


def _hhmm(value: str, what: str, path: Path) -> str:
    try:
        h, m = (int(x) for x in value.split(":"))
        if not (0 <= h < 24 and 0 <= m < 60):
            raise ValueError
    except (ValueError, AttributeError):
        raise ConfigError(f"{path}: nightly.{what} must be HH:MM, not {value!r}") from None
    return f"{h:02d}:{m:02d}"


def _flag(command: list, name: str) -> str | None:
    """The value after `name` in a command line, or None."""
    return command[command.index(name) + 1] if name in command[:-1] else None


REVIEW_KEYS = {"on", "repos", "minutes", "tokens", "end_by", "memcap", "session_mb", "command_mb", "command_min", "sync",
               "prune"}


def _prune(raw: dict | None, repos: set[str], where: str) -> Prune | None:
    if raw is None:
        return None
    unknown = set(raw) - {"on", "repo", "first", "min_kb"}
    if unknown:
        raise ConfigError(f"{where}.prune: unknown keys {', '.join(sorted(unknown))}")
    on, repo, first = raw.get("on"), raw.get("repo"), raw.get("first", [])
    if not isinstance(on, bool):
        raise ConfigError(f"{where}.prune.on must be true or false")
    if repo not in repos:
        raise ConfigError(f"{where}.prune.repo must name a [[nightly.repos]] entry")
    if not isinstance(first, list) or not all(isinstance(x, str) and x for x in first):
        raise ConfigError(f"{where}.prune.first must be a list of document paths")
    return Prune(on=on, repo=repo, first=list(first), min_kb=float(raw.get("min_kb", 64)))


def _review(raw: dict | None, repos: set[str], base: Path, path: Path, launch: dict | None) -> Review | None:
    if raw is None:
        return None
    where = f"{path}: nightly.review"
    unknown = set(raw) - REVIEW_KEYS
    if unknown:
        raise ConfigError(f"{where}: unknown keys {', '.join(sorted(unknown))}")
    try:
        on, names, memcap = raw["on"], raw["repos"], raw["memcap"]
        minutes, tokens = float(raw["minutes"]), int(raw["tokens"])
    except KeyError as exc:
        raise ConfigError(f"{where} lacks {exc.args[0]!r}") from None
    if not isinstance(on, bool):
        raise ConfigError(f"{where}.on must be true or false")
    if not isinstance(names, list) or not names or not set(names) <= repos:
        raise ConfigError(f"{where}.repos must name [[nightly.repos]] entries")
    if minutes <= 0 or tokens <= 0:
        raise ConfigError(f"{where}: minutes and tokens must be above 0")
    sync = raw.get("sync", {})
    if not isinstance(sync, dict) or not set(sync) <= set(names) or not all(isinstance(v, str) and v for v in sync.values()):
        raise ConfigError(f"{where}.sync maps a reviewed repo to its sync command")
    command = (launch or {}).get("command") or []
    model = _flag(command, "--model")
    if not model:
        raise ConfigError(f"{where}: [launch] command names no --model (the review runs the model named there)")
    return Review(
        on=on, repos=list(names), minutes=minutes, tokens=tokens,
        end_by=_hhmm(raw.get("end_by", "07:30"), "review.end_by", path),
        memcap=_path(memcap, base), session_mb=int(raw.get("session_mb", 2000)),
        command_mb=int(raw.get("command_mb", 3000)), command_min=float(raw.get("command_min", 5)),
        model=model, effort=_flag(command, "--effort"), sync=dict(sync),
        prune=_prune(raw.get("prune"), repos, where),
    )


def _nightly(raw: dict | None, base: Path, path: Path, launch: dict | None = None) -> Nightly | None:
    if not raw:
        return None
    repos = [
        NightlyRepo(name=r["name"], path=_path(r["path"], base), sync=r.get("sync", ""))
        for r in raw.get("repos", [])
    ]
    names = {r.name for r in repos}
    checks = []
    for c in raw.get("checks", []):
        try:
            check = NightlyCheck(
                repo=c["repo"], name=c["name"], reader=c["reader"], command=c["command"],
                timeout_min=float(c["timeout_min"]),
                options={k: str(v) for k, v in c.get("options", {}).items()},
            )
        except KeyError as exc:
            raise ConfigError(f"{path}: a nightly check lacks {exc.args[0]!r}") from None
        if check.repo not in names:
            raise ConfigError(f"{path}: nightly check {check.key} names no [[nightly.repos]] entry")
        if check.reader not in READERS:
            raise ConfigError(f"{path}: nightly check {check.key}: reader {check.reader!r} is not one of {', '.join(READERS)}")
        checks.append(check)
    keys = [c.key for c in checks]
    if len(set(keys)) != len(keys):
        raise ConfigError(f"{path}: two nightly checks share a repo:name")
    try:
        store = _path(raw["store"], base)
        worktrees = _path(raw["worktrees"], base)
        gate = _path(raw["gate"], base)
    except KeyError as exc:
        raise ConfigError(f"{path}: nightly lacks {exc.args[0]!r}") from None
    return Nightly(
        store=store, worktrees=worktrees, gate=gate,
        at=_hhmm(raw.get("at", "02:00"), "at", path),
        latest_start=_hhmm(raw.get("latest_start", "05:00"), "latest_start", path),
        keep_nights=int(raw.get("keep_nights", 3)),
        window=int(raw.get("window", 7)),
        min_points=int(raw.get("min_points", 3)),
        drift_pct=float(raw.get("drift_pct", 20)),
        persist=int(raw.get("persist", 3)),
        large_pct=float(raw.get("large_pct", 50)),
        floor_wall_s=float(raw.get("floor_wall_s", 2)),
        floor_peak_mb=float(raw.get("floor_peak_mb", 64)),
        coverage_drop_pt=float(raw.get("coverage_drop_pt", 0.5)),
        yield_s=float(raw.get("yield_s", 30)),
        repos=repos, checks=checks,
        review=_review(raw.get("review"), names, base, path, launch),
    )
