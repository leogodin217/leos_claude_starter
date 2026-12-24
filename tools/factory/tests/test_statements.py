"""What work on data says beforehand: the form of a statement, when it may be given, the old copies it keeps and when
one may go, and the landing that asks for it."""

from __future__ import annotations

import copy
import io
import json
import os
import re
import sqlite3
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from factory import briefs, config, copies, entries, goldens, statements
from factory.tests._kit import Kit
from factory.tests._support import TOOLS
from factory.tests.test_goldens import golden
from factory.tests.test_landing import Landing

EXAMPLES = TOOLS.parent / "docs" / "sprints" / "center" / "d1-examples"
DATA = {
    "sets": [{"name": "shop"}],
    "changes": [{"what": "The price of each product", "table": "stock", "columns": ["price"], "rows": {"is": 2}}],
    "numbers": [{"what": "The dearest pasta", "measure": "select max(price) from stock where name = 'pasta'",
                 "before": 129.99, "expect": {"about": 2}}],
    "rest": "same",
}
PROMISE = {"kind": "promise", "said": "A price fits its product.", "state": "not_done", "proof": "reported",
           "rows": [{"what": "Pasta", "now": "$129.99"}], "sources": ["report:tst-a"]}


def but(**changes) -> dict:
    """DATA with other fields; None takes one out."""
    return {k: v for k, v in {**copy.deepcopy(DATA), **changes}.items() if v is not None}


def change(**fields) -> dict:
    return but(changes=[{k: v for k, v in {**DATA["changes"][0], **fields}.items() if v is not None}])


def number(**fields) -> dict:
    return but(numbers=[{k: v for k, v in {**DATA["numbers"][0], **fields}.items() if v is not None}])


