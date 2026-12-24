"""Check scoring against an independent calendar, even when the replay agrees with a gap."""

from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from maintenance.journal.examples.build_decision_card_practice import _CASES, _exercise
from maintenance.journal.replay_session_calendar import verify_review_calendar
from maintenance.journal.replay_decision_card import review_card, summarize, template


# Keep the expected sessions independent of the dates used to generate fills.
SESSIONS = ("2025-04-07", "2025-04-08", "2025-04-09", "2025-04-10")
CALENDAR = json.dumps(SESSIONS).encode()
PIN = sha256(CALENDAR).hexdigest()


class DecisionCardGapTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "calendar.json").write_bytes(CALENDAR)

    def replay(self, dates, action):
        # Rebuild snapshot, decision, fills and review together. A stale hash
        # would only test evidence integrity, not missing-session detection.
        case = deepcopy(_CASES["first"])
        for bar, day in zip(case.snapshot["bars"], dates, strict=True):
            bar["time"] = day
        decision, reveal = _exercise(replace(case, calendar=dates))
        card = template(decision)
        card["source"].update(reference="Synthetic case", takeaway="Exit after a first-close trigger.")
        card_bytes = json.dumps(card).encode()
        with ZipFile(BytesIO(reveal)) as archive:
            snapshot = archive.read("snapshot.json")
            review = archive.read(action + ".json")
        pins = dict(expected_card_sha256=sha256(card_bytes).hexdigest(),
                    expected_review_sha256=sha256(review).hexdigest(), expected_calendar_sha256=PIN)
        result = review_card(card_bytes, review, snapshot, session_calendar=CALENDAR, **pins)
        summary_args = dict(
            expected_decision_sha256=sha256(decision).hexdigest(), expected_review_sha256=pins["expected_review_sha256"],
            session_calendar=CALENDAR, expected_calendar_sha256=PIN, snapshot=snapshot, run_summary=True,
        )
        if dates == SESSIONS[:3]:
            summary = verify_review_calendar(review, **summary_args)
            self.assertEqual(summary["result"]["simulation"]["pnl_cents"], result["simulated_pnl"]["pnl_cents"])
            self.assertEqual(summary["session_calendar"]["sha256"], result["session_calendar"]["sha256"])
        else:
            with self.assertRaisesRegex(ValueError, "expected trading session"):
                verify_review_calendar(review, **summary_args)
        row = dict(session_calendar="calendar.json", **pins)
        for name, data in (("card", card_bytes), ("snapshot", snapshot), ("review", review)):
            row[name] = f"{dates[-2]}-{dates[-1]}-{action}-{name}.json"
            (self.root / row[name]).write_bytes(data)
        return result, row

    def summary(self, *rows):
        path = self.root / "manifest.json"
        path.write_bytes(json.dumps({"reviews": rows}).encode())
        return summarize(path)

    def check_gap(self, missing):
        dates = tuple(day for day in SESSIONS if day != missing)
        for action, status in (("exit", "followed"), ("hold", "deviated")):
            with self.subTest(action=action):
                control, valid = self.replay(SESSIONS[:3], action)
                self.assertEqual(control["process"]["adherence"], status)
                self.assertIs(control["process"]["trigger_observed"], True)
                gap, excluded = self.replay(dates, action)
                self.assertEqual(gap["session_calendar"]["status"], "insufficient_evidence")
                self.assertIn(f"expected trading session {missing}", gap["session_calendar"]["reason"])
                self.assertEqual(gap["process"]["adherence"], "insufficient_evidence")
                for field in ("trigger_observed", "position_open_at_first_close", "planned_exit_request_on"):
                    self.assertIsNone(gap["process"][field])
                self.assertEqual(gap["simulated_pnl"]["pnl_cents"], control["simulated_pnl"]["pnl_cents"])
                self.assertEqual(gap["simulated_pnl"]["execution_ids"][0], "BUY@" + dates[1])
                alone = self.summary(excluded)
                self.assertEqual(alone["opportunities"], 0)
                self.assertIsNone(alone["adherence_rate"])
                mixed = self.summary(valid, excluded)
                self.assertEqual(mixed["counts"]["insufficient_evidence"], 1)
                self.assertEqual(mixed["counts"][status], 1)
                self.assertEqual(mixed["opportunities"], 1)
                self.assertEqual(mixed["adherence_rate"], 1.0 if action == "exit" else 0.0)

    def test_missing_first_session_withholds_score_and_excludes_opportunity(self):
        self.check_gap(SESSIONS[1])

    def test_missing_second_session_withholds_score_even_after_a_trigger(self):
        self.check_gap(SESSIONS[2])
