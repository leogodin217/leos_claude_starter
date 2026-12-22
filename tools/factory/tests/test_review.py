"""The nightly review (review.py): a fixture repo, a fake `claude` that writes a report and streams usage, and a
fake `.venv/bin/python` that passes or fails a test by what the test file says, run through the real
review_sandbox. No real session, model or pytest runs here."""

from __future__ import annotations

import io
import json
import os
import subprocess
import textwrap
import time
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest import mock

from factory import cli, config, nightly, review, signals, state
from factory.tests._support import Project

FAKE_CLAUDE = r'''#!/usr/bin/env python3
"""A review session: writes the plan's files and report, streams the plan's usage, sleeps as told."""
import json, os, sys, time
from pathlib import Path
here = Path(__file__).resolve().parent
plan = json.loads((here / "plan.json").read_text())
(here / "argv.json").write_text(json.dumps({"argv": sys.argv[1:], "env": dict(os.environ)}))
scratch = Path(os.environ["REVIEW_SCRATCH"])
for rel, text in plan.get("files", {}).items():
    p = scratch / "new" / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
for rel, text in plan.get("out_files", {}).items():
    (scratch / "out" / rel).write_text(text)
if "report" in plan:
    (scratch / "out" / "report.json").write_text(plan["report"] if isinstance(plan["report"], str) else json.dumps(plan["report"]))
for link, target in plan.get("links", {}).items():
    (scratch / link).symlink_to(target)
for i, n in enumerate(plan.get("usage", [1000])):
    print(json.dumps({"type": "assistant", "message": {"id": f"m{i}", "usage": {"input_tokens": n}}}), flush=True)
    time.sleep(plan.get("pace", 0))
time.sleep(plan.get("sleep", 0))
if plan.get("no_login"):
    print(json.dumps({"type": "result", "is_error": True, "result": "Please run /login"}), flush=True)
    sys.exit(1)
total = sum(plan.get("usage", [1000]))
print(json.dumps({"type": "result", "is_error": False, "num_turns": 3, "total_cost_usd": 0.5,
                  "usage": {"input_tokens": total, "output_tokens": 0}}), flush=True)
'''

# pytest, as far as the review needs it: the test fails in the trees its file names with FAIL_IN=<tree>,
# errors where it says ERROR_IN=<tree>, passes elsewhere.
FAKE_PYTHON = r'''#!/bin/bash
test="${@: -1}"
tree=${PWD#"$REVIEW_SCRATCH"/}; tree=${tree%%/*}
summary="=========================== short test summary info ============================"
if grep -q "FAIL_IN=.*\b$tree\b" "$test"; then
  why=$(sed -n 's/^# WHY=//p' "$test"); echo "ERROR    a.module:a.py:3 a captured log line"
  echo "$summary"; echo "FAILED $test::test_it - ${why:-AssertionError: wrong}"; exit 1; fi
if grep -q "ERROR_IN=.*\b$tree\b" "$test"; then echo "$summary"; echo "ERROR $test - ImportError"; exit 1; fi
echo "1 passed"
'''


BIG = "# Big\n\n## Rules\n\nf returns two.\n\n## History\n\n" + "Phase notes from a sprint long gone.\n" * 120


def problem(n: int, kind="bug", where=None, **kw) -> dict:
    return {"title": f"problem {n}", "kind": kind, "lens": "claims", "where": where or f"src/m.py::f{n}",
            "test": f"tests/test_review_{n}.py", "cwd": ".", "claim": "f should return 2 (docstring)",
            "observed": "it returns 3", **kw}


