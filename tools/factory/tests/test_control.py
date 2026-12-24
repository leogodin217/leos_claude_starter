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
from factory.tests._support import as_claude, watcher_of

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
        self.assertEqual(state.mark_control(self.cfg, "s3", "/control the-plan --verbose").name, "control-fin",
                         "by slug, flags left out")
        tagged = ("<command-message>control</command-message>\n<command-name>/control</command-name>\n"
                  "<command-args>fin</command-args>")
        self.assertEqual(state.mark_control(self.cfg, "s4", tagged).name, "control-fin")
        for prompt in ("/controls fin", "please /control fin", "/control nope", "", "/control fin --dry-run"):
            with self.subTest(prompt=prompt):
                self.assertIsNone(state.mark_control(self.cfg, "s5", prompt))
        self.assertFalse((self.cfg.ids_dir / "s5").exists())
        with mock.patch.dict(os.environ, {"FACTORY_ROLE": "worker"}):
            self.assertIsNone(state.mark_control(self.cfg, "s6", "/control fin"), "a worker")
        other = self.root / "control-o"
        (other / "status").mkdir(parents=True)
        (self.root / "plans" / "o.md").write_text(
            PLAN.format(control=other, handoffs=self.handoffs).replace("short-name: fin", "short-name: o"))
        self.cfg = self.cfg.fresh()  # the next hook is a process of its own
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
                                     {"hook_event_name": "UserPromptSubmit", "session_id": "new"}, takes_over=True)
        self.assertEqual((beat["previous"]["session_id"], beat["previous"]["pid"]), ("old", os.getpid()))


class WatcherTests(Kit):
    def setUp(self):
        super().setUp()
        self.me = as_claude(self)

    def test_watch_registers_while_it_runs_and_removes_itself(self):
        seen = []
        with mock.patch.object(cli, "time", mock.Mock(wraps=time, sleep=lambda _: seen.append(state.live_watchers(self.cfg, "fin")))):
            code, out = self.factory("watch", "--plan", "fin", "--interval", "0", "--timeout", "0.005")
        self.assertEqual(code, 0, out)
        self.assertEqual([[(w["pid"], w["plan"]) for w in ws] for ws in seen[:1]], [[(os.getpid(), "fin")]])
        self.assertEqual(state.live_watchers(self.cfg), [])
        self.assertEqual(list(self.cfg.watchers_dir.glob("*.json")), [])

    def test_a_watcher_counts_for_its_plan_and_an_unfiltered_one_for_every_plan(self):
        state.write_json(self.cfg.watchers_dir / "1.json", watcher_of(self.me, "other"))
        self.assertEqual(state.live_watchers(self.cfg, "fin"), [])
        state.write_json(self.cfg.watchers_dir / "2.json", watcher_of(self.me, None))
        self.assertEqual([w["plan"] for w in state.live_watchers(self.cfg, "fin")], [None])

    def test_a_watcher_that_would_wake_somebody_else_does_not_count(self):
        path = self.cfg.watchers_dir / "1.json"
        for whose, claude in (("a dead control's", (4194300, "1")), ("a terminal's", (None, None))):
            with self.subTest(whose):
                state.write_json(path, watcher_of(claude, "fin"))
                self.assertEqual(state.live_watchers(self.cfg, "fin"), [])
        state.write_json(path, watcher_of(self.me, "fin"))
        beat = {"session_id": "s", "state": "idle", "pid": self.me[0], "pid_started": self.me[1]}
        state.write_json(self.cfg.beats_dir / "control-fin.json", beat)
        self.assertEqual(len(state.live_watchers(self.cfg, "fin")), 1)
        state.write_json(self.cfg.beats_dir / "control-fin.json", {**beat, "pid": 1, "pid_started": state.start_time(1)})
        self.assertEqual(state.live_watchers(self.cfg, "fin"), [], "a replaced control's")

    def test_a_watcher_ends_when_its_control_died_or_lost_the_plan(self):
        gone = subprocess.Popen(["true"])
        with mock.patch.object(state, "claude_pid", return_value=(gone.pid, state.start_time(gone.pid))):
            gone.wait()
            self.assertEqual(self.factory("watch", "--plan", "fin", "--interval", "0"), (0, ""))
        other = {"session_id": "new", "state": "idle", "pid": 1, "pid_started": state.start_time(1), "cwd": "/b"}
        takeover = lambda _: state.write_json(self.cfg.beats_dir / "control-fin.json", other)
        with mock.patch.object(cli, "time", mock.Mock(wraps=time, sleep=takeover)):
            code, out = self.factory("watch", "--plan", "fin", "--interval", "0")
        self.assertIn("this watcher ends: the control of plan fin is another session (pid 1, in /b)", out)
        self.assertIsNone(state.unread_wake(self.cfg, "fin"), "the other control was not woken")
        code, out = self.factory("watch", "--plan", "fin", "--interval", "0", "--timeout", "0.001")
        self.assertIn("no change in", out, "a session that only looks on may watch")

    def test_only_the_plans_control_marks_its_answers_as_read(self):
        state.write_json(self.cfg.beats_dir / "control-fin.json", {
            "session_id": "new", "state": "idle", "pid": 1, "pid_started": state.start_time(1), "cwd": "/b"})
        state.write_answer(self.cfg, {"id": "a1", "session": "x", "question": "Q?", "plan": "fin"}, "yes")
        for cmd in (["wake"], ["orient", "--mark-seen"], ["inbox", "--mark-seen"], ["inbox", "--mark-seen", "--plan", "fin"]):
            with self.subTest(cmd):
                code, out = self.factory(*cmd)
                self.assertEqual(code, 1)
                self.assertIn("the control of plan fin is another session (pid 1, in /b)", out)
        self.assertEqual(len(state.inbox(self.cfg, plan="fin")), 1)
        self.assertFalse(self.cfg.wakes_dir.exists())
        for cmd in (["wake", "--dry-run"], ["orient"], ["inbox"]):
            self.assertEqual(self.factory(*cmd)[0], 0, "reading is anybody's")
        state.write_json(self.cfg.beats_dir / "control-fin.json", {"session_id": "s", "state": "ended"})
        self.assertEqual(self.factory("wake")[0], 0)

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


