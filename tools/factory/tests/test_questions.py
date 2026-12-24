"""Questions for the owner (design docs/sprints/center/k2-questions.md): what one holds, asking, answering, where an
answer came from, the states, the ruling, and the files and status lines from before."""

from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

from factory import cli, questions, state
from factory.tests._kit import PLAN, Kit
from factory.tests._support import TOOLS

LARGE = {
    "weight": "large", "question": "Paint the shed before winter?",
    "why_now": "The first frost is due in three weeks, and the wood is bare on one side.",
    "options": [{"id": "paint", "label": "Paint it now", "result": "Two days of work, and the wood is safe."},
                {"id": "wait", "label": "Leave it until spring", "result": "One side takes a winter of rain."}],
    "recommended": "paint", "because": "Bare wood rots, and the paint is already here.",
    "evidence": ["Two boards were replaced last year."], "touches": "The fence, which has the same paint.", "try": "nothing", "waiting_costs": "After the frost it cannot be done.",
    "discuss": "control-fin", "sources": ["file:~/shed.md"],
}
SMALL = {"weight": "small", "question": "Throw away the old brushes?", "decides": 1, "try": "nothing", "recommended": "yes",
         "say": "Yes, once the new ones are here.", "because": "Nobody uses them.", "sources": ["file:~/shed.md"]}
STORED = {k: v for k, v in LARGE.items() if k != "try"}
ALWAYS = {"id", "form", "state", "in_status", "session", "plan", "created", "replaces", "weight", "question", "options", "recommended",
          "recommendation", "impact", "answered", "answer", "ruling", "closed"}


def changed(q: dict, **fields) -> dict:
    """A copy with `fields` set; one set to None is left out."""
    return {k: v for k, v in {**copy.deepcopy(q), **fields}.items() if v is not None}


class FormatTests(unittest.TestCase):
    def test_a_whole_question_of_each_weight_passes(self):
        self.assertEqual(questions.problems(LARGE), [])
        self.assertEqual(questions.problems(SMALL), [])

    def test_what_a_weight_needs_is_named_when_missing(self):
        for q in (LARGE, SMALL):
            (bad,) = questions.problems(changed(q, **{"try": None}))
            self.assertTrue(bad.startswith(f"try: missing (a {q['weight']} question needs it): can the owner look at, open or run"), bad)
        for q, keys in ((LARGE, ("question", "why_now", "options", "recommended", "because", "evidence", "touches", "waiting_costs",
                                 "discuss", "sources")),
                        (SMALL, ("question", "decides", "recommended", "because", "say", "sources"))):
            for k in keys:
                for empty in (None, "", []):
                    with self.subTest(weight=q["weight"], field=k, empty=empty):
                        bad = questions.problems({**changed(q, **{k: None}), **({} if empty is None else {k: empty})})
                        self.assertEqual(bad, [f"{k}: missing (a {q['weight']} question needs it)"])
        self.assertEqual(len(questions.problems({"weight": "large"})), 11, "all of them at once")
        for weight in (None, "huge", ["large"]):
            self.assertIn("weight: say large", questions.problems(changed(LARGE, weight=weight))[0])

    def test_the_optional_fields_are_accepted(self):
        q = changed(LARGE, short="The shed", letter="The shed is bare. {paint|Paint it now}, or {wait|leave it}.",
                    road={"to": "winter"}, invented="the shed", recommended_by="the neighbour", say="Paint it.")
        q["options"][0].update(fact="The shed [is painted].", also="The fence waits a week",
                               road={"from": "now", "to": "winter"})
        q["options"][1]["no_work"] = True
        self.assertEqual(questions.problems(q), [])

    def test_one_that_settles_many_things_is_never_small_and_says_where_all_of_them_are(self):
        many = {"decides": 26, "whole_list": "file:~/shed/PR-12-golden.md"}
        self.assertEqual(questions.problems(changed(LARGE, **many)), [], "the list is a file, not a text")
        self.assertEqual(questions.problems(changed(LARGE, decides=26)), ["whole_list: missing: say where all 26 are listed (file:<path>)"])
        self.assertEqual(questions.problems(changed(SMALL, **many)), [
            "decides: 26 things are not one small yes: make it large, with an option for a part of them or for none"])
        for n in (0, True, "26", 1.5):
            with self.subTest(n=n):
                self.assertIn("decides: must be a whole number from 1", questions.problems(changed(LARGE, decides=n))[0])
        self.assertEqual(questions.problems(changed(LARGE, whole_list="the list")), ["whole_list: 'the list' is not file:<path>"])

    def test_its_size_is_printed_where_it_is_listed_and_shown(self):
        v = {**questions.view({"id": "x", **STORED, "decides": 26, "whole_list": "file:~/l.md"}, questions.FULL, None, None, False)}
        self.assertEqual(questions.short_lines(v)[0], "settles 26 things at once: file:~/l.md")
        self.assertIn("settles: 26 things at once: file:~/l.md", questions.lines(v))
        self.assertIn("also touches: The fence, which has the same paint.", questions.lines(v))
        small = questions.view({"id": "x", **questions.to_store(SMALL)}, questions.FULL, None, None, False)
        self.assertEqual((questions.short_lines(small), "settles: 1 thing" in questions.lines(small)),
                         (["recommended: Yes, once the new ones are here."], True))

    def test_its_texts_are_in_plain_words(self):
        options = LARGE["options"]
        for fields, fault in (
                ({"why_now": "It is due after PR #12."}, "why_now uses 'PR #12'"),
                ({"question": "Move the golden?"}, "question uses 'golden'"),
                ({"evidence": ["K3 is in."]}, "evidence uses 'K3'"),
                ({"options": [{**options[0], "result": "One more worktree."}, options[1]]}, "options result uses "
                                                                                              "'worktree'"),
                ({"because": "Two zebras moved."}, "because uses 'zebras'")):
            with self.subTest(fault=fault):
                self.assertEqual(questions.problems(changed(LARGE, **fields), ["zebra"]), [fault])
        self.assertEqual(questions.problems(changed(LARGE, sources=["pr:composite#12"], discuss="k3-worktree")), [],
                         "names and sources are not text")

    def test_what_is_wrong_is_named(self):
        options = LARGE["options"]
        for fields, words in (
                ({"wiegt": "x"}, "wiegt: not a field"), ({"id": "shed"}, "id: the kit gives"), ({"ask": "x"}, "ask: the kit"),
                ({"why_now": 3}, "why_now: must be a text"), ({"because": "  "}, "because: must be a text"),
                ({"evidence": "one"}, "evidence: must be a list"), ({"sources": [1]}, "sources: must be a list"),
                ({"road": {"from": "x"}}, "road: must be"), ({"options": options[:1]}, "one option is no choice"),
                ({"options": ["a", "b"]}, "options: must be a list of objects"),
                ({"recommended": "burn"}, "recommended: 'burn' is none of the options (paint, wait)"),
                ({"options": [options[0], {"id": "wait", "label": "Leave it"}]}, "option wait: no result"),
                ({"options": [options[0], options[0]]}, "two options have this id"),
                ({"options": [options[0], {**options[1], "id": "Not now"}]}, "an id is lower-case"),
                ({"options": [options[0], {**options[1], "cost": "x"}]}, "cost is not a field of an option"),
                ({"options": [options[0], {**options[1], "no_work": "yes"}]}, "no_work must be true or false"),
                ({"options": [options[0], {**options[1], "road": "x"}]}, "road must be"),
                ({"letter": "{paint|Paint it}."}, "letter: does not offer option wait"),
                ({"letter": "{paint|Paint}, {wait|wait} or {burn|burn it}."}, "letter: offers 'burn'")):
            with self.subTest(words=words):
                self.assertTrue(any(words in b for b in questions.problems(changed(LARGE, **fields))),
                                questions.problems(changed(LARGE, **fields)))
        both = [{"id": "yes", "label": "Burn them", "result": "x"}, {"id": "no", "label": "No", "result": "y"}]
        self.assertEqual(questions.problems(changed(SMALL, options=both)),
                         ["say: accepting it stores the recommended option's label, 'Burn them': give both the same words"])
        self.assertEqual(questions.problems(changed(SMALL, letter="{yes|Bin them}.")), ["letter: offers 'yes', which is no option"],
                         "no brief could carry it")
        self.assertEqual(questions.problems(changed(SMALL, options=both, say="Burn them")), [])
        self.assertIn("recommended: without options", questions.problems(changed(SMALL, recommended="Yes, do"))[0])
        self.assertEqual(questions.problems([LARGE]), ["the question must be a JSON object"])


