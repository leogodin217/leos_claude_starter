"""The road: steps as entries. Their order, who works on each, what names them, and what settles them. What a brief makes of
them is in test_writer.py; the fixture is an invented shop."""

from __future__ import annotations

import json
import unittest

from factory import entries, records, state
from factory.tests.test_entries import DONE, PROBLEM, Entries

STEP = {"kind": "step", "what": "The till is mended", "state": "next", "sources": ["report:tst-a"]}


class Road(Entries):
    def step(self, what: str, *argv: str, **fields) -> str:
        return self.add({**STEP, "what": what, **fields}, *argv)["id"]

    def set(self, ident: str, *argv: str, given: dict | None = None) -> dict:
        code, out = self.entry("set", ident, *(["--file", "-"] if given else []), *argv, given=given)
        self.assertEqual(code, 0, out)
        return out["entry"]

    def steps(self, *argv: str) -> list[tuple[int, str]]:
        """Each step ahead with its place, in the order the kit gives a brief."""
        found = self.entry("list", "--open", "--kind", "step", *argv)[1]["entries"]
        return [(e["place"], e["what"]) for e in entries.road(found)]

    def session(self, name: str, branch: str = "till", runs: bool = True) -> None:
        records.save(self.cfg, records.Record(name=name, plan="fin", repo="composite", worktree="/w", branch=branch, brief="b",
                                              continuation=None, tmux=f"claude-{name}", started=1.0, origin="launch"))
        if runs:
            self.add_tmux(f"claude-{name}", self.root)


class OrderTests(Road):
    def test_steps_come_in_the_order_they_were_written_and_after_puts_one_between(self):
        self.at("2026-12-23T09:00")  # all in one second: the order is kept, not worked out from the times
        first = self.step("Zebra crossing painted")
        self.step("Shop opens", state="yours")
        self.step("Bread arrives", "--after", first[:12])
        self.step("Alarm set", "--after", "start")
        road = [(1, "Alarm set"), (2, "Zebra crossing painted"), (3, "Bread arrives"), (4, "Shop opens")]
        self.assertEqual(self.steps(), road)
        self.assertIn("step, yours, step 4 of its road  [fin]", self.factory("entry", "list")[1])

    def test_a_step_moves_without_a_change_and_one_that_is_done_leaves_and_may_still_be_named(self):
        a, b, c = self.step("Doors"), self.step("Windows"), self.step("Lamps")
        before = json.loads((self.cfg.entries_dir / f"{c}.json").read_text())
        self.set(c, "--after", a)
        self.assertEqual(json.loads((self.cfg.entries_dir / f"{c}.json").read_text()), before)
        self.assertEqual(self.steps(), [(1, "Doors"), (2, "Lamps"), (3, "Windows")])
        done = self.set(a, "--state", "done")
        self.assertEqual((done["state"], self.steps()), ("done", [(1, "Lamps"), (2, "Windows")]))
        self.assertNotIn(a, self.ids("--open"))
        self.step("Locks", "--after", a)
        self.assertEqual(self.steps()[0], (1, "Locks"))
        self.set(a, "--state", "now")
        self.assertEqual(self.steps()[0], (1, "Doors"), "opened again, it is where it was")

    def test_the_same_step_again_is_one_and_keeps_its_place(self):
        self.step("Doors"), self.step("Windows"), self.step("Doors")
        self.assertEqual(self.steps(), [(1, "Doors"), (2, "Windows")])

    def test_what_after_may_not_name(self):
        a, problem = self.step("Doors"), self.add(PROBLEM)["id"]
        before = self.snapshot_files()
        for argv, given, words in ((["add", "--after", problem], STEP, "is not another step of plan fin"),
                                   (["add", "--after", "2099"], STEP, "no single entry matches '2099'"),
                                   (["add", "--after", a], DONE, "--after gives a step its place on the road, and this is a done"),
                                   (["set", a, "--after", a], None, "is not another step of plan fin")):
            with self.subTest(words=words):
                code, out = self.entry(*argv, given=given)
                self.assertEqual(code, 1)
                self.assertIn(words, out["problems"][0])
        self.assertEqual(self.snapshot_files(), before)

    def test_each_plan_has_its_own_road_and_the_older_one_comes_first(self):
        self.second_plan()
        self.at("2026-12-22T09:00")
        self.step("Zinc roof", "--plan", "fin")
        self.at("2026-12-23T09:00")
        b = self.step("Attic", "--plan", "b")
        self.step("Beams", "--plan", "fin")
        self.assertEqual(self.steps(), [(1, "Zinc roof"), (2, "Beams"), (1, "Attic")])
        self.assertEqual(self.steps("--plan", "b"), [(1, "Attic")])
        code, out = self.entry("add", "--plan", "fin", "--after", b, given=STEP)
        self.assertEqual((code, "is not another step of plan fin" in out["problems"][0]), (1, True))


