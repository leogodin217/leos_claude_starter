"""Shared test scaffolding: a project config in a temp dir, and environment for child processes."""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parents[2]
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from factory import config, installed, state, timing  # noqa: E402

GATE_SRC = TOOLS / "factory" / "gate"

SESSION_VARS = ("FACTORY_ROLE", "FACTORY_SESSION", "FACTORY_GATE_HELD", "FACTORY_GATE_RUN", "FACTORY_TIMING_ID",
                "GATE_SERIES", "PYTEST_PLUGINS", "PYTEST_XDIST_AUTO_NUM_WORKERS", "TMUX", "TMUX_PANE")
"""What the session or gate that runs the kit suite sets for itself; no test may see it."""


def as_claude(test: unittest.TestCase) -> tuple[int, str]:
    """Until `test` ends, this process passes for the Claude process its commands run in; its pid and start time."""
    me = (os.getpid(), state.start_time(os.getpid()))
    p = mock.patch.object(state, "claude_pid", lambda start=None: me)
    p.start()
    test.addCleanup(p.stop)
    return me


def watcher_of(me: tuple[int, str], plan: str | None) -> dict:
    """The record of a live `factory watch` in the Claude process `me`."""
    return {"pid": os.getpid(), "pid_started": state.start_time(os.getpid()), "plan": plan, "since": 0,
            "claude": me[0], "claude_started": me[1]}


def own_environment(test: unittest.TestCase, **env: str) -> None:
    """Until `test` ends, os.environ has `env` and none of SESSION_VARS."""
    p = mock.patch.dict(os.environ, env)
    p.start()
    test.addCleanup(p.stop)
    for k in SESSION_VARS:
        os.environ.pop(k, None)  # the patch restores it


def own_settings(test: unittest.TestCase, root: Path) -> Path:
    """Until `test` ends, the owner's Claude settings are a file in `root` that holds the kit's hooks as the guide says."""
    path = root / "claude-settings.json"
    path.write_text(json.dumps(installed.block()))
    p = mock.patch.object(installed, "SETTINGS", path)
    p.start()
    test.addCleanup(p.stop)
    return path


class Project(unittest.TestCase):
    """A temp project: factory.toml (plus `extra_toml`), a state dir, errors kept in the temp dir."""

    extra_toml = ""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / "status").mkdir()
        self.cfg_path = self.root / "factory.toml"
        self.cfg_path.write_text(textwrap.dedent("""
            [project]
            name = "t"
            [paths]
            state_dir = "state"
            status_dirs = ["status"]
            """) + textwrap.dedent(self.extra_toml))
        self.errors = self.root / "errors.json"
        self.quiet = self.root / "quiet"
        self.kmsg = self.root / "kmsg"  # the kernel log the gate reads, empty
        self.kmsg.touch()
        self.settings = own_settings(self, self.root)
        for p in (mock.patch.object(state, "ERRORS", self.errors),
                  mock.patch.object(state, "QUIET", self.quiet),
                  mock.patch.object(state, "_tmux_session_name", return_value=None)):
            p.start()
            self.addCleanup(p.stop)
        own_environment(self, **self.child_env())
        self.cfg = config.load(self.cfg_path)

    def child_env(self, **extra) -> dict:
        env = {"FACTORY_CONFIG": str(self.cfg_path), "FACTORY_ERRORS": str(self.errors),
               "FACTORY_KIT": str(TOOLS), "FACTORY_QUIET": str(self.quiet), "FACTORY_KMSG": str(self.kmsg),
               "FACTORY_SETTINGS": str(self.settings)}
        return {**env, **extra}

    def env(self, **extra) -> dict:
        return {**os.environ, **self.child_env(), **extra}

    def gate_copy(self) -> Path:
        """The real gate, copied, so its locks live in the temp dir and never touch the machine's."""
        d = self.root / "gate"
        d.mkdir(exist_ok=True)
        g = d / "gate"
        shutil.copy(GATE_SRC, g)
        g.chmod(0o755)
        return g

    def hold(self, lock: Path):
        """Hold a gate lock from the test process; returns the fd (close it to release)."""
        fd = os.open(lock, os.O_CREAT | os.O_RDWR, 0o644)
        fcntl.flock(fd, fcntl.LOCK_EX)
        self.addCleanup(lambda: _close(fd))
        return fd

    def git(self, cwd: Path, *args: str) -> str:
        return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True,
                              text=True, env=self.git_env()).stdout.strip()

    def git_env(self) -> dict:
        return {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
                "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}

    def make_repo(self, path: Path, files: dict[str, str] | None = None) -> Path:
        path.mkdir(parents=True)
        self.git(path, "init", "-q", "-b", "main")
        for name, text in (files or {"README": "x\n"}).items():
            (path / name).parent.mkdir(parents=True, exist_ok=True)
            (path / name).write_text(text)
        self.git(path, "add", "-A")
        self.git(path, "commit", "-q", "-m", "init")
        return path


class GateProject(Project):
    """The real gate's source, copied into the temp dir: the locks are private to the test."""

    def setUp(self):
        super().setUp()
        self.gate = self.gate_copy()
        self.locks = self.gate.parent

    def run_gate(self, *args, **env):
        return subprocess.run([str(self.gate), *args], env=self.env(**env), cwd=self.root,
                              capture_output=True, text=True, timeout=60)

    def start_gate(self, *args, **env):
        p = subprocess.Popen([str(self.gate), *args], env=self.env(**env), cwd=self.root,
                             start_new_session=True, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True)
        self.addCleanup(self._kill, p)
        return p

    def _kill(self, p):
        if p.poll() is None:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait()
        if p.stdout:
            p.stdout.close()

    def lines(self):
        return timing.read(self.cfg.timing_log)


def _close(fd: int) -> None:
    try:
        os.close(fd)
    except OSError:
        pass
