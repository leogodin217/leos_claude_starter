"""The SessionStart reminder hook, run as Claude Code runs it: a process with the event on stdin."""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap

from factory import signals
from factory.signals import SEVERE, WARN, Observation, Params
from factory.tests._support import TOOLS, Project

HOOK = TOOLS / "hooks" / "factory_signals.py"


class ReminderTests(Project):
    def setUp(self):
        super().setUp()
        self.store = self.root / "store"
        self.cfg_path.write_text(self.cfg_path.read_text() + textwrap.dedent(f"""
            [nightly]
            store = "{self.store}"
            worktrees = "{self.root}/wt"
            gate = "/bin/true"
            """))

    def hook(self, **env):
        r = subprocess.run([sys.executable, str(HOOK)], input='{"hook_event_name": "SessionStart"}',
                           capture_output=True, text=True, env=self.env(**env), timeout=30)
        self.assertEqual(r.returncode, 0)
        return r.stdout

    def signal(self, repo, subject, severity=SEVERE):
        signals.reconcile(self.store, "2026-12-15",
                          [Observation(repo, "c", subject, severity, "correctness", f"fails: {subject}")],
                          [], set(), Params())

    def test_silent_without_signals(self):
        self.assertEqual(self.hook(), "")

    def test_two_lines_with_counts_when_untriaged_signals_exist(self):
        self.signal("forge", "a")
        self.signal("composite", "b", WARN)
        out = json.loads(self.hook())
        msg = out["systemMessage"]
        self.assertEqual(out["hookSpecificOutput"], {"hookEventName": "SessionStart", "additionalContext": msg})
        lines = msg.splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0], "nightly: 2 untriaged signals (1 severe) in composite, forge.")
        self.assertIn("python3 -m factory signals", lines[1])

    def test_silent_once_everything_is_triaged(self):
        self.signal("forge", "a")
        (s,) = signals.load_all(self.store)
        signals.triage(self.store, s["id"], "watched")
        self.assertEqual(self.hook(), "")

    def test_silent_for_control_launched_sessions(self):
        self.signal("forge", "a")
        self.assertEqual(self.hook(FACTORY_ROLE="worker"), "")
        self.assertEqual(self.hook(FACTORY_ROLE="control"), "")
        self.assertNotEqual(self.hook(), "")

    def test_a_broken_config_is_silent_and_recorded(self):
        self.signal("forge", "a")
        self.assertEqual(self.hook(FACTORY_CONFIG=str(self.root / "missing.toml")), "")
        self.assertIn("factory_signals", self.errors.read_text())

    def test_last_night_is_named(self):
        self.signal("forge", "a")
        (self.store / "runs").mkdir()
        (self.store / "runs" / "2026-12-15.json").write_text(json.dumps(
            {"night": "2026-12-15", "start": 1, "status": "fail", "checks": [{"exit": 0}, {"exit": 1}]}))
        self.assertIn("last night 2026-12-15 fail (1/2 checks exit 0)", json.loads(self.hook())["systemMessage"])
