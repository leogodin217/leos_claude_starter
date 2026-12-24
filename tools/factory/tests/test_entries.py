"""Entries: what each kind must have, refusals that name every fault, changes that keep what they replace, and what
`list` gives a page. Their landings are in test_landing.py."""

from __future__ import annotations

import json
import unittest
from unittest import mock

from factory import config, entries, state
from factory.tests._kit import Kit

DONE = {"kind": "done", "title": "Prices fit their products", "detail": "In both shops.",
        "sources": ["pr:composite#5"]}
PROBLEM = {"kind": "problem", "what": "A test run left no record.", "cost": "Small.", "again": "Yes, until it is fixed.",
           "state": "not_started", "sources": ["report:tst-a"]}
PROMISE = {"kind": "promise", "said": "A price fits its product.", "state": "kept", "proof": "compared",
           "rows": [{"what": "Pasta", "before": "$129.99", "now": "$1.89"}],
           "sources": ["pr:composite#5", "ruling:2026-12-23 07:37"]}


class Entries(Kit):
    def at(self, stamp: str) -> None:
        """The next entries are written at this local time."""
        p = mock.patch.object(entries.time, "time", return_value=entries.briefs.when(stamp).timestamp())
        p.start()
        self.addCleanup(p.stop)

    def add(self, given: dict, *argv: str) -> dict:
        code, out = self.entry("add", *argv, given=given)
        self.assertEqual(code, 0, out)
        return out["entry"]

    def refused(self, given, *words: str) -> list[str]:
        code, out = self.entry("add", given=given)
        self.assertEqual((code, out["ok"]), (1, False), out)
        for w in words:
            self.assertTrue(any(w in p for p in out["problems"]), (w, out["problems"]))
        self.assertFalse(list(self.cfg.entries_dir.glob("*.json")))
        return out["problems"]

    def question(self, text: str = "Buy a new till?", plan: str = "fin", *argv: str) -> str:
        """The id of a small question registered by control of `plan`."""
        f = self.root / "q.json"
        f.write_text(json.dumps({"weight": "small", "question": text, "decides": 1, "try": "nothing", "recommended": "yes", "say": "Yes.",
                                 "because": "The old one is slow.", "sources": ["report:tst-a"]}))
        code, out = self.factory("ask", "--plan", plan, "--session", f"control-{plan}", "--file", str(f), *argv)
        self.assertEqual(code, 0, out)
        return out.split()[-1]

    def second_plan(self) -> None:
        other = self.root / "control-b"
        other.mkdir()
        (self.root / "plans" / "b.md").write_text(
            self.note.read_text().replace(str(self.control), str(other)).replace("short-name: fin", "short-name: b"))

    def ids(self, *argv: str) -> list[str]:
        code, out = self.entry("list", *argv)
        self.assertEqual(code, 0, out)
        return [e["id"] for e in out["entries"]]


