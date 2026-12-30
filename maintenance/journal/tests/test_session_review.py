"""Check calendar completeness independently from trade-date arithmetic."""

import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from maintenance.journal import session_review as sr
from maintenance.journal.examples import session_trial as demo


class SessionReview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name) / "demo"
        cls.summary = demo.trial(cls.root)

    def result(self, case):
        return json.loads((self.root / case / "review/trace.json").read_bytes())

    def test_manifest_and_targets(self):
        self.assertEqual(len(self.summary["files"]), 194)
        for case in demo.CASES:
            root = self.root / case / "review"
            result = self.result(case)
            self.assertEqual(bool(result["verified"]), case == "matched")
            self.assertEqual(bool(result["pairs"]), case == "matched")
            self.assertEqual((root / "trades.csv").exists(), case == "matched")
            self.assertEqual(result["schedule_sha256"], demo.PIN)
            html = (root / "index.html").read_text(encoding="utf-8")
            for url in re.findall('href="([^"]+)"', html):
                if url.startswith("#"):
                    self.assertEqual(html.count(f'id="{url[1:]}"'), 1)
                else:
                    self.assertTrue((root / url).is_file())
        print("Sessions: 14 cases, 194 files SHA256", self.summary["sha256"])

    def test_quiet_day_carries_untraded_holdings(self):
        result = self.result("matched")
        days = result["sessions"]
        self.assertEqual([d.get("observed") for d in days.values()], [2, 0, 1, 0, 2, None, None])
        self.assertEqual(days["20260106"]["balance"], dict(cash="859.76", positions=dict(AAA="2", BBB="1")))
        self.assertEqual(days["20260108"]["balance"], dict(cash="881.66", positions=dict(AAA="1", BBB="1")))
        self.assertEqual([x["net_cents"] for x in result["pairs"]], [178, 278, -295])
        self.assertEqual(result["verified"]["net"], "1.61")

    def test_missing_closed_and_false_quiet(self):
        for case, day, issue in [
            ("missing_day", "20260107", "missing_active"),
            ("missing_quiet", "20260106", "missing_quiet"),
            ("closed_trade", "20260110", "unexpected_active"),
            ("false_quiet", "20260107", "unexpected_quiet"),
        ]:
            self.assertIn(issue, self.result(case)["sessions"][day]["issues"])

    def test_balanced_extra_pair(self):
        folder = self.root / "count/source/active"
        parent, payload = sr.carry.compare(folder, demo.DATES)
        self.assertIsNotNone(payload)
        self.assertEqual(parent["verified"]["net"], "1.61")
        info = self.result("count")["sessions"]["20260107"]
        self.assertEqual((info["expected"], info["observed"], info["issues"]), (1, 3, ["count"]))

    def test_open_inclusive_close_exclusive(self):
        for case in ("late", "early"):
            self.assertEqual(self.result(case)["sessions"]["20260107"]["outside_hours"], ["S003"])
        with TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            demo.inputs(src, "matched")
            for stamp in (b"093000", b"125959"):
                for file in (src / "active/20260107").iterdir():
                    file.write_bytes(re.sub(rb"20260107;[0-9]{6}", b"20260107;" + stamp, file.read_bytes()))
                self.assertIsNotNone(sr.compare(src, demo.PIN)[1])

    def test_snapshot_and_parent_gates(self):
        for case, issue in [
            ("cash", "opening_difference"),
            ("position", "closing_difference"),
            ("flow", "non_trade_cash"),
            ("not_empty", "not_empty"),
        ]:
            self.assertIn(issue, self.result(case)["sessions"]["20260106"]["issues"])
        self.assertEqual(self.result("cash")["sessions"]["20260106"]["closing_delta"], {"cash": "0.01"})
        for case in ("fee_gap", "carry_gap"):
            self.assertTrue(any("carry_blocked" in d["issues"] for d in self.result(case)["sessions"].values()))

    def test_calendar_digest_gaps_and_scope(self):
        raw = demo.control()
        with self.assertRaises(ValueError):
            sr.schedule(raw + b" ", demo.PIN)
        for update in (
            lambda d: d["calendar"].pop(1),
            lambda d: d["calendar"].pop(),
            lambda d: d["counts"].pop("20260106"),
            lambda d: d["counts"].update({"20260110": 0}),
            lambda d: d["counts"].update({"20260106": False}),
            lambda d: d["calendar"][0].update(open="160000"),
        ):
            doc = json.loads(raw)
            update(doc)
            altered = sr.encode(doc)
            with self.assertRaises(ValueError):
                sr.schedule(altered, sr.digest(altered))
        with TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            demo.inputs(src, "matched")
            quiet = src / "quiet/20260106.json"
            quiet.write_bytes(quiet.read_bytes().replace(b"DEMO123", b"OTHER"))
            with self.assertRaises(ValueError):
                sr.compare(src, demo.PIN)

    def test_replay_detects_replacement(self):
        with TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            dest = Path(tmp) / "result"
            demo.inputs(src, "matched")
            sr.review(src, demo.PIN, dest)
            with self.assertRaises(FileExistsError):
                sr.review(src, demo.PIN, dest)
            for path in [
                dest / "trace.json",
                dest / "index.html",
                dest / "trades.csv",
                src / "quiet/20260108.json",
                src / "schedule.json",
            ]:
                raw = path.read_bytes()
                path.write_bytes(raw + b" ")
                with self.assertRaises(ValueError):
                    sr.review(src, demo.PIN, dest, True)
                self.assertEqual(path.read_bytes(), raw + b" ")
                path.write_bytes(raw)


def test_installed_session_fifo(tmp_path):
    src = tmp_path / "src"
    demo.inputs(src, "matched")
    _, payload = sr.compare(src, demo.PIN)
    journal = sr.carry.journal
    report = journal.build_report(payload)
    result = journal.verify_report(payload, sr.encode(report), verify_fifo=True)
    assert result["recomputed_fifo_pnl"] == "1.61"
    assert result["cash_check"]["fifo_minus_cash"] == "0.00"
    assert result["fifo_match_count"] == 3
    print("Session journal FIFO 1.61 USD, difference 0.00 USD, 3 matches")
