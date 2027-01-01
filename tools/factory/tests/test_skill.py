"""The /control skill: every kit command and flag it names is real, it holds no fleet names, and its kit
wrapper reaches the kit beside it from anywhere."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tomllib
import unittest
from pathlib import Path

from factory import briefs, cli, config, entries, guards, listening, questions, trying
from factory.tests._support import Project

REPO = Path(__file__).resolve().parents[3]
SKILL = REPO / ".claude" / "skills" / "control"
TEXT = (SKILL / "SKILL.md").read_text()

FLEET = ("fabulexa", "composite", "forge", "loom", "cascade", "workshop", "ecosystem", "finish", "control2",
         "dates-a", "obsidian", "leo", "/home/", "/mnt/")
"""Names of one fleet: the skill is generic, fleet facts reach it through orient's output."""


def subcommands() -> dict:
    sub = next(a for a in cli.parser()._actions if a.dest == "cmd")
    return sub.choices


def flags_of(parser) -> set[str]:
    """The flags of a command, those of its actions (`entry add`, `entry set`) among them."""
    out = {o for a in parser._actions for o in a.option_strings}
    for a in parser._actions:
        if isinstance(a.choices, dict):
            out |= {f for p in a.choices.values() for f in flags_of(p)}
    return out


class SkillTests(unittest.TestCase):
    def test_every_command_and_flag_it_names_is_real(self):
        cmds = subcommands()
        uses = re.findall(r"`factory ([a-z-]+)([^`]*)`", TEXT)
        self.assertGreater(len(uses), 10)
        named = set()
        for cmd, rest in uses:
            with self.subTest(cmd=cmd, rest=rest):
                self.assertIn(cmd, cmds)
                flags = flags_of(cmds[cmd])
                for flag in re.findall(r"(?<![\w-])--[a-z][\w-]*", rest):
                    self.assertIn(flag, flags)
                named.add(cmd)
        self.assertTrue({"orient", "watch", "status", "report", "launch", "relaunch", "check-goldens", "land",
                         "record", "answer", "quiet", "entry"} <= named)
        for flag in ("--mark-seen", "--dry-run"):  # named in prose, outside a command line
            self.assertTrue(any(flag in {o for a in c._actions for o in a.option_strings} for c in cmds.values()))

    def test_the_watcher_rule_and_the_dry_run_are_stated(self):
        flat = " ".join(TEXT.split())
        self.assertIn("Only while a session of P runs: start `factory watch --plan P` as a background task (the Bash "
                      "tool's `run_in_background`, never with `&`), then run `factory status --plan P` at once", flat)
        self.assertIn("Do not start the watcher: print the exact command you would start", flat)

    def test_the_wake_and_the_reading_rules_are_stated(self):
        flat = " ".join(TEXT.split())
        wake = flat.split("## On every wake")[1].split("## Standing rules")[0]
        self.assertTrue(wake.startswith(" 1. `factory wake --plan P`."), "the wake is one command, first")
        self.assertNotIn("`factory orient", wake, "orient --mark-seen and report are folded into wake")
        self.assertIn("The Stop hook enforces this", wake)
        for rule in ("**Read whole, cite it.**", "**The learner test** for findings about data",
                     "**A second reader** for decisions that are hard to undo"):
            self.assertIn(rule, flat)
        self.assertIn("quotes the line it rests on", flat)
        self.assertIn("Not for designs, steps or handoffs: those have readers of their own", flat)

    def test_how_work_runs_from_a_goal_to_the_close_is_stated(self):
        flat = " ".join(TEXT.split())
        for rule in ("**A plan is a batch of lines from the owner's goals**", "that yes covers landing the plan's work, and no public release",
                     "**Builders are not yours.**", "Write each one that stands as an entry of its own, never several as a group",
                     "it needs a major refactoring first", "never forced"):
            self.assertIn(rule, flat)
        self.assertNotRegex(flat, r"RULES|tier\b")

    def test_what_a_wake_is_and_what_clear_does_are_stated(self):
        flat = " ".join(TEXT.split())
        for rule in ("A wake is only the bell. It is not the owner's word", "**The word is the answer in the inbox**",
                     "After `/clear` the session is not control any more",
                     "It does nothing for P until the owner types `/control P` again",
                     "**Never answer \"Trust this folder?\"**"):
            self.assertIn(rule, flat)
        self.assertIn("The factory kit's listener, not an error", flat)
        self.assertTrue(listening._line("P", 1, []).startswith("The factory kit's listener, not an error"))

    def test_when_control_writes_an_entry_is_stated(self):
        flat = " ".join(TEXT.split())
        wake = flat.split("## On every wake")[1].split("## Standing rules")[0]
        self.assertIn("2. Write the entries each report calls for, straight after reading it", wake)
        self.assertIn("Straight after reading a report, and before you act on it, write what it makes true", flat)
        for kind, fields in entries.FIELDS.items():
            example = re.search(rf'\{{"kind": "{kind}"[^}}]*\}}', flat).group()
            self.assertLessEqual(set(re.findall(r'"(\w+)"', example)) - {"kind", kind, "sources"}, set(fields))
        for state in (*briefs.PROBLEM_STATES, *briefs.STEP_STATES, briefs.STEP_DONE):
            self.assertIn(f"`{state}`", flat)

    def test_the_brief_is_the_owners_to_ask_for_and_to_clear(self):
        flat = " ".join(TEXT.split())
        self.assertIn("The owner asks for one on their page; a fresh session without tools writes it from the entries and "
                      "questions, and can look nothing up.", flat)
        self.assertIn("Only the owner says that they have read it (`factory brief write` and `factory brief read` refuse in a "
                      "session).", flat)

    def test_data_work_is_stated_before_it_is_made(self):
        flat = " ".join(TEXT.split())
        for rule in ("**Work that changes data says beforehand what will change.**",
                     "Store it with `factory entry add` before the data is made",
                     "The state stays `not_done` until somebody other than the session has compared",
                     "name the old copies you may remove: `factory copy remove <id>` for each", "Never delete one by hand"):
            self.assertIn(rule, flat)
        guide = (REPO / "docs" / "factory.md").read_text()
        section = guide.split("## Statements about data, and the old copies\n")[1].split("\n## ")[0]
        example = json.loads(re.search(r"```json\n(.*?)```", section, re.S).group(1))
        self.assertEqual(briefs.promise_faults(example), [], "the example is a promise the kit takes")

    def test_what_a_comparison_found_is_settled_and_both_gates_are_named(self):
        flat = " ".join(TEXT.split())
        for rule in ("`factory data settle <id> <key> --because \"<why>\"`", "else `factory ask --about <id> --file -` with `recommended`, `because`, `touches`, `try`",
                     "puts the owner's answer on it when you record your ruling", "A fault is not explained, it is fixed",
                     "Before you close a plan: `factory data check --plan P`", "`factory data check --release <tag> <packs>`, on the very files that go out",
                     "Only the owner lets either through with something open (`--ask`)"):
            self.assertIn(rule, flat)
        guide = (REPO / "docs" / "factory.md").read_text()
        section = tomllib.loads(re.search(r"```toml\n(\[comparison\].*?)```", guide, re.S).group(1))
        self.assertEqual((set(section["comparison"]), section["guard"]["rules"][0]["check"] in guards.CHECKS), (set(config.Comparison.__annotations__), True))

    def test_questions_for_the_owner_are_registered_never_kept_as_prose(self):
        flat = " ".join(TEXT.split())
        for rule in ("**Questions for the owner.** Register each one the moment it arises",
                     "STATE.md, the plan note and your messages may name it by its id; they never hold it as prose",
                     "`factory ask --plan P --session control-P --file -`", "`--ask <id>`",
                     "Do not write an answer in the owner's name",
                     "STATE.md (operating state only: no history, no question for the owner)"):
            self.assertIn(rule, flat)
        example = json.loads(re.search(r"```json\n(.*?)```", TEXT, re.S).group(1))
        self.assertEqual(questions.problems(example), [], "the example is a question the kit takes")
        small = {k: "x" for k in questions.NEEDS["small"]}
        said = flat.split("`small` has an answer to accept:")[1].split(" - **")[0]
        for k in small:
            self.assertRegex(said, rf'[`"]{k}\b', "each field a small one needs is named")

    def test_where_a_thing_is_and_how_to_try_it_is_stated(self):
        flat = " ".join(TEXT.split())
        for rule in ("**`try`: where it is and how to try it,**", 'else `"try": "nothing"`', "Each step works for someone who did nothing before it",
                     "Do the steps once yourself, as written, before you ask."):
            self.assertIn(rule, flat)
        guide = (REPO / "docs" / "factory.md").read_text().split("**Where it is, and how to try it.**")[1]
        self.assertEqual(trying.faults(json.loads(re.search(r"```json\n(.*?)```", guide, re.S).group(1))), [], "the guide's example has the right form")

    def test_what_a_brief_needs_of_the_texts_is_stated(self):
        flat = " ".join(TEXT.split())
        for rule in ("each a value and not a sentence", "`left`: what stays wrong after the repair",
                     "More than one is never small", "One rule for four tables is one", "**It recommends, it does not decide.**", "else say whose in `recommended_by`"):
            self.assertIn(rule, flat)

    def test_it_holds_no_fleet_names(self):
        for name in FLEET:
            with self.subTest(name=name):
                self.assertIsNone(re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", TEXT, re.I))

    def test_the_tools_it_names_exist(self):
        self.assertTrue(os.access(SKILL / "factory", os.X_OK))
        self.assertTrue(os.access(REPO / ".claude/skills/remote-session/rsession", os.X_OK))
        self.assertTrue(TEXT.startswith("---\nname: control\n"))


class WrapperTests(Project):
    def test_the_wrapper_runs_the_kit_beside_it_from_any_folder_through_a_link(self):
        link = self.root / "skills" / "control"
        link.parent.mkdir()
        link.symlink_to(SKILL)
        (self.root / "factory").mkdir()  # a folder of that name where it runs is never imported
        r = subprocess.run([str(link / "factory"), "check"], cwd=self.root, capture_output=True, text=True,
                           env=self.env(), timeout=60)
        self.assertIn(f"factory t: {self.cfg_path}", r.stdout, r.stderr)