class AddTests(Entries):
    def test_each_kind_is_stored_with_its_plan_its_time_and_a_name_one_can_read(self):
        self.at("2026-12-23T20:35:12")
        for given, ident in ((DONE, "20261223-prices-fit-their-products"),
                             (PROBLEM, "20261223-a-test-run-left-no-record"),
                             (PROMISE, "20261223-a-price-fits-its-product")):
            e = self.add(given)
            self.assertEqual({k: e[k] for k in given}, given)
            self.assertEqual((e["schema"], e["id"], e["plan"], e["changes"]), ("entry/1", ident, "fin", []))
            self.assertTrue(e["at"].startswith("2026-12-23T20:35:12") and e["at"] == e["written"], e["at"])
            self.assertEqual(json.loads((self.cfg.state_dir / "entries" / f"{ident}.json").read_text()), e)

    def test_the_same_entry_twice_is_one_and_another_with_its_first_words_gets_its_own_name(self):
        first = self.add(DONE)
        self.assertEqual(self.add(DONE), first)
        second = self.add({**DONE, "detail": "In a third shop too."})
        self.assertEqual(second["id"], first["id"] + "-2")
        self.assertEqual(len(self.ids()), 2)

    def test_from_a_file_and_for_people(self):
        f = self.root / "e.json"
        f.write_text(json.dumps(PROBLEM))
        code, out = self.factory("entry", "add", str(f))
        self.assertEqual(code, 0, out)
        self.assertIn("problem, not started  [fin]", out)
        code, out = self.factory("entry", "list")
        self.assertIn("A test run left no record.  Cost: Small. Again? Yes, until it is fixed.", out)

    def test_every_fault_is_named_at_once_and_nothing_is_stored(self):
        self.assertEqual(len(self.refused({"kind": "problem", "what": "PR #12 broke", "state": "open", "costs": "x"},
                                          "no cost", "no again", "state 'open' is not one of needs_you, not_started",
                                          "problem has no field 'costs'", "what uses 'PR #12'", "no sources")), 6)

    def test_what_is_refused(self):
        for given, words in (
                ([1], "an entry is a JSON object"),
                ({"kind": ["done"]}, "kind ['done'] is not one of"),
                ({**DONE, "title": 5, "plan": 5}, "plan is not text"),
                ({**DONE, "sources": [5, None]}, "source None is not"),
                ({**PROMISE, "rows": {}, "state": [1], "proof": {}, "beyond": [1]}, "beyond is not {what"),
                ({**DONE, "sources": 5}, "no sources"),
                ({"kind": "question"}, "kind 'question' is not one of done, problem, promise, step (a question is an ask"),
                ({**DONE, "detail": " "}, "no detail"),
                ({**DONE, "detail": "The golden moved."}, "detail uses 'golden'"),
                ({**DONE, "detail": "Item K3 is in."}, "detail uses 'K3'"),
                ({**DONE, "detail": "It broke last night."}, "detail says 'last night': name the day"),
                ({**DONE, "sources": ["the report"]}, "source 'the report' is not pr:<repo>#<n>"),
                ({**DONE, "sources": ["pr:nowhere#3"]}, "source pr:nowhere#3: no repo of that name in the configuration "
                                                         "(known: composite, forge)"),
                ({**DONE, "sources": ["landing:tst-none"]}, "source landing:tst-none: session tst-none: no record"),
                ({**DONE, "plan": "other"}, "plan: no single controlled plan matches 'other'"),
                ({**PROBLEM, "state": "needs_you"}, "needs you, but names no question"),
                ({**PROMISE, "state": "not_done"}, "shows a change that has not happened"),
                ({**PROMISE, "state": "not_done", "rows": [], "beyond": {"what": "x", "detail": "y"}}, "says that something moved, but nothing is done yet"),
                ({**PROMISE, "state": "more_moved", "beyond": {"what": "x", "detail": "y", "shows": [{"what": "Pasta"}]}}, "beyond: shows has no now"),
                ({**PROMISE, "state": "more_moved"}, "does not say what else moved"),
                ({**PROMISE, "nothing_else": True, "beyond": {"what": "x", "detail": "y"}}, "says nothing else moved"),
                ({**PROMISE, "rows": []}, "no rows"),
                ({**PROMISE, "rows": [{"what": "Pasta"}]}, "a row has no now"),
                ({**PROMISE, "proof": "sure"}, "proof 'sure' is not one of compared, fingerprint, reported")):
            with self.subTest(words=words):
                self.refused(given, words)

    def test_a_fault_is_told_once(self):
        self.assertEqual(self.refused({**PROMISE, "note": 3}), ["note is not text"])

    def test_half_a_character_is_refused_in_a_new_entry_and_in_a_change(self):
        self.refused({**PROMISE, "rows": [{"what": "Pasta \ud83d", "before": "1", "now": "2"}]},
                     "rows 1 what: holds half a character")
        ident = self.add(PROBLEM)["id"]
        code, out = self.entry("set", ident, "--file", "-", given={"cost": "Two \udc00."})
        self.assertEqual(code, 1)
        self.assertIn("cost: holds half a character", out["problems"][0])
        self.assertIn("reason: holds half", self.entry("withdraw", ident, "twice \udcff")[1]["problems"][0])

    def test_ordinary_words_with_a_digit_pass(self):
        self.add({**DONE, "detail": "B2B orders of Q4, from S3, as V2."})

    def test_a_file_that_is_not_json_or_not_there(self):
        f = self.root / "e.json"
        f.write_text("{")
        for path, words in ((f, "is not JSON"), (self.root / "none.json", "No such file")):
            code, out = self.factory("entry", "add", str(path))
            self.assertEqual(code, 1)
            self.assertIn(words, out)

    def test_a_session_of_another_plan_refuses_the_plan_given(self):
        wt = self.worktree("composite", "sprint1")
        self.add_tmux("claude-tst-a", wt, {"FACTORY_ROLE": "worker", "FACTORY_PLAN": "fin"})
        self.second_plan()
        self.refused({**DONE, "plan": "b", "sources": ["landing:tst-a"]}, "the session it names is of plan fin")
        self.refused(DONE, "plan: --plan is needed: 2 plans are controlled")
        self.assertEqual(self.add({**DONE, "sources": ["landing:tst-a"]})["plan"], "fin", "the session's plan")
        self.assertEqual(self.add(DONE, "--plan", "b")["plan"], "b")


