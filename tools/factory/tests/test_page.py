"""The status page per plan (design control-scripts §3, slice 3): the snapshot's section for each controlled plan,
answers posted for one plan reaching only that plan's control, and the page rendered from a served snapshot.

Fixtures: two controlled plans (fin, oth) and one plain plan; a running session, a structured or status-line ask
and an answer for each controlled plan; control of fin with a watcher; a session of no plan."""

from __future__ import annotations

import datetime
import json
import os
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from factory import state, timing
from factory.server import make_handler
from factory.tests._kit import PLAN, VaultKit
from factory.tests._support import watcher_of

PLAIN = """\
---
type: plan
status: active
updated: 2026-12-18
---
# A plain plan

## 1. First part
- [x] one
- [ ] two
"""

HARNESS = r"""
// The page's own script, run against the served snapshot with just enough of a DOM: every element the script
// looks up by id exists, and what it writes into innerHTML/textContent is what the test reads back.
const fs = require("fs");
const [script, snapPath, outPath] = process.argv.slice(2);
const snap = JSON.parse(fs.readFileSync(snapPath, "utf8"));
const els = {};
const el = id => els[id] || (els[id] = {id, innerHTML: "", textContent: "", hidden: false, className: "",
  value: "", style: {}, addEventListener() {}, focus() { focused.push(id); }});
const listeners = {click: [], input: [], change: []}, posted = [], focused = [];
let reply = null, tick = null;  // what a posted answer gets; the page's own redraw
globalThis.document = {getElementById: el, querySelector: () => null, querySelectorAll: () => [], activeElement: null, title: "",
                       addEventListener(kind, fn) { listeners[kind].push(fn); }};
globalThis.scrollBy = () => 0;
globalThis.fetch = async (url, init) => {
  if (!init) return {ok: true, json: async () => structuredClone(snap)};
  posted.push(JSON.parse(init.body));
  return reply();
};
globalThis.setInterval = fn => { tick = fn; return 0; };
// What the owner does in the card of question `id`; each gives back what then stands by the send button.
const cards = {};
const cardFor = id => cards[id] || (cards[id] = {dataset: {id}, bar: {innerHTML: "", offsetHeight: 0, scrollIntoView() {}},
  closest: () => null, querySelector() { return this.bar; }});
const act = async (kind, id, target) => {
  const card = cardFor(id);
  for (const fn of listeners[kind]) await fn({target: {dataset: {}, classList: {contains: () => false}, getBoundingClientRect: () => ({top: 0}),
    closest: q => q === ".ask" ? card : {style: {}, scrollIntoView() {}}, ...target}});
  return card.bar.innerHTML;
};
const choose = async (id, value) => {  // a click on the chosen one changes nothing, so there is no change event
  if (cardFor(id).chosen !== value) await act("change", id, {type: "radio", value});
  cardFor(id).chosen = value;
  return act("click", id, {type: "radio", value, dataset: {part: `opt:${value}`}});
};
const write = (id, value) => act("input", id, {tagName: "TEXTAREA", value});
const press = (id, part) => act("click", id, {dataset: {part}});
const saved = (answer, at) => () => ({ok: true, json: async () => ({answer, at})});
const refused = error => () => ({ok: false, status: 409, json: async () => ({error})});
const asks = () => els["plan-fin-asks"].innerHTML;
new Function(fs.readFileSync(script, "utf8"))();
setTimeout(async () => {
  const out = {};
  /*AFTER*/
  for (const [id, e] of Object.entries(els)) out[id] = {html: e.innerHTML, text: e.textContent, hidden: e.hidden,
                                                        cls: e.className};
  out.title = document.title;
  fs.writeFileSync(outPath, JSON.stringify(out));
}, 50);
"""