class ReviewTests(Project):
    def setUp(self):
        super().setUp()
        seed = self.make_repo(self.root / "seed", {"src/m.py": "def f():\n    return 2\n", "tests/test_m.py": "pass\n",
                                                   "docs/m.md": "# m\n\nf returns two, for every caller, always.\n",
                                                   "docs/big.md": BIG})
        self.origin = self.root / "origin.git"
        self.git(self.root, "clone", "-q", "--bare", str(seed), str(self.origin))
        self.main = self.root / "alpha"
        self.git(self.root, "clone", "-q", str(self.origin), str(self.main))
        self.seed = seed
        self.fakes = self.root / "fakes"
        self.fakes.mkdir()
        for name, text in (("claude", FAKE_CLAUDE), ("python", FAKE_PYTHON), ("memcap", '#!/bin/sh\nshift\nexec "$@"\n')):
            (self.fakes / name).write_text(text)
            (self.fakes / name).chmod(0o755)
        self.plan({"usage": [1000]})
        for p in (mock.patch.object(review, "PATH", f"{self.fakes}:/usr/local/bin:/usr/bin:/bin"),):
            p.start()
            self.addCleanup(p.stop)
        self.write_config()

    def write_config(self, review_toml: str = "", launch: str = '["claude", "--model", "m-1", "--effort", "high"]'):
        self.cfg_path.write_text(self.cfg_path.read_text().split("[nightly]")[0] + textwrap.dedent(f"""
            [nightly]
            store = "{self.root}/store"
            worktrees = "{self.root}/wt"
            gate = "{self.gate_copy()}"
            yield_s = 0
            [[nightly.repos]]
            name = "alpha"
            path = "{self.main}"
            sync = "mkdir -p .venv/bin && cp {self.fakes}/python .venv/bin/python"

            [[nightly.checks]]
            repo = "alpha"
            name = "suite"
            reader = "pytest"
            timeout_min = 1
            command = "echo '3 passed'"
            """) + textwrap.dedent(review_toml or f"""
            [nightly.review]
            on = true
            repos = ["alpha"]
            minutes = 60
            tokens = 1000000
            end_by = "23:59"
            memcap = "{self.fakes}/memcap"
            """) + f"\n[launch]\ncommand = {launch}\n")
        self.cfg = config.load(self.cfg_path)
        self.store = self.cfg.nightly.store

    def plan(self, plan: dict) -> None:
        (self.fakes / "plan.json").write_text(json.dumps(plan))
        (self.fakes / "argv.json").unlink(missing_ok=True)

    def ran(self) -> dict | None:
        f = self.fakes / "argv.json"
        return json.loads(f.read_text()) if f.exists() else None

    def merge(self, text: str) -> str:
        (self.seed / "src/m.py").write_text(text)
        self.git(self.seed, "commit", "-qam", f"change: {text[:20]}")
        self.git(self.seed, "push", "-q", str(self.origin), "HEAD:main")
        self.git(self.main, "fetch", "-q", "origin")
        return self.git(self.main, "rev-parse", "origin/main").strip()

    def night(self, name: str, head: str | None = None) -> list[dict]:
        head = head or self.git(self.main, "rev-parse", "origin/main").strip()
        rec = {"night": name, "repos": {"alpha": {"commit": head}}}
        night_dir = self.root / "nights" / name
        night_dir.mkdir(parents=True, exist_ok=True)
        return review.run_night(self.cfg, rec, night_dir, say=lambda s: None, now=lambda: datetime(2026, 12, 22, 4, 0))

    def sig(self, where: str) -> dict | None:
        return signals.get(self.store, signals.signal_id("alpha", review.CHECK, where))

    # ------------------------------------------------------------------ config

    def test_config_takes_the_model_from_launch_and_fails_fast(self):
        r = self.cfg.nightly.review
        self.assertEqual((r.on, r.repos, r.model, r.effort, r.end_by), (True, ["alpha"], "m-1", "high", "23:59"))
        self.assertEqual((r.session_mb, r.command_mb, r.command_min), (2000, 3000, 5.0))
        base = f'[nightly.review]\non = true\nrepos = ["alpha"]\nminutes = 60\ntokens = 10\nmemcap = "{self.fakes}/memcap"\n'
        for toml, launch, says in (
                (base, '["claude"]', "names no --model"),
                (base.replace('["alpha"]', '["beta"]'), '["claude", "--model", "m"]', "[[nightly.repos]]"),
                (base + "colour = 1\n", '["claude", "--model", "m"]', "unknown keys colour"),
                (base.replace("tokens = 10", ""), '["claude", "--model", "m"]', "lacks 'tokens'"),
                (base.replace("on = true", 'on = "yes"'), '["claude", "--model", "m"]', "true or false")):
            with self.subTest(says), self.assertRaisesRegex(config.ConfigError, says.replace("[", r"\[")):
                self.write_config(toml, launch)

    def test_off_runs_nothing(self):
        self.write_config(f'[nightly.review]\non = false\nrepos = ["alpha"]\nminutes = 60\ntokens = 10\n'
                          f'memcap = "{self.fakes}/memcap"\n')
        self.assertEqual(self.night("2026-12-21"), [])
        self.assertFalse((self.store / "review").exists())

    # ------------------------------------------------------------------ nights

    def test_first_night_seeds_and_a_day_without_merges_costs_nothing(self):
        head = self.git(self.main, "rev-parse", "origin/main").strip()
        self.assertEqual([e["status"] for e in self.night("2026-12-20")], ["seeded"])
        self.assertEqual([e["status"] for e in self.night("2026-12-21")], ["no-merges"])
        self.assertIsNone(self.ran())
        self.assertEqual(state.read_json(self.store / "review" / "state.json"), {"alpha": head})
        self.assertEqual(len(review.log_path(self.store).read_text().splitlines()), 2)

    def test_only_a_reproduced_problem_becomes_a_signal(self):
        self.night("2026-12-20")
        base = self.git(self.main, "rev-parse", "origin/main").strip()
        head = self.merge("def f():\n    return 3\n")
        self.plan({"usage": [400000, 500000], "files": {
            "tests/test_review_1.py": "# FAIL_IN=new\n",          # a bug: fails on new
            "tests/test_review_2.py": "# FAIL_IN=new old\n",      # a "regression" that fails before too
            "tests/test_review_3.py": "# FAIL_IN=new\n",          # a regression: fails on new, passes on old
            "tests/test_review_5.py": "# ERROR_IN=new\n",         # errors: written wrong
            "tests/test_review_6.py": "# nothing fails\n",
            "tests/test_review_8.py": "# FAIL_IN=new\n# WHY=NameError: name 'x' is not defined\n"},  # written wrong
            "links": {"new/tests/test_review_9.py": "/etc/hostname"},  # never followed
            "report": {"problems": [problem(1), problem(2, "regression"), problem(3, "regression"),
                                    problem(4), problem(5), problem(6), problem(7, kind="taste"), problem(8),
                                    problem(9)]}})
        [e] = self.night("2026-12-21")
        self.assertEqual((e["status"], e["merges"], e["raised"], e["reproduced"], e["base"], e["head"]),
                         ("ok", 1, 9, 2, base, head))
        self.assertEqual(e["tokens"], 900000)
        why = {p["title"]: (p["reproduced"], p["why"]) for p in e["problems"]}
        self.assertEqual(why["problem 1"], (True, "fails on the new main"))
        self.assertEqual(why["problem 2"], (False, "a regression, but on the previous main the test fails"))
        self.assertEqual(why["problem 3"], (True, "fails on the new main, passes on the previous"))
        self.assertEqual(why["problem 4"], (False, "no test file at new/tests/test_review_4.py"))
        self.assertEqual(why["problem 5"], (False, "on the new main the test errors"))
        self.assertEqual(why["problem 6"], (False, "on the new main the test passes"))
        self.assertEqual(why["problem 7"], (False, "kind 'taste' is not one of bug, regression"))
        self.assertEqual(why["problem 8"], (False, "on the new main the test errors"))
        self.assertEqual(why["problem 9"], (False, "no test file at new/tests/test_review_9.py"))
        sigs = [s for s in signals.load_all(self.store)]
        self.assertEqual(sorted(s["key"]["subject"] for s in sigs), ["src/m.py::f1", "src/m.py::f3"])
        s = self.sig("src/m.py::f1")
        self.assertEqual((s["state"], s["severity"], s["cls"], s["title"]),
                         ("open", "warn", "correctness", "review: problem 1"))
        self.assertIn("f should return 2", s["detail"])
        kept = review.root(self.store) / "repros" / s["id"]
        self.assertEqual((kept / "test_review_1.py").read_text(), "# FAIL_IN=new\n")
        self.assertIn("FAILED", (kept / "new.log").read_text())
        # the trees are back at their commits, without the tests
        self.assertFalse((review.root(self.store) / "alpha" / "new" / "tests/test_review_1.py").exists())
        self.assertEqual(state.read_json(self.store / "review" / "state.json"), {"alpha": head})

    def test_the_session_is_contained(self):
        self.night("2026-12-20")
        self.merge("def f():\n    return 3\n")
        self.night("2026-12-21")
        got = self.ran()
        argv, env = got["argv"], got["env"]
        scratch = review.root(self.store) / "alpha"
        for flag in ("--restricted", "--no-session-persistence"):
            self.assertIn(flag, argv)
        self.assertEqual(argv[argv.index("--tools") + 1], "Bash,Read,Grep,Glob,Edit,Write")
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "dontAsk")
        self.assertEqual((argv[argv.index("--model") + 1], argv[argv.index("--effort") + 1]), ("m-1", "high"))
        allowed = argv[argv.index("--allowedTools") + 1:argv.index("--disallowedTools")]
        self.assertEqual(allowed, [f"Bash({review.SANDBOX}:*)"] + [f"{tool}(/{scratch}/{d}/**)" for tool in ("Edit", "Write")
                                                                   for d in ("new", "old", "out")])
        for rule in (f"Edit(/{scratch}/*/.venv/**)", f"Write(/{scratch}/*/.git)", f"Edit(/{scratch}/*/.git/**)"):
            self.assertIn(rule, argv)
        self.assertNotIn("--dangerously-skip-permissions", argv)
        self.assertEqual(set(env) - {"PWD", "SHLVL", "_"}, {"HOME", "PATH", "LANG", "USER", "DISABLE_AUTOUPDATER",
                                                             "REVIEW_SCRATCH", "REVIEW_MEMCAP", "REVIEW_COMMAND_MB",
                                                             "REVIEW_COMMAND_S"})
        text = argv[-1]
        self.assertIn("change: def f():", text)  # the merges it reads
        # the clone: no remote, nothing but the reviewed history
        new = scratch / "new"
        self.assertEqual(self.git(new, "remote").strip(), "")
        self.assertEqual(self.git(new, "tag").strip(), "")

    def test_the_sandbox_hides_the_machine_and_writes_only_the_scratch(self):
        self.night("2026-12-20")
        self.merge("def f():\n    return 3\n")
        self.night("2026-12-21")
        scratch = review.root(self.store) / "alpha"
        outside = self.root / "outside.txt"
        outside.write_text("secret")
        env = review.environment(self.cfg.nightly.review, scratch)
        # /tmp inside is the scratch's tmp/, /home an empty tmpfs: a write lands in neither the real file nor
        # the real folder; and nothing the command does can undo a mount
        script = "; ".join([
            f"cat {outside} 2>/dev/null || echo hidden", f"echo x > {outside} 2>/dev/null",
            f"echo x > {Path.home()}/review-test-escape 2>/dev/null",
            "echo y > new/.git/y 2>/dev/null || echo git-ro", "echo z > new/.venv/z 2>/dev/null || echo venv-ro",
            "echo p > old/.git 2>/dev/null || echo pointer-ro", "echo w > new/w && echo wrote",
            "echo o > out/o && echo out-ok", "touch top 2>/dev/null || echo top-ro",
            "mv new moved 2>/dev/null || echo no-rename", "ln -s / link 2>/dev/null || echo no-link",
            "umount -l /home 2>/dev/null || echo no-umount", "umount -l /tmp 2>/dev/null || echo no-umount",
            "unshare -rm true 2>/dev/null || echo no-unshare", "ls /run | wc -l", "ls /home | wc -l", "ps -e | wc -l"])
        p = subprocess.run([str(review.SANDBOX), "bash", "-c", script], cwd=scratch, env=env,
                           capture_output=True, text=True)
        out = p.stdout.split()
        self.assertEqual(out[:12], ["hidden", "git-ro", "venv-ro", "pointer-ro", "wrote", "out-ok", "top-ro",
                                    "no-rename", "no-link", "no-umount", "no-umount", "no-unshare"], p.stderr)
        self.assertLessEqual(int(out[12]), 1)  # /run: an empty tmpfs (mount's own folder at most)
        self.assertLessEqual(int(out[13]), 1)  # nothing of /home but what holds the scratch
        self.assertLess(int(out[14]), 6)       # its own processes only
        self.assertEqual(outside.read_text(), "secret")
        self.assertFalse((Path.home() / "review-test-escape").exists())
        self.assertEqual((scratch / "new" / "w").read_text(), "w\n")

    def test_the_kit_never_follows_a_link_or_a_swapped_tree(self):
        self.night("2026-12-20")
        self.merge("def f():\n    return 3\n")
        secret = self.root / "secret.txt"
        secret.write_text("{\"problems\": []}")
        self.plan({"links": {"out/report.json": str(secret)}})
        [e] = self.night("2026-12-21")
        self.assertEqual((e["status"], e["error"]), ("failed", "out/report.json is a link"))
        # a tree replaced by a link (the sandbox forbids it; the kit does not count on that) is removed, not used
        scratch = review.root(self.store) / "alpha"
        real = self.root / "real-checkout"
        real.mkdir()
        (real / "keep.txt").write_text("mine")
        review.shutil.rmtree(scratch / "old")
        (scratch / "old").symlink_to(real)
        review.guard_trees(scratch)
        self.assertFalse((scratch / "old").exists())
        self.assertEqual((real / "keep.txt").read_text(), "mine")

    def test_sandbox_commands_left_running_are_stopped(self):
        scratch = str(self.root / "s")
        mine = subprocess.Popen(["bash", "-c", "exec -a memcap sleep 60"], env={**os.environ, "REVIEW_SCRATCH": scratch})
        other = subprocess.Popen(["bash", "-c", "exec -a memcap sleep 60"], env={**os.environ, "REVIEW_SCRATCH": "/x"})
        self.addCleanup(other.kill)
        time.sleep(0.3)
        self.assertEqual(review.stop_strays(scratch), [mine.pid])
        self.assertEqual(mine.wait(10), -15)
        self.assertIsNone(other.poll())

    def test_outcome_reads_the_short_summary(self):
        head = "=== short test summary info ===\n"
        self.assertEqual(review.outcome(0, "1 passed"), "passes")
        self.assertEqual(review.outcome(1, "ERROR    log:x.py:1 boom\n" + head + "FAILED t.py::t - assert 1 == 2"), "fails")
        self.assertEqual(review.outcome(1, head + "FAILED t.py::t - assert 1\nERROR t.py::u - fixture"), "errors")
        self.assertEqual(review.outcome(1, head + "FAILED t.py::t - ModuleNotFoundError: No module named 'x'"), "errors")
        self.assertEqual(review.outcome(1, "FAILED t.py::t - assert 1"), "errors")  # no summary: cannot tell
        self.assertEqual(review.outcome(137, head + "FAILED t.py::t - assert 1"), "errors")

    def test_a_session_that_did_no_work_keeps_the_range(self):
        self.night("2026-12-20")
        base = self.git(self.main, "rev-parse", "origin/main").strip()
        self.merge("def f():\n    return 3\n")
        self.plan({"no_login": True, "usage": []})
        [e] = self.night("2026-12-21")
        self.assertEqual((e["status"], e["tokens"]), ("failed", 0))
        self.assertEqual(state.read_json(self.store / "review" / "state.json"), {"alpha": base})

    def test_the_same_problem_keeps_its_signal_and_its_triage(self):
        self.night("2026-12-20")
        files = {"tests/test_review_1.py": "# FAIL_IN=new\n"}
        self.merge("def f():\n    return 3\n")
        self.plan({"files": files, "report": {"problems": [problem(1, where="./src/m.py :: f")]}})
        self.night("2026-12-21")
        s = self.sig("src/m.py::f")
        self.assertEqual(s["state"], "open")
        signals.triage(self.store, s["id"], "dismissed", reason="f returns 3 on purpose")
        self.merge("def f():\n    return 4\n")
        self.plan({"files": files, "report": {"problems": [problem(1, where="src/m.py::f", title="f is off by two")]}})
        [e] = self.night("2026-12-22")
        self.assertEqual(e["reproduced"], 1)
        self.assertIn("src/m.py::f: problem 1 (dismissed)", self.ran()["argv"][-1])  # it was told
        s = self.sig("src/m.py::f")
        self.assertEqual((s["state"], s["nights"], len(signals.load_all(self.store))), ("dismissed", 2, 1))

    def test_a_failed_review_is_logged_and_moves_on(self):
        self.night("2026-12-20")
        head = self.merge("def f():\n    return 3\n")
        self.plan({"report": "{not json"})
        [e] = self.night("2026-12-21")
        self.assertEqual(e["status"], "failed")
        self.assertIn("not JSON", e["error"])
        self.assertEqual(signals.load_all(self.store), [])
        self.assertEqual(state.read_json(self.store / "review" / "state.json"), {"alpha": head})

    def test_trees_that_cannot_be_prepared_keep_the_last_reviewed_commit(self):
        base = self.git(self.main, "rev-parse", "origin/main").strip()
        self.night("2026-12-20")
        self.merge("def f():\n    return 3\n")
        self.write_config(f'[nightly.review]\non = true\nrepos = ["alpha"]\nminutes = 60\ntokens = 10000\n'
                          f'end_by = "23:59"\nmemcap = "{self.fakes}/memcap"\n[nightly.review.sync]\nalpha = "exit 3"\n')
        [e] = self.night("2026-12-21")
        self.assertEqual(e["status"], "prepare-failed")
        self.assertIn("exited 3", e["error"])
        self.assertIsNone(self.ran())
        self.assertEqual(state.read_json(self.store / "review" / "state.json"), {"alpha": base})
        with mock.patch.object(review, "prepare", side_effect=RuntimeError("boom")):
            [e] = self.night("2026-12-22")
        self.assertEqual((e["status"], e["error"], e["tokens"]), ("failed", "RuntimeError: boom", 0))
        self.assertEqual(state.read_json(self.store / "review" / "state.json"), {"alpha": base})

    def test_the_session_stops_at_its_tokens_and_its_minutes_and_its_report_stands(self):
        self.night("2026-12-20")
        base = self.git(self.main, "rev-parse", "origin/main").strip()
        head = self.merge("def f():\n    return 3\n")
        s, repo = self.cfg.nightly.review, self.cfg.nightly.repo("alpha")
        files = {"tests/test_review_1.py": "# FAIL_IN=new\n"}
        self.plan({"files": files, "report": {"problems": [problem(1)]}, "usage": [600, 600, 600, 600], "pace": 1})
        t0 = time.time()
        e, obs = review.review_repo(self.store, s, repo, base, head, self.root / "o1", 10, 1000, say=lambda x: None)
        self.assertEqual((e["status"], e["reproduced"], len(obs)), ("cut-tokens", 1, 1))
        self.assertLess(time.time() - t0, 30)
        self.plan({"files": files, "report": {"problems": [problem(1)]}, "sleep": 60})
        t0 = time.time()
        e, obs = review.review_repo(self.store, s, repo, base, head, self.root / "o2", 0.3, 10**9, say=lambda x: None)
        self.assertEqual((e["status"], e["reproduced"]), ("cut-minutes", 1))
        self.assertLess(time.time() - t0, 30)

    def test_the_night_shares_its_budget_and_stops_at_end_by(self):
        text = self.cfg_path.read_text().replace('repos = ["alpha"]', 'repos = ["alpha", "beta"]').replace(
            "[[nightly.checks]]", f'[[nightly.repos]]\nname = "beta"\npath = "{self.main}"\n\n[[nightly.checks]]', 1)
        self.cfg_path.write_text(text)
        self.cfg = config.load(self.cfg_path)
        calls = []

        def fake(store, s, repo, base, head, out, minutes, tokens, say=None):
            calls.append((repo.name, minutes, tokens))
            return {"repo": repo.name, "status": "ok", "minutes": 20, "tokens": 400000}, []

        def both(name):
            head = self.git(self.main, "rev-parse", "origin/main").strip()
            rec = {"night": name, "repos": {"alpha": {"commit": head}, "beta": {"commit": head}}}
            return review.run_night(self.cfg, rec, self.root / name, say=lambda s: None,
                                    now=lambda: datetime(2026, 12, 22, 4, 0))

        with mock.patch.object(review, "review_repo", side_effect=fake):
            both("2026-12-20")
            self.merge("def f():\n    return 3\n")
            both("2026-12-21")
        # 60 minutes and 1M tokens: half each for the first, what is left for the second
        self.assertEqual(calls, [("alpha", 30.0, 500000), ("beta", 40.0, 600000)])
        # the night started at 02:00 and it is 07:40: past end_by 07:30, nothing more runs
        self.write_config(f'[nightly.review]\non = true\nrepos = ["alpha"]\nminutes = 60\ntokens = 10\n'
                          f'end_by = "07:30"\nmemcap = "{self.fakes}/memcap"\n')
        self.merge("def f():\n    return 4\n")
        head = self.git(self.main, "rev-parse", "origin/main").strip()
        rec = {"night": "2026-12-22", "start": datetime(2026, 12, 22, 2, 0).timestamp(),
               "repos": {"alpha": {"commit": head}}}
        [e] = review.run_night(self.cfg, rec, self.root / "n", say=lambda s: None,
                               now=lambda: datetime(2026, 12, 22, 7, 40))
        self.assertEqual(e["status"], "no-budget")
        self.assertIsNone(self.ran())

    # ------------------------------------------------------------------ the night and the screen

    def test_the_night_runs_it_after_its_checks_and_keeps_its_own_status(self):
        n = nightly.Night(self.cfg, now=datetime(2026, 12, 20, 2, 0), out=lambda s: None, sleep=lambda s: None)
        self.assertEqual(n.run()["review"][0]["status"], "seeded")
        self.merge("def f():\n    return 3\n")
        self.plan({"files": {"tests/test_review_1.py": "# FAIL_IN=new\n"}, "report": {"problems": [problem(1)]}})
        rec = nightly.Night(self.cfg, now=datetime(2026, 12, 21, 2, 0), out=lambda s: None, sleep=lambda s: None).run()
        self.assertEqual((rec["status"], rec["review"][0]["reproduced"], rec["untriaged"]), ("pass", 1, 1))
        rec = nightly.Night(self.cfg, now=datetime(2026, 12, 22, 2, 0), out=lambda s: None, sleep=lambda s: None,
                            only="alpha:suite").run()
        self.assertNotIn("review", rec)
        self.assertEqual(self.sig("src/m.py::f1")["state"], "open")  # a check's night never closes it
        buf = io.StringIO()
        with redirect_stdout(buf):
            cli.main(["--config", str(self.cfg_path), "nightly", "plan"])
        self.assertIn("[review] alpha: the merges since the last reviewed commit, by m-1", buf.getvalue())

    def test_one_screen_shows_each_review_with_its_triage(self):
        self.night("2026-12-20")
        self.merge("def f():\n    return 3\n")
        self.plan({"usage": [2500000], "files": {"tests/test_review_1.py": "# FAIL_IN=new\n",
                                                 "tests/test_review_2.py": "# FAIL_IN=new\n"},
                   "report": {"problems": [problem(1), problem(2), problem(3)]}})
        self.night("2026-12-21")
        signals.triage(self.store, self.sig("src/m.py::f1")["id"], "promoted", note="a-finding")
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(cli.main(["--config", str(self.cfg_path), "nightly", "review"]), 0)
        rows = buf.getvalue().splitlines()
        self.assertEqual(rows[0].split(), ["night", "repo", "status", "merges", "raised", "repro", "docs", "real",
                                           "not", "open", "min", "Mtok"])
        self.assertEqual(rows[1].split(), ["2026-12-20", "alpha", "seeded", "0", "0", "0", "0", "0", "0", "0", "0",
                                           "0.0"])
        r = rows[2].split()
        self.assertEqual(r[:10], ["2026-12-21", "alpha", "ok", "1", "3", "2", "0", "1", "0", "1"])
        self.assertEqual(r[11], "2.5")
        data = json.loads(review.show(self.store, as_json=True))
        self.assertEqual(data[1]["triage"], {"real": 1, "not real": 0, "watched": 0, "untriaged": 1})

    # ------------------------------------------------------------------ docs

    def test_a_doc_mismatch_counts_only_with_both_quotes_found(self):
        self.night("2026-12-20")
        self.merge("def f():\n    return 3  # three since the change, for every caller\n")
        good = {"title": "docs/m.md still says two", "doc": "docs/m.md", "doc_quote": "f returns two,  for every\ncaller",
                "code": "src/m.py", "code_quote": "return 3  # three since the change", "where": "src/m.py::f",
                "why": "the doc says two, f returns three"}
        self.plan({"report": {"problems": [], "docs": [
            good,
            {**good, "title": "misquoted", "doc_quote": "f returns four, for every caller"},
            {**good, "title": "unchanged code", "code": "tests/test_m.py", "code_quote": "pass and some more words"},
            {**good, "title": "too short", "code_quote": "return 3"},
            {**good, "title": "not a doc", "doc": "src/m.py", "doc_quote": "return 3  # three since the change"},
            {**good, "title": "no why", "why": ""}]}})
        [e] = self.night("2026-12-21")
        got = {d["title"]: (d["confirmed"], d["why"]) for d in e["docs"]}
        self.assertEqual(got, {
            "docs/m.md still says two": (True, "both quotes found"),
            "misquoted": (False, "doc_quote is not in new/docs/m.md"),
            "unchanged code": (False, "tests/test_m.py is not a file the merges changed"),
            "too short": (False, "code_quote is shorter than 20 characters"),
            "not a doc": (False, "src/m.py is not a document (.md, .rst, .txt)"),
            "no why": (False, "no why")})
        self.assertEqual((e["docs_raised"], e["docs_confirmed"], e["raised"]), (6, 1, 0))
        [s] = signals.load_all(self.store)
        self.assertEqual((s["key"]["subject"], s["cls"], s["title"]),
                         ("doc docs/m.md: src/m.py::f", "docs", "review docs: docs/m.md still says two"))
        self.assertIn('docs/m.md: "f returns two,  for every', s["detail"])

    # ------------------------------------------------------------------ pruning

    def prune_config(self, on="true", min_kb=1):
        self.write_config(f"""
            [nightly.review]
            on = true
            repos = ["alpha"]
            minutes = 60
            tokens = 1000000
            end_by = "23:59"
            memcap = "{self.fakes}/memcap"
            [nightly.review.prune]
            on = {on}
            repo = "alpha"
            first = ["docs/big.md", "docs/gone.md"]
            min_kb = {min_kb}
            """)

    def test_one_document_a_night_is_left_as_a_patch_with_its_reasons(self):
        self.prune_config()
        short = "# Big\n\n## Rules\n\nf returns two.\n"
        notes = "## Removed\n- History (120 lines): sprint phase notes; nothing in them is still a rule.\n" * 4
        self.plan({"files": {"docs/big.md": short, "src/m.py": "def f():\n    return 9\n"},
                   "out_files": {"PRUNE.md": notes}})
        seeded, e = self.night("2026-12-20")
        self.assertEqual((seeded["status"], e["kind"], e["status"], e["doc"]), ("seeded", "prune", "ok", "docs/big.md"))
        self.assertGreater(e["kb_before"], e["kb_after"])
        self.assertEqual(e["other_files"], [" M src/m.py"])  # changed, and left out of the patch
        kept = Path(e["patch"]).parent
        patch = (kept / "doc.patch").read_text()
        self.assertIn("-Phase notes from a sprint long gone.", patch)
        self.assertNotIn("src/m.py", patch)
        self.assertEqual((kept / "PRUNE.md").read_text(), notes)
        self.git(self.main, "apply", "--check", str(kept / "doc.patch"))  # it applies to main as it stands
        self.assertIn("one oversized document", self.ran()["argv"][-1])
        [s] = signals.load_all(self.store)
        self.assertEqual((s["key"]["check"], s["key"]["subject"], s["cls"]), ("prune", "docs/big.md", "docs"))
        self.assertIn("History (120 lines)", s["detail"])
        self.assertEqual(self.git(self.main, "status", "--porcelain").strip(), "")  # nothing committed or written
        # proposed once: the next night takes the next document, here none is large enough
        self.prune_config(min_kb=100)
        [e] = self.night("2026-12-21")[1:]
        self.assertEqual(e["status"], "nothing-to-prune")

    def test_a_prune_that_says_nothing_or_cuts_nothing_proposes_nothing(self):
        self.prune_config()
        self.plan({"files": {"docs/big.md": "# Big\n"}, "out_files": {"PRUNE.md": "cut"}})
        e = self.night("2026-12-20")[1]
        self.assertEqual((e["status"], e["why"]), ("no-proposal", "no PRUNE.md saying what was removed"))
        self.assertEqual(signals.load_all(self.store), [])
        self.prune_config(on="false")
        self.assertEqual([x.get("kind") for x in self.night("2026-12-21")], [None])

    def test_the_prune_has_a_share_of_the_night_after_the_reviews(self):
        self.prune_config()
        self.night("2026-12-20")  # seeds, and prunes big.md (no report: no proposal)
        self.merge("def f():\n    return 3\n")
        calls = []
        with mock.patch.object(review, "review_repo", side_effect=lambda *a, **k: (
                calls.append(("review", a[6], a[7])) or ({"status": "ok", "minutes": 10, "tokens": 100000}, []))), \
                mock.patch.object(review, "prune_one", side_effect=lambda *a, **k: (
                    calls.append(("prune", a[6], a[7])) or ({"kind": "prune", "status": "ok", "minutes": 5, "tokens": 1}, []))):
            entries = self.night("2026-12-21")
        self.assertEqual(calls, [("review", 30.0, 500000), ("prune", 50.0, 900000)])
        self.assertEqual([e.get("kind") for e in entries], [None, "prune"])

    def test_prune_config_fails_fast(self):
        with self.assertRaisesRegex(config.ConfigError, "prune.repo must name"):
            self.write_config(f'[nightly.review]\non = true\nrepos = ["alpha"]\nminutes = 60\ntokens = 10\n'
                              f'memcap = "{self.fakes}/memcap"\n[nightly.review.prune]\non = true\nrepo = "beta"\n')
