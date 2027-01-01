"""land: the whole landing for a local-gates repo and a CI-required one (pending, pass, fail, missing,
timeout and resume), every check refusing with nothing changed, overrides, resuming, dry runs."""

from __future__ import annotations

import json
import os
import subprocess
import time
import unittest
from pathlib import Path
from unittest import mock

from factory import briefs, entries, landing, records
from factory.tests._kit import Kit
from factory.tests._support import TOOLS
from factory.tests.test_goldens import golden

PASS = [{"name": "lint + typecheck + test", "state": "SUCCESS", "bucket": "pass"}]
PENDING = [{"name": "lint + typecheck + test", "state": "IN_PROGRESS", "bucket": "pending"}]
FIXTURES = Path(__file__).parent / "fixtures"
RIG_RED = json.loads((FIXTURES / "forge-pr-132-checks.json").read_text())
"""Recorded from forge PR #132 (`gh pr checks 132 --json name,state,bucket,workflow`): the summary passed, the job
"kafka integration rig" failed, and the Datasets matrix was skipped. It landed."""
GREEN = json.loads((FIXTURES / "forge-pr-136-checks.json").read_text())
"""Recorded from forge PR #136: every check passed but the skipped Datasets matrix."""


def changed(checks: list[dict], name: str, state: str, bucket: str) -> list[dict]:
    return [{**c, "state": state, "bucket": bucket} if c["name"] == name else c for c in checks]


class Landing(Kit):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(landing, "CI_POLL_S", 0)
        p.start()
        self.addCleanup(p.stop)

    def prepare(self, repo: str, branch: str, name: str, files: dict[str, str], allowed: str | None) -> str:
        self.wt = self.worktree(repo, branch)
        self.sha = self.commit(self.wt, files)
        self.name, self.branch, self.repo = name, branch, repo
        self.add_tmux(f"claude-{name}", self.wt)
        self.status = self.control / "status" / f"{name}.md"
        self.status.write_text(f"session: {name}   updated: 2026-12-19 09:00\nphase: 9\nwaiting on: control\nask: none\n")
        if allowed is not None:
            (self.control / "allowed" / f"{branch}.toml").write_text(allowed)
        self.report_text = (f"Control session: READY FOR ACCEPT {self.sha[:9]}\n\nFindings: one small finding fixed.\n"
                            "Visible to authors and consumers: none")
        self.write_report(self.wt, self.report_text)
        self.use_gh_origin(repo)
        self.told = self.done_entry(f"landing:{name}")["id"]
        return self.sha

    def gate_run(self, series: str = "make test", **kw) -> None:
        rec = {"v": 1, "kind": "run", "series": series, "commit": self.sha, "exit": 0, "killed": False,
               "crash": None, "wall_s": 1320.0, "end": time.time() - 60, **kw}
        with open(self.cfg.timing_log, "a") as f:
            f.write(json.dumps(rec) + "\n")

    def land(self, *extra: str, sha: str | None = None) -> tuple[int, str]:
        return self.factory("land", self.name, sha or self.sha[:9], "--title", "Sprint one", *extra)

    def decisions(self) -> list[str]:
        return (self.control / "DECISIONS.md").read_text().splitlines()

    def assert_landed(self, code: int, out: str) -> None:
        self.assertEqual(code, 0, out)
        main = self.repos[self.repo]
        origin_main = self.git(self.origin(self.repo), "rev-parse", "refs/heads/main")
        self.assertEqual(self.git(main, "rev-parse", "HEAD"), origin_main)
        self.git(self.origin(self.repo), "merge-base", "--is-ancestor", self.sha, "main")  # raises if not merged
        self.assertNotIn(f"claude-{self.name}", self.tmux_state())
        self.assertTrue(records.is_closed(self.status))
        self.assertFalse(self.wt.exists())
        self.assertEqual(self.git(self.origin(self.repo), "branch", "--list", self.branch), "")
        self.assertIsNotNone(records.load(self.cfg, self.name).ended)


