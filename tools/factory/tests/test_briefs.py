"""The owner's brief: its text, every fault its check names, the landings it must tell (every configured repo and the
[[brief.repos]] ones), and the store. The fixture is an invented bakery."""

from __future__ import annotations

import copy
import io
import json
import os
import unittest
from pathlib import Path
from unittest import mock

from factory import briefs, state, trying
from factory.tests._kit import Kit

FIXTURES = Path(__file__).parent / "fixtures"
BAKERY = json.loads((FIXTURES / "brief-bakery.json").read_text())
"""Every state of a problem and three of a promise, a large and a small decision; it tells composite#4, forge#7 and
eco#2."""


RYE = {k: v for k, v in BAKERY["decisions"][0].items() if k not in ("id", "ask")}
"""The bakery's large decision as the question it was registered as."""
NAMES_UNASKED = "cannot be answered from the page, for want of an ask: names, promise hours"


class Briefs(Kit):
    extra_toml = Kit.extra_toml + """
        [[brief.repos]]
        name = "eco"
        path = "repos/eco"
        main = "main"
        """

    def setUp(self):
        super().setUp()
        self.repos["eco"] = self.make_origin_and_checkout("eco")
        self.merge("composite", 3, "2030-01-02T06:59:59")  # before the period
        self.merge("composite", 4, "2030-01-02T07:00:00")
        self.merge("forge", 7, "2030-01-02T18:00:00")
        self.merge("eco", 2, "2030-01-03T06:00:00")
        self.merge("eco", 3, "2030-01-03T07:00:01")        # after it
        self.b = copy.deepcopy(BAKERY)
        self.registered(BAKERY["decisions"][0]["ask"], RYE)

    def registered(self, ask: str, question: dict) -> None:
        """A stored question under an id the test chooses."""
        state.write_json(self.cfg.asks_dir / f"{ask}.json",
                         {"id": ask, **question, "session": "control-fin", "plan": "fin", "created": 1.0})

    def brief(self, action: str, *argv: str, given=None) -> tuple[int, str]:
        with mock.patch("sys.stdin", io.StringIO(json.dumps(self.b if given is None else given))):
            return self.factory("brief", action, *argv)

    def faults(self, given=None) -> list[str]:
        code, out = self.brief("check", "-", "--json", given=given)
        out = json.loads(out)
        self.assertEqual(code, 0 if out["ok"] else 1)
        return out["problems"]


