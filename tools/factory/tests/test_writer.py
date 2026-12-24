"""A brief when the owner asks (writer.py): the job, what its writer is given, what it is held to, and what the owner has
read. A stand-in for Claude Code says what each test tells it to; no real session runs here. The fixture is an invented
shed."""

from __future__ import annotations

import copy
import json
import os
import signal
import time
import unittest
import warnings
from datetime import datetime
from pathlib import Path
from unittest import mock

from factory import briefs, config, entries, records, state, writer
from factory.tests._kit import Kit

FAKE_CLAUDE = r'''#!/usr/bin/env python3
"""Claude Code with -p and stream-json, as far as the writer needs it: one line in, one reply out."""
import json, os, sys, time
from pathlib import Path
here = Path(__file__).resolve().parent
plan = json.loads((here / "plan.json").read_text())
(here / "ran.json").write_text(json.dumps({"argv": sys.argv[1:], "env": dict(os.environ), "pid": os.getpid(),
                                           "cwd": os.getcwd(), "files": os.listdir()}))
def say(d): print(json.dumps(d), flush=True)
if plan.get("dies"):
    print(plan["dies"]); sys.exit(1)
if plan.get("silent"):
    time.sleep(60)
for n, line in enumerate(sys.stdin):
    with open(here / "heard.jsonl", "a") as f:
        f.write(line)
    if n == 0:
        say({"type": "system", "subtype": "init", "tools": plan.get("tools", []), "mcp_servers": [], "model": "m-1"})
    while plan.get("waits") and not (here / "go").exists():
        time.sleep(0.02)
    if plan.get("error"):
        say({"type": "result", "is_error": True, "result": plan["error"]}); sys.exit(1)
    reply = plan["replies"][min(n, len(plan["replies"]) - 1)]
    say({"type": "result", "is_error": False, "result": reply if isinstance(reply, str) else json.dumps(reply)})
'''

ROOF = {"weight": "large", "question": "Mend the roof before winter?", "why_now": "It leaks over the bench.",
        "options": [{"id": "mend", "label": "Mend it now", "result": "Two days, and the tools stay dry."},
                    {"id": "wait", "label": "Leave it", "result": "The bench stays wet."}],
        "recommended": "mend", "because": "The wood is here.", "evidence": ["A bucket fills in 3 nights."],
        "waiting_costs": "The first snow is near.", "discuss": "control-fin", "sources": ["file:~/shed/roof.md"]}


