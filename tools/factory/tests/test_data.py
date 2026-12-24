"""Old data against new: which promises count, what is a surprise and stays the same one, how one is settled, the night's round, and
the two gates. The comparison is a stand-in (fakes/compare) that finds what the new copy tells it to; test_the_real_comparison runs
the real one, once, on a table of two rows, where it is installed."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import unittest
from contextlib import redirect_stderr
from datetime import datetime
from pathlib import Path
from unittest import mock

from factory import briefs, comparing, config, copies, entries, gates, guards, nightly, records, state, statements, surprises, words
from factory.tests import test_landing, test_plan_fields, test_questions, test_statements
from factory.tests._kit import FAKES, Kit
from factory.tests._support import TOOLS
from factory.tests.test_goldens import golden
from factory.tests.test_statements import DATA, but

COMPARISON = f"""
        [comparison]
        command = ["{sys.executable}", "{FAKES / 'compare'}"]
        check = "composite:examples"
        published = "{{out}}/published"
        pack = "bundle"
        tags = "sets-v*"
        close = "hold"
        release = "hold"
        """
NIGHT = """
        [nightly]
        store = "store"
        worktrees = "nights"
        gate = "gate/gate"
        yield_s = 0
        [[nightly.repos]]
        name = "composite"
        path = "repos/composite"
        [[nightly.checks]]
        repo = "composite"
        name = "examples"
        reader = "pytest"
        timeout_min = 1
        command = "test ! -e $CTL || cp -r $CTL {out}/published; echo '1 passed'; exit ${CODE:-0}"
        """
RENAMED = {"kind": "values", "table": "people", "rows": 40, "columns": [{"name": "first", "rows": 38}], "text": "40 of 40 people have another first name",
           "shows": [{"what": "Person 1", "before": "Eric", "now": "Megan"}]}
MISS = {"state": "missed", "why": ["number not as stated: The dearest pasta"], "numbers": [
    {"what": "The dearest pasta", "before": 129.99, "now": 7, "expect": {"about": 2, "within_pct": 15}, "status": "missed"}]}


class Data(test_questions.Asked, test_statements.Shop):
    """Plan fin, the made-up shop, and promises about it whose work has landed."""

    extra_toml = Kit.extra_toml + NIGHT + COMPARISON

    def setUp(self):
        super().setUp()
        self.gate_copy()
        self.new = self.root / "new" / "shop"
        self.merged = 0

    def landed(self, said: str = "A price fits its product.", data: dict | None = None, at: str = "2026-01-02T10:00:00", **fields) -> str:
        """The id of a promise whose work was merged at `at`."""
        ident = self.ok("add", given=self.promise(data, said=said, **fields))["id"]
        self.merged += 1
        self.merge("composite", self.merged, at)
        self.ok("set", ident, "--source", f"pr:composite#{self.merged}")
        return ident

    def finds(self, *moved: dict, at: Path | None = None, **more) -> Path:
        """Make a new copy of the shop in which the comparison finds this."""
        at = at or self.new
        self.make_shop(at, 1.89)
        (at / "found.json").write_text(json.dumps({"moved": list(moved), **more}))
        return at

    def data_cmd(self, *argv: str) -> tuple[int, object]:
        code, out = self.factory("data", *argv, "--json")
        return code, json.loads(out[out.index("{") if out.lstrip()[:1] != "[" else 0:])

    def compared(self, *moved: dict, name: str = "shop", **more) -> dict:
        code, k = self.data_cmd("compare", name, "--new", str(self.finds(*moved, **more)))
        self.assertEqual(code, 0, k)
        return k

    def open(self, *argv: str) -> dict[str, list[str]]:
        """Per dataset with something open: the texts of its unsettled surprises."""
        code, found = self.data_cmd("list", *argv)
        self.assertEqual(code, 0, found)
        return {x["set"]: [s["text"] for s in x["unsettled"]] for x in found}

    def key(self, n: int = 0, name: str = "shop") -> str:
        return next(x for x in self.data_cmd("list")[1] if x["set"] == name)["unsettled"][n]["key"]

    def no(self, *argv: str, words: str) -> None:
        code, out = self.factory("data", *argv)
        self.assertEqual(code, 1, out)
        self.assertIn(words, out)

    def yes_of_the_owner(self, source: str | None = "status-page", ruled: bool = True) -> str:
        i = self.asked(test_questions.SMALL)
        if source:
            with mock.patch.object(state, "calling_session", return_value="tst-a" if source == "session" else None):
                state.answer_ask(self.cfg, [], i, words="Leave the names.", source="command-line" if source == "session" else source,
                                 by="tst-a" if source == "session" else None)
            self.factory("inbox", "--mark-seen")
        if ruled:
            code, out = self.factory("record", "--plan", "fin", "--ask", i, "The owner keeps the names.")
            self.assertEqual(code, 0, out)
        return i


# ---------------------------------------------------------------- the forms


class FormTests(unittest.TestCase):
    PROMISE = {**test_statements.PROMISE, "state": "missed", "missed": {"what": "Two orders too many", "detail": "Five came, three were said."}}

    def test_a_missed_promise_says_what_missed(self):
        self.assertEqual(briefs.promise_faults(self.PROMISE), [])
        for change, fault in (({"missed": None}, "goes with the state missed: give it"), ({"state": "kept"}, "goes with the state missed: the state is another"),
                              ({"missed": {"what": "x"}}, "missed has no detail"), ({"missed": "x"}, "missed is not {what"),
                              ({"missed": {**self.PROMISE["missed"], "word": 5}}, "missed has word is not text")):
            with self.subTest(fault=fault):
                given = {k: v for k, v in {**self.PROMISE, **change}.items() if v is not None}
                self.assertTrue(any(fault in f for f in briefs.promise_faults(given)), briefs.promise_faults(given))

    def test_it_is_open_until_there_is_a_word_on_it(self):
        for word, open_ in ({}, True), ({"because": "They came early."}, False), ({"word": "Keep them."}, False):
            e = {**self.PROMISE, "missed": {**self.PROMISE["missed"], **word}}
            self.assertEqual(entries.is_open(e), open_)
        self.assertEqual(briefs.waiting({**e, "beyond": {"what": "x", "detail": "y"}}), "beyond", "both can wait")

    def test_questions_and_units_in_a_statement(self):
        asked = [{"ask": "What is dearest?", "query": "select name from stock limit 1"}]
        number = {**DATA["numbers"][0], "unit": "cents", "before": 12999, "expect": {"about": 200}}
        data = but(asked=asked, numbers=[number])
        self.assertEqual(statements.faults(data), [])
        lines = statements.text(statements.written_out(data))
        self.assertIn("number: The dearest pasta: is $129.99 now and should be about $2.00 (within 15 %)", lines)
        self.assertIn("question: What is dearest?", lines)
        two = [{"name": "shop"}, {"name": "till"}]
        for bad, fault in ((but(asked=[{"ask": "What?"}]), "asked 1 has no query"), (but(asked=[{**asked[0], "query": "drop table x"}]), "query is not one select"),
                           (but(asked=asked, sets=two), "asked 1 does not say of which dataset"), (but(asked=[{**asked[0], "expect": 1}]), "has no field 'expect'"),
                           (but(numbers=[{**number, "unit": 5}]), "unit is not a word")):
            with self.subTest(fault=fault):
                self.assertTrue(any(fault in f for f in statements.faults(bad)), statements.faults(bad))
        self.assertEqual(words.faults({"data": {"asked": [{"ask": "Who?", "query": "select golden from emit"}]}}, []), [], "a query is no text")

    def test_amounts(self):
        for x, unit, said in ((189, "cents", "$1.89"), (-5, "cents", "-$0.05"), (67.49961, "percent", "67.5 %"), (1234, None, "1,234"), (15.0, "days", "15 days"),
                              (0.012345, None, "0.0123"), (0, None, "0")):
            self.assertEqual(statements.amount(x, unit), said)


class LandedTests(Data):
    def test_when_a_promise_landed(self):
        ident = self.ok("add", given=self.promise())["id"]
        self.assertNotIn("landed", self.entry("list")[1]["entries"][0])
        for n, at in (7, "2030-01-02T10:00:00"), (5, "2029-01-01T10:00:00"):
            self.merge("composite", n, at)
        self.ok("set", ident, "--source", "pr:composite#5")
        e = self.ok("set", ident, "--source", "pr:composite#7")
        self.assertEqual(e["landed"][:16], "2030-01-02T10:00")
        e = self.ok("set", ident, "--file", "-", given={"sources": ["pr:composite#7", "pr:composite#5"]})
        self.assertEqual(e["landed"][:16], "2030-01-02T10:00", "the last of its merges")

    def test_a_merge_nobody_can_find_leaves_it_open(self):
        ident = self.ok("add", given=self.promise())["id"]
        self.assertNotIn("landed", self.ok("set", ident, "--source", "pr:composite#99"))

    def test_a_landing_dates_it_by_its_merge(self):
        landing = records.Record(name="tst-a", plan="fin", repo="composite", worktree="/x", branch="b", brief="", continuation=None, tmux="", started=0.0, origin="launch")
        records.save(self.cfg, landing)
        e = {"kind": "promise", "sources": ["report:x", "landing:tst-a"], "at": "2026-01-01T00:00:00+00:00", "changes": []}
        merged = briefs.when("2030-05-05T08:00").timestamp()
        entries._settle_one(self.cfg, e, landing, "pr:composite#3", merged)
        self.assertEqual((e["sources"], briefs.when(e["landed"]).timestamp()), (["report:x", "pr:composite#3"], merged))
        waits = {**e, "sources": ["report:x"], "on_landing": {"state": "kept", "sources": ["report:x", "landing:tst-a"]}, "changes": []}
        waits.pop("landed")
        entries._settle_one(self.cfg, waits, landing, "pr:composite#3", merged)
        self.assertEqual((waits["state"], briefs.when(waits["landed"]).timestamp()), ("kept", merged))


# ---------------------------------------------------------------- which promises count


class HeldTests(Data):
    def held(self, name: str = "shop") -> tuple[str, list[str], dict[str, str]]:
        base, held, left = comparing.held_against(comparing.Records(self.cfg), name)
        return base["id"], [e["said"] for e in held], {x["said"]: x["why"] for x in left}

    def copy_at(self, ident: str, taken: str) -> None:
        """Say when a promise's old copy was taken."""
        old = next(e for e in entries.load_all(self.cfg) if e["id"] == ident)["data"]["sets"][0]["old"]
        path = self.cfg.copies_dir / f"{old}.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), "taken": f"{taken}+00:00"}))

    def test_the_earliest_unfinished_promise_names_the_old_copy_and_the_later_ones_come_along(self):
        first = self.landed("First.", at="2026-01-10T00:00:00")
        self.make_shop(self.data, 5)
        second = self.landed("Second.", at="2026-02-10T00:00:00")
        self.copy_at(first, "2026-01-01T00:00:00")
        self.copy_at(second, "2026-02-01T00:00:00")
        self.ok("add", given=self.promise(said="Not landed."))
        base, held, left = self.held()
        self.assertEqual((held, left), (["First.", "Second."], {"Not landed.": "it has not landed"}))
        self.note.write_text(self.note.read_text().replace("status: active", "status: complete"))  # finished counts once the plan is closed
        self.ok("set", first, "--state", "kept", "--source", "file:/x", "--file", "-", given={"proof": "compared"})
        self.cfg = config.load(self.cfg_path)
        later, held, left = self.held()
        self.assertNotEqual(later, base)
        self.assertEqual(held, ["Second."])
        self.assertIn("it landed before the old copy was taken", left["First."])

    def test_one_that_landed_after_the_copy_was_taken_counts_though_it_began_earlier(self):
        early = self.landed("Early.", at="2026-03-01T00:00:00")
        self.make_shop(self.data, 5)
        late = self.landed("Late.", at="2026-02-10T00:00:00")
        self.copy_at(early, "2026-01-01T00:00:00")
        self.copy_at(late, "2026-02-01T00:00:00")
        r = comparing.Records(self.cfg)
        base = r.old(next(e for e in r.promises if e["id"] == late), "shop")
        self.assertEqual([e["said"] for e in comparing.held_against(r, "shop", base)[1]], ["Early.", "Late."])
        path = self.cfg.entries_dir / f"{early}.json"
        undated = {k: v for k, v in json.loads(path.read_text()).items() if k != "landed"}
        path.write_text(json.dumps(undated))
        self.assertEqual(comparing.held_against(comparing.Records(self.cfg), "shop", base)[2], [], "it is looked up")
        path.write_text(json.dumps({**undated, "sources": ["pr:composite#99"]}))
        r = comparing.Records(self.cfg)
        self.assertEqual([x["why"] for x in comparing.held_against(r, "shop", base)[2]], ["it began with an earlier copy, and nothing says when it landed"])
        why = {e["id"]: comparing.why_open(r, e) for e in r.promises}[early]
        self.assertEqual(why[0], "not compared")
        self.assertIn("nothing says when its work was merged", why[1])

    def test_without_a_copy_or_a_landed_promise_nothing_is_compared(self):
        self.no("compare", "shop", "--new", str(self.data), words="no promise about shop that has landed still has its old copy")
        ident = self.landed()
        copies._delete(self.cfg.copies_dir / next(iter(self.copies()))["id"])
        self.no("compare", "shop", "--new", str(self.data), words="is not whole any more")
        self.no("compare", "shop", "--new", str(self.root / "none"), words="no folder with files is at")
        self.assertEqual(comparing.Records(self.cfg).wanted(), ["shop"], ident)


