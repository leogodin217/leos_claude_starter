"""A turn that failed or was interrupted does not read as working. The events and the transcript lines are those of Claude
Code 2.1.358, taken from sessions made to fail that way."""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone

from factory import installed, listening, state, turns
from factory.tests._kit import Kit
from factory.tests._support import Project, as_claude

T0 = datetime(2026, 12, 24, 12, 0).timestamp()
SESSION_LIMIT = "You've hit your 5-hour limit · resets 4:48am (America/New_York)"
SET = "Usage limit reached · set to continue automatically at 4:48am"
AGAIN = "Usage limit reached again · set to continue automatically at 4:48am"
CANCELLED = "Automatic continue cancelled · /rate-limit-options to wait again"
CHOSEN = "<local-command-stdout>Claude Code will continue automatically at 4:51am. Keep this session open.</local-command-stdout>"


class Turns(Project):
    ident = state.Identity("w1", "worker")

    def setUp(self):
        super().setUp()
        as_claude(self)
        self.transcript = self.root / "t.jsonl"

    def told(self, name: str, at: float = T0, **fields) -> dict:
        return state.record_beat(self.cfg, self.ident, {"hook_event_name": name, "session_id": "sid", "prompt_id": "p1",
                                                        "transcript_path": str(self.transcript), **fields}, now=at)

    def failed(self, error: str, said: str = "", at: float = T0) -> dict:
        self.told("UserPromptSubmit", at - 60)
        return self.told("StopFailure", at, error=error, last_assistant_message=said)

    def writes(self, *entries: dict | str, at: float = T0, resets: float | None = None) -> None:
        """Transcript lines: a dict as it is; the limit's error message; any other text as Claude Code's notice."""
        with open(self.transcript, "a") as f:
            for x in entries:
                stamp = {"timestamp": datetime.fromtimestamp(at, timezone.utc).isoformat().replace("+00:00", "Z")}
                if x == SESSION_LIMIT:
                    x = {"type": "assistant", "isApiErrorMessage": True, "quotaLimits": {"resetsAt": resets},
                         "message": {"content": [{"type": "text", "text": x}]}}
                elif x == CHOSEN:
                    x = {"type": "user", "message": {"content": x}}
                elif isinstance(x, str):
                    x = {"type": "system", "subtype": "informational", "content": x}
                f.write(json.dumps({**stamp, **x}) + "\n")

    def live(self, beat: dict, at: float = T0 + 60, **more) -> tuple[str, str]:
        return state.liveness(self.cfg, beat, True, "", at, **more)