class QuestionTests(Entries):
    """The question an entry names is there and is its plan's."""

    def needs(self, ask: str, **more) -> dict:
        return {**PROBLEM, "state": "needs_you", "ask": ask, "plan": "fin", **more}

    def test_a_question_nobody_registered_and_one_of_another_plan_refuse(self):
        self.second_plan()
        mine, other = self.question(), self.question(plan="b")
        self.refused(self.needs("3f2a9c1b7d04"), "ask 3f2a9c1b7d04: plan fin has no question of that id (factory asks")
        self.refused(self.needs(mine[:6]), "has no question of that id")
        self.refused(self.needs(other), f"ask {other}: plan fin has no question of that id, it is of plan b")
        self.refused({**PROMISE, "plan": "fin", "ask": other}, "it is of plan b")
        self.assertEqual(self.add(self.needs(mine))["ask"], mine)

    def test_a_workers_ask_line_is_a_question_too(self):
        self.add_tmux("claude-tst-a", self.worktree("composite", "sprint1"))
        (self.control / "status" / "tst-a.md").write_text("session: tst-a\nask: may I drop the old till?\n")
        self.add(self.needs(state.ask_id("tst-a", "may I drop the old till?")))

    def test_a_settled_question_asks_the_owner_nothing(self):
        gone, old, ruled = self.question("Sell it?"), self.question("Rent one?"), self.question("Buy two?")
        self.assertEqual(self.factory("asks", "withdraw", gone, "--reason", "moot")[0], 0)
        new = self.question("Rent one for a year?", "fin", "--replace", old)
        self.assertEqual(self.factory("record", "--plan", "fin", "--ask", ruled, "Two it is.")[0], 0)
        for ask, words in ((gone, "is withdrawn, so"), (old, f"is replaced by {new}, so"), (ruled, "is ruled, so")):
            self.refused(self.needs(ask), words)
        self.add(self.needs(ruled, state="in_progress"))  # decided, and being done

    def test_an_entry_follows_a_replaced_question_to_the_last_one(self):
        first = self.question("Rent one?")
        ident = self.add(self.needs(first))["id"]
        text = lambda: self.factory("entry", "list")[1]
        self.assertNotIn("took the place of", text())
        second = self.question("Rent one for a year?", "fin", "--replace", first)
        last = self.question("Rent one for two years?", "fin", "--replace", second)
        before = self.snapshot_files()
        (e,) = self.entry("list", "--open")[1]["entries"]
        self.assertEqual((e["id"], e["ask"], e["ask_was"]), (ident, last, first))
        self.assertIn(f"    asks {last}, which took the place of {first}", text())
        self.assertEqual(self.snapshot_files(), before, "the entry says what its writer wrote")
        code, out = self.entry("add", given=self.needs(first))
        self.assertEqual(code, 1)
        self.assertIn(f"is replaced by {last}, so", out["problems"][0], "a new entry names the last one itself")

    def test_an_entry_outlives_its_question(self):
        ask = self.question()
        ident = self.add(self.needs(ask))["id"]
        self.assertEqual(self.factory("asks", "withdraw", ask, "--reason", "moot")[0], 0)
        self.assertEqual(self.entry("set", ident, "--file", "-", given={"cost": "Two queues."})[0], 0)
        self.assertEqual(self.entry("set", ident, "--state", "handled")[0], 0)
        code, out = self.entry("set", ident, "--state", "needs_you")
        self.assertEqual(code, 1)
        self.assertIn("is withdrawn", out["problems"][0])


