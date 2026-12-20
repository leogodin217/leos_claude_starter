"""A finding's `fix-in` (policy § Findings, 2026-12-20): the repo that fixes it, mutable beside `repo` (provenance).
The note CLI's `set`, `lint` and `list --fix-in` on a temp vault; the fake Obsidian writes a property into the file,
as the real one does, so what `set` wrote is what `lint` and `list` read."""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from factory.tests.test_plan_fields import note_cli

FINDING = """\
---
type: finding
status: {status}
created: 2026-12-{day}
updated: 2026-12-{day}
repo: {repo}
area: x
severity: warning
kind: bug
discovered-in: qa
{extra}---
# {slug}
"""


class FixInTests(unittest.TestCase):
    def setUp(self):
        self.note = note_cli()
        self.vault = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.vault, True)
        for d in ("findings", "questions", "meta"):
            (self.vault / d).mkdir()
        repos = {"composite": ("x",), "forge": ("x",), "starter": ("x",)}
        (self.vault / "meta" / "note-areas.md").write_text("---\nrepos:\n" + "".join(
            f"  {r}: [x]\n" for r in repos) + "---\n")
        self.ncfg = self.note.Config(vault="V", obsidian_cli=Path("/nonexistent/obsidian"), repo_root=None,
                                     vault_path=self.vault, repo="composite", repos_map=repos, valid_areas=("x",))
        self.writes = []

        def fake_obsidian(cfg, command, args):
            path = self.vault / args.get("path", "")
            if command == "property:set":
                self.writes.append((args["path"], args["name"], args["value"]))
                self.note._rewrite_frontmatter(path, lambda fm: fm.__setitem__(args["name"], args["value"]))
            out = str(self.note._parse_frontmatter_from_file(path).get(args["name"], "")) \
                if command == "property:read" else ""
            return self.note.ObsidianResult(stdout=out, stderr="", returncode=0)

        for attr, value in (("preflight", lambda cfg: None), ("obsidian", fake_obsidian)):
            p = mock.patch.object(self.note, attr, value)
            p.start()
            self.addCleanup(p.stop)

    def finding(self, slug: str, repo: str = "composite", status: str = "open", day: int = 10, **fields) -> Path:
        extra = "".join(f"{k}: {v}\n" for k, v in fields.items())
        p = self.vault / "findings" / f"{slug}.md"
        p.write_text(FINDING.format(slug=slug, repo=repo, status=status, day=day, extra=extra))
        return p

    def run_note(self, *argv) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                mock.patch.object(self.note, "load_config", lambda **kw: self.ncfg):
            code = self.note.main(list(argv))
        return code, out.getvalue()

    def fm(self, slug: str, folder: str = "findings") -> dict:
        return self.note._parse_frontmatter_from_file(self.vault / folder / f"{slug}.md")

    def test_set_writes_fix_in_and_leaves_repo_as_filed(self):
        self.finding("labels")
        code, out = self.run_note("set", "labels", "fix-in", "forge")
        self.assertEqual(code, 0, out)
        self.assertEqual((self.fm("labels")["fix-in"], self.fm("labels")["repo"]), ("forge", "composite"))
        code, out = self.run_note("set", "labels", "fix-in", "starter")
        self.assertEqual((code, self.fm("labels")["fix-in"]), (0, "starter"), "fix-in is mutable")
        code, out = self.run_note("set", "labels", "repo", "forge")
        self.assertEqual(code, 2, out)
        self.assertIn("immutable provenance", out)

    def test_set_refuses_an_unknown_repo_or_a_note_that_is_not_a_finding(self):
        self.finding("labels")
        (self.vault / "questions" / "why.md").write_text(
            "---\ntype: question\nstatus: open\ncreated: 2026-12-01\nupdated: 2026-12-01\nrepo: composite\n"
            "area: x\n---\n# Why\n")
        for slug, value, words in (("labels", "tales", "value='tales' is not a registered repo. "
                                                       "Admitted repos (meta/note-areas.md): composite, forge, starter"),
                                   ("why", "forge", "only valid for type=finding")):
            with self.subTest(slug=slug):
                code, out = self.run_note("set", slug, "fix-in", value)
                self.assertEqual(code, 2, out)
                self.assertIn(words, out)
        self.assertEqual(self.writes, [], "nothing written on a refusal")
        self.assertNotIn("fix-in", self.fm("labels"))

    def test_lint_knows_fix_in(self):
        self.finding("good", **{"fix-in": "forge"})
        self.finding("plain")
        code, out = self.run_note("lint")
        self.assertEqual(code, 0, out)
        self.finding("bad", **{"fix-in": "tales"})
        (self.vault / "questions" / "why.md").write_text(
            "---\ntype: question\nstatus: open\ncreated: 2026-12-01\nupdated: 2026-12-01\nrepo: composite\n"
            "area: x\nfix-in: forge\n---\n# Why\n")
        code, out = self.run_note("lint")
        self.assertEqual(code, 1, out)
        self.assertIn("findings/bad.md: field=fix-in value='tales' is not a registered repo", out)
        self.assertIn("questions/why.md: field=fix-in is only valid for type=finding", out)
        self.assertNotIn("good.md", out)
        self.assertNotIn("plain.md", out)

    def test_list_filters_by_fix_in_and_absent_means_repo(self):
        self.finding("moved", repo="composite", day=11, **{"fix-in": "forge"})
        self.finding("forge-own", repo="forge", day=12)
        self.finding("composite-own", repo="composite", day=13)
        self.finding("forge-own-closed", repo="forge", status="resolved", day=14)
        (self.vault / "questions" / "q.md").write_text(
            "---\ntype: question\nstatus: open\ncreated: 2026-12-01\nupdated: 2026-12-01\nrepo: forge\n"
            "area: x\n---\n# Q\n")
        code, out = self.run_note("list", "--fix-in", "forge", "--format", "json")
        self.assertEqual(code, 0, out)
        rows = json.loads(out)
        self.assertEqual(sorted(r["slug"] for r in rows), ["forge-own", "moved"],
                         "a question is never fixed; a resolved finding is not listed by default")
        self.assertEqual({r["slug"]: r["fix-in"] for r in rows}, {"forge-own": None, "moved": "forge"})
        code, out = self.run_note("list", "--fix-in", "composite")
        self.assertEqual(code, 0, out)
        self.assertIn("finding/composite-own", out)
        self.assertNotIn("moved", out, "fix-in, not repo, decides once it is set")
        code, out = self.run_note("list", "--repo", "composite")
        self.assertIn("finding/moved  [open]  repo=composite  fix-in=forge", out, "repo stays where it was filed")
        code, out = self.run_note("list", "--fix-in", "tales")
        self.assertEqual(code, 2, out)
        self.assertIn("--fix-in 'tales' is not a registered repo", out)


if __name__ == "__main__":
    unittest.main()