class FailedTurnTests(Turns):
    def test_every_failure_is_blocked_at_once_and_says_what_somebody_has_to_do(self):
        for error, said, words in (
                ("authentication_failed", "Not logged in · Please run /login", "not logged in there; type /login in its terminal"),
                ("oauth_org_not_allowed", "Claude Code can't use your Claude subscription", "a payment is due"),
                ("account_on_hold", "Your account is on hold", "on hold"),
                ("billing_error", "Credit balance is too low", "no credit left; add credit"),
                ("model_not_found", "There's an issue with the selected model", "choose another with /model"),
                ("cloud_credential_error", "", "renew that login"),
                ("invalid_request", "Prompt is too long", "conversation has grown too long; type /compact"),
                ("invalid_request", "API Error: 400 bad thing", "refused its request; look at its terminal (API Error: 400 bad thing)"),
                ("max_output_tokens", "API Error: Claude's response exceeded", "in smaller steps"),
                ("server_error", "API Error: 529 Overloaded.", "did not answer, after several tries; tell it to go on"),
                ("rate_limit", "API Error: Server is temporarily limiting requests (not your usage limit)", "fewer requests"),
                ("rate_limit", "API Error: Request rejected (429)", "fewer requests"),
                ("unknown", "API Error: 400 messages: x", "reported an error; look at its terminal (API Error: 400 messages: x)"),
                ("a_new_kind", "", "reported an error; look at its terminal")):
            with self.subTest(error=error, said=said):
                beat = self.failed(error, said)
                self.assertEqual((beat["state"], beat["tool"], beat["turn_started"]), ("idle", None, None))
                live, detail = self.live(beat)
                self.assertEqual(live, "blocked")
                self.assertIn(words, detail)
                v = turns.view(beat, T0)
                self.assertEqual((v["how"], v["goes_on"], v["resets"], v["at"]), ("failed", False, None, T0))
                self.assertNotIn("API Error", v["what"] + v["next"], "a page gets our words only")

    def test_the_failure_stays_until_the_session_works_again(self):
        beat = self.failed("server_error")
        beat = self.told("Notification", T0 + 60, notification_type="idle_prompt", message="Claude is waiting for your input")
        self.assertEqual(self.live(beat)[0], "blocked", "the notice a minute later")
        self.assertEqual(self.live(beat, shells=[("make check", T0)])[0], "blocked", "whatever still runs")
        self.assertEqual(self.live(beat, status={"waiting on": "tests"}, status_mtime=T0)[0], "blocked")
        self.assertEqual(self.live(beat, T0 + 9 * 3600)[0], "blocked", "and hours later")
        for name, more in (("UserPromptSubmit", {"prompt_id": "p2"}), ("Stop", {}), ("PreToolUse", {"prompt_id": None}),
                           ("SessionStart", {"source": "resume"}), ("SessionEnd", {})):
            with self.subTest(name):
                self.failed("server_error")
                beat = self.told(name, T0 + 90, **more)
                self.assertIsNone(turns.view(beat, T0 + 90))
                self.assertNotEqual(self.live(beat, T0 + 91)[0], "blocked")
        self.failed("server_error")
        self.assertIsNotNone(self.told("SessionStart", source="compact")["cut_short"], "a shorter conversation is no new turn")
        self.assertIsNone(self.told("PostToolUse", session_id="other")["cut_short"], "another conversation")

    def test_a_login_made_in_the_session_ends_the_alarm_and_asks_nothing(self):
        self.failed("authentication_failed")
        beat = self.told("Notification", notification_type="auth_success", message="Login successful")
        self.assertEqual(self.live(beat)[0], "idle")
        self.failed("server_error")
        beat = self.told("Notification", notification_type="auth_success", message="Login successful")
        self.assertEqual(self.live(beat)[0], "blocked", "that was not what it lacked")

    def test_a_conversation_made_shorter_ends_the_alarm_that_it_is_too_long(self):
        self.failed("invalid_request", "Prompt is too long")
        self.assertEqual(self.live(self.told("SessionStart", source="compact"))[0], "idle")

    def test_what_a_helper_asked_ends_with_its_answer_and_the_failure_stays(self):
        self.failed("server_error")
        self.assertEqual(self.live(self.told("Notification", notification_type="permission_prompt"))[0], "needs input")
        self.assertEqual(self.live(self.told("PostToolUse", agent_id="a1", tool_name="Bash"))[0], "blocked")

    def test_a_helpers_failure_is_not_the_sessions(self):
        self.told("UserPromptSubmit")
        beat = self.told("StopFailure", agent_id="a1", error="server_error")
        self.assertEqual((beat["state"], beat["cut_short"]), ("working", None))

    def test_a_helper_that_goes_on_or_a_late_command_does_not_hide_it(self):
        for how in ("StopFailure", "Interrupt"):
            for name, more in (("PreToolUse", {"agent_id": "a1", "prompt_id": "p0", "tool_name": "Bash"}),
                               ("SubagentStop", {"agent_id": "a1"}), ("PostToolUse", {"tool_name": "Bash"})):
                with self.subTest(how=how, name=name):
                    self.told("UserPromptSubmit", T0 - 60)
                    before = self.told(how, error="server_error", source="user")
                    beat = self.told(name, T0 + 5, **more)
                    self.assertEqual((beat["state"], beat["cut_short"], beat["at"]), ("idle", before["cut_short"], T0 + 5))

    def test_an_end_told_after_the_next_turn_began_is_old_news(self):
        for how in ("StopFailure", "Interrupt"):
            with self.subTest(how):
                self.told("UserPromptSubmit", prompt_id="p1")
                self.told("UserPromptSubmit", prompt_id="p2")
                beat = self.told(how, prompt_id="p1", error="server_error", source="user")
                self.assertEqual((beat["state"], beat["cut_short"]), ("working", None))
                self.assertEqual(self.told(how, prompt_id="p2", error="server_error", source="user")["state"], "idle")
                self.assertIsNotNone(self.told(how, prompt_id="p3", error="server_error", source="user")["cut_short"],
                                     "a turn whose start was never told")
                self.told("UserPromptSubmit", prompt_id="p4")
                self.told("Stop", prompt_id="p4")
                self.told("PreToolUse", prompt_id="p5", tool_name="Bash")
                self.assertIsNotNone(self.told(how, prompt_id="p5", error="server_error", source="user")["cut_short"],
                                     "nor told, and seen at its first command")

    def test_a_failed_command_is_daily_work(self):
        self.told("UserPromptSubmit")
        self.told("PreToolUse", tool_name="Bash", tool_input={"command": "make test"})
        beat = self.told("PostToolUseFailure", tool_name="Bash", error="Exit code 2", is_interrupt=False)
        self.assertEqual((beat["state"], beat["tool"], beat["tool_started"], beat["cut_short"]), ("working", None, None, None))
        self.assertEqual(self.live(beat)[0], "working")