# ---------------------------------------------------------------- one comparison and what is kept


class CompareTests(Data):
    def test_the_program_gets_files_and_units_come_back(self):
        number = {**DATA["numbers"][0], "unit": "cents", "before": 12999}
        ident = self.landed(data=but(sets=[{"name": "shop", "old": str(self.data)}], numbers=[number], asked=[{"ask": "Who?", "query": "select 1"}]))
        k = self.compared()
        (call,) = self.calls("compare")
        self.assertEqual((call[1], call[2]), ("shop", self.copies()[0]["path"]))
        self.assertEqual((call[4][0]["id"], [set(n) for n in call[4][0]["data"]["numbers"]]), (ident, [{"what", "measure", "expect", "before"}]))
        self.assertIn("asked", call[4][0]["data"])
        p = k["result"]["promises"][0]
        self.assertEqual((p["numbers"][0]["unit"], p["rows"][0]["before"], p["patch"]["rows"][0]["now"]), ("cents", "$129.99", "$0.01"))
        self.assertEqual(json.loads(Path(self.data_cmd("list", "--all")[1][0]["result"]["file"]).read_text())["id"], k["id"])

    def test_each_kind_of_surprise(self):
        self.landed()
        wrong = {"state": "missed", "why": ["x"],
                 "changes": [{"what": "Prices", "status": "missed", "count": 3, "expect": {"is": 2}}, {"what": "Names", "status": "seen"},
                             {"what": "Sizes", "status": "cannot_tell", "because": "two changes cover them"}],
                 "numbers": [{"what": "The dearest pasta", "now": None, "expect": {"about": 2, "within_pct": 15}, "status": "not_measured", "because": "no such table"}],
                 "same": [{"what": "Shelves", "status": "missed", "moved": 1200}],
                 "asked": [{"ask": "What sells best?", "before": "Pasta", "now": "Pans", "status": "changed"}, {"ask": "Who?", "before": "A", "now": "A", "status": "same"},
                           {"ask": "When?", "before": "May", "now": None, "status": "no_more", "because": "no such column"}]}
        k = self.compared({**RENAMED}, promises={"A price fits its product.": wrong})
        self.assertEqual([(s["kind"], s["text"]) for s in k["surprises"]], [
            ("missed", "Prices: 3 rows, should be 2"), ("missed", "Sizes: two changes cover them"), ("missed", "The dearest pasta: no such table"),
            ("missed", "Shelves: should stay, and 1,200 moved"), ("answer", "What sells best? Pasta, now Pans"),
            ("answer", "When? May, and it cannot be asked any more (no such column)"), ("moved", "40 of 40 people have another first name")])
        k = self.compared(promises={"A price fits its product.": {**wrong, "state": "not_done"}})
        self.assertEqual([s["text"].split(":")[0] for s in k["surprises"]], [
            "Nothing of what it said would change has changed", "The dearest pasta", "Shelves", "What sells best? Pasta, now Pans", "When? May, and it cannot be asked any more (no such column)"])
        self.assertEqual(self.compared({**RENAMED, "told_under": []})["surprises"], [], "a promise lets the rest move")

    def test_the_same_finding_is_one_and_another_count_or_row_is_another(self):
        self.landed()
        first = self.compared(RENAMED)
        again = self.compared(RENAMED)
        self.assertEqual((again["id"], again["times"], again["first"]), (first["id"], 2, first["first"]))
        keys = {first["surprises"][0]["key"]}
        for other in ({"rows": 41}, {"shows": [{"what": "Person 1", "before": "Eric", "now": "Paula"}]}, {"columns": [{"name": "last", "rows": 38}]}):
            keys.add(self.compared({**RENAMED, **other})["surprises"][0]["key"])
        self.assertEqual(len(keys), 4)
        self.assertEqual(len(surprises.kept(self.cfg, "shop")), 4)

    def test_since_when(self):
        self.landed()
        other = {**RENAMED, "table": "till", "text": "The till moved"}
        for day, found in ((1, [RENAMED]), (2, []), (3, [RENAMED]), (4, [RENAMED, other])):
            with mock.patch.object(surprises.time, "time", return_value=briefs.when(f"2030-01-0{day}T03:00").timestamp()):
                self.compared(*found)
        (x,) = self.data_cmd("list")[1]
        self.assertEqual([s["since"][:10] for s in x["unsettled"]], ["2030-01-03", "2030-01-04"], "since it is there without a break")
        self.assertEqual(x["since"][:10], "2030-01-03")

    def test_what_cannot_be_compared_is_told_and_noted(self):
        self.landed()
        good = {"schema": "comparison/1", "set": "shop", "promises": [{"entry": None}], "moved": []}
        for found, why in (({"error": "DuckDB is not there"}, "DuckDB is not there"), ({"form": {"schema": "comparison/2"}}, "its answer is not a comparison/1 about shop"),
                           ({"form": good}, "and these promises"), ({"promises": {"A price fits its product.": {"numbers": [{}]}}}, "its answer cannot be read: KeyError"),
                           ({"promises": {"A price fits its product.": {"state": "fine"}}}, "its answer cannot be read")):
            with self.subTest(why=why):
                self.no("compare", "shop", "--new", str(self.finds(**found)), words=why)
                self.assertIn(why, surprises.last_attempt(self.cfg, "shop")["why"])
        with mock.patch.object(comparing, "LIMIT_S", 0.5):
            self.no("compare", "shop", "--new", str(self.finds(hang=True)), words="it took longer than 0.5 s and was stopped")
        self.cfg_path.write_text(self.cfg_path.read_text().replace(sys.executable, "/no/python"))
        self.no("compare", "shop", "--new", str(self.new), words="/no/python cannot be started")
        self.assertEqual(surprises.kept(self.cfg, "shop"), [])
        self.assertIn("comparison: there is no /no/python", state.check(config.load(self.cfg_path)))

    def test_what_to_write_is_proposed(self):
        ident = self.landed()
        self.no("show", "shop", words="no result 'shop' is kept")
        k = self.compared(RENAMED, promises={"A price fits its product.": {**MISS, "patch": {"rows": [{"what": "Pasta", "now": "7"}], "beyond": {"what": "Names.", "detail": "All."}}}})
        code, patch = self.data_cmd("show", "shop", "--patch", ident)
        self.assertEqual(patch["state"], "missed")
        self.assertEqual(patch["missed"], {"what": "The dearest pasta: 7, should be about 2 (within 15 %)", "detail": "Everything else came as it said."})
        e = self.ok("set", ident, "--file", "-", "--source", f"file:{surprises.path(self.cfg, k)}", given=patch)
        self.assertEqual((e["state"], e["beyond"]["what"]), ("missed", "Names."))
        code, out = self.factory("data", "show", k["id"])
        self.assertIn("proposed: missed, because number not as stated", out)
        self.assertIn(f"[{k['surprises'][0]['key']}] missed: The dearest pasta", out)
        self.no("show", "shop", "--patch", "nothing", words="is no promise with a statement")

    def test_a_promise_about_two_datasets_has_no_state_before_both_were_compared(self):
        data = but(sets=[{"name": "shop", "old": str(self.data)}, {"name": "till", "old": str(self.data)}], numbers=[{**DATA["numbers"][0], "set": "till"}])
        ident = self.landed(data=data)
        self.compared()
        self.assertNotIn("state", comparing.proposal(self.cfg, ident))
        self.compared(name="till", promises={"A price fits its product.": {"state": "not_done", "why": ["x"]}})
        patch = comparing.proposal(self.cfg, ident)
        self.assertEqual((patch["state"], patch["missed"]["what"]), ("missed", "Nothing of what it said would change has changed"))


