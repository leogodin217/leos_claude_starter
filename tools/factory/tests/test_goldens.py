"""check-goldens: digest-level judging, the merge base after merging main, added and removed goldens,
predicted but unmoved, and the allowed file's errors."""

from __future__ import annotations

import copy
import json
import unittest

from factory import goldens
from factory.tests._kit import GOLDEN, Kit

ALLOWED = """
sprint = "sprint1"
repo = "composite"
plan = "abc1234"

[[move]]
cause = "settle: one pass a pool"
paths = ["tests/goldens/worlds/a.json"]
keys = ["*/tables/firings/*", "*/sidecar"]

[[move]]
cause = "new world"
paths = ["tests/goldens/worlds/c.json"]

[[move]]
cause = "nhs at the end"
paths = ["tests/goldens/worlds/nhs.json"]

[[move]]
cause = "may move"
paths = ["tests/goldens/worlds/d.json"]
expect = "may"
"""


def golden(**changes) -> str:
    g = copy.deepcopy(GOLDEN)
    for path, value in changes.items():
        *parents, leaf = path.split("__")
        node = g
        for p in parents:
            node = node[p]
        if value is None:
            del node[leaf]
        else:
            node[leaf] = value
    return json.dumps(g, indent=1)


class CheckGoldensTests(Kit):
    def setUp(self):
        super().setUp()
        self.wt = self.worktree("composite", "sprint1")
        self.add_tmux("claude-tst-a", self.wt)
        (self.control / "status" / "tst-a.md").write_text("phase: 1\n")
        self.allowed = self.control / "allowed" / "sprint1.toml"
        self.allowed.write_text(ALLOWED)

    def run_check(self, *extra) -> tuple[int, str]:
        return self.factory("check-goldens", "tst-a", *extra)

    def test_moves_are_judged_per_leaf_and_grouped_by_parent(self):
        self.commit(self.wt, {
            "tests/goldens/worlds/a.json": golden(w__sidecar="s1", w__tables__firings__content="f1",
                                                  w__tables__firings__rows=8, w__tables__history__content="h1"),
            "tests/goldens/worlds/c.json": "{}",
            "tests/goldens/top.json": "{}",
            "src/code.py": "not a golden\n"})
        code, out = self.run_check()
        self.assertEqual(code, 1, out)
        allowed = out[out.index("ALLOWED"):out.index("NOT ALLOWED")]
        self.assertIn("  tests/goldens/worlds/a.json   [settle: one pass a pool]\n", allowed)
        self.assertIn("    w/tables/firings: content, rows\n", allowed)
        self.assertIn("    w: sidecar\n", allowed)
        self.assertIn("  tests/goldens/worlds/c.json: added   [new world]", allowed)
        not_allowed = out[out.index("NOT ALLOWED"):out.index("PREDICTED")]
        self.assertIn("    w/tables/history: content", not_allowed, "a history move is not the firings cause")
        self.assertIn("  tests/goldens/top.json: added", not_allowed, "a golden at the glob's top folder counts")
        unmoved = out[out.index("PREDICTED"):]
        self.assertIn("[nhs at the end] tests/goldens/worlds/nhs.json", unmoved)
        self.assertNotIn("may move", unmoved)
        self.assertIn("result: 2 moves not allowed", out)
        self.assertNotIn("code.py", out)

    def test_every_move_allowed_is_exit_0(self):
        self.commit(self.wt, {"tests/goldens/worlds/a.json": golden(w__tables__firings__rows=8)})
        code, out = self.run_check()
        self.assertEqual(code, 0, out)
        self.assertIn("result: every move allowed", out)

    def test_main_merged_into_the_branch_is_not_the_branchs_move(self):
        self.commit(self.wt, {"tests/goldens/worlds/a.json": golden(w__tables__firings__rows=8)})
        main = self.repos["composite"]
        self.commit(main, {"tests/goldens/worlds/b.json": golden(w__tables__history__rows=99)}, "main moves b")
        self.git(self.wt, "merge", "-q", "--no-edit", "main")
        code, out = self.run_check()
        self.assertEqual(code, 0, out)
        self.assertIn(f"base {self.git(main, 'rev-parse', 'HEAD')[:9]}", out)
        self.assertNotIn("b.json", out)

    def test_a_removed_golden_and_added_or_removed_leaves(self):
        self.git(self.wt, "rm", "-q", "tests/goldens/worlds/b.json")
        self.commit(self.wt, {"tests/goldens/worlds/a.json": golden(w__tables__firings__rows=None,
                                                                    w__tables__firings__branches={"x": "1"})})
        code, out = self.run_check()
        self.assertEqual(code, 1, out)
        self.assertIn("    w/tables/firings: -rows\n", out)
        self.assertIn("    w/tables/firings/branches: +x\n", out)
        self.assertIn("  tests/goldens/worlds/b.json: removed", out)

    def test_an_entry_with_keys_does_not_allow_a_whole_file(self):
        self.git(self.wt, "rm", "-q", "tests/goldens/worlds/a.json")
        self.git(self.wt, "commit", "-q", "-m", "drop a")
        code, out = self.run_check()
        self.assertEqual(code, 1, out)
        self.assertIn("NOT ALLOWED (1 moves)\n  tests/goldens/worlds/a.json: removed", out)

    def test_uncommitted_changes_are_noted_not_judged(self):
        (self.wt / "tests/goldens/worlds/b.json").write_text(golden(w__sidecar="dirty"))
        code, out = self.run_check()
        self.assertEqual(code, 0, out)
        self.assertIn("note: the worktree has uncommitted changes; only commits are judged", out)

    def test_another_allowed_file_may_be_named(self):
        other = self.root / "other.toml"
        other.write_text('repo = "composite"\n')
        self.commit(self.wt, {"tests/goldens/worlds/a.json": golden(w__sidecar="s1")})
        code, out = self.run_check("--allowed", str(other))
        self.assertEqual(code, 1, out)
        self.assertIn(f"allowed file {other} (0 entries)", out)

    def test_a_missing_or_invalid_allowed_file_is_exit_2(self):
        cases = {
            "": "no allowed file",
            'repo = "forge"\n': "the session's repo is 'composite'",
            'repo = "composite"\nsprint = "other"\n': "the session's branch is 'sprint1'",
            'repo = "composite"\nextra = 1\n': "unknown keys extra",
            'repo = "composite"\n[[move]]\npaths = ["x"]\n': "move 1 needs a cause",
            'repo = "composite"\n[[move]]\ncause = "c"\n': "move 1 needs paths",
            'repo = "composite"\n[[move]]\ncause = "c"\npaths = ["x"]\nexpect = "maybe"\n': "expect 'maybe'",
            'repo = "composite"\n[[move]]\ncause = "c"\npaths = ["x"]\nkeys = "y"\n': "keys must be a list",
            'repo = "composite\n': "",
        }
        for text, words in cases.items():
            with self.subTest(text=text):
                if text:
                    self.allowed.write_text(text)
                else:
                    self.allowed.unlink(missing_ok=True)
                code, out = self.run_check()
                self.assertEqual(code, 2, out)
                self.assertIn("ERROR:", out)
                self.assertIn(words, out)

    def test_a_json_golden_that_does_not_parse_is_exit_2(self):
        self.commit(self.wt, {"tests/goldens/worlds/a.json": "{not json"})
        code, out = self.run_check()
        self.assertEqual(code, 2, out)
        self.assertIn("tests/goldens/worlds/a.json at", out)
        self.assertIn("is not valid JSON", out)


