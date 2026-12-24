"""Tests for the factory kit. Run from tools/: python3 -m unittest discover -s factory/tests -t ."""

from __future__ import annotations

import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(TOOLS))

from factory import config, plans, state  # noqa: E402
from factory.tests._support import own_environment, own_settings  # noqa: E402

GUARD_TOML = r"""
[[guard.rules]]
pattern = '\bpkill\b[^|;&]*\s(?:-\w*f\w*|--full)\b|\bkillall\b'
message = "kill by PID"

[[guard.rules]]
pattern = '\bgit(?:\s+(?:-C\s+\S+|-c\s+\S+|--[\w-]+(?:=\S+)?))*\s+(?:push\b|tag\b(?![^|;&]*\s(?:-l|--list|-n\d*|-v|--verify|--contains|--no-contains|--points-at|--merged|--no-merged)\b)\s+[^\s|;&])|\bgh\s+pr\s+(?:create|merge)\b|\bgh\s+api\b[^|;&]*/merges?\b'
message = "control pushes"
roles = ["worker"]

[[guard.rules]]
check = "rm"
message = "literal rm"
"""


class Tmp(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "status").mkdir()
        (self.root / "plans").mkdir()
        self.cfg_path = self.root / "factory.toml"
        self.cfg_path.write_text(textwrap.dedent("""
            [project]
            name = "t"
            [paths]
            state_dir = "state"
            status_dirs = ["status"]
            decisions = ["DECISIONS.md"]
            [plans]
            dir = "plans"
            [sessions]
            control = ["ctl"]
            [liveness]
            stale_minutes = 10
            tool_budget_minutes = 30
            """) + GUARD_TOML)
        self.cfg = config.load(self.cfg_path)
        # Hook failures go to a temp file, never the machine's real error record.
        self.errors = self.root / "errors.json"
        p0 = mock.patch.object(state, "ERRORS", self.errors)
        p0.start(); self.addCleanup(p0.stop)
        pq = mock.patch.object(state, "QUIET", self.root / "quiet")
        pq.start(); self.addCleanup(pq.stop)
        own_environment(self, FACTORY_ERRORS=str(self.errors), FACTORY_SETTINGS=str(own_settings(self, self.root)))
        # No real tmux in tests.
        p1 = mock.patch.object(state, "_tmux_sessions", return_value=set())
        p2 = mock.patch.object(state, "_screen_tail", return_value="")
        p1.start(); p2.start()
        self.addCleanup(p1.stop); self.addCleanup(p2.stop)

    def tearDown(self):
        self._tmp.cleanup()


