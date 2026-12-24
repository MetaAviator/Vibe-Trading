"""Offline acceptance for both exits, with the same calendar as the decision review."""

import json
import subprocess
import sys
from unittest import TestCase

from maintenance.journal.examples.replay_run_demo import (
    CALENDAR_SHA256, DECISION_SHA256, INPUTS, REVIEWS, _compare_runs, _verified_demo_runs,
)


class CalendarSummaryTests(TestCase):
    def summarize(self, name, pin):
        return subprocess.run([
            sys.executable, "-BS", "-m", "maintenance.journal.replay_session_calendar",
            str(INPUTS / f"{name}.json"), "--summarize",
            "--expected-decision-sha256", DECISION_SHA256, "--expected-review-sha256", REVIEWS[name],
            "--snapshot", str(INPUTS / "snapshot.json"), "--session-calendar", str(INPUTS / "session-calendar.json"),
            "--expected-calendar-sha256", pin,
        ], capture_output=True, check=False)

    def test_cli_and_demo_match_for_both_exits(self):
        runs = _verified_demo_runs()
        for name, summary in runs.items():
            result = self.summarize(name, CALENDAR_SHA256)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), summary)
            self.assertTrue(summary["source"]["session_calendar_verified"])
            self.assertEqual(summary["session_calendar"]["sha256"], CALENDAR_SHA256)
        compared = _compare_runs(runs)
        self.assertEqual(compared["exit"]["realized_pnl_usd"], "38.25")
        self.assertEqual(compared["hold"]["marked_pnl_usd"], "72.00")
        self.assertEqual(compared["hold_minus_exit_usd"], "33.75")

    def test_wrong_pin_emits_no_summary(self):
        result = self.summarize("manual", "0" * 64)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"session calendar SHA256", result.stderr)

    def test_missing_or_different_calendar_blocks_difference(self):
        runs = _verified_demo_runs()
        runs["manual"]["session_calendar"]["sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "session calendar"):
            _compare_runs(runs)
        del runs["manual"]["session_calendar"]
        with self.assertRaisesRegex(ValueError, "session calendar"):
            _compare_runs(runs)