class LimitTests(Turns):
    RESETS = T0 + 5 * 3600

    def limited(self, *entries, resets=RESETS) -> dict:
        self.transcript.unlink(missing_ok=True)
        self.writes(*entries, resets=resets)
        return self.failed("rate_limit", SESSION_LIMIT)

    def test_it_goes_on_by_itself_only_when_claude_code_says_so(self):
        for entries, goes_on in (((SESSION_LIMIT, SET), True), ((AGAIN, SESSION_LIMIT), True), ((SESSION_LIMIT,), False),
                                 ((SESSION_LIMIT, SET, CANCELLED), False), ((SESSION_LIMIT, SET, CANCELLED, CHOSEN), True)):
            with self.subTest(entries):
                beat = self.limited(*entries)
                v = turns.view(beat, T0 + 60)
                self.assertEqual((v["goes_on"], v["resets"], v["again"]), (goes_on, self.RESETS, False))
                self.assertEqual(self.live(beat), (
                    ("paused", "the account's usage limit is reached; it goes on by itself soon after the limit resets, at 17:00")
                    if goes_on else ("blocked", "the account's usage limit is reached; it does not go on by itself: tell it to "
                                                "when the limit has reset, at 17:00")))

    def test_after_the_reset(self):
        beat = self.limited(SESSION_LIMIT, SET)
        self.assertEqual(self.live(beat, self.RESETS + 120)[0], "paused", "Claude Code takes a minute or two")
        self.assertEqual(self.live(beat, self.RESETS + 1000), ("blocked", "the account's usage limit is reached; the limit has "
                                                               "reset, at 17:00, and it did not go on: look at its terminal"))
        beat = self.limited(SESSION_LIMIT)
        self.assertIn("the limit has reset, at 17:00: tell it to go on", self.live(beat, self.RESETS + 1)[1])
        self.assertTrue(turns.view(beat, self.RESETS + 1)["again"])

    def test_the_end_of_the_wait_is_told_by_a_prompt_and_a_notice_that_asks_nothing(self):
        self.limited(SESSION_LIMIT, SET)
        notice = {"notification_type": "quota_auto_resume_fired", "message": "Usage limit reset — Claude is continuing your task"}
        self.assertEqual(self.live(self.told("Notification", **notice))[0], "paused", "the notice first")
        self.told("UserPromptSubmit", prompt_id="p2")
        self.assertEqual(self.live(self.told("Notification", **notice))[0], "working", "or after it, both were seen")
        self.limited(SESSION_LIMIT, SET)
        beat = self.told("Notification", notification_type="quota_auto_resume_stale", message="Press Enter to continue")
        self.assertEqual(self.live(beat), ("needs input", "Press Enter to continue"))

    def test_another_day_is_named(self):
        beat = self.limited(SESSION_LIMIT, resets=T0 + 3 * 86400)
        self.assertIn("on Sun 27 Dec at 12:00", self.live(beat)[1])

    def test_a_spending_limit_is_named_as_one(self):
        beat = self.limited(SESSION_LIMIT)
        beat["cut_short"]["said"] = "You've hit your monthly spend limit · raise it at clau.de/usage-credits"
        self.assertIn("a spending limit of the account is reached", self.live(beat)[1])

    def test_only_the_failures_own_lines_count(self):
        self.writes(SESSION_LIMIT, SET, at=T0 - 86400, resets=T0 - 80000)
        self.writes({"type": "assistant", "message": {"content": "Claude Code will continue automatically at 5"}},
                    {"type": "user", "message": {"content": "will it continue automatically?"}},
                    {"type": "user", "message": {"content": [{"type": "text", "text": SET}]}},
                    {"type": "system", "subtype": "informational", "content": SET, "isSidechain": True})
        with open(self.transcript, "a") as f:
            f.write('["no entry"]\n{"cut in tw\n')
        self.writes(SESSION_LIMIT, resets=self.RESETS)
        v = turns.view(self.failed("rate_limit", SESSION_LIMIT), T0)
        self.assertEqual((v["goes_on"], v["resets"]), (False, self.RESETS))

    def test_a_transcript_of_another_form_is_no_reason_to_fail(self):
        for limits in ("x", None, {"resetsAt": "soon"}, {"resetsAt": self.RESETS * 1000}):
            with self.subTest(limits):
                self.transcript.unlink(missing_ok=True)
                self.writes({"type": "assistant", "isApiErrorMessage": True, "quotaLimits": limits},
                            {"type": "user", "message": "text"}, SET)
                self.assertIn("shows only in its terminal", self.live(self.failed("rate_limit", SESSION_LIMIT))[1])

    def test_a_long_transcript_is_read_from_its_end(self):
        self.writes({"type": "user", "message": {"content": "x" * turns.TAIL}})
        self.assertEqual(self.limited_after(SESSION_LIMIT, SET)["goes_on"], True)

    def limited_after(self, *entries) -> dict:
        self.writes(*entries, resets=self.RESETS)
        return turns.view(self.failed("rate_limit", SESSION_LIMIT), T0)

    def test_without_its_transcript_the_kit_says_that_it_does_not_know(self):
        beat = self.failed("rate_limit", SESSION_LIMIT)
        self.assertEqual((turns.view(beat, T0)["goes_on"], turns.view(beat, T0)["resets"]), (None, None))
        self.assertEqual(self.live(beat), ("blocked", "the account's usage limit is reached; whether it goes on by itself when "
                                                      "the limit resets shows only in its terminal"))


