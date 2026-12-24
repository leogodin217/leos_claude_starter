"""Every plan's control listens for answers (design docs/sprints/center/k4-listener.md): the hook run as Claude Code runs
it, by a stand-in for its process; who holds a plan; whether control listens, and why not; what the watcher leaves alone."""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import queue
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest import mock

from factory import installed, listening, records, state
from factory.tests._kit import Kit
from factory.tests._support import as_claude, watcher_of

HOOKS = Path(__file__).resolve().parents[2] / "hooks"

FAKE_CLAUDE = """\
# Stands in for Claude Code's process: runs the hooks named on each stdin line as its children, tells how each ended.
import json, subprocess, sys, threading
def run(hook, event):
    p = subprocess.Popen(["sh", "-c", f"exec {sys.executable} {hook}"], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    out, err = p.communicate(json.dumps(event))
    print(json.dumps({"hook": hook.rsplit("/", 1)[1], "code": p.returncode, "out": out, "err": err}), flush=True)
for line in sys.stdin:
    d = json.loads(line)
    for hook in d["hooks"]:
        threading.Thread(target=run, args=(hook, d["event"]), daemon=True).start()
"""


class Claude:
    """One stand-in process, with one conversation at a time."""

    def __init__(self, test: "ProcessTests", sid: str, **env: str):
        path = test.root / "claude"  # its command line has to end in "claude"
        path.write_text(FAKE_CLAUDE)
        self.sid, self.ended = sid, queue.Queue()
        self.p = subprocess.Popen([sys.executable, str(path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                  env=test.env(**env))
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        test.addCleanup(self.close)

    def _read(self) -> None:
        for line in self.p.stdout:
            self.ended.put(json.loads(line))

    def event(self, name: str, *hooks: str, **fields) -> None:
        event = {"hook_event_name": name, "session_id": self.sid, **fields}
        self.p.stdin.write(json.dumps({"hooks": [str(HOOKS / f"factory_{h}.py") for h in hooks], "event": event}) + "\n")
        self.p.stdin.flush()

    def happens(self, name: str, **fields) -> None:
        """An event as the settings block wires it: the heartbeat and, on its three events, the listener beside it."""
        listens = name in ("SessionStart", "UserPromptSubmit", "Stop")
        self.event(name, "heartbeat", *(["listener"] if listens else []), **fields)

    def listener_ends(self, within: float = 20) -> dict:
        until = time.monotonic() + within
        while True:
            r = self.ended.get(timeout=max(0.01, until - time.monotonic()))
            if r["hook"] == "factory_listener.py":
                return r

    def close(self) -> None:
        self.p.kill()
        self.p.wait()
        with contextlib.suppress(OSError, ValueError):
            self.p.stdin.close()
        self.reader.join(10)  # its hooks hold the pipe until they see that it is gone
        self.p.stdout.close()


class Answers(Kit):
    def answer(self, id_: str = "a1", words: str = "Yes, burn the barn", plan: str = "fin") -> dict:
        return state.write_answer(self.cfg, {"id": id_, "session": "control-fin", "question": "Q?", "plan": plan}, words)

    def view(self) -> dict:
        return listening.view(self.cfg, "fin")

    def until(self, what, within: float = 15):
        end = time.monotonic() + within
        while time.monotonic() < end:
            if got := what():
                return got
            time.sleep(0.05)
        self.fail(f"not within {within} s; now {self.view()}")


class ProcessTests(Answers):
    """Real processes: what the system does with locks, signals and dead parents."""

    def start_control(self, sid: str = "s1", **env) -> Claude:
        c = Claude(self, sid, **env)
        c.happens("UserPromptSubmit", prompt="/control fin")
        return c

    def listener_pid(self) -> int:
        (rec,) = self.cfg.listeners_dir.glob("*.json")
        return state.read_json(rec)["pid"]

    def test_an_answer_wakes_control_with_a_bell_and_without_its_words(self):
        c = self.start_control()
        self.until(lambda: self.view()["listening"])
        v = self.view()
        self.assertAlmostEqual(v["since"], time.time(), delta=15)
        self.assertEqual((v["reason"], v["unread"]), (None, 0))
        c.happens("Stop")
        self.assertEqual(c.listener_ends()["code"], 0, "the second start finds the first one listening and ends")
        self.assertEqual(self.view()["since"], v["since"], "and the first goes on")
        self.answer("a1")
        r = c.listener_ends(within=5)
        self.assertEqual(r["code"], 2, r)
        self.assertRegex(r["err"], r"^The factory kit's listener, not an error: 1 answer waits in the inbox of plan fin\. "
                                   r"Run now: cd \S+ && python3 -m factory wake --plan fin\n$")
        self.assertNotIn("barn", r["err"])
        self.assertEqual(len(state.inbox(self.cfg, plan="fin")), 1, "nothing is marked as read")
        self.assertIsNotNone(state.unread_wake(self.cfg, "fin"), "the watch guard holds control to it")

    def test_one_wake_for_all_and_an_answer_between_a_wake_and_the_next_listener_is_not_lost(self):
        self.answer("a1")
        self.answer("a2")
        self.assertGreaterEqual(listening.LEAST_S, 2, "K1: under 2 s Claude Code stopped waking after nine")
        born = time.monotonic()
        c = self.start_control()
        r = c.listener_ends()
        self.assertGreaterEqual(time.monotonic() - born, listening.LEAST_S, "no quick wakes: Claude Code stops those")
        self.assertIn("2 answers wait", r["err"])
        self.assertEqual(self.view()["reason"], "busy", "no process listens, and the next is on its way")
        self.answer("a3")  # nobody listens now
        c.happens("UserPromptSubmit", prompt="<task-notification>")
        self.assertIn("3 answers wait", c.listener_ends()["err"])
        c.happens("Stop")
        self.until(lambda: self.view()["listening"])
        time.sleep(listening.LEAST_S + 1)
        self.assertTrue(self.view()["listening"], "the same answers ring once")
        self.assertEqual(self.view()["unread"], 3)
        self.assertIsNotNone(self.view()["called_at"])

    def test_clear_ends_it_however_the_session_became_control(self):
        for how, env in (("typed", {}), ("by its environment", {"FACTORY_ROLE": "control", "FACTORY_PLAN": "fin"})):
            with self.subTest(how):
                c = self.start_control(f"s-{how[:5]}", **env)
                self.until(lambda: self.view()["listening"])
                c.happens("SessionEnd", reason="clear")
                c.sid += "-after"
                c.happens("SessionStart", source="clear")
                self.assertEqual([c.listener_ends()["code"], c.listener_ends()["code"]], [0, 0])
                self.answer()
                c.happens("UserPromptSubmit", prompt="hello")
                self.assertEqual(c.listener_ends(within=4)["code"], 0, "an ordinary session now: no wait")
                v = self.view()
                self.assertEqual((v["listening"], v["reason"], v["unread"]), (False, "cleared", 1))
                self.assertIn("type “/control fin”", v["text"])
                c.happens("UserPromptSubmit", prompt="/control fin")
                self.assertEqual(c.listener_ends()["code"], 2, "control again, and told")
                state.inbox(self.cfg, mark_seen=True)
                c.close()

    def test_of_two_controls_only_the_newer_is_woken(self):
        old = self.start_control("s-old")
        self.until(lambda: self.view()["listening"])
        new = self.start_control("s-new")
        # Taken over before its first look saw that it held the plan, it waits out the time it gives the heartbeat (BEAT_S).
        self.assertEqual(old.listener_ends(within=listening.BEAT_S + 10)["code"], 0, "the older one's listener ends")
        old.happens("UserPromptSubmit", prompt="are you there?")
        self.answer()
        self.assertEqual(new.listener_ends()["code"], 2)
        self.assertEqual(old.listener_ends()["code"], 0, "a prompt in the older one takes nothing back")
        beat = state.control_beat(self.cfg, "fin")
        self.assertEqual((beat["session_id"], beat["previous"]["session_id"]), ("s-new", "s-old"))
        new.happens("SessionEnd", reason="prompt_input_exit")
        self.until(lambda: self.view()["reason"] == "closed")
        old.happens("UserPromptSubmit", prompt="go on")
        self.assertEqual(old.listener_ends()["code"], 2, "the newer one is closed: the older is woken for what is unread")

    def test_no_dead_or_stopped_process_is_shown_as_listening(self):
        c = self.start_control()
        self.until(lambda: self.view()["listening"])
        os.kill(c.p.pid, signal.SIGSTOP)
        self.until(lambda: self.view()["reason"] == "suspended")
        os.kill(c.p.pid, signal.SIGCONT)
        self.until(lambda: self.view()["listening"])
        os.kill(self.listener_pid(), signal.SIGSTOP)
        self.until(lambda: not self.view()["listening"], within=2)
        os.kill(self.listener_pid(), signal.SIGKILL)
        self.until(lambda: not self.view()["listening"], within=2)
        self.assertEqual(self.view()["reason"], "busy", "its turn is under way: the turn's end starts the next")
        c.happens("Stop")
        self.until(lambda: self.view()["listening"])
        orphan = self.listener_pid()
        os.kill(c.p.pid, signal.SIGKILL)  # and not waited for: a zombie counts as dead too
        self.until(lambda: self.view()["reason"] == "gone", within=2)
        self.until(lambda: state.pid_alive(orphan, None) is False, within=5)

    def test_a_worker_and_the_owners_own_session_have_no_listener(self):
        for env in ({}, {"FACTORY_ROLE": "worker", "FACTORY_SESSION": "tst-a", "FACTORY_PLAN": "fin"}):
            c = Claude(self, f"s{len(env)}", **env)
            c.happens("UserPromptSubmit", prompt="hello")
            self.assertEqual(c.listener_ends(within=4)["code"], 0)
        self.assertFalse(self.cfg.listeners_dir.exists())

    def test_an_error_ends_it_and_is_on_record(self):
        c = Claude(self, "s1")
        self.cfg_path.write_text("[broken")
        c.event("Stop", "listener")
        self.assertEqual(c.listener_ends()["code"], 0)
        self.assertEqual([e["source"] for e in state.read_json(self.errors).values()], ["factory_listener"])


class TextTests(Kit):
    def test_a_page_can_show_each_text_as_it_is(self):
        """What the owner types stands in quotation marks; a text is no markdown, and a page need not turn it into something."""
        here = {"pid": os.getpid(), "pid_started": state.start_time(os.getpid()), "at": time.time()}
        for reason, beat, typed in (("no_control", None, "“/control fin”"), ("cleared", {"state": "ended", "end_reason": "clear"}, "“/control fin”"),
                                    ("closed", {"state": "ended"}, "“/control fin”"), ("gone", {**here, "pid_started": "1", "state": "idle"}, "“/control fin”"),
                                    ("suspended", {**here, "state": "idle"}, "“fg”"), ("no_listener", {**here, "state": "idle", "at": 1.0}, "type anything")):
            with self.subTest(reason=reason), mock.patch.object(state, "pid_stopped", return_value=reason == "suspended"):
                if beat:
                    state.write_json(self.cfg.beats_dir / "control-fin.json", beat)
                v = listening.view(self.cfg, "fin")
                self.assertEqual(v["reason"], reason)
                self.assertIn(typed, v["text"])
                self.assertNotIn("`", v["text"])


class ListenTests(Answers):
    """The same loop in this process, its pauses cut short."""

    def setUp(self):
        super().setUp()
        self.me = as_claude(self)
        for name, value in (("LEAST_S", 0.0), ("LOOK_S", 0.01), ("LOCK_S", 0.05), ("BEAT_S", 0.3), ("GAP_LOOK_S", 0.0)):
            p = mock.patch.object(listening, name, value)
            p.start()
            self.addCleanup(p.stop)
        state.mark_control(self.cfg, "s1", "/control fin")

    def beat(self, **fields) -> None:
        state.write_json(self.cfg.beats_dir / "control-fin.json", {
            "session": "control-fin", "role": "control", "plan": "fin", "session_id": "s1", "pid": self.me[0],
            "pid_started": self.me[1], "state": "idle", "at": time.time() - 100, **fields})

    def listen(self) -> str | None:
        return listening.listen(self.cfg, {"hook_event_name": "Stop", "session_id": "s1"})

    def listen_a_moment(self) -> str | None:
        """What it says before control ends, a fifth of a second from now."""
        t = threading.Timer(0.2, lambda: self.beat(state="ended"))
        t.start()
        line = self.listen()
        t.join()
        return line

    def test_it_gives_the_heartbeat_hook_time_to_say_who_holds_the_plan(self):
        self.answer()
        threading.Timer(0.1, self.beat).start()
        self.assertIn("1 answer waits", self.listen())

    def test_it_ends_when_the_plan_is_held_elsewhere_or_control_ended(self):
        self.answer()
        for fields in ({"pid": 1, "pid_started": state.start_time(1)}, {"state": "ended"}):
            self.beat(**fields)
            self.assertIsNone(self.listen())
        self.assertIsNone(self.view()["called_at"], "nothing was announced")

    def test_an_answer_given_again_before_it_was_read_rings_again(self):
        self.beat()
        self.answer(words="Yes")
        self.assertIsNotNone(self.listen())
        self.answer(words="No, wait")
        self.assertIn("1 answer waits", self.listen())

    def test_another_plans_answer_does_not_ring(self):
        self.beat()
        self.answer("o1", plan="oth")
        self.assertIsNone(self.listen_a_moment())

    def test_what_the_watcher_reported_does_not_ring_again(self):
        self.beat()
        listening.note_rung(self.cfg, [self.answer()], *self.me, time.time())
        self.assertIsNone(self.listen_a_moment())

    def test_a_worker_nobody_watches_rings_once_per_gap(self):
        self.beat()
        self.add_tmux("claude-tst-a", self.worktree("composite", "sprint1"),
                      env={"FACTORY_ROLE": "worker", "FACTORY_PLAN": "fin"})
        with mock.patch.object(records, "workers_of", wraps=records.workers_of) as looks:
            line = self.listen()
        self.assertEqual(looks.call_count, 2, "one look alone may fall between a watcher and the next")
        self.assertIn("no watcher runs for plan fin while tst-a runs. Run now: cd ", line)
        self.assertIsNotNone(state.unread_wake(self.cfg, "fin"))
        self.assertIsNone(self.listen_a_moment(), "the same gap")
        self.beat()
        watcher = self.cfg.watchers_dir / "w.json"
        state.write_json(watcher, watcher_of(self.me, "fin"))
        self.assertIsNone(self.listen_a_moment(), "watched")
        watcher.unlink()
        self.beat(state="working")
        self.assertIsNone(self.listen_a_moment(), "control is at work: the guard sees to it when the turn ends")
        self.beat()
        self.assertIn("no watcher runs", self.listen(), "a new gap")
        workers = self.tmux_state()
        (self.root / "tmux.json").unlink()
        self.assertIsNone(self.listen_a_moment(), "the worker ended")
        self.beat()
        self.add_tmux("claude-tst-b", Path(workers["claude-tst-a"]["path"]),
                      env={"FACTORY_ROLE": "worker", "FACTORY_PLAN": "fin"})
        self.assertIn("while tst-b runs", self.listen(), "the next worker is a new gap")
        self.beat()
        state.write_json(self.cfg.nudges_dir / "fin.json", {"session_id": "s1", "gap": 1.0})
        self.assertIsNone(self.listen_a_moment(), "the guard said it already")

    def test_the_files_of_dead_processes_go(self):
        self.beat()
        self.answer()
        dead = self.cfg.listeners_dir / "fin-4194300-1.lock"
        dead.parent.mkdir()
        dead.touch()
        (self.cfg.listeners_dir / "notes.txt").touch()  # not the kit's: no reason to fail
        written_now = self.cfg.listeners_dir / f".fin-{self.me[0]}-{self.me[1]}.json.x7"
        written_now.touch()
        self.listen()
        self.assertFalse(dead.exists())
        self.assertTrue(written_now.exists(), "a live process's file on its way")
        self.assertEqual([p.suffix for p in sorted(self.cfg.listeners_dir.glob("fin-*"))], [".lock", ".rung"])

    def test_a_tmux_that_does_not_answer_does_not_end_it(self):
        self.beat()
        threading.Timer(0.1, self.answer).start()
        with mock.patch.object(records, "workers_of", side_effect=subprocess.TimeoutExpired("tmux", 10)):
            self.assertIn("1 answer waits", self.listen())
        self.assertIn("cannot look for workers", next(iter(state.read_json(self.errors))))

    def test_every_reason_for_not_listening(self):
        self.assertEqual(self.view()["reason"], "no_control")
        now = time.time()
        for fields, reason, since in (
                ({"state": "ended", "end_reason": "clear", "at": 7.0}, "cleared", 7.0),
                ({"state": "ended", "end_reason": "other", "at": 7.0}, "closed", 7.0),
                ({"pid": 4194300}, "gone", None),
                ({"pid_started": "1"}, "gone", None),
                ({"state": "working", "at": now - 5}, "busy", None),
                ({"state": "idle", "at": now - 5}, "busy", None),
                ({"state": "needs-input", "at": now - 60}, "busy", None),
                ({"state": "needs-input", "at": now - 5000}, "stuck", now - 5000),
                ({"state": "working", "at": now - 5000}, "stuck", now - 5000),
                ({"state": "in-tool", "at": now - 5000, "tool_started": now - 5000}, "stuck", now - 5000),
                ({"state": "idle", "at": now - 60}, "no_listener", None)):
            with self.subTest(fields):
                self.beat(**fields)
                v = self.view()
                self.assertEqual((v["listening"], v["reason"], v["since"]), (False, reason, since))
                self.assertIn(reason, listening.REASONS)
                self.assertTrue(v["text"])
        self.beat()
        listening.note_rung(self.cfg, [self.answer()], *self.me, now)
        self.assertEqual(self.view()["reason"], "busy", "just woken: the next listener is on its way")

    def test_the_text_for_a_stuck_control_names_the_step_and_never_its_command(self):
        now = time.time()
        for fields, text in (
                ({"state": "in-tool", "tool": "Bash: curl -H 'token: s3cret'", "tool_started": now - 5000}, "in one step (Bash) for 83 min"),
                ({"state": "in-tool", "tool": "Agent", "tool_started": now - 5000}, "in one step (Agent) for 83 min"),
                ({"state": "working"}, "in a turn, without a sign for 83 min")):
            with self.subTest(text):
                self.beat(at=now - (100 if "tool" in fields else 5000), **fields)  # a helper of the step gave a sign since
                self.assertEqual(self.view()["text"], f"control is {text}, and nothing reaches it until that ends: "
                                                      "look at its terminal")
                self.assertNotIn("s3cret", self.factory("listening", "--json")[1])

    def test_a_start_waits_for_the_lock_of_a_listener_that_is_about_to_end(self):
        self.beat()
        self.answer()
        path = self.cfg.listeners_dir / f"fin-{self.me[0]}-{self.me[1]}.lock"
        path.parent.mkdir()
        with mock.patch.object(listening, "LOCK_S", 5.0):
            with open(path, "a") as held:
                fcntl.flock(held, fcntl.LOCK_EX)
                threading.Timer(0.3, fcntl.flock, [held, fcntl.LOCK_UN]).start()
                self.assertIsNotNone(self.listen())

    def test_nothing_is_noted_as_announced_before_there_is_a_line_to_announce_it(self):
        self.beat()
        self.answer()
        with mock.patch.object(listening, "_line", side_effect=ImportError):
            with self.assertRaises(ImportError):
                self.listen()
        self.assertIsNotNone(self.listen())

    def test_the_command_a_pages_host_calls_and_what_control_reads(self):
        self.beat()
        self.answer()
        code, out = self.factory("listening", "--json")
        self.assertEqual(code, 0)
        (v,) = json.loads(out)
        self.assertEqual(set(v), {"plan", "listening", "since", "reason", "text", "unread", "called_at", "stopped"})
        self.assertEqual((v["plan"], v["listening"], v["reason"], v["unread"]), ("fin", False, "no_listener", 1))
        self.assertEqual(self.factory("listening", "--plan", "nope")[0], 2)
        for cmd in (["listening"], ["status"], ["orient"], ["wake", "--dry-run"]):
            with self.subTest(cmd):
                self.assertRegex(self.factory(*cmd)[1], r"NOT LISTENING: control is open but .*; 1 answer not read yet")
        snap = json.loads(self.factory("status", "--json", "--no-screens")[1])
        self.assertEqual(snap["controlled"][0]["listening"], v)

    def test_the_watcher_leaves_an_answer_to_the_listener(self):
        a = self.answer()
        self.assertTrue(listening.left_to_watcher(self.cfg, a), "no control was ever seen")
        self.beat()
        self.assertTrue(listening.left_to_watcher(self.cfg, a), "nobody listens")
        rec = self.cfg.listeners_dir / f"fin-{self.me[0]}-{self.me[1]}.json"
        state.write_json(rec, {"pid": self.me[0], "pid_started": self.me[1], "since": 1.0})
        self.assertFalse(listening.left_to_watcher(self.cfg, a), "somebody does")
        rec.unlink()
        listening.note_rung(self.cfg, [a], *self.me, time.time())
        self.assertFalse(listening.left_to_watcher(self.cfg, a), "control was told already")
        self.beat(pid=4194300)
        self.assertTrue(listening.left_to_watcher(self.cfg, a), "that control is gone")


class HolderTests(Answers):
    """The control heartbeat names the session that holds the plan."""

    def setUp(self):
        super().setUp()
        self.me = as_claude(self)

    def record(self, sid: str, name: str = "PostToolUse", takes_over=False, ident="control-fin", **fields) -> None:
        state.record_beat(self.cfg, state.Identity(ident, "control"),
                          {"hook_event_name": name, "session_id": sid, **fields}, takes_over=takes_over)

    def test_a_clear_whose_end_was_never_told_ends_control_all_the_same(self):
        self.record("s1", takes_over=True)
        state.start_conversation(self.cfg, {"hook_event_name": "SessionStart", "session_id": "s1", "source": "compact"})
        self.assertNotEqual(self.view()["reason"], "cleared", "the same conversation goes on")
        state.start_conversation(self.cfg, {"hook_event_name": "SessionStart", "session_id": "s2", "source": "clear"})
        self.assertEqual(self.view()["reason"], "cleared")

    def test_an_event_of_the_older_control_under_way_does_not_undo_a_takeover(self):
        old = subprocess.Popen(["sleep", "60"])
        self.addCleanup(old.wait)
        self.addCleanup(old.kill)
        older = (old.pid, state.start_time(old.pid))
        real, writing = state.write_json, threading.Event()

        def slow(path, data):
            if data.get("session_id") == "s-old" and data.get("event") == "PreToolUse":
                writing.set()
                time.sleep(0.3)  # it has read the beat, and writes only now
            real(path, data)
        with mock.patch.object(state, "claude_pid", return_value=older):
            self.record("s-old", takes_over=True)
        by_thread = threading.local()
        with mock.patch.object(state, "claude_pid", lambda start=None: getattr(by_thread, "pid", self.me)), \
                mock.patch.object(state, "write_json", slow):
            def older_event():
                by_thread.pid = older
                self.record("s-old", "PreToolUse")
            t = threading.Thread(target=older_event)
            t.start()
            writing.wait(5)
            self.record("s-new", "UserPromptSubmit", takes_over=True)
            t.join()
        beat = state.control_beat(self.cfg, "fin")
        self.assertEqual((beat["session_id"], beat["previous"]["session_id"]), ("s-new", "s-old"))

    def test_the_end_of_the_old_conversation_told_late_does_not_end_the_new_one(self):
        self.record("s1", takes_over=True)
        self.record("s2", "UserPromptSubmit", takes_over=True)
        self.record("s1", "SessionEnd", reason="clear")
        beat = state.control_beat(self.cfg, "fin")
        self.assertEqual((beat["session_id"], beat["state"]), ("s2", "working"))
        self.assertNotIn("previous", beat, "the same process is no older control")

    def test_a_session_that_takes_another_plan_leaves_the_first(self):
        self.record("s1", takes_over=True)
        self.record("s1", "UserPromptSubmit", takes_over=True, ident="control-oth")
        self.assertEqual(state.control_beat(self.cfg, "oth")["state"], "working")
        v = self.view()
        self.assertEqual(v["reason"], "closed")
        self.assertIn("control left the plan (its session is control-oth now)", v["text"])

    def test_an_older_control_that_holds_the_plan_again_is_not_told_to_close_itself(self):
        me = {"pid": self.me[0], "pid_started": self.me[1], "session_id": "s1", "cwd": "/eco"}
        state.write_json(self.cfg.beats_dir / "control-fin.json", {**me, "role": "control", "state": "idle", "previous": me})
        self.assertNotIn("older control", self.factory("orient")[1])


class GuideTests(Kit):
    def test_the_guide_names_every_key_and_reason(self):
        guide = (HOOKS.parents[1] / "docs" / "factory.md").read_text()
        section = guide.split("## Listening for answers\n")[1].split("\n## ")[0]
        (example,) = json.loads(re.search(r"```json\n(.*?)```", section, re.S).group(1))
        self.assertEqual(set(example), set(listening.view(self.cfg, "fin")))
        table = section.split("| `reason` | Means")[1]
        self.assertEqual(set(re.findall(r"^\| `(\w+)` \|", table, re.M)), set(listening.REASONS))

    def test_the_settings_block_in_the_guide_installs_it_so_that_it_lives(self):
        found = {event: h for event, groups in installed.block()["hooks"].items() for g in groups for h in g["hooks"]
                 if "factory_listener.py" in h["command"]}
        self.assertEqual(set(found), {"SessionStart", "UserPromptSubmit", "Stop"})
        for h in found.values():
            self.assertTrue(h["asyncRewake"])
            self.assertEqual(h["timeout"], 2_000_000, "the default stops it after ten minutes, silently")
            self.assertTrue(h["command"].startswith("exec "), "no shell between Claude Code and the listener")