class Shed(Kit):
    """The owner read a brief up to 07:00 on 2 January 2026. Since then two pieces of work landed, a door jammed, a
    promise about paint was kept, and one question came up."""

    def setUp(self):
        super().setUp()
        left = warnings.catch_warnings(action="ignore", category=ResourceWarning)  # `write` leaves its runner behind on purpose
        left.__enter__()
        self.addCleanup(left.__exit__, None, None, None)
        self.fakes = self.root / "claude"
        self.fakes.mkdir()
        (self.fakes / "claude").write_text(FAKE_CLAUDE)
        (self.fakes / "claude").chmod(0o755)
        self.cfg_path.write_text(self.cfg_path.read_text().replace('command = ["claude"', f'command = ["{self.fakes}/claude"'))
        self.cfg = config.load(self.cfg_path)
        for p in (mock.patch.dict(os.environ, {"SECRET": "s"}),
                  mock.patch.object(state, "claude_pid", lambda start=None: (None, None))):
            p.start()
            self.addCleanup(p.stop)
        self.merge("composite", 3, "2026-01-02T06:00:00", "An older shelf")
        self.merge("composite", 4, "2026-01-02T08:00:00", "Shelves on the left wall")
        self.merge("forge", 7, "2026-01-02T09:00:00", "Hooks sorted")
        self.last = {"schema": "brief/1", "written_at": "2026-01-02T07:10", "written_by": "x",
                     "covers": {"from": "2026-01-01T07:00", "to": "2026-01-02T07:00"}, "headline": "The shed stands.",
                     **{k: [] for k in briefs.PARTS},
                     "problems": [{"id": "mice", "state": "in_progress", "what": "Mice.", "cost": "Seed.", "again": "Yes.",
                                   "sources": ["file:x"]}],
                     "also_landed": [{"what": "A shelf", "sources": ["pr:composite#3"]}],
                     "road": [{"id": "shelves", "what": "Shelves", "state": "now"}, {"id": "paint", "what": "Paint", "state": "next"}]}
        self.store(self.last, read=True)
        self.old = self.add("06:30", kind="done", title="A shelf is up", detail="On the back wall.", sources=["pr:composite#3"])
        self.shelves = self.add("08:00", kind="done", title="Shelves are up", detail="On the left wall.",
                                sources=["pr:composite#4"])
        self.door = self.add("06:40", kind="problem", what="The door jams.", cost="A cold hand.", again="Yes, when it is wet.",
                             state="in_progress", sources=["report:shed-a"])
        self.paint = self.add("09:30", kind="promise", said="The bench gets paint.", state="kept", proof="reported",
                              rows=[{"what": "The bench", "before": "bare", "now": "1,200 g of green"}],
                              sources=["report:shed-a"])
        with mock.patch("sys.stdin", mock.Mock(read=lambda: json.dumps(ROOF))), self.clock("09:40"):
            code, out = self.factory("ask", "--plan", "fin", "--session", "control-fin", "--file", "-")
        self.assertEqual(code, 0, out)
        self.roof = out.strip()

    def clock(self, at: str):
        return mock.patch("time.time", return_value=datetime.fromisoformat(f"2026-01-02T{at}").timestamp())

    def add(self, clock: str, **entry) -> str:
        with self.clock(clock):
            return entries.add(self.cfg, entry, "fin")["id"]

    def store(self, b: dict, read: bool = False) -> str:
        name = briefs.name_of(b)
        state.write_json(self.cfg.briefs_dir / f"{name}.json", b)
        if read:
            briefs.mark(self.cfg, name, True)
        return name

    def reply(self) -> dict:
        """A right brief for the shed, as its writer says it."""
        return {
            "headline": "One decision needs you. The shelves are up.",
            "decisions": [{"id": "roof", "ask": self.roof, "short": "The roof",
                           "letter": "It leaks. {mend|Mend it}, or {wait|leave it}.", **ROOF}],
            "problems": [
                {"id": "door", "entry": self.door, "state": "in_progress", "what": "The door jams.", "cost": "A cold hand.",
                 "again": "Yes.", "sources": ["report:shed-a"]},
                {"id": "mice", "state": "in_progress", "what": "Mice.", "cost": "Seed.", "again": "Yes.", "sources": ["file:x"]}],
            "done": [{"id": "shelves", "entry": self.shelves, "title": "Shelves are up", "detail": "On the left.",
                      "sources": ["pr:composite#4"]}],
            "also_landed": [{"what": "Hooks sorted", "sources": ["pr:forge#7"]}],
            "promises": [{"id": "paint", "entry": self.paint, "state": "kept", "said": "The bench gets paint.", "proof": "reported",
                          "rows": [{"what": "The bench", "before": "bare", "now": "1,200 g of green"}],
                          "sources": ["report:shed-a"]}],
            "road": [{"id": "paint", "what": "Paint", "state": "now"}], "working_now": [],
            "missing": ["What the sorted hooks are for."], "settled": {}}

    # ------------------------------------------------------------ the stand-in

    def plan(self, **plan) -> None:
        for f in ("ran.json", "heard.jsonl", "go"):
            (self.fakes / f).unlink(missing_ok=True)
        (self.fakes / "plan.json").write_text(json.dumps(plan))

    def ran(self) -> dict:
        return json.loads((self.fakes / "ran.json").read_text())

    def heard(self) -> list[str]:
        return [json.loads(l)["message"]["content"] for l in (self.fakes / "heard.jsonl").read_text().splitlines()]

    def go(self) -> None:
        (self.fakes / "go").touch()

    def brief(self, *argv: str) -> tuple[int, dict]:
        code, out = self.factory("brief", *argv, "--json")
        try:
            return code, json.loads(out)
        except ValueError:
            self.fail(out)

    def until(self, *states: str) -> dict:
        for _ in range(1000):
            job = self.brief("status")[1]
            if job["state"] in states:
                return job
            time.sleep(0.02)
        self.fail(f"still {job}; {(self.cfg.writer_dir / 'runner.log').read_text()}")

    def run_here(self, limit: float = 20) -> dict:
        """The runner in this process, for what a detached one cannot be told."""
        self.cfg.writer_dir.mkdir(parents=True, exist_ok=True)
        state.write_json(self.cfg.writer_dir / "job.json", {
            "id": "j", "state": "asked", "asked_at": "x", "deadline": time.time() + limit, "ended_at": None, "brief": None,
            "why": None, "pid": os.getpid(), "pid_started": state.start_time(os.getpid())})
        writer.run(self.cfg, "j")
        return writer.status(self.cfg)