# ---------------------------------------------------------------- settling


class SettleTests(Data):
    def setUp(self):
        super().setUp()
        self.id = self.landed()
        self.compared(RENAMED)

    def test_a_reason_settles_it_and_the_same_one_does_not_ask_again(self):
        self.assertEqual(self.open(), {"shop": ["40 of 40 people have another first name"]})
        key = self.key()
        with self.in_session("control-fin"):
            code, out = self.data_cmd("settle", self.id, key[:5], "--because", "Every name is drawn again when the list grows.")
        self.assertEqual(code, 0, out)
        (s,) = out["entry"]["settled"]
        self.assertEqual((s["key"], s["because"], s["by"], s["kind"]), (key, "Every name is drawn again when the list grows.", "control-fin", "moved"))
        self.compared(RENAMED)
        self.assertEqual(self.open(), {"shop": []}, "its state is still to be decided")
        self.compared({**RENAMED, "rows": 41})
        self.assertEqual(len(self.open()["shop"]), 1, "another one opens it again")
        self.assertIn("settled ", self.factory("data", "show", s["result"])[1])

    def test_what_is_refused(self):
        key, done = self.key(), self.done_entry("report:tst-a")["id"]
        problem = self.ok("add", given={"kind": "problem", "what": "Names moved.", "cost": "None.", "again": "No.", "state": "not_started", "sources": ["report:x"]})["id"]
        for argv, why in (((self.id, "zz", "--because", "x"), "no single unsettled surprise has the key 'zz'"), ((self.id, "", "--because", "x"), "no single unsettled"),
                          ((self.id, key, "--because", " "), "the reason is empty"), ((self.id, key, "--because", "The golden moved"), "because uses 'golden'"),
                          ((self.id, key, "--because", "We saw it last night"), "says 'last night'"), ((done, key, "--because", "x"), "is a done"),
                          ((problem, key, "--because", "x"), f"{key} is told under {self.id}: settle it there"), ((self.id, key, "--ask", "nope"), "no question of that id")):
            with self.subTest(why=why):
                self.no("settle", *argv, words=why)
        self.assertEqual(len(self.open()["shop"]), 1)
        self.ok("withdraw", problem, "not needed")

    def test_the_owners_word_is_the_owners(self):
        key = self.key()
        self.no("settle", self.id, key, "--ask", self.yes_of_the_owner(ruled=False), words="that question is picked up")
        self.factory("record", "--plan", "fin", "--ask", next(iter(self.listed())), "Kept.")
        by_session = self.yes_of_the_owner("session")
        self.no("settle", self.id, key, "--ask", by_session, words="tst-a answered it, and that is not the owner's word")
        said = self.yes_of_the_owner()
        code, out = self.data_cmd("settle", self.id, key, "--ask", said)
        self.assertEqual(code, 0, out)
        self.assertEqual({k: out["entry"]["settled"][0].get(k) for k in ("ask", "word", "from", "because")},
                         {"ask": said, "word": "Leave the names.", "from": "the status page", "because": None})

    def test_an_answer_in_the_conversation_is_the_ruling_that_quotes_it(self):
        i = self.yes_of_the_owner(source=None)
        said = entries.owners_word(self.cfg, i, "fin")
        self.assertEqual((said["word"], said["from"][:17]), ("The owner keeps the names.", "control's ruling:"), "it does not pass for an answer")
        with self.assertRaisesRegex(entries.EntryError, "plan oth has no question"):
            entries.owners_word(self.cfg, i, "oth")

    def test_a_surprise_under_two_promises_is_settled_on_one(self):
        self.landed("Orders follow.")
        self.compared({**RENAMED, "rows": 5, "told_under": [0, 1]})
        self.assertEqual(self.data_cmd("settle", self.id, self.key(), "--because", "They are drawn again.")[0], 0)
        self.assertEqual(self.open(), {"shop": []})

    def test_an_older_result_speaks_for_a_promise_that_no_newer_one_was_asked_about(self):
        store = lambda made, *ids: surprises.store(self.cfg, surprises.record("shop", "x", made, None, list(ids), [], [], {"promises": []}))
        store("2030-01-01T00:00:00+00:00", "other")
        self.assertEqual(len(self.open()["shop"]), 1)
        store("2020-01-01T00:00:00+00:00", self.id)
        self.assertEqual(len(self.open()["shop"]), 1, "one on older data says nothing about today's")
        store("2030-01-01T00:00:00+00:00", self.id)
        self.assertEqual(self.open()["shop"], [])

    def test_the_old_copy_stays_until_it_is_settled(self):
        self.ok("set", self.id, "--state", "kept", "--file", "-", given={"proof": "compared"})
        self.tell(self.id)
        waits = lambda: self.copies()[0]["held_by"][0]["waits_for"]
        self.assertIn("what its comparison found is not settled", waits())
        self.data_cmd("settle", self.id, self.key(), "--because", "They are drawn again.")
        self.assertIsNone(waits())

    def test_taking_the_promise_back_settles_nothing(self):
        self.ok("withdraw", self.id, "not needed")
        self.assertEqual(self.open(), {"shop": ["40 of 40 people have another first name", f"shop was changed by pr:composite#1, which landed, and its promise {self.id} was taken back"]})
        problem = self.ok("add", given={"kind": "problem", "what": "Names moved.", "cost": "None.", "again": "No.", "state": "handled", "sources": ["report:x"]})["id"]
        keys = [self.key(0), self.key(1)]
        other = self.landed("The till has a drawer.", but(sets=[{"name": "till"}]))
        self.no("settle", other, *keys, "--because", "It was stated twice.", words="write the problem")
        self.assertEqual(self.data_cmd("settle", problem, *keys, "--because", "It was stated twice.")[0], 0)
        self.assertNotIn("shop", self.open())

    def test_two_promises_of_one_landing_taken_back_are_one_surprise(self):
        other = self.ok("add", given=self.promise(said="Orders follow.", sources=["report:x"]))["id"]
        self.ok("set", other, "--source", "pr:composite#1")
        for ident in (self.id, other):
            self.ok("withdraw", ident, "not needed")
        self.assertEqual(len(self.open()["shop"]), 2, "the names, and the landing once")

    def test_the_kept_copy_stays_when_something_else_was_found_meanwhile(self):
        surprises.take_copy(self.cfg, "shop", self.new, "shop-x")
        surprises.drop_copy(self.cfg, "shop", unless=lambda: "shop" in entries.unsettled(self.cfg))
        self.assertIsNotNone(surprises.new_copy(self.cfg, "shop"))
        self.assertIsNone(surprises.new_copy(self.cfg, "shop", "shop-y"), "it belongs to one result")

    def test_control_is_told_at_its_next_look(self):
        for command in ("orient", "wake"):
            code, out = self.factory(command, "--plan", "fin")
            self.assertIn("data compared, and yours to settle", out)
            self.assertIn(f"    [{self.key()}] 40 of 40 people have another first name", out)
            self.assertIn(f"{self.id}: its state is still not done (factory data show shop --patch {self.id})", out)
        self.ok("set", self.id, "--state", "kept", "--file", "-", given={"proof": "compared"})
        self.data_cmd("settle", self.id, self.key(), "--because", "They are drawn again.")
        self.assertNotIn("data compared", self.factory("orient", "--plan", "fin")[1])
        self.assertEqual(self.open(), {})
        self.assertEqual(self.open("--all"), {"shop": []})

    def test_a_brief_is_not_given_what_the_machine_found(self):
        self.data_cmd("settle", self.id, self.key(), "--because", "They are drawn again.")
        from factory import writer
        e = self.entry("list")[1]["entries"][0]
        self.assertIn("settled", e)
        self.assertFalse({"settled", "landed", "data"} & set(writer._entry(e, {})))


