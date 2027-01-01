"""Control hands over: the conversation's size, who says so, every refusal, the handover, and one that fails."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

from factory import config, handover, state
from factory.tests._kit import FAKES, Kit
from factory.tests._support import TOOLS, as_claude, watcher_of

SESSION, RETIRED = "claude-control-fin", "retired-claude-control-fin"


def answer(tokens: int, **more) -> dict:
    return {"type": "assistant", "message": {"id": "m", "usage": {
        "input_tokens": 1, "cache_read_input_tokens": tokens - 11, "cache_creation_input_tokens": 5, "output_tokens": 5}}, **more}


class HandoverKit(Kit):
    extra_toml = Kit.extra_toml + """
        [control]
        handover_tokens = 1000
        """

    def setUp(self):
        super().setUp()
        self.me = as_claude(self)
        self.transcript = self.root / "talk.jsonl"
        self.talk(answer(900))
        self.beat(session_id="old", pid=self.me[0], pid_started=self.me[1])
        (self.control / "STATE.md").touch()

    def talk(self, *entries: dict) -> None:
        with open(self.transcript, "a") as f:
            f.writelines(json.dumps(e) + "\n" for e in entries)

    def beat(self, **kw) -> None:
        path = self.cfg.beats_dir / "control-fin.json"
        state.write_json(path, {**(state.read_json(path) or {}), "session": "control-fin", "role": "control", "plan": "fin",
                                "state": "working", "at": time.time(), "cwd": str(self.root),
                                "transcript": str(self.transcript), **kw})


class WorkerSizeTests(HandoverKit):
    def told(self, **event):
        event = {"hook_event_name": "PostToolUse", "session_id": "w", "transcript_path": str(self.transcript), **event}
        with mock.patch.dict(os.environ, {"FACTORY_ROLE": "worker"}):
            return handover.worker_line(self.cfg, state.Identity("tst-a", "worker"), event)

    def test_a_worker_is_told_in_the_middle_of_its_turn_once_and_again_when_it_grew(self):
        self.assertIsNone(self.told(), "900 of 1000")
        self.talk(answer(1200))
        self.assertIsNone(self.told(agent_id="x"), "a helper's command")
        self.assertIsNone(self.told(hook_event_name="PreToolUse"))
        self.assertIn("a session hands over from 1k on", self.told())
        self.assertIsNone(self.told(), "said already")
        self.talk(answer(1200 + handover.AGAIN))
        self.assertIsNotNone(self.told())
        self.talk(answer(300))
        self.assertIsNone(self.told(), "shortened")
        self.talk(answer(1100))
        self.assertIsNotNone(self.told(), "and grown again")

    def test_a_session_the_kit_did_not_start_is_left_alone(self):
        self.talk(answer(1200))
        with mock.patch.dict(os.environ, {"FACTORY_ROLE": ""}):
            self.assertIsNone(handover.worker_line(self.cfg, state.Identity("tst-a", "worker"), {
                "hook_event_name": "PostToolUse", "session_id": "w", "transcript_path": str(self.transcript)}))


class SizeTests(HandoverKit):
    def test_the_last_answers_usage_counts(self):
        self.talk(answer(1200), {"type": "user", "message": {"content": "x"}})
        self.assertEqual(handover.size(str(self.transcript)), 1200)

    def test_helpers_refusals_and_half_lines_do_not(self):
        self.talk(answer(5000, isSidechain=True), answer(11, isApiErrorMessage=True))
        with open(self.transcript, "a") as f:
            f.write('{"type": "assist')
        self.assertEqual(handover.size(str(self.transcript)), 900)

    def test_unknown_after_compact_and_without_a_transcript(self):
        self.talk({"type": "system", "subtype": "compact_boundary"})
        self.assertIsNone(handover.size(str(self.transcript)))
        self.talk(answer(100))
        self.assertEqual(handover.size(str(self.transcript)), 100)
        self.assertIsNone(handover.size(str(self.root / "none")))
        self.assertIsNone(handover.size(None))

    def test_wake_says_the_size_and_when_to_hand_over(self):
        self.assertIn("your conversation: 0k tokens; you hand over from 1k on", self.factory("wake")[1])
        self.talk(answer(2000))
        out = self.factory("wake")[1]
        self.assertIn("HAND OVER: this conversation holds 2k tokens", out)
        self.assertIn("python3 -m factory handover --plan fin", out)

    def test_the_config_is_checked(self):
        good = self.cfg_path.read_text()
        for bad in ("handover_tokens = 0", 'handover_tokens = "many"', "handover_tokens = true", "tokens = 5"):
            with self.subTest(bad):
                self.cfg_path.write_text(good.replace("handover_tokens = 1000", bad))
                with self.assertRaisesRegex(config.ConfigError, "handover_tokens"):
                    config.load(self.cfg_path)
        self.cfg_path.write_text(good.replace("[control]", "").replace("handover_tokens = 1000", ""))
        cfg = config.load(self.cfg_path)
        self.assertIsNone(cfg.handover_tokens)
        self.assertIsNone(handover.due(cfg, str(self.transcript)))


class StopHookTests(HandoverKit):
    def stop(self) -> str:
        r = subprocess.run([sys.executable, str(TOOLS / "hooks" / "factory_watch_guard.py")],
                           input=json.dumps({"hook_event_name": "Stop", "session_id": "old",
                                             "transcript_path": str(self.transcript)}),
                           capture_output=True, text=True, env={**os.environ, **self.child_env()}, timeout=30)
        self.assertEqual((r.returncode, state.read_json(self.errors)), (0, None), r.stderr)
        return r.stdout

    def setUp(self):
        super().setUp()
        state.mark_control(self.cfg, "old", "/control fin")

    def test_it_blocks_once_at_the_size_and_again_when_it_grew(self):
        self.assertEqual(self.stop(), "", "below the size")
        self.talk(answer(1000))
        reason = json.loads(self.stop())["reason"]
        self.assertIn("this conversation holds 1k tokens", reason)
        self.assertIn("factory handover --plan fin", reason)
        self.assertEqual(self.stop(), "", "once")
        self.talk(answer(1000 + handover.AGAIN - 1))
        self.assertEqual(self.stop(), "")
        self.talk(answer(1000 + handover.AGAIN))
        self.assertIn("this conversation holds 51k tokens", self.stop())

    def test_an_unread_wake_and_the_size_are_said_together(self):
        self.talk(answer(1000))
        state.stamp_woke(self.cfg, "fin")
        reason = json.loads(self.stop())["reason"]
        self.assertIn("what it was woken for is unread", reason)
        self.assertIn("Also: this conversation holds 1k tokens", reason)

    def test_a_control_that_lost_the_plan_is_told_nothing(self):
        self.talk(answer(1000))
        other = subprocess.Popen(["sleep", "30"])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        self.beat(session_id="new", pid=other.pid, pid_started=state.start_time(other.pid))
        self.assertEqual(self.stop(), "")


class HandoverTests(HandoverKit):
    def setUp(self):
        super().setUp()
        self.takes_over = True
        p = mock.patch.object(handover.time, "sleep", self.slept)
        p.start()
        self.addCleanup(p.stop)

    def slept(self, _):
        """While the handover waits, the new session types /control."""
        if self.takes_over and SESSION in self.tmux_state():
            self.beat(session_id="new", pid=1, pid_started="1")

    def hand(self, *argv: str) -> tuple[int, str]:
        return self.factory("handover", "--plan", "fin", *(argv or ("--note", "the till is slow on Mondays")))

    def test_a_fresh_control_takes_over(self):
        code, out = self.hand("--note", "the till is slow on Mondays", "--note", "asked tst-a to wait")
        self.assertEqual(code, 0, out)
        s = self.tmux_state()[SESSION]
        self.assertEqual(s["env"], {"FACTORY_ROLE": "control", "FACTORY_PLAN": "fin", "FACTORY_CONFIG": str(self.cfg.path)})
        self.assertEqual(s["cmd"], [str(FAKES / "claude"), "--model", "m", "--remote-control", "control-fin", "/control fin"])
        self.assertEqual((s["path"], s["options"]), (str(self.root), {"remain-on-exit": "on"}))
        note = (self.control / "HANDOVER.md").read_text()
        self.assertIn("- the till is slow on Mondays\n- asked tst-a to wait\n", note)
        self.assertIn("Control handed over to a fresh session, tmux claude-control-fin",
                      (self.control / "DECISIONS.md").read_text().splitlines()[-1])
        self.assertIn("tmux attach -t claude-control-fin", out)
        self.assertIn("HANDOVER.md (what the control before you left, ", self.factory("orient")[1])

    def test_a_dry_run_changes_nothing(self):
        before = self.snapshot_files()
        code, out = self.hand("--note", "n", "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("--remote-control control-fin '/control fin'", out)
        self.assertNotIn("HANDED OVER", out)
        self.assertEqual((self.snapshot_files(), self.changing_calls()), (before, []))

    def assert_refused(self, words: str, *argv: str):
        before = self.snapshot_files()
        code, out = self.hand(*argv)
        self.assertEqual(code, 1, out)
        self.assertIn(words, out)
        self.assertIn("REFUSED", out)
        self.assertEqual((self.snapshot_files(), self.changing_calls()), (before, []))

    def test_each_check_refuses_with_nothing_changed(self):
        self.assert_refused("no --note", "--note", " ")
        with mock.patch.dict(os.environ, {"FACTORY_ROLE": "worker"}):
            self.assert_refused("a worker session may not hand over a plan")
        with mock.patch.object(state, "background_shells", return_value=([("make test", 1.0)], [])):
            self.assert_refused("still runs, and nobody would hear of its end: make test")
        soon = time.time() + 60
        os.utime(self.control / "DECISIONS.md", (soon, soon))
        self.assert_refused("STATE.md is older than the last ruling")
        os.utime(self.control / "DECISIONS.md", (1, 1))
        state.write_json(self.cfg.wakes_dir / "fin.json", {"at": soon})
        self.assert_refused("STATE.md is older than the last wake")
        (self.cfg.wakes_dir / "fin.json").unlink()
        self.beat(pid=1, pid_started="1")
        self.assert_refused("this session is not the control of fin")

    def test_twice_within_an_hour_needs_a_reason(self):
        state.write_json(self.cfg.state_dir / "handovers" / "fin.json", {"at": time.time() - 600})
        self.assert_refused("less than an hour ago")
        code, out = self.hand("--note", "n", "--override", "two long reports")
        self.assertEqual(code, 0, out)
        self.assertIn("less than an hour after the last: two long reports", (self.control / "DECISIONS.md").read_text())

    def test_its_watcher_and_this_command_are_no_reason_to_wait(self):
        state.write_json(self.cfg.watchers_dir / "w.json", watcher_of(self.me, "fin"))
        with mock.patch.object(state, "background_shells", return_value=([], [("factory watch", 1.0)])) as look:
            code, out = self.hand()
        self.assertEqual(code, 0, out)
        self.assertIn(os.getpid(), look.call_args.args[2])

    def test_a_control_in_tmux_is_renamed_and_the_one_before_it_stopped(self):
        self.add_tmux(SESSION, self.root, env={"FACTORY_ROLE": "control"}, created=5)
        self.add_tmux(RETIRED, self.root, env={"FACTORY_ROLE": "control"}, created=4)
        code, out = self.hand()
        self.assertEqual(code, 0, out)
        sessions = self.tmux_state()
        self.assertEqual(sessions[RETIRED]["created"], 5)
        self.assertGreater(sessions[SESSION]["created"], 5)

    def test_one_that_went_on_after_its_successor_died_does_not_stop_itself(self):
        self.add_tmux(SESSION, self.root, env={"FACTORY_ROLE": "control"}, created=5)
        self.add_tmux(RETIRED, self.root, env={"FACTORY_ROLE": "control"}, created=4)
        with mock.patch.object(handover, "_pane_pid", return_value=self.me[0]):
            code, out = self.hand()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.tmux_state()[RETIRED]["created"], 4)
        self.assertGreater(self.tmux_state()[SESSION]["created"], 5)

    def test_when_nobody_takes_over_the_old_one_stays_control(self):
        self.takes_over = False
        before = (self.control / "DECISIONS.md").read_text()
        code, out = self.hand()
        self.assertEqual(code, 1, out)
        self.assertIn("YOU ARE STILL THE CONTROL of fin", out)
        self.assertNotIn("HANDED OVER", out)
        self.assertNotIn(SESSION, self.tmux_state())
        self.assertEqual((self.control / "DECISIONS.md").read_text(), before)
        self.assertFalse((self.cfg.state_dir / "handovers" / "fin.json").exists())
        self.takes_over = True
        self.assertEqual(self.hand()[0], 0, "the same command again")
