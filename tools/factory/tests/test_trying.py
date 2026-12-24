"""Where the thing is that a question is about, and how to try it (design docs/sprints/center/k12-where-and-how.md): its form,
when the kit asks for it, what it looks up on this machine, and where it is printed."""

from __future__ import annotations

import json
import os
from unittest import mock

from factory import questions, trying
from factory.tests.test_questions import LARGE, SMALL, Asked, changed

STEP = {"do": "Look at the bare side."}


def asking(where="http://localhost:8/shed", *steps, **fields) -> dict:
    return changed(LARGE, **{"try": {"where": where, "steps": list(steps or [STEP])}}, **fields)


class FormTests(Asked):
    def problems(self, *steps, where="http://localhost:8/shed") -> list[str]:
        return questions.problems(asking(where, *steps))

    def test_a_place_is_a_web_address_or_a_whole_path(self):
        for good in ("https://shed.example/a?b=1&c=<2>", "http://localhost:8765", "HTTP://localhost/x", "/srv/shed", "~/shed/the photos", "/"):
            with self.subTest(good=good):
                self.assertEqual(self.problems(where=good), [])
                self.assertEqual(self.problems({**STEP, "where": good}), [], "in a step too")
        neither = "is neither a web address (http or https) nor a whole path: begin a path with / or ~/"
        for bad, fault in (("shed/photos", neither), ("./photos", neither), ("~neighbour/shed", neither), ("file:/srv/shed", neither),
                           ("javascript:alert(1)", neither), ("data:text/html,x", neither), ("C:\\shed", neither),
                           ("http://", "is not a web address that opens"), ("https://a b.example", "is not a web address that opens"),
                           ("https://bank.example@evil.example/", "is not a web address that opens"), ("http://[x", "is not a web address that opens"),
                           ("/home/<you>/shed", "'<you>' is a placeholder"), ("/path/to/shed", "'path/to/' is a placeholder"),
                           ("/srv/…/shed", "'…' is a placeholder"), ("/srv/a\nb", "must be one line of visible characters"),
                           ("/srv/\u202egnp.x", "must be one line of visible characters"),
                           ("/" + "a" * 300, "301 characters, of 300 at most"), (" ", "missing"), (None, "missing"), (3, "missing")):
            with self.subTest(bad=bad):
                (found,) = self.problems(where=bad)
                self.assertTrue(found.startswith("try where: ") and fault in found, found)
                if bad is None:  # in a step it is left out
                    continue
                (found,) = self.problems({**STEP, "where": bad})
                self.assertTrue(found.startswith("try step 1: where: ") and fault in found, found)

    def test_a_command_begins_with_its_folder(self):
        for good in ("cd ~/shed && ls", "cd ~", "cd /srv/shed", "cd '/srv/the shed' && ls -l | wc -l", 'cd "/srv/the shed" && ls',
                     "cd /srv/the\\ shed && X=1 make show", "cd /srv && diff main...new < in.txt > out.txt", 'cd ~/"the shed" && ls',
                     "cd '/srv/the shed'/side && ls", " cd /srv ", 'cd /srv && grep -c "<title>" x.html', "cd /srv && echo 'wait ... done'"):
            with self.subTest(good=good):
                self.assertEqual(self.problems({**STEP, "run": good}), [])
        folder = "works only where the step before it ended: begin with the folder, cd /a/whole/path && ..."
        for bad, fault in (("ls", folder), ("scripts/show.sh 01", folder), ("cd shed && ls", folder), ("cd ~/shed; ls", folder),
                           ("cd '~/shed' && ls", folder), ("cd $HOME/shed && ls", folder), ("cd ~neighbour && ls", folder),
                           ('cd "/srv/a\\" && ls', folder), ("cd '' && ls", folder), ("cd '/srv && ls", folder),
                           ("cd ~/shed && show <name>", "'<name>' is a placeholder"), ("cd ~/shed && show <the name>", "'<the name>' is a placeholder"),
                           ("...", "'...' is a placeholder"), ("cd ~/shed && show YOUR_NAME", "'YOUR_NAME' is a placeholder"),
                           ("cd ~/shed\nls", "must be one line"), ("cd ~/" + "a" * 300, "at most"), ("", "missing"), (["ls"], "missing")):
            with self.subTest(bad=bad):
                (found,) = self.problems({**STEP, "run": bad})
                self.assertTrue(found.startswith("try step 1: run: ") and fault in found, found)

    def test_the_steps_are_a_short_list_of_sentences(self):
        self.assertEqual(self.problems(*[{**STEP, "see": "Grey wood."}] * 8), [])
        many = "try steps: must be a list of 1 to 8 steps, each with do"
        for steps in ([STEP] * 9, [], ["Look."], "Look.", None):
            with self.subTest(steps=steps):
                self.assertEqual(questions.problems(changed(LARGE, **{"try": {"where": "/", "steps": steps}})), [many])
        self.assertEqual(self.problems({**STEP, "where": None, "run": "cd /", "see": None}), [], "null is not given")
        for step, fault in (({"do": None}, "do: missing"), ({"do": "x" * 201}, "do: 201 characters, of 200 at most"), ({**STEP, "see": ""}, "see: missing"),
                            ({**STEP, "cmd": "ls"}, "cmd is not a field of a step (do, where, run, see)"),
                            ({**STEP, "where": "/", "run": "cd /"}, "opens a thing (where) and runs a command (run): make two steps")):
            with self.subTest(fault=fault):
                self.assertEqual(self.problems(STEP, step), [f"try step 2: {fault}"])
        self.assertEqual(questions.problems(changed(LARGE, **{"try": {"where": "/", "steps": [STEP], "how": "x"}})),
                         ["try: how is not a field of it (where, steps)"])
        self.assertEqual(questions.problems(changed(LARGE, **{"try": "the shed"})), [f"try: must be {trying.FORM}"])

    def test_the_sentences_are_in_plain_words_and_the_places_and_commands_are_not_text(self):
        q = asking("~/worktrees/golden-1", {"do": "Look.", "run": "cd ~/worktrees/k3 && git show deadbeef1"}, {"do": "Look.", "where": "/x/emit/PR-12"})
        self.assertEqual(questions.problems(q), [])
        q["try"]["steps"][0].update(do="Go to the worktree.", see="PR #12 is in.")
        q["try"]["steps"][1]["see"] = "It changed last night."
        self.assertEqual(questions.problems(q), ["try steps do uses 'worktree'", "try steps see uses 'PR #12'",
                                                 "try steps see says 'last night': name the day, it is read on another one"])

    def test_nothing_to_look_at_is_not_believed_when_the_text_sends_the_owner_somewhere(self):
        for field, text, said in (("because", "Try it before you answer: the level is yours.", "before you answer"),
                                  ("why_now", "It is ready in /home/x/shed/photos", "/home/x/shed/photos"), ("why_now", "Go to ~/shed first.", "~/shed"),
                                  ("why_now", "The new one is at localhost:8765.", "localhost:8765"), ("because", "Try it yourself.", "Try it yourself"),
                                  ("evidence", ["See http://localhost:8/compare/"], "http://localhost:8/compare/"),
                                  ("question", "Have a look: is it green enough?", "Have a look"),
                                  ("waiting_costs", "Nothing, so see for yourself.", "see for yourself")):
            with self.subTest(text=text):
                self.assertEqual(questions.problems(changed(LARGE, **{field: text})), [
                    f'{field} says {said!r}, and try says "nothing": give try the place and the steps, or say it without that'])
                self.assertEqual(questions.problems(asking(**{field: text})), [], "with a place it may say so")
        for text in ("Open the shop on Sunday and/or 24/7?", "Run the sale before the frost? 1/2 is sold.", "Should we try a cheaper mill?",
                     "Is the paint read by the scanner?", "Type /control again?", "Should we run it before the release, or try them first in one shop?",
                     "Should the shop answer at /api/v1/orders?"):
            with self.subTest(text=text):
                self.assertEqual(questions.problems(changed(LARGE, question=text)), [])