class FormTests(unittest.TestCase):
    def test_what_passes(self):
        for data in (DATA, but(numbers=None), but(changes=[], numbers=None),
                     change(how="new", rows={"at_least": 1, "at_most": 9}, columns=None, where="price > 5"),
                     change(how="gone", rows=None), change(how="anything", columns=None, table="*"),
                     but(rest="moves", because="The shop starts anew.", same=[{"what": "Names", "table": "stock",
                                                                               "columns": ["name"]}]),
                     number(expect={"moves": "down"}, before=None), number(expect={"about": 5, "within_pct": 1}),
                     number(measure="select count(*) from stock where name = 'a;b'"), but(sets=[{"name": "Shop.v2"}]),
                     {**change(table="*", columns=["number"]), "numbers": []},
                     but(sets=[{"name": "shop"}, {"name": "till-2"}], numbers=[{**DATA["numbers"][0], "set": "till-2"}])):
            with self.subTest(data=data):
                self.assertEqual(statements.faults(data), [])

    def test_each_fault_is_named(self):
        for data, words in (
                (5, "data is not {sets"), (but(sets=None), "data names no dataset"), (but(sets=[]), "names no dataset"),
                (but(sets=[{"name": "The Shop"}]), "dataset name 'The Shop' is not letters"),
                (but(sets=[{"name": "shop", "old": 5}]), "old of shop is not a path"),
                (but(sets=[{"name": "shop", "new": "x"}]), "a dataset has no field 'new'"),
                (but(sets=[{"name": "shop"}] * 2), "names a dataset twice"),
                (but(tables=[]), "data has no field 'tables'"),
                (but(changes=None), "data has no changes"), (but(changes={"what": "x"}), "changes is not a list"),
                (change(what=None), "changes 1 has no what"), (change(table=" "), "changes 1 has no table"),
                (change(colums=["x"]), "changes 1 has no field 'colums'"),
                (change(columns="price"), "columns is not a list of names"),
                (change(columns=None), "changes 1 names no columns"), (change(how="more"), "how 'more' is not one of"),
                (change(how="anything"), "anything takes no columns"),
                (change(how="new"), "columns come or go for the whole table"),
                (change(where=""), "changes 1: where is not text"),
                (change(rows=2), "rows is not an expectation"),
                (change(rows={"moves": "up"}), "rows has moves: it takes one of is, about"),
                (change(set="till"), "set 'till' is not one of shop"),
                (number(measure=None), "numbers 1 has no measure"),
                (number(measure="drop table stock"), "measure is not one select"),
                (number(measure="select 1; drop table stock"), "measure is not one select"),
                (number(expect=None), "expect is not an expectation"),
                (number(expect={"is": 1, "about": 2}), "expect has about, is: it takes one of"),
                (number(expect={"within_pct": 5}), "expect has within_pct"),
                (number(expect={"is": "0"}), "is '0' is not a number"), (number(expect={"is": True}), "is not a number"),
                (number(expect={"moves": "sideways"}), "moves 'sideways' is not one of up, down, same"),
                (number(expect={"about": 5, "within_pct": -1}), "within_pct is below 0"),
                (number(expect={"at_least": 3, "at_most": 2}), "at_least is above at_most"),
                (number(expect={"about": 5, "within_pct": 10**400}), "is not a number"),
                (number(expect={"is": float("nan")}), "is not a number"),
                (number(before="129.99"), "before is not a number"),
                (but(sets=[{"name": "shop"}, {"name": "till"}]), "numbers 1 does not say of which dataset"),
                (but(rest=None), "rest None is not one of same, moves"),
                (but(rest="moves"), "the rest moves: say why"),
                (but(because="x"), "same and because are for a rest that moves"),
                (but(same=[]), "same and because are for a rest that moves"),
                (but(rest="moves", because="x", same=[{"what": "Names"}]), "same 1 has no table")):
            with self.subTest(words=words):
                self.assertTrue(any(words in f for f in statements.faults(data)), statements.faults(data))

    def test_a_statement_that_leaves_nothing_to_check_is_refused(self):
        for data in (but(rest="moves", because="All of it.", numbers=None),
                     {**change(table="*", columns=["*"]), "numbers": []},
                     {**change(table="*", columns=None, how="gone"), "numbers": []},
                     {**change(how="anything", columns=None, table="*"), "numbers": []}):
            self.assertEqual(statements.faults(data),
                             ["data leaves nothing to check: where anything may move, give at least one number"])

    def test_the_owner_reads_it_in_sentences(self):
        data = statements.written_out(but(
            sets=[{"name": "shop", "old": "shop-0123456789ab"}, {"name": "till"}],
            numbers=[{"what": "Orders", "set": "shop", "measure": "select 1", "before": 1454, "expect": {"about": 1500}},
                     {"what": "Queues", "set": "till", "measure": "select 1", "expect": {"at_most": 3}}],
            rest="moves", because="The shop starts anew.", same=[{"what": "The names", "table": "stock"}]))
        self.assertEqual(statements.text(data), [
            "In shop (old copy: shop-0123456789ab), till (new):",
            "changes: The price of each product; the number of rows should be 2",
            "number (shop): Orders: is 1,454 now and should be about 1,500 (within 15 %)",
            "number (till): Queues: should be at most 3",
            "stays: The names", "the rest may move: The shop starts anew."])
        self.assertEqual(statements.text(statements.written_out(but(changes=[], numbers=None)))[-1], "nothing changes")

    def test_the_real_promises_of_the_design_pass(self):
        files = sorted(EXAMPLES.glob("*.json"))
        self.assertGreaterEqual(len(files), 5)
        for f in files:
            with self.subTest(f=f.name):
                self.assertEqual(briefs.promise_faults(json.loads(f.read_text())), [])