class ChangeTests(Entries):
    def test_a_change_keeps_what_it_replaces_and_moves_the_time(self):
        self.at("2026-12-22T10:00")
        ident = self.add(PROBLEM)["id"]
        self.at("2026-12-23T11:00")
        code, out = self.entry("set", ident[:14], "--file", "-", "--state", "handled", "--source", "pr:composite#9",
                               given={"again": "No."})
        self.assertEqual(code, 0, out)
        e = out["entry"]
        self.assertEqual((e["state"], e["again"], e["sources"]), ("handled", "No.", ["report:tst-a", "pr:composite#9"]))
        self.assertTrue(e["written"].startswith("2026-12-22T10:00") and e["at"].startswith("2026-12-23T11:00"))
        self.assertEqual(e["changes"], [{"at": e["at"], "was": {
            "state": "not_started", "again": "Yes, until it is fixed.", "sources": ["report:tst-a"]}}])

    def test_a_change_is_checked_whole_and_a_refused_one_changes_nothing(self):
        ident = self.add(PROMISE)["id"]
        before = self.snapshot_files()
        for argv, given, words in ((["--state", "more_moved"], {}, "does not say what else moved"),
                                   ([], {"proof": None}, "proof None is not one of"),
                                   (["--source", "report:x"], {"sources": "abc"}, "sources is not a list"),
                                   ([], {"kind": "done"}, "kind does not change"),
                                   ([], {"id": "x"}, "promise has no field 'id'")):
            with self.subTest(words=words):
                code, out = self.entry("set", ident, "--file", "-", *argv, given=given)
                self.assertEqual(code, 1)
                self.assertTrue(any(words in p for p in out["problems"]), out)
        self.assertEqual(self.entry("set", ident)[1]["problems"], ["give --file, --state, --source or --after"])
        self.assertEqual(self.snapshot_files(), before)

    def test_finished_work_has_no_state(self):
        ident = self.add(DONE)["id"]
        code, out = self.entry("set", ident, "--state", "handled")
        self.assertEqual(code, 1)
        self.assertIn("done has no field 'state'", out["problems"][0])

    def test_an_entry_of_a_closed_plan_can_still_be_settled(self):
        ident = self.add(PROBLEM)["id"]
        self.note.write_text(self.note.read_text().replace("status: active", "status: done"))
        code, out = self.entry("set", ident, "--state", "handled")
        self.assertEqual((code, out["entry"]["plan"]), (0, "fin"))

    def test_a_withdrawn_entry_is_listed_no_more_and_its_file_stays(self):
        ident = self.add(DONE)["id"]
        self.assertEqual(self.entry("withdraw", ident, " ")[0], 1)
        code, out = self.entry("withdraw", ident, "told twice")
        self.assertEqual((code, out["entry"]["withdrawn"]["reason"]), (0, "told twice"))
        self.assertEqual(self.ids(), [])
        self.assertTrue((self.cfg.entries_dir / f"{ident}.json").exists())
        self.assertEqual(self.add(DONE)["id"], ident + "-2", "its name is not used again")

    def test_an_id_that_fits_none_or_two_refuses(self):
        self.add(DONE), self.add(PROBLEM)
        for ident, words in (("2099", "no single entry matches '2099'"), ("20", "(2 do)"), ("", "no entry is named")):
            code, out = self.entry("set", ident, "--state", "handled")
            self.assertEqual(code, 1)
            self.assertIn(words, out["problems"][0])


