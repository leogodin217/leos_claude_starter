"""The note CLI's Obsidian timeout kills only what the call started (finding F1 of slice 2): the CLI's own
process group, by its PID, never a pattern that could reach another session's Obsidian call."""

from __future__ import annotations

import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from factory.tests.test_plan_fields import note_cli


def _alive(pid: int) -> bool:
    """Running and not a zombie."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


class ObsidianTimeoutTests(unittest.TestCase):
    def setUp(self):
        self.cli = note_cli()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, self.tmp, True)
        # A stand-in Obsidian.com that starts a grandchild, then hangs: what a CLI blocked by a dialog does.
        self.fake = self.tmp / "Obsidian.com"
        self.fake.write_text(f"#!/bin/bash\nsleep 60 &\necho $! > {self.tmp}/grandchild\necho $$ > {self.tmp}/child\n"
                             "sleep 60\n")
        self.fake.chmod(0o755)
        self.config = self.cli.Config(vault="V", obsidian_cli=self.fake, repo_root=None, vault_path=self.tmp,
                                      repo=None, repos_map={}, valid_areas=())

    def pid(self, name: str) -> int:
        return int((self.tmp / name).read_text())

    def test_a_timeout_kills_the_calls_process_group_and_nothing_else(self):
        # another session's Obsidian call, matching the patterns the handler used to pkill
        bystander = subprocess.Popen(["bash", "-c", "exec -a /init/Obsidian.com-bystander sleep 60"])
        self.addCleanup(bystander.wait)
        self.addCleanup(bystander.kill)
        with mock.patch.object(self.cli, "OBSIDIAN_TIMEOUT_S", 1):
            t0 = time.monotonic()
            with self.assertRaisesRegex(self.cli.PreflightError, "timed out after 1s and was killed"):
                self.cli.obsidian(self.config, "files", {"vault": "V"})
        self.assertLess(time.monotonic() - t0, 15, "the call does not wait for the grandchild")
        child, grandchild = self.pid("child"), self.pid("grandchild")
        deadline = time.monotonic() + 5
        while _alive(grandchild) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(_alive(child), "the CLI the call started is killed (and reaped)")
        self.assertFalse(_alive(grandchild), "what it spawned is killed with it")
        self.assertIsNone(bystander.poll(), "another process matching 'Obsidian' is left alone")

    def test_a_call_within_the_timeout_returns_its_output(self):
        self.fake.write_text("#!/bin/bash\necho \"out $*\"\necho err >&2\nexit 3\n")
        r = self.cli.obsidian(self.config, "files", {"vault": "V", "open": True, "quiet": False})
        self.assertEqual((r.stdout, r.stderr, r.returncode), ("out files vault=V open\n", "err\n", 3))


if __name__ == "__main__":
    unittest.main()
