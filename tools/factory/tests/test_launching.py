"""launch and relaunch: every check refuses with nothing changed, the whole relaunch, resuming, dry runs."""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import time
import unittest
from pathlib import Path
from unittest import mock

from factory import launching, records, state
from factory.tests._kit import FAKES, Kit
from factory.tests._support import Project


class LaunchTests(Kit):
    def setUp(self):
        super().setUp()
        self.wt = self.worktree("composite", "sprint1")
        (self.control / "briefs" / "sprint1.md").write_text("/implement-sprint sprint1\n\nDo the work.\n")
        p = mock.patch.object(launching.time, "sleep")  # mcp_off's read-back pause
        p.start()
        self.addCleanup(p.stop)

    def test_launch_starts_the_session_with_brief_identity_plan_and_mcp_list(self):
        code, out = self.factory("launch", "--plan", "fin", "tst-a", str(self.wt), "briefs/sprint1.md")
        self.assertEqual(code, 0, out)
        s = self.tmux_state()["claude-tst-a"]
        self.assertEqual(s["env"], {"FACTORY_ROLE": "worker", "FACTORY_PLAN": "fin"})
        self.assertEqual(s["path"], str(self.wt))
        self.assertEqual(s["options"], {"remain-on-exit": "on"})
        claude, *rest = s["cmd"]
        self.assertEqual(claude, str(FAKES / "claude"))
        self.assertEqual(rest[:4], ["--model", "m", "--system-prompt-file",
                                    str(self.repos["composite"] / ".claude/prompt.md")])
        self.assertEqual(rest[4], "/implement-sprint sprint1\n\nDo the work.\n\nYour session name is tst-a, for plan fin. "
                         f"Keep {self.control}/status/tst-a.md current as your brief says.\n")
        mcp = json.loads(self.claude_json.read_text())["projects"][str(self.wt.resolve())]
        self.assertEqual(mcp["disabledMcpServers"], ["mail", "docs"])
        rec = records.load(self.cfg, "tst-a")
        self.assertEqual((rec.plan, rec.repo, rec.branch, rec.worktree, rec.origin, rec.continuation, rec.brief),
                         ("fin", "composite", "sprint1", str(self.wt), "launch", None,
                          str(self.control / "briefs" / "sprint1.md")))

    def as_worker(self, name: str, plan: str = "fin"):
        return mock.patch.dict(os.environ, {"FACTORY_ROLE": "worker", "FACTORY_PLAN": plan, "FACTORY_SESSION": name})

    def test_the_model_and_the_effort_of_a_launch_replace_the_configs_and_are_recorded(self):
        code, out = self.factory("launch", "tst-a", str(self.wt), "briefs/sprint1.md", "--model", "opus", "--effort", "medium")
        self.assertEqual(code, 0, out)
        rest = self.tmux_state()["claude-tst-a"]["cmd"][1:]
        self.assertEqual(rest[:4], ["--model", "opus", "--effort", "medium"])
        self.assertEqual(rest.count("--model"), 1, "the config's own model is gone")
        rec = records.load(self.cfg, "tst-a")
        self.assertEqual((rec.model, rec.effort, rec.lead), ("opus", "medium", None))

    def test_a_worker_that_launches_leads_the_new_session(self):
        with self.as_worker("tst-lead"):
            code, out = self.factory("launch", "--plan", "fin", "tst-a", str(self.wt), "briefs/sprint1.md")
        self.assertEqual(code, 0, out)
        self.assertEqual(records.load(self.cfg, "tst-a").lead, "tst-lead")
        self.assertIn("Session tst-lead started you and you report to it, in the file your brief names",
                      self.tmux_state()["claude-tst-a"]["cmd"][-1])

    def test_the_identity_line_names_the_policy_file(self):
        (self.root / "rules.md").write_text("rules\n")
        line = launching.identity_line(dataclasses.replace(self.cfg, policy=self.root / "rules.md"), self.cfg.plan("fin"), "tst-a")
        self.assertTrue(line.endswith(f"current as {self.root}/rules.md says."), line)

    def test_end_stops_the_session_and_closes_status_and_record_and_keeps_the_worktree(self):
        with self.as_worker("tst-lead"):
            self.factory("launch", "--plan", "fin", "tst-a", str(self.wt), "briefs/sprint1.md")
            status = self.control / "status" / "tst-a.md"
            status.write_text("session: tst-a\nphase: 2\nwaiting on: nothing\nask: none\n")
            (self.wt / "stray.txt").write_text("x")
            code, out = self.factory("end", "tst-a")
        self.assertEqual(code, 0, out)
        self.assertIn(f"1 uncommitted path(s) stay in {self.wt}", out)
        self.assertNotIn("claude-tst-a", self.tmux_state())
        self.assertTrue(records.is_closed(status))
        self.assertIsNotNone(records.load(self.cfg, "tst-a").ended)
        self.assertTrue((self.wt / "stray.txt").exists())
        code, out = self.factory("end", "tst-a")
        self.assertEqual(code, 1)
        self.assertIn("ended already", out)

    def test_a_worker_ends_only_what_it_started(self):
        self.factory("launch", "--plan", "fin", "tst-a", str(self.wt), "briefs/sprint1.md")
        with self.as_worker("tst-lead"):
            code, out = self.factory("end", "tst-a")
        self.assertEqual(code, 1, out)
        self.assertIn("a worker ends only the sessions it started; tst-a was started by control", out)
        self.assertIn("claude-tst-a", self.tmux_state())
        self.assertEqual(self.factory("end", "tst-a")[0], 0, "control ends any")
        with self.as_worker("tst-other"):
            self.factory("launch", "--plan", "fin", "tst-b", str(self.wt), "briefs/sprint1.md")
        with self.as_worker("tst-lead"):
            code, out = self.factory("end", "tst-b")
        self.assertEqual(code, 1, out)
        self.assertIn("tst-b was started by tst-other", out)

    def test_a_worker_whose_plan_is_not_known_starts_nothing(self):
        with mock.patch.dict(os.environ, {"FACTORY_ROLE": "worker", "FACTORY_SESSION": "tst-lead"}):
            self.assert_refused("a worker starts sessions of its own plan only", "--plan", "fin", "tst-a", str(self.wt), "briefs/sprint1.md")

    def test_a_repo_without_a_system_prompt_runs_on_claudes_default(self):
        self.cfg_path.write_text(self.cfg_path.read_text().replace(
            'system_prompt = ".claude/prompt.md"\nci = "local"', 'ci = "local"'))
        (self.repos["composite"] / ".claude/prompt.md").unlink()
        code, out = self.factory("launch", "tst-a", str(self.wt), "briefs/sprint1.md")
        self.assertEqual(code, 0, out)
        self.assertNotIn("system prompt", out)
        claude, *rest = self.tmux_state()["claude-tst-a"]["cmd"]
        self.assertEqual(rest[:2], ["--model", "m"])
        self.assertNotIn("--system-prompt-file", rest)
        self.assertTrue(rest[2].startswith("/implement-sprint sprint1"))

    def test_a_repo_without_an_mcp_list_warns_and_launches(self):
        self.claude_json.write_text(json.dumps({"projects": {}}))
        code, out = self.factory("launch", "tst-a", str(self.wt), "briefs/sprint1.md")
        self.assertEqual(code, 0, out)
        self.assertIn("WARNING: MCP servers stay on", out)
        self.assertIn("claude-tst-a", self.tmux_state())

    def test_dry_run_prints_the_tmux_line_and_changes_nothing(self):
        before = self.snapshot_files()
        code, out = self.factory("launch", "tst-a", str(self.wt), "briefs/sprint1.md", "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("tmux new-session -d -s claude-tst-a -e FACTORY_ROLE=worker -e FACTORY_PLAN=fin", out)
        self.assertEqual(self.snapshot_files(), before)
        self.assertEqual(self.changing_calls(), [])

    def assert_refused(self, words: str, *argv: str):
        before = self.snapshot_files()
        code, out = self.factory("launch", *argv)
        self.assertEqual(code, 1, out)
        self.assertIn(words, out)
        self.assertIn("REFUSED", out)
        self.assertEqual(self.snapshot_files(), before)
        self.assertEqual(self.changing_calls(), [])

    def test_each_check_refuses_with_nothing_changed(self):
        brief = "briefs/sprint1.md"
        self.assert_refused("no single controlled plan matches 'nope'", "--plan", "nope", "tst-a", str(self.wt), brief)
        self.assert_refused("belongs to no configured repo", "tst-a", str(self.root), brief)
        self.assert_refused("base brief", "tst-a", str(self.wt), "briefs/missing.md")
        self.add_tmux("claude-tst-a", self.wt)
        self.assert_refused("tmux session claude-tst-a exists", "tst-a", str(self.wt), brief)
        records.save(self.cfg, records.Record("tst-b", "fin", "composite", str(self.wt), "sprint1", "/b", None,
                                              "claude-tst-b", 1.0, "launch"))
        self.assert_refused("session record tst-b: live", "tst-b", str(self.wt), brief)
        (self.repos["composite"] / ".claude/prompt.md").unlink()
        self.assert_refused("system prompt", "tst-c", str(self.wt), brief)

    def test_no_launch_section_refuses(self):
        self.cfg_path.write_text(self.cfg_path.read_text().replace('[launch]\ncommand = ["claude", "--model", "m"]\n', ""))
        self.assert_refused("[launch] is not configured", "tst-a", str(self.wt), "briefs/sprint1.md")


    TRUST = " Trust this repository?\n /somewhere\n Files here can run code without asking.\n ❯ No, exit\n   Yes, I trust it\n"

    def test_a_session_that_asks_for_trust_is_left_to_the_owner(self):
        with mock.patch.dict(os.environ, {"FAKE_TMUX_SCREEN": self.TRUST}):
            code, out = self.factory("launch", "tst-a", str(self.wt), "briefs/sprint1.md")
            self.assertEqual(code, 3, out)
            self.assertIn("THE OWNER MUST ANSWER: claude-tst-a stands at Claude Code's question whether to trust its folder",
                          out)
            self.assertIn("tmux attach -t claude-tst-a", out)
            self.assertFalse([c for c in self.calls("tmux") if c[1] == "send-keys"], "nobody answers it")
            self.assertEqual(records.load(self.cfg, "tst-a").ended, None, "launched: nothing to do again")
            code, out = self.factory("status")
        self.assertRegex(out, r"! tst-a \[fin\] +needs input +Claude Code asks whether to trust this folder")

    def test_a_heartbeat_of_an_earlier_session_does_not_hide_the_question(self):
        asked = lambda beat, screen=self.TRUST, in_tmux=True: state.liveness(self.cfg, beat, in_tmux, screen, 1000.0)[0]
        self.assertEqual(asked({"state": "ended"}), "needs input")
        self.assertEqual(asked({"state": "idle", "pid": 4194300, "at": 1.0}), "needs input")
        me = {"pid": os.getpid(), "pid_started": state.start_time(os.getpid()), "at": 990.0}
        self.assertEqual(asked({"state": "working", **me}), "working", "a session that writes about the question")
        self.assertEqual(asked(None, "do you trust this folder"), "no heartbeat")

    def test_a_session_that_reports_is_not_looked_at_for_long(self):
        state.write_json(self.cfg.beats_dir / "tst-a.json", {"at": time.time() + 60})
        with mock.patch.object(state, "_screen_tail", return_value="") as looks:
            code, out = self.factory("launch", "tst-a", str(self.wt), "briefs/sprint1.md")
        self.assertEqual(code, 0, out)
        self.assertIn("no: its hooks report", out)
        self.assertEqual(looks.call_count, 1)


RSESSION = Path(__file__).resolve().parents[3] / ".claude" / "skills" / "remote-session" / "rsession"

TMUX_STUB = """#!/usr/bin/env bash
echo "$*" >> "$STUB_DIR/calls"
case "$1" in
has-session) [ -e "$STUB_DIR/up" ];;
new-session) touch "$STUB_DIR/up";;
capture-pane) cat "$STUB_DIR/screen";;
display) echo 0;;
esac
"""


class SpawnTests(Project):
    """rsession against a stand-in for tmux that shows one screen."""

    def rsession(self, screen: str, *argv: str) -> tuple[subprocess.CompletedProcess, str]:
        stub = self.root / "bin"
        stub.mkdir(exist_ok=True)
        for name, text in (("tmux", TMUX_STUB), ("claude", "#!/bin/sh\n"), ("sleep", "#!/bin/sh\n")):
            (stub / name).write_text(text)
            (stub / name).chmod(0o755)
        (self.root / "screen").write_text(screen)
        r = subprocess.run([str(RSESSION), *argv], capture_output=True, text=True, timeout=60,
                           env=self.env(STUB_DIR=str(self.root), PATH=f"{stub}{os.pathsep}{os.environ['PATH']}"))
        return r, (self.root / "calls").read_text()

    def test_the_trust_question_is_left_unanswered(self):
        for what in ("folder", "repository"):
            with self.subTest(what):
                (self.root / "up").unlink(missing_ok=True)
                r, calls = self.rsession(LaunchTests.TRUST.replace("repository", what), "spawn", "x", str(self.root), "do it")
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn(f"THE OWNER MUST ANSWER: claude asks whether to trust {self.root}.", r.stderr)
                self.assertIn("Not done: remote control, the prompt.", r.stderr)
                self.assertIn("tmux attach -t claude-x", r.stderr)
                self.assertNotIn("send-keys", calls)
                self.assertNotIn("kill-session", calls)

    def test_a_trusted_folder_starts_as_before(self):
        r, calls = self.rsession("bypass permissions on\nhttps://claude.ai/code/s1", "spawn", "x", str(self.root), "do it")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("-l -- do it", calls)

    def test_a_model_and_an_effort_reach_claude(self):
        r, calls = self.rsession("bypass permissions on\nhttps://claude.ai/code/s1", "spawn", "--model", "opus", "--effort",
                                 "medium", "x", str(self.root))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--dangerously-skip-permissions --model opus --effort medium", calls)

    def test_a_session_at_the_question_is_a_dialog(self):
        (self.root / "up").touch()
        r, _ = self.rsession(LaunchTests.TRUST + " enter to confirm · esc to cancel\n", "state", "x")
        self.assertEqual(r.stdout, "dialog\n")


class NextNameTests(unittest.TestCase):
    def test_the_last_letter_or_number_moves_on(self):
        self.assertEqual(launching.next_name("dates-a"), "dates-b")
        self.assertEqual(launching.next_name("scripts-9"), "scripts-10")
        self.assertIsNone(launching.next_name("dates-z"))
        self.assertIsNone(launching.next_name("dates-"))


class RelaunchTests(Kit):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(launching.time, "sleep")
        p.start()
        self.addCleanup(p.stop)
        self.wt = self.worktree("composite", "sprint1")
        self.sha = self.commit(self.wt, {"code.py": "x = 1\n"})
        (self.control / "briefs" / "sprint1.md").write_text("Base brief.\n")
        self.status = self.control / "status" / "tst-a.md"
        self.status.write_text("session: tst-a   updated: 2026-12-19 09:00\nphase: 3\nwaiting on: control\n"
                               "ask: none\n")
        self.add_tmux("claude-tst-a", self.wt, created=int(time.time()) - 3600)
        self.handoff = self.handoffs / "sprint1" / "HANDOFF.md"
        self.handoff.parent.mkdir()
        self.handoff.write_text(f"# Handoff\n\nPhases 1-3 done at {self.sha[:9]}.\n")
        self.write_report(self.wt, f"Control session: HANDOFF READY {self.sha[:9]}")

    def relaunch(self, *extra: str) -> tuple[int, str]:
        return self.factory("relaunch", "tst-a", self.sha[:9], *extra)

    def test_a_relaunch_that_asks_for_trust_is_done_and_waits_for_the_owner(self):
        with mock.patch.dict(os.environ, {"FAKE_TMUX_SCREEN": LaunchTests.TRUST}):
            code, out = self.relaunch()
        self.assertEqual(code, 3, out)
        self.assertIn("THE OWNER MUST ANSWER: claude-tst-b stands at", out)
        self.assertIn("tst-b launched in", (self.control / "DECISIONS.md").read_text())

    def test_a_resumed_relaunch_does_not_ask_for_an_answer_already_given(self):
        with mock.patch.dict(os.environ, {"FAKE_TMUX_SCREEN": LaunchTests.TRUST}), \
                mock.patch.object(launching.procedures, "append_decision", side_effect=OSError("disk full")):
            self.assertEqual(self.relaunch()[0], 1)
        code, out = self.relaunch()
        self.assertEqual(code, 0, out)
        self.assertNotIn("THE OWNER MUST ANSWER", out)

    def test_the_whole_relaunch(self):
        code, out = self.relaunch("--note", "Mind the gate.")
        self.assertEqual(code, 0, out)
        origin_sha = self.git(self.origin("composite"), "rev-parse", "refs/heads/sprint1")
        self.assertEqual(origin_sha, self.sha)
        tm = self.tmux_state()
        self.assertNotIn("claude-tst-a", tm)
        self.assertTrue(records.is_closed(self.status))
        cont = self.control / "briefs" / "tst-b.md"
        text = cont.read_text()
        self.assertIn(f"Session tst-a stopped at HANDOFF READY {self.sha[:9]} (commit {self.sha})", text)
        self.assertIn(f"Start with {self.handoff}. Wherever the brief above says", text)
        self.assertIn("- Mind the gate.", text)
        new = tm["claude-tst-b"]
        self.assertEqual((new["path"], new["env"]["FACTORY_PLAN"]), (str(self.wt), "fin"))
        self.assertTrue(new["cmd"][-1].startswith("Base brief.\n\n## Continuation"))
        self.assertTrue(new["cmd"][-1].endswith("Your session name is tst-b, for plan fin. "
                                                f"Keep {self.control}/status/tst-b.md current as your brief says.\n"))
        old, nxt = records.load(self.cfg, "tst-a"), records.load(self.cfg, "tst-b")
        self.assertEqual(old.origin, "derived")
        self.assertIsNotNone(old.ended)
        self.assertEqual((nxt.continuation, nxt.brief, nxt.origin), (str(cont), old.brief, "launch"))
        self.assertNotIn("THE OWNER MUST ANSWER", out)
        last = (self.control / "DECISIONS.md").read_text().splitlines()[-1]
        self.assertIn(f"tst-a HANDOFF READY at {self.sha[:9]} (pushed as a backup); tst-b launched in {self.wt}", last)

    def test_the_next_session_keeps_model_and_effort(self):
        records.save(self.cfg, records.Record("tst-a", "fin", "composite", str(self.wt), "sprint1", str(self.control / "briefs" / "sprint1.md"),
                                              None, "claude-tst-a", 1.0, "launch", model="opus", effort="medium"))
        code, out = self.relaunch()
        self.assertEqual(code, 0, out)
        rec = records.load(self.cfg, "tst-b")
        self.assertEqual((rec.model, rec.effort), ("opus", "medium"))
        self.assertIn("medium", self.tmux_state()["claude-tst-b"]["cmd"])

    def test_sessions_it_started_are_ended_first(self):
        records.save(self.cfg, records.Record("tst-step", "fin", "composite", str(self.wt), "s", "/b", None, "claude-tst-step",
                                              1.0, "launch", lead="tst-a"))
        self.add_tmux("claude-tst-step", self.wt)
        self.assert_refused("tst-a still has sessions of its own: tst-step")

    def test_a_later_timer_note_does_not_hide_the_handoff_report(self):
        note = ("Control session: that notice was only the backup timer I set while the last spike ran; nothing has "
                "changed since my report above.")
        self.write_report(self.wt, note, at="2026-12-20T04:29:30.370Z")
        code, out = self.relaunch("--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn(f"report (2026-12-19T10:00:00Z) says HANDOFF READY {self.sha[:9]}; 1 later report, the last "
                      "(2026-12-20T04:29:30.370Z): \"Control session: that notice was only the backup timer", out)

    def test_dry_run_changes_nothing(self):
        before = self.snapshot_files()
        code, out = self.relaunch("--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn(f"git -C {self.wt} push origin {self.sha}:refs/heads/sprint1", out)
        self.assertIn("tmux kill-session -t =claude-tst-a", out)
        self.assertEqual(self.snapshot_files(), before)
        self.assertEqual(self.changing_calls(), [])

    def assert_refused(self, words: str, *extra: str, sha: str | None = None):
        before = self.snapshot_files()
        code, out = self.factory("relaunch", "tst-a", sha or self.sha[:9], *extra)
        self.assertEqual(code, 1, out)
        self.assertIn(words, out)
        self.assertIn("REFUSED", out)
        self.assertEqual(self.snapshot_files(), before)
        self.assertEqual(self.changing_calls(), [])

    def test_each_check_refuses_with_nothing_changed(self):
        with mock.patch.dict(os.environ, {"FACTORY_ROLE": "worker"}):
            self.assert_refused("a worker session may not relaunch")
        self.assert_refused("not 0000000", sha="0000000")
        (self.wt / "stray.txt").write_text("x")
        self.assert_refused("worktree is not clean")
        (self.wt / "stray.txt").unlink()
        self.write_report(self.wt, "Control session: BATCH DONE", "s2")  # a newer transcript
        self.assert_refused(f"no report says HANDOFF READY {self.sha[:9]}")
        self.write_report(self.wt, f"Control session: HANDOFF READY {self.sha[:9]}", "s2")
        # queue-a, 2026-12-20 06:50: the handoff was beside the sprint's name, not the branch's.
        self.handoff.rename(self.handoffs / "sprint1" / "OLD.md")
        self.assert_refused(f"{self.handoff} does not exist: relaunch reads <handoffs>/<branch>/HANDOFF.md, the "
                            "branch's name, not the sprint's")
        self.handoff.write_text("# Handoff\n\nno commit named\n")
        self.assert_refused("names no prefix of")
        self.handoff.write_text(f"at {self.sha[:9]}\n")
        os.utime(self.handoff, (1, 1))
        self.assert_refused("is older than the session")
        self.handoff.write_text(f"at {self.sha[:9]}\n")
        self.add_tmux("claude-tst-b", self.wt)
        self.assert_refused("tmux session claude-tst-b exists")
        st = self.tmux_state()
        del st["claude-tst-b"]
        st["claude-tst-a"]["env"] = {}
        (self.root / "tmux.json").write_text(json.dumps({"sessions": st}))
        # a session that is not control's has no derived record either
        self.assert_refused("is not control's")

    def test_the_sha_must_be_hex_not_a_name(self):
        for sha in ("HEAD", "sprint1", self.sha[:6]):
            with self.subTest(sha=sha):
                self.assert_refused("is not a commit's sha (7 to 40 hex digits)", sha=sha)

    def test_a_remote_that_cannot_be_asked_is_not_a_missing_branch(self):
        self.git(self.wt, "remote", "set-url", "origin", str(self.root / "no-such-origin.git"))
        with self.assertRaisesRegex(launching.Failed, "ls-remote origin refs/heads/sprint1 exited"):
            launching.remote_at(self.wt, "sprint1")
        self.git(self.wt, "remote", "set-url", "origin", str(self.origin("composite")))
        self.assertIsNone(launching.remote_at(self.wt, "sprint1"))

    def test_the_base_brief_must_exist(self):
        (self.control / "briefs" / "sprint1.md").unlink()
        self.assert_refused("base brief")

    def test_a_failed_step_resumes_on_rerun_past_checks_its_own_steps_undid(self):
        with mock.patch.dict(os.environ, {"FAKE_TMUX_FAIL": "new-session"}):
            code, out = self.relaunch()
        self.assertEqual(code, 1, out)
        self.assertIn("FAILED", out)
        self.assertNotIn("claude-tst-a", self.tmux_state())  # stopped before the failure
        code, out = self.relaunch()
        self.assertEqual(code, 0, out)
        self.assertIn("resuming", out)
        self.assertIn("claude-tst-b", self.tmux_state())
        kills = [c for c in self.calls("tmux") if c[1] == "kill-session"]
        self.assertEqual(len(kills), 1, "the old session was stopped once")
        lines = [l for l in (self.control / "DECISIONS.md").read_text().splitlines() if "HANDOFF READY" in l]
        self.assertEqual(len(lines), 1)

    def test_a_journal_for_another_commit_refuses(self):
        with mock.patch.dict(os.environ, {"FAKE_TMUX_FAIL": "new-session"}):
            self.relaunch()
        other = self.commit(self.wt, {"more.py": "y = 2\n"})
        self.write_report(self.wt, f"Control session: HANDOFF READY {other[:9]}")
        self.handoff.write_text(f"at {other[:9]}\n")
        code, out = self.factory("relaunch", "tst-a", other[:9])
        self.assertEqual(code, 1, out)
        self.assertIn(f"is for {self.sha[:12]}, not {other[:9]} (steps done for {self.sha[:9]}: push, stop, close,", out)
        self.assertIn("delete that journal file and re-run", out)


if __name__ == "__main__":
    unittest.main()
