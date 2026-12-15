"""The nightly runner: a fixture night (local repos, a copy of the real gate, small scripts as checks)
exercises a pass, a timing drift, a correctness failure and a timeout without any real heavy check."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import textwrap
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest import mock

from factory import cli, config, nightly, signals, state, timing
from factory.signals import SEVERE, WARN
from factory.tests._support import Project

PY = sys.executable


class NightTests(Project):
    def setUp(self):
        super().setUp()
        # origin (bare) and the main checkout of one fleet repo
        seed = self.make_repo(self.root / "seed", {"README": "v1\n", "tests/test_x.py": "pass\n"})
        self.origin = self.root / "origin.git"
        self.git(self.root, "clone", "-q", "--bare", str(seed), str(self.origin))
        self.main = self.root / "alpha"
        self.git(self.root, "clone", "-q", str(self.origin), str(self.main))
        self.ctl = self.root / "ctl"  # files the test flips between nights
        self.ctl.mkdir()
        (self.ctl / "drift_wall").write_text("10.0")
        self.kit = self.root / "kit"
        self.kit.mkdir()
        (self.kit / "clean_identity.py").write_text(textwrap.dedent("""
            def differences(expected, actual):
                return [f"file {k}: {expected['files'].get(k)} -> {actual['files'].get(k)}"
                        for k in sorted(expected['files'].keys() | actual['files'].keys())
                        if expected['files'].get(k) != actual['files'].get(k)]
            """))
        self.gate = self.gate_copy()
        ctl = self.ctl
        self.cfg_path.write_text(self.cfg_path.read_text() + textwrap.dedent(f"""
            [nightly]
            store = "{self.root}/store"
            worktrees = "{self.root}/wt"
            gate = "{self.gate}"
            yield_s = 0
            keep_nights = 2
            window = 7
            min_points = 3
            persist = 3
            [[nightly.repos]]
            name = "alpha"
            path = "{self.main}"
            sync = "echo synced > .venv-marker"

            [[nightly.checks]]
            repo = "alpha"
            name = "suite"
            reader = "pytest"
            timeout_min = 1
            command = "test -e {ctl}/oom && . {ctl}/oom; test -e {ctl}/fail && {{ echo 'FAILED tests/test_x.py::test_golden - AssertionError'; exit 1; }}; echo '3 passed'"

            [[nightly.checks]]
            repo = "alpha"
            name = "exports"
            reader = "peaks"
            timeout_min = 1
            command = "printf 'w\\tdrip\\t1\\t0\\t500000\\t0:%s\\talways [madvise] never\\n' $(cat {ctl}/drift_wall) > {{out}}/night.txt"
            [nightly.checks.options]
            log = "{{out}}/night.txt"

            [[nightly.checks]]
            repo = "alpha"
            name = "identity"
            reader = "clean-identity"
            timeout_min = 1
            command = "mkdir -p {{out}}/records && cp {ctl}/rec.json {{out}}/records/w-base.json && echo \\"w/base.yaml captured exit=0 files=1 notices=0 peak_kB=1000 peak_GiB=0.00 wall=0:01.50 thp='always [madvise] never'\\""
            [nightly.checks.options]
            records = "{{out}}/records"
            kit = "{self.kit}"

            [[nightly.checks]]
            repo = "alpha"
            name = "slow"
            reader = "pytest"
            timeout_min = 0.04
            command = "test -e {ctl}/hang && sleep 30; test -e {ctl}/slowfail && {{ echo 'FAILED tests/t.py::test_s'; exit 1; }}; echo '1 passed'"
            """))
        self.cfg = config.load(self.cfg_path)
        self.store = self.cfg.nightly.store
        self.rec_json({"a.csv": "1"})

    def rec_json(self, files):
        (self.ctl / "rec.json").write_text(json.dumps({"world": "w", "config": "base.yaml", "exit": 0,
                                                       "notices": [], "files": files}))

    def run_night(self, day, hour=2, **kw):
        out = []
        rec = nightly.Night(self.cfg, now=datetime(2026, 12, day, hour, 0), out=out.append,
                            sleep=lambda s: None, **kw).run()
        return rec, out

    def sig(self, check, subject):
        return signals.get(self.store, signals.signal_id("alpha", check, subject))

    def test_the_fixture_night(self):
        # night 1: everything passes; the first clean-identity record becomes the baseline
        rec, _ = self.run_night(1)
        self.assertEqual(rec["status"], "pass", rec)
        self.assertEqual([c["exit"] for c in rec["checks"]], [0, 0, 0, 0])
        c0 = rec["checks"][0]
        for k in ("wall_s", "wait_s", "peak_rss_kb", "max_proc_rss_kb", "thp", "log", "timing_id"):
            self.assertIn(k, c0)
        self.assertIsNotNone(c0["peak_rss_kb"], "the gate's timing line is read back by id")
        self.assertEqual(rec["repos"]["alpha"]["commit"], self.git(self.main, "rev-parse", "origin/main"))
        tree = self.root / "wt" / "nightly-alpha"
        self.assertTrue((tree / ".venv-marker").exists(), "sync ran in the nightly worktree")
        runs = [l for l in timing.read(self.cfg.timing_log) if l["kind"] == "run"]
        self.assertEqual([l["mode"] for l in runs], ["exclusive"] * 4)
        self.assertEqual(runs[0]["series"], "nightly alpha suite")
        exports = [l for l in timing.read(self.cfg.timing_log) if l["kind"] == "export"]
        self.assertEqual({(e["world"], e["config"]) for e in exports}, {("w", "drip"), ("w", "base.yaml")})
        self.assertTrue(all(e["parent"] for e in exports))

        # a new commit on origin/main and a dirty nightly tree: the next night resets to it
        (tree / "junk").write_text("left behind")
        up = self.root / "up"
        self.git(self.root, "clone", "-q", str(self.origin), str(up))
        (up / "README").write_text("v2\n")
        self.git(up, "commit", "-qam", "v2")
        self.git(up, "push", "-q", "origin", "main")

        # nights 2-3 steady (night 3: the slow check fails a test); night 4: a correctness failure,
        # a moved record and a hang
        self.run_night(2)
        (self.ctl / "slowfail").touch()
        self.run_night(3)
        (self.ctl / "slowfail").unlink()
        self.assertFalse((tree / "junk").exists())
        self.assertEqual((tree / "README").read_text(), "v2\n")
        (self.ctl / "fail").touch()
        (self.ctl / "hang").touch()
        self.rec_json({"a.csv": "2"})
        rec, out = self.run_night(4)
        self.assertEqual(rec["status"], "fail")
        slow = rec["checks"][3]
        self.assertTrue(slow["timed_out"])
        self.assertLess(slow["wall_s"], 20, "the timeout bounds the check")
        golden = self.sig("suite", "tests/test_x.py::test_golden")
        self.assertEqual((golden["severity"], golden["cls"], golden["state"]), (SEVERE, "correctness", "open"))
        moved = self.sig("identity", "w/base.yaml")
        self.assertEqual(moved["severity"], SEVERE)
        self.assertIn("a.csv", moved["detail"])
        self.assertEqual(self.sig("slow", "timeout")["cls"], "timeout")
        self.assertEqual(self.sig("slow", "tests/t.py::test_s")["state"], "open",
                         "a check that timed out closes none of its other signals")

        # nights 5-7: the drift persists three nights; the hang is fixed, the failure persists
        (self.ctl / "hang").unlink()
        (self.ctl / "drift_wall").write_text("13.0")
        for d in (5, 6):
            self.run_night(d)
            self.assertIsNone(self.sig("exports", "export w/drip wall_s"))
        self.assertEqual(self.sig("slow", "timeout")["state"], "closed")
        self.assertEqual(self.sig("slow", "tests/t.py::test_s")["state"], "closed")
        self.run_night(7)
        drift = self.sig("exports", "export w/drip wall_s")
        self.assertEqual((drift["severity"], drift["cls"], drift["reference"]), (WARN, "timing", 10.0))
        self.assertEqual(golden["id"], self.sig("suite", "tests/test_x.py::test_golden")["id"])
        self.assertEqual(self.sig("suite", "tests/test_x.py::test_golden")["nights"], 4)

        # triage: dismissing the moved record accepts it, so night 8 matches again
        signals.triage(self.store, moved["id"], "dismissed", reason="cause named in the sprint")
        (self.ctl / "fail").unlink()
        rec, _ = self.run_night(8)
        self.assertEqual(self.sig("suite", "tests/test_x.py::test_golden")["state"], "closed")
        self.assertEqual(self.sig("identity", "w/base.yaml")["state"], "closed")
        nights = sorted(p.name for p in (self.store / "nights").iterdir())
        self.assertEqual(nights, ["2026-12-07", "2026-12-08"], "keep_nights output dirs kept")
        self.assertEqual(len(list((self.store / "runs").glob("*.json"))), 8, "every run record kept")

        # the status block and the page's snapshot show it
        snap = cli.nightly_snapshot(self.cfg)
        self.assertEqual(snap["last"]["night"], "2026-12-08")
        self.assertEqual(snap["untriaged"], 1)  # the drift
        buf = io.StringIO()
        with redirect_stdout(buf):
            cli.cmd_status(self.cfg, type("A", (), {"all": False, "no_screens": True, "json": False})())
        text = buf.getvalue()
        self.assertIn("nightly\n   2026-12-08:", text)
        self.assertIn("untriaged signals: 1", text)
        self.assertIn("export w/drip: wall time rose", text)

    def test_a_check_killed_for_memory_is_run_once_more_and_read_from_the_second_run(self):
        (self.ctl / "oom").write_text(textwrap.dedent(f"""
            rm {self.ctl}/oom
            echo "3,1,1,-;Out of memory: Killed process 9 (python) anon-rss:1048576kB, oom_score_adj:$(cat /proc/self/oom_score_adj)" >> $FACTORY_KMSG
            echo "worker 'gw0' crashed while running 'tests/test_x.py::test_a'"
            echo "FAILED tests/test_x.py::test_a - worker 'gw0' crashed while running"
            echo "1 failed, 2 passed in 1.00s"
            exit 1
            """))
        rec, _ = self.run_night(1, only="alpha:suite")
        self.assertEqual((rec["status"], rec["checks"][0]["summary"]), ("pass", "0 failing"))
        self.assertIsNone(self.sig("suite", "tests/test_x.py::test_a"), "the crashed test is no failure")
        crash, rerun = timing.read(self.cfg.timing_log)
        self.assertEqual((crash["exit"], rerun["exit"], rerun["id"]), (1, 0, rec["checks"][0]["timing_id"]))

    def test_dry_run_runs_nothing(self):
        rec, out = self.run_night(1, dry_run=True)
        self.assertEqual(rec["status"], "dry-run")
        self.assertFalse((self.root / "wt").exists())
        self.assertFalse(self.cfg.timing_log.exists())
        self.assertFalse((self.store / "runs").exists())
        text = "\n".join(out)
        self.assertIn(f"{self.gate} --exclusive timeout -k 60 60s bash -c", text)
        self.assertIn("[alpha:slow] reader=pytest", text)

    def test_scheduled_runs_only_in_the_window_and_once_a_night(self):
        rec, _ = self.run_night(1, hour=7, scheduled=True)
        self.assertEqual(rec["status"], "skipped")
        self.assertIn("outside 02:00-05:00", rec["reason"])
        self.assertFalse((self.root / "wt").exists())
        self.assertEqual(cli.nightly_snapshot(self.cfg)["last"]["status"], "skipped")
        rec, _ = self.run_night(2, hour=2, scheduled=True, only="alpha:suite")
        self.assertEqual(rec["status"], "pass")
        rec, _ = self.run_night(2, hour=3, scheduled=True)
        self.assertEqual(rec["status"], "already-ran")
        rec, _ = self.run_night(2, hour=15, only="alpha:suite")  # by hand: a second run that day
        self.assertEqual(rec["night"], "2026-12-02-2")

    def test_the_night_pauses_between_checks_for_waiting_sessions(self):
        self.cfg.nightly.yield_s = 7
        self.cfg.nightly.checks = self.cfg.nightly.checks[:2]
        pauses = []
        nightly.Night(self.cfg, now=datetime(2026, 12, 1, 2, 0), out=lambda *_: None, sleep=pauses.append).run()
        self.assertEqual(pauses, [7], "one pause between two checks, none before the first")

    def test_the_timer_units(self):
        with mock.patch.dict(os.environ, {"PATH": "/mnt/c/WINDOWS:/home/x/.vscode-server/bin:/usr/bin"}):
            units = nightly.unit_files(self.cfg)
        svc, tmr = units["factory-nightly.service"], units["factory-nightly.timer"]
        self.assertIn(f"Environment=PATH={Path.home()}/.local/bin:/usr/local/bin:/usr/bin:/bin\n", svc)
        self.assertIn("nightly run --scheduled", svc)
        self.assertIn(f"Environment=FACTORY_CONFIG={self.cfg_path}", svc)
        self.assertIn("OnCalendar=*-*-* 02:00:00", tmr)
        self.assertIn("Persistent=true", tmr)

    def test_a_second_night_is_refused_while_one_runs(self):
        import fcntl
        self.store.mkdir(parents=True)
        fd = os.open(self.store / "nightly.lock", os.O_CREAT | os.O_RDWR)
        fcntl.flock(fd, fcntl.LOCK_SH)  # any holder, shared or not, must keep a second night out
        self.addCleanup(os.close, fd)
        with self.assertRaises(nightly.Busy):
            self.run_night(1)

    def test_a_failed_sync_runs_no_check_and_signals(self):
        self.cfg.nightly.repos[0].sync = "exit 3"
        rec, _ = self.run_night(1)
        self.assertEqual(rec["status"], "fail")
        self.assertTrue(all(c.get("skipped") == "setup failed" for c in rec["checks"]))
        s = self.sig("setup", "sync")
        self.assertEqual((s["severity"], s["cls"]), (SEVERE, "infra"))


class ReaderTests(Project):
    def ctx(self, reader_opts=None, log="", exit=0, reader="pytest", name="c"):
        tree = self.root / "tree"
        out = self.root / "out"
        out.mkdir(exist_ok=True)
        check = config.NightlyCheck("r", name, reader, "true", 1, reader_opts or {})
        return nightly.Ctx(check, tree, out, log, exit, self.root / "store")

    def test_pytest_names_failures_with_make_dirs_and_collapses_many(self):
        tree = self.root / "tree"
        log = textwrap.dedent(f"""\
            make[1]: Entering directory '{tree}/packages/cli'
            FAILED tests/test_a.py::test_one - assert 1 == 2
            ERROR tests/test_b.py::test_two
            make[1]: Leaving directory '{tree}/packages/cli'
            FAILED tests/integration/test_c.py::test_three[x] - boom
            """)
        res = nightly.read_pytest(self.ctx(log=log, exit=2))
        self.assertEqual([o.subject for o in res.observations],
                         ["packages/cli/tests/test_a.py::test_one", "packages/cli/tests/test_b.py::test_two",
                          "tests/integration/test_c.py::test_three[x]"])
        many = "\n".join(f"FAILED tests/t.py::test_{i}" for i in range(25))
        (o,) = nightly.read_pytest(self.ctx(log=many, exit=1)).observations
        self.assertEqual(o.subject, "many failures")
        (o,) = nightly.read_pytest(self.ctx(log="INTERNALERROR", exit=4)).observations
        self.assertEqual(o.subject, "exit 4")
        self.assertEqual(nightly.read_pytest(self.ctx(log="1 passed")).observations, [])

    def test_pytest_coverage_becomes_a_metric(self):
        (self.root / "out").mkdir()
        (self.root / "out" / "cov.json").write_text(json.dumps({"totals": {"percent_covered": 98.76}}))
        res = nightly.read_pytest(self.ctx({"coverage": "{out}/cov.json"}))
        self.assertEqual([(p.subject, p.metric, p.value) for p in res.points], [("coverage", "coverage_pct", 98.76)])

    def test_real_emit_steps_missing_and_runs(self):
        work = self.root / "out" / "work"
        (work / "x-every").mkdir(parents=True)
        (work / "SUMMARY.txt").write_text("# real_emit ...\n1 corrupt: exit=0\n2 checks every: exit=1\n# status=1\n")
        (work / "checks-every.log").write_text(
            "visibility: exit=1\n  visibility: 65744 defects x 6 modes, 3 MISSING/UNCLASSIFIED, 0 MISDECLARED\n"
            "orphan_keys: exit=0\n  orphan_keys: OK=15 BAD=0\n")
        (work / "x-every" / "runs.tsv").write_text("source\t0\t634944\t0:02.88\talways [madvise] never\n")
        res = nightly.read_real_emit(self.ctx({"work": "{out}/work", "world": "nhs"}, exit=1, reader="real-emit"))
        self.assertEqual([o.subject for o in res.observations], ["2 checks every", "MISSING every"])
        self.assertTrue(all(o.severity == SEVERE for o in res.observations))
        self.assertIn("3 MISSING", res.observations[1].detail)
        self.assertEqual(res.observations[0].detail.splitlines(),
                         ["visibility: exit=1", "  visibility: 65744 defects x 6 modes, 3 MISSING/UNCLASSIFIED, 0 MISDECLARED"],
                         "the failing checker's block, not the passing one's")
        self.assertEqual(res.exports[0]["config"], "every/source")
        self.assertEqual(res.exports[0]["thp"], "madvise")
        self.assertAlmostEqual(res.exports[0]["wall_s"], 2.88)
        clean = self.ctx({"work": "{out}/work"}, reader="real-emit")
        (work / "SUMMARY.txt").write_text("1 corrupt: exit=0\n")
        (work / "checks-every.log").write_text("0 MISSING/UNCLASSIFIED\n")
        self.assertEqual(nightly.read_real_emit(clean).observations, [])

    def test_clean_identity_seed_adopt_and_kit_failures(self):
        kit = self.root / "kit"
        kit.mkdir()
        (kit / "clean_identity.py").write_text("def differences(a, b):\n    return [] if a == b else ['x']\n")
        seed = self.root / "seed"
        seed.mkdir()
        rec = lambda w, c: {"world": w, "config": c, "exit": 0, "notices": [], "files": {}}
        (seed / "w-a.json").write_text(json.dumps(rec("w", "a.yaml")))
        (seed / "w-gone.json").write_text(json.dumps(rec("w", "gone.yaml")))
        records = self.root / "out" / "records"
        records.mkdir(parents=True)
        (records / "w-a.json").write_text(json.dumps(rec("w", "a.yaml")))
        (records / "w-new.json").write_text(json.dumps(rec("w", "new.yaml")))
        opts = {"records": "{out}/records", "kit": str(kit), "seed": str(seed)}
        dwb = mock.patch.object(sys, "dont_write_bytecode", False)  # as an ordinary run has it
        dwb.start()
        self.addCleanup(dwb.stop)
        res = nightly.read_clean_identity(self.ctx(opts, reader="clean-identity",
                                                   log="v/b.yaml: kit exit 124\n", exit=1))
        subjects = {o.subject: o for o in res.observations}
        self.assertEqual(set(subjects), {"v/b.yaml", "w/gone.yaml"})
        self.assertEqual(subjects["w/gone.yaml"].severity, WARN)
        self.assertIn("remove", subjects["w/gone.yaml"].accept)
        base = nightly.baseline_dir(self.root / "store", self.ctx(opts).check)
        self.assertTrue((base / "w-new.json").exists(), "a config new on main is adopted")
        self.assertIn("seeded", res.summary)
        self.assertFalse((kit / "__pycache__").exists(), "the kit's folder is only read")


class ConfigTests(Project):
    def test_unknown_reader_and_repo_are_errors(self):
        for body, msg in (('repo = "x"\nname = "c"\nreader = "pytest"\ncommand = "true"\ntimeout_min = 1', "names no"),
                          ('repo = "a"\nname = "c"\nreader = "nope"\ncommand = "true"\ntimeout_min = 1', "not one of")):
            self.cfg_path.write_text(self.cfg_path.read_text().split("[nightly]")[0] + textwrap.dedent("""
                [nightly]
                store = "s"
                worktrees = "w"
                gate = "g"
                [[nightly.repos]]
                name = "a"
                path = "a"
                [[nightly.checks]]
                """) + body + "\n")
            with self.assertRaisesRegex(config.ConfigError, msg):
                config.load(self.cfg_path)

    def test_check_reports_a_bad_gate_repo_and_placeholder(self):
        self.cfg_path.write_text(self.cfg_path.read_text() + textwrap.dedent(f"""
            [nightly]
            store = "s"
            worktrees = "w"
            gate = "{self.root}/no-gate"
            [[nightly.repos]]
            name = "a"
            path = "{self.root}/not-a-repo"
            [[nightly.checks]]
            repo = "a"
            name = "c"
            reader = "pytest"
            command = "echo ${{HOME}} {{tree}} {{outt}}"
            timeout_min = 1
            """))
        found = state.check(config.load(self.cfg_path))
        self.assertTrue(any("gate is not an executable" in p for p in found), found)
        self.assertTrue(any("not a git checkout" in p for p in found), found)
        self.assertEqual([p for p in found if "placeholder" in p],
                         ["nightly check a:c: unknown placeholder {outt} (known: {tree}, {out})"])

    def test_no_nightly_section(self):
        self.assertIsNone(self.cfg.nightly)
        self.assertIsNone(cli.nightly_snapshot(self.cfg))


if __name__ == "__main__":
    unittest.main()
