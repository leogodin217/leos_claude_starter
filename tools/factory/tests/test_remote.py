"""`factory remote` end to end, with the other machine a folder of this one: the kit is copied there, its gate runs the command
at the commit, and output, exit code and timing line come back; what is refused, lost, cut off and stopped; what counts for a landing."""

from __future__ import annotations

import contextlib
import io
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

from factory import config, landing, remote, state, timing
from factory.tests._kit import Kit
from factory.tests._support import TOOLS

PY = sys.executable


class RemoteTests(Kit):
    extra_toml = Kit.extra_toml + """
        [[machines]]
        name = "other"
        ssh = "other-host"
        [machines.sync]
        composite = "echo synced > .synced"
        """

    def setUp(self):
        super().setUp()
        self.other = self.root / "other"
        self.other.mkdir()
        p = mock.patch.dict(os.environ, {"FAKE_REMOTE": str(self.other), "FACTORY_SESSION": "tst-a"})
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(remote, "RETRY_S", 0.2)
        p.start()
        self.addCleanup(p.stop)
        self.wt = self.worktree("composite", "sprint1")
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        os.chdir(self.wt)
        self.sha = self.git(self.wt, "rev-parse", "HEAD").strip()

    def remote(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        from factory import cli
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["remote", *argv])
        return code, out.getvalue(), err.getvalue()

    def run_py(self, code: str, *flags: str) -> tuple[int, str, str]:
        return self.remote("run", *flags, "--", PY, "-c", code)

    def lines(self) -> list[dict]:
        return timing.read(self.cfg.timing_log, fold=False)

    def only_run(self) -> str:
        (f,) = (self.cfg.state_dir / "remote").glob("*.json")
        return f.stem

    def test_it_runs_the_commit_there_and_everything_comes_back(self):
        code, out, err = self.run_py("import os; print(open('README').read(), os.path.exists('.synced'), os.getcwd()); print('é'); raise SystemExit(3)")
        self.assertEqual(code, 3, err)
        self.assertIn("x\n True", out)
        self.assertIn(str(self.other / ".factory" / "runs"), out)
        self.assertIn("é", out)
        (line,) = self.lines()
        self.assertEqual({k: line[k] for k in ("host", "exit", "commit", "repo", "branch", "worktree", "session", "mode")},
                         {"host": "other", "exit": 3, "commit": self.sha, "repo": "composite", "branch": "sprint1",
                          "worktree": str(self.wt), "session": "tst-a", "mode": "slot"})
        run = self.other / ".factory" / "runs" / self.only_run()
        self.assertFalse((run / "tree").exists(), "its files are removed")
        self.assertEqual(self.remote("wait", run.name)[:2], (3, out), "again, from the start")
        self.assertEqual(len(self.lines()), 1, "logged once")

    def test_a_subfolder_the_gates_flags_and_the_series_go_along(self):
        (self.wt / "sub").mkdir()
        (self.wt / "sub" / "f").write_text("here\n")
        self.git(self.wt, "add", "-A")
        self.git(self.wt, "commit", "-qm", "sub")
        os.chdir(self.wt / "sub")
        with mock.patch.dict(os.environ, {"GATE_SERIES": "make test"}):
            code, out, err = self.run_py("print(open('f').read())", "--exclusive")
        self.assertEqual((code, out), (0, "here\n\n"), err)
        self.assertEqual([(l["series"], l["mode"]) for l in self.lines()], [("make test", "exclusive")])

    def test_uncommitted_work_is_refused(self):
        (self.wt / "new").write_text("x")
        code, _, err = self.run_py("pass")
        self.assertEqual(code, 2)
        self.assertIn("1 file(s) here are not committed", err)
        self.assertEqual(list(self.other.iterdir()), [])

    def test_a_repo_without_sync_and_an_unknown_machine_are_refused(self):
        self.assertIn("no machine nope", self.remote("run", "--on", "nope", "--", "true")[2])
        os.chdir(self.worktree("forge", "sprint2"))
        code, _, err = self.run_py("pass")
        self.assertEqual(code, 2)
        self.assertIn("no sync command for forge", err)

    def test_a_machine_that_is_off_starts_nothing_and_says_so(self):
        (self.other / "down").touch()
        code, _, err = self.run_py("pass")
        self.assertEqual(code, remote.NOT_STARTED)
        self.assertIn("NOT STARTED on other: ssh: connect to host other port 22: No route to host. Run it here instead", err)
        self.assertEqual(self.lines(), [])
        code, out, _ = self.remote("status")
        self.assertEqual(code, 1)
        self.assertIn("other: NOT REACHABLE", out)

    def test_a_failed_sync_starts_nothing(self):
        self.cfg_path.write_text(self.cfg_path.read_text().replace("echo synced > .synced", "echo no such package; exit 4"))
        code, out, err = self.run_py("print('never')")
        self.assertEqual(code, remote.NOT_STARTED)
        self.assertIn("no such package", out)
        self.assertNotIn("never", out)
        self.assertIn("exited 4", err)
        self.assertEqual(self.lines(), [])

    def test_a_broken_connection_is_picked_up_without_a_gap(self):
        self.run_py("pass")  # the kit is there now, so that the cut falls into the run
        (self.other / "cut").touch()
        code, out, err = self.run_py("import time\nfor i in range(30): print(i, flush=True); time.sleep(0.1)")
        self.assertFalse((self.other / "cut").exists())
        self.assertEqual((code, out.split()), (0, [str(i) for i in range(30)]), err)

    def test_no_contact_is_neither_pass_nor_failure_and_can_be_waited_for(self):
        self.run_py("pass")
        first = self.only_run()
        with mock.patch.object(remote, "PATIENCE_S", 0.5), mock.patch.object(remote, "_ssh", self.goes_down_after_start()):
            code, _, err = self.run_py("import time; time.sleep(2); print('end')")
        self.assertEqual(code, remote.STILL_RUNS)
        self.assertIn("NO CONTACT with other", err)
        self.assertEqual(len(self.lines()), 1)
        (self.other / "down").unlink()
        (second,) = {f.stem for f in (self.cfg.state_dir / "remote").glob("*.json")} - {first}
        self.assertEqual(self.remote("wait", second)[:2], (0, "end\n"))
        self.assertEqual(len(self.lines()), 2)

    def goes_down_after_start(self):
        real = remote._ssh

        def ssh(m, command, **kw):
            out = real(m, command, **kw)
            if command.endswith("remote_side start"):
                (self.other / "down").touch()
            return out
        return ssh

    def start_in_background(self, code: str) -> tuple[subprocess.Popen, dict]:
        p = subprocess.Popen([PY, "-m", "factory", "remote", "run", "--", PY, "-c", code], cwd=self.wt, text=True,
                             env={**os.environ, "PYTHONPATH": str(TOOLS), "FACTORY_CONFIG": str(self.cfg_path)},
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(p.stderr.close)
        self.addCleanup(p.stdout.close)
        self.assertEqual(p.stdout.readline(), "up\n")
        return p, json.loads(self.remote("status", "--json")[1])[0]["runs"][0]

    def test_status_names_the_run_and_stopping_here_stops_it_there(self):
        p, r = self.start_in_background("import time, os; print('up', flush=True); time.sleep(60)")
        self.assertEqual((r["repo"], r["sha"], r["session"]), ("composite", self.sha, "tst-a"))
        self.assertIn("up, 1 run(s) of ours running or waiting; its passes do not count for a landing", self.remote("status")[1])
        p.send_signal(signal.SIGTERM)
        self.assertEqual(p.wait(30), 130)
        self.assertEqual(json.loads(self.remote("status", "--json")[1])[0]["runs"], [])
        self.assertEqual([l for l in self.lines() if l["exit"] == 0], [])

    def test_a_run_whose_machine_went_down_is_lost(self):
        p, r = self.start_in_background("import time; print('up', flush=True); time.sleep(60)")
        st = state.read_json(self.other / ".factory" / "runs" / r["id"] / "state.json")
        os.killpg(st["pid"], signal.SIGKILL)
        self.assertEqual(p.wait(30), remote.LOST)
        self.assertIn("Neither a pass nor a failure", p.stderr.read())
        self.assertEqual(self.lines(), [])

    def test_a_pass_there_lands_only_when_the_machine_may(self):
        with mock.patch.dict(os.environ, {"GATE_SERIES": "make test"}):
            self.assertEqual(self.run_py("pass")[0], 0)
        found = lambda cfg: landing.passing_run(cfg.timing_log, "make test", self.sha, cfg.machines)
        self.assertIsNone(found(self.cfg))
        self.cfg_path.write_text(self.cfg_path.read_text().replace('ssh = "other-host"', 'ssh = "other-host"\nlands = true'))
        run = found(config.load(self.cfg_path))
        self.assertTrue(landing.describe_run("make test", run).endswith(", on other"))

    def test_times_of_two_machines_are_two_series(self):
        line = {"kind": "run", "repo": "composite", "series": "make test", "command": "make test", "mode": "parallel", "exit": 0}
        rows = timing.report_rows([{**line, "start": 1, "wall_s": 100}, {**line, "start": 2, "wall_s": 200, "host": "other"}], 7, 20)
        self.assertEqual([(r["series"], r["points"], r["drift"]) for r in rows],
                         [("make test", 0, False), ("make test @other", 0, False)])

    def test_the_config_is_checked(self):
        good = self.cfg_path.read_text()
        for old, new in (('ssh = "other-host"\n', ""), ('ssh = "other-host"', 'ssh = "-oProxyCommand=x"'),
                         ('ssh = "other-host"', 'ssh = "h"\nlands = "yes"'), ('composite = "echo synced > .synced"', "composite = 1")):
            with self.subTest(new=new):
                self.assertIn(old, good)
                self.cfg_path.write_text(good.replace(old, new))
                with self.assertRaisesRegex(config.ConfigError, "machines"):
                    config.load(self.cfg_path)