class FieldTests(Road):
    def test_what_a_step_must_have(self):
        for given, words in (({**STEP, "state": "soon"}, "state 'soon' is not one of now, next, later, yours, done"),
                             ({**STEP, "what": " "}, "no what"), ({**STEP, "cost": "x"}, "step has no field 'cost'"),
                             ({**STEP, "sources": []}, "no sources"), ({**STEP, "what": "PR #4 lands"}, "what uses 'PR #4'"),
                             ({**STEP, "session": ["a"]}, "session is not text"),
                             ({**STEP, "session": "tst-typo"}, "session tst-typo: the kit knows none of that name"),
                             ({**STEP, "ask": "3f2a9c1b7d04"}, "plan fin has no question of that id")):
            with self.subTest(words=words):
                self.refused(given, words)

    def test_a_session_that_is_named_may_end_and_the_step_can_still_change(self):
        self.session("tst-a")
        ident = self.step("Doors", state="now", session="tst-a")
        records.record_path(self.cfg, "tst-a").unlink()
        (self.root / "tmux.json").unlink()
        self.assertEqual(self.set(ident, "--state", "next")["state"], "next")

    def test_the_road_a_problem_or_a_question_names_is_there(self):
        self.assertIn("road 'doors': plan fin has no step of that id", self.refused({**PROBLEM, "road": "doors"})[0])
        step = self.step("Doors")
        self.assertEqual(self.add({**PROBLEM, "road": step})["road"], step)
        self.assertIn(f"\n    blocks the step {step}\n", self.factory("entry", "list")[1])
        q = {"weight": "large", "question": "Which doors?", "why_now": "x", "recommended": "oak", "because": "x", "evidence": ["x"],
             "touches": "x", "waiting_costs": "x", "discuss": "x", "sources": ["file:x"], "road": {"to": step},
             "options": [{"id": "oak", "label": "Oak", "result": "x", "road": {"from": step, "to": "gone"}},
                         {"id": "pine", "label": "Pine", "result": "x"}]}
        ask = lambda: self.factory("ask", "--plan", "fin", "--session", "control-fin", "--file", str(self.root / "q.json"))
        (self.root / "q.json").write_text(json.dumps(q))
        code, out = ask()
        self.assertEqual((code, out.count("has no step of that id")), (1, 1), out)
        self.assertIn("road 'gone'", out)
        q["options"][0]["road"]["to"] = step
        (self.root / "q.json").write_text(json.dumps(q))
        self.assertEqual(ask()[0], 0)

    def test_what_stays_wrong_after_a_repair_is_kept_and_does_not_keep_the_problem_open(self):
        ident = self.add({**PROBLEM, "state": "in_progress", "left": "Older receipts are wrong."})["id"]
        self.assertIn(ident, self.ids("--open"))
        self.assertEqual(self.set(ident, "--state", "handled")["left"], "Older receipts are wrong.")
        self.assertNotIn(ident, self.ids("--open"))
        self.assertIn(" Still wrong: Older receipts are wrong.", self.factory("entry", "list")[1])


class WorkTests(Road):
    def test_who_works_on_a_step_is_followed_when_the_work_goes_on_in_a_new_session(self):
        self.session("tst-a", runs=False)
        self.session("tst-b")
        self.session("tst-c", branch="other")
        step = {"session": "tst-a"}
        self.assertEqual(entries.at_work(self.cfg, step, ["tst-a", "tst-b"]), "tst-a")
        self.assertEqual(entries.at_work(self.cfg, step, ["tst-c", "tst-b"]), "tst-b")
        self.assertIsNone(entries.at_work(self.cfg, step, ["tst-c"]))
        self.assertIsNone(entries.at_work(self.cfg, {}, ["tst-c"]))

    def test_orient_shows_the_road_and_names_a_session_that_no_longer_runs(self):
        self.assertIn("road: no step ahead is written, so a brief can show none (", self.factory("orient")[1])
        self.session("tst-a"), self.session("tst-gone", branch="old", runs=False)
        a = self.step("Doors", state="now", session="tst-a")
        b = self.step("Windows", state="now", session="tst-gone")
        c = self.step("Shop opens", state="yours")
        out = self.factory("orient")[1]
        self.assertIn(f"  1. now    Doors (tst-a works on it)  [{a}]\n  2. now    Windows (tst-gone no longer runs)  [{b}]\n"
                      f"  3. yours  Shop opens  [{c}]\n", out)
        state.write_json(self.cfg.entries_dir / "x.json", {"schema": "none"})
        self.assertIn(f"road: {self.cfg.entries_dir}/x.json is not an entry", self.factory("orient")[1])


if __name__ == "__main__":
    unittest.main()