class LocalGatesTests(Landing):
    def setUp(self):
        super().setUp()
        main = self.repos["composite"]
        self.commit(main, {"docs/sprints/other/spec.md": "an earlier sprint's spec, on main\n"})
        self.git(main, "push", "-q", "origin", "main")
        self.prepare("composite", "sprint1", "tst-a",
                     {"tests/goldens/worlds/a.json": golden(w__tables__firings__rows=8),
                      "docs/sprints/sprint1/spec.md": "spec\n", "docs/sprints/sprint1/phases/p1.md": "p1\n",
                      "docs/sprints/other/more.md": "this branch's note in that folder\n"},
                     'repo = "composite"\n[[move]]\ncause = "settle"\npaths = ["tests/goldens/worlds/a.json"]\n')

    def test_the_whole_landing_on_local_gates(self):
        self.gate_run()
        code, out = self.land()
        self.assert_landed(code, out)
        main = self.git(self.repos["composite"], "rev-parse", "HEAD")
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(time.time() - 60))
        self.assertTrue(self.decisions()[-1].endswith(
            f"COMPOSITE PR #1 (sprint1, session tst-a) MERGED on local gates (make test at {self.sha[:9]}: 22 min, "
            f"{when}); main {main[:9]}"), self.decisions()[-1])
        self.assertIn(f"check  ok    local gate make test at {self.sha[:9]}: 22 min", out)
        pr = self.gh_state()["prs"][0]
        self.assertEqual((pr["base"], pr["head"], pr["title"], pr["body"]),
                         ("main", "sprint1", "Sprint one", self.report_text))
        self.assertFalse([c for c in self.calls("gh") if c[2] == "checks"], "no CI step for a local repo")
        merge = next(c for c in self.calls("gh") if c[2] == "merge")
        self.assertEqual(merge[3:], ["1", "--merge", "--match-head-commit", self.sha])
        self.assertIn("left to control:", out)
        self.assertIn("    Findings: one small finding fixed.", out)
        self.assertIn("factory record --plan fin --item A1 --status done", out)

    def test_builders_it_started_are_ended_first(self):
        self.gate_run()
        records.save(self.cfg, records.Record("tst-step", "fin", "composite", str(self.wt), "s", "/b", None, "claude-tst-step",
                                              1.0, "launch", lead="tst-a"))
        self.add_tmux("claude-tst-step", self.wt)
        code, out = self.land()
        self.assertEqual(code, 1, out)
        self.assertIn("tst-a still has sessions of its own: tst-step", out)
        self.assertEqual(self.gh_state()["prs"], [], "nothing was done")
        self.assertEqual(self.factory("end", "tst-step")[0], 0)
        self.assert_landed(*self.land())

    def remove(self, *paths: str, also: dict[str, str] | None = None) -> str:
        self.git(self.wt, "rm", "-q", "-r", *paths)
        return self.commit(self.wt, also or {}, "remove the sprint folder")

    def test_a_descendant_that_only_removes_the_sprint_folder_lands(self):
        self.gate_run()
        r1 = self.remove("docs/sprints/sprint1/phases")
        r2 = self.remove("docs/sprints/sprint1")
        code, out = self.land()
        self.assertIn(f"check  ok    tip {r2[:9]} is {self.sha[:9]} plus only the removal of docs/sprints/sprint1/, "
                      f"a sprint folder the branch added: {r1[:9]}, {r2[:9]}", out)
        self.assert_landed(code, out)
        self.assertIn(r2, self.git(self.origin("composite"), "rev-list", "--parents", "-n", "1", "main"))
        merge = next(c for c in self.calls("gh") if c[2] == "merge")
        self.assertEqual(merge[-1], r2, "the merge is pinned to the landed tip")
        line = self.decisions()[-1]
        self.assertIn(f"local gates (make test at {self.sha[:9]}:", line)
        self.assertIn(f"; landed {r2[:9]}: {self.sha[:9]} plus only the removal of docs/sprints/sprint1/ "
                      f"({r1[:9]}, {r2[:9]})", line)

    def test_a_removal_with_any_other_change_refuses(self):
        self.gate_run()
        self.remove("docs/sprints/sprint1", also={"README": "changed\n"})
        self.assert_refused("adds or changes README")

    def test_a_change_after_the_removal_refuses(self):
        self.gate_run()
        self.remove("docs/sprints/sprint1")
        self.commit(self.wt, {"docs/sprints/sprint1/late.md": "x\n"})
        self.assert_refused("adds or changes docs/sprints/sprint1/late.md")

    def test_removing_a_sprint_folder_main_already_had_refuses(self):
        self.gate_run()
        r = self.remove("docs/sprints/other/more.md")
        base = self.git(self.wt, "merge-base", "main", self.sha)
        self.assert_refused(f"nor {self.sha[:9]} plus only the removal of a sprint folder the branch added "
                            f"({r[:9]} deletes docs/sprints/other/more.md: docs/sprints/other/ was on main before "
                            f"the branch ({base[:9]}))")

    def test_removing_a_second_folder_refuses(self):
        self.commit(self.wt, {"docs/sprints/sprint1b/spec.md": "a second folder of this branch\n"})
        self.sha = self.git(self.wt, "rev-parse", "HEAD")
        self.write_report(self.wt, f"Control session: READY FOR ACCEPT {self.sha[:9]}")
        self.gate_run()
        self.remove("docs/sprints/sprint1")
        r = self.remove("docs/sprints/sprint1b")
        self.assert_refused(f"({r[:9]} deletes docs/sprints/sprint1b/spec.md: a second folder besides "
                            "docs/sprints/sprint1/)")

    def test_a_deletion_outside_a_sprint_folder_refuses(self):
        self.commit(self.wt, {"docs/sprints/index.md": "sprints\n"})
        self.sha = self.git(self.wt, "rev-parse", "HEAD")
        self.write_report(self.wt, f"Control session: READY FOR ACCEPT {self.sha[:9]}")
        self.gate_run()
        r = self.remove("docs/sprints/index.md")
        self.assert_refused(f"({r[:9]} deletes docs/sprints/index.md, outside a sprint folder)")

    def test_a_later_report_of_the_folder_removal_does_not_hide_the_accept(self):
        # dates-b, 2026-12-19 22:52: the accept report, then control's request answered in a report of its own.
        self.gate_run()
        r = self.remove("docs/sprints/sprint1")
        note = (f"Control session: sprint folder removed in {r[:9]}, the tree is clean, `~/.cache/schedules` is "
                "deleted, and my status file reads done.")
        self.write_report(self.wt, note, at="2026-12-20T02:52:07.375Z")
        code, out = self.land()
        self.assertIn(f"check  ok    report (2026-12-19T10:00:00Z) says READY FOR ACCEPT {self.sha[:9]}; 1 later "
                      f"report, the last (2026-12-20T02:52:07.375Z): \"{note[:100]}\"", out)
        self.assert_landed(code, out)
        self.assertEqual(self.gh_state()["prs"][0]["body"], self.report_text, "the accept report is the PR's body")
        self.assertIn("    Findings: one small finding fixed.", out)

    def test_dry_run_changes_nothing_and_says_what_is_left(self):
        self.gate_run()
        before = self.snapshot_files()
        code, out = self.land("--dry-run")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.snapshot_files(), before)
        self.assertEqual(self.changing_calls(), [])
        self.assertIn(f"gh pr merge <n> --merge --match-head-commit {self.sha}", out)
        self.assertIn("left to control:", out)

    def assert_refused(self, words: str, *extra: str, sha: str | None = None):
        before = self.snapshot_files()
        code, out = self.land(*extra, sha=sha)
        self.assertEqual(code, 1, out)
        self.assertIn(words, out)
        self.assertIn("REFUSED", out)
        self.assertEqual(self.snapshot_files(), before)
        self.assertEqual(self.changing_calls(), [])

    def test_no_passing_make_test_at_the_sha_refuses(self):
        self.gate_run(exit=1)
        self.gate_run(killed=True, exit=None)
        self.gate_run(commit="0" * 40)
        self.gate_run(series="make test-fixtures")
        self.gate_run(crash="the kernel's OOM killer killed python at 5.0 GiB", exit=137)
        self.assert_refused(f"local gate make test: no passing run (exit 0, not killed) at {self.sha[:9]}")

    def test_an_override_lands_without_the_gate_and_the_line_says_so(self):
        code, out = self.land("--override", "make test ran on the merge commit")
        self.assert_landed(code, out)
        self.assertIn(f"local gates (make test: no passing run at {self.sha[:9]})", self.decisions()[-1])
        self.assertTrue(self.decisions()[-1].endswith("; make test overridden: make test ran on the merge commit"))

    def test_a_golden_move_not_allowed_refuses_and_an_override_records_it(self):
        self.gate_run()
        (self.control / "allowed" / "sprint1.toml").write_text('repo = "composite"\n')
        self.assert_refused("check-goldens exit 1: 1 moves not allowed (tests/goldens/worlds/a.json w/tables/firings/rows)")
        code, out = self.land("--override", "owner accepted the move")
        self.assert_landed(code, out)
        self.assertTrue(self.decisions()[-1].endswith("; golden check overridden: owner accepted the move"))

    def test_no_allowed_file_refuses_a_repo_with_goldens(self):
        self.gate_run()
        (self.control / "allowed" / "sprint1.toml").unlink()
        self.assert_refused(f"check-goldens exit 2: no allowed file {self.control / 'allowed' / 'sprint1.toml'}")

    def test_each_check_refuses_with_nothing_changed(self):
        self.gate_run()
        with mock.patch.dict(os.environ, {"FACTORY_ROLE": "worker"}):
            self.assert_refused("a worker session may not land")
        self.assert_refused("not 0000000", sha="0000000")
        (self.wt / "stray").write_text("x")
        self.assert_refused("worktree is not clean")
        (self.wt / "stray").unlink()
        self.write_report(self.wt, f"Control session: HANDOFF READY {self.sha[:9]}", "s2")  # a newer transcript
        self.assert_refused(f"no report says READY FOR ACCEPT {self.sha[:9]}; the last (2026-12-19T10:00:00Z): "
                            f"\"Control session: HANDOFF READY {self.sha[:9]}\"")
        self.write_report(self.wt, self.report_text, "s2")
        (self.repos["composite"] / "junk").write_text("x")
        self.assert_refused("main checkout")
        (self.repos["composite"] / "junk").unlink()
        st = self.tmux_state()
        st["claude-tst-a"]["env"] = {"FACTORY_ROLE": "worker", "FACTORY_PLAN": "fin"}
        records.save(self.cfg, records.resolve(self.cfg, "tst-a").record)
        st["claude-tst-a"]["env"] = {}
        (self.root / "tmux.json").write_text(json.dumps({"sessions": st}))
        self.assert_refused("is not control's: stop it by hand")

    def test_an_empty_title_refuses(self):
        self.gate_run()
        before = self.snapshot_files()
        code, out = self.factory("land", "tst-a", self.sha[:9], "--title", " ")
        self.assertEqual(code, 1, out)
        self.assertIn("--title is empty", out)
        self.assertEqual(self.snapshot_files(), before)

    def test_a_failed_merge_resumes_on_rerun(self):
        self.gate_run()
        self.set_gh(fail="pr merge")
        code, out = self.land()
        self.assertEqual(code, 1, out)
        self.assertIn("FAILED", out)
        self.assertTrue(self.wt.exists())
        self.set_gh(fail=None)
        code, out = self.land()
        self.assertIn("resuming", out)
        self.assert_landed(code, out)
        self.assertEqual(len([c for c in self.calls("gh") if c[2] == "create"]), 1)

    def test_a_resumed_landing_still_takes_the_accept_report_for_the_pr(self):
        self.gate_run()
        self.set_gh(fail="pr create")
        self.assertEqual(self.land()[0], 1)
        self.write_report(self.wt, "Control session: the PR step failed; nothing else changed.")
        self.set_gh(fail=None)
        code, out = self.land()
        self.assertIn("resuming", out)
        self.assert_landed(code, out)
        self.assertEqual(self.gh_state()["prs"][0]["body"], self.report_text)
        self.assertIn("    Findings: one small finding fixed.", out)

    def test_a_rerun_after_the_worktree_is_gone_finishes(self):
        self.gate_run()
        decisions = self.control / "DECISIONS.md"
        decisions.chmod(0o444)
        code, out = self.land()
        decisions.chmod(0o644)
        self.assertEqual(code, 1, out)
        self.assertIn("FAILED", out)
        self.assertFalse(self.wt.exists(), "the steps up to the last ran")
        code, out = self.land()
        self.assert_landed(code, out)
        self.assertEqual(len([l for l in self.decisions() if "PR #1 (sprint1, session tst-a)" in l]), 1)

    def test_a_journal_for_another_commit_refuses(self):
        self.gate_run()
        self.set_gh(fail="pr merge")
        self.land()
        self.set_gh(fail=None)
        other = self.commit(self.wt, {"more": "y\n"})
        self.write_report(self.wt, f"Control session: READY FOR ACCEPT {other[:9]}")
        code, out = self.factory("land", "tst-a", other[:9], "--title", "t")
        self.assertEqual(code, 1, out)
        self.assertIn(f"is for {self.sha[:12]}, not {other[:9]}", out)

    def test_an_open_pr_for_the_branch_is_reused(self):
        self.gate_run()
        self.git(self.wt, "push", "-q", "origin", "sprint1")
        self.set_gh(prs=[{"number": 7, "head": "sprint1", "base": "main", "title": "x", "body": "", "state": "OPEN",
                          "headRefOid": self.sha, "mergeCommit": None}])
        code, out = self.land()
        self.assert_landed(code, out)
        self.assertIn("already done: PR #7 (open) for sprint1", out)
        self.assertFalse([c for c in self.calls("gh") if c[2] == "create"])
        self.assertIn("COMPOSITE PR #7 (sprint1, session tst-a)", self.decisions()[-1])