class WatchGuardTests(Kit):
    """The Stop hook, run as Claude Code runs it: event on stdin, fake tmux on PATH."""

    def setUp(self):
        super().setUp()
        self.wt = self.worktree("composite", "sprint1")
        self.add_tmux("claude-tst-a", self.wt, env={"FACTORY_ROLE": "worker", "FACTORY_PLAN": "fin"})
        state.mark_control(self.cfg, "sid-ctl", "/control fin")
        self.me = as_claude(self)

    def stop(self, sid="sid-ctl", active=False, **env) -> tuple[str, dict]:
        """`active`: what Claude Code sends as stop_hook_active, in every turn a hook woke; it decides nothing."""
        e = {**os.environ, **self.child_env(), **env}
        r = subprocess.run([sys.executable, str(HOOKS / "factory_watch_guard.py")],
                           input=json.dumps({"hook_event_name": "Stop", "session_id": sid, "stop_hook_active": active}),
                           capture_output=True, text=True, env=e, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout, state.read_json(self.errors) or {}

    def watcher(self, plan):
        state.write_json(self.cfg.watchers_dir / f"w-{plan}.json",
                         watcher_of(self.me, plan))

    def test_blocks_naming_the_sessions_and_the_commands(self):
        out, errors = self.stop()
        block = json.loads(out)
        self.assertEqual(block["decision"], "block")
        self.assertIn("no watcher for plan fin while tst-a runs", block["reason"])
        self.assertIn("python3 -m factory watch --plan fin ;", block["reason"])
        self.assertIn("run_in_background, never with &", block["reason"])
        self.assertIn("python3 -m factory status --plan fin", block["reason"])
        self.assertEqual(errors, {})

    def test_allows_with_a_watcher_for_the_plan_or_an_unfiltered_one(self):
        self.watcher("fin")
        self.assertEqual(self.stop()[0], "")
        (self.cfg.watchers_dir / "w-fin.json").unlink()
        self.watcher(None)
        self.assertEqual(self.stop()[0], "")

    def test_blocks_with_only_another_plans_watcher(self):
        self.watcher("other")
        self.assertIn('"block"', self.stop()[0])

    def test_a_gap_blocks_once_then_is_on_record(self):
        self.assertIn('"block"', self.stop(active=True)[0], "a woken turn is held to it like any other")
        out, errors = self.stop()
        self.assertEqual(out, "", "a session that cannot start one is not looped")
        (entry,) = errors.values()
        self.assertEqual(entry["source"], "factory_watch_guard")
        self.assertIn("control of plan fin ended a turn with no watcher while tst-a ran", entry["message"])
        self.assertTrue(any("factory_watch_guard failed" in p for p in state.check(self.cfg)))

    def test_the_next_gap_blocks_again(self):
        self.stop()
        self.watcher("fin")
        self.assertEqual(self.stop()[0], "")
        (self.cfg.watchers_dir / "w-fin.json").unlink()
        self.assertIn('"block"', self.stop()[0], "the guard saw a watcher in between")
        self.assertEqual(self.stop()[0], "")
        self.factory("watch", "--plan", "fin", "--timeout", "0", "--interval", "0")
        self.assertIn('"block"', self.stop()[0], "a watcher ran and ended between two turns")
        self.assertEqual(self.stop()[0], "")
        with mock.patch.object(cli, "_watch", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.factory("watch", "--plan", "fin")
        self.assertEqual(self.stop()[0], "", "one that crashed closes no gap, or control would start it for ever")
        state.mark_control(self.cfg, "sid-new", "/control fin")
        self.assertIn('"block"', self.stop(sid="sid-new")[0], "another session was told nothing yet")

    def test_a_control_whose_plan_another_holds_is_not_held_to_its_wakes(self):
        other = subprocess.Popen(["sleep", "60"])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        state.write_json(self.cfg.beats_dir / "control-fin.json", {
            "role": "control", "session_id": "sid-newer", "state": "idle", "at": time.time(),
            "pid": other.pid, "pid_started": state.start_time(other.pid)})
        self.woke(2000.0)
        self.assertEqual(self.stop(), ("", {}))
        self.assertIn('"block"', self.stop(sid="sid-newer", FACTORY_ROLE="control", FACTORY_PLAN="fin")[0])

    def test_control_from_the_environment_is_guarded_too(self):
        out, _ = self.stop(sid="other-sid", FACTORY_ROLE="control", FACTORY_PLAN="fin")
        self.assertIn('"block"', out)

    def test_nothing_to_watch_or_not_control_allows(self):
        self.assertEqual(self.stop(sid="an-owner-session")[0], "", "not a control session")
        self.assertEqual(self.stop(sid="w", FACTORY_ROLE="worker", FACTORY_SESSION="tst-a")[0], "", "a worker")
        st = json.loads((self.root / "tmux.json").read_text())
        st["sessions"]["claude-tst-a"]["dead"] = True
        (self.root / "tmux.json").write_text(json.dumps(st))
        self.add_tmux("claude-owner", self.wt, env={})  # the owner's own session: not control's
        self.add_tmux("claude-tst-o", self.wt, env={"FACTORY_ROLE": "worker", "FACTORY_PLAN": "other"})
        self.assertEqual(self.stop()[0], "", "a dead pane, the owner's session, another plan's worker")

    def test_a_worker_without_factory_plan_belongs_to_the_plan_holding_its_status(self):
        self.add_tmux("claude-tst-a", self.wt)  # replaced: FACTORY_ROLE=worker only, as launched before the kit
        (self.control / "status" / "tst-a.md").write_text("session: tst-a\n")
        self.assertIn('"block"', self.stop()[0])

    def blocked(self, **kw) -> str:
        out, _ = self.stop(**kw)
        self.assertNotEqual(out, "", "expected a block")
        return json.loads(out)["reason"]

    def woke(self, at):
        state.stamp_woke(self.cfg, "fin", now=at)

    def woken(self, at):
        state.write_json(self.cfg.wakes_dir / "fin.json", {"at": at, "sessions": {}})

    def test_a_wake_unread_blocks_once_naming_the_wake(self):
        self.watcher("fin")
        self.woken(1000.0)
        self.woke(2000.0)
        reason = self.blocked()
        self.assertIn("control of plan fin was woken at ", reason)
        self.assertIn(", before it: what it was woken for is unread", reason)
        self.assertIn("python3 -m factory wake --plan fin and act on what it prints", reason)
        self.assertNotIn("watch --plan", reason, "a watcher runs: only the wake is named")
        self.assertEqual(state.read_json(self.errors), None)
        out, errors = self.stop()
        self.assertEqual(out, "", "once")
        self.assertEqual([e["message"][:78] for e in errors.values()],
                         ["control of plan fin ended a turn without factory wake after it was woken at " + time.strftime(
                             "%H", time.localtime(2000.0))])
        self.woke(3000.0)
        self.assertIn('"block"', self.stop(active=True)[0], "the next wake, in a turn that a hook woke")
        self.assertEqual(self.stop(active=True)[0], "")

    def test_a_wake_unread_blocks_with_no_wake_ever_and_no_worker_running(self):
        st = json.loads((self.root / "tmux.json").read_text())
        del st["sessions"]["claude-tst-a"]
        (self.root / "tmux.json").write_text(json.dumps(st))
        self.woke(2000.0)
        reason = self.blocked()
        self.assertIn("was woken at ", reason)
        self.assertIn("and no wake has run since", reason)

    def test_a_wake_after_the_woke_stamp_allows(self):
        self.watcher("fin")
        self.woke(2000.0)
        self.woken(2000.5)
        self.assertEqual(self.stop(), ("", {}))

    def test_both_apply_one_block_names_both_commands_in_order(self):
        self.woke(2000.0)
        reason = self.blocked()
        self.assertIn("what it was woken for is unread; and no watcher for plan fin while tst-a runs", reason)
        wake, watch = reason.index("factory wake --plan fin"), reason.index("factory watch --plan fin ;")
        self.assertLess(wake, watch, "the wake first, then the watcher it names")
        self.assertIn("run_in_background, never with &", reason)
        out, errors = self.stop(active=True)
        self.assertEqual(out, "")
        self.assertEqual(len(errors), 2, "each gap recorded")

    def test_fails_open_and_records(self):
        self.cfg_path.write_text("[broken")
        out, errors = self.stop()
        self.assertEqual(out, "")
        self.assertTrue(any(e["source"] == "factory_watch_guard" for e in errors.values()))
        r = subprocess.run([sys.executable, str(HOOKS / "factory_watch_guard.py")], input="not json",
                           capture_output=True, text=True, env={**os.environ, **self.child_env()}, timeout=30)
        self.assertEqual((r.returncode, r.stdout), (0, ""))