class Shop(Kit):
    """A tiny made-up dataset, and promises about it."""

    def setUp(self):
        super().setUp()
        self.data = self.root / "published" / "shop"
        self.make_shop(self.data, 129.99)

    def make_shop(self, at: Path, price: float) -> None:
        at.mkdir(parents=True, exist_ok=True)
        (at / "shop.db").unlink(missing_ok=True)
        db = sqlite3.connect(at / "shop.db")
        db.execute("create table stock (name, price)")
        db.executemany("insert into stock values (?, ?)", [("pasta", price), ("pan", 8.99)])
        db.commit(), db.close()
        (at / "about").mkdir(exist_ok=True)
        (at / "about" / "README").write_text("A shop.\n")

    def promise(self, data: dict | None = None, **fields) -> dict:
        return {**PROMISE, "data": data or but(sets=[{"name": "shop", "old": str(self.data)}]), **fields}

    def ok(self, *argv: str, given=None) -> dict:
        code, out = self.entry(*argv, given=given)
        self.assertEqual(code, 0, out)
        return out["entry"]

    def refused(self, *argv: str, given=None, words: str) -> None:
        before = self.snapshot_files()
        code, out = self.entry(*argv, given=given)
        self.assertEqual(code, 1, out)
        self.assertTrue(any(words in p for p in out["problems"]), (words, out["problems"]))
        lock = str(self.cfg.entries_dir / ".lock")
        self.assertEqual({k: v for k, v in self.snapshot_files().items() if k != lock},
                         {k: v for k, v in before.items() if k != lock})

    def copies(self) -> list[dict]:
        code, out = self.factory("copy", "list", "--json")
        self.assertEqual(code, 0, out)
        return json.loads(out)

    def tell(self, entry: str | None, state: str = "kept", to: datetime | None = None, minutes: int = 1) -> tuple[int, str]:
        """`brief add` a brief with this promise, its period ending at `to` (default: `minutes` from now)."""
        end = to or datetime.now().astimezone() + timedelta(minutes=minutes)
        told = {"id": "p", "said": "A price fits its product.", "state": state, "proof": "compared",
                "rows": [{"what": "Pasta", "now": "$1.89"}], "sources": ["report:tst-a"],
                **({"entry": entry} if entry else {})}
        b = {"schema": "brief/1", "written_by": "t", "headline": "Prices fit.", "written_at": end.isoformat(),
             "covers": {"from": (end - timedelta(seconds=30)).isoformat(), "to": end.isoformat()},
             **{part: [] for part in briefs.PARTS}, "promises": [told]}
        with mock.patch("sys.stdin", io.StringIO(json.dumps(b))):
            return self.factory("brief", "add", "-")


class PromiseTests(Shop):
    def test_a_promise_keeps_its_statement_written_out_and_the_old_copy_by_its_id(self):
        e = self.ok("add", given=self.promise())
        (c,) = self.copies()
        self.assertEqual(e["data"]["sets"], [{"name": "shop", "old": c["id"]}])
        self.assertEqual(e["data"]["changes"][0]["how"], "values")
        self.assertEqual(e["data"]["numbers"][0]["expect"], {"about": 2, "within_pct": 15})
        self.assertEqual(self.ok("add", given=self.promise()), e, "the same again is one")
        code, out = self.factory("entry", "list")
        self.assertIn("    changes: The price of each product; the number of rows should be 2\n", out)
        self.assertIn(f"In shop (old copy: {c['id']}):", out)

    def test_check_names_every_fault_and_stores_and_copies_nothing(self):
        before = self.snapshot_files()
        code, out = self.entry("check", given=self.promise())
        self.assertEqual((code, out), (0, {"ok": True, "problems": []}))
        code, out = self.entry("check", given={**self.promise(change(columns=None)), "said": "The golden moves."})
        self.assertEqual((code, len(out["problems"])), (1, 2), out)
        self.assertEqual(self.snapshot_files(), before)

    def test_its_sentences_are_plain_words_and_its_names_are_not_judged(self):
        self.refused("add", given=self.promise(change(what="The golden of item K3 moves")), words="uses 'golden'")
        self.refused("add", given=self.promise(change(what="What broke last night")), words="says 'last night'")
        self.ok("add", given=self.promise(change(table="emit__K3", where="day = 'yesterday' and sha = 'deadbeef00'")))

    def test_a_statement_after_the_work_is_none(self):
        done = {"state": "kept", "rows": [{"what": "Pasta", "before": "$129.99", "now": "$1.89"}]}
        self.refused("add", given=self.promise(**done), words="given and changed only while the promise is")
        self.refused("add", given=self.promise(sources=["pr:composite#5"]), words="names work that has landed")
        plain = self.ok("add", given=PROMISE)["id"]
        other = {"data": but(rest="moves", because="We saw it move.")}
        self.refused("set", plain, "--file", "-", "--state", "kept", given=other, words="only while the promise")
        self.ok("set", plain, "--state", "kept")
        self.refused("set", plain, "--file", "-", given=other, words="only while the promise")
        self.refused("set", plain, "--file", "-", "--state", "not_done", given=other, words="only while the promise")

    def test_a_statement_can_change_before_the_work_and_the_old_one_stays_to_read(self):
        with mock.patch.object(entries.time, "time", return_value=briefs.when("2026-12-22T10:00").timestamp()):
            e = self.ok("add", given=self.promise())
        listed = lambda: self.entry("list")[1]["entries"][0]
        self.assertEqual(listed()["stated"], e["written"])
        amended = {**e["data"], "numbers": [{**e["data"]["numbers"][0], "expect": {"at_most": 5}}]}
        new = self.ok("set", e["id"], "--file", "-", given={"data": amended})
        self.assertEqual(new["changes"][0]["was"], {"data": e["data"]})
        self.assertEqual(listed()["stated"], new["changes"][0]["at"])
        self.ok("set", e["id"], "--source", "report:tst-b")
        self.assertEqual(listed()["stated"], new["changes"][0]["at"], "another change is no new statement")
        self.assertEqual(len(self.copies()), 1, "the copy it had is named by its id")

    def test_only_a_promise_states(self):
        self.refused("add", given={"kind": "done", "title": "Prices", "detail": "They fit.", "sources": ["report:x"],
                                   "data": DATA}, words="done has no field 'data'")

    def test_what_is_not_there_cannot_be_kept(self):
        with_old = lambda old: self.promise(but(sets=[{"name": "shop", "old": old}]))
        (self.root / "empty").mkdir()
        (self.root / "linked").mkdir()
        (self.root / "linked" / "shop").symlink_to(self.data)
        for old, words in ((str(self.root / "nothing"), "nothing is at"), ("~nobody-here/shop", "~nobody-here/shop: "), ("published/shop", "is not a full path"),
                           (str(self.root / "empty"), "nothing is at"), (str(self.root / "linked"), "is a link to a folder"),
                           ("shop-0123456789ab", "no copy shop-0123456789ab of shop is kept")):
            with self.subTest(old=old):
                self.refused("add", given=with_old(old), words=words)
        ident = self.ok("add", given=self.promise())["data"]["sets"][0]["old"]
        self.refused("add", given=self.promise(but(sets=[{"name": "till", "old": ident}])), words="of till is kept")


    def test_a_changed_statement_that_names_the_path_again_keeps_the_copy_it_had(self):
        e = self.ok("add", given=self.promise())
        self.make_shop(self.data, 1.89)  # the data was made again in its place
        new = self.ok("set", e["id"], "--file", "-", given={"data": but(
            sets=[{"name": "shop", "old": str(self.data)}], numbers=None)})
        self.assertEqual(new["data"]["sets"], e["data"]["sets"])
        self.assertEqual([len(c["held_by"]) for c in self.copies()], [1])