class BriefTests(Data):
    def test_a_missed_promise_in_a_brief(self):
        ident = self.landed()
        missed = {"what": "Two orders too many", "detail": "Five came, three were said.", "because": "A holiday."}
        p = {"id": "p", "said": "Orders stay.", "state": "missed", "proof": "compared", "rows": [{"what": "Orders", "before": "3", "now": "5"}],
             "missed": missed, "sources": ["report:x"], "entry": ident}
        end = datetime.now().astimezone()
        b = {"schema": "brief/1", "written_by": "t", "headline": "Orders.", "written_at": end.isoformat(), "covers": {"from": "2026-01-01T00:00", "to": end.isoformat()},
             **{part: [] for part in briefs.PARTS}, "promises": [p]}
        self.assertEqual(briefs.faults(self.cfg, b), [])
        self.assertIn("**Done, but not as it said:** Orders stay. Orders: 3, now 5. **Two orders too many.** Five came, three were said. A holiday.", briefs.text(b))
        from factory import writer
        e = {**p, "kind": "promise", "id": ident}
        self.assertEqual(writer._unlike(p, e), [])
        self.assertEqual(writer._unlike({k: v for k, v in p.items() if k != "missed"}, e), ["missed: its record says that something did not come as it said"])


# ---------------------------------------------------------------- the night


class NightTests(Data):
    def night(self, code: int = 0) -> tuple[dict, list[str]]:
        said = []
        with mock.patch.dict(os.environ, {"CTL": str(self.root / "ctl"), "CODE": str(code)}):
            rec = nightly.Night(self.cfg, out=said.append, sleep=lambda s: None, now=datetime(2030, 1, 5, 2, 0)).run()
        return rec, said

    def publishes(self, name: str, *moved: dict, **more) -> None:
        self.finds(*moved, at=self.root / "ctl" / name, **more)

    def test_it_compares_what_is_wanted_and_a_surprise_fails_no_night(self):
        self.landed()
        for name in ("shop", "till"):
            self.publishes(name, RENAMED)
        self.finds(at=self.root / "ctl" / "not-passed" / "pans")
        rec, said = self.night()
        self.assertEqual(rec["status"], "pass", said)
        (one,) = rec["comparisons"]
        self.assertEqual({k: one[k] for k in ("set", "how", "unsettled")}, {"set": "shop", "how": "compared", "unsettled": 1})
        self.assertEqual(rec["signals"], {k: [] for k in rec["signals"]})
        left = Path(rec["dir"]) / "composite-examples" / "published"
        self.assertEqual([p.name for p in left.iterdir()], ["not-passed"], "the copies are gone, what the check set apart is not")
        new = self.data_cmd("list")[1][0]["new_copy"]
        self.assertTrue((Path(new) / "shop.db").is_file(), "what somebody has to explain stays")
        self.assertEqual(json.loads((self.cfg.nightly.store / "runs" / f"{rec['night']}.json").read_text())["comparisons"], rec["comparisons"])
        self.data_cmd("settle", self.data_cmd("list")[1][0]["unsettled"][0]["entries"][0], self.key(), "--because", "They are drawn again.")
        self.assertFalse(Path(new).exists(), "and goes when it is explained")

    def test_the_kept_copy_is_the_one_with_the_newest_finding(self):
        self.landed()
        self.publishes("shop", RENAMED)
        self.night()
        kept = surprises.new_copy(self.cfg, "shop") / "found.json"
        first = kept.stat().st_ino
        self.night()
        self.assertEqual(kept.stat().st_ino, first, "the same finding needs no other copy")
        self.publishes("shop", {**RENAMED, "rows": 7})
        self.night()
        self.assertEqual(json.loads(kept.read_text())["moved"][0]["rows"], 7)
        self.publishes("shop")
        self.night()
        self.assertIsNone(surprises.new_copy(self.cfg, "shop"))

    def test_a_world_that_failed_has_no_copy_and_that_is_said(self):
        self.landed()
        self.finds(at=self.root / "ctl" / "not-passed" / "shop")
        rec, _ = self.night(code=1)
        self.assertEqual((rec["comparisons"][0]["how"], self.calls("compare")), ("no copy", []))
        self.assertIn("its run failed (what it left is in", rec["comparisons"][0]["why"])
        self.assertIn("not compared by the night of 2030-01-05: no copy, its run failed", self.factory("orient", "--plan", "fin")[1])
        shutil.rmtree(self.root / "ctl")
        self.assertIn("or this check does not make it", self.night()[0]["comparisons"][0]["why"])

    def test_a_comparison_that_fails_is_told_and_its_copy_stays_for_a_try_by_hand(self):
        self.landed()
        self.publishes("shop", error="DuckDB is not there")
        rec, said = self.night()
        self.assertEqual((rec["status"], rec["comparisons"][0]["how"]), ("pass", "failed"))
        self.assertIn("nightly [comparison] shop: failed: DuckDB is not there", said)
        copy = Path(rec["dir"]) / "composite-examples" / "published" / "shop"
        (copy / "found.json").unlink()
        self.assertEqual(self.data_cmd("compare", "shop", "--new", str(copy))[0], 0)
        with mock.patch.object(comparing, "Records", side_effect=entries.EntryError("no entry can be read")):
            rec, _ = self.night()
        self.assertEqual((rec["status"], rec["comparisons"][0]["why"]), ("pass", "EntryError: no entry can be read"))

    def test_a_night_that_could_not_prepare_the_repo_says_so_too(self):
        self.landed()
        self.cfg_path.write_text(self.cfg_path.read_text().replace('path = "repos/composite"\n[[nightly.checks]]', 'path = "repos/composite"\nsync = "false"\n[[nightly.checks]]'))
        self.cfg = config.load(self.cfg_path)
        rec, _ = self.night()
        self.assertEqual((rec["status"], rec["comparisons"][0]["how"]), ("fail", "no copy"))

    def test_settled_data_is_compared_while_its_plan_is_open_and_not_after(self):
        ident = self.landed()
        self.publishes("shop")
        self.night()
        self.ok("set", ident, "--state", "kept", "--file", "-", given={"proof": "compared"})
        self.publishes("shop", RENAMED)
        self.night()
        self.assertEqual(len(self.open()["shop"]), 1, "a later night opens it again")
        self.data_cmd("settle", ident, self.key(), "--because", "They are drawn again.")
        self.note.write_text(self.note.read_text().replace("status: active", "status: complete"))
        self.cfg = config.load(self.cfg_path)
        self.assertEqual(self.night()[0]["comparisons"], [])

    def test_the_dry_run_names_it(self):
        said = []
        nightly.Night(self.cfg, dry_run=True, out=said.append).run()
        self.assertTrue(any(line.startswith("[comparison] what it leaves in") for line in said), said)


