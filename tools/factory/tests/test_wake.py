"""factory wake (control's wake in one command), the watcher's woke stamp and its last line, and factory finding
(design control-scripts D11, amended 2026-12-20)."""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import time
from pathlib import Path
from unittest import mock

from factory import cli, config, listening, report, state
from factory.tests._kit import PLAN, Kit
from factory.tests._support import Project, as_claude, watcher_of

REPORT = """Phase 3 done at 1234abcd.

Control session: PHASE DONE 1234abcd
- gates: fixtures pass
- finding: the second line control must read
Ask: may phase 4 widen the allowed file? Options: yes, no. Recommendation: yes."""


class WakeTests(Kit):
    def setUp(self):
        super().setUp()
        self.wt = self.worktree("composite", "sprint1")
        self.add_tmux("claude-tst-a", self.wt, env={"FACTORY_ROLE": "worker", "FACTORY_PLAN": "fin"})
        self.status = self.control / "status" / "tst-a.md"
        self.status.write_text("session: tst-a\nphase: 3 (build)\nwaiting on: nothing\nask: none\n")
        self.write_report(self.wt, "Started.\nControl session: PLAN READY abc1234\nthe plan's second line")

    def wake(self, *argv):
        return self.factory("wake", "--plan", "fin", *argv)

    def stamp(self):
        return state.read_json(self.cfg.wakes_dir / "fin.json")

    def test_a_wake_with_an_inbox_answer_marks_it_seen_and_shows_orient(self):
        state.write_answer(self.cfg, {"id": "a1", "session": "tst-a", "question": "Q?", "plan": "fin"}, "yes, go")
        code, out = self.wake()
        self.assertEqual(code, 0, out)
        for words in ("plan fin: A plan", "items: 3", "inbox: 1 answer(s) not yet picked up "
                      "(now marked seen)\n  [a1] tst-a: yes, go", "sessions of fin: 1",
                      "no wake recorded for fin yet: every session is shown (1)"):
            self.assertIn(words, out)
        self.assertEqual(state.inbox(self.cfg, plan="fin"), [], "the answer is picked up")
        self.assertEqual(self.changing_calls(), [])
        self.assertIn("tst-a", self.stamp()["sessions"])
        self.assertIn("inbox: 0 answer(s)", self.wake()[1], "the next wake does not show it again")

    def test_the_first_wake_prints_each_report_whole_and_the_status_and_the_next_watcher(self):
        out = self.wake()[1]
        self.assertIn("== tst-a (no heartbeat;", out)
        self.assertIn("   phase: 3 (build)\n   waiting on: nothing\n   ask: none", out)
        self.assertIn("report, whole (2026-12-19T10:00:00Z,", out)
        self.assertIn("Started.\nControl session: PLAN READY abc1234\nthe plan's second line", out)
        lines = out.rstrip().splitlines()
        self.assertIn("python3 -m factory watch --plan fin", lines[-3])
        self.assertIn("then at once: cd ", lines[-2])
        self.assertIn("python3 -m factory status --plan fin", lines[-2])
        self.assertTrue(lines[-1].startswith("wake stamp written"))

    def test_the_next_watcher_is_named_only_when_one_is_needed(self):
        state.write_json(self.cfg.watchers_dir / "w.json", watcher_of(as_claude(self), "fin"))
        self.assertIn("next watcher: one runs already", self.wake()[1])
        (self.cfg.watchers_dir / "w.json").unlink()
        self.add_tmux("claude-tst-a", self.wt, env={})
        out = self.wake()[1]
        self.assertIn("next watcher: none is needed, no worker of fin runs", out)
        self.assertIn("watcher: none, and none is needed: no worker of fin runs", out, "orient's part")

    def test_a_changed_report_carrying_an_ask_is_printed_whole_with_the_status_ask(self):
        self.wake()
        self.status.write_text("session: tst-a\nphase: 3 done\nwaiting on: control\n"
                               "ask: may phase 4 widen the allowed file?\n")
        self.write_report(self.wt, REPORT, at="2026-12-19T11:00:00Z")
        code, out = self.wake()
        self.assertEqual(code, 0)
        self.assertIn("since the last wake (", out)
        self.assertIn("1 session(s) changed", out)
        self.assertIn("): a new report", out)
        self.assertIn(REPORT, out, "the whole report, not its first line")
        self.assertIn("   waiting on: control\n   ask: may phase 4 widen the allowed file?", out)
        self.assertIn("open ask [", out, "orient's open asks")

    def test_no_change_prints_no_report_and_names_the_session_unchanged(self):
        self.wake()
        out = self.wake()[1]
        self.assertIn("0 session(s) changed", out)
        self.assertIn("unchanged since the last wake: tst-a", out)
        self.assertNotIn("the plan's second line", out)

    def test_a_liveness_change_alone_does_not_reprint_the_old_report(self):
        self.wake()
        state.write_json(self.cfg.beats_dir / "tst-a.json", {"state": "ended", "end_reason": "exit", "plan": "fin"})
        out = self.wake()[1]
        self.assertIn("== tst-a (ended; exit): no heartbeat -> ended, no new report", out)
        self.assertIn("report: the same as at the last wake (Control session: PLAN READY abc1234); "
                      "`factory report tst-a` prints it again", out)
        self.assertNotIn("the plan's second line", out)

    def test_busy_states_are_one_state(self):
        beat = {"state": "in-tool", "pid": os.getpid(), "pid_started": state._stat(os.getpid())[20], "plan": "fin",
                "tool": "Bash", "tool_started": 0, "at": 0}
        state.write_json(self.cfg.beats_dir / "tst-a.json", beat)
        with mock.patch.object(state.time, "time", return_value=60.0):
            self.wake()
        state.write_json(self.cfg.beats_dir / "tst-a.json", {**beat, "state": "working", "at": 1e12})
        self.assertIn("unchanged since the last wake: tst-a", self.wake()[1])

    def test_a_session_gone_since_the_last_wake_is_named(self):
        self.wake()
        self.status.write_text("session: tst-a\nphase: done\n")
        self.add_tmux("claude-tst-a", self.wt, env={"FACTORY_ROLE": "worker", "FACTORY_PLAN": "fin"})
        st = json.loads((self.root / "tmux.json").read_text())
        del st["sessions"]["claude-tst-a"]
        (self.root / "tmux.json").write_text(json.dumps(st))
        self.assertIn("no longer listed (closed or gone since the last wake): tst-a", self.wake()[1])

    def test_dry_run_writes_no_stamp_and_marks_nothing_seen(self):
        state.write_answer(self.cfg, {"id": "a1", "session": "tst-a", "question": "Q?", "plan": "fin"}, "yes")
        before = self.snapshot_files()
        code, out = self.wake("--dry-run")
        self.assertEqual(code, 0)
        self.assertEqual(self.snapshot_files(), before)
        self.assertIn("[a1] tst-a: yes", out)
        self.assertTrue(out.rstrip().endswith("dry run: no wake stamp written, no answer marked seen"))

    def test_without_a_plan_several_controlled_lists_them(self):
        other = self.root / "control-o"
        for d in ("status", "briefs", "allowed"):
            (other / d).mkdir(parents=True)
        (self.root / "plans" / "o.md").write_text(
            PLAN.format(control=other, handoffs=self.handoffs).replace("short-name: fin", "short-name: oth"))
        code, out = self.factory("wake")
        self.assertEqual(code, 2)
        self.assertIn("2 controlled plans", out)
        self.assertFalse(self.cfg.wakes_dir.exists())