class JobTests(Shed):
    def test_a_click_is_answered_at_once_a_second_finds_the_first_at_work_and_the_brief_is_stored(self):
        self.assertEqual(self.brief("status"), (0, {"state": "none", "asked_at": None, "ended_at": None, "brief": None, "why": None}))
        self.plan(replies=[self.reply()], waits=True)
        code, first = self.brief("write")
        self.assertEqual((code, first["started"], first["state"]), (0, True, "asked"))
        writing = self.until("writing")
        code, second = self.brief("write")
        self.assertEqual((code, second), (0, {**writing, "started": False}))
        self.go()
        done = self.until("ready", "failed")
        self.assertEqual((done["state"], done["why"], done["asked_at"]), ("ready", None, first["asked_at"]))
        b = briefs.load(self.cfg, done["brief"])
        self.assertEqual(b["headline"], "One decision needs you. The shelves are up.")
        self.assertEqual(b["covers"]["from"], briefs.when("2026-01-02T07:00").isoformat(timespec="seconds"))
        self.assertEqual(b["written_by"], "a fresh Claude Code session (m-1), when the owner asked")
        self.assertNotIn("settled", b)
        self.assertEqual(len(self.heard()), 1)
        self.assertIn("## Not in the records\n\n- What the sorted hooks are for.\n", self.factory("brief", "show")[1])

    def test_its_period_ends_before_it_looks_at_what_landed_so_the_next_one_has_the_rest(self):
        self.plan(replies=[self.reply()], waits=True)
        self.brief("write")
        self.until("writing")
        with mock.patch("time.time", return_value=time.time() + 1):
            late = entries.add(self.cfg, {"kind": "done", "title": "A lamp hangs", "detail": "Late.", "sources": ["report:x"]}, "fin")
        self.go()
        name = self.until("ready", "failed")["brief"]
        self.assertEqual(self.brief("read", name)[0], 0)
        _, left = self.entry("list", "--unread")
        self.assertEqual([e["id"] for e in left["entries"]], [late["id"], self.door])

    def test_claude_code_gets_no_tools_no_settings_and_no_secret_and_runs_in_an_empty_folder(self):
        self.plan(replies=[self.reply()])
        self.brief("write")
        self.assertEqual(self.until("ready", "failed")["why"], None)
        ran = self.ran()
        argv = ran["argv"]
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        for flag in ("-p", "--restricted", "--strict-mcp-config", "--no-session-persistence", "--disable-slash-commands"):
            self.assertIn(flag, argv)
        self.assertEqual(argv[argv.index("--system-prompt-file") + 1], str(writer.INSTRUCTION))
        self.assertEqual(argv[argv.index("--model") + 1], "m")
        self.assertEqual(set(ran["env"]) - {"LC_CTYPE", "PWD"}, {"HOME", "PATH", "LANG", "USER", "DISABLE_AUTOUPDATER"})
        self.assertEqual(ran["files"], [])

    def test_a_permission_the_launch_command_gives_does_not_reach_it(self):
        self.cfg_path.write_text(self.cfg_path.read_text().replace('claude", "--model"', 'claude", "--dangerously-skip-permissions", "--model"'))
        cfg = config.load(self.cfg_path)
        self.assertIn("--dangerously-skip-permissions", cfg.launch.command)
        self.assertNotIn("--dangerously-skip-permissions", writer._claude(cfg))

    def test_the_owners_own_claude_code_goes_before_one_a_service_would_find(self):
        for d in ("own", "other"):
            (self.root / d).mkdir()
            (self.root / d / "claude").write_text("#!/bin/sh\n")
            (self.root / d / "claude").chmod(0o755)
        self.cfg.launch.command[0] = "claude"
        with mock.patch.dict(os.environ, {"PATH": str(self.root / "other")}), mock.patch.object(
                writer, "_path", lambda: str(self.root / "own")):
            self.assertIn(str(self.root / "own" / "claude"), writer._claude(self.cfg))

    def test_faults_go_back_to_the_same_session(self):
        wrong = self.reply()
        wrong["done"] = []
        self.plan(replies=["Here it is: none.", wrong, self.reply()])
        self.brief("write")
        self.assertEqual(self.until("ready", "failed")["why"], None)
        _, first, second = self.heard()
        self.assertIn("the reply is not one JSON object", first)
        self.assertIn("landed but not told: composite#4", second)
        self.assertIn(f"entry {self.shelves} (done) is told nowhere", second)

    def test_a_brief_that_stays_wrong_is_told_as_failed_and_not_stored(self):
        self.plan(replies=[{**self.reply(), "done": []}])
        self.brief("write")
        job = self.until("ready", "failed")
        self.assertEqual((job["state"], job["brief"]), ("failed", None))
        self.assertIn("still had 2 faults after 3 corrections, so it was not stored. The first: landed but not told", job["why"])
        self.assertEqual((len(self.heard()), briefs.names(self.cfg)), (4, ["2026-01-02T0710"]))

    def test_claude_codes_own_reason_is_told(self):
        for plan, why in (({"error": "Not logged in · Please run /login"}, "Claude Code stopped and said: Not logged in · Please run "
                           "/login. Start `claude` in a terminal and log in, then ask again."),
                          ({"error": "You've hit your limit"}, "Claude Code stopped and said: You've hit your limit."),
                          ({"dies": "unknown option --restricted"}, "Claude Code stopped and said: unknown option --restricted."),
                          ({"tools": ["Bash"], "replies": ["x"]}, "Claude Code started with tools although it was told to have none")):
            with self.subTest(plan=plan):
                self.plan(**plan)
                self.brief("write")
                job = self.until("ready", "failed")
                self.assertEqual(job["state"], "failed")
                self.assertTrue(job["why"].startswith(why), job["why"])
        self.assertEqual(briefs.names(self.cfg), ["2026-01-02T0710"])

    def test_one_that_gives_no_sign_of_life_or_takes_too_long_is_stopped(self):
        self.plan(silent=True)
        with mock.patch.object(writer, "FIRST_S", 0.5):
            self.assertIn("Claude Code gave no sign of life", self.run_here()["why"])
        self.assertFalse(state.pid_alive(self.ran()["pid"], None))
        self.plan(replies=["x"], waits=True)
        self.assertEqual(self.run_here(limit=2)["why"], "The writer was not done after 15 minutes, and was stopped. Ask again.")
        self.assertFalse(state.pid_alive(self.ran()["pid"], None))

    def test_a_writer_that_dies_is_failed_takes_claude_code_with_it_and_another_can_be_asked_for(self):
        self.plan(replies=[self.reply()], waits=True)
        self.brief("write")
        self.until("writing")
        os.kill(state.read_json(self.cfg.writer_dir / "job.json")["pid"], signal.SIGKILL)
        job = self.until("failed")
        self.assertEqual(job["why"], "The writer was stopped before it was done. Ask again.")
        claude = self.ran()["pid"]
        for _ in range(100):
            if not state.pid_alive(claude, None):
                break
            time.sleep(0.02)
        self.assertFalse(state.pid_alive(claude, None))
        self.plan(replies=[self.reply()])
        self.assertTrue(self.brief("write")[1]["started"])
        self.assertEqual(self.until("ready", "failed")["why"], None)

    def test_one_stuck_past_its_time_is_not_believed_and_the_next_click_ends_it(self):
        self.plan(replies=[self.reply()], waits=True)
        self.brief("write")
        self.until("writing")
        path = self.cfg.writer_dir / "job.json"
        job = state.read_json(path)
        os.kill(job["pid"], signal.SIGSTOP)
        state.write_json(path, {**job, "deadline": time.time() - writer.LATE_S - 1})
        self.assertIn("not done after 15 minutes", self.brief("status")[1]["why"])
        self.plan(replies=[self.reply()])
        self.assertTrue(self.brief("write")[1]["started"])
        self.assertFalse(state.pid_alive(job["pid"], job["pid_started"]))
        self.assertEqual(self.until("ready", "failed")["why"], None)

    def test_a_run_whose_place_was_taken_stores_nothing(self):
        def taken(cfg, ident, deadline):
            state.write_json(self.cfg.writer_dir / "job.json", {**state.read_json(self.cfg.writer_dir / "job.json"), "id": "k"})
            return self.last
        with mock.patch.object(writer, "write", taken):
            self.assertEqual(self.run_here()["state"], "asked")
        self.assertEqual(briefs.names(self.cfg), ["2026-01-02T0710"])

    def test_two_in_one_minute_get_a_name_each(self):
        b = {**self.last, "headline": "Another."}
        with mock.patch.object(writer, "write", lambda *a: dict(b)):
            self.assertEqual(self.run_here()["brief"], "2026-01-02T0711")

    def test_a_fault_of_the_kit_itself_is_told_and_recorded(self):
        with mock.patch.object(writer, "gather", side_effect=KeyError("x")), self.assertRaises(KeyError):
            self.run_here()
        self.assertEqual(self.brief("status")[1]["why"], "The kit itself failed (KeyError: 'x').")
        self.assertIn("brief writer", self.errors.read_text())

    def test_what_landed_cannot_be_looked_up(self):
        self.git(self.repos["forge"], "remote", "set-url", "origin", str(self.root / "gone"))
        with mock.patch.object(writer.time, "sleep"):
            why = self.run_here()["why"]
        self.assertIn("What landed cannot be looked up (forge: ", why)

    def test_who_may_ask_and_what_it_needs(self):
        with mock.patch.object(state, "claude_pid", lambda start=None: (os.getpid(), "1")):
            code, out = self.brief("write")
            self.assertEqual((code, out["ok"]), (1, False))
            self.assertIn("this runs inside a Claude session", out["problems"][0])
            self.assertEqual(self.brief("status")[0], 0)
        self.cfg_path.write_text(self.cfg_path.read_text().replace(f"{self.fakes}/claude", "no-such-claude"))
        self.assertIn("no-such-claude is not found", self.brief("write")[1]["problems"][0])
        self.assertEqual(self.brief("status")[1]["state"], "none")

    def test_nothing_is_stored_yet(self):
        for folder in (self.cfg.briefs_dir, self.cfg.entries_dir, self.cfg.asks_dir):
            for p in folder.glob("*.json"):
                p.unlink()
        self.assertIn("nothing to write about yet", self.brief("write")[1]["problems"][0])


