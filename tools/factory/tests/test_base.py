"""The base of control's procedures: [launch] and [[repos]], the plan's control fields, session records
(launched and derived), the step runner, record and report."""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from factory import config, plans, records, report, steps
from factory.tests._kit import PLAN, Kit
from factory.tests._support import Project


class ConfigTests(Project):
    def write(self, toml: str):
        self.cfg_path.write_text(self.cfg_path.read_text() + textwrap.dedent(toml))
        return config.load(self.cfg_path)

    def test_repos_and_launch_load(self):
        cfg = self.write("""
            [launch]
            command = ["claude", "--effort", "high"]
            [[repos]]
            name = "c"
            path = "repo"
            main = "trunk"
            system_prompt = ".claude/p.md"
            ci = "local"
            land_gates = ["make test"]
            [[repos.goldens]]
            glob = "tests/goldens/**/*.json"
            format = "json"
            [[repos]]
            name = "f"
            path = "/abs/f"
            main = "main"
            system_prompt = "/abs/p.md"
            ci = "required"
            ci_check = "all"
            ci_wait_min = 5
            goldens = []
            """)
        self.assertEqual(cfg.launch.command, ["claude", "--effort", "high"])
        r = cfg.repo("c")
        self.assertEqual((r.main, r.ci, r.land_gates), ("trunk", "local", ["make test"]))
        self.assertEqual(r.system_prompt, self.root / "repo" / ".claude/p.md")
        self.assertEqual(r.goldens[0].format, "json")
        f = cfg.repo("f")
        self.assertEqual((f.ci_check, f.ci_wait_min, f.goldens, f.system_prompt), ("all", 5.0, [], Path("/abs/p.md")))
        self.assertIsNone(cfg.repo("nope"))

    def test_system_prompt_may_be_left_out(self):
        cfg = self.write('''
            [[repos]]
            name = "starter"
            path = "repo"
            main = "main"
            ci = "local"
            land_gates = ["factory kit"]
            goldens = []
            ''')
        self.assertIsNone(cfg.repo("starter").system_prompt)
        self.cfg_path.write_text(self.cfg_path.read_text().replace('ci = "local"', 'system_prompt = ""\nci = "local"'))
        with self.assertRaisesRegex(config.ConfigError, "system_prompt must be a path"):
            config.load(self.cfg_path)

    def test_bad_repo_entries_are_config_errors(self):
        base = '[[repos]]\nname = "c"\npath = "r"\nsystem_prompt = "p"\nmain = "main"\n'
        gold = '[[repos.goldens]]\nglob = "x"\nformat = "json"\n'
        for extra, words in (('ci = "sometimes"\nland_gates = ["t"]\n' + gold, "ci 'sometimes'"),
                             ('ci = "required"\nci_wait_min = 5\ngoldens = []\n', "needs ci_check"),
                             ('ci = "required"\nci_check = "x"\ngoldens = []\n', "and ci_wait_min"),
                             ('ci = "local"\nland_gates = ["t"]\n[[repos.goldens]]\nglob = "x"\nformat = "yaml"\n',
                              "each golden is exactly"),
                             ('ci = "local"\nland_gates = ["t"]\n[[repos.goldens]]\nglob = "x"\n', "each golden is exactly"),
                             ('ci = "local"\nland_gates = "make test"\n' + gold, "land_gates must be a list"),
                             ('ci = "local"\n' + gold, "needs land_gates"),
                             ('ci = "required"\nci_check = "x"\nci_wait_min = 5\nland_gates = ["t"]\ngoldens = []\n',
                              "land_gates is for"),
                             ('ci = "local"\nland_gates = ["t"]\n', "lacks 'goldens' (goldens = [] when"),
                             ('ci = "local"\nland_gate = ["t"]\n' + gold, "unknown keys land_gate")):
            self.cfg_path.write_text(f'[project]\nname = "t"\n{base}{extra}')
            with self.subTest(extra=extra), self.assertRaisesRegex(config.ConfigError, re.escape(words)):
                config.load(self.cfg_path)
        self.cfg_path.write_text('[[repos]]\nname = "c"\npath = "r"\nsystem_prompt = "p"\nci = "local"\n')
        with self.assertRaisesRegex(config.ConfigError, "lacks 'main'"):
            config.load(self.cfg_path)
        self.cfg_path.write_text('[launch]\ncommand = "claude"\n')
        with self.assertRaisesRegex(config.ConfigError, "launch.command"):
            config.load(self.cfg_path)


