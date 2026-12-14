"""Signals: open, update, close; the metric rules; triage."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from factory import signals
from factory.signals import SEVERE, WARN, Observation, Params, Point


def pts(values, ok=True, start=1):
    return [{"night": f"n{i:02d}", "value": v, "ok": ok} for i, v in enumerate(values, start)]


class EvaluateTests(unittest.TestCase):
    prm = Params(window=7, min_points=3, drift_pct=20, persist=3, large_pct=50, floor_wall_s=2)

    def test_learning_until_enough_points(self):
        self.assertEqual(signals.evaluate(pts([100, 100, 300]), "wall_s", self.prm, None)["verdict"], "learning")

    def test_a_large_rise_flags_at_once_as_severe(self):
        v = signals.evaluate(pts([100, 100, 100, 160]), "wall_s", self.prm, None)
        self.assertEqual((v["verdict"], v["severity"], v["reference"]), ("flag", SEVERE, 100))

    def test_a_drift_flags_only_when_it_persists(self):
        self.assertEqual(signals.evaluate(pts([100] * 4 + [130, 130]), "wall_s", self.prm, None)["verdict"], "ok")
        v = signals.evaluate(pts([100] * 4 + [130, 130, 130]), "wall_s", self.prm, None)
        self.assertEqual((v["verdict"], v["severity"]), ("flag", WARN))
        self.assertEqual(signals.evaluate(pts([100] * 4 + [130, 110, 130]), "wall_s", self.prm, None)["verdict"], "ok")

    def test_moves_under_the_floor_never_count(self):
        v = signals.evaluate(pts([1.0, 1.0, 1.0, 2.5]), "wall_s", self.prm, None)  # +150% but +1.5 s
        self.assertEqual(v["verdict"], "ok")
        v = signals.evaluate(pts([100e3, 100e3, 100e3, 160e3]), "peak_kb", self.prm, None)  # +60 MB < 64 MB
        self.assertEqual(v["verdict"], "ok")

    def test_falls_never_flag_and_failed_points_stay_out(self):
        self.assertEqual(signals.evaluate(pts([100, 100, 100, 10]), "wall_s", self.prm, None)["verdict"], "ok")
        p = pts([100, 100, 100]) + [{"night": "n9", "value": 5, "ok": False}] + [{"night": "n10", "value": 102, "ok": True}]
        self.assertEqual(signals.evaluate(p, "wall_s", self.prm, None)["verdict"], "ok")
        self.assertEqual(signals.evaluate(p[:4], "wall_s", self.prm, None)["verdict"], "failed")

    def test_an_open_signal_is_judged_against_its_frozen_reference(self):
        # the rolling median has caught up with the regression, the frozen reference has not
        p = pts([100] * 3 + [130] * 7)
        self.assertEqual(signals.evaluate(p, "wall_s", self.prm, None)["verdict"], "ok")
        self.assertEqual(signals.evaluate(p, "wall_s", self.prm, 100)["verdict"], "flag")
        self.assertEqual(signals.evaluate(p + pts([105], start=20), "wall_s", self.prm, 100)["verdict"], "ok")

    def test_coverage_drop(self):
        self.assertEqual(signals.evaluate(pts([99.0, 99.1, 99.0, 98.4]), "coverage_pct", self.prm, None)["verdict"], "flag")
        self.assertEqual(signals.evaluate(pts([99.0, 99.1, 99.0, 98.8]), "coverage_pct", self.prm, None)["verdict"], "ok")


class StoreTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = Path(self._tmp.name)
        self.prm = Params(window=7, min_points=3, drift_pct=20, persist=3, large_pct=50, floor_wall_s=2)

    def obs(self, subject="t::a", fp=None, accept=None):
        return Observation("forge", "cov", subject, SEVERE, "correctness", f"fails: {subject}", "detail",
                           fingerprint=fp, accept=accept)

    def night(self, n, observations=(), points=(), complete=(("forge", "cov"),)):
        return signals.reconcile(self.store, n, list(observations), list(points), set(complete), self.prm)

    def one(self):
        (s,) = signals.load_all(self.store)
        return s

    def test_open_update_close(self):
        r = self.night("n1", [self.obs()])
        self.assertEqual(len(r["opened"]), 1)
        self.night("n2", [self.obs()])
        s = self.one()
        self.assertEqual((s["state"], s["nights"], s["first_night"], s["last_night"]), ("open", 2, "n1", "n2"))
        self.assertEqual(len(signals.untriaged(self.store)), 1)
        r = self.night("n3")
        self.assertEqual(len(r["closed"]), 1)
        self.assertEqual((self.one()["state"], self.one()["closed"]["night"]), ("closed", "n3"))
        self.night("n4", [self.obs()])
        self.assertEqual((self.one()["state"], self.one()["occurrences"]), ("open", 2))

    def test_a_check_that_did_not_finish_closes_nothing(self):
        self.night("n1", [self.obs()])
        self.night("n2", complete=())
        self.assertEqual(self.one()["state"], "open")

    def test_one_signal_per_subject(self):
        self.night("n1", [self.obs("a"), self.obs("b")])
        self.night("n2", [self.obs("a"), self.obs("b")])
        self.assertEqual(len(signals.load_all(self.store)), 2)

    def test_dismissal_keeps_its_reason_and_a_changed_fingerprint_reopens(self):
        self.night("n1", [self.obs(fp="x")])
        sid = self.one()["id"]
        with self.assertRaises(signals.TriageError):
            signals.triage(self.store, sid, "dismissed")
        signals.triage(self.store, sid[-8:], "dismissed", reason="known, PR #12")
        self.night("n2", [self.obs(fp="x")])
        s = self.one()
        self.assertEqual((s["state"], s["triage"]["reason"]), ("dismissed", "known, PR #12"))
        self.night("n3", [self.obs(fp="y")])
        self.assertEqual(self.one()["state"], "open")
        self.assertEqual(self.one()["triage"]["reason"], "known, PR #12")

    def test_a_dismissed_problem_that_returns_after_going_away_is_untriaged(self):
        self.night("n1", [self.obs()])
        signals.triage(self.store, self.one()["id"], "dismissed", reason="flaky")
        self.night("n2")
        self.assertEqual(self.one()["state"], "closed")
        self.night("n3", [self.obs()])
        self.assertEqual(self.one()["state"], "open")

    def test_promote_needs_a_note_and_watch_is_triaged(self):
        self.night("n1", [self.obs("a"), self.obs("b")])
        a, b = signals.load_all(self.store)
        with self.assertRaises(signals.TriageError):
            signals.triage(self.store, a["id"], "promoted")
        signals.triage(self.store, a["id"], "promoted", note="nightly-finding-x")
        signals.triage(self.store, b["id"], "watched")
        self.assertEqual(signals.untriaged(self.store), [])
        self.assertEqual(signals.get(self.store, a["id"])["triage"]["note"], "nightly-finding-x")

    def test_dismissal_accepts_the_record_into_the_baseline(self):
        src, dst = self.store / "nights" / "rec.json", self.store / "baselines" / "rec.json"
        src.parent.mkdir()
        src.write_text('{"new": 1}')
        self.night("n1", [self.obs(accept={"copy": [str(src), str(dst)]})])
        signals.triage(self.store, self.one()["id"], "dismissed", reason="cause named in PR #3")
        self.assertEqual(json.loads(dst.read_text()), {"new": 1})

    def test_accept_refuses_paths_outside_the_store(self):
        with self.assertRaises(signals.TriageError):
            signals._accept(self.store, {"remove": "/etc/hostname"})

    def wall(self, n, v, ok=True):
        return Point("forge", "ci", "check", "wall_s", v, ok)

    def test_timing_signal_opens_persists_and_closes_against_its_reference(self):
        for i, v in enumerate([100, 100, 100, 100, 130, 130], 1):
            self.night(f"n{i:02d}", points=[self.wall(i, v)], complete=())
        self.assertEqual(signals.load_all(self.store), [])
        self.night("n07", points=[self.wall(7, 130)], complete=())
        s = self.one()
        self.assertEqual((s["state"], s["cls"], s["severity"], s["reference"]), ("open", "timing", WARN, 100))
        for i in range(8, 14):  # the median catches up; the frozen reference does not
            self.night(f"n{i:02d}", points=[self.wall(i, 130)], complete=())
        self.assertEqual(self.one()["state"], "open")
        self.night("n14", points=[self.wall(14, 104)], complete=())
        self.assertEqual(self.one()["state"], "closed")

    def test_a_dismissed_timing_signal_restarts_the_median(self):
        for i, v in enumerate([100, 100, 100, 200], 1):
            self.night(f"n{i:02d}", points=[self.wall(i, v)], complete=())
        s = self.one()
        self.assertEqual((s["severity"], s["state"]), (SEVERE, "open"))
        signals.triage(self.store, s["id"], "dismissed", reason="PR #9 adds a step: the new normal")
        for i in range(5, 9):
            self.night(f"n{i:02d}", points=[self.wall(i, 200)], complete=())
        self.assertEqual(self.one()["state"], "dismissed")  # against the median since n04: 200
        self.night("n09", points=[self.wall(9, 400)], complete=())
        self.assertEqual(self.one()["state"], "open")


if __name__ == "__main__":
    unittest.main()