class RecordsTests(Shed):
    def test_what_the_writer_is_given(self):
        given = writer.gather(self.cfg)
        self.assertEqual(given["period"]["from"], briefs.when("2026-01-02T07:00").isoformat(timespec="seconds"))
        self.assertEqual([e["id"] for e in given["entries"]], [self.door, self.shelves, self.paint])  # not the read shelf
        self.assertEqual([(x["source"], x["title"], x["entries"]) for x in given["landings"]],
                         [("pr:composite#4", "Shelves on the left wall", [self.shelves]), ("pr:forge#7", "Hooks sorted", [])])
        q = given["questions"][0]
        self.assertEqual((q["ask"], q["state"], q["options"], "form" in q), (self.roof, "open", ROOF["options"], False))
        self.assertEqual([p["id"] for p in given["last_brief"]["open"]["problems"]], ["mice"])
        self.assertEqual([r["id"] for r in given["last_brief"]["road"]], ["shelves", "paint"])
        self.assertEqual(given["sessions"], [])

    def test_it_sees_a_landing_this_machine_had_not_fetched(self):
        other = self.root / "other"
        self.git(self.root, "clone", "-q", str(self.origin("forge")), str(other))
        self.repos["forge"], here = other, self.repos["forge"]
        self.merge("forge", 8, "2026-01-02T10:00:00", "A bell")
        self.repos["forge"] = here
        self.assertIn("pr:forge#8", [x["source"] for x in writer.gather(self.cfg)["landings"]])

    def test_the_last_brief_carries_only_what_no_entry_or_question_holds(self):
        promise = {"said": "x", "rows": [], "proof": "reported", "sources": ["file:x"]}
        b = {**self.last, "written_at": "2026-01-02T07:20",
             "decisions": [{"id": "a", "ask": self.roof}, {"id": "b", "ask": None}],
             "problems": [{"id": "c", "entry": self.door, "state": "in_progress"}, {"id": "d", "state": "handled"},
                          {"id": "e", "state": "not_started"}],
             "promises": [{"id": "f", "state": "not_done", **promise}, {"id": "g", "state": "kept", **promise},
                          {"id": "h", "state": "not_done", "entry": self.paint, **promise}]}
        self.store(b)
        self.assertEqual({k: [x["id"] for x in v] for k, v in writer.gather(self.cfg)["last_brief"]["open"].items()},
                         {"decisions": ["b"], "problems": ["e"], "promises": ["f"]})

    def test_a_question_stays_until_it_is_ruled_and_one_that_was_withdrawn_no_longer_needs_the_owner(self):
        leak = self.add("09:50", kind="problem", what="It leaks.", cost="Rust.", again="Yes.", state="needs_you", ask=self.roof,
                        sources=["report:x"])
        self.factory("answer", self.roof, "--option", "mend")
        q = writer.gather(self.cfg)["questions"][0]
        self.assertEqual((q["state"], q["answer"]), ("answered", "Mend it now"))
        self.factory("inbox", "--mark-seen")
        self.assertEqual(writer.gather(self.cfg)["questions"][0]["state"], "picked_up")
        self.assertEqual(self.factory("asks", "withdraw", self.roof, "--reason", "it was the gutter")[0], 0)
        given = writer.gather(self.cfg)
        self.assertEqual(given["questions"], [])
        e = next(e for e in given["entries"] if e["id"] == leak)
        self.assertEqual((e["state"], e["note_of_the_kit"]),
                         ("not_started", "it was to wait for the owner's answer, but its question was withdrawn: it was the gutter"))

    def test_a_ruled_question_is_given_only_while_a_problem_still_waits_for_it(self):
        self.factory("answer", self.roof, "--option", "mend")
        self.factory("inbox", "--mark-seen")
        self.assertEqual(self.factory("record", "--plan", "fin", "--ask", self.roof, "Mend it")[0], 0)
        self.assertEqual(writer.gather(self.cfg)["questions"], [])
        with mock.patch.object(entries, "_ask_faults", return_value=[]):
            self.add("09:50", kind="problem", what="It leaks.", cost="Rust.", again="Yes.", state="needs_you", ask=self.roof,
                     sources=["report:x"])
        self.assertEqual([(q["state"], q["ruling"]) for q in writer.gather(self.cfg)["questions"]], [("ruled", "Mend it")])

    def test_a_landing_between_the_merge_and_its_entries_is_given_as_it_will_be(self):
        wt = self.worktree("composite", "lamp")
        self.commit(wt, {"lamp": "x"})
        self.add_tmux("claude-tst-lamp", wt)
        records.save(self.cfg, records.Record(name="tst-lamp", plan="fin", repo="composite", worktree=str(wt), branch="lamp",
                                              brief="b", continuation=None, tmux="claude-tst-lamp", started=1.0, origin="launch"))
        lamp = entries.add(self.cfg, {"kind": "done", "title": "A lamp hangs", "detail": "At last.", "sources": ["landing:tst-lamp"]})["id"]
        entries.change(self.cfg, self.door, {"state": "handled", "again": "No."}, ["landing:tst-lamp"])
        given = writer.gather(self.cfg)
        self.assertNotIn(lamp, [e["id"] for e in given["entries"]])  # it has not landed
        self.merge("composite", 9, "2026-01-02T11:00:00", "A lamp")
        state.write_json(self.cfg.state_dir / "landings" / "tst-lamp.json", {"key": "k", "steps": {"merge": {}}, "data": {"pr": 9}})
        given = writer.gather(self.cfg)
        by_id = {e["id"]: e for e in given["entries"]}
        self.assertEqual((by_id[lamp]["sources"], by_id[self.door]["state"]), (["pr:composite#9"], "handled"))
        self.assertEqual(entries._find(self.cfg, lamp)["sources"], ["landing:tst-lamp"])  # the entry itself waits for `land`

    def test_the_sessions_that_run_are_given_and_control_is_not(self):
        (self.control / "status" / "tst-a.md").write_text("session: tst-a\ntask: the shelves\ndoing: sanding\n")
        self.add_tmux("claude-tst-a", self.root)
        self.add_tmux("claude-control-fin", self.root)
        self.assertEqual(writer.gather(self.cfg)["sessions"],
                         [{"session": "tst-a", "plan": "fin", "task": "the shelves", "doing": "sanding"}])