class InterruptedTests(Turns):
    def interrupted(self, **fields) -> dict:
        self.told("UserPromptSubmit", T0 - 60)
        self.told("PreToolUse", T0 - 50, tool_name="Bash", tool_input={"command": "make test"})
        return self.told("Interrupt", **{"source": "user", "reason": "stop", "via": "terminal", **fields})

    def test_it_is_idle_at_once_and_says_who_stopped_it(self):
        for source, words in (("user", "somebody stopped it (Esc)"), ("session", "another session stopped it"),
                              ("system", "a hook or a check stopped it")):
            with self.subTest(source):
                beat = self.interrupted(source=source)
                self.assertEqual((beat["tool"], beat["tool_started"], beat["turn_started"]), (None, None, None))
                self.assertEqual(self.live(beat), ("idle", f"for 1 min; {words}; it waits until someone writes to it"))
                self.assertEqual(turns.view(beat, T0)["how"], "interrupted")

    def test_esc_at_a_question_answers_it(self):
        self.told("UserPromptSubmit", T0 - 60)
        self.told("Notification", notification_type="permission_prompt", message="Claude needs your permission")
        beat = self.told("Interrupt", source="user", reason="permission_denied")
        self.assertEqual((beat["state"], beat["message"]), ("idle", None))

    def test_what_its_status_file_waits_on_was_stopped_and_what_really_runs_is_shown(self):
        beat = self.interrupted()
        self.assertEqual(self.live(beat, status={"waiting on": "tests (make test)"}, status_mtime=T0)[0], "idle")
        live, detail = self.live(beat, shells=[("sleep 25", T0)])
        self.assertEqual((live, detail), ("background", "sleep 25 for 1 min; somebody stopped it (Esc); it waits until someone "
                                                        "writes to it"))
        self.assertIn("(Esc)", self.live(beat, watching_since=T0)[1])