# ---------------------------------------------------------------- closing a plan


class ClosingTests(Data):
    def check_plan(self, *argv: str) -> tuple[int, dict]:
        return self.data_cmd("check", "--plan", "fin", *argv)

    def codes(self) -> list[str]:
        return [code.split(":")[1] if ":" in code else code for code, _ in gates.closing(self.cfg, "fin")]

    def test_from_no_to_yes(self):
        self.assertEqual(self.check_plan()[0], 0, "no data, nothing to ask")
        ident = self.ok("add", given=self.promise())["id"]
        self.assertEqual(self.codes(), ["not landed"])
        self.merge("composite", 1, "2026-01-02T10:00:00")
        self.ok("set", ident, "--source", "pr:composite#1")
        self.assertEqual(self.codes(), ["not compared"])
        self.compared(RENAMED)
        self.assertEqual(self.codes(), ["undecided", self.key()])
        self.ok("set", ident, "--state", "more_moved", "--file", "-", given={"proof": "compared", "beyond": {"what": "Names", "detail": "All of them."}})
        self.assertEqual(self.codes(), ["beyond", self.key()])
        self.ok("set", ident, "--file", "-", given={"beyond": {"what": "Names", "detail": "All of them.", "because": "They are drawn again."}})
        code, out = self.check_plan()
        self.assertEqual((code, out["ok"], out["problems"]), (1, False, [f"[{self.key()}] shop: 40 of 40 people have another first name"]))
        self.data_cmd("settle", ident, self.key(), "--because", "They are drawn again.")
        self.assertEqual(self.check_plan(), (0, {"ok": True, "problems": [], "owner": None}))
        self.assertEqual(self.factory("data", "check", "--plan", "fin")[1], "YES: plan fin\n")

    def test_what_was_compared_by_hand_names_what_shows_it(self):
        ident = self.landed()
        self.ok("set", ident, "--state", "kept", "--file", "-", given={"proof": "compared"})
        self.assertEqual(self.codes(), ["not compared"])
        self.ok("set", ident, "--source", "file:/compared/by/forge.txt")
        self.assertEqual(self.codes(), [])

    def finished(self) -> str:
        ident = self.landed()
        self.compared()
        self.ok("set", ident, "--state", "kept", "--file", "-", given={"proof": "compared"})
        self.assertEqual(self.codes(), [])
        return ident

    def test_work_that_lands_after_the_comparison_opens_it_again(self):
        ident = self.finished()
        self.merge("composite", 9, "2030-01-01T10:00:00")
        self.ok("set", ident, "--source", "pr:composite#9")
        self.assertEqual(self.codes(), ["not compared"])
        self.compared()
        self.assertEqual(self.codes(), ["not compared"], "the copy is older than the work")
        for p in [self.new, *self.new.rglob("*")]:
            os.utime(p, (2_000_000_000, 2_000_000_000))
        self.assertEqual(self.data_cmd("compare", "shop", "--new", str(self.new))[0], 0)
        self.assertEqual(self.codes(), [])

    def test_a_result_of_the_kit_shows_its_own_dataset_only(self):
        data = but(sets=[{"name": "shop", "old": str(self.data)}, {"name": "till", "old": str(self.data)}], numbers=None)
        ident = self.landed(data=data)
        k = self.compared()
        self.ok("set", ident, "--state", "kept", "--source", f"file:{surprises.path(self.cfg, k)}", "--file", "-", given={"proof": "compared"})
        self.assertEqual(self.codes(), ["not compared"])
        self.assertIn("nobody compared till", self.check_plan()[1]["problems"][0])

    def test_a_comparison_by_hand_counts_from_before_no_later_landing(self):
        ident = self.landed()
        self.ok("set", ident, "--state", "kept", "--source", "file:/compared/by/forge.txt", "--file", "-", given={"proof": "compared"})
        self.assertEqual(self.codes(), [])
        self.merge("composite", 9, "2030-01-01T10:00:00")
        self.ok("set", ident, "--source", "pr:composite#9")
        self.assertEqual(self.codes(), ["not compared"])

    def test_a_release_check_or_an_older_copy_hides_nothing_of_main(self):
        ident = self.landed()
        self.compared(RENAMED)
        older = self.finds(at=self.root / "older")
        for p in older.rglob("*"):
            os.utime(p, (1_000_000_000, 1_000_000_000))
        self.assertEqual(self.data_cmd("compare", "shop", "--new", str(older))[0], 0)
        self.assertEqual(self.codes(), ["undecided", self.key()])
        self.data_cmd("released", "sets-v1", f"shop={self.data}")
        self.assertEqual(self.data_cmd("check", "--release", "sets-v2", f"shop={older}")[0], 0)
        self.assertEqual(self.codes(), ["undecided", self.key()], ident)

    def test_a_night_that_failed_is_told_though_nothing_was_open(self):
        self.finished()
        self.assertEqual(self.open(), {})
        self.no("compare", "shop", "--new", str(self.finds(error="DuckDB is not there")), words="DuckDB is not there")
        self.assertEqual(self.open(), {"shop": []})
        self.assertIn("not compared by hand: failed, DuckDB is not there", self.factory("orient", "--plan", "fin")[1])

    def test_a_new_dataset_has_nothing_to_be_compared_with(self):
        ident = self.landed(data=but(sets=[{"name": "till"}]))
        self.assertEqual(self.codes(), ["undecided"])
        self.ok("set", ident, "--state", "kept")
        self.assertEqual(self.codes(), [])

    def test_the_owner_can_let_it_close_as_it_is_and_only_as_it_is(self):
        self.landed()
        self.compared(RENAMED)
        said = self.yes_of_the_owner()
        code, out = self.check_plan("--ask", said)
        self.assertEqual((code, out["owner"], len(out["problems"])), (0, {"ask": said, "word": "Leave the names.", "from": "the status page"}, 2))
        self.assertEqual(self.check_plan()[0], 0)
        self.compared({**RENAMED, "rows": 5})
        self.assertEqual(self.check_plan()[1]["problems"], [f"[{self.key()}] shop: 40 of 40 people have another first name"], "what came later is not covered")

    def test_the_setting_warn_holds_nothing(self):
        self.landed()
        self.cfg_path.write_text(self.cfg_path.read_text().replace('close = "hold"', 'close = "warn"'))
        code, out = self.factory("data", "check", "--plan", "fin")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("YES: plan fin, with a warning\n  "), out)

    def test_a_plan_closed_by_hand_is_named_until_it_is_settled(self):
        ident = self.landed()
        self.assertEqual(state.check(self.cfg), [])
        self.note.write_text(self.note.read_text().replace("status: active", "status: complete"))
        cfg = config.load(self.cfg_path)
        self.assertEqual(state.check(cfg), ["plan fin is closed, and 1 thing(s) about its data are not settled: factory data check --plan fin"])
        self.assertEqual(self.check_plan()[0], 1, "a closed plan can still be asked about")
        self.ok("set", ident, "--state", "kept", "--source", "file:/x", "--file", "-", given={"proof": "compared"})
        self.assertEqual(state.check(cfg), [])
        self.assertIn("no single controlled plan matches 'nope'", self.factory("data", "check", "--plan", "nope")[1])