class ListTests(Entries):
    def test_since_and_open_add_up(self):
        self.at("2026-12-21T09:00")
        old_done, old_problem = self.add(DONE)["id"], self.add(PROBLEM)["id"]
        owed = self.add({**PROMISE, "state": "not_done", "rows": []})["id"]
        self.at("2026-12-23T09:00")
        new = self.add({**DONE, "title": "Orders arrive in order"})["id"]
        self.assertEqual((self.ids()[0], len(self.ids())), (new, 4), "newest first")
        self.assertEqual(self.ids("--since", "2026-12-23T09:00"), [new], "from that minute on")
        self.assertEqual(self.ids("--since", "2026-12-23T09:01"), [])
        self.assertEqual(set(self.ids("--open")), {old_problem, owed})
        self.assertEqual(set(self.ids("--since", "2026-12-22T00:00", "--open")), {new, old_problem, owed})
        self.assertEqual(self.ids("--kind", "promise"), [owed])
        self.assertEqual(len(self.ids("--plan", "fin")), 4)

    def test_what_is_open(self):
        beyond = {"what": "Names moved", "detail": "All of them."}
        cases = [({**PROBLEM, "state": s}, s != "handled") for s in ("not_started", "in_progress", "handled")]
        cases += [({**PROBLEM, "state": "needs_you", "ask": self.question()}, True), (DONE, False), (PROMISE, False),
                  ({**PROMISE, "state": "not_decided", "rows": []}, True),
                  ({**PROMISE, "state": "more_moved", "beyond": beyond}, True),
                  ({**PROMISE, "state": "more_moved", "beyond": {**beyond, "word": "Keep it."}}, False),
                  ({**PROMISE, "state": "more_moved", "beyond": {**beyond, "because": "Your rule."}}, False)]
        for given, open_ in cases:
            with self.subTest(given=given):
                self.assertEqual(self.add(given)["id"] in self.ids("--open"), open_)

    def test_nothing_yet_and_a_time_that_is_none(self):
        self.assertEqual(self.entry("list"), (0, {"entries": [], "waiting": []}))
        self.assertEqual(self.entry("list", "--since", "Monday")[0], 1)
        code, out = self.entry("list", "--plan", "nope")
        self.assertEqual((code, out["problems"]), (1, ["no single controlled plan matches 'nope'"]))

    def test_a_broken_file_is_named_not_left_out(self):
        self.add(DONE)
        bad = self.cfg.entries_dir / "x.json"
        bad.write_text("{")
        code, out = self.entry("list")
        self.assertEqual((code, out["problems"]), (1, [f"{bad} is not an entry (entry/1)"]))


class ConfigTests(Kit):
    def test_the_projects_own_record_words(self):
        self.cfg_path.write_text(self.cfg_path.read_text() + '\n[brief]\nwords = ["zebra"]\n')
        code, out = self.entry("add", given={**DONE, "detail": "Two zebras moved."})
        self.assertEqual((code, out["problems"]), (1, ["detail uses 'zebras'"]))

    def test_a_brief_table_that_is_wrong_does_not_load(self):
        text = self.cfg_path.read_text()
        for extra, words in (('word = ["x"]', "unknown keys word"), ('words = "x"', "words must be a list"),
                             ('repos = [1]', "exactly a name"), ('repos = 3', "exactly a name"),
                             ('[[brief.repos]]\nname = "eco"', "exactly a name, a path and a main"),
                             ('[[brief.repos]]\nname = "forge"\npath = "x"\nmain = "main"', "forge is there already")):
            with self.subTest(words=words):
                self.cfg_path.write_text(f"{text}\n[brief]\n{extra}\n")
                with self.assertRaisesRegex(config.ConfigError, words):
                    config.load(self.cfg_path)
        self.cfg_path.write_text(f"brief = 5\n{text}")
        with self.assertRaisesRegex(config.ConfigError, "brief must be a table"):
            config.load(self.cfg_path)


if __name__ == "__main__":
    unittest.main()
