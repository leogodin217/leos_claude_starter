"""Several plans (design D2, D3, D12): plan folders join the status folders and decisions files, each session
belongs to one plan, and status, watch, inbox, answer and ask take --plan; answers are stamped with their plan."""

from __future__ import annotations

import json
import time
from unittest import mock

from factory import cli, records, state
from factory.tests._kit import PLAN, Kit


class TwoPlans(Kit):
    def setUp(self):
        super().setUp()
        self.other = self.root / "control-other"
        for d in ("status", "briefs", "allowed"):
            (self.other / d).mkdir(parents=True)
        (self.other / "DECISIONS.md").write_text("- 2026-12-19 09:00 other plan's ruling\n")
        (self.other / "STATE.md").write_text("# State\n")
        (self.root / "plans" / "other-plan.md").write_text(
            PLAN.format(control=self.other, handoffs=self.handoffs).replace("short-name: fin", "short-name: oth")
            .replace("# A plan", "# Other plan"))
        (self.control / "DECISIONS.md").write_text("- 2026-12-19 10:00 fin's ruling\n")
        self.cfg = self.reload()

    def reload(self):
        from factory import config
        return config.load(self.cfg_path)

    def status(self, folder, name, ask="none", phase="building"):
        (folder / "status" / f"{name}.md").write_text(f"session: {name}\nphase: {phase}\nwaiting on: nothing\nask: {ask}\n")


class JoinTests(TwoPlans):
    def test_each_plan_folder_joins_and_names_its_sessions_plan(self):
        self.status(self.control, "tst-a")
        self.status(self.other, "tst-o")
        self.status(self.root, "loose")  # the configured folder: no plan
        sess = {s.name: s.plan for s in state.sessions(self.cfg, screens=False)}
        self.assertEqual(sess, {"tst-a": "fin", "tst-o": "oth", "loose": None})
        self.assertEqual({(d["text"], d["plan"]) for d in state.decisions(self.cfg)},
                         {("fin's ruling", "fin"), ("other plan's ruling", "oth")})

    def test_a_launch_record_names_the_plan_before_the_folder(self):
        self.status(self.control, "tst-a")
        records.save(self.cfg, records.Record("tst-a", "oth", "composite", "/w", "b", "/b", None, "claude-tst-a",
                                              1.0, "launch"))
        self.assertEqual([s.plan for s in state.sessions(self.cfg, screens=False)], ["oth"])

    def test_a_configured_folder_that_is_also_a_plans_belongs_to_the_plan_once(self):
        self.cfg_path.write_text(self.cfg_path.read_text().replace('status_dirs = ["status"]',
                                                                   f'status_dirs = ["{self.control}/status"]'))
        cfg = self.reload()
        self.assertEqual([p for _, p in cfg.status_folders()].count("fin"), 1)
        self.assertEqual(len(cfg.status_folders()), 2)

    def test_check_names_a_plan_folder_missing(self):
        (self.other / "status").rmdir()
        problems = state.check(self.reload())
        self.assertIn(f"status folder missing: {self.other / 'status'}", problems)
        self.assertTrue(any("lacks status/" in p for p in problems))

    def test_status_with_and_without_plan(self):
        self.status(self.control, "tst-a")
        self.status(self.other, "tst-o")
        for n in ("tst-a", "tst-o"):
            self.add_tmux(f"claude-{n}", self.root)
        code, out = self.factory("status", "--no-screens")
        self.assertEqual(code, 0, out)
        self.assertIn("tst-a [fin]", out)
        self.assertIn("tst-o [oth]", out)
        code, out = self.factory("status", "--no-screens", "--plan", "oth")
        self.assertIn("factory t, plan oth", out)
        self.assertIn("tst-o", out)
        self.assertNotIn("tst-a", out)
        plans_part = out.split("\nplans\n")[1]
        self.assertIn("Other plan", plans_part)
        self.assertNotIn("A plan", plans_part)
        code, out = self.factory("status", "--plan", "nope")
        self.assertEqual(code, 2)
        self.assertIn("--plan: no single controlled plan matches 'nope'", out)


