"""The timing wrapper, the log and the report; and the gate around them (on a copy of the real gate)."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import textwrap
import time
import unittest
from pathlib import Path

from factory import timing
from factory.tests._support import TOOLS, GateProject, Project

PY = sys.executable
WRAP = [sys.executable, "-I", "-c",
        "import sys; sys.path.insert(0, sys.argv[1]); from factory.timing import gate_main;"
        " sys.exit(gate_main(sys.argv[2:]))", str(TOOLS)]


class WrapperTests(Project):
    def wrap(self, *cmd, mode="slot", queued=None, cwd=None, **env):
        argv = WRAP + ["--mode", mode] + (["--queued", str(queued)] if queued else []) + ["--", *cmd]
        return subprocess.run(argv, env=self.env(**env), cwd=cwd or self.root, capture_output=True, text=True,
                              timeout=60)

    def lines(self):
        return timing.read(self.cfg.timing_log)

    def test_one_line_per_run_with_the_schema_and_the_exit_code(self):
        self.assertEqual(self.wrap(PY, "-c", "print('hi')").returncode, 0)
        self.assertEqual(self.wrap(PY, "-c", "import sys; sys.exit(3)").returncode, 3)
        a, b = self.lines()
        for k in ("v", "kind", "id", "source", "series", "command", "cwd", "mode", "session", "queued",
                  "start", "end", "wait_s", "wall_s", "exit", "signal", "killed", "peak_rss_kb",
                  "max_proc_rss_kb", "thp", "parent", "repo", "worktree", "commit", "branch"):
            self.assertIn(k, a)
        self.assertEqual((a["kind"], a["mode"], a["exit"], b["exit"]), ("run", "slot", 0, 3))
        self.assertIn(a["thp"], ("always", "madvise", "never", None))
        self.assertGreater(a["max_proc_rss_kb"], 1000)
        self.assertFalse(list(timing.running_dir(self.cfg.timing_log).glob("*.json")))

    def test_a_signal_death_is_128_plus_n_and_still_logged(self):  # twice: SIGKILL counts as a crash
        r = self.wrap(PY, "-c", "import os, signal; os.kill(os.getpid(), signal.SIGKILL)")
        self.assertEqual(r.returncode, 128 + 9)
        self.assertEqual([(l["exit"], l["signal"], l["killed"]) for l in self.lines()], [(137, 9, False)] * 2)

    def test_an_oom_kill_is_not_claimed_without_a_score_of_its_own(self):
        if Path("/proc/self/oom_score_adj").read_text().strip() != "0":
            self.skipTest("this process has a score of its own")
        log = "Killed process 9 (python) anon-rss:1048576kB, oom_score_adj:0"
        r = self.wrap(PY, "-c", f"import sys; open({str(self.kmsg)!r}, 'a').write({log!r}); sys.exit(1)")
        self.assertEqual((r.returncode, len(self.lines())), (1, 1), "0 is every ungated process's score")

    def test_a_missing_command_is_127_and_logged(self):
        r = self.wrap("/nonexistent/cmd")
        self.assertEqual(r.returncode, 127)
        self.assertEqual(self.lines()[0]["exit"], 127)

    def test_a_killed_wrapper_is_folded_in_as_killed(self):
        argv = WRAP + ["--mode", "exclusive", "--", PY, "-c", "import time; time.sleep(60)"]
        p = subprocess.Popen(argv, env=self.env(), cwd=self.root, start_new_session=True)
        rdir = timing.running_dir(self.cfg.timing_log)
        deadline = time.time() + 10
        while not list(rdir.glob("*.json")) and time.time() < deadline:
            time.sleep(0.05)
        self.assertTrue(list(rdir.glob("*.json")), "the wrapper writes its running entry at start")
        os.killpg(p.pid, signal.SIGKILL)  # the wrapper and its child, as an OOM or kill -9 would
        p.wait()
        (line,) = self.lines()
        self.assertTrue(line["killed"])
        self.assertIsNone(line["exit"])
        self.assertEqual(line["mode"], "exclusive")
        self.assertNotIn("pid", line)
        self.assertFalse(list(rdir.glob("*.json")))

    def test_peak_sums_the_whole_process_tree(self):
        holder = "import time; b = bytearray(80 * 1024 * 1024); time.sleep(2.5)"
        script = textwrap.dedent(f"""
            import subprocess, sys
            ps = [subprocess.Popen([sys.executable, "-c", {holder!r}]) for _ in range(2)]
            [p.wait() for p in ps]
        """)
        self.assertEqual(self.wrap(PY, "-c", script).returncode, 0)
        (line,) = self.lines()
        self.assertGreater(line["peak_rss_kb"], 150 * 1024, "two children of 80 MB each, summed")
        self.assertLess(line["max_proc_rss_kb"], 120 * 1024, "the largest single process")

    def test_wait_time_series_and_session(self):
        self.wrap(PY, "-c", "pass", queued=time.time() - 30, GATE_SERIES="nightly forge x",
                  FACTORY_SESSION="s1", FACTORY_TIMING_ID="abc")
        (line,) = self.lines()
        self.assertGreaterEqual(line["wait_s"], 29)
        self.assertEqual((line["series"], line["session"], line["id"]), ("nightly forge x", "s1", "abc"))
        self.assertIn("-c pass", line["command"])

    def test_a_setup_failure_still_runs_the_command_and_leaves_a_trace(self):
        r = self.wrap(PY, "-c", "import sys; sys.exit(5)", FACTORY_CONFIG=str(self.root / "missing.toml"))
        self.assertEqual(r.returncode, 5)
        self.assertFalse(self.cfg.timing_log.exists())
        self.assertIn("gate timing", self.errors.read_text())

    def test_repo_is_the_main_checkout_for_a_worktree_and_make_dash_c(self):
        main = self.make_repo(self.root / "projects" / "forge_main")
        wt = self.root / "wt"
        self.git(main, "worktree", "add", "-q", "-b", "side", str(wt))
        (wt / "sub").mkdir()
        info = timing.repo_info(self.root, ["make", "-C", str(wt / "sub"), "test"], None)
        self.assertEqual((info["repo"], info["branch"], info["worktree"]), ("forge_main", "side", str(wt)))
        self.assertEqual(len(info["commit"]), 40)
        self.assertIsNone(timing.repo_info(self.root, ["true"], None)["repo"])


class ReportTests(unittest.TestCase):
    def rec(self, wall, exit=0, peak=1000, series="make test", start=0):
        return {"kind": "run", "repo": "r", "series": series, "wall_s": wall, "exit": exit,
                "peak_rss_kb": peak, "start": start, "killed": False}

    def test_median_excludes_failed_runs_and_flags_a_drift(self):
        lines = [self.rec(100, start=1), self.rec(5, exit=1, start=2), self.rec(110, start=3),
                 self.rec(90, start=4), self.rec(150, start=5)]
        (row,) = timing.report_rows(lines, window=10, drift_pct=20)
        self.assertEqual((row["median_wall_s"], row["points"]), (100, 3))
        self.assertAlmostEqual(row["wall_change_pct"], 50)
        self.assertTrue(row["drift"])
        self.assertIn("DRIFT", timing.format_report([row]))

    def test_a_failed_last_run_is_not_a_drift(self):
        lines = [self.rec(100, start=1), self.rec(300, exit=2, start=2)]
        (row,) = timing.report_rows(lines, window=10, drift_pct=20)
        self.assertFalse(row["drift"])
        self.assertEqual(row["last_exit"], 2)

    def test_a_command_s_series_is_one_per_mode_and_gate_series_wins(self):
        def run(wall, mode, start, command="make test", series=None):
            return {**self.rec(wall, series=series or command, start=start), "command": command, "mode": mode}

        lines = [run(1300, "slot", 1), run(1320, "slot", 2), run(300, "parallel", 3), run(310, "parallel", 4),
                 run(60, "slot", 5, command="python3 -m unittest a", series="factory kit"),
                 run(61, "parallel", 6, command="python3 -m unittest b", series="factory kit")]
        rows = {(r["series"], r["mode"]): r for r in timing.report_rows(lines, window=10, drift_pct=20)}
        self.assertEqual(set(rows), {("make test", "slot"), ("make test", "parallel"), ("factory kit", None)})
        slot, par = rows[("make test", "slot")], rows[("make test", "parallel")]
        self.assertEqual((slot["runs"], slot["median_wall_s"], slot["drift"]), (2, 1300, False))
        self.assertEqual((par["runs"], par["median_wall_s"], par["drift"]), (2, 300, False),
                         "the parallel runs are measured against each other, not against the serial ones")
        self.assertEqual(rows[("factory kit", None)]["runs"], 2, "a named series is one series whatever its mode")
        report = timing.format_report(list(rows.values()))
        self.assertIn("make test [slot]", report)
        self.assertIn("make test [parallel]", report)
        self.assertNotIn("factory kit [", report)

    def test_a_line_without_a_command_reads_by_its_series_alone(self):
        lines = [{**self.rec(100, start=1), "kind": "export"}, {**self.rec(101, start=2), "kind": "export"}]
        (row,) = timing.report_rows(lines, window=10, drift_pct=20)
        self.assertEqual((row["series"], row["mode"], row["runs"]), ("make test", None, 2))

    def test_window_limits_the_median(self):
        lines = [self.rec(1000, start=0)] + [self.rec(100, start=i) for i in range(1, 4)] + [self.rec(100, start=9)]
        (row,) = timing.report_rows(lines, window=3, drift_pct=20)
        self.assertEqual(row["median_wall_s"], 100)


class GateTests(GateProject):
    def test_slot_run_logs_and_passes_output_and_exit(self):
        r = self.run_gate(PY, "-c", "print('out'); raise SystemExit(4)")
        self.assertEqual((r.returncode, r.stdout), (4, "out\n"))
        (line,) = self.lines()
        self.assertEqual((line["mode"], line["exit"]), ("slot", 4))

    def test_the_command_inherits_the_lock_fds_as_before(self):
        r = self.run_gate("--exclusive", PY, "-c", "import os; print(sorted(int(f) for f in os.listdir('/proc/self/fd')))")
        fds = json.loads(r.stdout)
        self.assertTrue({7, 8, 9} <= set(fds))
        r = self.run_gate(PY, "-c", "import os; print(9 in [int(f) for f in os.listdir('/proc/self/fd')])")
        self.assertEqual(r.stdout.strip(), "True")

    def test_exclusive_waits_for_a_held_slot_and_logs_the_wait(self):
        fd = self.hold(self.locks / "gate2.lock")
        p = self.start_gate("--exclusive", PY, "-c", "print('ran')")
        time.sleep(1.5)
        self.assertIsNone(p.poll(), "exclusive must wait while any slot is held")
        os.close(fd)
        out, _ = p.communicate(timeout=20)
        self.assertEqual((p.returncode, out), (0, "ran\n"))
        (line,) = self.lines()
        self.assertEqual(line["mode"], "exclusive")
        self.assertGreaterEqual(line["wait_s"], 1.4)

    def test_a_free_slot_runs_at_once_and_three_held_slots_block(self):
        self.hold(self.locks / "gate.lock")
        self.hold(self.locks / "gate2.lock")
        r = self.run_gate(PY, "-c", "print('third')")
        self.assertEqual(r.stdout, "third\n")
        self.hold(self.locks / "gate3.lock")
        p = self.start_gate(PY, "-c", "print('fourth')")
        time.sleep(1.5)
        self.assertIsNone(p.poll(), "a fourth run waits while all three slots are held")

    def test_parallel_is_detected_and_joins_the_parallel_lock(self):
        self.run_gate(PY, "-c", "pass", "-n", "4")
        (self.root / "Makefile").write_text("test:\n\tuv run pytest -n auto --maxprocesses 12\n")
        self.run_gate("make", "-C", str(self.root), "test", "-n", "--dry-run")  # make -n: prints only
        self.run_gate("--parallel", PY, "-c", "pass")
        self.assertEqual([l["mode"] for l in self.lines()], ["parallel", "parallel", "parallel"])
        self.hold(self.locks / "gatep.lock")
        p = self.start_gate("--parallel", PY, "-c", "pass")
        time.sleep(1.5)
        self.assertIsNone(p.poll(), "a parallel suite waits while gatep.lock is held exclusively")
        self.assertEqual(self.run_gate(PY, "-c", "print('serial')").stdout, "serial\n")

    def test_make_without_xdist_is_a_slot_run(self):
        (self.root / "Makefile").write_text("test:\n\tpytest tests\n")
        self.run_gate("make", "-C", str(self.root), "--dry-run", "test")
        self.assertEqual(self.lines()[0]["mode"], "slot")

    def recursive_make(self) -> Path:
        """composite's shape: the flag sits in a variable ($(XDIST)) of a sub-make reached through $(MAKE) -C, under
        a target that is neither test nor check. The fake pytest prints its arguments."""
        top = self.root / "repo"
        (top / "bin").mkdir(parents=True)
        (top / "pkg").mkdir()
        fake = top / "bin" / "pytest"
        fake.write_text("#!/bin/sh\necho \"pytest $*\"\n")
        fake.chmod(0o755)
        (top / "Makefile").write_text("XDIST = -n auto --maxprocesses 6\nsuites:\n\t$(MAKE) -C pkg suite\n")
        (top / "pkg" / "Makefile").write_text("XDIST = -n auto --maxprocesses 6\nsuite:\n\t../bin/pytest tests $(XDIST)\n")
        return top

    def test_make_is_parallel_when_what_it_would_run_has_workers(self):
        top = self.recursive_make()
        r = self.run_gate("make", "-s", "-C", str(top), "suites")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("pytest tests -n auto --maxprocesses 6", r.stdout, "the command itself ran, as given")
        r = self.run_gate("make", "-s", "-C", str(top), "suites", "XDIST=")
        self.assertEqual(r.stdout, "pytest tests\n", "XDIST= reaches the sub-make: no workers")
        self.assertEqual([l["mode"] for l in self.lines()], ["parallel", "slot"])

    def test_make_with_zero_workers_is_a_slot_run(self):
        top = self.recursive_make()
        for xdist in ("XDIST=-n 0", "XDIST=-n0", "XDIST=--numprocesses=0"):
            self.run_gate("make", "-s", "-C", str(top), "suites", xdist)
        self.run_gate("make", "-s", "-C", str(top), "suites", "XDIST=--numprocesses=4")
        self.assertEqual([l["mode"] for l in self.lines()], ["slot", "slot", "slot", "parallel"])

    def test_make_counts_as_parallel_when_make_n_fails(self):
        top = self.recursive_make()
        r = self.run_gate("make", "-C", str(top), "no-such-target")
        self.assertIn("make -n -C", r.stderr)
        self.assertIn("failed, so this run counts as parallel", r.stderr)
        self.assertEqual([l["mode"] for l in self.lines()], ["parallel"])

    def test_parallel_forces_a_serial_make_parallel(self):
        top = self.recursive_make()
        self.run_gate("--parallel", "make", "-s", "-C", str(top), "suites", "XDIST=")
        self.assertEqual([l["mode"] for l in self.lines()], ["parallel"])

    def nested(self, outer: list[str], inner: list[str]):
        """`gate <outer> gate <inner> python -c ...` under a timeout: a deadlock fails the test, not the suite."""
        cmd = [str(self.gate), *outer, str(self.gate), *inner, PY, "-c", "print('inner ran')"]
        return subprocess.run(["timeout", "20", *cmd], env=self.env(), cwd=self.root, capture_output=True,
                              text=True, timeout=60)

    def test_a_nested_gate_runs_at_once_when_the_held_lock_covers_it(self):
        for outer, inner in ((["--exclusive"], ["--exclusive"]), (["--exclusive"], []), (["--parallel"], []),
                             (["--parallel"], ["--parallel"]), ([], [])):
            r = self.nested(outer, inner)
            self.assertEqual((r.returncode, r.stdout), (0, "inner ran\n"), (outer, inner, r.stderr))
        modes = [l["mode"] for l in self.lines()]
        self.assertEqual(modes, ["exclusive", "exclusive", "parallel", "parallel", "slot"],
                         "one timing line per outer run: the nested run is part of it")

    def test_a_nested_gate_its_parent_cannot_cover_refuses_at_once(self):
        for outer, inner in (([], ["--exclusive"]), ([], ["--parallel"]), (["--parallel"], ["--exclusive"])):
            r = self.nested(outer, inner)
            self.assertEqual(r.returncode, 2, (outer, inner, r.stderr))
            self.assertIn("would wait forever on its own lock", r.stderr)

    def test_the_marker_names_the_held_mode(self):
        show = [PY, "-c", "import os; print(os.environ.get('FACTORY_GATE_HELD'))"]
        self.assertEqual(self.run_gate("--exclusive", *show).stdout, "exclusive\n")
        self.assertEqual(self.run_gate(*show).stdout, "slot\n")
        self.assertEqual(self.run_gate("--parallel", *show).stdout, "parallel\n")

    def test_without_the_kit_the_command_runs_bare(self):
        r = self.run_gate(PY, "-c", "raise SystemExit(6)", FACTORY_KIT=str(self.root / "nokit"))
        self.assertEqual(r.returncode, 6)
        self.assertFalse(self.cfg.timing_log.exists())


if __name__ == "__main__":
    unittest.main()
