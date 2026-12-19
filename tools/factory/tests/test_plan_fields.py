"""A plan's control fields (design D2, D4): every problem decided without Obsidian, by the kit's one function,
through `factory check` and the note CLI's `set`, `lint` and `new plan`."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import sys
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from factory import plans, state
from factory.tests._kit import Kit
from factory.tests._support import Project

NOTE_CLI = Path(__file__).resolve().parents[3] / ".claude" / "skills" / "note" / "cli.py"


def note_cli():
    spec = importlib.util.spec_from_file_location("note_cli_under_test", NOTE_CLI)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses look their module up
    spec.loader.exec_module(mod)
    return mod


def make_control(folder: Path, skip: str | None = None) -> Path:
    for name, kind in plans.CONTROL_LAYOUT.items():
        if name == skip:
            continue
        p = folder / name
        if kind == "folder":
            p.mkdir(parents=True, exist_ok=True)
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("")
    return folder


class ControlProblemsTests(Project):
    def setUp(self):
        super().setUp()
        self.ctl = make_control(self.root / "ctl")
        self.hand = self.root / "handoffs"
        self.hand.mkdir()

    def fm(self, **kw) -> dict:
        base = {"type": "plan", "control": str(self.ctl), "short-name": "finish", "handoffs": str(self.hand)}
        base.update(kw)
        return {k: v for k, v in base.items() if v is not None}

    def test_a_good_plan_and_a_plan_without_the_fields_have_no_problem(self):
        self.assertEqual(plans.control_problems(self.fm(), []), [])
        self.assertEqual(plans.control_problems({"type": "plan", "status": "active"}, []), [])

    def test_a_tilde_path_is_expanded(self):
        with mock.patch.dict(os.environ, {"HOME": str(self.root)}):
            self.assertEqual(plans.control_problems(self.fm(control="~/ctl", handoffs="~/handoffs"), []), [])

    def test_every_field_problem(self):
        other = make_control(self.root / "other")
        cases = [
            (self.fm(handoffs=None), "has control, short-name but lacks handoffs (all three or none)"),
            (self.fm(type="finding"), "only plans name a control folder (type='finding')"),
            (self.fm(**{"short-name": "Finish_1"}), "short-name 'Finish_1' must be lowercase letters, digits and dashes"),
            (self.fm(**{"short-name": 2026}), "short-name must be one text value, not 2026"),
            (self.fm(control=str(self.root / "nowhere")), f"control {self.root / 'nowhere'} is not an existing folder"),
            (self.fm(handoffs=str(self.root / "nowhere")), f"handoffs {self.root / 'nowhere'} is not an existing folder"),
        ]
        for fm, words in cases:
            with self.subTest(words=words):
                self.assertIn(words, "\n".join(plans.control_problems(fm, [])))
        for missing in plans.CONTROL_LAYOUT:
            folder = make_control(self.root / f"lacks-{missing}", skip=missing)
            with self.subTest(missing=missing):
                (problem,) = plans.control_problems(self.fm(control=str(folder)), [])
                self.assertIn(f"lacks {missing}", problem)
        others = [("plan-b", {"type": "plan", "short-name": "finish", "control": str(other)}),
                  ("plan-c", {"type": "plan", "short-name": "c", "control": str(self.ctl) + "/"})]
        self.assertEqual(plans.control_problems(self.fm(), others),
                         ["short-name 'finish' is also plan plan-b's", f"control {self.ctl} is also plan plan-c's"])

    def test_partial_skips_only_all_three_or_none(self):
        fm = {"type": "plan", "short-name": "Bad"}
        self.assertEqual(plans.control_problems(fm, [], partial=True),
                         ["short-name 'Bad' must be lowercase letters, digits and dashes"])

    def test_factory_check_names_each_plan_problem_whatever_its_status(self):
        (self.root / "plans").mkdir()
        self.cfg_path.write_text(self.cfg_path.read_text() + '[plans]\ndir = "plans"\n')
        note = textwrap.dedent("""\
            ---
            type: plan
            status: {status}
            control: {control}
            short-name: {short}
            handoffs: {hand}
            ---
            # {short}
            """)
        (self.root / "plans" / "a.md").write_text(note.format(status="active", control=self.ctl, short="fin",
                                                               hand=self.hand))
        (self.root / "plans" / "b.md").write_text(note.format(status="complete", control=self.ctl, short="fin",
                                                               hand=self.hand))
        from factory import config
        problems = state.check(config.load(self.cfg_path))
        self.assertIn("plan a: short-name 'fin' is also plan b's", problems)
        self.assertIn(f"plan b: control {self.ctl} is also plan a's", problems)


class NoteCliTests(Kit):
    """The note CLI on a temp vault; Obsidian is never called for a refusal."""

    def setUp(self):
        super().setUp()
        self.note = note_cli()
        self.vault = self.root / "vault"
        (self.vault / "plans").mkdir(parents=True)
        (self.vault / "meta").mkdir()
        (self.vault / "meta" / "note-areas.md").write_text("---\nrepos:\n  eco: [x]\n---\n")
        self.ncfg = self.note.Config(vault="V", obsidian_cli=Path("/nonexistent/obsidian"), repo_root=None,
                                     vault_path=self.vault, repo="eco", repos_map={"eco": ("x",)}, valid_areas=("x",))
        self.calls = []

        def fake_obsidian(cfg, command, args):
            self.calls.append((command, dict(args)))
            out = "plan" if command == "property:read" and args.get("name") == "type" else ""
            return self.note.ObsidianResult(stdout=out, stderr="", returncode=0)

        for attr, value in (("preflight", lambda cfg: None), ("obsidian", fake_obsidian)):
            p = mock.patch.object(self.note, attr, value)
            p.start()
            self.addCleanup(p.stop)
        self.other_ctl = make_control(self.root / "other-ctl")

    def plan_note(self, slug: str, **fields) -> Path:
        lines = ["---", "type: plan", "status: active", "created: 2026-12-19", "updated: 2026-12-19", "repo: eco",
                 "repos:", "- eco"] + [f"{k}: {v}" for k, v in fields.items()] + ["---", f"# {slug}", ""]
        p = self.vault / "plans" / f"{slug}.md"
        p.write_text("\n".join(lines))
        return p

    def run_note(self, *argv) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                mock.patch.object(self.note, "load_config", lambda **kw: self.ncfg):
            code = self.note.main(list(argv))
        return code, out.getvalue()

    def test_the_note_cli_and_the_kit_name_the_same_fields(self):
        self.assertEqual(self.note.PLAN_CONTROL_FIELDS, plans.CONTROL_FIELDS)

    def test_set_writes_a_good_value_through_obsidian(self):
        self.plan_note("a")
        code, out = self.run_note("set", "a", "control", str(self.control))
        self.assertEqual(code, 0, out)
        self.assertIn(("property:set", {"vault": "V", "path": "plans/a.md", "name": "control",
                                        "value": str(self.control), "type": "text"}), self.calls)

    def test_set_refuses_before_writing(self):
        self.plan_note("a")
        self.plan_note("b", control=self.other_ctl, **{"short-name": "fin2", "handoffs": self.handoffs})
        for field, value, words in (("short-name", "Fin", "lowercase letters"),
                                    ("short-name", "fin2", "is also plan b's"),
                                    ("control", str(self.other_ctl), "is also plan b's"),
                                    ("control", str(self.root / "nowhere"), "is not an existing folder"),
                                    ("handoffs", str(self.root / "nowhere"), "is not an existing folder")):
            self.calls.clear()
            with self.subTest(field=field, value=value):
                code, out = self.run_note("set", "a", field, value)
                self.assertEqual(code, 2, out)  # the note CLI's validation error
                self.assertIn(words, out)
                self.assertNotIn("property:set", [c[0] for c in self.calls])

    def test_set_refuses_the_fields_on_a_note_that_is_not_a_plan(self):
        (self.vault / "findings").mkdir()
        (self.vault / "findings" / "f.md").write_text("---\ntype: finding\nstatus: open\n---\n# f\n")
        code, out = self.run_note("set", "f", "short-name", "fin")
        self.assertEqual(code, 2, out)
        self.assertIn("only plans name a control folder", out)
        self.assertNotIn("property:set", [c[0] for c in self.calls])

    def test_lint_reports_field_problems_and_passes_a_good_plan(self):
        self.plan_note("good", control=self.control, **{"short-name": "fin", "handoffs": self.handoffs})
        code, out = self.run_note("lint")
        self.assertEqual(code, 0, out)
        self.plan_note("half", **{"short-name": "fin"})
        code, out = self.run_note("lint")
        self.assertEqual(code, 1, out)
        self.assertIn("plans/half.md: has short-name but lacks control, handoffs (all three or none)", out)
        self.assertIn("plans/half.md: short-name 'fin' is also plan good's", out)
        self.assertIn("plans/good.md: short-name 'fin' is also plan half's", out)

    def test_new_plan_takes_all_three_or_none(self):
        code, out = self.run_note("new", "plan", "A new plan", "--repos", "eco", "--no-open", "--control",
                                  str(self.control), "--short-name", "new", "--handoffs", str(self.handoffs))
        self.assertEqual(code, 0, out)
        fm = self.note._parse_frontmatter_from_file(self.vault / "plans" / "a-new-plan.md")
        self.assertEqual((fm["control"], fm["short-name"], fm["handoffs"]),
                         (str(self.control), "new", str(self.handoffs)))
        self.assertEqual(plans.control_problems(fm, []), [])
        code, out = self.run_note("new", "plan", "Another", "--repos", "eco", "--no-open", "--short-name", "other")
        self.assertEqual(code, 2, out)
        self.assertIn("lacks control, handoffs (all three or none)", out)
        self.assertFalse((self.vault / "plans" / "another.md").exists())


if __name__ == "__main__":
    unittest.main()
