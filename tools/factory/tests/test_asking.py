"""A question about an entry in one step: what the kit fills in, what it refuses, and what becomes of the owner's answer. The made-up
shop and the stand-in for the comparison are those of test_data."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import sys
import unittest
from contextlib import redirect_stderr
from datetime import datetime
from unittest import mock

from factory import asking, briefs, cli, entries, state, surprises, writer
from factory.tests._kit import PLAN
from factory.tests._support import TOOLS
from factory.tests.test_data import MISS, RENAMED, Data
from factory.tests.test_questions import LARGE

MINE = {"recommended": "fine", "because": "Nobody has seen the old names.", "touches": "Nothing else.", "try": "nothing"}
"""What only control can say."""
WORDED = {**MINE, "entry": {"beyond": {"what": "Every person has a new first name", "detail": "Eric is Megan now."}}}
SAID = "A price fits its product."
TODAY = f"{datetime.now().day} {datetime.now():%B}"


class About(Data):
    def setUp(self):
        super().setUp()
        self.id = self.landed()

    def renamed(self, **more) -> None:
        """The comparison finds the promise kept, and that everybody has another name."""
        self.compared(RENAMED, promises={SAID: {"state": "more_moved", "patch": {
            "state": "more_moved", "rows": [{"what": "The dearest pasta", "before": "$129.99", "now": "$1.89"}],
            "beyond": {"what": "40 of 40 people have another first name.", "detail": "Nothing else moved that was not stated.",
                       "shows": RENAMED["shows"]}}}}, **more)

    def about(self, given: dict | None = WORDED, *argv: str, ident: str | None = None) -> tuple[int, str]:
        code, out = self.factory("ask", "--about", ident or self.id, *(["--file", self.file(given)] if given is not None else []), *argv)
        return code, out.strip()

    def asked_about(self, given: dict | None = WORDED, *argv: str, **kw) -> str:
        code, out = self.about(given, *argv, **kw)
        self.assertEqual(code, 0, out)
        return out

    def is_refused(self, words: str, given: dict | None = WORDED, *argv: str, ident: str | None = None) -> None:
        """Refused, and nothing changed."""
        kept = lambda: ({p.name: p.read_text() for p in self.cfg.entries_dir.glob("*.json")}, sorted(self.cfg.asks_dir.glob("*.json")))
        before = kept()
        code, out = self.about(given, *argv, ident=ident)
        self.assertEqual(code, 1, out)
        self.assertIn(words, out)
        self.assertEqual(kept(), before)

    def the(self, ident: str | None = None) -> dict:
        return entries.find(self.cfg, ident or self.id)

    def answers(self, i: str, option: str | None = None, words: str = "", by: str | None = None, ruled: bool = True) -> str:
        state.answer_ask(self.cfg, [], i, words=words, option=option, source="command-line" if by else "owner-page", by=by)
        self.pick_up()
        code, out = self.factory("record", "--plan", "fin", "--ask", i, "So be it.") if ruled else (0, "")
        self.assertEqual(code, 0, out)
        return out


class AskTests(About):
    def test_one_step_registers_it_from_what_was_found_and_the_promise_names_it(self):
        self.renamed()
        key = self.key()
        i = self.asked_about()
        q, e = self.show(i), self.the()
        self.assertEqual((e["ask"], e["state"], e["proof"], e["rows"][0]["now"]), (i, "more_moved", "compared", "$1.89"))
        self.assertEqual(e["beyond"], {**WORDED["entry"]["beyond"], "shows": RENAMED["shows"]}, "reworded, it keeps its rows")
        self.assertIn(f"file:{surprises.path(self.cfg, surprises.kept(self.cfg, 'shop')[0])}", e["sources"])
        self.assertEqual(q["about"], {"entry": self.id, "keys": [key]})
        self.assertEqual((q["form"], q["state"], q["plan"], q["session"], q["discuss"]), ("full", "open", "fin", "control-fin", "control-fin"))
        self.assertEqual(q["question"], "Every person has a new first name. Is that fine?")
        self.assertEqual(q["why_now"], f"The work is done. It had said: {SAID} Eric is Megan now.")
        self.assertEqual([(o["id"], o["label"]) for o in q["options"]], [("fine", "Fine"), ("back", "Not what I meant")])
        self.assertEqual(q["evidence"], ["The dearest pasta: $129.99, now $1.89.", "Person 1: Eric, now Megan.", "40 of 40 people have another first name."])
        self.assertEqual(q["waiting_costs"], "Every brief tells it again until you have answered. Until then the plan that made it cannot close and "
                                             "the data does not go out to its readers.")
        self.assertIn(f"about: {self.id}, surprises {key}", self.factory("asks", "show", i)[1])

    def test_the_same_command_again_is_the_same_question_and_another_one_takes_its_place(self):
        self.renamed()
        i = self.asked_about()
        self.assertEqual(self.asked_about(), i)
        j = self.asked_about({**WORDED, "touches": "The letters to them."})
        self.assertNotEqual(i, j)
        self.assertEqual((self.show(i)["closed"]["replaced_by"], self.the()["ask"]), (j, j))

    def test_what_control_says_stands_before_what_the_kit_fills_in(self):
        self.renamed()
        small = {**MINE, "weight": "small", "decides": 1, "question": "Keep the new names?", "evidence": None}
        q = self.show(self.asked_about(small))
        self.assertEqual((q["weight"], q["question"], q["say"]), ("small", "Keep the new names?", "Fine"))
        self.assertEqual(len(q["evidence"]), 3, "null is left out, and what is left out is filled in")

    def test_a_draft_is_what_the_command_takes_and_stores_nothing(self):
        self.renamed()
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(cli.main(["--config", str(self.cfg_path), "ask", "--about", self.id, "--draft"]), 0)
        out = json.loads(self.factory("ask", "--about", self.id, "--draft", "--file", self.file(MINE))[1])
        self.assertIn("still wrong: recommended: missing", err.getvalue())
        self.assertEqual(out["entry"]["state"], "more_moved")
        self.assertEqual((self.the().get("ask"), list(self.cfg.asks_dir.glob("*.json"))), (None, []))
        self.assertEqual(self.show(self.asked_about(out))["question"], out["question"])

    def test_a_missed_promise(self):
        self.compared(promises={SAID: MISS})
        q = self.show(self.asked_about(MINE))
        self.assertEqual(q["question"], "The dearest pasta: 7, should be about 2 (within 15 %). Is that fine?")
        self.assertEqual((self.the()["state"], len(q["about"]["keys"])), ("missed", 1))

    def test_a_promise_that_is_not_about_data(self):
        e = self.ok("add", given={"kind": "promise", "said": "The shop opens at eight.", "state": "missed", "proof": "compared", "sources": ["report:x"],
                                  "rows": [{"what": "Opening", "before": "9:00", "now": "8:30"}], "missed": {"what": "It opens at half past eight", "detail": "The bus is late."}})
        i = self.asked_about(MINE, ident=e["id"])
        q = self.show(i)
        self.assertEqual((q["about"], q["waiting_costs"]), ({"entry": e["id"], "keys": []}, "Every brief tells it again until you have answered."))
        self.assertIn("the owner's answer is on it", self.answers(i, "fine"))
        self.assertEqual(self.the(e["id"])["missed"]["word"], f"You accepted it on {TODAY}.")

    def test_what_is_refused(self):
        self.is_refused("nobody compared shop")
        self.renamed()
        done, step = self.done_entry("report:tst-a")["id"], self.ok("add", given={"kind": "step", "what": "The shop", "state": "next", "sources": ["report:x"]})["id"]
        problem = self.ok("add", given={"kind": "problem", "what": "Names moved.", "cost": "None.", "again": "No.", "state": "not_started", "sources": ["report:x"]})["id"]
        self.is_refused("no single entry matches 'nope'", ident="nope")
        self.is_refused(f"{done} is a done", ident=done)
        self.is_refused(f"{step} is a step", ident=step)
        self.is_refused("name the surprises it tells (--key", ident=problem)
        self.is_refused("no single unsettled surprise has the key 'zz'", WORDED, "--key", "zz")
        self.is_refused(f"is told under {self.id}: settle it there", MINE, "--key", self.key(), ident=problem)
        for k in ("recommended", "because", "touches", "try"):
            self.is_refused(f"{k}: missing (a large question needs it)", {x: v for x, v in WORDED.items() if x != k})
        for given, why in (({"because": "The golden moved."}, "because uses 'golden'"), ({"entry": {"note": "The golden moved."}}, "entry: note uses 'golden'"),
                           ({"entry": {"rows": []}}, "entry: no rows"), ({"entry": 5}, "entry: an object of the entry's fields"),
                           ({"entry": {"ask": "x"}}, "entry: ask: not here"), ({"about": "x"}, "about: not a field of a question"),
                           ({"entry": {"beyond": {"because": "It is drawn anew."}}}, "nothing of it waits for a word"),
                           ({"options": [{"id": "yes", "label": "Yes", "result": "x"}, {"id": "no", "label": "No", "result": "y"}]}, "one must have the id fine"),
                           ({"plan": "oth"}, "oth")):
            with self.subTest(why=why):
                self.is_refused(why, {**WORDED, **given})
        for k in ("sources", "data", "kind", "plan", "on_landing"):
            self.is_refused(f"entry: {k}: not here", {**WORDED, "entry": {k: "promise"}})
        other = self.root / "other"
        shutil.copytree(self.control, other)
        (self.root / "plans" / "other-plan.md").write_text(PLAN.format(control=other, handoffs=self.handoffs).replace("short-name: fin", "short-name: oth"))
        self.is_refused("is of plan fin", WORDED, "--plan", "oth")
        code, out = self.about(MINE | {"because": ""}, "--json")
        self.assertEqual((code, json.loads(out)["problems"]), (1, ["because: missing (a large question needs it)"]))

    def test_flags_that_do_not_go_together(self):
        for argv in (("--about", self.id, "--question", "Fine?"), ("--file", self.file(LARGE), "--key", "x"), ("--question", "x", "--draft")):
            self.assertEqual(self.factory("ask", "--plan", "fin", "--session", "control-fin", *argv)[0], 2)

    def test_what_came_as_it_said_has_nothing_to_ask(self):
        self.compared()
        self.is_refused("nothing of it waits for a word, so there is nothing to ask: it is kept", MINE)

    def test_more_than_a_question_shows_needs_a_list_or_a_choice(self):
        many = [{**RENAMED, "table": f"t{n}", "text": f"Table {n} moved"} for n in range(7)]
        self.compared(*many, promises={SAID: {"state": "more_moved", "patch": {"state": "more_moved", "rows": [{"what": "x", "now": "y"}],
                                                                               "beyond": {"what": "Seven tables moved", "detail": "All."}}}})
        self.is_refused("7 surprises are more than a question shows (5)", MINE)
        q = self.show(self.asked_about({**MINE, "decides": 7, "whole_list": "file:~/shed/list.md"}))
        self.assertEqual((q["evidence"][-1], len(q["about"]["keys"])), ("And 2 more of that kind.", 7))
        some = self.show(self.asked_about(MINE, "--key", self.key(0), "--key", self.key(1)))
        self.assertEqual(len(some["about"]["keys"]), 2)

    def test_a_question_about_something_else_is_not_closed_by_the_way(self):
        self.renamed()
        other = self.asked()
        self.ok("set", self.id, "--file", "-", given={"ask": other})
        self.is_refused(f"names question {other} already, and that one is open and about something else")
        self.assertEqual(self.show(other)["state"], "open")
        self.assertEqual(self.show(self.asked_about(WORDED, "--replace", other))["replaces"], other, "when somebody says so")
        self.is_refused("the new one takes the place of that one, not of 0000", WORDED, "--replace", "0000")

    def test_a_change_that_waits_for_its_landing_is_not_asked_about(self):
        self.renamed()
        path = self.cfg.entries_dir / f"{self.id}.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), "on_landing": {"state": "kept", "sources": ["landing:tst-a"]}}))
        self.is_refused("a change of it waits for its landing")

    def test_an_answer_that_control_has_read_is_not_thrown_away(self):
        self.renamed()
        i = self.asked_about()
        self.answers(i, "back", "Give them their names back.", ruled=False)
        self.is_refused(f"question {i} has the owner's answer, and no ruling yet", {**WORDED, "touches": "The letters."})
        self.is_refused(f"question {i} has the owner's answer, and no ruling yet", {**WORDED, "touches": "The letters."}, "--replace", i)

    def test_what_the_comparison_found_is_shown_whatever_control_writes(self):
        self.compared(RENAMED, {**RENAMED, "table": "till", "text": "A golden till moved"}, promises={SAID: {"state": "more_moved"}})
        q = self.show(self.asked_about({**WORDED, "question": "Are the names fine?", "evidence": ["Eric is Megan."]}))
        self.assertEqual(q["evidence"], ["Eric is Megan.", "40 of 40 people have another first name.", "A golden till moved."], "in its own words")
        self.assertEqual(len(q["about"]["keys"]), 2)

    def test_something_new_after_a_promise_was_settled(self):
        self.compared()
        self.ok("set", self.id, "--file", "-", given={"state": "kept", "proof": "compared", "rows": [{"what": "Pasta", "now": "$1.89"}], "nothing_else": True})
        self.renamed()
        i = self.asked_about(MINE)
        self.assertEqual((self.the()["state"], "nothing_else" in self.the(), self.the()["beyond"]["what"]), ("more_moved", False, "40 of 40 people have another first name."))
        self.answers(i, "fine")
        self.compared(RENAMED, {**RENAMED, "table": "till", "text": "The till moved"}, promises={SAID: {**MISS, "patch": {
            "rows": [{"what": "Pasta", "now": "7"}], "beyond": {"what": "The names and the till moved.", "detail": "Both."}}}})
        j = self.asked_about({**MINE, "entry": {"beyond": {"what": "The till moved", "detail": "It stands by the door."}}})
        e = self.the()
        self.assertEqual((e["state"], e["beyond"], "word" in e["missed"]), ("missed", {"what": "The till moved", "detail": "It stands by the door."}, False))
        self.assertEqual(len(self.show(j)["about"]["keys"]), 2)

    def test_a_part_that_has_its_reason_is_not_opened_again_and_goes_when_it_is_not_found_any_more(self):
        self.compared(promises={SAID: MISS})
        missed = {"what": "The pasta costs 7", "detail": "It was to be 2.", "because": "The mill asks more."}
        self.ok("set", self.id, "--file", "-", given={"state": "missed", "proof": "compared", "rows": [{"what": "Pasta", "now": "7"}], "missed": missed})
        self.data_cmd("settle", self.id, self.key(), "--because", "The mill asks more.")
        self.compared(RENAMED, promises={SAID: {**MISS, "patch": {"rows": [{"what": "Pasta", "now": "7"}], "beyond": {"what": "Names.", "detail": "All."}}}})
        i = self.asked_about()
        self.assertEqual((self.the()["state"], self.the()["missed"]), ("missed", missed))
        self.assertNotIn("The pasta costs 7", self.show(i)["question"])
        self.answers(i, "back")
        self.renamed()
        self.asked_about()
        e = self.the()
        self.assertEqual((e["state"], e.get("missed"), e["beyond"]["what"]), ("more_moved", None, "Every person has a new first name"), "the comparison does not find it any more")

    def test_words_on_a_part_that_waits_keep_its_rows_and_a_null_takes_one_out(self):
        self.renamed()
        self.asked_about()
        self.asked_about({**WORDED, "entry": {"beyond": {"what": "New names for all", "shows": None}}})
        self.assertEqual(self.the()["beyond"], {"what": "New names for all", "detail": "Eric is Megan now."})

    def test_what_waiting_costs_where_the_gates_only_warn(self):
        self.cfg_path.write_text(self.cfg_path.read_text().replace('= "hold"', '= "warn"'))
        self.renamed()
        self.assertEqual(self.show(self.asked_about())["waiting_costs"], "Every brief tells it again until you have answered.")

    def test_one_step_at_a_time(self):
        self.renamed()
        with asking.lock(self.cfg):
            p = subprocess.Popen([sys.executable, "-m", "factory", "--config", str(self.cfg_path), "ask", "--about", self.id, "--file", self.file(WORDED)],
                                 cwd=TOOLS, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            with self.assertRaises(subprocess.TimeoutExpired):
                p.wait(1.5)
            self.assertEqual(self.listed(), {})
        self.assertEqual((p.wait(20), len(self.listed())), (0, 1))

    def test_a_question_the_entry_does_not_name_yet_is_named_by_the_same_command(self):
        self.renamed()
        with mock.patch.object(entries, "change", side_effect=entries.EntryError("the disk is full")):
            code, out = self.about()
        self.assertEqual(code, 1)
        self.assertIn("is registered, and", out)
        (i,) = self.listed()
        self.assertEqual((self.asked_about(), self.the()["ask"]), (i, i))


class AnswerTests(About):
    def setUp(self):
        super().setUp()
        self.renamed()
        self.i = self.asked_about()

    def test_a_yes_is_the_owners_word_and_settles_what_was_asked(self):
        out = self.answers(self.i, "fine")
        self.assertIn(f"{self.id}: the owner's answer is on it; 1 surprise(s) settled", out)
        e = self.the()
        self.assertEqual(e["beyond"]["word"], f"You accepted it on {TODAY}.")
        self.assertEqual({k: e["settled"][0][k] for k in ("ask", "word", "from")}, {"ask": self.i, "word": "Fine", "from": "the owner's page"})
        self.assertEqual((self.open(), entries.is_open(e), surprises.new_copy(self.cfg, "shop")), ({}, False, None))

    def test_a_dry_run_says_what_it_would_do_and_does_nothing(self):
        self.answers(self.i, "fine", ruled=False)
        code, out = self.factory("record", "--plan", "fin", "--dry-run", "--ask", self.i, "x")
        self.assertIn(f"would put the owner's answer on {self.id}, and settle 1 surprise(s)", out)
        self.assertNotIn("word", self.the()["beyond"])

    def test_not_what_i_meant_is_their_word_and_settles_nothing(self):
        out = self.answers(self.i, "back", "Give them their names back tomorrow.")
        self.assertIn("it stays open with 1 surprise(s) until it is put right", out)
        e = self.the()
        self.assertEqual(e["beyond"]["word"], f"You said on {TODAY}: “Not what I meant. Give them their names back tomorrow.”")
        self.assertEqual((len(self.open()["shop"]), e["not_accepted"], entries.is_open(e)), (1, self.i, True))
        self.assertNotIn("not_accepted", writer._entry(e, {}))
        (w,) = self.data_cmd("list")[1][0]["waiting"]
        self.assertEqual(w["code"], "not accepted")
        self.ok("set", self.id, "--file", "-", given={"note": "It is being put right."})
        self.assertIn("word", self.the()["beyond"], "the owner's words stay as they are, whatever words entries may use")
        self.assertTrue(entries.is_open(self.the()), "a note puts nothing right")
        self.compared()
        self.ok("set", self.id, "--state", "kept", "--file", "-", given={"beyond": None})
        self.assertFalse(entries.is_open(self.the()))

    def test_no_word_is_put_on_what_the_owner_has_not_seen(self):
        self.ok("set", self.id, "--file", "-", given={"beyond": {"what": "Every order lost its price", "detail": "All 90."}})
        self.compared(RENAMED, {**RENAMED, "table": "orders", "text": "90 orders lost their price"})
        out = self.answers(self.i, "fine")
        self.assertIn("the answer is NOT on it: what waits there was changed after the question was asked", out)
        self.assertNotIn("word", self.the()["beyond"])
        self.assertEqual((self.open(), entries.is_open(self.the())), ({"shop": ["90 orders lost their price"]}, True), "what they were shown is settled")
        self.assertEqual(self.data_cmd("settle", self.id, "--ask", self.i)[0], 1)
        self.assertNotEqual(self.asked_about(), self.i)

    def test_a_part_added_after_the_question_has_no_word(self):
        self.ok("set", self.id, "--file", "-", given={"state": "missed", "missed": {"what": "Half the prices are wrong", "detail": "All old ones."}})
        self.assertIn("NOT on it", self.answers(self.i, "fine"))
        self.assertEqual(("word" in self.the()["missed"], "word" in self.the()["beyond"]), (False, True))

    def test_only_the_promise_it_is_about_gets_the_word(self):
        other = self.ok("add", given={"kind": "promise", "said": "The shop opens at eight.", "state": "missed", "proof": "compared", "sources": ["report:x"], "ask": self.i,
                                      "rows": [{"what": "Opening", "now": "8:30"}], "missed": {"what": "It opens late", "detail": "The bus."}})["id"]
        self.assertNotIn(other, self.answers(self.i, "fine"))
        self.assertNotIn("word", self.the(other)["missed"])

    def test_an_answer_whose_entry_does_not_name_it_is_told(self):
        self.ok("set", self.id, "--file", "-", given={"ask": None})
        self.assertIn(f"{self.id} does not name question {self.i} (any more), so the answer is not on it", self.answers(self.i, "fine"))
        self.assertEqual(len(self.open()["shop"]), 1)

    def test_a_question_that_took_the_place_of_the_one_the_entry_was_written_with(self):
        i = self.asked({**LARGE, "question": "Keep the new names?"}, "--replace", self.i)
        self.assertEqual(self.the()["ask"], self.i)
        self.assertIn("the owner's answer is on it", self.answers(i, "wait"))
        self.assertIn("Leave it until spring", self.the()["beyond"]["word"])

    def test_an_entry_that_cannot_be_written_is_told_and_the_ruling_stands(self):
        with mock.patch.object(entries, "answered", side_effect=OSError("no space")):
            self.assertIn("is not on its entry yet; recording the ruling again puts it there: no space", self.answers(self.i, "fine"))
        self.assertEqual(self.show(self.i)["state"], "ruled")
        self.assertIn("the owner's answer is on it", self.factory("record", "--plan", "fin", "--ask", self.i, "So be it.")[1])
        (self.cfg.entries_dir / "broken.json").write_text("{")
        for dry in ((), ("--dry-run",)):
            code, out = self.factory("record", "--plan", "fin", "--ask", self.i, "x", *dry)
            self.assertEqual(code, 0)
            self.assertIn("broken.json is not an entry", out)

    def test_words_alone_are_theirs_and_control_says_whether_they_accept_it(self):
        out = self.answers(self.i, words="Leave them.")
        key = self.key()
        self.assertIn(f"factory data settle {self.id} <key>... --ask {self.i}", out)
        self.assertTrue(entries.is_open(self.the()))
        self.assertEqual(self.data_cmd("settle", self.id, key, "--ask", self.i)[0], 0)
        self.assertEqual((self.open(), self.the()["beyond"]["word"], entries.is_open(self.the())), ({}, f"You said on {TODAY}: “Leave them.”", False))
        self.assertIn("name what is settled", self.factory("data", "settle", self.id, "--because", "It is so.")[1])

    def test_an_answer_of_a_session_is_not_the_owners_word(self):
        self.assertIn("tst-a answered it, and that is not the owner's word: it still waits", self.answers(self.i, "fine", by="tst-a"))
        self.assertTrue(entries.is_open(self.the()))
        self.assertNotEqual(self.asked_about(), self.i, "it can be asked again")

    def test_an_answer_in_the_conversation_is_put_there_by_settling(self):
        code, out = self.factory("record", "--plan", "fin", "--ask", self.i, "The owner is fine with the names.")
        self.assertIn("no answer is stored", out)
        self.assertTrue(entries.is_open(self.the()))
        self.assertEqual(self.data_cmd("settle", self.id, self.key(), "--ask", self.i)[0], 0)
        self.assertEqual(self.the()["beyond"]["word"], f"Control wrote down on {TODAY} what you said: “The owner is fine with the names.”")

    def test_what_was_found_after_the_question_is_not_settled_by_it(self):
        self.renamed()
        self.compared(RENAMED, {**RENAMED, "table": "till", "text": "The till moved"})
        self.answers(self.i, "fine")
        self.assertEqual(self.open(), {"shop": ["The till moved"]})

    def test_a_promise_named_by_hand_gets_the_word_too(self):
        i = self.asked({**LARGE, "question": "Keep the new names?", "recommended": "fine",
                        "options": [{**LARGE["options"][0], "id": "fine", "label": "Keep them"}, LARGE["options"][1]]})
        self.ok("set", self.id, "--file", "-", given={"ask": i})
        self.answers(i, "fine")
        self.assertEqual(self.the()["beyond"]["word"], f"You said on {TODAY}: “Keep them”")
        self.assertEqual(len(self.open()["shop"]), 1, "such a question does not say which surprises it is about, nor what its options mean")
        self.assertTrue(entries.is_open(self.the()))
        self.assertEqual(self.data_cmd("settle", self.id, "--ask", i)[0], 0)
        self.assertNotIn("not_accepted", self.the(), "control says that it accepts it")

    def test_control_is_told_what_is_with_the_owner_and_a_page_finds_the_question(self):
        (x,) = self.data_cmd("list")[1]
        self.assertEqual((x["unsettled"][0]["ask"], x["waiting"][0]["ask"], x["waiting"][0]["code"]), (self.i, self.i, "beyond"))
        self.assertIn(f"waits for the owner's answer to question {self.i}", x["waiting"][0]["why"])
        out = self.factory("orient", "--plan", "fin")[1]
        self.assertIn(f"1 surprise(s) in question {self.i}, which waits for the owner", out)
        self.assertNotIn(f"[{self.key()}]", out)
        self.assertIn(f"asked: {self.i}", self.factory("data", "list")[1])
        self.answers(self.i, "back", ruled=False)
        self.assertIn(f"in question {self.i}, which waits for your ruling", self.factory("orient", "--plan", "fin")[1])
        self.factory("record", "--plan", "fin", "--ask", self.i, "So be it.")
        self.assertIn(f"[{self.key()}] 40 of 40 people", self.factory("orient", "--plan", "fin")[1], "it is control's again")


class ProblemTests(About):
    def test_what_no_promise_states_is_asked_on_the_problem_that_tells_it(self):
        self.renamed()
        self.ok("withdraw", self.id, "not needed")
        keys = [self.key(0), self.key(1)]
        problem = self.ok("add", given={"kind": "problem", "what": "People have new names", "cost": "Nobody was told.", "again": "No.", "state": "not_started",
                                        "sources": ["report:x"]})["id"]
        self.is_refused("entry: no cost", {**MINE, "entry": {"cost": None}}, "--key", keys[0], ident=problem)
        self.assertIn("it stays open with 1 surprise(s)", self.answers(self.asked_about(MINE, "--key", keys[0], "--key", keys[0][:6], ident=problem), "back"))
        i = self.asked_about(MINE, "--key", keys[0], "--key", keys[1], ident=problem)
        q, e = self.show(i), self.the(problem)
        self.assertEqual((e["state"], e["ask"], q["about"]["keys"]), ("needs_you", i, keys))
        self.assertEqual(q["question"], "People have new names. Is that fine?")
        self.assertEqual(q["evidence"], ["40 of 40 people have another first name.", "shop was changed without a word beforehand."], "no number of a landing")
        out = self.answers(i, "fine")
        self.assertIn(f"{problem} waited for this answer: say how it stands now", out)
        self.assertIn("2 surprise(s) settled", out)
        self.assertNotIn("shop", self.open())


class BriefTests(About):
    """The brief carries the question on the promise, its check holds it to that, and the kit puts it in for the writer."""

    def setUp(self):
        super().setUp()
        self.renamed()
        self.i = self.asked_about()
        q, e = self.show(self.i), self.the()
        self.decision = {k: q[k] for k in ("weight", "question", "why_now", "options", "recommended", "because", "evidence", "touches", "waiting_costs",
                                           "discuss", "sources")} | {"id": "names", "ask": self.i}
        self.promised = {"id": "p", "entry": self.id, "ask": self.i, "decision": "names", **{k: e[k] for k in ("said", "state", "proof", "rows", "beyond", "sources")}}

    def faults(self, decisions: list | None = None, **change) -> list[str]:
        end = datetime.now().astimezone()
        b = {"schema": "brief/1", "written_by": "t", "headline": "Names.", "written_at": end.isoformat(), "covers": {"from": "2026-01-01T00:00", "to": end.isoformat()},
             **{part: [] for part in briefs.PARTS}, "decisions": [self.decision] if decisions is None else decisions,
             "promises": [{k: v for k, v in {**self.promised, **change}.items() if v is not None}], "also_landed": [{"what": "x", "sources": ["pr:composite#1"]}]}
        found = [f for f in briefs.check(self.cfg, b)[0] if f.startswith("promise")]
        self.warned = [] if found else briefs.warnings(self.cfg, b)
        return found

    def test_the_check(self):
        self.assertEqual((self.faults(), self.warned), ([], []))
        self.assertEqual(self.faults(decision=None), [], "the page finds the decision by the same ask")
        self.assertEqual(self.faults(ask=None), [], "the decision alone does as well")
        self.assertEqual(self.faults(ask="nope", decision=None), ["promise p: ask 'nope': there is no such question (factory asks --all lists them)"])
        self.assertEqual(self.faults(beyond="nothing else"), ["promise p: beyond is not {what, detail, ...}"], "said, so that its writer can correct it")
        self.assertEqual(self.faults(decision="nobody"), ["promise p: decision 'nobody' is none of this brief's"])
        self.assertEqual(self.faults([], decision=None), [f"promise p: ask {self.i}: no decision of this brief asks it"])
        self.assertEqual(self.faults([self.decision, {**self.decision, "id": "other", "ask": None}], decision="other"), [f"promise p: decision 'other' does not ask {self.i}"])
        self.assertEqual(self.faults(ask=5)[0], "promise p: ask is not text")
        self.answers(self.i, "fine")
        self.assertEqual(self.faults([], ask=None, decision=None, beyond=self.the()["beyond"]), [], "answered, it waits for nothing")
        self.assertEqual(self.faults([], decision=None, beyond=self.the()["beyond"]), [], "and a question that is settled needs no decision")

    def test_a_word_that_nobody_asks_for_is_a_warning_and_keeps_no_brief_back(self):
        """Not even when the entry has a question: it may have been asked after the records were gathered, or be one that no decision can ask."""
        self.assertEqual((self.faults([], ask=None, decision=None), self.warned), ([], ["cannot be answered from the page, for want of an ask: promise p"]))
        self.faults([], ask=None, decision=None, beyond={**self.promised["beyond"], "needs_word": False})
        self.assertEqual(self.warned, [])

    def test_the_kit_puts_it_in_for_the_writer(self):
        given = writer._entry(self.the(), {})
        self.assertEqual(given["ask"], self.i)
        said = {"decisions": [{"id": "names", "ask": self.i}], "promises": [
            {"id": "p", "entry": self.id, "decision": "made-up"}, {"id": "q", "entry": "other", "ask": self.i}, {"id": "r", "decision": "names"},
            {"id": "s", "decision": "gone"}, {"id": "t", "entry": ["x"], "decision": ["y"]}]}
        writer._filled(said, {}, [], {}, {self.id: self.i, "other": "ruled"})
        self.assertEqual(said["promises"], [{"id": "p", "entry": self.id, "ask": self.i, "decision": "names"}, {"id": "q", "entry": "other"},
                                            {"id": "r", "decision": "names"}, {"id": "s"}, {"id": "t", "entry": ["x"]}])


if __name__ == "__main__":
    unittest.main()