class PlanTests(Kit):
    def test_the_three_fields_are_read_and_the_plan_resolves_by_short_name_slug_or_prefix(self):
        for name in ("fin", "the-plan", "the-p", None):
            p = plans.resolve(self.cfg.plans_dir, self.cfg.plan_statuses, name)
            self.assertEqual((p.short_name, p.control, p.handoffs), ("fin", self.control, self.handoffs))

    def test_a_second_controlled_plan_makes_the_name_necessary(self):
        (self.root / "plans" / "the-other.md").write_text(
            PLAN.format(control=self.root / "c2", handoffs=self.handoffs).replace("short-name: fin", "short-name: oth"))
        with self.assertRaisesRegex(plans.PlanError, "--plan is needed: 2 plans"):
            plans.resolve(self.cfg.plans_dir, self.cfg.plan_statuses, None)
        with self.assertRaisesRegex(plans.PlanError, r"no single controlled plan matches 'the' \(2 do\)"):
            plans.resolve(self.cfg.plans_dir, self.cfg.plan_statuses, "the")
        self.assertEqual(plans.resolve(self.cfg.plans_dir, self.cfg.plan_statuses, "oth").slug, "the-other")

    def test_a_plan_without_control_or_not_active_is_not_controlled(self):
        self.note.write_text(self.note.read_text().replace("status: active", "status: done"))
        with self.assertRaisesRegex(plans.PlanError, "0 plans are controlled"):
            plans.resolve(self.cfg.plans_dir, self.cfg.plan_statuses, None)

    def test_control_without_the_other_fields_refuses(self):
        self.note.write_text(self.note.read_text().replace("short-name: fin\n", ""))
        with self.assertRaisesRegex(plans.PlanError, "lacks short-name"):
            plans.resolve(self.cfg.plans_dir, self.cfg.plan_statuses, "the-plan")


class ItemsTests(unittest.TestCase):
    TEXT = PLAN.format(control="/c", handoffs="/h") + "\n## Later\n\n| id | status |\n|---|---|\n| A1 | todo |\n"

    def test_only_the_status_cells_change(self):
        new = plans.set_item_statuses(self.TEXT, {"A1": "done", "B1": "doing"})
        changed = [(a, b) for a, b in zip(self.TEXT.split("\n"), new.split("\n")) if a != b]
        self.assertEqual(changed, [
            ("| A1 | composite | - | doing | Sprint one (tst-a; branch `sprint1`) |",
             "| A1 | composite | - | done | Sprint one (tst-a; branch `sprint1`) |"),
            ("| `B1` | forge | - | todo | Forge work |", "| `B1` | forge | - | doing | Forge work |")])

    def test_an_unknown_id_or_status_changes_nothing(self):
        with self.assertRaisesRegex(plans.PlanError, "'Z9' is in the Items table 0 times"):
            plans.set_item_statuses(self.TEXT, {"A1": "done", "Z9": "done"})
        with self.assertRaisesRegex(plans.PlanError, "'finished' is not one of"):
            plans.set_item_statuses(self.TEXT, {"A1": "finished"})

    def test_a_row_without_its_closing_pipe_and_status_last(self):
        text = "## Items\n\n| id | status\n|---|---\n| A1 | todo\n| A2 | todo |\n"
        self.assertEqual(plans.set_item_statuses(text, {"A1": "done", "A2": "doing"}),
                         "## Items\n\n| id | status\n|---|---\n| A1 | done\n| A2 | doing |\n")

    def test_an_id_twice_in_the_table_refuses(self):
        text = self.TEXT.replace("| A2 |", "| A1 |")
        with self.assertRaisesRegex(plans.PlanError, "'A1' is in the Items table 2 times"):
            plans.set_item_statuses(text, {"A1": "done"})