class NoteToolTests(Data):
    """`note status <plan> complete` and `note set <plan> status complete` ask first."""

    def setUp(self):
        super().setUp()
        self.cli = test_plan_fields.note_cli()
        self.kit = mock.patch.object(config, "load", side_effect=lambda *a: self.with_vault(self.cfg_path))
        self.load = config.load
        self.kit.start()
        self.addCleanup(self.kit.stop)
        self.vault = self.root

    def with_vault(self, path: Path) -> config.Config:
        cfg = self.load(path)
        cfg.vault_path = self.vault
        return cfg

    def close(self, how: str, status: str = "complete") -> list[str]:
        """Close plan fin; the statuses the note tool wrote."""
        wrote, cfg = [], mock.Mock(vault="V", vault_path=self.root)

        def obsidian(config_, verb, args):
            if verb == "property:set" and args["name"] == "status":
                wrote.append(args["value"])
            return mock.Mock(returncode=0, stdout="", stderr="")
        prop = lambda c, p, name: {"type": "plan", "status": "active"}[name]
        with mock.patch.multiple(self.cli, preflight=mock.DEFAULT, obsidian=obsidian, _read_note_property=prop,
                                 resolve_slug=lambda c, s: Path("plans/the-plan.md")):
            if how == "status":
                self.cli.cmd_status(cfg, "the-plan", status, None)
            else:
                self.cli.cmd_set(cfg, "the-plan", "status", [status])
        return wrote

    def test_it_holds_a_plan_with_unsettled_data_either_way(self):
        self.landed()
        for how in ("status", "set"):
            with self.assertRaisesRegex(self.cli.ValidationError, "(?s)plan fin: its data is not settled:.*nobody compared shop.*data list --plan fin"):
                self.close(how)
            self.assertEqual(self.close(how, "active"), ["active"], "only closing is held")
        self.cfg_path.write_text(self.cfg_path.read_text().replace('close = "hold"', 'close = "warn"'))
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(self.close("status"), ["complete"])
        self.assertIn("warning: plan fin: its data is not settled", err.getvalue())

    def test_a_plan_with_nothing_open_closes(self):
        self.assertEqual([self.close("status"), self.close("set", "wont-do")], [["complete"], ["wont-do"]])
        self.landed()
        self.vault = Path("/another/vault")
        self.assertEqual(self.close("status"), ["complete"], "the kit's plans are elsewhere")

    def test_nobody_could_look_is_no_yes(self):
        self.load = mock.Mock(side_effect=config.ConfigError("no config"))
        with self.assertRaisesRegex(self.cli.ValidationError, "whether plan fin may close cannot be said"):
            self.close("status")

    def test_a_project_without_a_comparison_closes_as_before(self):
        self.landed()
        text = self.cfg_path.read_text()
        self.cfg_path.write_text(text[:text.index("[comparison]")])
        self.assertEqual(self.close("status"), ["complete"])


class UnstatedLandingTests(test_landing.Landing, test_statements.Shop):
    """A landing that overrode the statement stays open until somebody explains it."""

    extra_toml, ALLOWED = test_statements.LandingTests.extra_toml, test_statements.LandingTests.ALLOWED
    ready, moves_shop = test_statements.LandingTests.ready, test_statements.LandingTests.moves_shop

    def test_an_override_leaves_the_dataset_open(self):
        self.moves_shop()
        self.assert_landed(*self.land("--override", "the session began before statements"))
        ((name, (s,)),) = entries.unsettled(self.cfg).items()
        self.assertEqual((name, s["text"], s["plans"]), ("shop", "shop was changed by pr:composite#1, which landed without a statement", ["fin"]))
        self.assertEqual([code for code, _ in gates.closing(self.cfg, "fin")], [s["key"]])
        problem = self.ok("add", given={"kind": "problem", "what": "Prices moved unsaid.", "cost": "None.", "again": "No.", "state": "handled", "sources": ["report:x"]})["id"]
        entries.explain(self.cfg, problem, [s["key"]], "The session began before statements.", None, None)
        self.assertEqual((entries.unsettled(self.cfg), gates.closing(self.cfg, "fin")), ({}, []))


# ---------------------------------------------------------------- a release