class HeldTests(Shed):
    def setUp(self):
        super().setUp()
        self.given = writer.gather(self.cfg)

    def faults(self, change=lambda b: None) -> list[str]:
        b = {"schema": "brief/1", "written_at": briefs.when("2026-12-01T00:00").isoformat(), "written_by": "x", "covers": self.given["period"],
             **copy.deepcopy(self.reply())}
        settled = b.pop("settled")
        b["_settled"] = settled
        change(b)
        return writer.held(b, self.given, b.pop("_settled"))

    def test_a_right_brief_has_no_fault(self):
        self.assertEqual(self.faults(), [])

    def test_each_thing_left_out_changed_or_made_up_is_named(self):
        beyond = {"what": "The floor is green too", "detail": "A little."}
        cases = {
            "entry .*door.* is told nowhere": lambda b: b["problems"].pop(0),
            "question .* is asked by no decision": lambda b: b["decisions"].clear(),
            "problem mice of the last brief is still open and is not told": lambda b: b["problems"].pop(1),
            "problem door: state is 'handled', but its entry .* has 'in_progress'": lambda b: b["problems"][0].update(state="handled"),
            "promise paint: proof is 'compared'": lambda b: b["promises"][0].update(proof="compared"),
            "promise paint: the row 'The bench' has other values": lambda b: b["promises"][0]["rows"][0].update(now="1,200 g of blue"),
            "promise paint: beyond: its entry has none": lambda b: b["promises"][0].update(beyond=beyond),
            "promise paint: says that nothing else moved, and its entry does not": lambda b: b["promises"][0].update(nothing_else=True),
            "done cat: names no entry, so it is in no record": lambda b: b["done"].append({"id": "cat", "title": "A cat", "detail": "Tabby.", "sources": ["file:x"]}),
            "problem cat: names no entry": lambda b: b["problems"].append({**b["problems"][1], "id": "cat"}),
            "done shelves: entry nope is not among the records given": lambda b: b["done"][0].update(entry=[self.shelves, "nope"]),
            "decision paint: names no question of the records": lambda b: b["decisions"].append({"id": "paint", "ask": None}),
            "decision roof: letter: does not offer option wait": lambda b: b["decisions"][0].update(letter="{mend|Mend it}."),
            "road roof: that step is in no record": lambda b: b["road"].append({"id": "roof", "what": "Roof", "state": "later"}),
            "working_now: no session tst-z runs": lambda b: b["working_now"].append({"session": "tst-z", "what": "Sleeps"}),
            "headline: the number 41 is in no record": lambda b: b.update(headline="All 41 shelves are up."),
            "headline says 'last night'": lambda b: b.update(headline="It rained last night."),
        }
        for fault, change in cases.items():
            with self.subTest(fault=fault):
                found = self.faults(change)
                self.assertEqual(len(found), 1, found)
                self.assertRegex(found[0], fault)

    def test_a_number_may_be_written_another_way(self):
        self.assertEqual(self.faults(lambda b: b.update(headline="1200 g of paint, by 2 January.")), [])

    def test_what_else_moved_is_told_with_the_owners_word_as_the_entry_has_it(self):
        beyond = {"what": "The floor is green too", "detail": "A little.", "word": "Leave it."}
        entries.change(self.cfg, self.paint, {"state": "more_moved", "beyond": beyond}, [])
        self.given = writer.gather(self.cfg)
        kept = lambda **b: lambda x: x["promises"][0].update(state="more_moved", **b)
        self.assertEqual(self.faults(kept(beyond={**beyond, "detail": "Only a little."})), [])
        self.assertEqual(self.faults(kept(beyond={**beyond, "word": "You said: leave it."})), [])
        self.assertEqual(self.faults(kept()), ["promise paint: beyond: its entry says that something else moved"])
        self.assertEqual(self.faults(kept(beyond={**beyond, "word": None, "because": "It dries."})),
                         ["promise paint: beyond: its entry has a word: 'Leave it.'",
                          "promise paint: beyond: it has a because that its entry has not"])

    def test_an_open_matter_of_the_last_brief_may_be_settled_by_a_record_and_by_nothing_else(self):
        def settled(by):
            return lambda b: (b["problems"].pop(1), b.update(_settled={"mice": by}))
        self.assertEqual(self.faults(settled(self.shelves)), [])
        self.assertEqual(self.faults(settled("pr:forge#7")), [])
        self.assertEqual(len(self.faults(settled("the cat"))), 1)

    def test_a_reply_with_parts_of_the_wrong_kind_is_judged_without_an_error(self):
        def odd(b):
            b["decisions"][0].update(options="none", ask=["x"])
            b["promises"][0].update(rows="none", beyond="none")
            b["done"][0].update(sources=[{}], entry=[{}])
            b["working_now"].append({})
        self.assertGreater(len(self.faults(odd)), 3)