class EntryTests(Landing):
    """A landing needs an entry (docs/sprints/center/k3-entries.md), and its number reaches the entry's sources."""

    def setUp(self):
        super().setUp()
        self.prepare("composite", "sprint1", "tst-a", {"src.py": "x\n"}, 'repo = "composite"\n')
        self.gate_run()

    def listed(self, *argv: str) -> dict:
        code, out = self.entry("list", *argv)
        self.assertEqual(code, 0, out)
        return out

    def merged_at(self) -> float:
        return float(self.git(self.repos["composite"], "show", "-s", "--format=%ct", "origin/main"))

    def test_a_landing_without_an_entry_refuses_and_the_command_it_prints_works(self):
        self.entry("withdraw", self.told, "written by mistake")
        before = self.snapshot_files()
        code, out = self.land("--override", "no time")
        self.assertEqual(code, 1, out)
        self.assertIn("check  FAIL  no entry names this landing (landing:tst-a)", out)
        self.assertIn("factory entry set <id> --state <state> --source landing:tst-a", out)
        self.assertEqual((self.snapshot_files(), self.changing_calls()), (before, []))
        printed = out[out.index("factory entry add"):out.index("or, when it settles")]
        run = lambda text: subprocess.run(["bash", "-c", f'factory() {{ python3 -m factory "$@"; }}\n{text}'], cwd=TOOLS,
                                          env=self.env(), capture_output=True, text=True)
        self.assertIn("title is still '...'", run(printed).stderr)
        r = run(printed.replace('"..."', '"Queues empty in order"'))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assert_landed(*self.land())

    def test_the_number_takes_the_landings_place_and_the_entry_counts_from_the_merge(self):
        self.assertEqual([e["id"] for e in self.listed()["waiting"]], [self.told])
        self.assertEqual(self.listed()["entries"], [])
        code, out = self.land()
        self.assert_landed(code, out)
        self.assertIn(f"check  ok    entry {self.told} names this landing", out)
        self.assertIn(f"{self.told}: pr:composite#1", out)
        found = self.listed()
        self.assertEqual(found["waiting"], [])
        self.assertEqual(found["entries"][0]["sources"], ["pr:composite#1"])
        self.assertEqual(briefs.when(found["entries"][0]["at"]).timestamp(), self.merged_at())

    def test_a_problem_it_settles_stays_open_until_the_merge(self):
        self.entry("withdraw", self.told, "the problem's entry tells it")
        _, out = self.entry("add", given={"kind": "problem", "what": "A queue served people twice.", "cost": "A day.",
                                          "again": "Yes, until it is fixed.", "state": "in_progress",
                                          "sources": ["ruling:2026-12-23 07:12"]})
        ident, at = out["entry"]["id"], out["entry"]["at"]
        code, out = self.entry("set", ident, "--file", "-", "--state", "handled", "--source", "landing:tst-a",
                               given={"again": "No."})
        self.assertEqual(code, 0, out)
        p = self.listed("--open")["entries"][0]
        self.assertEqual((p["state"], p["again"], p["at"], p["open"]),
                         ("in_progress", "Yes, until it is fixed.", at, True))
        self.entry("set", ident, "--file", "-", given={"cost": "Two days."})  # a correction while it waits is not lost
        self.assert_landed(*self.land())
        self.assertEqual(self.listed("--open")["entries"], [])
        p = self.listed()["entries"][0]
        self.assertEqual((p["state"], p["again"], p["cost"], p["sources"]),
                         ("handled", "No.", "Two days.", ["ruling:2026-12-23 07:12", "pr:composite#1"]))
        self.assertEqual(p["changes"][-1]["was"]["state"], "in_progress")
        self.assertNotIn("on_landing", p)

    def test_a_step_it_settles_leaves_the_road_at_the_merge_and_one_that_stays_ahead_tells_no_landing(self):
        self.entry("withdraw", self.told, "the step tells it")
        ident = self.entry("add", given={"kind": "step", "what": "Queues empty in order", "state": "now", "session": "tst-a",
                                         "sources": ["ruling:2026-12-23 07:12"]})[1]["entry"]["id"]
        self.entry("set", ident, "--source", "landing:tst-a")
        code, out = self.land()
        self.assertEqual(code, 1)
        self.assertIn(f"check  FAIL  {ident} names this landing, but stays a step ahead", out)
        self.entry("set", ident, "--state", "done", "--source", "landing:tst-a")
        self.assertEqual([(e["id"], e["state"], e["place"]) for e in self.listed("--open")["entries"]], [(ident, "now", 1)])
        self.assert_landed(*self.land())
        self.assertEqual(self.listed("--open")["entries"], [])
        (e,) = self.listed()["entries"]
        self.assertEqual((e["state"], e["sources"], "place" in e), ("done", ["ruling:2026-12-23 07:12", "pr:composite#1"], False))

    def test_a_step_that_is_done_names_its_landing(self):
        self.entry("withdraw", self.told, "the step tells it")
        code, out = self.entry("add", given={"kind": "step", "what": "Queues empty in order", "state": "done", "sources": ["landing:tst-a"]})
        self.assertEqual((code, "place" in self.listed()["waiting"][0]), (0, False))
        self.assert_landed(*self.land())

    def test_a_change_that_waits_can_be_called_off(self):
        _, out = self.entry("add", given={"kind": "problem", "what": "It is slow.", "cost": "Time.", "again": "Yes.",
                                          "state": "not_started", "sources": ["report:tst-a"]})
        ident = out["entry"]["id"]
        self.entry("set", ident, "--state", "handled", "--source", "landing:tst-a")
        code, out = self.entry("set", ident, "--file", "-", given={"on_landing": None})
        self.assertEqual((code, "on_landing" in out["entry"]), (0, False))
        self.assert_landed(*self.land())
        self.assertEqual([e["id"] for e in self.listed("--open")["entries"]], [ident])

    def test_more_can_be_said_while_a_change_waits(self):
        _, out = self.entry("add", given={"kind": "problem", "what": "It is slow.", "cost": "Time.", "again": "Yes.",
                                          "state": "in_progress", "sources": ["report:tst-a"]})
        ident = out["entry"]["id"]
        self.entry("set", ident, "--state", "handled", "--source", "landing:tst-a")
        self.entry("set", ident, "--file", "-", "--source", "landing:tst-a", given={"again": "No."})
        self.assert_landed(*self.land())
        p = next(e for e in self.listed()["entries"] if e["id"] == ident)
        self.assertEqual((p["state"], p["again"], p["sources"]), ("handled", "No.", ["report:tst-a", "pr:composite#1"]))

    def problem(self) -> str:
        code, out = self.entry("add", given={"kind": "problem", "what": "It is slow.", "cost": "Time.", "again": "Yes.",
                                             "state": "in_progress", "sources": ["report:tst-a"]})
        self.assertEqual(code, 0, out)
        return out["entry"]["id"]

    def get(self, ident: str) -> dict:
        return next(e for e in self.listed()["entries"] if e["id"] == ident)

    def test_a_change_that_names_two_landings_waits_for_both(self):
        self.add_tmux("claude-tst-b", self.worktree("composite", "sprint2"))
        (self.control / "status" / "tst-b.md").write_text("session: tst-b\n")
        ident = self.problem()
        self.entry("set", ident, "--state", "handled", "--source", "landing:tst-a")
        code, out = self.entry("set", ident, "--source", "landing:tst-b")
        self.assertEqual(code, 0, out)
        self.assert_landed(*self.land())
        p = self.get(ident)
        self.assertEqual((p["state"], p["on_landing"]["sources"]),
                         ("in_progress", ["report:tst-a", "pr:composite#1", "landing:tst-b"]))
        entries.settle(self.cfg, records.resolve(self.cfg, "tst-b").record, "pr:composite#2", time.time())
        p = self.get(ident)
        self.assertEqual((p["state"], p["sources"]), ("handled", ["report:tst-a", "pr:composite#1", "pr:composite#2"]))

    def test_a_later_word_is_not_overwritten_by_a_change_that_waited(self):
        ident = self.problem()
        self.entry("set", ident, "--file", "-", "--source", "landing:tst-a", given={"state": "handled", "again": "No."})
        self.entry("set", ident, "--file", "-", given={"state": "not_started", "again": "Yes, a second cause."})
        self.assert_landed(*self.land())
        p = self.get(ident)
        self.assertEqual((p["state"], p["again"], p["sources"]),
                         ("not_started", "Yes, a second cause.", ["report:tst-a", "pr:composite#1"]))

    def test_a_change_that_would_make_the_landed_entry_wrong_refuses(self):
        _, out = self.entry("add", given={"kind": "promise", "said": "It is fast.", "state": "not_done", "rows": [{"what": "A run", "now": "9 min"}],
                                          "proof": "reported", "sources": ["report:tst-a"]})
        ident = out["entry"]["id"]
        code, out = self.entry("set", ident, "--state", "kept", "--source", "landing:tst-a")
        self.assertEqual(code, 0, out)
        before = self.snapshot_files()
        code, out = self.entry("set", ident, "--file", "-", given={"rows": []})
        self.assertEqual((code, out["problems"][0]), (1, "after the landing it waits for: no rows: show one a reader recognises"))
        self.assertEqual(self.snapshot_files(), before)

    def test_no_entry_can_wait_for_a_landing_that_was_just_settled(self):
        rec = records.resolve(self.cfg, "tst-a").record
        entries.settle(self.cfg, rec, "pr:composite#1", time.time())  # land's next steps have not run
        given = {"kind": "done", "title": "More", "detail": "Of it.", "sources": ["landing:tst-a"]}
        code, out = self.entry("add", given=given)
        self.assertEqual(code, 1)
        self.assertIn("its work has landed", out["problems"][0])
        self.add_tmux("claude-tst-a", self.wt, created=int(time.time()) + 60)  # new work on a branch of that name
        self.assertEqual(self.entry("add", given=given)[0], 0)

    def test_a_landing_that_died_after_its_entries_does_not_ask_for_another(self):
        with mock.patch.object(landing.entries, "settle", side_effect=self.settle_then_die):
            with self.assertRaises(KeyboardInterrupt):
                self.land()
        code, out = self.land()
        self.assertIn("already done: the entries have it", out)
        self.assertNotIn("no entry names this landing", out)
        self.assert_landed(code, out)

    real_settle = staticmethod(entries.settle)

    def settle_then_die(self, *args):
        self.real_settle(*args)
        raise KeyboardInterrupt

    def test_an_entry_holds_when_the_work_goes_on_in_a_new_session(self):
        rec = records.resolve(self.cfg, "tst-a").record
        rec.ended = time.time()
        records.save(self.cfg, rec)
        tmux = {"claude-tst-b": self.tmux_state()["claude-tst-a"]}  # what relaunch leaves
        (self.root / "tmux.json").write_text(json.dumps({"sessions": tmux}))
        self.name, self.status = "tst-b", self.control / "status" / "tst-b.md"
        self.status.write_text("session: tst-b\nphase: 9\n")
        self.assertEqual(self.entry("set", self.told, "--file", "-", given={"detail": "Always."})[0], 0)
        code, out = self.land()
        self.assert_landed(code, out)
        self.assertIn(f"entry {self.told} names this landing", out)
        self.assertEqual(self.listed()["entries"][0]["sources"], ["pr:composite#1"])

    def test_a_resumed_landing_does_not_ask_again(self):
        self.set_gh(fail="pr merge")
        self.assertEqual(self.land()[0], 1)
        self.entry("withdraw", self.told, "to see whether it asks")
        self.set_gh(fail=None)
        code, out = self.land()
        self.assertIn("resuming", out)
        self.assertIn("no entry names this landing (it began before entries were asked for): add one with source "
                      "pr:composite#1", out)
        self.assert_landed(code, out)

    def test_after_the_landing_its_session_can_be_named_no_more(self):
        self.assert_landed(*self.land())
        code, out = self.entry("add", given={"kind": "done", "title": "More", "detail": "Of it.",
                                             "sources": ["landing:tst-a"]})
        self.assertEqual(code, 1)
        self.assertIn("landing:tst-a: its work has landed, or its worktree is gone: name the pull request", out["problems"][0])