class NoGoldensTests(Kit):
    """A repo that declares no goldens (the starter) needs no allowed file; one that declares them still does."""

    def setUp(self):
        super().setUp()
        self.declare_no_goldens()
        self.wt = self.worktree("composite", "sprint1")
        self.add_tmux("claude-tst-a", self.wt)
        (self.control / "status" / "tst-a.md").write_text("phase: 1\n")
        self.commit(self.wt, {"tests/goldens/worlds/a.json": golden(w__sidecar="s1")})

    def test_no_goldens_and_no_allowed_file_passes(self):
        code, out = self.factory("check-goldens", "tst-a")
        self.assertEqual(code, 0, out)
        self.assertIn("no goldens declared for composite: no allowed file needed", out)
        self.assertIn("NOT ALLOWED (0 moves)", out)
        self.assertIn("result: no goldens declared for composite", out)
        self.assertNotIn("ERROR", out)
        self.assertNotIn("a.json", out, "a file under an undeclared glob is no golden")

    def test_an_allowed_file_that_is_there_or_named_is_still_read(self):
        (self.control / "allowed" / "sprint1.toml").write_text('repo = "forge"\n')
        code, out = self.factory("check-goldens", "tst-a")
        self.assertEqual(code, 2, out)
        self.assertIn("the session's repo is 'composite'", out)
        (self.control / "allowed" / "sprint1.toml").write_text('repo = "composite"\n')
        code, out = self.factory("check-goldens", "tst-a")
        self.assertEqual(code, 0, out)
        self.assertIn("(0 entries)", out)
        self.assertIn("result: no goldens declared for composite", out)
        code, out = self.factory("check-goldens", "tst-a", "--allowed", str(self.root / "missing.toml"))
        self.assertEqual(code, 2, out)
        self.assertIn("ERROR: no allowed file", out)

    def test_a_repo_with_goldens_and_no_allowed_file_still_refuses(self):
        wt = self.worktree("forge", "fsprint")
        self.add_tmux("claude-tst-f", wt)
        (self.control / "status" / "tst-f.md").write_text("phase: 1\n")
        self.commit(wt, {"src.py": "x\n"})
        code, out = self.factory("check-goldens", "tst-f")
        self.assertEqual(code, 2, out)
        self.assertIn(f"ERROR: no allowed file {self.control / 'allowed' / 'fsprint.toml'}", out)