class InstructionTests(unittest.TestCase):
    TEXT = writer.INSTRUCTION.read_text()

    def test_it_names_every_part_and_field_the_kit_asks_for(self):
        for word in (*writer.SAYS, "settled", "entry", "ask", "sources", "period", *briefs.TELLS,
                     "needs_you", "nothing_else", "beyond", "no_work", "{id|words}"):
            with self.subTest(word=word):
                self.assertIn(word, self.TEXT)

    def test_it_holds_nothing_of_one_project(self):
        for word in ("fabulexa", "composite", "forge", "loom", "cascade", "dataset", "learner"):
            self.assertNotIn(word, self.TEXT.lower())


class ReadTests(Shed):
    def b(self, name: str, start: str, end: str) -> str:
        return self.store({**self.last, "written_at": f"2026-01-02T{name}", "covers": {"from": f"2026-01-02T{start}", "to": f"2026-01-02T{end}"}})

    def left(self) -> list[str]:
        _, out = self.entry("list", "--unread")
        return sorted(e["id"] for e in out["entries"])

    def test_reading_clears_what_the_brief_covered_and_what_is_open_stays(self):
        self.assertEqual(self.left(), sorted([self.shelves, self.paint, self.door]))
        name = self.b("09:10", "07:00", "09:00")
        self.assertEqual(self.left(), sorted([self.shelves, self.paint, self.door]))  # stored is not read
        code, out = self.brief("read", name)
        self.assertEqual((code, out["name"]), (0, name))
        self.assertEqual(self.left(), sorted([self.paint, self.door]))  # the paint came after what it covered
        self.assertEqual(self.brief("list")[1][0]["read_at"], out["read_at"])
        self.assertEqual(self.brief("read", name)[1], out)  # a second click changes nothing
        with self.clock("09:50"):
            entries.change(self.cfg, self.door, {"state": "handled"}, [])
        self.assertIn(self.door, self.left())  # handled since: the next brief tells it once
        self.brief("read", self.b("10:10", "09:00", "10:00"))
        self.assertEqual(self.left(), [])
        self.assertEqual(len(entries.load_all(self.cfg)), 4)

    def test_it_can_be_taken_back(self):
        name = self.b("09:10", "07:00", "09:00")
        self.brief("read", name)
        self.assertEqual(self.brief("read", name, "--undo"), (0, {"ok": True, "name": name, "read_at": None}))
        self.assertIn(self.shelves, self.left())
        self.assertEqual([c["read"] for c in state.read_json(self.cfg.reads_dir / f"{name}.json")["clicks"]], [True, False])

    def test_a_brief_left_unread_is_told_again(self):
        self.b("08:40", "07:00", "08:30")
        later = self.b("09:50", "08:30", "09:45")
        self.brief("read", later)
        self.assertIn(self.shelves, self.left())
        both = self.b("09:55", "07:00", "09:50")
        self.brief("read", both)
        self.assertEqual(self.left(), [self.door])

    def test_before_any_brief_everything_is_unread(self):
        for p in self.cfg.briefs_dir.glob("*.json"):
            p.unlink()
        _, out = self.entry("list", "--unread")
        self.assertEqual((out["since"], len(out["entries"])), (None, 4))
        self.assertEqual(writer._from(self.cfg), briefs.when("2026-01-02T06:30"))

    def test_only_the_owner_says_it(self):
        with mock.patch.object(state, "claude_pid", lambda start=None: (os.getpid(), "1")):
            code, out = self.brief("read", "2026-01-02T0710", "--undo")
        self.assertEqual((code, out["ok"]), (1, False))
        self.assertIsNotNone(briefs.read_at(self.cfg, "2026-01-02T0710"))
        self.assertIn("no brief 2020-01-01T0000", self.brief("read", "2020-01-01T0000")[1]["problems"][0])


class EntryNameTests(Shed):
    def test_every_part_may_name_its_entries_and_each_must_be_of_its_kind(self):
        b = {**self.last, "written_at": "2026-01-02T10:00", "covers": {"from": "2026-01-02T07:00", "to": "2026-01-02T09:50"},
             **{k: v for k, v in self.reply().items() if k != "settled"}}
        self.assertEqual(briefs.check(self.cfg, b), ([], 2))
        b["done"][0]["entry"] = [self.shelves, self.old]
        self.assertEqual(briefs.check(self.cfg, b)[0], [])
        b["done"][0]["entry"] = [self.shelves, self.door]
        b["problems"][0]["entry"] = "no-such"
        b["promises"][0]["entry"] = [self.paint]
        self.assertEqual(briefs.check(self.cfg, b)[0], [
            "problem door: no problem has the entry 'no-such'", f"done shelves: no done has the entry {self.door!r}",
            "promise paint: entry is not one entry's id"])
        b["missing"] = "nothing"
        self.assertEqual(briefs.check(self.cfg, b)[0], ["missing is not a list of sentences"])
        b["missing"] = ["PR 12 has no entry"]
        self.assertIn("missing: uses 'PR 12'", briefs.faults(self.cfg, b))