class Asked(Kit):
    """Plan fin with its control control-fin; commands run outside any Claude session unless a test says otherwise."""

    def setUp(self):
        super().setUp()
        self.caller = mock.patch.object(state, "claude_pid", return_value=(None, None))
        self.caller.start()
        self.addCleanup(self.caller.stop)

    def in_session(self, name: str):
        """The commands inside run in the Claude session `name`, as its heartbeat has it."""
        state.write_json(self.cfg.beats_dir / f"{name}.json",
                         {"pid": 4242, "pid_started": "7", "state": "ended", "at": 1.0})
        return mock.patch.object(state, "claude_pid", return_value=(4242, "7"))

    def file(self, data, name="q.json"):
        p = self.root / name
        p.write_text(data if isinstance(data, str) else json.dumps(data))
        return str(p)

    def ask(self, q=LARGE, *argv, session="control-fin") -> tuple[int, str]:
        code, out = self.factory("ask", "--plan", "fin", "--session", session, "--file", self.file(q), *argv)
        return code, out.strip()

    def asked(self, q=LARGE, *argv, **kw) -> str:
        code, out = self.ask(q, *argv, **kw)
        self.assertEqual(code, 0, out)
        return out

    def show(self, i: str) -> dict:
        code, out = self.factory("asks", "show", i, "--json")
        self.assertEqual(code, 0, out)
        return json.loads(out)

    def listed(self, *argv) -> dict[str, str]:
        code, out = self.factory("asks", "--plan", "fin", "--json", *argv)
        self.assertEqual(code, 0, out)
        return {v["id"]: v["state"] for v in json.loads(out)}

    def pick_up(self):
        self.assertEqual(self.factory("inbox", "--plan", "fin", "--mark-seen")[0], 0)

    def decisions_text(self) -> str:
        return (self.control / "DECISIONS.md").read_text()


