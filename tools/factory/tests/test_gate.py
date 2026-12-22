"""The gate's load rules (full use, quiet) and the crash re-run, on a copy of the real gate with fake commands."""

from __future__ import annotations

import contextlib
import io
import os
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path

from factory import cli, state
from factory.tests._support import GateProject

PY = sys.executable
WORKERS = "import os; print(os.environ.get('PYTEST_XDIST_AUTO_NUM_WORKERS'))"
ADJ = "print(open('/proc/self/oom_score_adj').read().strip())"


class LoadTests(GateProject):
    def suite(self, name: str, *mode, **env):
        """A gate run that marks its start, then runs until `release(name)`."""
        code = (f"import os, time; open('{name}.started', 'w').write(os.environ.get('PYTEST_XDIST_AUTO_NUM_WORKERS', 'all'))\n"
                f"while not os.path.exists('{name}.go'): time.sleep(0.02)")
        mode = ["--parallel"] if not mode else [] if mode == ([],) else list(mode)
        return self.start_gate(*mode, PY, "-c", code, **env)

    def started(self, name: str, within: float = 8) -> bool:
        deadline = time.time() + within
        while time.time() < deadline:
            if (self.root / f"{name}.started").exists():
                return True
            time.sleep(0.02)
        return False

    def release(self, name: str) -> None:
        (self.root / f"{name}.go").touch()

    def factory(self, *args) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["--config", str(self.cfg_path), *args]), 0)
        return out.getvalue()

    def test_parallel_suites_run_side_by_side(self):
        a, b = self.suite("a"), self.suite("b")
        self.assertTrue(self.started("a") and self.started("b"), "both are running: neither was released")
        self.assertIsNone(a.poll())
        self.assertIsNone(b.poll())

    def test_quiet_admits_one_parallel_suite_at_a_time_beside_serial_runs(self):
        state.set_quiet(True)
        a = self.suite("a")
        self.assertTrue(self.started("a"))
        self.suite("b")
        self.assertEqual(self.run_gate(PY, "-c", "print('serial')").stdout, "serial\n")
        self.assertFalse(self.started("b", within=3), "the second quiet suite waits")
        self.release("a")
        self.assertEqual(a.wait(timeout=20), 0)
        self.assertTrue(self.started("b"), "and runs when the first has ended")

    def test_a_quiet_suite_waits_for_one_started_at_full_use(self):
        self.suite("full")
        self.assertTrue(self.started("full"))
        state.set_quiet(True)
        self.suite("b")
        self.assertFalse(self.started("b", within=3))
        self.release("full")
        self.assertTrue(self.started("b"))

    def test_quiet_suites_enter_one_by_one(self):
        fd = self.hold(self.locks / "gateq.lock")  # another quiet suite, between its two steps on gatep.lock
        self.suite("full")
        self.assertTrue(self.started("full"), "full use does not look at gateq.lock")
        self.release("full")
        state.set_quiet(True)
        self.suite("b")
        self.assertFalse(self.started("b", within=3))
        os.close(fd)
        self.assertTrue(self.started("b"))

    def test_go_admits_a_waiting_suite_at_once_and_at_full_width(self):
        state.set_quiet(True)
        a = self.suite("a")
        self.assertTrue(self.started("a"))
        self.suite("b")
        self.assertFalse(self.started("b", within=1))
        state.set_quiet(False)
        self.assertTrue(self.started("b"), "it does not wait for the quiet suite to end")
        self.assertIsNone(a.poll())
        self.assertEqual([(self.root / f"{n}.started").read_text() for n in "ab"], ["6", "all"])

    def test_quiet_caps_auto_workers(self):
        self.assertEqual(self.run_gate("--parallel", PY, "-c", WORKERS).stdout, "None\n")
        state.set_quiet(True)
        for mode in (["--parallel"], ["--exclusive"], []):
            r = self.run_gate(*mode, PY, "-c", WORKERS)
            self.assertEqual(r.stdout, "6\n", mode)
            self.assertIn("gate: quiet is on", r.stderr)
        for preset, want in (("4", "4"), ("12", "6")):
            r = self.run_gate("--parallel", PY, "-c", WORKERS, PYTEST_XDIST_AUTO_NUM_WORKERS=preset)
            self.assertEqual(r.stdout, f"{want}\n", "quiet lowers a preset, never raises it")
        self.assertEqual([l["auto_workers"] for l in self.lines()], [None, "6", "6", "6", "4", "6"])

    def test_the_quiet_command_switches_the_gate_and_shows_in_status(self):
        self.assertIn("machine: full use", self.factory("status", "--no-screens"))
        self.assertIn("QUIET", self.factory("quiet", "on"))
        self.assertEqual(self.run_gate("--parallel", PY, "-c", WORKERS).stdout, "6\n")
        os.utime(self.quiet, (time.time() - 1800,) * 2)
        self.factory("quiet", "on")
        self.assertIn("QUIET for 30m", self.factory("quiet"), "a second `on` keeps the first one's time")
        self.assertIn("QUIET for 30m", self.factory("status", "--no-screens"))
        self.assertIn("full use", self.factory("quiet", "off"))
        self.assertEqual(self.run_gate("--parallel", PY, "-c", WORKERS).stdout, "None\n")

    def queued(self, n: int, within: float = 8) -> None:
        """Wait until `n` runs hold a ticket in the line."""
        deadline = time.time() + within
        while time.time() < deadline:
            if len(self.tickets()) == n:
                return
            time.sleep(0.02)
        self.fail(f"{n} tickets expected, found {self.tickets()}")

    def tickets(self) -> list[str]:
        line = self.locks / "gate.line"
        return sorted(f.name for f in line.iterdir() if not f.name.startswith(".")) if line.exists() else []

    def test_a_suite_queued_before_an_exclusive_run_goes_first(self):
        self.suite("x1", "--exclusive")
        self.assertTrue(self.started("x1"))
        self.suite("s")
        self.queued(1)
        self.suite("x2", "--exclusive")
        self.queued(2)
        self.release("x1")
        self.assertTrue(self.started("s"))
        self.assertFalse(self.started("x2", within=2), "the second exclusive run waits for the suite")
        self.release("s")
        self.assertTrue(self.started("x2"))
        self.assertEqual(self.tickets(), [])

    def test_a_later_run_does_not_pass_an_earlier_one_that_waits(self):
        self.suite("a")
        self.assertTrue(self.started("a"))
        self.suite("x", "--exclusive")
        self.queued(1)
        self.suite("serial", [])
        self.queued(2)
        self.assertFalse(self.started("serial", within=2), "two slots are free, but the exclusive run came first")
        self.release("a")
        self.assertTrue(self.started("x"))
        self.assertFalse(self.started("serial", within=1))
        self.release("x")
        self.assertTrue(self.started("serial"))

    def test_a_killed_waiter_leaves_nothing_in_the_line(self):
        self.suite("x", "--exclusive")
        self.assertTrue(self.started("x"))
        dead = self.suite("dead", "--exclusive")
        self.queued(1)
        os.killpg(dead.pid, signal.SIGKILL)
        dead.wait()
        self.suite("s")
        deadline = time.time() + 8
        while self.tickets() != ["2.parallel"] and time.time() < deadline:
            time.sleep(0.02)
        self.assertEqual(self.tickets(), ["2.parallel"], "the run behind drops the dead ticket")
        self.release("x")
        self.assertTrue(self.started("s"))
        self.assertFalse(self.started("dead", within=0.5))
        self.assertEqual(self.tickets(), [])

    def test_quiet_suites_go_in_turn_and_serial_runs_pass_them(self):
        state.set_quiet(True)
        self.suite("a")
        self.assertTrue(self.started("a"))
        self.suite("b")
        self.queued(1)
        self.suite("c")
        self.queued(2)
        self.suite("serial", [])
        self.assertTrue(self.started("serial"), "only quiet's one-suite rule holds b and c back")
        self.release("a")
        self.assertTrue(self.started("b"))
        self.assertFalse(self.started("c", within=2))
        self.release("b")
        self.assertTrue(self.started("c"))

    def test_a_nested_run_does_not_queue_behind_runs_waiting_for_its_parent(self):
        inner = f"{self.gate} {PY} -c \"open('inner.started', 'w')\""
        outer = (f"import subprocess, time; open('outer.started', 'w')\n"
                 f"while not __import__('os').path.exists('outer.go'): time.sleep(0.02)\n"
                 f"subprocess.run({inner!r}, shell=True, check=True)")
        p = self.start_gate("--exclusive", PY, "-c", outer)
        self.assertTrue(self.started("outer"))
        self.suite("s")
        self.queued(1)
        self.release("outer")
        self.assertTrue(self.started("inner"))
        self.assertEqual(p.wait(timeout=20), 0)
        self.assertTrue(self.started("s"))

    def test_each_slot_has_its_own_oom_score(self):
        if int(Path("/proc/self/oom_score_adj").read_text()) > 500:
            self.skipTest("an unprivileged process cannot lower its oom_score_adj")
        self.assertEqual(self.run_gate(PY, "-c", ADJ).stdout, "501\n")
        self.hold(self.locks / "gate.lock")
        self.assertEqual(self.run_gate("--parallel", PY, "-c", ADJ).stdout, "502\n")
        self.hold(self.locks / "gate2.lock")
        self.assertEqual(self.run_gate(PY, "-c", ADJ).stdout, "503\n")


