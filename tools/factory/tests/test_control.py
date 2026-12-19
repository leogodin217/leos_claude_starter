"""Control's identity (the /control marker, FACTORY_ROLE=control, control-<P>) and watcher registration
(design D11)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from unittest import mock

from factory import cli, state
from factory.tests._kit import PLAN, Kit

HOOKS = __import__("pathlib").Path(__file__).resolve().parents[2] / "hooks"


class IdentityTests(Kit):
    def test_control_role_and_plan_from_the_environment(self):
        with mock.patch.dict(os.environ, {"FACTORY_ROLE": "control", "FACTORY_PLAN": "fin"}):
            ident = state.identify(self.cfg, "s1")
        self.assertEqual((ident.name, ident.role, ident.plan), ("control-fin", "control", "fin"))

    def test_the_name_control_p_is_control_unless_the_role_says_worker(self):
        with mock.patch.dict(os.environ, {"FACTORY_SESSION": "control-fin"}):
            self.assertEqual(state.identify(self.cfg, None), state.Identity("control-fin", "control"))
        with mock.patch.dict(os.environ, {"FACTORY_SESSION": "control-fin", "FACTORY_ROLE": "worker"}):
            ident = state.identify(self.cfg, None)
        self.assertEqual((ident.role, ident.plan), ("worker", None))

    def test_the_marker_in_each_case(self):
        self.assertEqual(state.mark_control(self.cfg, "s1", "/control fin"), state.Identity("control-fin", "control"))
        self.assertEqual(state.identify(self.cfg, "s1").plan, "fin", "the cache keeps it for the session")
        self.assertEqual(state.mark_control(self.cfg, "s2", "/control"), state.Identity("control-fin", "control"),
                         "alone, with one controlled plan")
        self.assertEqual(state.mark_control(self.cfg, "s3", "/control the-plan --dry-run").name, "control-fin",
                         "by slug, flags left out")
        tagged = ("<command-message>control</command-message>\n<command-name>/control</command-name>\n"
                  "<command-args>fin</command-args>")
        self.assertEqual(state.mark_control(self.cfg, "s4", tagged).name, "control-fin")
        for prompt in ("/controls fin", "please /control fin", "/control nope", ""):
            with self.subTest(prompt=prompt):
                self.assertIsNone(state.mark_control(self.cfg, "s5", prompt))
        self.assertFalse((self.cfg.ids_dir / "s5").exists())
        with mock.patch.dict(os.environ, {"FACTORY_ROLE": "worker"}):
            self.assertIsNone(state.mark_control(self.cfg, "s6", "/control fin"), "a worker")
        other = self.root / "control-o"
        (other / "status").mkdir(parents=True)
        (self.root / "plans" / "o.md").write_text(
            PLAN.format(control=other, handoffs=self.handoffs).replace("short-name: fin", "short-name: o"))
        self.assertIsNone(state.mark_control(self.cfg, "s7", "/control"), "alone, with two controlled plans")
        self.assertEqual(state.mark_control(self.cfg, "s7", "/control o").name, "control-o")

    def test_the_heartbeat_hook_records_control_on_the_prompt(self):
        env = {**os.environ, **self.child_env()}
        env.pop("FACTORY_ROLE", None)
        event = {"hook_event_name": "UserPromptSubmit", "session_id": "sid-1", "prompt": "/control fin",
                 "transcript_path": "/t.jsonl", "cwd": "/somewhere"}
        r = subprocess.run([sys.executable, str(HOOKS / "factory_heartbeat.py")], input=json.dumps(event),
                           capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        beat = json.loads((self.cfg.beats_dir / "control-fin.json").read_text())
        self.assertEqual((beat["role"], beat["plan"], beat["state"]), ("control", "fin", "working"))
        event = {**event, "hook_event_name": "Stop", "prompt": None}
        subprocess.run([sys.executable, str(HOOKS / "factory_heartbeat.py")], input=json.dumps(event),
                       capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(json.loads((self.cfg.beats_dir / "control-fin.json").read_text())["state"], "idle",
                         "later events find it through the identity cache")

    def test_a_new_control_names_the_older_one_still_alive(self):
        state.write_json(self.cfg.beats_dir / "control-fin.json", {
            "session_id": "old", "pid": os.getpid(), "pid_started": state._stat(os.getpid())[20], "role": "control"})
        with mock.patch.object(state, "claude_pid", return_value=(None, None)):
            beat = state.record_beat(self.cfg, state.Identity("control-fin", "control"),
                                     {"hook_event_name": "UserPromptSubmit", "session_id": "new"})
        self.assertEqual((beat["previous"]["session_id"], beat["previous"]["pid"]), ("old", os.getpid()))


class WatcherTests(Kit):
    def test_watch_registers_while_it_runs_and_removes_itself(self):
        seen = []
        with mock.patch.object(cli.time, "sleep", lambda _: seen.append(state.live_watchers(self.cfg, "fin"))):
            code, out = self.factory("watch", "--plan", "fin", "--interval", "0", "--timeout", "0.005")
        self.assertEqual(code, 0, out)
        self.assertEqual([[(w["pid"], w["plan"]) for w in ws] for ws in seen[:1]], [[(os.getpid(), "fin")]])
        self.assertEqual(state.live_watchers(self.cfg), [])
        self.assertEqual(list(self.cfg.watchers_dir.glob("*.json")), [])

    def test_a_watcher_counts_for_its_plan_and_an_unfiltered_one_for_every_plan(self):
        me = {"pid": os.getpid(), "pid_started": state._stat(os.getpid())[20]}
        state.write_json(self.cfg.watchers_dir / "1.json", {**me, "plan": "other"})
        self.assertEqual(state.live_watchers(self.cfg, "fin"), [])
        state.write_json(self.cfg.watchers_dir / "2.json", {**me, "plan": None})
        self.assertEqual([w["plan"] for w in state.live_watchers(self.cfg, "fin")], [None])

    def test_a_dead_watcher_does_not_count_and_is_cleared_at_the_next_registration(self):
        dead = subprocess.Popen(["true"])
        dead.wait()
        state.write_json(self.cfg.watchers_dir / f"{dead.pid}.json", {"pid": dead.pid, "pid_started": "1",
                                                                       "plan": "fin"})
        reused = {"pid": os.getpid(), "pid_started": "not-its-start", "plan": "fin"}  # a reused pid
        state.write_json(self.cfg.watchers_dir / "reused.json", reused)
        self.assertEqual(state.live_watchers(self.cfg, "fin"), [])
        path = state.register_watcher(self.cfg, "fin", now=time.time())
        self.assertEqual(sorted(p.name for p in self.cfg.watchers_dir.glob("*.json")), [path.name])