class ShownTests(Kit):
    """What the commands and a page are given."""

    def beat(self, name: str = "tst-a", role: str = "worker", **cut) -> None:
        state.write_json(self.cfg.beats_dir / f"{name}.json", {
            "session": name, "role": role, "plan": "fin", "session_id": "s1", "pid": os.getpid(), "state": "idle",
            "pid_started": state.start_time(os.getpid()), "at": time.time() - 100, "turn_started": None,
            "cut_short": {"how": "failed", "kind": "authentication_failed", "said": "", "prompt": "p", "at": 50.0, **cut}})

    def test_status_gives_it_whole_in_words_and_in_json(self):
        self.beat()
        for argv in (["status"], ["orient"], ["wake", "--dry-run"]):
            with self.subTest(argv):
                self.assertIn("blocked", self.factory(*argv)[1])
                self.assertIn("type /login in its terminal, then tell it to go on", self.factory(*argv)[1])
        snap = json.loads(self.factory("status", "--json", "--no-screens")[1])
        (s,) = snap["sessions"]
        self.assertEqual(s["stopped"], {"how": "failed", "what": "Claude Code is not logged in there", "goes_on": False,
                                        "next": "type /login in its terminal, then tell it to go on", "resets": None,
                                        "at": 50.0, "again": False})
        self.assertEqual(snap["controlled"][0]["sessions"][0]["stopped"], s["stopped"])
        state.write_json(self.cfg.beats_dir / "tst-a.json", {**state.read_json(self.cfg.beats_dir / "tst-a.json"), "pid": 4194300})
        (s,) = json.loads(self.factory("status", "--json", "--no-screens")[1])["sessions"]
        self.assertEqual((s["liveness"], s["stopped"]), ("dead", None))

    def test_whether_a_control_whose_turn_was_cut_short_listens(self):
        me = (os.getpid(), state.start_time(os.getpid()))
        rec = self.cfg.listeners_dir / f"fin-{me[0]}-{me[1]}.json"
        control = lambda **cut: self.beat("control-fin", "control", **cut)
        view = lambda: listening.view(self.cfg, "fin")
        esc = {"how": "interrupted", "kind": "user", "said": "stop"}
        for cut, without, with_one, words in (
                (esc, "no_listener", None, "but its last turn did not end: somebody stopped it (Esc). It does nothing until "
                                           "someone writes or an answer comes"),
                ({"kind": "server_error"}, "no_listener", None, "but its last turn did not end: Claude's service"),
                ({}, "failed", "failed", "control cannot act on an answer now: Claude Code is not logged in there; type /login"),
                ({"kind": "rate_limit"}, "failed", "failed", "control cannot act on an answer now: the account's usage limit")):
            with self.subTest(cut):
                control(**cut)
                rec.unlink(missing_ok=True)
                self.assertEqual((view()["listening"], view()["reason"]), (False, without))
                state.write_json(rec, {"pid": me[0], "pid_started": me[1], "since": 1.0})
                v = view()
                self.assertEqual((v["listening"], v["reason"]), (with_one is None, with_one))
                self.assertIn(words, v["text"])
                self.assertEqual(v["stopped"]["at"], 50.0)
        control()
        self.assertEqual(view()["since"], 50.0)

    def test_the_guide_names_every_key(self):
        guide = installed.GUIDE.read_text()
        section = guide.split("### A turn that was cut short\n")[1].split("\n## ")[0]
        self.beat()
        for key in turns.view(state.read_json(self.cfg.beats_dir / "tst-a.json"), 0):
            self.assertIn(f"| `{key}` |", section)