class GroupingTests(unittest.TestCase):
    def test_siblings_with_the_same_leaves_share_a_line_and_the_cause_is_named_once(self):
        moves = [goldens.Move("a.json", f"w/t/branches/{b}/{leaf}", "changed")
                 for b in ("trunk", "trunk@x") for leaf in ("content", "rows")]
        moves += [goldens.Move("a.json", "w/t/branches/trunk@y/content", "changed"),
                  goldens.Move("a.json", "w/sidecar", "changed")]
        self.assertEqual(goldens._grouped([(m, "cause") for m in moves]), [
            "  a.json   [cause]",
            "    w/t/branches/{trunk, trunk@x}: content, rows",
            "    w/t/branches/trunk@y: content",
            "    w: sidecar"])


class FileGoldenTests(Kit):
    def test_a_changed_file_golden_is_one_move(self):
        wt = self.worktree("forge", "fsprint")
        self.add_tmux("claude-tst-f", wt)
        (self.control / "status" / "tst-f.md").write_text("phase: 1\n")
        (self.control / "allowed" / "fsprint.toml").write_text(
            'repo = "forge"\n[[move]]\ncause = "new column"\npaths = ["tests/x/golden/*"]\n')
        self.commit(wt, {"tests/x/golden/out.jsonl": "2\n", "tests/y/golden/new.sql": "select 1\n"})
        code, out = self.factory("check-goldens", "tst-f")
        self.assertEqual(code, 1, out)
        self.assertIn("  tests/x/golden/out.jsonl: changed   [new column]", out)
        self.assertIn("NOT ALLOWED (1 moves)\n  tests/y/golden/new.sql: added", out)


