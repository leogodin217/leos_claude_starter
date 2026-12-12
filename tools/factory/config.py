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
from dataclasses import dataclass, field
from pathlib import Path

MACHINE_REGISTRY = Path("~/.config/factory.json").expanduser()
NOTE_REGISTRY = Path("~/.config/note.json").expanduser()


class ConfigError(Exception):
    pass


@dataclass
class GuardRule:
    pattern: str
    message: str
    roles: list[str]  # "worker", "control"; empty means every factory session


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
    if plans_dir is None and plans.get("vault"):
        plans_dir = _vault_path(plans["vault"]) / plans.get("folder", "plans")

    state_dir = _path(paths.get("state_dir"), base) or Path(
        f"~/.local/state/factory/{name}"
    ).expanduser()

    guard = [
        GuardRule(
            pattern=r["pattern"],
            message=r.get("message", "blocked by a factory rule"),
            roles=list(r.get("roles", [])),
        )
        for r in raw.get("guard", {}).get("rules", [])
    ]

    return Config(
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
    )