class CopyTests(Shop):
    def test_the_copy_stays_as_it_was_when_the_data_is_made_again_in_place(self):
        self.ok("add", given=self.promise())
        with open(self.data / "shop.db", "r+b") as f:  # written over, not replaced
            f.write(b"\0" * 100)
        (c,) = self.copies()
        price = sqlite3.connect(f"file:{c['path']}/shop.db?mode=ro", uri=True).execute(
            "select price from stock where name = 'pasta'").fetchone()
        self.assertEqual(price, (129.99,))
        self.assertEqual((Path(c["path"]) / "about" / "README").read_text(), "A shop.\n")
        self.assertEqual((sorted(c["files"]), c["from"], c["missing"]), (["about/README", "shop.db"], str(self.data), False))
        self.assertFalse(any(p.stat().st_mode & 0o222 for p in [Path(c["path"]), *Path(c["path"]).rglob("*")]), "read only")

    def test_the_same_content_is_kept_once_and_other_content_apart(self):
        first = self.ok("add", given=self.promise())
        self.ok("add", given=self.promise(said="Orders follow the price."))
        self.assertEqual([len(c["held_by"]) for c in self.copies()], [2])
        self.make_shop(self.data, 1.89)
        third = self.ok("add", given=self.promise(said="A price has a history."))
        self.assertNotEqual(third["data"]["sets"], first["data"]["sets"])
        self.assertEqual(len(self.copies()), 2)

    def test_one_file_can_be_a_dataset(self):
        self.ok("add", given=self.promise(but(sets=[{"name": "shop", "old": str(self.data / "shop.db")}])))
        self.assertEqual(list(self.copies()[0]["files"]), ["shop.db"])

    def test_a_full_disk_and_a_file_that_changes_meanwhile_refuse(self):
        full = mock.Mock(free=copies.KEEP_FREE)
        with mock.patch.object(copies.shutil, "disk_usage", return_value=full):
            code, out = self.entry("add", given=self.promise())
        self.assertEqual(code, 1)
        self.assertIn("a copy must leave 10", out["problems"][0])
        real = copies.shutil.copyfile

        def racing(src, dst):
            real(src, dst)
            with open(dst, "ab") as f:
                f.write(b"x")
        with mock.patch.object(copies.shutil, "copyfile", racing):
            code, out = self.entry("add", given=self.promise())
        self.assertEqual(code, 1)
        self.assertIn("changed while it was copied", out["problems"][0])
        self.assertEqual((self.entry("list")[1]["entries"], self.copies()), ([], []))
        self.assertEqual(list(self.cfg.copies_dir.iterdir()), [], "nothing half made stays")

    def test_a_file_that_comes_meanwhile_and_a_folder_that_cannot_be_read_refuse(self):
        real = copies.shutil.copyfile

        def racing(src, dst):
            real(src, dst)
            (self.data / "late").write_text("x")
        with mock.patch.object(copies.shutil, "copyfile", racing):
            self.assertIn("got or lost a file", self.entry("add", given=self.promise())[1]["problems"][0])
        (self.data / "about").chmod(0)
        self.addCleanup((self.data / "about").chmod, 0o755)
        self.assertIn("Permission denied", self.entry("add", given=self.promise())[1]["problems"][0])
        self.assertEqual(self.copies(), [])

    def test_a_copy_that_died_half_way_is_made_again(self):
        with mock.patch.object(Path, "rename", side_effect=OSError("no power")):
            self.assertEqual(self.entry("add", given=self.promise())[0], 1)
        self.assertTrue(self.copies()[0]["missing"], "listed, never hidden")
        ident = self.ok("add", given=self.promise())["data"]["sets"][0]["old"]
        (c,) = self.copies()
        self.assertEqual((c["id"], c["missing"], len(c["held_by"])), (ident, False, 1))
        self.assertEqual(list(self.cfg.copies_dir.glob(".*")), [])

    def test_a_damaged_copy_is_not_taken_for_a_whole_one(self):
        ident = self.ok("add", given=self.promise())["data"]["sets"][0]["old"]
        db = self.cfg.copies_dir / ident / "shop.db"
        good = db.read_bytes()
        db.chmod(0o644)
        db.write_bytes(b"damaged")
        self.ok("add", given=self.promise(said="Again."))
        self.assertEqual(db.read_bytes(), good)