class ConfigTests(Tmp):
    def test_relative_paths_resolve_against_the_config_file(self):
        self.assertEqual(self.cfg.state_dir, (self.root / "state").resolve())
        self.assertEqual(self.cfg.status_dirs, [(self.root / "status").resolve()])
        self.assertEqual(len(self.cfg.guard), 3)
        self.assertEqual(self.cfg.guard[1].roles, ["worker"])

    def test_single_status_dir_still_accepted(self):
        p = self.root / "one.toml"
        p.write_text('[paths]\nstatus_dir = "status"\ndecisions = "D.md"\n')
        c = config.load(p)
        self.assertEqual(len(c.status_dirs), 1)
        self.assertEqual(len(c.decisions), 1)

    def test_missing_registry_is_a_config_error(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch.object(config, "MACHINE_REGISTRY", self.root / "nope.json"):
            with self.assertRaises(config.ConfigError):
                config.load()

    def test_machine_registry_names_the_project(self):
        reg = self.root / "factory.json"
        reg.write_text(json.dumps({"default": "t", "projects": {"t": str(self.cfg_path)}}))
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(config, "MACHINE_REGISTRY", reg):
            self.assertEqual(config.load().name, "t")


class StatusParseTests(unittest.TestCase):
    def test_several_fields_on_one_line_and_continuations(self):
        s = state.parse_status(textwrap.dedent("""\
            session: dv2-impl   task: /implement-sprint defects-visible-2   updated: 2026-12-12 09:20
            phase: P2 (corrupt runs) — source step
            doing: implementer running
              then the author step
            waiting on: agent (P2 source implementer)
            ask: none
            """))
        self.assertEqual(s["session"], "dv2-impl")
        self.assertEqual(s["task"], "/implement-sprint defects-visible-2")
        self.assertEqual(s["updated"], "2026-12-12 09:20")
        self.assertEqual(s["doing"], "implementer running then the author step")
        self.assertEqual(s["waiting on"], "agent (P2 source implementer)")
        self.assertEqual(s["ask"], "none")


class CurrentTests(unittest.TestCase):
    def test_a_dead_session_out_of_tmux_is_history_after_two_days(self):
        now, day = 1_000_000_000.0, 86400
        dead = lambda age, tmux=False: state.Session("x", beat={"at": now - age * day}, in_tmux=tmux, liveness="dead")
        self.assertTrue(state.is_current(dead(1), now), "dead within two days: shown, in red")
        self.assertFalse(state.is_current(dead(4), now), "dead four days: finished, listed by --all")
        self.assertTrue(state.is_current(dead(4, tmux=True), now), "its tmux session still there: shown")
        stale = state.Session("y", beat={"at": now - 4 * day}, liveness="stale")
        self.assertTrue(state.is_current(stale, now), "a process still there but silent stays an alarm")


class BeatTests(Tmp):
    def ev(self, name, **kw):
        return {"hook_event_name": name, "session_id": "sid", "cwd": "/w", "transcript_path": "/t", **kw}

    def test_events_drive_the_state(self):
        ident = state.Identity("w1", "worker")
        with mock.patch.object(state, "claude_pid", return_value=(os.getpid(), None)):
            b = state.record_beat(self.cfg, ident, self.ev("PreToolUse", tool_name="Bash",
                                  tool_input={"command": "make test\nsecond line"}), now=1000)
            self.assertEqual(b["state"], "in-tool")
            self.assertEqual(b["tool"], "Bash: make test")
            b = state.record_beat(self.cfg, ident, self.ev("PostToolUse", tool_name="Bash"), now=1100)
            self.assertEqual((b["state"], b["tool"]), ("working", None))
            b = state.record_beat(self.cfg, ident, self.ev("Notification", message="needs permission"), now=1200)
            self.assertEqual((b["state"], b["message"]), ("needs-input", "needs permission"))
            b = state.record_beat(self.cfg, ident, self.ev("Stop"), now=1300)
            self.assertEqual(b["state"], "idle")
            # an internal agent stopping after the turn does not wake the session
            b = state.record_beat(self.cfg, ident, self.ev("SubagentStop"), now=1300)
            self.assertEqual(b["state"], "idle")
            b = state.record_beat(self.cfg, ident, self.ev("Notification",
                                  message="Claude is waiting for your input"), now=1300)
            self.assertEqual(b["state"], "idle")
            b = state.record_beat(self.cfg, ident, self.ev("Notification", notification_type="idle_prompt",
                                  message="anything"), now=1300)
            self.assertEqual(b["state"], "idle")
            b = state.record_beat(self.cfg, ident, self.ev("Notification", notification_type="permission_prompt",
                                  message="Claude needs your permission to use Bash"), now=1300)
            self.assertEqual(b["state"], "needs-input")
            b = state.record_beat(self.cfg, ident, self.ev("Stop"), now=1300)
        on_disk = json.loads((self.cfg.beats_dir / "w1.json").read_text())
        self.assertEqual(on_disk["at"], 1300)

    def test_the_turns_start_stays_until_its_end_is_told(self):
        ident = state.Identity("w1", "worker")

        def after(name, now, **kw):
            b = state.record_beat(self.cfg, ident, self.ev(name, **kw), now=now)
            return b.get("turn_started", "unknown"), b["state"]
        with mock.patch.object(state, "claude_pid", return_value=(os.getpid(), None)):
            self.assertEqual(after("PreToolUse", 90), ("unknown", "in-tool"), "the hooks came in the middle of a turn")
            self.assertEqual(after("PostToolUse", 95), ("unknown", "working"))
            self.assertEqual(after("Stop", 100), (None, "idle"))
            self.assertEqual(after("UserPromptSubmit", 200, prompt_id="p1"), (200, "working"))
            self.assertEqual(after("PreToolUse", 210), (200, "in-tool"))
            self.assertEqual(after("PostToolUse", 220), (200, "working"), "between two commands")
            self.assertEqual(after("SessionStart", 230, source="compact"), (200, "working"), "the same turn goes on")
            self.assertEqual(after("UserPromptSubmit", 240, prompt_id="p1"), (200, "working"),
                             "a prompt into the turn under way")
            self.assertEqual(after("Stop", 300), (None, "idle"))
            self.assertEqual(after("PreToolUse", 310), (310, "in-tool"), "a hook refused the end: it works on")
            self.assertEqual(after("StopFailure", 320, error="server_error"), (None, "idle"))
            self.assertEqual(after("UserPromptSubmit", 400, prompt_id="p2"), (400, "working"), "the next turn is a new one")
            after("PreToolUse", 410)
            self.assertEqual(after("PostToolUseFailure", 415), (400, "working"), "a command that failed: it works on")
            self.assertEqual(after("Interrupt", 420, source="user"), (None, "idle"))
            after("UserPromptSubmit", 430, prompt_id="p2b")
            self.assertEqual(after("UserPromptSubmit", 19000, prompt_id="p3"), (19000, "working"),
                             "a turn whose end was never told")
            self.assertEqual(after("UserPromptSubmit", 19100), (19100, "working"), "a Claude Code that gives no id")
            self.assertEqual(after("SessionEnd", 500, reason="exit"), (None, "ended"))
            self.assertEqual(after("SessionStart", 600, source="resume"), (None, "idle"))
            after("UserPromptSubmit", 610)
            self.assertEqual(after("PostToolUse", 700, session_id="another"), ("unknown", "working"))

    def test_status_json_gives_the_turns_start(self):
        me = {"pid": os.getpid(), "pid_started": state.start_time(os.getpid()), "at": time.time(), "state": "working"}
        state.write_json(self.cfg.beats_dir / "w1.json", {**me, "turn_started": 1.0})
        state.write_json(self.cfg.beats_dir / "w2.json", me)
        given = {s.name: state.session_dict(s)["beat"]["turn_started"] for s in state.sessions(self.cfg)}
        self.assertEqual(given, {"w1": 1.0, "w2": None})

    def test_a_session_resumed_in_a_new_process_takes_its_pid(self):
        ident = state.Identity("w1", "worker")
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        with mock.patch.object(state, "claude_pid", return_value=(gone.pid, "1")):
            state.record_beat(self.cfg, ident, self.ev("Stop"), now=1000)
        me = (os.getpid(), state._stat(os.getpid())[20])
        with mock.patch.object(state, "claude_pid", return_value=me):
            b = state.record_beat(self.cfg, ident, self.ev("SessionStart", source="resume"), now=1100)
        self.assertEqual((b["session_id"], b["pid"], b["pid_started"]), ("sid", *me), "same session id, new process")
        self.assertNotEqual(self.classify(b, 1100), "dead")
        with mock.patch.object(state, "claude_pid", return_value=(None, None)):
            b = state.record_beat(self.cfg, ident, self.ev("Stop"), now=1200)
        self.assertEqual((b["pid"], b["pid_started"]), me, "no Claude process found: the one known is kept")

    def classify(self, beat, now, in_tmux=True, screen=""):
        return state.liveness(self.cfg, beat, in_tmux, screen, now)[0]

    def test_liveness(self):
        me = os.getpid()
        base = {"pid": me, "pid_started": None, "at": 1000}
        self.assertEqual(self.classify(None, 1000), "no heartbeat")
        self.assertEqual(self.classify(None, 1000, in_tmux=False), "not running")
        self.assertEqual(self.classify({**base, "state": "working"}, 1000 + 5 * 60), "working")
        self.assertEqual(self.classify({**base, "state": "working"}, 1000 + 11 * 60), "stale")
        self.assertEqual(self.classify({**base, "state": "idle"}, 1000 + 99 * 60), "idle")
        tool = {**base, "state": "in-tool", "tool": "Bash: make test", "tool_started": 1000}
        self.assertEqual(self.classify(tool, 1000 + 20 * 60), "in tool")
        self.assertEqual(self.classify(tool, 1000 + 31 * 60), "long tool")
        self.assertEqual(self.classify({**base, "state": "needs-input"}, 1000), "needs input")
        self.assertEqual(self.classify({**base, "state": "ended"}, 1000), "ended")

    BOX = "─" * 80 + "\n❯ Once fixed, send a message\n" + "─" * 80 + "\n  ⏵⏵ auto mode on (shift+tab to cycle)\n"

    def test_claude_codes_own_login_message_blocks_at_once(self):
        base = {"pid": os.getpid(), "pid_started": None, "at": 1000}
        # as Claude Code 2.1.358 draws them, tried with a refused token and without any
        for said in ("∷ Please run /login · API Error: 401 OAuth token has\n  expired\n\n",
                     "  ⎿  Not logged in · Please run /login\n\n" + " " * 52 + "Not logged in · run /login\n",
                     "∷ Login reached its time limit · Please run /login\n"):
            screen = "❯ write the words Please run /login\n\n" + said + self.BOX
            with self.subTest(said):
                self.assertEqual(self.classify({**base, "state": "working", "turn_started": 990}, 1001, screen=screen), "blocked")
                self.assertEqual(self.classify({**base, "state": "idle", "turn_started": 990}, 1090, screen=screen), "blocked",
                                 "a minute later Claude Code tells that it waits for input")
                self.assertEqual(self.classify({**base, "state": "working"}, 1001, screen=screen), "blocked",
                                 "a heartbeat from before turns were recorded")
                self.assertEqual(self.classify({**base, "state": "ended"}, 1001, screen=screen), "ended")
                self.assertEqual(self.classify({**base, "state": "idle", "turn_started": None}, 1090, screen=screen), "idle",
                                 "its turn ended as it should: the words are its own")
        fixed = "∷ Please run /login · API Error: 401\n\n❯ /login\n  ⎿  Login successful\n\n"
        self.assertEqual(self.classify({**base, "state": "idle", "turn_started": 990}, 1090, screen=fixed + self.BOX), "idle")
        asks = "∷ Please run /login · API Error: 401\n\n" + self.BOX
        self.assertEqual(self.classify({**base, "state": "needs-input", "turn_started": 990}, 1001, screen=asks), "needs input")
        self.cfg.screen_patterns = ["usage limit", "Please run /login"]
        self.assertEqual(state.liveness(self.cfg, {**base, "state": "working"}, True, "❯ what is the usage limit?\n" + asks, 1001),
                         ("blocked", "screen shows 'Please run /login'"), "whichever of the words are said")

    def test_a_session_that_only_reads_or_writes_the_words_is_not_blocked(self):
        base = {"pid": os.getpid(), "pid_started": None, "at": 1000, "turn_started": 990}
        spinner = "✻ Moonwalking… (46s · ↓ 3.5k tokens)\n\n"
        for screen in ("❯ look for Please run /login\n\n" + spinner,
                       "● Bash(cat screen.txt)\n  ⎿  Please run /login\n\n" + spinner,
                       "● Bash(cat screen.txt)\n  ⎿  a\n     ∷ Please run /login · API Error: 401\n\n" + spinner,
                       "● Please run /login is what it looks for.\n\n" + spinner,
                       "● The pattern was\n  Please run /login, anywhere.\n\n",
                       "● Please run /login is what\n  ⎿  Interrupted · What should Claude do instead?\n\n"):
            with self.subTest(screen):
                working = {**base, "state": "working"}
                self.assertEqual(self.classify(working, 1001, screen=screen + self.BOX), "working")
                self.assertEqual(self.classify({**base, "state": "in-tool", "tool_started": 1000}, 1001,
                                               screen=screen + self.BOX), "in tool")
                self.assertEqual(state.liveness(self.cfg, working, True, screen + self.BOX, 1000 + 11 * 60),
                                 ("blocked", "screen shows 'Please run /login'; no event for 11 min"))
        self.assertEqual(self.classify(None, 1000, screen="Please run /login"), "blocked", "nothing says that it lives")

    def test_dead_process(self):
        p = subprocess.Popen([sys.executable, "-c", "pass"]); p.wait()
        beat = {"pid": p.pid, "pid_started": None, "at": 1000, "state": "working"}
        self.assertEqual(self.classify(beat, 1001), "dead")

    def test_reused_pid_counts_as_dead(self):
        beat = {"pid": os.getpid(), "pid_started": "1", "at": 1000, "state": "working"}
        self.assertEqual(self.classify(beat, 1001), "dead")

    def test_identify_from_env_and_cache(self):
        with mock.patch.dict(os.environ, {"FACTORY_SESSION": "ctl"}, clear=False):
            self.assertEqual(state.identify(self.cfg, "s1"), state.Identity("ctl", "control"))
        # cached: env no longer needed
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(state.identify(self.cfg, "s1"), state.Identity("ctl", "control"))
            self.assertIsNone(state.identify(self.cfg, "s2"))
            self.assertEqual((self.cfg.ids_dir / "s2").read_text().strip(), "-")

    def test_identify_from_tmux_prefix(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch.object(state, "_tmux_session_name", return_value="claude-w9"):
            self.assertEqual(state.identify(self.cfg, None), state.Identity("w9", "worker"))
        with mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch.object(state, "_tmux_session_name", return_value="other"):
            self.assertIsNone(state.identify(self.cfg, None))


class BackgroundTests(Tmp):
    def test_background_shell_keeps_an_idle_session_busy(self):
        beat = {"pid": os.getpid(), "pid_started": None, "at": 1000, "state": "idle"}
        live = lambda **kw: state.liveness(self.cfg, beat, True, "", 1000 + 20 * 60, **kw)
        self.assertEqual(live()[0], "idle")
        state_, detail = live(shells=[("make check", 1000)])
        self.assertEqual(state_, "background")
        self.assertIn("make check for 20 min", detail)
        self.assertEqual(state.liveness(self.cfg, beat, True, "", 1000 + 31 * 60,
                                        shells=[("make check", 1000)])[0], "long tool")

    def test_status_says_busy_when_no_process_shows_it(self):
        beat = {"pid": os.getpid(), "pid_started": None, "at": 1000, "state": "idle"}
        now = 1000 + 5 * 60
        busy = lambda waiting, mtime=now - 60: state.liveness(
            self.cfg, beat, True, "", now, [], {"waiting on": waiting}, mtime)[0]
        self.assertEqual(busy("agent (P2 author implementer)"), "background")
        self.assertEqual(busy("make check on P1"), "background")
        self.assertEqual(busy("control"), "idle")
        self.assertEqual(busy("nothing (control pushes and merges)"), "idle")
        self.assertEqual(busy("agent", mtime=now - 31 * 60), "idle")  # a stale status is not believed

    def test_background_shells_reads_the_process_tree(self):
        children = {10: [11, 12], 11: [13], 12: []}
        cmd = {11: "/bin/bash -c source /home/u/.claude/shell-snapshots/s.sh && eval make check",
               12: "node mcp-server.js", 13: "make check"}
        with mock.patch.object(state, "_cmdline", side_effect=lambda p: cmd[p]), \
             mock.patch.object(state, "_started_epoch", return_value=500.0):
            self.assertEqual(state.background_shells(10, children), ([("make check", 500.0)], []))
            self.assertEqual(state.background_shells(99, children), ([], []))

    def test_a_watcher_never_runs_too_long_and_hides_no_command_that_does(self):
        def left_running(command, hours):
            """A Bash call this process, standing in for Claude, started `hours` ago; the pid of the command in it."""
            shell = subprocess.Popen(["bash", "-c", f": shell-snapshots; {command} & echo $!; wait"],
                                     stdout=subprocess.PIPE, text=True, start_new_session=True)
            self.addCleanup(shell.stdout.close)
            self.addCleanup(shell.wait)
            self.addCleanup(os.killpg, shell.pid, signal.SIGKILL)
            began[shell.pid] = time.time() - hours * 3600
            return int(shell.stdout.readline())

        def session(**beat):
            state.write_json(self.cfg.beats_dir / "control-fin.json", {
                "role": "control", "plan": "fin", "state": "idle", "at": time.time(), "pid": os.getpid(),
                "pid_started": state.start_time(os.getpid()), **beat})
            (s,) = state.sessions(self.cfg)
            return s.liveness, s.watching, s.detail
        began = {}
        p = mock.patch.object(state, "_started_epoch", began.get)
        p.start()
        self.addCleanup(p.stop)
        watcher = left_running("sleep 61", hours=5)
        self.assertEqual(session()[:2], ("long tool", False), "not registered: a command like any other")
        state.write_json(self.cfg.watchers_dir / "w.json",
                         {"pid": watcher, "pid_started": state.start_time(watcher), "plan": "fin"})
        self.assertEqual(session(), ("background", True, "its watcher for 300 min"))
        self.assertEqual(state.sessions(self.cfg)[0].background, ("sleep 61", began[max(began)]), "a page may still look")
        self.assertEqual(session(state="working")[:2], ("working", False), "in a turn, between two commands")
        self.assertEqual(session(state="working", at=time.time() - 3600)[0], "stale", "its silence is not hidden")
        left_running("sleep 62", hours=0.1)
        self.assertEqual(session(), ("background", False, "sleep 62 for 6 min"), "the younger one is what it waits for")
        left_running("sleep 63", hours=2)
        self.assertEqual(session(), ("long tool", False, "background sleep 63 for 120 min (+1 more)"))
        beside = left_running("sleep 64 & sleep 65", hours=3)  # $! is the second one, and it is the watcher here
        state.write_json(self.cfg.watchers_dir / "x.json",
                         {"pid": beside, "pid_started": state.start_time(beside), "plan": "fin"})
        self.assertEqual(session(), ("long tool", False, "background sleep 64 for 180 min (+2 more)"),
                         "in one Bash call with a watcher")

    def test_real_child_shell_is_seen(self):
        # this process stands in for Claude: a child bash whose cmdline names a shell snapshot
        # a compound command, so bash stays as the parent instead of exec-ing sleep
        child = subprocess.Popen(["bash", "-c", "source /dev/null # shell-snapshots\nsleep 30; true"])
        self.addCleanup(lambda: (child.kill(), child.wait()))
        time.sleep(0.2)
        shells, _ = state.background_shells(os.getpid(), state._children_map())
        self.assertEqual(len(shells), 1)
        self.assertEqual(shells[0][0], "sleep 30")
        self.assertLess(abs(shells[0][1] - time.time()), 30)


class CheckTests(Tmp):
    def test_check_reports_missing_paths_and_a_broken_config(self):
        self.assertEqual(state.check(self.cfg), ["decisions file missing: " + str((self.root / "DECISIONS.md").resolve())])
        self.cfg_path.write_text(self.cfg_path.read_text() + "\n[broken\n")
        self.assertTrue(any("config does not load" in p for p in state.check(self.cfg)))

    def test_old_errors_drop_out(self):
        state.record_error("factory_guard", "boom", now=time.time() - 2 * 86400)
        self.assertEqual(state.recent_errors(), [])
        state.record_error("factory_guard", "boom")
        self.assertEqual(state.recent_errors()[0]["count"], 2)


class AskTests(Tmp):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(state, "_tmux_sessions", return_value={"a", "b"})
        p.start(); self.addCleanup(p.stop)

    def write_status(self, name, ask):
        (self.root / "status" / f"{name}.md").write_text(f"session: {name}\nphase: x\nask: {ask}\n")

    def test_asks_answers_and_inbox(self):
        self.write_status("a", "none (items in the report)")
        self.write_status("b", "D8: refuse or warn? recommend refuse")
        sess = state.sessions(self.cfg, screens=False)
        asks = state.open_asks(self.cfg, sess)
        self.assertEqual([a["session"] for a in asks], ["b"])
        self.assertFalse(asks[0]["answered"])

        state.write_answer(self.cfg, asks[0], "refuse", now=time.time())
        state.write_answer(self.cfg, asks[0], "refuse, and file a finding")  # replaces, not doubles
        self.assertEqual(len(state.answers(self.cfg)), 1)
        self.assertTrue(state.open_asks(self.cfg, sess)[0]["answered"])

        box = state.inbox(self.cfg, mark_seen=True)
        self.assertEqual([a["answer"] for a in box], ["refuse, and file a finding"])
        self.assertEqual(state.inbox(self.cfg), [])
        self.assertTrue(any(d["source"] == "answer" for d in state.decisions(self.cfg)))

    def test_finished_sessions_raise_no_asks(self):
        self.write_status("gone", "still asking?")  # not in tmux, no heartbeat
        self.write_status("b", "live question")
        asks = state.open_asks(self.cfg, state.sessions(self.cfg, screens=False))
        self.assertEqual([a["session"] for a in asks], ["b"])
        # a session whose heartbeat says it ended raises none either
        state.write_json(self.cfg.beats_dir / "b.json", {"state": "ended", "at": time.time()})
        self.assertEqual(state.open_asks(self.cfg, state.sessions(self.cfg, screens=False)), [])

    def test_seen_answer_closes_a_structured_ask(self):
        ask = {"id": "q1", "session": "w", "question": "Q?"}
        state.write_json(self.cfg.asks_dir / "q1.json", ask)
        state.write_answer(self.cfg, ask, "yes")
        self.assertTrue(state.open_asks(self.cfg, [])[0]["answered"])
        state.inbox(self.cfg, mark_seen=True)
        self.assertEqual(state.open_asks(self.cfg, []), [])

    def test_structured_ask_is_idempotent(self):
        from factory import cli
        args = ["--config", str(self.cfg_path), "ask", "--session", "w", "--question", "Q?",
                "--option", "a", "--option", "b", "--recommendation", "a", "--impact", "small"]
        with mock.patch("sys.stdout", io.StringIO()):
            cli.main(args); cli.main(args)
        asks = state.open_asks(self.cfg, [])
        self.assertEqual(len(asks), 1)
        self.assertEqual([o["label"] for o in asks[0]["options"]], ["a", "b"])

    def test_decisions_newest_first_from_several_files(self):
        (self.root / "DECISIONS.md").write_text(
            "# Decisions\n- 2026-12-01 10:00 first\n  continued\n- 2026-12-03 09:00 third\n")
        ds = state.decisions(self.cfg)
        self.assertEqual([d["text"] for d in ds], ["third", "first continued"])


class PlanTests(Tmp):
    def test_sections_and_items(self):
        p = self.root / "plans" / "p.md"
        p.write_text(textwrap.dedent("""\
            ---
            type: plan
            status: active
            updated: 2026-12-12
            repos:
              - composite
              - forge
            ---
            # A plan

            ## 1. First DONE
            - [ ] stale box
            ## 2. Second
            - [x] a
            - [ ] b
              - [x] nested counts too
            ## Items
            | id | unit | depends-on | tier | status |
            |---|---|---|---|---|
            | a | composite | - | small | done |
            | b | forge | a | mechanism | todo |
            | c | forge | a, b | small | todo |

            ## Log
            - 2026-12-12: active → active (S5 sprint 1 landed)
            - 2026-12-11: created
            """))
        plan = plans.parse(p, p.read_text())
        self.assertEqual(plan.repos, ["composite", "forge"])
        self.assertEqual([(s.key, s.done, s.ticked, s.total) for s in plan.sections],
                         [("1", True, 0, 1), ("2", False, 2, 3)])
        self.assertEqual({i.id: i.ready for i in plan.items}, {"a": False, "b": True, "c": False})
        self.assertAlmostEqual(plan.fraction, 1 / 3)  # items win over sections
        self.assertEqual(plan.log, [{"at": "2026-12-12", "text": "S5 sprint 1 landed"},
                                    {"at": "2026-12-11", "text": "created"}])
        notes = plans.read_notes(self.root / "plans")
        self.assertEqual([x.slug for x in plans.of_status(notes, ["active"])], ["p"])
        self.assertEqual(plans.of_status(notes, ["complete"]), [])

    def test_plan_with_nothing_to_measure(self):
        p = self.root / "plans" / "q.md"
        p.write_text("---\nstatus: active\n---\n# Q\n\n## Goal\ntext\n")
        self.assertIsNone(plans.parse(p, p.read_text()).fraction)


class GuardTests(Tmp):
    def setUp(self):
        super().setUp()
        sys.path.insert(0, str(TOOLS / "hooks"))
        import factory_guard
        self.check = factory_guard.check
        self.worker = state.Identity("w", "worker")
        self.control = state.Identity("ctl", "control")

    def test_blocks(self):
        for cmd in ['pkill -f "pytest --cov"', "pkill -9 -f make", "pkill --full make", "killall python",
                    "rm -rf $(cat list.txt)", "rm -rf `cat list.txt`"]:
            self.assertIsNotNone(self.check(self.cfg, self.control, cmd), cmd)
        for cmd in ["git push origin main", "git -C /repo push", "git --no-pager push origin x",
                    "gh pr merge 12", "gh pr create --fill", "git tag v1", "git tag -a v1 -m msg",
                    "git tag -s v1", "git tag -d v1", "gh api repos/o/r/pulls/5/merge -X PUT",
                    "gh api -X POST repos/o/r/merges -f base=main"]:
            self.assertIsNotNone(self.check(self.cfg, self.worker, cmd), cmd)
            self.assertIsNone(self.check(self.cfg, self.control, cmd), cmd)

    def test_allows(self):
        for cmd in ["kill 1234", "pkill -u me sleep", "git tag -l", "git tag --list 'v*'", "git tag",
                    "git tag -n", "git tag --contains HEAD", "git -C /repo status", "git log --oneline",
                    "git merge main", "gh api repos/o/r/pulls/5", "git tag; echo done",
                    "git log --oneline", "rm -rf /tmp/x", 'D=/tmp/x && rm -rf "${D:?}"', "gh pr view 12",
                    "echo pushing; git status"]:
            self.assertIsNone(self.check(self.cfg, self.worker, cmd), cmd)

    def test_hook_end_to_end(self):
        hook = TOOLS / "hooks" / "factory_guard.py"
        env = {**os.environ, "FACTORY_CONFIG": str(self.cfg_path), "FACTORY_SESSION": "w"}
        env.pop("TMUX", None)
        ev = {"session_id": "x1", "tool_name": "Bash", "tool_input": {"command": "git push"}}
        out = subprocess.run([sys.executable, str(hook)], input=json.dumps(ev), env=env,
                             capture_output=True, text=True, timeout=20)
        self.assertEqual(out.returncode, 0)
        self.assertEqual(json.loads(out.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")
        ev["tool_input"]["command"] = "git status"
        out = subprocess.run([sys.executable, str(hook)], input=json.dumps(ev), env=env,
                             capture_output=True, text=True, timeout=20)
        self.assertEqual((out.returncode, out.stdout), (0, ""))

    def test_guard_fails_open_without_config_but_leaves_a_trace(self):
        hook = TOOLS / "hooks" / "factory_guard.py"
        env = {**os.environ, "FACTORY_CONFIG": str(self.root / "missing.toml"), "FACTORY_SESSION": "w"}
        ev = {"session_id": "x", "tool_name": "Bash", "tool_input": {"command": "pkill -f x"}}
        for _ in range(2):
            out = subprocess.run([sys.executable, str(hook)], input=json.dumps(ev), env=env,
                                 capture_output=True, text=True, timeout=20)
            self.assertEqual((out.returncode, out.stdout), (0, ""))
        errs = state.recent_errors()
        self.assertEqual(len(errs), 1)  # the same failure twice is one entry
        self.assertEqual((errs[0]["source"], errs[0]["count"]), ("factory_guard", 2))
        self.assertIn("missing.toml", errs[0]["message"])

    def test_invalid_pattern_is_recorded_and_checked(self):
        self.cfg.guard.append(config.GuardRule(pattern="(", message="broken", roles=[]))
        self.assertIsNone(self.check(self.cfg, self.worker, "anything"))
        self.assertTrue(any("invalid" in e["message"] for e in state.recent_errors()))
        self.assertTrue(any("not a valid pattern" in p for p in state.check(self.cfg)))

    def test_heartbeat_hook_is_silent_and_writes(self):
        hook = TOOLS / "hooks" / "factory_heartbeat.py"
        env = {**os.environ, "FACTORY_CONFIG": str(self.cfg_path), "FACTORY_SESSION": "hb"}
        ev = {"hook_event_name": "PreToolUse", "session_id": "h1", "tool_name": "Bash",
              "tool_input": {"command": "sleep 1"}}
        out = subprocess.run([sys.executable, str(hook)], input=json.dumps(ev), env=env,
                             capture_output=True, text=True, timeout=20)
        self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))
        beat = json.loads((self.cfg.beats_dir / "hb.json").read_text())
        self.assertEqual((beat["state"], beat["tool"]), ("in-tool", "Bash: sleep 1"))
        # a session that is not a factory session writes nothing
        env.pop("FACTORY_SESSION"); env.pop("TMUX", None)
        ev["session_id"] = "other"
        subprocess.run([sys.executable, str(hook)], input=json.dumps(ev), env=env, text=True, timeout=20)
        self.assertEqual(sorted(p.name for p in self.cfg.beats_dir.iterdir()), ["hb.json"])


class ServerTests(Tmp):
    def setUp(self):
        super().setUp()
        from factory.server import make_handler
        from http.server import ThreadingHTTPServer
        (self.root / "status" / "b.md").write_text("session: b\nask: which way?\n")
        p = mock.patch.object(state, "_tmux_sessions", return_value={"b"})
        p.start(); self.addCleanup(p.stop)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.cfg))
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def tearDown(self):
        self.httpd.shutdown(); self.httpd.server_close()
        super().tearDown()

    def post(self, body, origin=None):
        req = urllib.request.Request(self.base + "/api/answer", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", **({"Origin": origin} if origin else {})})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    def test_page_state_and_answer(self):
        with urllib.request.urlopen(self.base + "/", timeout=10) as r:
            page = r.read()
        self.assertIn(b"Decisions needed", page)
        self.assertIn(b"renderNightly(s.nightly)", page)
        with urllib.request.urlopen(self.base + "/api/state", timeout=10) as r:
            snap = json.loads(r.read())
        self.assertIsNone(snap["nightly"])  # no [nightly] section: the card stays hidden
        ask = snap["asks"][0]
        self.assertEqual(self.post({"id": ask["id"], "answer": "left"}, origin="http://evil.example"), 403)
        self.assertEqual(self.post({"id": "nope", "answer": "x"}), 404)
        self.assertEqual(self.post({"id": ask["id"], "answer": "  "}), 400)
        self.assertEqual(self.post({"id": ask["id"], "answer": "left"}, origin=self.base), 200)
        self.assertEqual([a["answer"] for a in state.inbox(self.cfg)], ["left"])


if __name__ == "__main__":
    unittest.main()