class TextTests(Briefs):
    def test_the_text(self):
        code, out = self.brief("show", str(FIXTURES / "brief-bakery.json"))
        self.assertEqual((code, out), (0, (FIXTURES / "brief-bakery.md").read_text()))
        self.assertIn("- **Not started.** The till is slow on Saturdays.", out)

    def test_a_part_with_nothing_in_it_leaves_no_empty_sentence(self):
        self.b.update(also_landed=[], working_now=[])
        self.b["promises"][2]["rows"] = []
        self.b["done"][0]["title"] += "."  # and one that ends itself, no second full stop
        code, out = self.brief("show", "-")
        whole = (FIXTURES / "brief-bakery.md").read_text()
        for line, instead in (("- Also: the price list is sorted.\n", ""), ("\nWorking now: oven-b (the cold oven).\n", ""),
                              (" Rye on the list: yes.", "")):
            self.assertEqual(whole.count(line), 1)
            whole = whole.replace(line, instead)
        self.assertEqual((code, out), (0, whole))

    def test_a_small_decision_shows_its_size_the_other_answers_and_whose_advice_it_is(self):
        small = next(d for d in self.b["decisions"] if d["weight"] == "small")
        small.update(options=[{"id": small["recommended"], "label": small["say"], "result": "x"}, {"id": "no", "label": "Leave them", "result": "y"}],
                     evidence=["There are 28 of them."], recommended_by="the reader")
        self.assertIn(f"*{small['say']}* {small['because']} There are 28 of them. *Or: Leave them.* *Recommended by the reader.*\n",
                      self.brief("show", "-")[1])
        small.update(touches="The labels.")
        self.assertIn(" *Or: Leave them.* *It also touches:* The labels. *Recommended by the reader.*\n", self.brief("show", "-")[1])
        small.update(options="none", evidence="28")
        self.assertEqual(self.brief("show", "-")[0], 1)
        self.assertEqual([f.split(": ", 1)[1] for f in self.faults()], ["options is not a list of {id, label, result}", "evidence is not a list of facts"])

    def test_a_decision_about_many_things_says_so_beside_the_question_and_is_no_small_one(self):
        rye, names = self.b["decisions"]
        rye.update(decides=26, whole_list="file:~/lists/rye.md")
        self.assertIn("The mill has none until March. It settles 26 things at once; the whole list: ~/lists/rye.md. *It also touches:*",
                      self.brief("show", "-")[1])
        names.update(decides=2, whole_list="file:~/lists/names.md")
        del rye["whole_list"]
        self.assertEqual(self.faults(), [
            "decision rye: whole_list: missing: say where all 26 are listed (file:<path>)",
            "decision names: decides: 2 things are not one small yes: make it large, with an option for a part of them or for none"])

    def test_the_road_of_each_of_two_plans_has_its_own_numbers(self):
        one = "1. The oven's part arrives (now)\n2. The new shop opens\n"
        for r in self.b["road"]:
            r["plan"] = "shop"
        self.assertIn(f"## The road to the release\n\n{one}", self.brief("show", "-")[1], "one plan is not named")
        self.b["road"].append({"id": "list", "what": "The list is printed", "state": "next", "plan": "list"})
        self.assertIn(f"## The road to the release\n\nPlan shop:\n\n{one}\nPlan list:\n\n1. The list is printed\n",
                      self.brief("show", "-")[1])

    def test_a_recommendation_without_a_name_is_controls_own_and_the_text_says_so(self):
        self.assertIn("*Recommended by control-bakery.*", self.brief("show", "-")[1])
        del self.b["decisions"][0]["recommended_by"]
        self.assertIn("Why: A list should not promise what is not there. *Recommended by control.* Nobody", self.brief("show", "-")[1])

    def test_a_plan_is_a_name_and_no_text_of_the_page(self):
        self.b["road"][0]["plan"] = "k3"
        self.b["road"][0]["what"] = "K3 is in"
        self.assertEqual([f for f in self.faults() if f.startswith("road")], ["road part: what uses 'K3'"])

    def test_a_file_the_text_cannot_be_made_from_is_refused_by_name(self):
        del self.b["problems"][0]["cost"]
        code, out = self.brief("show", "-")
        self.assertEqual(code, 1)
        self.assertIn("problem rye-gone: no cost", out)