class RemoveTests(Shop):
    def setUp(self):
        super().setUp()
        e = self.ok("add", given=self.promise())
        self.id, self.copy = e["id"], e["data"]["sets"][0]["old"]

    def waits(self) -> str | None:
        (c,) = self.copies()
        (held,) = c["held_by"]
        self.assertEqual(c["free"], held["waits_for"] is None)
        return held["waits_for"]

    def remove(self) -> tuple[int, str]:
        return self.factory("copy", "remove", self.copy)

    def assert_held(self, words: str) -> None:
        self.assertIn(words, self.waits())
        code, out = self.remove()
        self.assertEqual(code, 1)
        self.assertIn(f"{self.id} holds it: ", out)
        self.assertTrue((self.cfg.copies_dir / self.copy / "shop.db").exists())

    def test_a_copy_goes_when_a_brief_told_the_change_and_not_before(self):
        self.assert_held("the work is not done")
        self.assertEqual(self.tell(self.id, "not_done")[0], 0)
        self.assert_held("the work is not done")
        self.ok("set", self.id, "--state", "kept")
        self.assert_held("no brief tells it yet")
        self.assertEqual(self.tell(self.id, to=datetime.now().astimezone() - timedelta(minutes=5))[0], 0)
        self.assert_held("no brief tells it yet")  # its period ends before the change
        self.assertEqual(self.tell(None, minutes=2)[0], 0)
        self.assert_held("no brief tells it yet")  # it names no entry
        self.assertEqual(self.tell(self.id, minutes=3)[0], 0)
        self.assertIsNone(self.waits())
        self.assertIn(f"may go: factory copy remove {self.copy}", self.factory("copy", "list")[1])
        self.assertEqual(self.remove()[0], 0)
        self.assertEqual(self.copies(), [])
        self.assertFalse((self.cfg.copies_dir / self.copy).exists())
        self.assertTrue(json.loads((self.cfg.copies_dir / f"{self.copy}.json").read_text())["removed"])
        self.ok("set", self.id, "--source", "report:tst-b")  # the entry can still be corrected
        self.assertEqual(self.remove()[0], 1, "it is gone already")

    def test_what_sticks_out_keeps_the_copy_until_the_owner_has_spoken(self):
        beyond = {"what": "Names moved", "detail": "All of them."}
        self.ok("set", self.id, "--state", "more_moved", "--file", "-", given={"beyond": beyond})
        self.assert_held("waits for the owner's word")
        self.ok("set", self.id, "--file", "-", given={"beyond": {**beyond, "word": "Keep them."}})
        self.assert_held("no brief tells it yet")

    def test_every_promise_that_holds_it_must_let_go(self):
        other = self.ok("add", given=self.promise(said="Orders follow the price."))["id"]
        self.ok("withdraw", self.id, "not needed")
        self.assertIn(f"{other} holds it", self.remove()[1])
        self.ok("withdraw", other, "not needed")
        self.assertIn("no promise holds it", self.factory("copy", "list")[1])
        self.assertEqual(self.remove()[0], 0)

    def test_control_is_told_which_copies_it_may_remove_and_whose_they_are(self):
        other = self.root / "plans" / "other.md"
        other.write_text(self.note.read_text().replace("short-name: fin", "short-name: oth").replace(
            f"control: {self.control}", f"control: {self.root / 'other'}"))
        for d in ("status", "briefs", "allowed"):
            (self.root / "other" / d).mkdir(parents=True)
        (self.root / "other" / "DECISIONS.md").write_text("# D\n")
        (self.root / "other" / "STATE.md").write_text("# S\n")

        def told(plan: str, command: str = "orient") -> bool:
            code, out = self.factory(command, "--plan", plan)
            self.assertEqual(code, 0, out)
            self.assertEqual("old copies" in out, f"python3 -m factory copy remove {self.copy}" in out)
            return "old copies you may remove now: 1" in out

        self.ok("set", self.id, "--state", "kept")
        self.assertFalse(told("fin"), "no brief has told it")
        self.assertEqual(self.tell(self.id, minutes=1)[0], 0)
        self.assertTrue(told("fin") and told("fin", "wake"))
        self.assertFalse(told("oth"), "another plan's promise held it")
        self.note.write_text(self.note.read_text().replace("status: active", "status: done", 1))
        self.assertTrue(told("oth"), "its plan is closed")
        self.note.write_text(self.note.read_text().replace("status: done", "status: active", 1))
        self.ok("withdraw", self.id, "not needed")
        self.assertTrue(told("fin") and told("oth"), "nobody's any more")
        self.assertEqual(self.remove()[0], 0)
        self.assertFalse(told("fin"))

    def test_a_removed_copy_is_made_again_when_it_is_asked_for(self):
        self.ok("withdraw", self.id, "not needed")
        self.remove()
        self.ok("add", given=self.promise(said="Once more."))
        self.assertEqual([c["id"] for c in self.copies()], [self.copy])

    def test_a_removal_that_dies_leaves_no_half_copy(self):
        self.ok("withdraw", self.id, "not needed")
        with mock.patch.object(copies.shutil, "rmtree", side_effect=OSError("no power")):
            self.assertEqual(self.remove()[0], 1)
        self.assertFalse((self.cfg.copies_dir / self.copy).exists())
        self.ok("add", given=self.promise(said="Once more."))
        (c,) = self.copies()
        self.assertEqual((c["id"], c["missing"]), (self.copy, False))
        self.assertEqual(list(self.cfg.copies_dir.glob(".*")), [])

    def test_a_brief_of_the_same_minute_counts(self):
        now = briefs.when("2030-01-01T07:30:25")
        with mock.patch.object(entries.time, "time", return_value=now.timestamp()):
            self.ok("set", self.id, "--state", "kept")
        self.assertEqual(self.tell(self.id, to=briefs.when("2030-01-01T07:30"))[0], 0)
        self.assertIsNone(self.waits())

    def test_no_other_name_reaches_a_file(self):
        for name in ("../entries", "shop", str(self.data), ""):
            code, out = self.factory("copy", "remove", name)
            self.assertEqual((code, "is kept" in out), (1, True), out)

    def test_a_copy_somebody_deleted_is_named(self):
        copies._delete(self.cfg.copies_dir / self.copy)
        self.assertTrue(self.copies()[0]["missing"])
        self.assertIn("MISSING", self.factory("copy", "list")[1])

    def test_a_brief_cannot_name_what_is_no_promise(self):
        done = self.done_entry("report:tst-a")["id"]
        gone = self.ok("add", given=self.promise(said="Orders follow."))["id"]
        self.ok("withdraw", gone, "not needed")
        for name in ("20300101-none", "../briefs/x", done, gone):
            code, out = self.tell(name)
            self.assertEqual(code, 1)
            self.assertIn(f"promise p: no promise has the entry {name!r}", out)