CRASHED = """\
worker 'gw1' crashed while running 'tests/test_x.py::test_a'
=========================== short test summary info ============================
FAILED tests/test_x.py::test_a - worker 'gw1' crashed while running 'tests/te...
========================= 1 failed, 8 passed in 0.49s ==========================
"""
ONE_REAL = CRASHED.replace("1 failed, 8 passed", "2 failed, 7 passed")


class CrashTests(GateProject):
    """The fake command counts its runs in `runs`; its first run ends as told, a later one passes."""

    def command(self, end: str, text: str = "", oom: str | None = None) -> list[str]:
        """`end`: the first run's last statement. `oom`: "own" logs an OOM kill of this run, else of that score."""
        script = self.root / "cmd.py"
        script.write_text(f"""
import os, signal, sys
with open("runs", "a") as f: f.write("x")
if len(open("runs").read()) > 1 and not os.path.exists("always"):
    print("second run"); sys.exit(0)
print({text!r}, end="", flush=True)
oom = {oom!r}
if oom:
    adj = open("/proc/self/oom_score_adj").read().strip() if oom == "own" else oom
    with open(os.environ["FACTORY_KMSG"], "a") as f:
        f.write(f"3,9,9,-;Out of memory: Killed process 4641 (python) total-vm:20037508kB, anon-rss:13696152kB, "
                f"file-rss:0kB, shmem-rss:0kB, UID:1000 pgtables:30636kB oom_score_adj:{{adj}}\\n")
{end}
""")
        return [PY, str(script)]

    def runs(self) -> int:
        return len((self.root / "runs").read_text())

    def test_a_run_killed_for_memory_is_run_once_more(self):
        kill = "os.kill(os.getpid(), signal.SIGKILL)"
        for name, cmd in (("killed itself, no kernel record", self.command(kill)),
                          ("exit 137 from a shell", self.command("sys.exit(137)"))):
            with self.subTest(name):
                (self.root / "runs").unlink(missing_ok=True)
                r = self.run_gate(*cmd)
                self.assertEqual((r.returncode, self.runs()), (0, 2), r.stderr)
                self.assertIn("gate: killed for memory (exit 137)", r.stderr)

    def test_the_kernel_log_finds_a_kill_make_reports_as_exit_2(self):
        r = self.run_gate(*self.command("sys.exit(2)", oom="own"))
        self.assertEqual((r.returncode, self.runs(), r.stdout), (0, 2, "second run\n"))
        self.assertIn("the kernel's OOM killer killed python at 13.1 GiB", r.stderr)

    def test_an_xdist_worker_killed_for_memory_is_a_crash(self):
        r = self.run_gate("--parallel", *self.command("sys.exit(1)", CRASHED, oom="own"))
        self.assertEqual((r.returncode, self.runs()), (0, 2))
        self.assertEqual(r.stdout, CRASHED + "second run\n", "both runs' output passes through unchanged")

    def test_a_second_crash_stands(self):
        (self.root / "always").touch()
        r = self.run_gate(*self.command("sys.exit(137)"))
        self.assertEqual((r.returncode, self.runs()), (137, 2))
        self.assertIn("not run a third time", r.stderr)

    def test_failures_and_stops_are_not_run_again(self):
        real = "=== 1 failed, 8 passed in 0.49s ===\n"
        for name, end, text, oom, code in (
                ("a test failure", "sys.exit(1)", real, None, 1),
                ("a real failure beside a killed worker", "sys.exit(1)", ONE_REAL, "own", 1),
                ("a real failure, coloured", "sys.exit(1)", "\x1b[31m\x1b[1m2 failed\x1b[0m, 3 errors\x1b[31m in 1.2s\x1b[0m\n", "own", 1),
                ("a worker that crashed by itself", "sys.exit(1)", CRASHED, None, 1),
                ("another run's OOM kill", "sys.exit(1)", "", "777", 1),
                ("an ungated process's OOM kill", "sys.exit(1)", "", "0", 1),
                ("a usage error", "sys.exit(4)", "", None, 4),
                ("SIGTERM", "os.kill(os.getpid(), signal.SIGTERM)", "", "own", 143)):
            with self.subTest(name):
                (self.root / "runs").unlink(missing_ok=True)
                r = self.run_gate(*self.command(end, text, oom))
                self.assertEqual((r.returncode, self.runs()), (code, 1), r.stderr)
                self.assertNotIn("once more", r.stderr)

    def test_a_timeout_s_own_kill_is_not_a_crash(self):
        r = self.run_gate("timeout", "-s", "KILL", "5", *self.command("sys.exit(137)"))
        self.assertEqual((r.returncode, self.runs()), (137, 1))
        (self.root / "runs").unlink()
        r = self.run_gate("timeout", "20", *self.command("sys.exit(137)", oom="own"))
        self.assertEqual((r.returncode, self.runs()), (0, 2), "the kernel's record still counts")

    def stop(self, kill) -> None:
        """Start a run that ends in 137 when told to stop; stop it with `kill(gate, wrapper pid)`."""
        wait = ("signal.signal(signal.SIGTERM, lambda *_: os._exit(137)); open('up', 'w').write(str(os.getppid()))\n"
                "import time\nwhile True: time.sleep(0.02); os.path.exists('die') and os._exit(137)")
        p = self.start_gate(*self.command(wait))
        deadline = time.time() + 10
        while not ((self.root / "up").exists() and (self.root / "up").read_text()) and time.time() < deadline:
            time.sleep(0.02)
        wrapper = int((self.root / "up").read_text())
        kill(p, wrapper)
        deadline = time.time() + 10
        while not self.lines() and time.time() < deadline:
            time.sleep(0.05)
        time.sleep(0.5)
        self.assertEqual([(l["exit"], l["crash"]) for l in self.lines()], [(137, None)])
        self.assertEqual(self.runs(), 1)

    def test_a_run_stopped_through_the_wrapper_is_not_run_again(self):
        self.stop(lambda p, wrapper: os.kill(wrapper, signal.SIGTERM))

    def test_a_run_whose_gate_is_gone_is_not_run_again(self):
        def kill(p, wrapper):
            p.kill()
            p.wait()
            (self.root / "die").touch()
        self.stop(kill)

    def test_the_log_has_the_crash_and_the_re_run_as_two_lines(self):
        self.run_gate(*self.command("sys.exit(2)", oom="own"), FACTORY_TIMING_ID="abc")
        crash, rerun = self.lines()
        self.assertEqual((crash["id"], crash["exit"], crash["rerun_of"]), ("abc-crash", 2, None))
        self.assertIn("OOM killer", crash["crash"])
        self.assertEqual((rerun["id"], rerun["exit"], rerun["rerun_of"], rerun["crash"]), ("abc", 0, "abc-crash", None))
        self.assertLessEqual(crash["end"], rerun["start"])

    def test_output_order_is_kept_when_both_streams_go_to_one_file(self):
        code = "import os\nfor i in range(200): os.write(1 + i % 2, b'%d\\n' % i)"
        out = self.root / "out.txt"
        with open(out, "w") as fh:
            subprocess.run([str(self.gate), PY, "-c", code], env=self.env(), cwd=self.root, stdout=fh,
                           stderr=subprocess.STDOUT, timeout=60, check=True)
        self.assertEqual(out.read_text().split(), [str(i) for i in range(200)])

    def test_a_process_left_behind_does_not_hold_the_gate(self):
        for noise, limit in (("time.sleep(20)", 4), ("[(print('x', flush=True), time.sleep(0.1)) for _ in range(200)]", 12)):
            left = f"import time; {noise}"
            t0 = time.time()
            with open(self.root / "o", "w") as fh:
                r = subprocess.run([str(self.gate), PY, "-c",
                                    f"import subprocess, sys; subprocess.Popen([sys.executable, '-c', {left!r}], stderr=subprocess.DEVNULL); print('done')"],
                                   env=self.env(), cwd=self.root, stdout=fh, timeout=60)
            self.assertEqual(r.returncode, 0)
            self.assertLess(time.time() - t0, limit)
            self.assertIn("done", (self.root / "o").read_text())

    def test_an_unreadable_kernel_log_leaves_a_trace_and_exit_137(self):
        r = self.run_gate(*self.command("sys.exit(137)"), FACTORY_KMSG=str(self.root / "none"))
        self.assertEqual((r.returncode, self.runs()), (0, 2))
        self.assertIn("gate kernel log", self.errors.read_text())


if __name__ == "__main__":
    unittest.main()