class RecordCommandTests(Kit):
    def test_items_and_line_are_written(self):
        code, out = self.factory("record", "--plan", "fin", "A1 accepted", "--item", "A1", "--status", "done",
                                 "--item", "A2", "--status", "doing")
        self.assertEqual(code, 0, out)
        text = self.note.read_text()
        self.assertIn("| A1 | composite | - | done |", text)
        self.assertIn("| A2 | composite | A1 | doing |", text)
        last = (self.control / "DECISIONS.md").read_text().splitlines()[-1]
        self.assertRegex(last, r"^- \d{4}-\d\d-\d\d \d\d:\d\d A1 accepted$")

    def test_plan_may_be_left_out_with_one_controlled_plan_and_text_alone_appends(self):
        code, out = self.factory("record", "a ruling")
        self.assertEqual(code, 0, out)
        self.assertTrue((self.control / "DECISIONS.md").read_text().endswith(" a ruling\n"))

    def test_any_bad_item_writes_nothing(self):
        before = (self.note.read_bytes(), (self.control / "DECISIONS.md").read_bytes())
        for argv in (("ok", "--item", "A1", "--status", "done", "--item", "Z9", "--status", "done"),
                     ("two\nlines", "--item", "A1", "--status", "done"),
                     ("ok", "--item", "A1", "--status", "done", "--item", "A1", "--status", "todo")):
            with self.subTest(argv=argv):
                code, out = self.factory("record", *argv)
                self.assertEqual(code, 1, out)
                self.assertIn("REFUSED: nothing was written", out)
                self.assertEqual((self.note.read_bytes(), (self.control / "DECISIONS.md").read_bytes()), before)

    def test_a_decisions_file_that_cannot_be_written_puts_the_note_back(self):
        before = self.note.read_bytes()
        (self.control / "DECISIONS.md").chmod(0o444)
        self.addCleanup((self.control / "DECISIONS.md").chmod, 0o644)
        code, out = self.factory("record", "x", "--item", "A1", "--status", "done")
        self.assertEqual(code, 1, out)
        self.assertIn("the plan note is as it was", out)
        self.assertEqual(self.note.read_bytes(), before)

    def test_unpaired_item_is_a_usage_error(self):
        code, out = self.factory("record", "x", "--item", "A1")
        self.assertEqual(code, 2, out)

    def test_dry_run_prints_the_row_and_line_and_writes_nothing(self):
        before = self.snapshot_files()
        code, out = self.factory("record", "A1 accepted", "--item", "A1", "--status", "done", "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("would set", out)
        self.assertIn("| A1 | composite | - | done |", out)
        self.assertIn("would append", out)
        self.assertEqual(self.snapshot_files(), before)


class SessionRecordTests(Kit):
    def setUp(self):
        super().setUp()
        self.wt = self.worktree("composite", "sprint1")
        (self.control / "status" / "tst-a.md").write_text("session: tst-a\nphase: 2\n")

    def test_a_record_is_derived_from_a_live_worker_tmux_session(self):
        self.add_tmux("claude-tst-a", self.wt, created=1_700_000_000)
        res = records.resolve(self.cfg, "tst-a")
        self.assertTrue(res.derived)
        r = res.record
        self.assertEqual((r.plan, r.repo, r.branch, r.worktree, r.started, r.origin, r.tmux),
                         ("fin", "composite", "sprint1", str(self.wt), 1_700_000_000.0, "derived", "claude-tst-a"))
        self.assertEqual(r.brief, str(self.control / "briefs" / "sprint1.md"))
        self.assertFalse(records.record_path(self.cfg, "tst-a").exists(), "deriving writes nothing")

    def test_factory_plan_in_the_tmux_environment_names_the_plan(self):
        (self.control / "status" / "tst-a.md").unlink()
        self.add_tmux("claude-tst-a", self.wt, env={"FACTORY_ROLE": "worker", "FACTORY_PLAN": "fin"})
        self.assertEqual(records.resolve(self.cfg, "tst-a").plan.short_name, "fin")

    def test_factory_plan_naming_no_plan_is_a_session_error(self):
        self.add_tmux("claude-tst-a", self.wt, env={"FACTORY_ROLE": "worker", "FACTORY_PLAN": "gone"})
        with self.assertRaisesRegex(records.SessionError, "session tst-a: no single controlled plan matches 'gone'"):
            records.resolve(self.cfg, "tst-a")

    def test_no_plan_holding_the_status_file_refuses(self):
        (self.control / "status" / "tst-a.md").unlink()
        self.add_tmux("claude-tst-a", self.wt)
        with self.assertRaisesRegex(records.SessionError, "0 controlled plans hold status/tst-a.md"):
            records.resolve(self.cfg, "tst-a")

    def test_an_owner_session_is_not_derived(self):
        self.add_tmux("claude-tst-a", self.wt, env={})
        with self.assertRaisesRegex(records.SessionError, "not control's"):
            records.resolve(self.cfg, "tst-a")

    def test_no_record_and_no_tmux_session_refuses(self):
        with self.assertRaisesRegex(records.SessionError, "no record .* and no tmux session claude-tst-a"):
            records.resolve(self.cfg, "tst-a")

    def test_a_saved_record_wins(self):
        rec = records.Record("tst-a", "fin", "composite", str(self.wt), "sprint1", "/b.md", None, "claude-tst-a",
                             5.0, "launch")
        records.save(self.cfg, rec)
        res = records.resolve(self.cfg, "tst-a")
        self.assertFalse(res.derived)
        self.assertEqual(res.record, rec)

    def test_closing_a_status_file_keeps_its_other_lines(self):
        p = self.control / "status" / "tst-a.md"
        p.write_text("session: tst-a   task: t   updated: 2026-12-19 09:00\nphase: 4\ndoing: x\n"
                     "waiting on: agent\nlast gate: g\nask: which?\n")
        records.close_status(p)
        lines = p.read_text().splitlines()
        self.assertRegex(lines[0], r"^session: tst-a   task: t   updated: \d{4}-\d\d-\d\d \d\d:\d\d$")
        self.assertNotIn("09:00", lines[0])
        self.assertEqual(lines[1:], ["phase: done", "doing: x", "waiting on: nothing", "last gate: g", "ask: none"])
        self.assertTrue(records.is_closed(p))


class StepRunnerTests(Kit):
    def setUp(self):
        super().setUp()
        p = mock.patch("sys.stdout", io.StringIO())
        p.start()
        self.addCleanup(p.stop)

    def proc(self, key: str, dry_run: bool = False) -> steps.Procedure:
        """A procedure for commit `key` (padded to look like a sha) with the journal j.json."""
        p = steps.Procedure("t", dry_run)
        full = key.ljust(40, "0")
        if not p.open_journal(self.root / "j.json", full):
            p.key = full
        return p

    def test_a_journal_is_found_by_a_prefix_of_its_commit(self):
        log = []
        self.proc("k1").run(self.steps(log, fail_at="b"))
        p = steps.Procedure("t", False)
        self.assertTrue(p.open_journal(self.root / "j.json", "k100000"))
        self.assertFalse(p.refused)
        self.assertEqual(p.key, "k1".ljust(40, "0"))

    def steps(self, log: list, fail_at: str | None = None, done: set = frozenset()):
        def run(i):
            def f():
                if i == fail_at:
                    raise steps.Failed("it broke")
                log.append(i)
                return f"ran {i}"
            return f
        return [steps.Step(i, f"step {i}", f"cmd {i}", run(i), (lambda i=i: "found" if i in done else None))
                for i in ("a", "b", "c")]

    def test_a_failed_check_refuses_before_any_step(self):
        log = []
        p = self.proc("k1")
        p.check(True, "fine")
        p.check(False, "broken")
        self.assertEqual(p.run(self.steps(log)), steps.REFUSED)
        self.assertEqual(log, [])
        self.assertFalse((self.root / "j.json").exists())

    def test_a_rerun_resumes_after_the_failed_step(self):
        log = []
        self.assertEqual(self.proc("k1").run(self.steps(log, fail_at="b")), steps.REFUSED)
        self.assertEqual(log, ["a"])
        self.assertEqual(self.proc("k1").run(self.steps(log)), steps.DONE)
        self.assertEqual(log, ["a", "b", "c"])

    def test_a_step_found_done_is_not_run(self):
        log = []
        self.assertEqual(self.proc("k1").run(self.steps(log, done={"b"})), 0)
        self.assertEqual(log, ["a", "c"])

    def test_a_timeout_in_a_step_is_a_failed_step(self):
        log = []
        s = self.steps(log)

        def slow():
            raise subprocess.TimeoutExpired(["gh"], 120)
        s[1].run = slow
        self.assertEqual(self.proc("k1").run(s), steps.REFUSED)
        self.assertEqual(list(json.loads((self.root / "j.json").read_text())["steps"]), ["a"])

    def test_a_journal_for_another_key_refuses(self):
        log = []
        self.proc("k1").run(self.steps(log, fail_at="b"))
        p = self.proc("k2")
        self.assertEqual(p.run(self.steps(log)), steps.REFUSED)
        self.assertEqual(log, ["a"])

    def test_dry_run_runs_nothing_and_writes_no_journal(self):
        log, j = [], self.root / "j.json"
        self.assertEqual(self.proc("k1", dry_run=True).run(self.steps(log)), steps.DONE)
        self.assertEqual(log, [])
        self.assertFalse(j.exists())

    def test_waiting_keeps_progress_and_exits_3(self):
        log, j = [], self.root / "j.json"

        def wait():
            raise steps.Waiting("CI pending")
        s = self.steps(log)
        s[1].run = wait
        self.assertEqual(self.proc("k1").run(s), steps.WAITING)
        self.assertEqual(list(json.loads(j.read_text())["steps"]), ["a"])


class ReportTests(Kit):
    def test_the_last_control_session_text_of_the_newest_transcript(self):
        wt = self.root / "some" / "tree.x"
        old = self.write_report(wt, "Control session: HANDOFF READY abc1234", "old")
        os.utime(old, (1, 1))
        t = self.write_report(wt, "Control session: READY FOR ACCEPT 0123456789ab", "new")
        self.write_report(wt, "no mark here", "new")
        rep = report.find(self.cfg, "tst-a", wt)
        self.assertEqual(rep.transcript, t)
        self.assertEqual(report.names(rep, "READY FOR ACCEPT", "0123456789abcdef"), "0123456789ab")
        self.assertIsNone(report.names(rep, "READY FOR ACCEPT", "0123456700000000"))
        self.assertIsNone(report.names(rep, "HANDOFF READY", "0123456789abcdef"))

    def test_a_six_digit_prefix_does_not_count(self):
        t = self.write_report(self.root / "w", "Control session: READY FOR ACCEPT `012345`")
        self.assertIsNone(report.names(report.last_report(t), "READY FOR ACCEPT", "0123456789"))

    def test_the_heartbeat_names_the_transcript(self):
        t = self.write_report(self.root / "elsewhere", "Control session: BATCH DONE")
        (self.cfg.beats_dir).mkdir(parents=True)
        (self.cfg.beats_dir / "tst-a.json").write_text(json.dumps({"transcript": str(t)}))
        self.assertEqual(report.find(self.cfg, "tst-a", self.root / "w").transcript, t)

    def test_the_command_prints_path_time_and_text(self):
        wt = self.worktree("composite", "sprint1")
        self.add_tmux("claude-tst-a", wt)
        (self.control / "status" / "tst-a.md").write_text("phase: 1\n")
        t = self.write_report(wt, "Control session: READY FOR ACCEPT abcdef1\nmore")
        code, out = self.factory("report", "tst-a")
        self.assertEqual(code, 0, out)
        self.assertEqual(out.splitlines()[:3], [str(t), "2026-12-19T10:00:00Z",
                                               "Control session: READY FOR ACCEPT abcdef1"])

    def test_no_report_is_exit_1(self):
        wt = self.worktree("composite", "sprint1")
        self.add_tmux("claude-tst-a", wt)
        (self.control / "status" / "tst-a.md").write_text("phase: 1\n")
        code, out = self.factory("report", "tst-a")
        self.assertEqual(code, 1, out)
        self.assertIn("no report", out)


if __name__ == "__main__":
    unittest.main()