PUBLISHED = """
        [[repos.goldens]]
        glob = "tests/goldens/published/*.json"
        format = "json"
        data = true
        """


class LandingTests(Landing, Shop):
    """A landing that changes published data was stated beforehand."""

    extra_toml = Kit.extra_toml.replace("        [[repos.goldens]]\n        glob = \"tests/goldens/**", PUBLISHED
                                        + "[[repos.goldens]]\n        glob = \"tests/goldens/**")
    ALLOWED = 'repo = "composite"\n[[move]]\ncause = "prices"\npaths = ["tests/goldens/**/*.json"]\n'

    def ready(self, files: dict[str, str], at: str | None = None) -> None:
        with mock.patch.dict(os.environ, {"GIT_AUTHOR_DATE": at} if at else {}):
            self.prepare("composite", "sprint1", "tst-a", files, self.ALLOWED)
        self.use_gh_origin("composite")  # what the patch took back
        self.gate_run()

    def moves_shop(self, at: str | None = None) -> None:
        self.ready({"tests/goldens/published/shop.json": golden(w__sidecar="s1")}, at)

    def test_without_a_statement_it_refuses_and_with_one_it_lands(self):
        ident = self.ok("add", given=self.promise())["id"]
        self.moves_shop()
        code, out = self.land()
        self.assertEqual((code, self.changing_calls()), (1, []), out)
        self.assertIn("FAIL  statement: shop changes (tests/goldens/published/shop.json), and no promise that names this", out)
        self.assertIn("factory entry set <promise> --source landing:tst-a", out)
        self.ok("set", ident, "--source", "landing:tst-a")
        code, out = self.land()
        self.assert_landed(code, out)
        self.assertIn("what changes in shop was stated beforehand", out)
        (e,) = self.entry("list", "--kind", "promise")[1]["entries"]
        self.assertEqual((e["state"], e["sources"]), ("not_done", ["report:tst-a", "pr:composite#1"]))
        self.refused("set", ident, "--file", "-", given={"data": but(changes=[])}, words="names work that has landed")

    def test_a_statement_for_another_dataset_does_not_count(self):
        ident = self.ok("add", given=self.promise(but(sets=[{"name": "till"}])))["id"]
        self.moves_shop()
        self.ok("set", ident, "--source", "landing:tst-a")
        self.assertIn("shop changes", self.land()[1])

    def test_a_statement_made_after_the_data_moved_is_none(self):
        self.moves_shop(at="2026-12-01T10:00:00")
        self.ok("add", given=self.promise(sources=["landing:tst-a"]))
        code, out = self.land()
        self.assertEqual(code, 1, out)
        self.assertIn("after the branch first moved the data (2026-12-01T10:00)", out)

    def at(self, stamp: str, *argv: str, given=None) -> dict:
        with mock.patch.object(entries.time, "time", return_value=briefs.when(stamp).timestamp()):
            return self.ok(*argv, given=given)

    def test_a_late_statement_beside_an_early_one_refuses(self):
        early = self.at("2026-12-01T09:00", "add", given=self.promise())["id"]
        self.moves_shop(at="2026-12-01T10:00:00")
        self.ok("set", early, "--source", "landing:tst-a")
        late = self.ok("add", given=self.promise(said="Orders follow.", sources=["landing:tst-a"]))["id"]
        code, out = self.land()
        self.assertEqual(code, 1, out)
        self.assertIn(f"shop: {late} was stated", out)
        self.assertNotIn(f"shop: {early} was stated", out)

    def test_a_statement_does_not_wait_for_a_landing(self):
        ident = self.ok("add", given=PROMISE)["id"]
        self.moves_shop()
        data = {"data": self.promise()["data"]}
        self.refused("set", ident, "--source", "landing:tst-a", "--file", "-", given=data,
                     words="a statement does not wait for a landing")
        self.ok("set", ident, "--file", "-", given=data)
        self.ok("set", ident, "--source", "landing:tst-a")
        self.assertEqual(len(self.copies()[0]["held_by"]), 1)

    def test_a_first_move_before_a_merge_of_main_still_counts(self):
        self.moves_shop(at="2026-12-01T10:00:00")
        main, new = self.repos["composite"], "tests/goldens/published/shop.json"
        self.commit(main, {new: golden(w__sidecar="main")})
        with mock.patch.dict(os.environ, {"GIT_AUTHOR_DATE": "2026-12-03T10:00:00"}):
            self.git(self.wt, "merge", "-q", "-X", "theirs", "-m", "merge main", "main")
            self.assertEqual((self.wt / new).read_text(), golden(w__sidecar="main"))
        with mock.patch.dict(os.environ, {"GIT_AUTHOR_DATE": "2026-12-04T10:00:00"}):
            self.commit(self.wt, {new: golden(w__sidecar="s2")})
        (_, moved), = goldens.data_moves(self.cfg.repo("composite"), self.wt).values()
        self.assertEqual(datetime.fromtimestamp(moved).isoformat(), "2026-12-01T10:00:00")

    def test_two_files_of_one_name_are_dated_by_the_first(self):
        self.moves_shop(at="2026-12-01T10:00:00")
        with mock.patch.dict(os.environ, {"GIT_AUTHOR_DATE": "2026-12-02T10:00:00"}):
            self.commit(self.wt, {"tests/goldens/published/us/shop.json": golden(w__sidecar="s2")})
        (files, moved), = goldens.data_moves(self.cfg.repo("composite"), self.wt).values()
        self.assertEqual((files.count("shop.json"), datetime.fromtimestamp(moved).day), (2, 1))

    def test_no_statement_changes_once_its_landing_has_begun(self):
        ident = self.ok("add", given=self.promise())["id"]
        other = self.ok("add", given=self.promise(said="Orders follow."))["id"]
        self.moves_shop()
        self.ok("set", ident, "--source", "landing:tst-a")
        with mock.patch.object(entries, "settle", side_effect=entries.EntryError("no power")):
            self.assertEqual(self.land()[0], 1)
        for argv, given in ((("set", ident, "--file", "-"), {"data": but(changes=[])}),
                            (("set", other, "--source", "landing:tst-a"), None),
                            (("add",), self.promise(said="We saw it.", sources=["landing:tst-a"]))):
            self.refused(*argv, given=given, words="landing:tst-a is under way")
        journal = self.cfg.state_dir / "landings" / "tst-a.json"
        j = json.loads(journal.read_text())
        journal.write_text(json.dumps({**j, "steps": {**j["steps"], "decision": {}}}))  # ended, with an older kit
        self.ok("add", given=self.promise(said="Other work.", sources=["landing:tst-a"]))
        journal.write_text(json.dumps(j))
        self.assert_landed(*self.land())

    def test_one_promise_can_state_two_datasets(self):
        two = but(sets=[{"name": "shop", "old": str(self.data)}, {"name": "till"}], numbers=None)
        self.ok("add", given=self.promise(two))
        self.ready({f"tests/goldens/published/{n}.json": golden(w__sidecar="s1") for n in ("shop", "till")})
        self.ok("set", self.entry("list", "--kind", "promise")[1]["entries"][0]["id"], "--source", "landing:tst-a")
        code, out = self.land("--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("what changes in shop, till was stated beforehand", out)
        self.assert_landed(*self.land())

    def test_an_override_lands_it_and_the_decision_says_so(self):
        self.moves_shop()
        self.assert_landed(*self.land("--override", "the session began before statements"))
        self.assertIn("; statement overridden: the session began before statements", self.decisions()[-1])

    def test_a_done_promise_that_waits_for_its_landing_takes_no_other_statement(self):
        ident = self.ok("add", given=self.promise())["id"]
        self.moves_shop()
        self.ok("set", ident, "--state", "kept", "--source", "landing:tst-a")
        self.refused("set", ident, "--file", "-", given={"data": but(changes=[])}, words="the work is done")
        self.assert_landed(*self.land())

    def test_other_fingerprints_ask_for_nothing(self):
        self.ready({"tests/goldens/worlds/a.json": golden(w__sidecar="s1")})
        code, out = self.land()
        self.assert_landed(code, out)
        self.assertNotIn("statement", out)

    def test_check_goldens_names_the_datasets_before_acceptance(self):
        self.moves_shop()
        self.assertIn("published data that changes: shop (each needs a promise", self.factory("check-goldens", "tst-a")[1])

    def test_data_is_true_or_false(self):
        self.cfg_path.write_text(self.cfg_path.read_text().replace("data = true", 'data = "yes"'))
        with self.assertRaisesRegex(config.ConfigError, "data = true when its files are"):
            config.load(self.cfg_path)


if __name__ == "__main__":
    unittest.main()