class AskTests(Asked):
    def test_a_question_in_the_records_words_is_not_registered(self):
        self.cfg_path.write_text(self.cfg_path.read_text() + '\n[brief]\nwords = ["zebra"]\n')
        code, out = self.ask(changed(LARGE, because="The zebra moved in PR #12."))
        self.assertEqual(code, 1)
        self.assertIn("  because uses 'PR #12'\n  because uses 'zebra'", out)
        self.assertFalse(self.cfg.asks_dir.exists())

    def test_a_question_from_a_file_is_stored_whole(self):
        v = self.show(self.asked())
        self.assertEqual({k: v[k] for k in STORED}, STORED)
        self.assertNotIn("try", v, "nothing to look at: no page has to know the word for it")
        self.assertEqual((v["form"], v["state"], v["session"], v["plan"], v["answered"]),
                         ("full", "open", "control-fin", "fin", False))
        self.assertAlmostEqual(v["created"], time.time(), delta=60)

    def test_from_stdin_with_session_and_plan_inside_and_json_out(self):
        with mock.patch.object(sys, "stdin", io.StringIO(json.dumps({**SMALL, "session": "control-fin", "plan": "fin"}))):
            code, out = self.factory("ask", "--file", "-", "--json")
        self.assertEqual(code, 0, out)
        v = json.loads(out)
        self.assertEqual((v["plan"], v["say"], v["options"]), ("fin", SMALL["say"], []))

    def test_an_incomplete_question_is_refused_naming_everything_and_stores_nothing(self):
        code, out = self.ask(changed(LARGE, why_now=None, waiting_costs=None))
        self.assertEqual(code, 1)
        self.assertIn("why_now: missing (a large question needs it)", out)
        self.assertIn("waiting_costs: missing", out)
        for data, words in (("{", "not JSON"), ("[]", "must hold one JSON object"),
                            ({**LARGE, "plan": "oth"}, "plan: the file says oth, --plan fin"),
                            ({**LARGE, "session": "x"}, "session: the file says x")):
            code, out = self.ask(data)
            self.assertEqual(code, 1)
            self.assertIn(words, out)
        self.assertEqual(self.factory("ask", "--file", str(self.root / "none.json"))[0], 1)
        self.assertIn("must be texts", self.factory("ask", "--file", self.file({**LARGE, "session": 5}))[1])
        self.assertFalse(self.cfg.asks_dir.exists())

    def test_a_question_needs_a_session_and_a_plan_that_agree(self):
        path = self.file(LARGE)
        self.assertIn("session: missing", self.factory("ask", "--file", path)[1])
        code, out = self.factory("ask", "--file", path, "--session", "nobody")
        self.assertEqual(code, 1)
        self.assertIn("plan: missing, so an answer would reach no control", out)
        code, out = self.factory("ask", "--file", path, "--session", "control-oth", "--plan", "fin")
        self.assertIn("session control-oth belongs to plan oth, not fin", out)
        code, out = self.factory("ask", "--file", path, "--session", "control-fin")
        self.assertEqual(self.show(out.strip())["plan"], "fin", "a control's plan is in its name")

    def test_a_recommendation_that_is_not_controls_says_whose_it_is(self):
        self.assertNotIn("recommended_by", self.show(self.asked()))
        self.assertEqual(self.show(self.asked(SMALL, session="tst-a"))["recommended_by"], "tst-a")
        self.assertEqual(self.show(self.asked(changed(LARGE, recommended_by="the review"), session="tst-a"))
                         ["recommended_by"], "the review")

    def test_the_flags_of_running_sessions_still_work(self):
        code, out = self.factory("ask", "--session", "tst-a", "--plan", "fin", "--question", "Merge now?", "--option",
                                 "yes", "--option", "no", "--recommendation", "yes", "--impact", "small")
        self.assertEqual(code, 0, out)
        v = self.show(out.strip())
        self.assertEqual(out.strip(), state.ask_id("tst-a", "Merge now?"), "the id it always had")
        self.assertEqual((v["form"], v["recommendation"], v["impact"], v["weight"]), ("short", "yes", "small", None))
        self.assertEqual(v["options"], [{"id": "1", "label": "yes", "result": ""}, {"id": "2", "label": "no", "result": ""}])
        self.assertEqual(self.factory("ask", "--session", "tst-a")[0], 2, "neither --file nor --question")
        self.assertEqual(self.factory("ask", "--session", "tst-a", "--file", "x", "--option", "y")[0], 2, "both")

    def test_the_same_question_twice_is_one_and_changed_it_replaces_the_open_one(self):
        first = self.asked()
        before = self.snapshot_files()
        self.assertEqual(self.asked(), first)
        self.assertEqual(self.snapshot_files(), before, "nothing written")
        second = self.asked(changed(LARGE, because="The paint is here."))
        self.assertNotEqual(second, first, "an answer to the first text cannot land on the second")
        self.assertEqual(self.listed(), {second: "open"})
        self.assertEqual((self.show(first)["state"], self.show(first)["closed"]["replaced_by"]), ("replaced", second))
        self.assertEqual(self.show(second)["replaces"], first)

    def test_replace_takes_another_text_and_refuses_what_is_settled(self):
        first = self.asked()
        second = self.asked(changed(LARGE, question="Paint the shed, or tear it down?"), "--replace", first[:6])
        self.assertEqual(self.show(first)["closed"]["replaced_by"], second)
        code, out = self.ask(SMALL, "--replace", first)
        self.assertEqual(code, 1)
        self.assertIn(f"by {second}", out)
        self.assertEqual(self.listed(), {second: "open"})
        third = self.asked(SMALL)
        code, out = self.ask(changed(SMALL, because="They are old."), "--replace", second)
        self.assertIn(f"the same question is open as {third}", out)

    def test_an_unread_answer_is_never_closed_over(self):
        i = self.asked()
        self.factory("answer", i, "--option", "wait")
        for code, out in (self.ask(changed(LARGE, because="Other.")), self.ask(SMALL, "--replace", i),
                          self.factory("asks", "withdraw", i, "--reason", "moot"),
                          self.factory("record", "--plan", "fin", "--ask", i, "Paint it")):
            self.assertEqual(code, 1, out)
            self.assertIn("has an answer nobody has read yet: `factory inbox --plan fin --mark-seen`", out)
        self.assertEqual(self.listed(), {i: "answered"})
        self.assertNotIn("Paint it", self.decisions_text())

    def test_replacing_one_open_question_by_another_is_refused_not_ignored(self):
        x, y = self.asked(), self.asked(SMALL)
        code, out = self.ask(SMALL, "--replace", x)
        self.assertEqual(code, 1)
        self.assertIn(f"the same question is open as {y}", out)
        self.assertEqual(self.listed(), {x: "open", y: "open"})

    def test_a_replacement_stopped_halfway_is_completed_by_running_it_again(self):
        first = self.asked()
        with mock.patch.object(state, "_close", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.ask(SMALL, "--replace", first)
        second = self.asked(SMALL, "--replace", first)
        self.assertEqual(self.listed("--all"), {first: "replaced", second: "open"})
        self.assertEqual(self.asked(SMALL, "--replace", first), second, "and once more changes nothing")

    def test_asked_again_it_is_new_only_after_a_ruling(self):
        first = self.asked()
        self.factory("answer", first, "--option", "wait")
        self.pick_up()
        code, out = self.ask()
        self.assertIn("already asked and answered, and the answer was picked up: Leave it until spring", out)
        self.assertEqual(self.listed(), {first: "picked_up"}, "a control that forgot does not ask the owner twice")
        self.factory("record", "--plan", "fin", "--ask", first, "Spring")
        second = self.asked()
        self.assertEqual(self.listed("--all"), {first: "ruled", second: "open"})

    def test_a_picked_up_question_can_be_asked_better(self):
        first = self.asked()
        self.factory("answer", first, "explain it more simply")
        self.pick_up()
        second = self.asked(changed(LARGE, why_now="Frost is coming."), "--replace", first)
        self.assertEqual(self.listed("--all"), {first: "replaced", second: "open"})


class ListTests(Asked):
    def test_the_open_ones_of_a_plan_and_all_of_them(self):
        a, b = self.asked(), self.asked(SMALL)
        self.factory("ask", "--session", "tst-o", "--question", "Another plan's?")
        self.assertEqual(self.listed(), {a: "open", b: "open"})
        self.assertEqual(self.factory("asks", "withdraw", b, "--reason", "they are gone")[0], 0)
        self.assertEqual(self.listed(), {a: "open"})
        self.assertEqual(self.listed("--all"), {a: "open", b: "withdrawn"})
        self.assertEqual(self.show(b)["closed"]["reason"], "they are gone")
        code, out = self.factory("asks", "--plan", "fin")
        self.assertIn("open: 1\n", out)
        for words in (LARGE["question"], "control-fin, plan fin, large", "why now: The first frost",
                      "paint: Paint it now (recommended). Two days", "wait: Leave it until spring. One side",
                      "because: Bare wood rots", "evidence: Two boards", "waiting costs: After the frost",
                      "discuss with: control-fin", "sources: file:~/shed.md"):
            self.assertIn(words, out)
        self.assertIn("withdrawn: they are gone", self.factory("asks", "--all")[1])

    def test_the_json_has_every_promised_key(self):
        a, b = self.asked(), self.asked(SMALL)
        self.factory("answer", a, "but quickly", "--option", "paint")
        code, out = self.factory("asks", "--json")
        for v in json.loads(out):
            self.assertLessEqual(ALWAYS, set(v))
        v = self.show(a)
        self.assertEqual(set(v["answer"]), {"text", "option", "words", "from", "by", "at", "picked_up_at"})
        self.factory("record", "--plan", "fin", "--ask", b, "Yes")
        self.assertEqual(set(self.show(b)["ruling"]), {"at", "text"})

    def test_withdraw_wants_a_reason_and_an_open_question(self):
        i = self.asked()
        self.assertEqual(self.factory("asks", "withdraw", i)[0], 2)
        self.assertEqual(self.factory("asks", "withdraw", "--reason", "x")[0], 2)
        self.assertEqual(self.factory("asks", "list", i)[0], 2)
        self.assertEqual(self.factory("asks", "withdraw", "nope", "--reason", "x")[0], 1)
        self.factory("asks", "withdraw", i, "--reason", "moot")
        code, out = self.factory("asks", "withdraw", i, "--reason", "again")
        self.assertEqual(code, 1)
        self.assertIn("moot", out)
        code, out = self.factory("answer", i, "yes")
        self.assertEqual(code, 1, "and it takes no answer")
        self.assertIn("it was withdrawn", out)
        self.assertEqual(self.listed(), {})


class AnswerTests(Asked):
    def test_an_option_own_words_or_both(self):
        i = self.asked()
        for argv, option, words, text in (
                (("--option", "paint"), "paint", None, "Paint it now"),
                (("Burn it",), None, "Burn it", "Burn it"),
                (("But green.", "--option", "paint"), "paint", "But green.", "Paint it now. But green.")):
            self.assertEqual(self.factory("answer", i[:8], *argv)[0], 0)
            a = self.show(i)["answer"]
            self.assertEqual((a["option"], a["words"], a["text"]), (option, words, text))
        self.assertEqual(len(state.answers(self.cfg)), 1, "each replaced the one before")
        code, out = self.factory("answer", i, "--option", "burn")
        self.assertEqual(code, 1)
        self.assertIn("has no option 'burn' (it has: paint, wait)", out)
        self.assertEqual(self.factory("answer", i)[0], 1, "an empty answer")

    def test_a_small_question_is_accepted_by_its_recommended_id(self):
        i = self.asked(SMALL)
        self.assertEqual(self.factory("answer", i, "--option", "yes")[0], 0)
        self.assertEqual(self.show(i)["answer"]["text"], SMALL["say"])

    def test_the_hosts_way_from_a_file_with_json(self):
        i = self.asked()
        code, out = self.factory("answer", i, "--from", "owner-page", "--json", "--file",
                                 self.file({"option": "wait", "words": "--ask me \"in March\"\nplease"}))
        self.assertEqual(code, 0, out)
        v = json.loads(out)
        self.assertEqual((v["state"], v["answer"]["from"], v["answer"]["by"]), ("answered", "owner-page", None))
        self.assertEqual(v["answer"]["words"], "--ask me \"in March\"\nplease")
        self.pick_up()
        code, out = self.factory("answer", i, "--from", "owner-page", "--json", "--file", self.file({"option": "paint"}))
        self.assertEqual((code, json.loads(out)["state"]), (1, "picked_up"))
        self.assertIn("control picked up the answer", json.loads(out)["problems"][0])
        for bad in ({"option": "paint", "note": "x"}, {"option": 1}, []):
            self.assertEqual(self.factory("answer", i, "--file", self.file(bad))[0], 1)
        self.assertEqual(self.factory("answer", i, "x", "--file", "f")[0], 2)

    def test_a_session_is_recorded_as_itself_and_never_as_the_owners_page(self):
        i = self.asked()
        with self.in_session("control-fin"):
            code, out = self.factory("answer", i, "--option", "paint", "--from", "owner-page")
            self.assertEqual(code, 1)
            self.assertIn("runs inside a Claude session (control-fin)", out)
            self.assertEqual(self.show(i)["state"], "open")
            self.assertEqual(self.factory("answer", i, "--option", "paint")[0], 0)
        a = self.show(i)["answer"]
        self.assertEqual((a["from"], a["by"]), ("command-line", "control-fin"))
        self.assertIn("from: the command line, by control-fin", self.factory("inbox")[1])
        self.assertIn("control-fin answered control-fin: Paint it now", state.decisions(self.cfg)[0]["text"])

    def test_a_real_claude_process_above_is_seen(self):
        i = self.asked()
        run = f"{sys.executable} -m factory answer {i} --option paint --from owner-page; exit $?"
        r = subprocess.run(["bash", "-c", 'exec -a claude bash -c "$1"', "bash", run], cwd=TOOLS, env=self.env(),
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("runs inside a Claude session", r.stderr)

    def test_a_session_does_not_replace_the_owners_unread_answer(self):
        i = self.asked()
        self.factory("answer", i, "--option", "wait", "--from", "owner-page")
        with self.in_session("tst-a"):
            code, out = self.factory("answer", i, "--option", "paint")
        self.assertEqual(code, 1)
        self.assertIn("the owner answered question", out)
        self.assertEqual(self.show(i)["answer"]["option"], "wait")
        self.assertEqual(self.factory("answer", i, "--option", "paint", "--from", "owner-page")[0], 0, "the owner may")

    def test_picking_up_and_answering_take_turns(self):
        i = self.asked()
        self.factory("answer", i, "first")
        stored = lambda: [state._records(d) for d in (self.cfg.asks_dir, self.cfg.answers_dir, self.cfg.rulings_dir)]
        for step in (lambda: self.factory("answer", i, "second"), lambda: state.inbox(self.cfg, mark_seen=True),
                     lambda: state.register_ask(self.cfg, [], SMALL, "control-fin", "fin"),
                     lambda: self.factory("record", "--plan", "fin", "--ask", i, "Second"),
                     lambda: state.withdraw_ask(self.cfg, [], state.ask_id("control-fin", SMALL["question"]), "fin", "x")):
            before = stored()
            t = threading.Thread(target=step)
            with state.asks_lock(self.cfg):
                t.start()
                t.join(0.3)
                self.assertTrue(t.is_alive(), "it waits for the lock")
                self.assertEqual(stored(), before)
            t.join(20)
            self.assertNotEqual(stored(), before)
        self.assertEqual(self.show(i)["answer"]["text"], "second")


class RefusalTests(Asked):
    def refusal(self, *argv) -> tuple[list[str], str | None]:
        """What the command prints with --json when it refuses: every problem, and the question's state."""
        code, out = self.factory(*argv, "--json")
        r = json.loads(out)
        self.assertEqual((code, set(r), r["ok"]), (1, {"ok", "problems", "state"}, False), out)
        return r["problems"], r["state"]

    def test_every_command_refuses_in_the_one_shape(self):
        i = self.asked()
        ask = ("ask", "--session", "control-fin", "--file")
        self.assertEqual(self.refusal(*ask, self.file(changed(LARGE, question="Other?", why_now=None, because=None))),
                         (["why_now: missing (a large question needs it)", "because: missing (a large question needs it)"],
                          None))
        self.assertEqual(self.refusal(*ask, self.file("[]")), (["--file: must hold one JSON object"], None))
        self.assertEqual(self.refusal("asks", "show", "nope"), (["no single question matches 'nope'"], None))
        self.assertEqual(self.refusal("answer", "nope", "x"), (["no single question matches 'nope'"], None))
        self.assertEqual(self.refusal("answer", i, "--option", "burn"),
                         ([f"question {i} has no option 'burn' (it has: paint, wait)"], "open"))
        no_plan = ["no single controlled plan matches 'gone'"], None
        for argv in ((*ask, self.file(SMALL)), ("asks",), ("asks", "show", i), ("answer", i, "x")):
            self.assertEqual(self.refusal(*argv, "--plan", "gone"), no_plan)
        self.factory("answer", i, "--option", "wait")
        problems, was = self.refusal(*ask, self.file(SMALL), "--replace", i)
        self.assertEqual(was, "answered")
        self.assertIn("has an answer nobody has read yet", problems[0])
        self.assertEqual(self.refusal("asks", "withdraw", i, "--reason", "moot")[1], "answered")

    def test_half_a_character_is_refused_and_the_inbox_still_reads(self):
        """A lone surrogate is valid in JSON (`"\\ud83d"`, an emoji cut in two) and cannot be printed."""
        i = self.asked()
        ask = ("ask", "--session", "control-fin")
        half = "an emoji cut in two"
        for where, argv in (("options 2 label", (*ask, "--file", self.file(changed(LARGE, options=[
                                LARGE["options"][0], {**LARGE["options"][1], "label": "Wait \ud83d"}]), "1.json"))),
                            ("sources 1", (*ask, "--file", self.file(changed(LARGE, sources=["file:\udc00"]), "2.json"))),
                            ("session", ("ask", "--plan", "fin", "--file", self.file({**LARGE, "session": "\ud83d"}, "3.json"))),
                            ("question", (*ask, "--question", "Now\udcff?"))):
            with self.subTest(where=where):
                problems, _ = self.refusal(*argv)
                self.assertTrue(problems[0].startswith(f"{where}: ") and half in problems[0], problems)
        for argv in (("--file", self.file({"option": "wait", "words": "Yes \ud83d"})), ("Yes \udcff",)):
            problems, was = self.refusal("answer", i, *argv)
            self.assertTrue(problems[0].startswith("words: ") and half in problems[0], problems)
            self.assertEqual(was, "open")
        problems, was = self.refusal("asks", "withdraw", i, "--reason", "moot \udcff")
        self.assertEqual((problems[0].startswith("reason: ") and half in problems[0], was), (True, "open"), problems)
        code, out = self.factory("record", "--plan", "fin", "--ask", i, "Drop \udcff", "--item", "A1", "--status", "done")
        self.assertEqual(code, 1)
        self.assertIn("ruling: holds half a character", out)
        self.assertIn("| A1 | composite | - | doing |", self.note.read_text())
        self.assertEqual(self.listed("--all"), {i: "open"})
        self.assertEqual(self.factory("answer", i, "--file", self.file({"words": "Yes \ud83d\ude00"}))[0], 0, "a whole one")
        r = subprocess.run([sys.executable, "-m", "factory", "inbox"], cwd=TOOLS, env=self.env(PYTHONUTF8="1"),
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertIn("Yes \U0001f600", r.stdout)

    def test_withdraw_prints_the_question_as_it_stands(self):
        code, out = self.factory("asks", "withdraw", self.asked(), "--reason", "moot", "--json")
        self.assertEqual((code, json.loads(out)["state"], json.loads(out)["closed"]["reason"]), (0, "withdrawn", "moot"))


class CallerTests(Kit):
    def test_the_tmux_server_is_not_a_session(self):
        """It keeps the command line it was started with, which names claude when a session was the first."""
        procs = {10: ("python3", "python3 host.py", 9), 9: ("bash", "bash", 8),
                 8: ("tmux: server", "tmux new-session -s claude-x /home/x/bin/claude --model m", 1)}
        stat = lambda pid: [procs[pid][0], "S", str(procs[pid][2]), *["0"] * 17, "77"] if pid in procs else None
        with mock.patch.object(state, "_stat", stat), mock.patch.object(state, "_cmdline", lambda pid: procs[pid][1]):
            self.assertEqual(state.claude_pid(10), (None, None))
            procs[9] = ("claude", "claude --model m", 8)
            self.assertEqual(state.claude_pid(10), (9, "77"))
            procs.update({n: ("sh", "sh", n - 1) for n in range(11, 31)})
            self.assertEqual(state.claude_pid(30), (9, "77"), "however deep the command is nested")

    def test_a_session_without_a_heartbeat_is_named_by_its_environment_or_not_at_all(self):
        with mock.patch.object(state, "claude_pid", return_value=(4242, "7")):
            self.assertEqual(state.calling_session(self.cfg), "unnamed session")
            with mock.patch.dict(os.environ, {"FACTORY_SESSION": "tst-a"}):
                self.assertEqual(state.calling_session(self.cfg), "tst-a")
        with mock.patch.object(state, "claude_pid", return_value=(None, None)):
            self.assertIsNone(state.calling_session(self.cfg))


class RulingTests(Asked):
    def rule(self, *argv):
        return self.factory("record", "--plan", "fin", *argv)

    def test_the_states_from_asked_to_ruled(self):
        i = self.asked()
        self.assertEqual(self.show(i)["state"], "open")
        self.factory("answer", i, "--option", "paint")
        self.assertEqual(self.show(i)["state"], "answered")
        self.pick_up()
        v = self.show(i)
        self.assertEqual(v["state"], "picked_up")
        self.assertAlmostEqual(v["answer"]["picked_up_at"], time.time(), delta=60)
        code, out = self.rule("--ask", i[:8], "Paint the shed this week", "--item", "A1", "--status", "done")
        self.assertEqual(code, 0, out)
        self.assertRegex(self.decisions_text(), rf"(?m)^- \d{{4}}-\d\d-\d\d \d\d:\d\d Paint the shed this week \(ask {i}\)$")
        self.assertIn("| A1 | composite | - | done |", self.note.read_text())
        self.assertEqual((self.show(i)["state"], self.show(i)["ruling"]["text"]), ("ruled", "Paint the shed this week"))
        self.assertEqual(self.listed(), {})
        self.assertEqual(self.rule("--ask", i, "In green")[0], 0, "ruled again: the later one stands")
        self.assertEqual(self.show(i)["ruling"]["text"], "In green")

    def test_a_ruling_needs_no_answer_and_may_settle_several(self):
        a, b = self.asked(), self.asked(SMALL)
        self.assertEqual(self.rule("--ask", a, "--ask", b, "OWNER, in the conversation: yes to both")[0], 0)
        self.assertIn(f"yes to both (ask {a}) (ask {b})\n", self.decisions_text())
        self.assertEqual(self.listed("--all"), {a: "ruled", b: "ruled"})
        self.assertIn("a ruling was recorded", self.factory("answer", a, "no")[1])

    def test_a_refused_or_dry_ruling_changes_nothing(self):
        i = self.asked()
        gone = self.asked(SMALL)
        self.factory("asks", "withdraw", gone, "--reason", "moot")
        code, other = self.factory("ask", "--session", "control-oth", "--question", "Theirs?")
        before = self.snapshot_files()
        self.assertEqual(self.rule("--ask", i, "Paint", "--dry-run")[0], 0)
        for argv, words in ((("--ask", other.strip(), "x"), "belongs to plan oth, not fin"), (("--ask", gone, "x"), "was withdrawn"),
                            (("--ask", "nope", "x"), "no single question matches 'nope'"),
                            (("--ask", i, "--ask", i, "x"), "given twice"),
                            (("--ask", i, "two\nlines"), "one non-empty line")):
            code, out = self.rule(*argv, "--item", "A1", "--status", "done")
            self.assertEqual(code, 1, out)
            self.assertIn(words, out)
        self.assertEqual(self.rule("--ask", i)[0], 2)
        after = self.snapshot_files()
        self.assertEqual(after, before)

    def test_a_ruling_that_cannot_be_written_leaves_everything_as_it_was(self):
        i = self.asked()
        self.rule("--ask", i, "First")
        j = self.asked(SMALL)
        before = self.snapshot_files()
        real = open

        def refuse(path, mode="r", *a, **kw):
            if str(path).endswith("DECISIONS.md") and mode == "a":
                raise OSError("disk full")
            return real(path, mode, *a, **kw)

        with mock.patch("builtins.open", refuse):
            code, out = self.rule("--ask", i, "--ask", j, "Second", "--item", "A1", "--status", "done")
        self.assertEqual(code, 1)
        self.assertIn("disk full", out)
        self.assertEqual(self.snapshot_files(), before)

    def test_a_workers_status_line_can_be_ruled_on(self):
        status = self.control / "status" / "tst-a.md"
        status.write_text("session: tst-a\nphase: 1\nask: left or right?\n")
        self.add_tmux("claude-tst-a", self.root)
        i = state.ask_id("tst-a", "left or right?")
        self.assertEqual(self.listed(), {i: "open"})
        self.assertEqual(self.rule("--ask", i, "Left")[0], 0)
        self.assertEqual(self.listed(), {})
        self.assertIn(f"settled, but still in tst-a's status file [{i}] (ruled): left or right?",
                      self.factory("orient", "--plan", "fin")[1], "it may be asking again")
        status.write_text("session: tst-a\nphase: 2\nask: none\n")
        self.assertNotIn("still in", self.factory("orient", "--plan", "fin")[1])
        self.assertEqual(self.listed("--all"), {i: "ruled"}, "kept after the line is gone")
        self.assertEqual(self.show(i)["question"], "left or right?")


class ShownTests(Asked):
    def test_orient_and_wake_show_the_question_the_answer_and_what_still_needs_a_ruling(self):
        i = self.asked()
        self.asked(SMALL)
        out = self.factory("orient", "--plan", "fin")[1]
        self.assertIn(f"  open ask [{i}] control-fin: {LARGE['question']}\n"
                      "      options: paint = Paint it now (recommended); wait = Leave it until spring\n", out)
        self.assertIn(f"      recommended: {SMALL['say']}\n", out)
        self.factory("answer", i, "--option", "wait", "--from", "owner-page")
        out = self.factory("wake", "--plan", "fin")[1]
        self.assertIn(f"  [{i}] control-fin: Leave it until spring\n      asked: {LARGE['question']}\n"
                      "      from: the owner's page\n", out)
        self.assertNotIn("no ruling yet", out, "said once, in the inbox")
        out = self.factory("wake", "--plan", "fin")[1]
        self.assertIn("inbox: 0 answer(s)", out)
        self.assertIn(f"picked up, no ruling yet [{i}] control-fin: {LARGE['question']}\n"
                      "      answer: Leave it until spring (from the owner's page)\n", out)
        self.assertIn(f'record --plan fin --ask {i} "<ruling>"', out)
        self.factory("record", "--plan", "fin", "--ask", i, "Spring it is")
        self.assertNotIn(i, self.factory("orient", "--plan", "fin")[1].split("sessions of fin")[0])

    def test_status_shows_the_whole_question_and_its_options(self):
        long = "Paint the shed? " + "It is bare. " * 15
        i = self.asked(changed(LARGE, question=long.strip()))
        out = self.factory("status", "--no-screens")[1]
        self.assertIn(f"decisions needed: 1\n   [{i}] control-fin: {long.strip()}\n       options: paint = Paint it now (rec", out)
        v = json.loads(self.factory("status", "--no-screens", "--json")[1])
        self.assertEqual(v["asks"][0]["options"], LARGE["options"])
        self.assertEqual(v["controlled"][0]["asks"][0]["why_now"], LARGE["why_now"])

    def test_the_watcher_says_where_the_answer_came_from(self):
        i = self.asked()
        with mock.patch.object(cli, "time", mock.Mock(wraps=time, sleep=lambda _: state.answer_ask(
                self.cfg, [], i, option="wait", source="owner-page"))):
            out = self.factory("watch", "--plan", "fin", "--interval", "0", "--timeout", "0.005")[1]
        self.assertIn("answer for control-fin: Leave it until spring (from the owner's page)", out)

    def test_decisions_name_the_owner_only_for_a_page(self):
        for source, by, words in (("owner-page", None, "Owner answered s: x"), ("status-page", None, "Owner answered s: x"),
                                  ("command-line", "tst-a", "tst-a answered s: x"),
                                  ("command-line", None, "The command line answered s: x"), (None, None, "Answered s: x")):
            state.write_answer(self.cfg, {"id": "a", "session": "s", "question": "Q?"}, "x", source=source, by=by)
            self.assertTrue(state.decisions(self.cfg)[0]["text"].startswith(words), state.decisions(self.cfg)[0]["text"])


class BeforeTests(Asked):
    """Files and status lines in the shape they had before this format (copied from a live state, words changed)."""

    OLD_ANSWER = {"id": "125c6961f6f4", "session": "tst-old", "ask": "F3, not blocking. Options: (a) one; (b) two.",
                  "answer": "F3: option (a).", "at": 1797331944.01, "seen": True}
    WITH_PLAN = {"id": "e4d99ff7da4f", "session": "tst-b", "ask": "May item 3 move? Recommend: yes.",
                 "answer": "Yes.", "at": 1797993271.93, "seen": False, "plan": "fin"}
    OLD_ASK = {"session": "tst-c", "question": "Refuse or warn?", "options": ["refuse", "warn"], "recommendation":
               "refuse", "impact": "authors see it", "created": 1797331000.5, "plan": "fin", "id": "0a1b2c3d4e5f"}

    def write(self, folder, *records):
        for r in records:
            state.write_json(folder / f"{r['id']}.json", r)

    def test_old_answers_read(self):
        self.write(self.cfg.answers_dir, self.OLD_ANSWER, self.WITH_PLAN)
        code, out = self.factory("inbox", "--plan", "fin")
        self.assertIn("[e4d99ff7da4f] tst-b: Yes.\n    asked: May item 3 move? Recommend: yes.\n"
                      "    from: a source that was not recorded", out)
        self.assertEqual(self.listed(), {"e4d99ff7da4f": "answered"}, "unread, though its session has moved on")
        self.assertEqual(state.open_asks(self.cfg, []), [], "but no page asks it any more")
        v = self.show("125c")
        self.assertEqual((v["state"], v["form"], v["plan"], v["question"]), ("picked_up", "line", None, self.OLD_ANSWER["ask"]))
        self.assertEqual(v["answer"], {"text": "F3: option (a).", "option": None, "words": "F3: option (a).", "from": None,
                                       "by": None, "at": 1797331944.01, "picked_up_at": None})
        self.pick_up()
        self.assertEqual(self.listed("--all"), {"e4d99ff7da4f": "picked_up"})
        self.assertEqual(self.listed(), {}, "history: no session shows it any more")

    def test_an_old_ask_reads_takes_an_answer_and_a_ruling(self):
        self.write(self.cfg.asks_dir, self.OLD_ASK, {**self.OLD_ASK, "id": "ffff", "question": "Gone?", "closed": True})
        i = self.OLD_ASK["id"]
        self.assertEqual(self.listed("--all"), {i: "open", "ffff": "withdrawn"})
        self.assertIn(f"  open ask [{i}] tst-c: Refuse or warn?\n", self.factory("orient", "--plan", "fin")[1])
        self.assertIn("1: refuse\n      2: warn\n      recommendation: refuse\n      impact: authors see it",
                      self.factory("asks", "show", i)[1])
        self.assertEqual(self.factory("answer", i, "--option", "2")[0], 0)
        self.assertEqual(self.show(i)["answer"]["text"], "warn")
        self.pick_up()
        self.assertEqual(self.factory("record", "--plan", "fin", "--ask", i, "Warn")[0], 0)
        self.assertEqual(self.show(i)["state"], "ruled")

    def test_a_status_line_reads_and_takes_answers_until_it_changes(self):
        status = self.control / "status" / "tst-a.md"
        status.write_text("session: tst-a   task: x   updated: 2026-12-23 09:00\nphase: 1\nask: left or right?; left\n")
        self.add_tmux("claude-tst-a", self.root)
        i = state.ask_id("tst-a", "left or right?; left")
        self.assertEqual(self.listed(), {i: "open"})
        for words in ("left", "no, right"):  # answered and read, it can be answered again
            self.assertEqual(self.factory("answer", "--plan", "fin", i, words)[0], 0)
            self.pick_up()
        self.assertEqual(self.show(i)["answer"]["text"], "no, right")
        self.assertIn("status file", self.factory("asks", "withdraw", i, "--reason", "x")[1])
        status.write_text("session: tst-a\nphase: 2\nask: none\n")
        self.assertEqual(self.listed(), {})
        code, out = self.factory("answer", i, "yes, left")
        self.assertEqual(code, 1)
        self.assertIn("tst-a no longer asks it", out)
        self.assertEqual(self.show(i)["answer"]["text"], "no, right")

    def test_a_question_in_a_status_line_and_registered_is_one(self):
        (self.control / "status" / "tst-a.md").write_text("session: tst-a\nphase: 1\nask: left or right?\n")
        self.add_tmux("claude-tst-a", self.root)
        code, out = self.factory("ask", "--session", "tst-a", "--question", "left or right?", "--option", "left")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.listed(), {out.strip(): "open"})
        self.assertEqual(self.show(out.strip())["form"], "short")


if __name__ == "__main__":
    unittest.main()