class CheckTests(Briefs):
    def test_a_whole_brief_passes_and_says_how_many_landings_it_tells(self):
        code, out = self.brief("check", "-", "--json")
        self.assertEqual((code, json.loads(out)), (0, {"ok": True, "problems": [], "warnings": [NAMES_UNASKED],
                                                       "landings": 3}))
        self.assertEqual(self.brief("check", "-")[1], "ok: 2 decisions, 3 promises, all 3 landings told\n"
                                                      f"  warning: {NAMES_UNASKED}\n")

    def test_what_landed_must_be_told_in_every_repo_the_configuration_names(self):
        self.b["also_landed"] = []
        self.b["done"][0]["sources"] = ["finding:x"]
        self.b["promises"][1]["sources"] = ["finding:x"]
        self.assertEqual(self.faults(), ["landed but not told: eco#2", "landed but not told: forge#7"])

    def test_finished_work_belongs_to_the_period_but_a_promise_may_be_older(self):
        self.b["promises"][0]["sources"].append("pr:composite#3")
        self.assertEqual(self.faults(), [])
        self.b["done"][0]["sources"].append("pr:composite#3")
        self.b["also_landed"][0]["sources"].append("pr:eco#3")
        self.assertEqual(self.faults(), ["told but not landed in the period: composite#3",
                                         "told but not landed in the period: eco#3"])

    def test_a_repo_whose_landings_cannot_be_read_is_a_fault(self):
        self.git(self.repos["eco"], "update-ref", "-d", "refs/remotes/origin/main")
        self.assertTrue(any(f.startswith("eco: cannot read what landed in ") for f in self.faults()))

    def test_sources_that_name_no_landing(self):
        self.b["problems"][1]["sources"] = ["pr:nowhere#1", "landing:oven-b"]
        self.assertEqual(self.faults(), ["source pr:nowhere#1: no repo of that name in the configuration",
                                         "source landing:oven-b: it has not landed"])

    def test_each_fault_is_named(self):
        def put(part, n, **fields):
            def do(b):
                x = b[part][n] if n is not None else b[part]
                for k, v in fields.items():
                    x.pop(k) if v is None else x.__setitem__(k, v)
            return do
        cases = (
            (put("decisions", 0, why_now=None), "decision rye: no why_now"),
            (put("decisions", 0, evidence=[]), "decision rye: no evidence"),
            (put("decisions", 0, options=[]), "decision rye: no options"),
            (put("decisions", 0, recommended="maybe"), "decision rye: the recommendation is not one of its options"),
            (put("decisions", 0, weight="huge"), "decision rye: weight 'huge' is not one of large, small"),
            (put("decisions", 1, say=None), "decision names: no say"),
            (put("decisions", 1, id=["rye"]), "decision ['rye']: id is not text"),
            (put("decisions", 1, id="rye"), "two decisions share an id"),
            (put("problems", 0, decision="none"), "problem rye-gone: needs you, but no decision asks"),
            (put("problems", 1, state="waiting"), "problem slow: state 'waiting' is not one of needs_you, not_started, "
                                                  "in_progress, handled"),
            (put("problems", 1, sources=None), "problem slow: no source"),
            (put("done", 0, detail=None), "done till: no detail"),
            (put("done", 0, title="The worktree is gone"), "done till: title uses 'worktree'"),
            (put("done", 0, detail="See #12."), "done till: detail uses '#12'"),
            (put("also_landed", 0, what="The digests moved"), "also_landed The digests moved: what uses 'digests'"),
            (put("promises", 0, state="more_moved", nothing_else=None),
             "promise weights: does not say what else moved (beyond)"),
            (put("promises", 1, nothing_else=True), "promise hours: says nothing else moved, but it is not kept and "
                                                    "complete"),
            (put("promises", 2, rows=[{"what": "Rye", "before": "yes", "now": "no"}]),
             "promise rye-list: shows a change that has not happened (a row with before)"),
            (put("promises", 2, rows=[{"what": "Item B1", "now": "no"}]), "promise rye-list: rows what uses 'B1'"),
            (put("promises", 2, proof="felt"), "promise rye-list: proof 'felt' is not one of compared, fingerprint, "
                                               "reported"),
            (put("road", 0, state=None), "road part: state None is not one of now, next, later, yours"),
            (put("road", 0, id=["x"]), "road ['x']: id is not text"),
            (put("road", 0, plan=["x"]), "road part: plan is not text"),
            (put("problems", 1, road=["part"]), "problem slow: road ['part'] is no step of the road"),
            (put("decisions", 0, road={"to": ["part"]}), "decision rye: road ['part'] is no step of the road"),
            (put("road", 0, state="done"), "road part: state 'done' is not one of now, next, later, yours"),
            (put("problems", 1, left=" "), "problem slow: no left"),
            (put("problems", 1, road="opens"), "problem slow: road 'opens' is no step of the road"),
            (put("decisions", 0, road={"to": "opens"}), "decision rye: road 'opens' is no step of the road"),
            (lambda b: b["decisions"][0]["options"][1].update(road={"from": "part", "to": "opens"}),
             "decision rye: road 'opens' is no step of the road"),
            (put("working_now", 0, session=None), "working_now The cold oven: no session"),
            (put("covers", None, to="2030-01-03T07:31"), "covers must run from an earlier to a later time, and end no "
                                                         "later than written_at"),
            (put("covers", None, to="Thursday"), "written_at, covers.from and covers.to must be times "
                                                 "(2026-01-31T07:30)"),
            (lambda b: b.update(written_at="9999-12-31T23:59-23:00"), "written_at, covers.from and covers.to must be "
                                                                      "times (2026-01-31T07:30)"),
            (lambda b: b.update(headline="It landed as deadbeef1."), "headline: uses 'deadbeef1'"),
            (put("decisions", 0, evidence=["None \ud83d"]), "decisions 1 evidence 1: holds half a character (an emoji "
                                                             "cut in two): send the text whole"),
            (lambda b: b.pop("road"), "road is not a list of entries"),
            (lambda b: b.update(schema="brief/9"), "schema 'brief/9' is not brief/1"),
        )
        for change, fault in cases:
            with self.subTest(fault=fault):
                b = copy.deepcopy(BAKERY)
                change(b)
                self.assertIn(fault, self.faults(b))
        self.assertEqual(self.faults([]), ["a brief is a JSON object"])

    def test_an_option_id_in_the_letter_is_no_word_of_it(self):
        rye = self.b["decisions"][0]
        rye.update(ask=None, letter="Rye is out. {freeze|Leave it}, or {wait|wait}.", recommended="freeze")
        rye["options"][0]["id"] = "freeze"
        self.assertEqual(self.faults(), [])

    def test_a_promise_that_is_not_done_has_moved_nothing(self):
        said = "promise rye-list: says that something moved, but nothing is done yet (beyond)"
        for undone in ("not_done", "not_decided"):
            self.b["promises"][2].update(state=undone, beyond={"what": "Rolls left the list too", "detail": "Both kinds.", "word": "Fine."})
            self.assertEqual(self.faults(), [said])
        del self.b["promises"][2]["beyond"]
        self.b["promises"][2]["asked"] = [{"ask": "How many breads?", "before": "9", "now": "8"}]
        self.assertEqual(self.faults(), ["promise rye-list: shows answers from new data, but nothing is done yet (asked)"])

    BACK = {"question": "Close at six again?", "options": [{"id": "six", "label": "At six", "result": "As before."},
                                                        {"id": "seven", "label": "Keep seven", "result": "Nothing to do.", "no_work": True}],
            "recommended": "seven", "letter": "They close later. {six|Close at six}, or {seven|keep seven}."}
    """What the bakery's later closing becomes when the owner sends it back."""

    def optional(self, b: dict) -> tuple[dict, dict]:
        """Every optional part put into a brief: its large decision and the promise with something that moved."""
        b["invented"] = ["the closing hours"]
        rye, hours = b["decisions"][0], b["promises"][1]
        rye.update({"road": {"to": "part"}, "invented": "the mill", "ask": None,
                    "try": {"where": "http://localhost:8/list", "steps": [{"do": "Look at the list."}]}})
        rye["options"][0].update(fact="Rye [is off the list].", also="The window changes", no_work=False, road={"from": "part", "to": "open"})
        hours.update(weight="small", note="Two shops.", decision="rye", asked=[{"ask": "When is it open?", "before": "9 to 6", "now": "8 to 7",
                                                                               "note": "Both shops"}])
        hours["beyond"].update(needs_word=True, shows=[{"what": "Closing", "before": "6:00", "now": "7:00"}, {"what": "Sundays", "now": "shut"}],
                               back=copy.deepcopy(self.BACK))
        b["road"][0].update(session="oven-b", decision="rye")
        b["problems"][1].update(road="open", decision=None)
        return rye, hours

    def test_the_parts_a_brief_may_have_pass_in_the_form_a_page_draws(self):
        self.optional(self.b)
        self.assertEqual(self.faults(), [])

    def test_null_counts_as_left_out(self):
        for part, n, keys in (("decisions", 0, ("short", "letter", "road", "touches", "whole_list", "decides", "try", "invented", "recommended_by")),
                              ("decisions", 1, ("options", "evidence", "why_now", "touches")), ("problems", 1, ("road", "decision")),
                              ("promises", 1, ("note", "asked", "weight", "decision", "nothing_else")), ("road", 0, ("session", "decision"))):
            self.b[part][n].update(dict.fromkeys(keys))
        self.b["decisions"][0]["options"][0].update(road=None, fact=None, also=None, no_work=None)
        self.b["promises"][1]["beyond"].update(shows=None, back=None, because=None, needs_word=None)
        self.b["invented"] = None
        self.assertEqual(self.faults(), [])
        self.assertEqual(self.brief("show", "-"), (0, (FIXTURES / "brief-bakery.md").read_text().replace(
            " *It also touches:* The list in the window.", "").replace("*Recommended by control-bakery.*", "*Recommended by control.*")))

    def test_a_part_that_no_page_can_draw_is_refused(self):
        rows = "is not a list of {what, now, before}"
        cases = (
            (lambda d, p, b: p["beyond"]["shows"][0].pop("now"), "promise hours: beyond: shows has no now"),
            (lambda d, p, b: p["beyond"]["shows"][0].update(now=7), "promise hours: beyond: shows has now is not text"),
            (lambda d, p, b: p["beyond"]["shows"][0].update(before=6), "promise hours: beyond: shows has before is not text"),
            (lambda d, p, b: p["beyond"].update(shows="7:00"), f"promise hours: beyond: shows {rows}"),
            (lambda d, p, b: p["beyond"].update(shows=["7:00"]), f"promise hours: beyond: shows {rows}"),
            (lambda d, p, b: p["beyond"].update(word=["Fine."]), "promise hours: beyond: word is not text"),
            (lambda d, p, b: p["beyond"].update(needs_word="no"), "promise hours: beyond: needs_word is not true or false"),
            (lambda d, p, b: p["beyond"].update(back="Close at six?"), "promise hours: beyond: back is not a decision"),
            (lambda d, p, b: p["beyond"]["back"].update(options=[{"id": "six"}]),
             "promise hours: beyond: back: options is not a list of {id, label, result}"),
            (lambda d, p, b: p["beyond"]["back"].update(recommended="five"),
             "promise hours: beyond: back: the recommendation is not one of its options"),
            (lambda d, p, b: p["beyond"]["back"].update(letter="{five|At five}, {six|six} or {seven|seven}."),
             "promise hours: beyond: back: letter: offers 'five', which is no option"),
            (lambda d, p, b: p["beyond"]["back"].update(options={}),
             "promise hours: beyond: back: options is not a list of {id, label, result}"),
            (lambda d, p, b: p["beyond"]["back"].update(question=None), "promise hours: beyond: back: no question"),
            (lambda d, p, b: b["decisions"][1].update(options=False), "decision names: options is not a list of {id, label, result}"),
            (lambda d, p, b: b["decisions"][1].update(evidence={}), "decision names: evidence is not a list of facts"),
            (lambda d, p, b: p["asked"][0].pop("before"), "promise hours: asked has no before"),
            (lambda d, p, b: p["asked"][0].update(note=2), "promise hours: asked has note is not text"),
            (lambda d, p, b: p.update(asked={"ask": "When?"}), "promise hours: asked is not a list of {ask, before, now, note}"),
            (lambda d, p, b: p.update(weight="slight"), "promise hours: weight 'slight' is not one of large, small"),
            (lambda d, p, b: p.update(note=["Two shops."]), "promise hours: note is not text"),
            (lambda d, p, b: p.update(decision=1), "promise hours: decision is not text"),
            (lambda d, p, b: b["promises"][0].update(nothing_else="yes"), "promise weights: nothing_else is not true or false"),
            (lambda d, p, b: d.update(road="part"), 'decision rye: road is not {"to": "<a step of the road>"}'),
            (lambda d, p, b: d.update(short=["Rye"]), "decision rye: short is not text"),
            (lambda d, p, b: d.update(letter="{drop|Out}, {wait|in} or {burn|burn}."), "decision rye: letter: offers 'burn', which is no option"),
            (lambda d, p, b: d["options"][0].update(no_work="yes"), "decision rye: option drop: no_work is not true or false"),
            (lambda d, p, b: d["options"][0].update(also=1), "decision rye: option drop: also is not text"),
            (lambda d, p, b: d["options"][0].update(fact=[]), "decision rye: option drop: fact is not text"),
            (lambda d, p, b: d["options"][0].update(road="part"),
             'decision rye: option drop: road is not {"from": "<a step>", "to": "<a step>"}'),
            (lambda d, p, b: d["options"][0].update(id="wait"), "decision rye: two options share an id"),
            (lambda d, p, b: b["decisions"][1].update(why_now=3), "decision names: why_now is not text"),
            (lambda d, p, b: d["try"].update(where="the list"), "decision rye: try where: 'the list' is neither a web address (http or https) "
                                                                "nor a whole path: begin a path with / or ~/"),
            (lambda d, p, b: d.update({"try": "nothing"}), f"decision rye: try: must be {trying.FORM}"),
            (lambda d, p, b: b["problems"][1].update(road={"to": "part"}), "problem slow: road is not text"),
            (lambda d, p, b: b["road"][0].update(session=["oven-b"]), "road part: session is not text"),
            (lambda d, p, b: b.update(invented=[1]), "invented is not a sentence or a list of them"),
        )
        for change, fault in cases:
            with self.subTest(fault=fault):
                b = copy.deepcopy(BAKERY)
                change(*self.optional(b), b)
                self.assertIn(fault, self.faults(b))