class AnswerTests(TwoPlans):
    def setUp(self):
        super().setUp()
        self.status(self.control, "tst-a", ask="refuse or warn? recommend refuse")
        self.status(self.other, "tst-o", ask="merge now? recommend yes")
        for n in ("tst-a", "tst-o"):
            self.add_tmux(f"claude-{n}", self.root)

    def asks(self):
        return {a["session"]: a for a in state.open_asks(self.cfg, state.sessions(self.cfg, screens=False))}

    def test_answers_are_stamped_and_the_inbox_filters_by_plan(self):
        asks = self.asks()
        self.assertEqual((asks["tst-a"]["plan"], asks["tst-o"]["plan"]), ("fin", "oth"))
        code, out = self.factory("answer", "--plan", "oth", asks["tst-a"]["id"], "refuse")
        self.assertEqual(code, 1, "an ask of plan fin is not answered under --plan oth")
        code, out = self.factory("answer", asks["tst-a"]["id"], "refuse")
        self.assertEqual(code, 0, out)
        self.factory("answer", "--plan", "oth", asks["tst-o"]["id"], "yes")
        state.write_json(self.cfg.answers_dir / "old.json", {"id": "old", "session": "x", "ask": "?", "answer": "an old one",
                                                             "at": 1.0, "seen": False})
        self.assertEqual([a["answer"] for a in state.inbox(self.cfg, plan="fin")], ["refuse"])
        code, out = self.factory("inbox", "--plan", "oth", "--mark-seen")
        self.assertIn("yes", out)
        self.assertNotIn("refuse", out)
        self.assertEqual(sorted(a["answer"] for a in state.inbox(self.cfg)), ["an old one", "refuse"])

    def test_the_stamp_holds_after_the_sessions_record_is_gone(self):
        records.save(self.cfg, records.Record("tst-a", "fin", "composite", "/w", "b", "/b", None, "claude-tst-a",
                                              1.0, "launch"))
        state.write_answer(self.cfg, self.asks()["tst-a"], "refuse")
        records.record_path(self.cfg, "tst-a").unlink()
        (self.control / "status" / "tst-a.md").unlink()
        self.assertEqual([a["answer"] for a in state.inbox(self.cfg, plan="fin")], ["refuse"])

    def test_a_structured_ask_takes_the_sessions_plan_or_refuses_another(self):
        code, out = self.factory("ask", "--session", "tst-o", "--question", "Q?")
        self.assertEqual(code, 0, out)
        ask = json.loads((self.cfg.asks_dir / f"{out.strip()}.json").read_text())
        self.assertEqual(ask["plan"], "oth")
        code, out = self.factory("ask", "--session", "tst-o", "--question", "Q2?", "--plan", "fin")
        self.assertEqual(code, 1)
        self.assertIn("belongs to plan oth, not fin", out)
        code, out = self.factory("ask", "--session", "new-one", "--question", "Q3?", "--plan", "fin")
        self.assertEqual(json.loads((self.cfg.asks_dir / f"{out.strip()}.json").read_text())["plan"], "fin")


class WatchTests(TwoPlans):
    """watch --plan wakes on its plan's sessions and answers, and on factory problems; never on a control session."""

    def setUp(self):
        super().setUp()
        self.status(self.control, "tst-a")
        self.status(self.other, "tst-o")
        for n in ("tst-a", "tst-o"):
            self.add_tmux(f"claude-{n}", self.root)

    def watch(self, change, *argv):
        """Run watch; `change` runs at its first pause (the watch's own sleep only, as in test_wake)."""
        done = []

        def pause(_):
            if not done:
                done.append(change())

        with mock.patch.object(cli, "time", mock.Mock(wraps=time, sleep=pause)):
            return self.factory("watch", "--interval", "0", "--timeout", "0.005", *argv)

    def gone(self, name):
        st = json.loads((self.root / "tmux.json").read_text())
        del st["sessions"][f"claude-{name}"]
        (self.root / "tmux.json").write_text(json.dumps(st))

    def test_another_plans_session_does_not_wake_it(self):
        code, out = self.watch(lambda: self.gone("tst-o"), "--plan", "fin")
        self.assertIn("no change in", out)
        code, out = self.watch(lambda: self.gone("tst-a"), "--plan", "fin")
        self.assertIn("tst-a: gone", out)

    def test_an_unfiltered_watch_wakes_on_any_plan(self):
        code, out = self.watch(lambda: self.gone("tst-o"))
        self.assertIn("tst-o: gone", out)

    def test_answers_wake_only_their_plans_watch(self):
        ask = {"id": "q", "session": "tst-o", "question": "Q?", "plan": "oth"}
        code, out = self.watch(lambda: state.write_answer(self.cfg, ask, "yes"), "--plan", "fin")
        self.assertIn("no change in", out)
        (self.cfg.answers_dir / "q.json").unlink()
        code, out = self.watch(lambda: state.write_answer(self.cfg, ask, "yes"), "--plan", "oth")
        self.assertIn("answer for tst-o: yes", out)

    def test_a_control_session_is_never_watched(self):
        state.write_json(self.cfg.beats_dir / "control-fin.json",
                         {"session": "control-fin", "role": "control", "plan": "fin", "state": "working",
                          "at": time.time()})
        code, out = self.watch(lambda: state.write_json(
            self.cfg.beats_dir / "control-fin.json",
            {"session": "control-fin", "role": "control", "plan": "fin", "state": "idle", "at": time.time()}),
            "--plan", "fin")
        self.assertIn("no change in", out)