class ReleaseTests(Data):
    def setUp(self):
        super().setUp()
        self.packs = self.root / "packs"
        self.packs.mkdir()
        self.v1 = {n: self.pack(n, n) for n in ("shop", "till")}
        code, out = self.data_cmd("released", "sets-v1", *self.v1.values())
        self.assertEqual(code, 0, out)

    def pack(self, name: str, *lines: str, found: dict | None = None, folder: str = "bundle") -> str:
        """`packs/<name>.tar.gz` with a copy under `bundle/` and a file beside it."""
        path = self.packs / f"{name}.tar.gz"
        with tarfile.open(path, "w:gz") as tar:
            for at, text in ((f"{folder}/data", "\n".join(lines)), ("README", "x"), *([(f"{folder}/found.json", json.dumps(found))] if found else [])):
                info = tarfile.TarInfo(at)
                info.size = len(text.encode())
                tar.addfile(info, io.BytesIO(text.encode()))
        return str(path)

    def check_it(self, *paths: str, tag: str = "sets-v2") -> tuple[int, dict]:
        return self.data_cmd("check", "--release", tag, *paths)

    def guard(self, command: str) -> str | None:
        return guards.CHECKS["release"](self.cfg, command, str(self.root))

    def problem(self) -> str:
        return self.ok("add", given={"kind": "problem", "what": "The shop differs unsaid.", "cost": "None.", "again": "No.", "state": "handled", "sources": ["report:x"]})["id"]

    def test_what_readers_have_is_kept_and_nobody_may_remove_it(self):
        self.assertEqual(sorted(c["name"] for c in self.copies()), ["shop", "till"])
        c = self.copies()[0]
        self.assertEqual((list(c["files"]), c["free"], c["readers_have"], c["from"]), (["data"], False, "sets-v1", self.v1[c["name"]]))
        self.assertIn("readers have it: it went out with sets-v1", self.factory("copy", "remove", c["id"])[1])

    def test_the_same_files_need_no_word_and_run_nothing(self):
        self.assertEqual(self.check_it(*self.v1.values()), (0, {"ok": True, "problems": [], "owner": None}))
        self.assertEqual(self.calls("compare"), [])

    def test_data_that_differs_and_nobody_stated_is_held_until_somebody_explains_it(self):
        self.pack("shop", "new", found={"moved": [RENAMED]})
        code, out = self.check_it(*self.v1.values())
        self.assertEqual(code, 1)
        self.assertEqual([p.split("] ", 1)[1] for p in out["problems"]], ["shop: 40 of 40 people have another first name  [no promise states it]"])
        (call,) = self.calls("compare")
        self.assertEqual(call[4], [{"said": comparing.NOBODY, "data": {"sets": [{"name": "shop"}], "changes": [], "rest": "same"}}])
        self.assertEqual(self.open(), {"shop": ["40 of 40 people have another first name"]})
        self.assertEqual(self.data_cmd("settle", self.problem(), self.key(), "--because", "The names were wrong.")[0], 0)
        self.assertEqual(self.check_it(*self.v1.values())[0], 0)

    def test_other_descriptions_that_nobody_stated_are_a_surprise(self):
        found = {"besides": {"texts": {"changed": 3, "new": 0, "gone": 1, "of": 9}, "facts": {"changed": 2}, "files": {"ATLAS.md": "other", "x": "same"}}}
        self.pack("shop", "shop", found=found)
        said = "3 descriptions changed; 1 descriptions are gone; 2 other facts about its columns; the file ATLAS.md is other"
        self.assertIn(f"Beside its rows it differs: {said}", self.check_it(*self.v1.values())[1]["problems"][0])
        self.landed(at="2035-01-01T10:00:00")
        code, out = self.factory("data", "check", "--release", "sets-v2", *self.v1.values())
        self.assertEqual(code, 0, "with a promise they are told, and held against nobody")
        self.assertIn(f"told and held against nobody: {said}", out)
        self.assertIn(f"told and held against nobody: {said}", self.factory("data", "show", "sets-v2-shop")[1])

    def test_a_promise_that_landed_since_speaks_for_it(self):
        ident = self.landed(at="2035-01-01T10:00:00")
        self.pack("shop", "new", found={"promises": {"A price fits its product.": MISS}})
        code, out = self.check_it(*self.v1.values())
        self.assertEqual(code, 1)
        self.assertIn(f"The dearest pasta: 7, should be about 2 (within 15 %)  [{ident}]", out["problems"][0])
        self.assertEqual(self.calls("compare")[0][2], next(c["path"] for c in self.copies() if c["readers_have"] and c["name"] == "shop"))

    def test_a_dataset_that_comes_or_goes(self):
        pans = self.pack("pans", "p")
        code, out = self.check_it(self.v1["shop"], pans)
        self.assertEqual([p.split("] ", 1)[1].split("  [")[0] for p in out["problems"]], [
            "pans: pans is new in sets-v2, and no promise says that it comes", "till: till is not in sets-v2, and readers have it from sets-v1"])
        self.landed("Pans can be bought.", but(sets=[{"name": "pans"}]))
        self.assertEqual(len(self.check_it(self.v1["shop"], pans)[1]["problems"]), 1)

    def test_a_corrected_check_leaves_nothing_behind(self):
        self.assertEqual(self.check_it(self.v1["shop"])[0], 1)
        self.assertEqual(self.open(), {"till": ["till is not in sets-v2, and readers have it from sets-v1"]})
        self.assertIn("sets-v2-till", self.factory("data", "show", "sets-v2-till")[1])
        self.assertEqual(self.data_cmd("settle", self.problem(), self.key(name="till"), "--because", "It was forgotten.")[0], 0)
        self.assertEqual(self.check_it(*self.v1.values())[0], 0)
        self.assertEqual(self.open(), {})
        self.assertEqual(self.check_it(self.v1["shop"], tag="sets-v3")[0], 1, "the next release is asked again")

    def test_a_promise_counts_until_a_release_showed_it(self):
        ident = self.landed(at="2035-01-01T10:00:00")
        said = "A price fits its product."
        self.pack("shop", "early", found={"promises": {said: {"state": "not_done", "why": ["x"]}}})
        self.assertEqual(self.check_it(*self.v1.values())[0], 1)
        self.data_cmd("settle", ident, self.key(), "--because", "It comes with the next release.")
        self.assertEqual(self.check_it(*self.v1.values())[0], 0)
        self.assertEqual(self.data_cmd("released", "sets-v2", *self.v1.values())[0], 0)
        self.pack("shop", "late", found={"promises": {said: MISS}})
        self.assertEqual(self.check_it(*self.v1.values(), tag="sets-v3")[0], 1, "that release did not carry it, so it counts now")
        self.data_cmd("settle", ident, self.key(), "--because", "Seven is what it costs.")
        self.assertEqual(self.check_it(*self.v1.values(), tag="sets-v3")[0], 0)
        self.data_cmd("released", "sets-v3", *self.v1.values())
        self.assertEqual(copies.readers_have(self.cfg)["carries"], {"shop": [ident], "till": []})
        self.pack("shop", "later")
        self.check_it(*self.v1.values(), tag="sets-v4")
        self.assertNotIn("id", self.calls("compare")[-1][4][0], "and it is in what readers have from then on")

    def test_what_cannot_be_compared_is_a_no(self):
        self.pack("shop", "new", found={"error": "DuckDB is not there"})
        self.assertEqual(self.check_it(*self.v1.values())[1]["problems"], ["shop: could not be compared: DuckDB is not there"])
        code, out = self.data_cmd("check", "--release", "sets-v2", *self.v1.values(), "--ask", self.yes_of_the_owner())
        self.assertEqual((code, out["owner"]["word"], len(out["problems"])), (0, "Leave the names.", 1))

    def test_what_is_refused(self):
        odd = self.packs / "notes.txt"
        odd.write_text("x")
        broken = self.packs / "broken.tar.gz"
        broken.write_text("x")
        elsewhere = self.pack("pans", "p", folder="data")
        for argv, why in ((("--release", "sets-v2"), "name the packs"), (("--release", "v2", self.v1["shop"]), "v2 is no dataset release (sets-v*)"),
                          (("--release", "sets-v2/../../x", self.v1["shop"]), "is no dataset release"), (("--release", "sets-v2", str(odd)), "is no pack"),
                          (("--release", "sets-v2", "/no/shop.tar.gz"), "nothing is at"), (("--release", "sets-v2", str(broken)), "cannot be unpacked"),
                          (("--release", "sets-v2", elsewhere), "holds no bundle/"), (("--release", "sets-v2", self.v1["shop"], f"shop={self.v1['till']}"), "two of them are shop"),
                          (("--plan", "fin", self.v1["shop"]), "packs are for --release")):
            with self.subTest(why=why):
                self.no("check", *argv, words=why)
        (self.cfg.state_dir / copies.READERS).unlink()
        self.no("check", "--release", "sets-v2", self.v1["shop"], words="does not know what readers have")

    def test_a_pack_cannot_write_outside_its_folder(self):
        path = self.packs / "shop.tar.gz"
        with tarfile.open(path, "w:gz") as tar:
            for at in ("bundle/data", "bundle/../../../escaped", "/bundle/abs"):
                info = tarfile.TarInfo(at)
                info.size = 1
                tar.addfile(info, io.BytesIO(b"x"))
        with gates._copy_in(self.cfg, path) as folder:
            self.assertEqual([str(p.relative_to(folder)) for p in folder.rglob("*")], ["data"])
        self.assertEqual(list(self.root.rglob("escaped")), [])

    def test_once_it_is_out_readers_have_the_new_ones(self):
        self.pack("shop", "new")
        self.no("released", "sets-v2", *self.v1.values(), words="sets-v2 was not checked against sets-v1, or the check said no")
        self.assertEqual(self.check_it(*self.v1.values())[0], 0)
        self.assertIn("sets-v2 may go out since", self.factory("orient", "--plan", "fin")[1])
        self.no("released", "sets-v2", self.v1["shop"], words="was about other datasets: till")
        checked = Path(self.v1["shop"]).read_bytes()
        self.pack("shop", "newer")
        self.no("released", "sets-v2", *self.v1.values(), words="is not the shop that was checked")
        Path(self.v1["shop"]).write_bytes(checked)
        self.assertEqual(self.data_cmd("released", "sets-v2", *self.v1.values())[0], 0)
        self.assertEqual({(c["name"], c["readers_have"], c["free"]) for c in self.copies()}, {("shop", "sets-v2", False), ("till", "sets-v2", False), ("shop", None, True)})
        self.assertNotIn("may go out since", self.factory("orient", "--plan", "fin")[1])

    def test_the_guard_lets_only_the_checked_files_go_out(self):
        create = f"gh release create sets-v2 -R o/r --notes-file n.md {self.packs}/*.tar.gz"
        self.assertIn("the data of sets-v2 was not checked", self.guard(create))
        self.pack("shop", "new", found={"moved": [RENAMED]})
        self.check_it(*self.v1.values())
        self.assertIn("the check of sets-v2 said no, for 1 reason(s)", self.guard(create))
        self.data_cmd("settle", self.problem(), self.key(), "--because", "The names were wrong.")
        self.check_it(*self.v1.values())
        shop = self.v1["shop"]
        for fine in (create, f"P={self.packs}; T=sets-v2\ngh release create $T --title x \"$P\"/shop.tar.gz", "gh release upload sets-v2 --clobber packs/till.tar.gz",
                     f"cd /x && gh release create 'sets-v2' '{shop}#The shop'", "gh release create v9 anything.zip", "gh release view sets-v3", "gh release edit sets-v3 --latest",
                     "gh release delete sets-v3 --yes", "echo gh release create sets-v3", "gh pr list", f"ls {self.packs} 2>/dev/null && {create}",
                     f"(cd /x && ls); gh release upload sets-v2 packs/shop.tar.gz", "gh release create -dF n.md sets-v2 packs/shop.tar.gz",
                     "make packs && gh release create v9 x.zip", "gh release edit v9 --tag v10"):
            with self.subTest(fine=fine):
                self.assertIsNone(self.guard(fine))
        (self.packs / "extra.tar.gz").write_text("x")
        fine = "gh release upload sets-v2 packs/shop.tar.gz"
        for bad, why in ((f"make packs && {fine}", "make runs first in the same command"), (f"cp new.tgz packs/shop.tar.gz; {fine}", "cp runs first"),
                         (f"echo x > packs/shop.tar.gz && {fine}", "echo runs first"), (f"gh release download sets-v1 -D packs && {fine}", "gh runs first"),
                         ("ls packs/* | xargs gh release upload sets-v2", "a release through xargs"), ("find packs -name '*.gz' -exec gh release upload sets-v2 {} +", "a release through find"),
                         ("bash <<'EOF'\ngh release create sets-v3 x\nEOF", "a release through bash"), ("GH=gh; $GH release create sets-v3 x", "was not checked"),
                         ("$(which gh) release create sets-v3 x", "the name of the command cannot be read"), ("gh release create -dF notes.md sets-v3 x", "of sets-v3 was not checked"),
                         ("T=sets; T+=-v3; gh release create $T x", "of sets-v3 was not checked"), ("function pub { gh release create sets-v3 x; }; pub", "was not checked"),
                         ("gh release edit v9 --tag sets-v3", "does not become a dataset release by a new tag"),
                         ("gh release upload sets-v2 packs/{shop,till}.tar.gz", "a file of the release cannot be read"),
                         ("F='packs/shop.tar.gz packs/till.tar.gz'; gh release upload sets-v2 $F", "a file of the release cannot be read"),
                         (create, "extra.tar.gz is not a file that the check of sets-v2 said yes to"), ("gh release create $TAG x.tar.gz", "the tag of the release cannot be read"),
                         ("gh release upload sets-v2 $(ls packs/*)", "a file of the release cannot be read"), ("gh release upload sets-v2 none.tar.gz", "nothing is at none.tar.gz"),
                         ("bash -c 'gh release create sets-v3 a.tar.gz'", "the data of sets-v3 was not checked"), ("if true; then gh release create sets-v3; fi", "was not checked"),
                         ("X=$(gh release create sets-v3)", "was not checked"), ("GH_TOKEN=\"x y\" gh release create sets-v3", "was not checked"),
                         ("cd $D && gh release upload sets-v2 packs/shop.tar.gz", "where packs/shop.tar.gz lies cannot be read"),
                         ("cd packs && gh release upload sets-v2 packs/shop.tar.gz", "nothing is at packs/shop.tar.gz"), ("GH_TOKEN=x timeout 60 gh release -R o/r create sets-v3", "was not checked")):
            with self.subTest(bad=bad):
                self.assertIn(why, self.guard(bad) or "")
        self.data_cmd("released", "sets-v2", *self.v1.values())
        self.assertIsNone(self.guard(fine), "one that broke off can be sent again")
        self.check_it(*self.v1.values(), tag="sets-v3")
        self.data_cmd("released", "sets-v3", *self.v1.values())
        self.assertIn("the check of sets-v2 was made against sets-v1, and readers have something else now", self.guard(fine))
        with mock.patch.object(guards, "commands", side_effect=ValueError("odd")):
            self.assertIn("could not be read (ValueError: odd)", self.guard(create))
            self.assertIsNone(self.guard("gh pr list"))

    def test_the_setting_warn_asks_that_it_was_checked_and_holds_nothing(self):
        self.cfg_path.write_text(self.cfg_path.read_text().replace('release = "hold"', 'release = "warn"'))
        self.cfg = config.load(self.cfg_path)
        self.pack("shop", "new", found={"moved": [RENAMED]})
        self.assertIn("was not checked", self.guard(f"gh release create sets-v2 {self.v1['shop']}"))
        code, out = self.check_it(*self.v1.values())
        self.assertEqual((code, len(out["problems"])), (0, 1))
        self.assertIsNone(self.guard(f"gh release create sets-v2 {self.v1['shop']}"))