class TopLevelSidecarTests(Kit):
    """queue-b, 2026-12-20: nhs, an example world, keeps its sidecar at the top level; the allowed key
    `*/sidecar` did not take it, and control added the bare key."""

    def test_star_folder_keys_take_a_top_level_leaf(self):
        nhs = {"sidecar": "s0", "tables": {"cases": {"content": "c0", "rows": 3}}}
        main = self.repos["composite"]
        self.commit(main, {"tests/goldens/worlds/nhs.json": json.dumps(nhs, indent=1)})
        wt = self.worktree("composite", "leaving-a-queue-2")
        self.add_tmux("claude-tst-q", wt)
        (self.control / "status" / "tst-q.md").write_text("phase: 9\n")
        (self.control / "allowed" / "leaving-a-queue-2.toml").write_text(
            'repo = "composite"\n[[move]]\ncause = "sprint end: nhs by the gloss of exited (sidecar only)"\n'
            'paths = ["tests/goldens/worlds/nhs.json"]\nkeys = ["*/sidecar"]\n')
        nhs.update(sidecar="s1")
        nhs["tables"]["cases"]["content"] = "c1"
        self.commit(wt, {"tests/goldens/worlds/nhs.json": json.dumps(nhs, indent=1)})
        code, out = self.factory("check-goldens", "tst-q")
        self.assertEqual(code, 1, out)
        allowed = out[out.index("ALLOWED"):out.index("NOT ALLOWED")]
        self.assertIn("  tests/goldens/worlds/nhs.json   [sprint end: nhs by the gloss of exited (sidecar only)]\n"
                      "    (top): sidecar\n", allowed)
        self.assertIn("NOT ALLOWED (1 moves)\n  tests/goldens/worlds/nhs.json\n    tables/cases: content\n", out)


class GlobTests(unittest.TestCase):
    def test_a_double_star_folder_may_be_no_folder(self):
        self.assertTrue(goldens.glob_match("tests/goldens/a.json", "tests/goldens/**/*.json"))
        self.assertTrue(goldens.glob_match("tests/goldens/w/x/a.json", "tests/goldens/**/*.json"))
        self.assertTrue(goldens.glob_match("tests/golden/x.sql", "tests/**/golden/**"))
        self.assertTrue(goldens.glob_match("tests/p/q/golden/r/x.sql", "tests/**/golden/**"))
        self.assertFalse(goldens.glob_match("tests/goldens/a.yaml", "tests/goldens/**/*.json"))
        self.assertFalse(goldens.glob_match("src/golden.py", "tests/**/golden/**"))

    def test_a_star_folder_may_be_no_folder(self):
        for key in ("sidecar", "w/sidecar", "a/b/sidecar"):
            self.assertTrue(goldens.glob_match(key, "*/sidecar"), key)
        self.assertTrue(goldens.glob_match("tables/firings/rows", "*/tables/firings/*"))
        self.assertTrue(goldens.glob_match("x/y", "x/*/y"))
        self.assertTrue(goldens.glob_match("a/x/y", "*/x/*/y"))
        self.assertFalse(goldens.glob_match("notsidecar", "*/sidecar"))
        self.assertFalse(goldens.glob_match("ab", "a*/b"), "a * inside a folder's name still needs its folder")
        self.assertFalse(goldens.glob_match("tables/firings", "*/tables/firings/*"))


class JudgeTests(unittest.TestCase):
    def test_a_move_matched_by_two_entries_credits_both(self):
        e1 = goldens.Entry("may", ["a.json"], [], "may")
        e2 = goldens.Entry("predicted", ["a.json"], ["*/rows"], "move")
        allowed, not_allowed, unmoved = goldens.judge([goldens.Move("a.json", "w/rows", "changed")], [e1, e2])
        self.assertEqual(allowed, [(goldens.Move("a.json", "w/rows", "changed"), "may")])
        self.assertEqual((not_allowed, unmoved), ([], []))


if __name__ == "__main__":
    unittest.main()