class WatcherWokeTests(Kit):
    def setUp(self):
        super().setUp()
        self.me = as_claude(self)

    def watch(self, *argv, change=None, timeout="0.002"):
        """Run the watcher; `change` runs at its first sleep (after it read the state). Only the watch's own
        sleep is patched: a global one would also run inside a subprocess's wait, before the watch read the state."""
        def sleep(_):
            if change:
                change()
        with mock.patch.object(cli, "time", mock.Mock(wraps=time, sleep=sleep)):
            return self.factory("watch", *argv, "--interval", "0", "--timeout", timeout)

    def answer(self, plan="fin"):
        state.write_answer(self.cfg, {"id": f"a-{plan}", "session": "tst-a", "question": "Q?", "plan": plan}, "yes")

    def test_a_change_writes_the_woke_stamp_and_names_the_wake_last(self):
        code, out = self.watch("--plan", "fin", change=self.answer)
        self.assertEqual(code, 0, out)
        self.assertEqual(out.rstrip().splitlines()[-1], "next: factory wake --plan fin")
        self.assertIn("answer for tst-a: yes", out)
        self.assertIsNotNone(state.unread_wake(self.cfg, "fin"))

    def test_a_timeout_spent_before_the_first_look_still_looks_once(self):
        code, out = self.watch("--plan", "fin", change=self.answer, timeout="0")
        self.assertIn("answer for tst-a: yes", out)

    def test_an_answer_the_listener_hears_wakes_control_once(self):
        with mock.patch.object(listening, "left_to_watcher", return_value=False):
            code, out = self.watch("--plan", "fin", change=self.answer)
        self.assertEqual(out.strip(), "no change in 0.002 min")

    def test_what_it_reports_is_noted_so_that_the_listener_does_not_ring_too(self):
        self.watch("--plan", "fin", change=self.answer)
        (told,) = listening.rung(self.cfg, "fin", *self.me)
        self.assertTrue(told.startswith("a-fin@"))

    def test_without_a_time_limit_it_waits_until_something_changes(self):
        looks = []

        def later():
            looks.append(1)
            if len(looks) == 50:
                self.answer()
        with mock.patch.object(cli, "time", mock.Mock(wraps=time, sleep=lambda _: later())):
            code, out = self.factory("watch", "--plan", "fin", "--interval", "0")
        self.assertIn("answer for tst-a: yes", out)
        self.assertEqual(len(looks), 50)

    def test_no_change_writes_no_stamp(self):
        code, out = self.watch("--plan", "fin")
        self.assertEqual(out.strip(), "no change in 0.002 min")
        self.assertFalse(self.cfg.woke_dir.exists())

    def test_an_unfiltered_watcher_stamps_every_controlled_plan(self):
        out = self.watch(change=self.answer)[1]
        self.assertEqual(out.rstrip().splitlines()[-1], "next: factory wake --plan fin")
        self.assertIsNotNone(state.unread_wake(self.cfg, "fin"))

    def test_an_unfiltered_watcher_stamps_no_plan_that_another_session_controls(self):
        state.write_json(self.cfg.beats_dir / "control-fin.json", {
            "session_id": "x", "state": "idle", "role": "control", "pid": 1, "pid_started": state.start_time(1)})
        out = self.watch(change=self.answer)[1]
        self.assertIn("answer for tst-a: yes", out)
        self.assertNotIn("next:", out)
        self.assertIsNone(state.unread_wake(self.cfg, "fin"), "its guard would hold it to a wake it never had")

    def test_a_plan_controlled_since_the_start_is_seen(self):
        text = self.note.read_text()
        self.note.write_text(text.replace("status: active", "status: draft"))

        def later():
            self.note.write_text(text)
            self.answer()
        self.assertIn("next: factory wake --plan fin", self.watch(change=later)[1])

    def test_a_background_command_past_the_budget_wakes_once(self):
        def session(live, background=None):
            return state.Session("tst-a", in_tmux=True, beat={"role": "worker"}, plan="fin", liveness=live,
                                 detail="background make test for 61 min" if background else "", background=background)

        def looks(first, then):
            seq = [first]
            return mock.patch.object(state, "sessions", side_effect=lambda *a, **k: [seq.pop() if seq else then])

        make = ("make test", 1000.0)
        with looks(session("in tool"), session("long tool", make)):
            self.assertIn("tst-a: in tool -> long tool (background make test for 61 min)", self.watch("--plan", "fin")[1])
        self.factory("wake", "--plan", "fin")
        with looks(session("working"), session("long tool", make)):
            self.assertEqual(self.watch("--plan", "fin")[1].strip(), "no change in 0.002 min",
                             "back to waiting on the same command")
        with looks(session("working"), session("long tool", ("make check", 2000.0))):
            self.assertIn("-> long tool", self.watch("--plan", "fin")[1], "another command wakes once too")
        with looks(session("long tool", make), session("idle")):
            self.assertIn("tst-a: long tool -> idle", self.watch("--plan", "fin")[1])

    def worker(self, name, live, transcript=None, lead=None, background=None):
        return state.Session(name, in_tmux=True, beat={"role": "worker", "transcript": str(transcript or "")}, plan="fin",
                             liveness=live, detail="d", lead=lead, background=background)

    def watch_sessions(self, *looks):
        """One `watch` that sees `looks` one after another, the last of them for good."""
        seq = list(looks)
        with mock.patch.object(state, "sessions", side_effect=lambda *a, **k: seq.pop(0) if len(seq) > 1 else seq[0]):
            return self.watch("--plan", "fin")[1]

    def test_a_new_report_wakes_while_something_of_the_session_still_runs(self):
        t = self.write_report(self.root / "w", "Control session: PROBLEM the first")
        waits = self.worker("tst-a", "background", t)
        self.assertEqual(self.watch_sessions([waits]).strip(), "no change in 0.002 min", "an old report is no news")
        state.write_json(self.cfg.wakes_dir / "fin.json", {"at": 1, "sessions": {"tst-a": {"report": report.last_key(waits.beat)}}})
        self.write_report(self.root / "w", "Control session: DECISION the second", at="2026-12-19T11:00:00Z")
        for live, background in (("background", None), ("long tool", ("rsession wait tst-b", 1000.0))):
            with self.subTest(live):  # it came after the last wake and before this watcher
                now = self.worker("tst-a", live, t, background=background)
                self.assertIn(f"tst-a: a new report ({live}: d)", self.watch_sessions([now]))

    def test_a_report_rings_at_the_end_of_its_turn_and_an_old_one_never(self):
        t = self.write_report(self.root / "w", "Control session: PROBLEM the first")
        busy, over = self.worker("tst-a", "working", t), self.worker("tst-a", "background", t)
        self.assertEqual(self.watch_sessions([busy], [over]).strip(), "no change in 0.002 min")

        def second():
            self.write_report(self.root / "w", "Control session: PROBLEM the second", at="2026-12-19T11:00:00Z")
        with mock.patch.object(state, "sessions", side_effect=lambda *a, **k: [busy]):
            self.assertEqual(self.watch("--plan", "fin", change=second)[1].strip(), "no change in 0.002 min", "not whole yet")
        with mock.patch.object(state, "sessions", side_effect=lambda *a, **k: [over]):
            self.assertIn("a new report", self.watch("--plan", "fin", change=lambda: self.write_report(
                self.root / "w", "Control session: PROBLEM the third", at="2026-12-19T12:00:00Z"))[1])

    def test_a_led_session_is_left_to_its_lead_unless_the_owner_must_act(self):
        lead, gone = self.worker("tst-lead", "working"), self.worker("tst-lead", "dead")
        led = lambda live: self.worker("tst-b", live, lead="tst-lead")
        quiet = "no change in 0.002 min"
        self.assertEqual(self.watch_sessions([lead, led("working")], [lead, led("idle")]).strip(), quiet)
        self.assertEqual(self.watch_sessions([lead, led("working")], [lead]).strip(), quiet, "ended by its lead")
        self.assertIn("tst-b: working -> needs input", self.watch_sessions([lead, led("working")], [lead, led("needs input")]))
        self.assertIn("tst-b: working -> idle", self.watch_sessions([gone, led("working")], [gone, led("idle")]),
                      "its lead is gone: control's")

    def test_a_wake_only_names_a_led_session(self):
        lead, led = self.worker("tst-lead", "working"), self.worker("tst-b", "idle", lead="tst-lead")
        with mock.patch.object(state, "sessions", side_effect=lambda *a, **k: [lead, led]):
            out = self.factory("wake", "--plan", "fin")[1]
        self.assertIn("left to the session that started them: tst-b (idle; tst-lead)", out)
        self.assertNotIn("== tst-b", out)
        self.assertNotIn("tst-b", state.read_json(self.cfg.wakes_dir / "fin.json")["sessions"])

    def test_a_wake_after_the_woke_stamp_reads_it(self):
        self.watch("--plan", "fin", change=self.answer)
        self.factory("wake", "--plan", "fin", "--dry-run")
        self.assertIsNotNone(state.unread_wake(self.cfg, "fin"), "a dry run reads nothing for the guard")
        self.factory("wake", "--plan", "fin")
        self.assertIsNone(state.unread_wake(self.cfg, "fin"))