class ConfigTests(Data):
    def test_what_the_section_must_hold(self):
        text = self.cfg_path.read_text()
        for old, new, why in (('close = "hold"', 'close = "maybe"', "comparison.close 'maybe' is not one of hold, warn"), ('close = "hold"\n', "", "has exactly command, check"),
                              ('"composite:examples"', '"composite:none"', "is no nightly check"), ('"{out}/published"', '"/srv"', "must be a folder in the check's own"),
                              ('"{out}/published"', '"{out}/../x"', "must be a folder in the check's own"), ('pack = "bundle"', 'pack = "../x"', "must be a folder inside the pack"),
                              ('tags = "sets-v*"', "tags = 5", "must be texts")):
            with self.subTest(why=why):
                assert old in text
                self.cfg_path.write_text(text.replace(old, new))
                with self.assertRaisesRegex(config.ConfigError, why):
                    config.load(self.cfg_path)

    def test_without_the_section_nothing_is_asked(self):
        text = self.cfg_path.read_text()
        self.cfg_path.write_text(text[:text.index("[comparison]")])
        cfg = config.load(self.cfg_path)
        self.landed()
        self.assertEqual(gates.closing_faults(cfg, "fin"), ([], False))
        self.assertIsNone(guards.CHECKS["release"](cfg, "gh release create sets-v2 x", None))
        self.assertEqual(state.check(cfg), [])


# ---------------------------------------------------------------- the real program, once

REAL = Path("~/projects/fabulexa_ecosystem/compare").expanduser()


@unittest.skipUnless((REAL / "__main__.py").is_file() and (REAL / "tests" / "shop.py").is_file(), "the project's comparison is not on this machine")
class RealTests(Data):
    """The program the owner's project names, on its own made-up shop of a few rows."""

    def setUp(self):
        super().setUp()
        self.cfg_path.write_text(self.cfg_path.read_text().replace(str(FAKES / "compare"), str(REAL)))
        self.cfg = config.load(self.cfg_path)

    def make(self, name: str, change: str) -> Path:
        """A copy of the shop in the published format, made in a process of its own: the test must not load a database library."""
        code = f"import sys; sys.path.insert(0, {str(REAL / 'tests')!r}); from shop import Shop, DAY; from pathlib import Path; s = Shop(); {change}; s.write(Path({str(self.root)!r}) / {name!r})"
        done = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        return self.root / name

    def test_the_real_comparison(self):
        old = self.make("old", "None")
        new = self.make("new", "s.get('stock', 's0').update(prop__price=189); s.get('customer', 'c1').update(prop__industry='Farming')")
        data = {"sets": [{"name": "shop", "old": str(old)}], "rest": "same", "changes": [
                    {"what": "Each price", "table": "records__stock", "columns": ["prop__price"], "rows": {"is": 2}},
                    {"what": "What an order comes to", "table": "records__order", "columns": ["prop__value"]}],
                "numbers": [{"what": "The dearest pasta", "measure": "select max(prop__price) from records__stock where prop__product_name like '%Pasta%'",
                             "before": 12999, "unit": "cents", "expect": {"at_most": 500}}],
                "asked": [{"ask": "Which product is dearest?", "query": "select prop__product_name from records__stock order by prop__price desc limit 1"}]}
        ident = self.landed(data=data)
        code, k = self.data_cmd("compare", "shop", "--new", str(new))
        self.assertEqual(code, 0, k)
        self.assertEqual([s["kind"] for s in k["surprises"]], ["missed", "answer", "moved"], k["surprises"])
        self.assertEqual(k["surprises"][0]["text"], "Each price: 1 rows, should be 2")
        code, i = self.factory("ask", "--about", ident, "--file", self.file({"recommended": "fine", "because": "It is a shop.", "touches": "Nothing else.", "try": "nothing"}))
        self.assertEqual(code, 0, i)
        q = self.show(i.strip())
        self.assertEqual((len(q["about"]["keys"]), "The dearest pasta: $129.99, now $1.89." in q["evidence"]), (3, True), "its words make a question the kit takes")
        patch = comparing.proposal(self.cfg, ident)
        self.assertIn({"what": "The dearest pasta", "before": "$129.99", "now": "$1.89"}, patch["rows"])
        self.assertEqual(self.ok("set", ident, "--file", "-", given=patch)["state"], "missed", "the kit takes what it proposes")
        self.assertEqual(self.data_cmd("compare", "shop", "--new", str(new))[1]["times"], 2, "the same finding has the same keys")


if __name__ == "__main__":
    unittest.main()
