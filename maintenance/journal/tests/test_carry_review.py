"""Window boundaries, replay integrity, and partial exits across daily statements."""

import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from maintenance.journal import carry_review as carry
from maintenance.journal.examples import carry_trial as demo
from maintenance.journal.ibkr_flex import reconcile

DAYS = demo.DAYS


class CarryReview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name) / "demo"
        cls.summary = demo.trial(cls.root)

    def result(self, case):
        return json.loads((self.root / case / "review/trace.json").read_bytes())

    def test_window_manifest_and_reports(self):
        self.assertEqual(len(self.summary["files"]), 128)
        for case in demo.CASES:
            report = self.root / case / "review"
            if case == "missing_day":
                self.assertFalse(report.exists())
                with self.assertRaises(ValueError):
                    carry.compare(report.parent / "source", DAYS)
                continue
            result = self.result(case)
            self.assertEqual(result["verified"] is not None, case == "matched")
            self.assertEqual(bool(result["pairs"]), case == "matched")
            self.assertEqual((report / "trades.csv").exists(), case == "matched")
            html = (report / "index.html").read_text(encoding="utf-8")
            for url in re.findall('href="([^"]+)"', html):
                if url.startswith("#"):
                    self.assertEqual(html.count(f'id="{url[1:]}"'), 1)
                else:
                    self.assertTrue((report / url).is_file())
        print("Carry: 12 cases, 128 files SHA256", self.summary["sha256"])

    def test_partial_exit_and_idle_position(self):
        result = self.result("matched")
        days = result["days"]
        self.assertEqual([d["computed_close"]["cash"] for d in days.values()], ["859.76", "881.66", "1001.61"])
        self.assertEqual(days[DAYS[1]]["computed_close"]["positions"], {"AAA": "1", "BBB": "1"})
        self.assertEqual([p["net_cents"] for p in result["pairs"]], [178, 278, -295])
        self.assertEqual([p["buy_fee"] for p in result["pairs"]], ["3/25", "3/25", "0"])
        self.assertEqual(result["verified"]["net"], "1.61")
        self.assertEqual(result["verified"]["fees"], "0.39")
        self.assertEqual(result["pairs"][-1]["sell_fee"], "-1/20")

    def test_both_edges_agree_but_wrong(self):
        days = self.result("both_wrong")["days"]
        self.assertEqual(days[DAYS[0]]["closing_delta"], {"cash": "0.01"})
        self.assertEqual(days[DAYS[1]]["opening_delta"], {"cash": "0.01"})
        self.assertEqual(self.result("idle_missing")["days"][DAYS[1]]["closing_delta"], {"BBB": "missing"})
        self.assertEqual(self.result("position_gap")["days"][DAYS[2]]["opening_delta"], {"AAA": "1"})
        self.assertEqual(self.result("cash_gap")["days"][DAYS[1]]["opening_delta"], {"cash": "-0.01"})

    def test_fees_and_unsupported_flows(self):
        for case, day, issue in [
            ("fee_gap", 2, "flex_blocked"),
            ("offset", 1, "flex_blocked"),
            ("offset", 2, "flex_blocked"),
            ("cash_flow", 1, "non_trade_cash"),
            ("entry_gap", 2, "entries"),
        ]:
            self.assertIn(issue, self.result(case)["days"][DAYS[day]]["issues"])
        self.assertEqual(self.result("open_end")["issues"], ["open_end"])
        self.assertTrue(any("short" in r["issues"] for r in self.result("short")["days"][DAYS[0]]["entries"]))

    def test_single_day_still_requires_flat_positions(self):
        path = self.root / "matched/source" / DAYS[0]
        report, payload = reconcile((path / "trades.xml").read_bytes(), (path / "fees.xml").read_bytes())
        self.assertEqual(report["block"], "journal_scope")
        self.assertIsNone(payload)

    def test_lineage_and_window_lines(self):
        root = self.root / "matched"
        lines = (root / "review/trades.csv").read_bytes().splitlines()
        for day, audit in self.result("matched")["days"].items():
            folder = root / "source" / day
            doc = json.loads((folder / "statement.json").read_bytes())
            refs = {r["ref"]: r for r in audit["flex"]["rows"]}
            for row in audit["entries"]:
                n = int(row["statement"].split("/")[-1])
                self.assertEqual(doc["entries"][n]["id"], row["id"])
                line = refs[row["ref"]]["window_line"]
                self.assertEqual(lines[line - 1].split(b",")[0].decode(), row["id"])

    def test_window_identity_and_duplicate_executions(self):
        for days in (DAYS[::-1], DAYS[:2], DAYS + DAYS[-1:], ("../", "20260106")):
            with self.assertRaises(ValueError):
                carry.compare(self.root / "matched/source", days)
        for old, new in ((b"DEMO123", b"OTHER"), (b"S003", b"S001"), (b"20260106", b"20260108")):
            with TemporaryDirectory() as tmp:
                path = Path(tmp) / "source"
                demo.inputs(path, "matched")
                for file in (path / DAYS[1]).iterdir():
                    file.write_bytes(file.read_bytes().replace(old, new))
                with self.assertRaises(ValueError):
                    carry.compare(path, DAYS)

    def test_replay_rejects_changes_without_rewriting(self):
        with TemporaryDirectory() as tmp:
            dest = Path(tmp) / "review"
            source = self.root / "matched/source"
            carry.review(source, DAYS, dest)
            with self.assertRaises(FileExistsError):
                carry.review(source, DAYS, dest)
            for file in dest.iterdir():
                raw = file.read_bytes()
                file.write_bytes(b"changed")
                with self.assertRaises(ValueError):
                    carry.review(source, DAYS, dest, True)
                self.assertEqual(file.read_bytes(), b"changed")
                file.write_bytes(raw)


def test_installed_carry_fifo(tmp_path):
    source = tmp_path / "source"
    demo.inputs(source, "matched")
    _, payload = carry.compare(source, DAYS)
    profile = carry.journal.build_report(payload)
    result = carry.journal.verify_report(payload, carry.encode(profile), verify_fifo=True)
    assert result["recomputed_fifo_pnl"] == "1.61"
    assert result["cash_check"]["fifo_minus_cash"] == "0.00"
    assert result["fifo_match_count"] == 3
    print("Carry journal FIFO 1.61 USD, difference 0.00 USD, 3 matches")