VAULT_TOML = """
[plans]
vault = "TV"
folder = "plans"
statuses = ["active"]
"""

FINDING = """---
type: finding
status: open
---
# Forge's table gives no way to tell two rows apart

## Problem
A learner sees two rows.

## Log
- 2026-12-20: created
- 2026-12-20: reopened (owner)
"""


class FindingTests(Project):
    extra_toml = VAULT_TOML

    def setUp(self):
        self._registry_vault()
        super().setUp()

    def _registry_vault(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        base = Path(d.name)
        self.vault = base / "vault"
        (self.vault / "meta").mkdir(parents=True)
        (self.vault / "meta" / "note-areas.md").write_text("---\nrepos:\n  eco: [cross-cutting]\n---\n")
        (self.vault / "plans").mkdir()
        (self.vault / "findings").mkdir()
        (self.vault / "findings" / "forge-table-two-rows.md").write_text(FINDING)
        (self.vault / "findings" / "forge-table-other.md").write_text("---\ntype: finding\n---\n# Other\n")
        registry = base / "note.json"
        registry.write_text(json.dumps({"vaults": {"TV": str(self.vault)}}))
        p = mock.patch.object(config, "NOTE_REGISTRY", registry)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.dict(os.environ, {"OBSIDIAN_CLI": str(base / "no-obsidian"), "NOTE_VAULT": "elsewhere"})
        p.start()
        self.addCleanup(p.stop)

    def finding(self, slug):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["finding", slug])
        return code, out.getvalue(), err.getvalue()

    def test_by_slug_and_by_unique_prefix_whole_with_its_log(self):
        for slug in ("forge-table-two-rows", "forge-table-tw"):
            with self.subTest(slug=slug):
                code, out, err = self.finding(slug)
                self.assertEqual(code, 0, err)
                path = self.vault / "findings" / "forge-table-two-rows.md"
                self.assertEqual(out, f"{path}\n\n{FINDING}")

    def test_an_ambiguous_or_unknown_slug_refuses_naming_why(self):
        code, out, err = self.finding("forge-table")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("ambiguous", err)
        code, out, err = self.finding("nope")
        self.assertEqual(code, 1)
        self.assertIn("No note found matching slug or prefix 'nope'", err)

    def test_a_config_with_no_vault_refuses(self):
        self.cfg_path.write_text(self.cfg_path.read_text().replace(VAULT_TOML, '\n[plans]\ndir = "plans"\n'))
        code, out, err = self.finding("forge-table-two-rows")
        self.assertEqual(code, 2)
        self.assertIn("names no vault ([plans] vault)", err)
