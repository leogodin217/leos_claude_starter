"""The kit suite passes inside a factory session: the session's own variables do not reach the tests."""

from __future__ import annotations

import os
import subprocess
import sys
import unittest

from factory.tests._support import TOOLS

ROLE_READERS = ("factory.tests.test_factory.BeatTests", "factory.tests.test_reminder.ReminderTests")
"""The tests of the code that reads FACTORY_ROLE: state.identify and the reminder hook."""


class SessionEnvironmentTests(unittest.TestCase):
    def test_the_tests_that_depend_on_the_role_pass_in_a_worker_session(self):
        r = subprocess.run([sys.executable, "-m", "unittest", *ROLE_READERS], cwd=TOOLS, capture_output=True,
                           text=True, env={**os.environ, "FACTORY_ROLE": "worker"}, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