class QuestionTests(Briefs):
    """A decision with an `ask` says and offers what its registered question does."""

    RYE_ID = BAKERY["decisions"][0]["ask"]
    SMALL_ID = "0123456789ab"

    def setUp(self):
        super().setUp()
        self.rye, self.names = self.b["decisions"]
        self.registered(self.SMALL_ID, {k: v for k, v in self.names.items() if k != "id"})
        self.names["ask"] = self.SMALL_ID
        self.hours = self.b["promises"][1]
        self.hours["beyond"]["word"] = "You accepted it on 1 January."

    def warnings(self) -> list[str]:
        code, out = self.brief("check", "-", "--json")
        self.assertEqual(code, 0, out)
        return json.loads(out)["warnings"]

    def test_the_same_question_passes_whatever_else_the_brief_adds(self):
        self.rye.update(why_now="The mill has none.", because="Nobody can buy it.", short="No rye")
        self.rye["options"][0]["result"] = "The list is right."
        self.rye["options"].reverse()
        self.names["because"] = "It weighs less."
        self.assertEqual((self.faults(), self.warnings()), ([], []))

    def test_what_a_button_says_must_be_what_is_stored(self):
        self.rye.update(question="Drop rye?", recommended="wait")
        self.rye["options"][0]["label"] = "Drop it"
        self.names["say"] = "Call one the big loaf."
        self.assertEqual(self.faults(), [
            f"decision rye: question is 'Drop rye?', but question {self.RYE_ID} has 'Should rye bread stay on the list?'",
            f"decision rye: recommended is 'wait', but question {self.RYE_ID} has 'drop'",
            f"decision rye: it offers drop = Drop it; wait = Wait, but question {self.RYE_ID} offers drop = Leave it out; "
            "wait = Wait",
            f"decision names: say is 'Call one the big loaf.', but accepting question {self.SMALL_ID} stores 'Call one the "
            "small loaf.'"])

    TRY = {"where": "/shop/list.pdf", "steps": [{"do": "Go through the list.", "run": "cd /shop && less list.txt", "see": "One line for each bread."},
                                                {"do": "Open the old one.", "where": "http://localhost:8/old"}]}

    def test_where_it_is_and_how_to_try_it_comes_with_the_decision_word_for_word(self):
        self.registered(self.RYE_ID, {**RYE, "try": self.TRY})
        fault = f"decision rye: try is not that of question {self.RYE_ID}, which says where the thing is and how to try it: copy it whole"
        self.assertEqual(self.faults(), [fault], "a brief that leaves it out")
        self.rye["try"] = {**self.TRY, "where": "/shop"}
        self.assertEqual(self.faults(), [fault])
        self.rye["try"] = self.TRY
        self.assertEqual(self.faults(), [], "whether the file is still there is not asked again")
        self.names["try"] = self.TRY
        self.assertEqual(self.faults(), [f"decision names: try: question {self.SMALL_ID} has none"])

    def test_the_text_tells_where_it_is_and_how_to_try_it_before_the_choices(self):
        self.rye["try"] = self.names["try"] = self.TRY
        told = ["Where it is: `/shop/list.pdf`", "", "1. Go through the list. `cd /shop && less list.txt` *Then:* One line for each bread.",
                "2. Open the old one. http://localhost:8/old", ""]
        text = self.brief("show", "-")[1]
        self.assertIn("\n".join(["*It also touches:* The list in the window.", "", *told, "- **Leave it out** (recommended)"]), text)
        self.assertIn("\n".join(["*Call one the small loaf.* It is smaller.", "", *(f"  {x}" if x else "" for x in told),
                                 "## What went wrong"]), text)

    def test_a_small_decision_says_the_label_that_accepting_it_stores(self):
        self.registered(self.SMALL_ID, {**RYE, "say": "Rye goes."})
        self.b["decisions"] = [self.rye, {**self.rye, "id": "again", "weight": "small", "say": "Rye goes.", "ask": self.SMALL_ID}]
        self.assertEqual(self.faults(), [f"decision again: say is 'Rye goes.', but accepting question {self.SMALL_ID} stores "
                                         "'Leave it out'"])
        self.b["decisions"][1]["say"] = "Leave it out"
        self.assertEqual(self.faults(), [])

    def test_an_option_more_or_less_is_a_fault_in_a_small_one_too(self):
        self.rye["options"].append({"id": "both", "label": "Both", "result": "Two lists."})
        self.names["options"] = [{"id": "yes", "label": "Yes", "result": "x"}]
        del self.rye["letter"]
        found = self.faults()
        self.assertEqual(len(found), 2, found)
        self.assertIn("it offers both = Both; drop = Leave it out; wait = Wait, but", found[0])
        self.assertTrue(found[1].endswith(f"it offers yes = Yes, but question {self.SMALL_ID} offers nothing"), found[1])

    def test_a_question_that_is_not_there_or_cannot_be_answered(self):
        for ask, words in (("3f2a", "ask '3f2a': there is no such question"), ([1], "ask [1]: there is no such question")):
            self.rye["ask"] = ask
            (fault,) = self.faults()
            self.assertIn(words, fault)
        code, short = self.factory("ask", "--session", "control-fin", "--plan", "fin", "--question", self.rye["question"])
        self.rye["ask"] = short.strip()
        self.assertIn("is not registered in full (factory ask --file)", self.faults()[0])
        self.rye["ask"] = self.RYE_ID
        self.assertEqual(self.factory("asks", "withdraw", self.RYE_ID, "--reason", "The mill has rye.")[0], 0)
        self.assertEqual(self.faults(), [f"decision rye: ask {self.RYE_ID}: that question was withdrawn: The mill has rye."])

    def test_a_replaced_question_names_the_one_that_took_its_place(self):
        ident, f = self.RYE_ID, self.root / "q.json"
        for why in ("The mill has none until April.", "The mill has none until May."):
            f.write_text(json.dumps({**RYE, "why_now": why, "try": "nothing"}))
            code, out = self.factory("ask", "--session", "control-fin", "--file", str(f), "--replace", ident)
            self.assertEqual(code, 0, out)
            ident = out.strip()
        self.assertEqual(self.faults(), [f"decision rye: ask {self.RYE_ID}: question {ident} took its place: name that "
                                         "one, and say what it says"], "the last one, not the one between")
        self.rye["ask"] = ident
        self.assertEqual(self.faults(), [])

    def test_one_without_an_ask_passes_and_the_check_says_what_that_means(self):
        self.rye["ask"] = None
        del self.names["ask"]
        self.assertEqual((self.faults(), self.warnings()),
                         ([], ["cannot be answered from the page, for want of an ask: rye, names"]))

    def test_one_that_takes_no_answer_any_more_is_named(self):
        self.assertEqual(self.factory("answer", self.SMALL_ID, "--option", "yes")[0], 0)
        self.assertEqual(self.warnings(), [], "the owner can still change it")
        self.factory("inbox", "--plan", "fin", "--mark-seen")
        self.assertEqual(self.factory("record", "--plan", "fin", "--ask", self.RYE_ID, "Drop it.")[0], 0)
        self.assertEqual(self.warnings(), ["decision rye: its question is ruled, so it takes no answer any more",
                                           "decision names: its question is picked up, so it takes no answer any more"])


