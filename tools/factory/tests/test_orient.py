"""factory orient: where a plan stands, read only (--mark-seen excepted)."""

from __future__ import annotations

import datetime
import os

from factory import records, state
from factory.tests._kit import PLAN, Kit, VaultKit


class OrientTests(Kit):
    def setUp(self):
        super().setUp()
        self.wt = self.worktree("composite", "sprint1")
        self.add_tmux("claude-tst-a", self.wt, env={"FACTORY_ROLE": "worker", "FACTORY_PLAN": "fin"})
        (self.control / "status" / "tst-a.md").write_text("session: tst-a\nphase: 2 (build)\nwaiting on: nothing\n"
                                                           "ask: none\n")
        self.write_report(self.wt, "Phase 1 done.\nControl session: HANDOFF READY abc1234\nmore lines")
        (self.control / "status" / "old.md").write_text("session: old\nphase: done (accepted)\n")

    def orient(self, *argv):
        return self.factory("orient", *argv)

    def test_one_plan_named_or_not(self):
        before = self.snapshot_files()
        code, out = self.orient()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.snapshot_files(), before, "read only")
        self.assertEqual(self.changing_calls(), [])
        for words in ("plan fin: A plan",
                      f"control  {self.control}",
                      f"{self.control}/STATE.md (operating state, the RULES file its sessions follow, the next action); "
                      f"the last 40 lines of {self.control}/DECISIONS.md",
                      "python3 -m factory <command>",
                      "status\n  Building.",
                      "items: 3 (doing 1, todo 2)",
                      "doing  A1: Sprint one (tst-a; branch `sprint1`)",
                      "ready  B1: Forge work",
                      "watcher: NONE. Start one as a background task (run_in_background, never with &):",
                      "python3 -m factory watch --plan fin\n",
                      "listener: NOT LISTENING: no control session of fin was ever seen",
                      "then at once: cd ",
                      "inbox: 0 answer(s)",
                      "sessions of fin: 1",
                      "tst-a                no heartbeat (tmux running;",
                      f"{self.wt}  branch sprint1",
                      "phase: 2 (build)",
                      "last report ",
                      ": Control session: HANDOFF READY abc1234",
                      "beside you: 0 running session(s) of other plans (none)"):
            self.assertIn(words, out)
        self.assertNotIn("old", out.split("sessions of fin")[1], "a closed session is not listed")
        self.assertEqual(self.orient("--plan", "fin")[1], out)

    def test_a_watcher_for_the_plan_is_named(self):
        state.write_json(self.cfg.watchers_dir / "w.json",
                         {"pid": os.getpid(), "pid_started": state._stat(os.getpid())[20], "plan": "fin", "since": 0})
        out = self.orient()[1]
        self.assertIn(f"watcher: pid {os.getpid()}, plan fin, since", out)
        self.assertNotIn("NONE", out)

    def test_inbox_is_the_plans_and_mark_seen_marks_only_those(self):
        state.write_answer(self.cfg, {"id": "a1", "session": "tst-a", "question": "Q?", "plan": "fin"}, "yes")
        state.write_answer(self.cfg, {"id": "o1", "session": "tst-o", "question": "Q?", "plan": "oth"}, "no")
        out = self.orient()[1]
        self.assertIn("inbox: 1 answer(s) not yet picked up\n  [a1] tst-a: yes", out)
        self.assertEqual(len(state.inbox(self.cfg, plan="fin")), 1, "not marked without --mark-seen")
        out = self.orient("--mark-seen")[1]
        self.assertIn("(now marked seen)", out)
        self.assertEqual(([a["id"] for a in state.inbox(self.cfg)]), ["o1"])

    def test_beside_you_and_the_listing_with_two_plans(self):
        other = self.root / "control-o"
        for d in ("status", "briefs", "allowed"):
            (other / d).mkdir(parents=True)
        (self.root / "plans" / "o.md").write_text(
            PLAN.format(control=other, handoffs=self.handoffs).replace("short-name: fin", "short-name: oth"))
        wt_f = self.worktree("forge", "forge-work")
        self.add_tmux("claude-tst-f", wt_f, env={"FACTORY_ROLE": "worker", "FACTORY_PLAN": "oth"})
        self.add_tmux("claude-owner", wt_f, env={})
        code, out = self.orient()
        self.assertEqual(code, 0)
        self.assertIn("2 controlled plans; orient one with --plan <short name>:", out)
        self.assertIn("fin ", out)
        out = self.orient("--plan", "fin")[1]
        self.assertIn("beside you: 1 running session(s) of other plans\n  tst-f                plan oth, forge, "
                      "branch forge-work", out)
        self.assertNotIn("owner", out.split("beside you")[1], "the owner's session is not control's")

    def test_an_older_control_still_running_is_named(self):
        me = {"pid": os.getpid(), "pid_started": state._stat(os.getpid())[20], "session_id": "old-sid", "cwd": "/eco"}
        state.write_json(self.cfg.beats_dir / "control-fin.json", {"role": "control", "plan": "fin", "previous": me})
        self.assertIn(f"older control of fin still running: pid {os.getpid()} (session old-sid, in /eco)",
                      self.orient()[1])

    def test_a_session_of_the_plan_with_a_record_and_no_tmux(self):
        records.save(self.cfg, records.Record("tst-r", "fin", "composite", str(self.wt), "sprint1", "/b", None,
                                              "claude-tst-r", 1.0, "launch"))
        (self.control / "status" / "tst-r.md").write_text("session: tst-r\nphase: 3\n")
        out = self.orient()[1]
        self.assertIn("tst-r ", out)
        self.assertIn("no tmux session", out)

    def test_no_plan_controlled_or_a_name_that_matches_none(self):
        self.assertEqual(self.orient("--plan", "nope")[0], 2)
        self.note.write_text(self.note.read_text().replace("status: active", "status: complete"))
        code, out = self.orient()
        self.assertEqual(code, 1)
        self.assertIn("no plan is controlled", out)
