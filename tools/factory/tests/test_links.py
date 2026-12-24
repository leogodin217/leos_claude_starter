"""The web address of a session: only from Claude Code's record of the very process and conversation the heartbeat is of. The records are
of the form that 2.1.358 writes; the process is this test's own."""

from __future__ import annotations

import json
import os
import unittest
from unittest import mock

from factory import links, state
from factory.tests._kit import Kit

ID = "session_011epqrsTUVwxyz"


class LinkTests(Kit):
    def setUp(self):
        super().setUp()
        self.records = self.root / "sessions"
        self.records.mkdir()
        p = mock.patch.object(links, "SESSIONS", self.records)
        p.start()
        self.addCleanup(p.stop)
        self.pid, self.started = os.getpid(), state.start_time(os.getpid())
        self.beat = {"session": "control-fin", "role": "control", "plan": "fin", "pid": self.pid, "pid_started": self.started, "session_id": "s-1",
                     "state": "idle", "at": 1.0}

    def record(self, **change) -> None:
        rec = {"pid": self.pid, "sessionId": "s-1", "procStart": self.started, "status": "idle", "bridgeSessionId": ID, **change}
        (self.records / f"{self.pid}.json").write_text(json.dumps(rec))

    def test_a_session_with_remote_control_on_has_its_address(self):
        self.record()
        self.assertEqual(links.of(self.beat), f"https://claude.ai/code/{ID}")

    def test_without_it_or_in_doubt_there_is_none(self):
        self.assertIsNone(links.of(self.beat), "no record")
        for change in ({"bridgeSessionId": None}, {"bridgeSessionId": ""}, {"bridgeSessionId": 5}, {"bridgeSessionId": "session_1/../x"}, {"bridgeSessionId": "cse_1"},
                       {"sessionId": "s-2"}, {"procStart": "1"}, {"pid": 1}):
            with self.subTest(change=change):
                self.record(**change)
                self.assertIsNone(links.of(self.beat))
        (self.records / f"{self.pid}.json").write_text("[1")
        self.assertIsNone(links.of(self.beat), "one that is being written")
        self.record()
        for change in ({"state": "ended"}, {"pid_started": "1"}, {"pid_started": None}, {"pid": None}, {"session_id": "s-2"}):
            with self.subTest(change=change):
                self.assertIsNone(links.of({**self.beat, **change}))
        self.assertIsNone(links.of(None))

    def test_the_variable_a_session_inherits_from_another_is_not_believed(self):
        self.record(bridgeSessionId=None)
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_BRIDGE_SESSION_ID": ID}):
            self.assertIsNone(links.of(self.beat))

    def test_status_gives_it_for_each_session_and_for_control(self):
        self.record()
        state.write_json(self.cfg.beats_dir / "control-fin.json", self.beat)
        state.write_json(self.cfg.beats_dir / "tst-a.json", {**self.beat, "session": "tst-a", "role": "worker", "session_id": "s-2"})
        (self.control / "status" / "tst-a.md").write_text("task: x\n")
        code, out = self.factory("status", "--json", "--all")
        self.assertEqual(code, 0, out)
        d = json.loads(out)
        self.assertEqual({s["name"]: s["link"] for s in d["sessions"]}, {"control-fin": f"https://claude.ai/code/{ID}", "tst-a": None})
        (plan,) = d["controlled"]
        self.assertEqual((plan["control"]["link"], [s["link"] for s in plan["sessions"]]), (f"https://claude.ai/code/{ID}", [None]))


if __name__ == "__main__":
    unittest.main()