class StoreTests(Briefs):
    def add(self, **changes) -> tuple[int, dict]:
        code, out = self.brief("add", "-", "--json", given={**self.b, **changes})
        return code, json.loads(out)

    def test_a_brief_is_stored_by_the_time_it_was_written_and_read_back(self):
        self.assertEqual(self.add(), (0, {"ok": True, "name": "2030-01-03T0730", "warnings": [NAMES_UNASKED],
                                          "landings": 3}))
        self.assertTrue((self.cfg.state_dir / "briefs" / "2030-01-03T0730.json").is_file())
        self.assertEqual(self.add(written_at="2030-01-03T09:05", headline="Later.")[1]["name"], "2030-01-03T0905")
        code, out = self.brief("list", "--json")
        found = json.loads(out)
        self.assertEqual([b["name"] for b in found], ["2030-01-03T0905", "2030-01-03T0730"], "newest first")
        self.assertEqual(found[1], {"name": "2030-01-03T0730", "read_at": None, **{k: BAKERY[k] for k in (
            "written_at", "written_by", "covers", "headline")},
            "counts": {"decisions": 2, "problems": 4, "done": 1, "promises": 3}})
        self.assertEqual(json.loads(self.brief("show", "2030-01-03T0730", "--json")[1]), BAKERY)
        self.assertIn("\nLater.\n", self.brief("show")[1], "the newest, when none is named")
        self.assertIn("2030-01-03T0905  unread  Later.", self.brief("list")[1])

    def test_a_stored_brief_is_not_edited(self):
        self.add()
        self.assertEqual(self.add()[0], 0, "the same brief again is the one that is there")
        code, out = self.add(headline="Another story.")
        self.assertEqual(code, 1)
        self.assertIn("a brief is not edited; write a new one", out["problems"][0])
        self.assertEqual(json.loads(self.brief("show", "--json")[1])["headline"], BAKERY["headline"])

    def test_one_stored_before_the_check_grew_can_still_be_read(self):
        self.b["promises"][2]["beyond"] = {"what": "Rolls left too", "detail": "Both kinds.", "shows": [{"what": "Rolls"}]}
        self.assertEqual(self.add()[0], 1)
        name = briefs.add(self.cfg, self.b)
        self.assertEqual(json.loads(self.brief("show", name, "--json")[1]), self.b)
        self.assertIn("**Rolls left too.** Both kinds.", self.brief("show", name)[1])
        self.assertEqual([b["name"] for b in json.loads(self.brief("list", "--json")[1])], [name])

    def test_a_gap_after_the_briefs_before_it_is_said_with_both_times(self):
        gap = lambda out: [w for w in out["warnings"] if w.startswith("a gap")]
        self.assertEqual(gap(self.add()[1]), [], "the first has none before it")
        late = {"written_at": "2030-01-05T09:00", "covers": {"from": "2030-01-04T07:00", "to": "2030-01-05T08:00"},
                "done": [], "also_landed": []}
        said = ["a gap: the briefs before it end at 2030-01-03T07:00, this one starts at 2030-01-04T07:00, and what happened "
                "between is told in none (factory entry list --since 2030-01-03T07:00)"]
        code, out = self.brief("check", "-", "--json", given={**self.b, **late})
        self.assertEqual((code, gap(json.loads(out))), (0, said), "before it is stored, while it can still be changed")
        code, out = self.add(**late)
        self.assertEqual((code, out["name"], gap(out)), (0, "2030-01-05T0900", said))
        for start in ("2030-01-03T07:00", "2030-01-02T07:00"):
            with self.subTest(start=start):
                given = {**self.b, "written_at": "2030-01-04T09:00", "covers": {"from": start, "to": "2030-01-03T07:00:00.5"}}
                given.update({} if start < "2030-01-03" else {"done": [], "also_landed": []})
                code, out = self.brief("check", "-", "--json", given=given)
                self.assertEqual((code, gap(json.loads(out))), (0, []), out)

    def test_a_faulty_brief_is_not_stored(self):
        code, out = self.add(also_landed=[])
        self.assertEqual((code, out), (1, {"ok": False, "problems": ["landed but not told: eco#2"]}))
        self.assertEqual(json.loads(self.brief("list", "--json")[1]), [])

    def test_a_name_that_is_not_there(self):
        for argv, words in ((["2030-01-01T0000"], "no brief 2030-01-01T0000: the newest is none"),
                            ([], "no brief is stored")):
            code, out = self.brief("show", *argv, "--json")
            self.assertEqual((code, json.loads(out)["problems"]), (1, [words]))


if __name__ == "__main__":
    unittest.main()