class HereTests(Asked):
    """What is looked up on this machine when the question is asked."""

    def setUp(self):
        super().setUp()
        self.shed = self.root / "the shed"
        self.shed.mkdir()
        (self.shed / "photo.png").touch()
        script = self.shed / "show.sh"
        script.write_text(f"#!/bin/sh\ntouch '{self.root}/ran'\n")
        script.chmod(0o755)
        (self.shed / "plain.sh").touch()

    def test_what_is_there_is_stored_and_no_command_is_run(self):
        steps = [{"do": "Open the photo.", "where": str(self.shed / "photo.png")},
                 *({"do": "Show it.", "run": f"cd '{self.shed}' && {c}"} for c in ("./show.sh 01", "X=1 ls | wc -l", "echo it", "(ls)")),
                 {"do": "Go there.", "run": f"cd '{self.shed}'"}]
        v = self.show(self.asked(asking(str(self.shed), *steps)))
        self.assertEqual(v["try"], {"where": str(self.shed), "steps": steps})
        self.assertFalse((self.root / "ran").exists())

    def test_what_is_not_there_is_refused_by_name(self):
        gone = self.shed / "gone"
        code, out = self.ask(asking(str(gone), {**STEP, "where": str(gone)}, {**STEP, "run": f"cd '{gone}' && ls"},
                                    *({**STEP, "run": f"cd '{self.shed}' && {c}"} for c in ("./shw.sh 01", "./plain.sh", "no-such-command-9 x"))), "--json")
        self.assertEqual((code, json.loads(out)["problems"]), (1, [
            f"try where: there is no {gone} on this machine", f"try step 1 where: there is no {gone} on this machine",
            f"try step 2 run: there is no folder {gone} on this machine", f"try step 3 run: './shw.sh' is no command in {self.shed}",
            f"try step 4 run: './plain.sh' is no command in {self.shed}", f"try step 5 run: 'no-such-command-9' is no command in {self.shed}"]))
        self.assertFalse(self.cfg.asks_dir.exists())

    def test_an_assignment_before_a_command_is_no_command(self):
        for command in ('FLAGS="-l -a" ls', "X='a b c' Y=1 ls", "A=$(git rev-parse --short HEAD) ls", 'A=$X"b c" ls'):
            with self.subTest(command=command):
                self.assertEqual(trying.not_there({"where": "/", "steps": [{**STEP, "run": f"cd / && {command}"}]}), [])
        self.assertEqual(trying.not_there({"where": "/", "steps": [{**STEP, "run": "cd / && X='a b' no-such-9 x"}]}),
                         ["try step 1 run: 'no-such-9' is no command in /"])

    def test_a_command_with_backticks_stays_whole_in_a_briefs_text(self):
        self.assertIn("1. Look at the bare side. `` cd / && echo `date` ``", trying.markdown({"where": "/", "steps": [{**STEP, "run": "cd / && echo `date`"}]}))

    def test_a_folder_that_is_a_file_is_no_folder(self):
        code, out = self.ask(asking("/", {**STEP, "run": f"cd '{self.shed}/photo.png'"}))
        self.assertEqual((code, "there is no folder" in out), (1, True))

    def test_the_home_is_written_out_and_the_same_question_is_still_the_same(self):
        with mock.patch.dict(os.environ, {"HOME": str(self.shed)}):
            q = asking("~/photo.png", {**STEP, "where": "~/photo.png"}, {**STEP, "run": "cd ~ && ls"})
            i = self.asked(q)
            self.assertEqual(self.asked(q), i)
        self.assertEqual(self.show(i)["try"], {"where": f"{self.shed}/photo.png", "steps": [
            {**STEP, "where": f"{self.shed}/photo.png"}, {**STEP, "run": "cd ~ && ls"}]}, "a shell knows ~, other programs do not")

    def test_the_kit_asks_for_it_and_takes_nothing_for_an_answer(self):
        code, out = self.ask(changed(SMALL, **{"try": None}))
        self.assertEqual(code, 1)
        for words in ("try: missing (a small question needs it): can the owner look at, open or run what this is about?",
                      '"where": "<a web address or a whole path>"', 'Else: "nothing"'):
            self.assertIn(words, out)
        i = self.asked(SMALL)
        self.assertNotIn("try", self.show(i))
        self.assertEqual(self.asked(SMALL), i, "the same question again")

    def test_it_is_printed_before_the_options(self):
        i = self.asked(asking(str(self.shed), {"do": "Open the photo.", "where": str(self.shed / "photo.png"), "see": "Grey wood."},
                              {"do": "Show it.", "run": f"cd '{self.shed}' && ./show.sh"}))
        said = f"""
      where it is: {self.shed}
        1. Open the photo.
           open: {self.shed}/photo.png
           then: Grey wood.
        2. Show it.
           run: cd '{self.shed}' && ./show.sh
      paint: Paint it now (recommended)."""
        for argv in (("asks", "--plan", "fin"), ("asks", "show", i)):
            self.assertIn(said, self.factory(*argv)[1])