class SprintNamedApartTests(Landing):
    """queue-b, 2026-12-20 09:28: branch leaving-a-queue-2 for sprint leaving-a-queue. The accept report, the
    session's re-said one naming the removal, then one naming the tip; control lands the accepted sha."""

    def test_the_removal_of_the_folder_the_branch_added_lands_and_the_line_names_it(self):
        sha = self.prepare("composite", "leaving-a-queue-2", "tst-q",
                           {"docs/sprints/leaving-a-queue/spec.md": "spec\n",
                            "docs/sprints/leaving-a-queue/state.yaml": "phase: 8\n", "code.py": "x = 1\n"},
                           'repo = "composite"\n')
        self.gate_run()
        self.git(self.wt, "rm", "-q", "-r", "docs/sprints/leaving-a-queue")
        tip = self.commit(self.wt, {}, "remove the sprint folder")
        self.write_report(self.wt, f"Control session: READY FOR ACCEPT {sha[:9]} (sprint folder removed in {tip[:9]})",
                          at="2026-12-20T14:26:35.455Z")
        self.write_report(self.wt, f"Control session: READY FOR ACCEPT {tip[:9]} ({sha[:9]} plus only the sprint "
                          "folder's removal)", at="2026-12-20T14:27:53.067Z")
        code, out = self.land()
        self.assertIn(f"check  ok    tip {tip[:9]} is {sha[:9]} plus only the removal of docs/sprints/leaving-a-queue/, "
                      f"a sprint folder the branch added: {tip[:9]}", out)
        self.assertIn(f"check  ok    report (2026-12-20T14:26:35.455Z) says READY FOR ACCEPT {sha[:9]}; 1 later "
                      "report, the last (2026-12-20T14:27:53.067Z)", out)
        self.assert_landed(code, out)
        self.assertTrue(self.decisions()[-1].endswith(
            f"; landed {tip[:9]}: {sha[:9]} plus only the removal of docs/sprints/leaving-a-queue/ ({tip[:9]})"),
            self.decisions()[-1])