class PageTests(VaultKit):
    def setUp(self):
        super().setUp()
        r = self.root
        # plan fin (the Kit's): a running worker with a report and a structured ask, a closed one, control, a watcher
        self.wt = self.worktree("composite", "sprint1")
        self.add_tmux("claude-tst-a", self.wt, env={"FACTORY_ROLE": "worker", "FACTORY_PLAN": "fin"})
        (self.control / "status" / "tst-a.md").write_text(
            "session: tst-a\nphase: 2 (build)\ndoing: the parser\nwaiting on: tests (kit)\nask: none\n")
        self.write_report(self.wt, "Phase 1 done.\nControl session: HANDOFF READY abc1234\nmore lines")
        (self.control / "status" / "tst-old.md").write_text("session: tst-old\nphase: done (accepted)\n")
        me = {"pid": os.getpid(), "pid_started": state._stat(os.getpid())[20]}
        state.write_json(self.cfg.beats_dir / "control-fin.json",
                         {**me, "role": "control", "plan": "fin", "state": "idle", "at": 1.0})
        state.write_json(self.cfg.watchers_dir / "w.json", watcher_of((me["pid"], me["pid_started"]), "fin"))
        with (self.control / "DECISIONS.md").open("a") as f:
            for n in range(25):
                f.write(f"- 2026-12-19 10:{n:02d} fin ruling {n}\n")
        self.assertEqual(self.factory("ask", "--session", "tst-a", "--question", "Merge now?", "--option", "yes",
                                      "--option", "no")[0], 0)
        # plan oth: its own folder, a running worker whose status carries an ask, no watcher
        self.other = r / "control-o"
        for d in ("status", "briefs", "allowed"):
            (self.other / d).mkdir(parents=True)
        (self.other / "STATE.md").write_text("# State\n")
        (self.other / "DECISIONS.md").write_text("- 2026-12-18 09:00 oth ruling\n")
        (r / "plans" / "o.md").write_text(
            PLAN.format(control=self.other, handoffs=self.handoffs).replace("short-name: fin", "short-name: oth")
            .replace("# A plan", "# The other plan").replace("Building.", "Waiting on **forge**.")
            .replace("| doing |", "| done |"))
        wt_f = self.worktree("forge", "forge-work")
        self.add_tmux("claude-tst-f", wt_f, env={"FACTORY_ROLE": "worker", "FACTORY_PLAN": "oth"})
        (self.other / "status" / "tst-f.md").write_text("session: tst-f\nphase: 1\nask: left or right?\n")
        # the vault's questions: fin coordinates composite and starter, oth forge
        self.name_repos(self.note, "composite", "starter")
        self.name_repos(r / "plans" / "o.md", "forge")
        self.question("why-flat", "composite", created="2026-12-01")
        self.question("was-it-meant", "starter", created="2026-12-15")
        self.question("already-answered", "composite", status="answered")
        self.question("forge-shape", "forge")
        self.question("tales-only", "tales")
        # a plain plan, and a session of no plan (the configured status folder, the owner's tmux session)
        (r / "plans" / "plain.md").write_text(PLAIN)
        self.add_tmux("claude-tst-p", r, env={})
        (r / "status" / "tst-p.md").write_text("session: tst-p\nphase: solo\nask: shared question?\n")
        # a timing series that drifts: the page shows it fleet-wide
        timing.append(self.cfg.timing_log, [
            {"kind": "run", "repo": "composite", "series": "make test", "start": n, "wall_s": w, "exit": 0}
            for n, w in enumerate((100, 100, 100, 200))] + [
            {"kind": "run", "repo": "composite", "series": "tiny", "start": n, "wall_s": w, "exit": 0}
            for n, w in enumerate((1.0, 1.0, 1.0, 1.9))])  # +90%, but under the 2 s floor: noise

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.cfg))
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def get(self, path: str):
        with urllib.request.urlopen(self.base + path, timeout=20) as r:
            body = r.read()
        return json.loads(body) if path.startswith("/api/") else body.decode()

    def post(self, body: dict) -> int:
        req = urllib.request.Request(self.base + "/api/answer", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    def plans(self, snap: dict) -> dict:
        return {p["short_name"]: p for p in snap["controlled"]}

    def test_the_snapshot_has_a_section_per_controlled_plan(self):
        snap = self.get("/api/state")
        by = self.plans(snap)
        self.assertEqual(sorted(by), ["fin", "oth"], "the plain plan has no section")
        fin, oth = by["fin"], by["oth"]
        self.assertEqual((fin["title"], fin["status_text"], fin["counts"]), ("A plan", "Building.", {"doing": 1, "todo": 2}))
        self.assertEqual((fin["doing"], fin["ready"]), (["A1"], ["B1"]))
        self.assertEqual((oth["doing"], oth["ready"], oth["fraction"]), ([], ["A2", "B1"], 1 / 3),
                         "ready by depends-on: A2 once A1 is done")
        self.assertEqual([v["name"] for v in fin["sessions"]], ["tst-a"])
        a = fin["sessions"][0]
        self.assertEqual((a["status"]["phase"], a["status"]["waiting on"], a["branch"], a["where"]),
                         ("2 (build)", "tests (kit)", "sprint1", "tmux running"))
        self.assertEqual(a["report"]["first"], "Control session: HANDOFF READY abc1234")
        self.assertEqual([f["name"] for f in fin["finished"]], ["tst-old"], "a closed session, under the plan")
        self.assertEqual(fin["control"]["liveness"], "idle")
        self.assertEqual([w["pid"] for w in fin["watchers"]], [os.getpid()])
        self.assertEqual((oth["control"], oth["watchers"]), (None, []))
        self.assertEqual([v["name"] for v in oth["sessions"]], ["tst-f"])
        self.assertEqual([q["question"] for q in fin["asks"]], ["Merge now?"])
        self.assertEqual([q["question"] for q in oth["asks"]], ["left or right?"])
        self.assertEqual(len(fin["decisions"]), 20, "the last 20 lines")
        self.assertEqual((fin["decisions"][0]["text"], fin["decisions"][-1]["text"]), ("fin ruling 24", "fin ruling 5"))
        self.assertEqual([d["text"] for d in oth["decisions"]], ["oth ruling"])
        age = (datetime.date.today() - datetime.date(2026, 12, 1)).days
        self.assertEqual(fin["questions"][0], {"slug": "why-flat", "title": "Question why-flat?", "repo": "composite",
                                               "created": "2026-12-01", "age_days": age})
        self.assertEqual([q["slug"] for q in fin["questions"]], ["why-flat", "was-it-meant"],
                         "open ones of the plan's repos, oldest first; not the answered one, nor tales' or forge's")
        self.assertEqual([q["slug"] for q in oth["questions"]], ["forge-shape"])
        # the fleet-wide parts stay shared: every session and ask, every active plan, the timing drift
        self.assertEqual(next(s for s in snap["sessions"] if s["name"] == "tst-p")["plan"], None)
        self.assertIn("shared question?", [q["question"] for q in snap["asks"] if q["plan"] is None])
        self.assertEqual(sorted(p["slug"] for p in snap["plans"]), ["o", "plain", "the-plan"])
        self.assertNotIn("status_text", snap["plans"][0], "a controlled plan's stands in its section")
        self.assertEqual([(r["series"], round(r["wall_change_pct"])) for r in snap["timings"]["drift"]],
                         [("make test", 100)])

    def test_a_plan_edited_while_the_page_runs_shows_at_the_next_request(self):
        self.assertEqual(self.plans(self.get("/api/state"))["fin"]["doing"], ["A1"])
        self.note.write_text(self.note.read_text().replace("Building.", "Landing.").replace("| doing |", "| done |"))
        fin = self.plans(self.get("/api/state"))["fin"]
        self.assertEqual((fin["status_text"], fin["doing"], fin["ready"]), ("Landing.", [], ["A2", "B1"]))
        self.question("asked-just-now", "forge", created="2026-12-02")
        self.assertIn("asked-just-now", [q["slug"] for q in self.plans(self.get("/api/state"))["oth"]["questions"]])

    def test_a_command_reads_each_note_once_and_the_page_once_a_request(self):
        read, read_text = [], Path.read_text

        def counted(path, *args, **kw):
            if path.parent in (self.root / "plans", self.vault / "questions"):
                read.append(path.name)
            return read_text(path, *args, **kw)
        plan_notes, questions = {"the-plan.md", "o.md", "plain.md"}, {p.name for p in (self.vault / "questions").iterdir()}
        with mock.patch.object(Path, "read_text", counted):
            for cmd, notes in ((["status", "--json"], plan_notes | questions), (["status", "--plan", "fin"], plan_notes | questions),
                               (["listening", "--json"], plan_notes), (["check"], plan_notes),
                               (["orient", "--plan", "fin"], plan_notes | questions),
                               (["wake", "--plan", "fin", "--dry-run"], plan_notes | questions)):
                with self.subTest(cmd):
                    read.clear()
                    self.factory(*cmd)
                    self.assertEqual(sorted(read), sorted(notes))
            for _ in range(2):
                read.clear()
                self.get("/api/state")
                self.assertEqual(sorted(read), sorted(plan_notes | questions), "and again at the next request")

    def test_the_page_writes_nothing(self):
        running = timing.running_dir(self.cfg.timing_log)
        running.mkdir(parents=True, exist_ok=True)
        orphan = running / "x.json"
        orphan.write_text(json.dumps({"kind": "run", "series": "s", "pid": 2 ** 22 + 7, "start": 1}))
        before = self.snapshot_files()
        self.get("/api/state")
        self.assertEqual(self.snapshot_files(), before, "an orphan run is left for the gate or `timings` to fold")

    def test_an_answer_for_one_plan_reaches_that_plans_inbox_only(self):
        by = self.plans(self.get("/api/state"))
        self.assertEqual(self.post({"id": by["fin"]["asks"][0]["id"], "answer": "yes"}), 200)
        self.assertEqual(self.post({"id": by["oth"]["asks"][0]["id"], "answer": "left"}), 200)
        self.assertEqual([(a["session"], a["answer"]) for a in state.inbox(self.cfg, plan="fin")], [("tst-a", "yes")])
        self.assertEqual([(a["session"], a["answer"]) for a in state.inbox(self.cfg, plan="oth")], [("tst-f", "left")])
        code, out = self.factory("inbox", "--plan", "oth")
        self.assertEqual(code, 0)
        self.assertIn("left", out)
        self.assertNotIn("yes", out)
        by = self.plans(self.get("/api/state"))
        self.assertTrue(by["fin"]["asks"][0]["answered"] and by["oth"]["asks"][0]["answered"],
                        "the page shows each answered, waiting for control")

    def render(self, after: str = "") -> dict:
        """The page's elements after its script ran on the served snapshot, then `after` (JavaScript that may use
        what HARNESS defines, and writes what the test reads into `out`)."""
        node = shutil.which("node") or shutil.which("nodejs")
        if node is None:
            self.skipTest("no node to run the page's script")
        page = self.get("/")
        script = self.root / "page.js"
        script.write_text(page.split("<script>", 1)[1].split("</script>", 1)[0])
        harness, snap_path, out_path = self.root / "harness.js", self.root / "snap.json", self.root / "out.json"
        harness.write_text(HARNESS.replace("/*AFTER*/", after))
        snap_path.write_text(json.dumps(self.get("/api/state")))
        r = subprocess.run([node, str(harness), str(script), str(snap_path), str(out_path)],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(out_path.read_text())

    def test_the_page_renders_every_section_from_the_served_snapshot(self):
        el = self.render()
        html = lambda i: el[i]["html"]
        for p in ("fin", "oth"):
            self.assertIn(f'id="plan-{p}-box"', html("controlled"), f"plan {p} gets a section")
        self.assertIn("A plan", html("plan-fin-head"))
        self.assertIn("watching (pid", html("plan-fin-head"))
        self.assertEqual({n: p["unwatched"] for n, p in self.plans(self.get("/api/state")).items()},
                         {"fin": [], "oth": ["tst-f"]})
        self.assertIn("no watcher while tst-f runs", html("plan-oth-head"))
        self.assertIn('warn">not listening: no control session of oth was ever seen', html("plan-oth-head"))
        self.assertIn("33% (1/3 items done)", html("plan-oth-head"))
        self.assertEqual(html("plan-oth-status"), "Waiting on <b>forge</b>.")
        self.assertIn('<span class="lab">doing</span> <b>A1</b> Sprint one (tst-a; branch <code>sprint1</code>)',
                      html("plan-fin-items"))
        self.assertIn('<span class="lab">ready</span> <b>A2</b>', html("plan-oth-items"))
        self.assertIn("Merge now?", html("plan-fin-asks"))
        self.assertIn("<textarea", html("plan-fin-asks"))
        self.assertIn("Choosing does not send yet", html("plan-fin-asks"))
        self.assertNotIn('data-part="send"', html("plan-fin-asks"), "nothing chosen or written: nothing to send")
        self.assertIn("left or right?", html("plan-oth-asks"))
        self.assertNotIn("left or right?", html("plan-fin-asks"))
        self.assertIn("tst-a", html("plan-fin-sess"))
        self.assertIn("Control session: HANDOFF READY abc1234", html("plan-fin-sess"))
        self.assertIn("waiting on: <b>tests (kit)</b>", html("plan-fin-sess"))
        self.assertIn("Recently finished (1)", html("plan-fin-sess"))
        self.assertIn("Question why-flat? <code>why-flat</code>", html("plan-fin-questions"))
        self.assertIn("Question was-it-meant?", html("plan-fin-questions"))
        self.assertNotIn("already-answered", html("plan-fin-questions"), "an answered question is not listed")
        self.assertNotIn("forge-shape", html("plan-fin-questions"), "nor another plan's repo's")
        self.assertEqual(el["plan-fin-nq"]["text"], 2)
        self.assertIn("forge-shape", html("plan-oth-questions"))
        self.assertIn("fin ruling 24", html("plan-fin-dec"))
        self.assertNotIn("fin ruling 4<", html("plan-fin-dec"), "only the last 20")
        self.assertIn("oth ruling", html("plan-oth-dec"))
        # shared: sessions and asks of no controlled plan, the other plans, the timing drift, the machine
        self.assertIn("tst-p", html("sessions"))
        self.assertNotIn("tst-a", html("sessions"))
        self.assertIn("shared question?", html("asks"))
        self.assertNotIn("Merge now?", html("asks"))
        self.assertEqual(el["h-plans"]["text"], "Other plans")
        self.assertIn("A plain plan", html("plans"))
        self.assertNotIn("The other plan", html("plans"))
        self.assertIn("make test", html("timings"))
        self.assertEqual(el["machine"]["text"], "full use")
        self.assertTrue(el["night-sec"]["hidden"], "no [nightly] section: the card stays hidden")

    FULL = {"weight": "large", "question": "Paint the shed?", "why_now": "Frost is due.",
            "options": [{"id": "paint", "label": "Paint it", "result": "Two days of work."},
                        {"id": "wait", "label": "Wait", "result": "A wet winter."}],
            "recommended": "paint", "because": "Bare wood rots.", "recommended_by": "the neighbour",
            "evidence": ["Two boards went last year."], "touches": "The fence.", "try": "nothing", "decides": 3, "whole_list": "file:~/boards.md", "waiting_costs": "Too late after the frost.",
            "discuss": "control-fin", "sources": ["file:~/shed.md"]}
    SMALL = {"weight": "small", "question": "Bin the brushes?", "decides": 1, "try": "nothing", "recommended": "yes", "say": "Yes, today.",
             "because": "Nobody uses them.", "sources": ["file:~/shed.md"]}

    def ask(self, q: dict) -> str:
        path = self.root / "q.json"
        path.write_text(json.dumps(q))
        code, out = self.factory("ask", "--plan", "fin", "--session", "control-fin", "--file", str(path))
        self.assertEqual(code, 0, out)
        return out.strip()

    def test_a_full_question_shows_its_reasons_and_its_options(self):
        i = self.ask(self.FULL)
        self.ask(self.SMALL)
        html = self.render()["plan-fin-asks"]["html"]
        for words in ("Paint the shed?", "Why now: Frost is due.", "Paint it (recommended)<small>Two days of work.</small>",
                      'value="wait"', "Why (recommended by the neighbour): Bare wood rots.",
                      "Evidence: Two boards went last year.", "If you wait: Too late after the frost.", "Settles: 3 things at once; the whole list: file:~/boards.md",
                      "Also touches: The fence.",
                      "Discuss with: control-fin", 'value="yes"', "Yes, today. (recommended)"):
            self.assertIn(words, html)
        self.assertIn('value="1"', html, "the short form's options are choices too")
        self.assertEqual(self.post({"id": i, "option": "paint", "answer": "in green"}), 200)
        html = self.render()["plan-fin-asks"]["html"]
        self.assertIn("Answer: Paint it. in green", html)
        self.assertIn("(the status page)", html)

    def test_where_it_is_and_how_to_try_it_stands_above_the_choices(self):
        shed = self.root / "a & 'c'"
        shed.mkdir()
        run = f'cd "{shed}" && ls | wc -l'
        i = self.ask({**self.FULL, "try": {"where": str(shed), "steps": [
            {"do": "Count <i>all</i> boards.", "run": run, "see": "A number & no more."},
            {"do": "Open the photo.", "where": "https://shed.example/?a=1&b=\"2\""}, {"do": "Look up.", "where": str(shed)}, {"do": "Think."}]}})
        el = self.render(f"""
          const id = "{i}", box = {{}}, press2 = async n => {{ const b = {{dataset: {{part: `copy:${{n}}`}}, previousElementSibling: box,
              classList: {{contains: () => false}}, closest: () => cardFor(id)}};
            for (const fn of listeners.click) await fn({{target: b}}); return b.textContent; }};
          const copied = out.copied = [];
          Object.defineProperty(globalThis, "navigator", {{value: {{clipboard: {{writeText: async t => {{ copied.push(t); }}}}}}, configurable: true}});
          out.button = await press2(1); out.told = el("said").textContent;
          await press2(0); await press2(3);
          globalThis.navigator.clipboard = undefined;
          globalThis.getSelection = () => ({{selectAllChildren(e) {{ out.marked = e === box; }}}});
          out.refused = await press2(1); out.toldRefused = el("said").textContent;
          out.posted = posted.length; out.shown = asks();
          for (const p of [snap, ...snap.controlled]) for (const a of p.asks) if (a.id === id) a.try.where = "javascript:alert(1)";
          await tick(); out.script = asks();
        """)
        html = el["shown"].split("Paint the shed?", 1)[1]
        esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;").replace("'", "&#39;")
        order = ["Why now: Frost is due.", "Where it is</b>", f"<code>{esc(str(shed))}</code>", "How to try it</b>", "Count &lt;i&gt;all&lt;/i&gt; boards.",
                 f"<code>{esc(run)}</code>", "Then: A number &amp; no more.", "Open the photo.", 'href="https://shed.example/?a=1&amp;b=&quot;2&quot;"',
                 "paste it into any terminal", "this page cannot open it", "Choosing does not send yet", 'type="radio"']
        at = [html.find(x) for x in order]
        self.assertEqual((at, -1 in at), (sorted(at), False))
        self.assertIn('target="_blank" rel="noopener noreferrer"', html)
        self.assertEqual((html.count("<a "), html.count(">Copy</button>")), (1, 3), "a path and a command are text with a button")
        for name in ("Copy the place", "Copy the command of step 1", "Copy the place of step 3"):
            self.assertIn(f'aria-label="{name}"', html)
        self.assertEqual((el["copied"], el["button"], el["told"]), ([run, str(shed), str(shed)], "Copied", f"Copied: {run}"))
        self.assertEqual((el["refused"], el["marked"], el["toldRefused"]),
                         ("Ctrl+C", True, "Not copied: the text is marked, press Control and C."))
        self.assertEqual(el["posted"], 0)
        self.assertNotIn('href="javascript', el["script"])
        self.assertIn("<code>javascript:alert(1)</code>", el["script"])

    def test_a_question_with_nothing_to_try_shows_no_empty_box(self):
        self.ask(self.FULL)
        html = self.render()["plan-fin-asks"]["html"]
        self.assertIn("Paint the shed?", html)
        self.assertNotIn('class="try"', html)

    def test_a_posted_option_is_stamped_as_the_status_pages(self):
        i = self.ask(self.FULL)
        self.assertEqual(self.post({"id": i, "option": "burn"}), 409, "no such option")
        self.assertEqual(self.post({"id": i, "answer": " "}), 400)
        self.assertEqual(self.post({"id": i, "answer": "half \ud83d"}), 409, "it could not be printed")
        self.assertEqual(self.post({"id": "nope", "answer": "x"}), 404)
        self.assertEqual(self.post({"id": i, "option": "wait"}), 200)
        a = next(a for a in state.inbox(self.cfg, plan="fin") if a["id"] == i)
        self.assertEqual((a["option"], a["answer"], a["from"], a["by"]), ("wait", "Wait", "status-page", None))
        state.inbox(self.cfg, mark_seen=True)
        self.assertEqual(self.post({"id": i, "option": "paint"}), 409, "control has read the first answer")

    def test_the_button_by_the_choice_says_what_it_sends(self):
        i = self.ask({**self.FULL, "options": [{"id": "paint", "label": "Paint <b>it</b>", "result": "Two days of work."},
                                               self.FULL["options"][1]]})
        el = self.render(f"""
          const id = "{i}";
          out.chosen = await choose(id, "paint"); out.told = el("said").textContent;
          out.again = await choose(id, "paint");
          out.moved = await choose(id, "wait");
          out.both = await write(id, "in green");
          for (const p of [snap, ...snap.controlled]) for (const a of p.asks) if (a.id === id) a.why_now = "Rain is due.";
          await tick(); out.tick = asks();
          await press(id, "clear"); cardFor(id).chosen = null; out.cleared = asks();
          out.blank = await write(id, " "); await press(id, "send"); out.posted = posted.length;
          await choose(id, "wait"); await write(id, "in green");
          let arrive; reply = () => new Promise(r => arrive = () => r(saved("Wait. in green", 5)()));
          const sending = press(id, "send"); await press(id, "send"); out.sending = asks(); arrive(); await sending;
          out.bodies = posted;
        """)
        self.assertIn(">Send: Paint &lt;b&gt;it&lt;/b&gt;</button>", el["chosen"])
        self.assertIn("Not sent yet. Your choice goes to control of fin.", el["chosen"])
        self.assertEqual(el["told"], "Chosen: Paint <b>it</b>. Not sent yet.")
        self.assertEqual(el["again"], el["chosen"], "a second click takes nothing back")
        self.assertIn(">Send: Wait</button>", el["moved"])
        self.assertIn(">Send: Wait + your words</button>", el["both"])
        self.assertIn("Your choice and your words both go", el["both"])
        for words in ("Rain is due.", 'data-part="opt:wait" checked', "in green</textarea>", ">Send: Wait + your words</button>"):
            self.assertIn(words, el["tick"], "the redraw keeps it")
        self.assertNotIn(" checked", el["cleared"])
        self.assertIn(">Send your words</button>", el["cleared"])
        self.assertIn("Only your words go, with nothing chosen, to control of fin.", el["cleared"])
        self.assertEqual((el["blank"], el["posted"]), ("", 0), "nothing chosen, only a blank: nothing to send")
        self.assertIn('aria-disabled="true">Sending: Wait + your words…', el["sending"])
        self.assertEqual(el["bodies"], [{"id": i, "option": "wait", "answer": "in green"}], "pressed twice, sent once")

    def test_what_was_saved_is_said_until_the_question_shows_it(self):
        i = self.ask(self.FULL)
        self.assertEqual(self.post({"id": i, "option": "wait"}), 200)
        el = self.render(f"""
          const id = "{i}", a = snap.asks.find(a => a.id === id), mine = snap.controlled.find(p => p.short_name === "fin");
          out.before = asks();
          out.choice = await choose(id, "paint"); await write(id, "in green");
          reply = saved("Paint it. in <i>green</i>", a.answer.at + 5);
          await press(id, "send"); out.sent = asks(); out.told = el("said").textContent;
          await tick(); out.tick = asks();
          const now = {{...a, answer: {{...a.answer, text: "Paint it. in green", at: a.answer.at + 5}}}};
          const show = async list => {{ snap.asks = snap.asks.filter(x => x.id !== id).concat(list);
            mine.asks = mine.asks.filter(x => x.id !== id).concat(list); await tick(); return asks(); }};
          out.shown = await show([now]);
          out.left = await show([]);
          await show([now]); await choose(id, "wait"); reply = saved("Wait", a.answer.at + 9); await press(id, "send");
          out.unseen = await show([]);
          await press(id, "close"); out.closed = asks();
        """)
        self.assertIn("This answer is saved. To replace it, choose or write another.", el["before"])
        self.assertIn(">Replace the answer with: Paint it</button>", el["choice"])
        note = "<b>Saved</b> for control of fin: Paint it. in &lt;i&gt;green&lt;/i&gt;"
        self.assertIn(note, el["sent"])
        self.assertNotIn(" checked", el["sent"])
        self.assertNotIn("in green</textarea>", el["sent"])
        self.assertEqual(el["told"], "Saved for control of fin: Paint it. in <i>green</i>")
        self.assertIn(note, el["tick"], "the state still has the earlier answer")
        self.assertIn("Answer: Paint it. in green", el["shown"])
        self.assertNotIn("<b>Saved</b>", el["shown"])
        self.assertNotIn("Paint the shed?", el["left"], "shown as answered, then read by control: nothing is left to say")
        self.assertIn("<b>Saved</b> for control of fin: Wait", el["unseen"], "control read it before the page showed it")
        self.assertIn("Control has read the answer", el["unseen"])
        self.assertNotIn("Paint the shed?", el["closed"])

    def test_a_refused_answer_keeps_the_choice_and_the_words(self):
        i = self.ask(self.FULL)
        el = self.render(f"""
          const id = "{i}", a = snap.asks.find(a => a.id === id), mine = snap.controlled.find(p => p.short_name === "fin");
          await choose(id, "paint"); await write(id, "in green");
          reply = refused("the <i>shed</i> burned down"); await press(id, "send"); await tick();
          out.refused = asks(); out.told = el("said").textContent;
          reply = () => {{ throw new Error("no line"); }}; await press(id, "send"); out.offline = asks();
          snap.asks = snap.asks.filter(x => x.id !== id); mine.asks = mine.asks.filter(x => x.id !== id);
          await tick(); out.left = asks();
          const answer = {{text: "Paint it. in green", option: "paint", words: "in green", from: "status-page", at: snap.now}};
          snap.asks.push({{...a, answered: true, answer}}); mine.asks.push(snap.asks.at(-1));
          await tick(); out.arrived = asks(); out.after = el("said").textContent;
          await choose(id, "wait"); reply = refused("no"); await press(id, "send"); out.again = asks();
          await press(id, "clear"); out.dropped = asks();
          await write(id, "too late"); snap.asks.pop(); mine.asks.pop(); await tick(); out.late = asks();
        """)
        kept = (' checked', "in green</textarea>", ">Send: Paint it + your words</button>")
        for words in ("<b>Not saved</b> because: the &lt;i&gt;shed&lt;/i&gt; burned down", *kept):
            self.assertIn(words, el["refused"])
        self.assertEqual(el["told"], "Not saved because: the <i>shed</i> burned down")
        for words in ("its server did not answer (no line)", *kept):
            self.assertIn(words, el["offline"])
        self.assertIn("Your answer, which may have arrived:</b>\nPaint it\nin green", el["left"], "the question left, the words did not")
        self.assertIn("Answer: Paint it. in green", el["arrived"])
        self.assertNotIn("Not saved", el["arrived"], "it had arrived after all")
        self.assertNotIn(" checked", el["arrived"])
        self.assertEqual(el["after"], "Saved after all, for control of fin: Paint it. in green")
        self.assertIn("<b>Not saved</b> because: no", el["again"])
        self.assertNotIn("Not saved", el["dropped"], "nothing is left of what was refused")
        self.assertIn("Your answer that was not sent:</b>\ntoo late", el["late"])

    def test_what_is_changed_while_an_answer_is_on_its_way_is_the_next_answer(self):
        i = self.ask(self.FULL)
        el = self.render(f"""
          const id = "{i}", mine = snap.controlled.find(p => p.short_name === "fin");
          let arrive; reply = () => new Promise(r => arrive = () => r(saved("Paint it. a", 5)()));
          await choose(id, "paint"); await write(id, "a");
          let sent = press(id, "send");
          out.other = await choose(id, "wait"); await choose(id, "paint"); await write(id, "ab");
          arrive(); await sent; out.next = asks();
          sent = press(id, "send");
          snap.asks = snap.asks.filter(x => x.id !== id); mine.asks = mine.asks.filter(x => x.id !== id);
          await tick(); out.left = asks(); arrive(); await sent; out.end = asks();
        """)
        self.assertIn(">Sending: Paint it + your words…</button>", el["other"], "what is on its way, not what is chosen now")
        self.assertNotIn("Clear the choice", el["other"])
        for words in ("<b>Saved</b> for control of fin: Paint it. a", "ab</textarea>", ">Send: Paint it + your words</button>"):
            self.assertIn(words, el["next"], "the choice stays with the words")
        self.assertIn(">Sending: Paint it + your words…</button>", el["left"])
        for words in ("not sent", "Remove from this page"):
            self.assertNotIn(words, el["left"], "nobody knows yet")
        self.assertIn("<b>Saved</b> for control of fin: Paint it. a", el["end"])

    def test_a_redraw_puts_the_focus_and_the_caret_back(self):
        i = self.ask(self.FULL)
        el = self.render(f"""
          const id = "{i}", parts = [], card = {{dataset: {{id}}, querySelectorAll: () => parts, focus() {{ focused.push("card"); }}}};
          const box = {{dataset: {{part: "words"}}, focus() {{ focused.push("words"); }}, setSelectionRange(...c) {{ out.caret = c; }}}};
          const list = {{id: "plan-fin-asks"}};
          const old = {{tagName: "TEXTAREA", dataset: {{part: "words"}}, selectionStart: 2, selectionEnd: 5, selectionDirection: "forward",
                       closest: q => q === ".ask" ? {{dataset: {{id}}, closest: () => list}} : null}};
          let there = [card];
          document.querySelectorAll = q => q === ".ask" ? there : [];
          document.activeElement = old;
          old.isConnected = true; await tick();
          old.isConnected = false; parts.push(box); await tick();
          parts.pop(); await tick();
          there = []; await tick();
          out.focused = focused;
        """)
        self.assertEqual(el["focused"], ["words", "card", "plan-fin-asks"], "the box; without it the card; without that the list")
        self.assertEqual(el["caret"], [2, 5, "forward"])


if __name__ == "__main__":
    unittest.main()