class NoGoldensTests(Landing):
    def test_a_repo_with_no_goldens_lands_without_an_allowed_file(self):
        self.declare_no_goldens()
        self.prepare("composite", "sprint1", "tst-a", {"src.py": "x\n"}, None)
        self.gate_run()
        code, out = self.land()
        self.assert_landed(code, out)
        self.assertIn("check  ok    check-goldens: no goldens declared for composite (base ", out)


class RequiredCITests(Landing):
    def setUp(self):
        super().setUp()
        self.prepare("forge", "fsprint", "tst-f", {"src.py": "x\n"}, 'repo = "forge"\n')

    def wait(self, minutes: float) -> None:
        self.cfg_path.write_text(self.cfg_path.read_text().replace("ci_wait_min = 0.002", f"ci_wait_min = {minutes}"))

    def test_pending_then_pass_merges_on_green_ci(self):
        self.wait(1)
        self.set_gh(checks=["none", PENDING, PENDING, PASS])
        code, out = self.land()
        self.assert_landed(code, out)
        self.assertEqual(len([c for c in self.calls("gh") if c[2] == "checks"]), 4)
        self.assertIn("FORGE PR #1 (fsprint, session tst-f) MERGED on green CI (lint + typecheck + test and every other "
                      "check: 1 pass); main ",
                      self.decisions()[-1])
        self.assertNotIn("local gate", out, "a CI-required repo needs no timing-log run")

    def test_ci_still_pending_at_the_limit_exits_3_and_a_rerun_resumes(self):
        self.set_gh(checks=[PENDING])
        code, out = self.land()
        self.assertEqual(code, 3, out)
        self.assertIn("WAITING: CI still pending after 0.002 min (lint + typecheck + test pending)", out)
        self.assertTrue(self.wt.exists())
        self.assertFalse([c for c in self.calls("gh") if c[2] == "merge"])
        self.set_gh(checks=[PASS])
        code, out = self.land()
        self.assert_landed(code, out)

    def test_a_failed_check_exits_1_and_merges_nothing(self):
        self.set_gh(checks=[[{"name": "lint + typecheck + test", "state": "FAILURE", "bucket": "fail"}]])
        code, out = self.land()
        self.assertEqual(code, 1, out)
        self.assertIn("CI check failed: 'lint + typecheck + test': fail (FAILURE)", out)
        self.assertFalse([c for c in self.calls("gh") if c[2] == "merge"])

    def test_a_failed_job_outside_the_summary_stops_the_landing(self):
        self.set_gh(checks=[RIG_RED])
        code, out = self.land()
        self.assertEqual(code, 1, out)
        self.assertIn("CI check failed: 'kafka integration rig' (CI): fail (FAILURE)", out)
        self.assertFalse([c for c in self.calls("gh") if c[2] == "merge"])
        self.assertTrue(self.wt.exists())

    def test_a_check_still_running_is_waited_for_even_when_the_summary_passed(self):
        running = changed(GREEN, "kafka integration rig", "IN_PROGRESS", "pending")
        self.set_gh(checks=[running])
        code, out = self.land()
        self.assertEqual(code, 3, out)
        self.assertIn("CI still pending after 0.002 min (kafka integration rig pending)", out)
        self.assertFalse([c for c in self.calls("gh") if c[2] == "merge"])
        self.set_gh(checks=[changed(running, "list manifest entries", "CANCELLED", "cancel")])
        code, out = self.land()
        self.assertEqual(code, 1, out)
        self.assertIn("CI check failed: 'list manifest entries' (Datasets): cancel (CANCELLED)", out,
                      "a cancelled check is not a pass, and stops at once though another still runs")
        self.set_gh(checks=[GREEN])
        code, out = self.land()
        self.assertEqual(code, 0, out)

    def test_every_check_green_but_a_skipped_one_lands_and_the_line_says_so(self):
        self.set_gh(checks=[GREEN])
        code, out = self.land()
        self.assert_landed(code, out)
        self.assertIn("MERGED on green CI (lint + typecheck + test and every other check: 10 pass, 1 skipped "
                      "('matrix.name' (Datasets))); main ", self.decisions()[-1])

    def test_a_skipped_summary_is_not_a_pass(self):
        self.set_gh(checks=[changed(GREEN, "lint + typecheck + test", "SKIPPED", "skipping")])
        code, out = self.land()
        self.assertEqual(code, 1, out)
        self.assertIn("CI check 'lint + typecheck + test': skipping (SKIPPED)", out)

    def test_a_missing_summary_check_exits_1(self):
        self.set_gh(checks=[[{"name": "docs", "state": "SUCCESS", "bucket": "pass"}]])
        code, out = self.land()
        self.assertEqual(code, 1, out)
        self.assertIn("'lint + typecheck + test' is missing: docs finished without it", out)


class PassingRunTests(unittest.TestCase):
    def test_the_latest_passing_run_wins(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "t.jsonl"
            rows = [{"kind": "run", "series": "make test", "commit": "c", "exit": 0, "end": 10, "wall_s": 60},
                    {"kind": "run", "series": "make test", "commit": "c", "exit": 0, "end": 20, "wall_s": 120},
                    "not json"]
            log.write_text("\n".join(r if isinstance(r, str) else json.dumps(r) for r in rows))
            self.assertEqual(landing.passing_run(log, "make test", "c")["end"], 20)
            self.assertIsNone(landing.passing_run(Path(d) / "missing", "make test", "c"))


if __name__ == "__main__":
    unittest.main()
