"""Exercise the synthetic daily Flex profile and offline handoff."""

from decimal import Decimal
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET

from maintenance.journal import ibkr_flex as flex
from maintenance.journal.examples import ibkr_trial as demo


class IBKRReview(unittest.TestCase):
    def setUp(self):
        self.left, self.right = [demo.document(k, "matched") for k in flex.SECTIONS]

    def change(self, raw, **changes):
        root = ET.fromstring(raw)
        row = root[0][0][0][0]
        row.attrib.update(changes)
        return ET.tostring(root)

    def test_three_cases_and_manifest(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "demo"
            result = demo.trial(root)
            self.assertEqual(len(result["files"]), 16)
            print("IBKR: 16 files SHA256", result["sha256"])
            with self.assertRaises(FileExistsError):
                demo.trial(root)
            for case in ("matched", "offset", "missing"):
                folder = root / case
                summary = json.loads((folder / "summary.json").read_bytes())
                self.assertEqual(summary["blocked"], case != "matched")
                self.assertEqual((folder / "review/private/trades.csv").exists(), case == "matched")
                raw = (folder / "review/fees.json").read_bytes()
                self.assertEqual(flex.verify_receipt(raw, summary["receipt_sha256"]), 5)

    def test_reordered_rows_and_cash(self):
        report, csv = flex.reconcile(self.left, self.right)
        self.assertEqual(report["cash_usd"], "1.61")
        self.assertEqual(report["fees_usd"], "0.39")
        self.assertEqual(report["trades_sha256"], flex.digest(self.left))
        self.assertEqual(report["fees_sha256"], flex.digest(self.right))
        self.assertEqual(report["csv_sha256"], flex.digest(csv))
        for i, r in enumerate(report["rows"], 1):
            self.assertEqual((r["trade_row"], r["fee_row"], r["csv_line"]), (i, 6 - i, i + 1))
            self.assertEqual(csv.splitlines()[i].split(b",")[0].decode(), r["tradeID"])
        matches = flex.review_trades._match_fills(flex.review_trades._check_fills(csv)["fills"])
        self.assertEqual([m.net_cents() for m in matches], [178, 278, -295])

    def test_equal_totals_hide_opposing_differences(self):
        report, csv = flex.reconcile(self.left, demo.document("UnbundledCommissionDetails", "offset"))
        self.assertIsNone(csv)
        self.assertNotIn("cash_usd", report)
        self.assertEqual([r["tradeID"] for r in report["rows"] if r["issues"]], ["S003", "S004"])
        self.assertEqual(sum(Decimal(r["delta"]["trade_minus_detail"]) for r in report["rows"]), 0)
        self.assertTrue(all("csv_line" not in r for r in report["rows"]))

    def test_unknown_or_inconsistent_fees(self):
        for change in [
            dict(other=""),
            dict(other="NaN"),
            dict(brokerExecutionCharge="0.04"),
            dict(totalCommission="0"),
            dict(price="96"),
            dict(quantity="1"),
            dict(dateTime="20260105;150001"),
            dict(symbol="AAA"),
            dict(buySell="BUY"),
        ]:
            report, csv = flex.reconcile(self.left, self.change(self.right, **change))
            self.assertTrue(report["rows"][-1]["issues"])
            self.assertIsNone(csv)

    def test_no_cross_scope_or_unsafe_xml(self):
        for raw in [
            self.change(self.left, tradeID="S002"),
            self.change(self.left, tradeID="=1"),
            self.change(self.left, accountId="OTHER"),
            self.change(self.left, currency="CAD"),
            self.change(self.left, assetCategory="OPT"),
            self.left.replace(b"20260105", b"20260106"),
            self.left.replace(b"DEMO123", b"OTHER"),
            self.left.replace(b"<FlexQueryResponse", b"<!DOCTYPE x><FlexQueryResponse"),
            self.left.replace(b'count="1"', b'count="2"'),
            self.left[:-10],
        ]:
            with self.assertRaises(ValueError):
                flex.reconcile(raw, self.right)

    def test_no_inferred_tax_or_net_cash(self):
        for change in [
            dict(taxes="-1"),
            dict(ibCommissionCurrency="EUR"),
            dict(proceeds="40"),
            dict(transactionType="TradeCancel"),
            dict(levelOfDetail="ORDER"),
            dict(multiplier="2"),
            dict(ibCommission=""),
            dict(quantity="-2"),
        ]:
            report, csv = flex.reconcile(self.change(self.left, **change), self.right)
            self.assertTrue(report["block"])
            self.assertIsNone(csv)

    def test_orphan_and_missing(self):
        report, csv = flex.reconcile(self.left, self.change(self.right, tradeID="Z999"))
        self.assertIsNone(csv)
        self.assertEqual([r["issues"] for r in report["rows"][-2:]], [["missing_detail"], ["missing_trade"]])

    def test_allow_list_and_receipt_recomputation(self):
        report, _ = flex.reconcile(self.left, self.right)
        raw = flex.receipt(report)
        for token in (b"DEMO123", b"S001", b"AAA", b"20260105", b"trades_sha256", b"trade_row"):
            self.assertNotIn(token, raw)
        for key, value in [("account", "secret"), ("ref", "S001"), ("state", "withheld"), ("delta", {})]:
            data = json.loads(raw)
            data["rows"][0][key] = value
            altered = flex.encode(data)
            for pin in (flex.digest(raw), flex.digest(altered)):
                with self.assertRaises(ValueError):
                    flex.verify_receipt(altered, pin)
        bad = self.change(self.right, other="PRIVATE")
        redacted = flex.receipt(flex.reconcile(self.left, bad)[0])
        self.assertNotIn(b"PRIVATE", redacted)
        self.assertEqual(flex.verify_receipt(redacted, flex.digest(redacted)), 5)


def test_ibkr_installed_journal_fifo(tmp_path):
    """Exercise the installed analysis engine and independent reader without a network."""
    demo.trial(tmp_path / "ibkr")
    folder = tmp_path / "ibkr/matched/review/private"
    payload = (folder / "trades.csv").read_bytes()
    profile = flex.review_trades.build_report(payload)
    result = flex.review_trades.verify_report(payload, flex.encode(profile), verify_fifo=True)
    assert result["recomputed_fifo_pnl"] == "1.61"
    assert result["cash_check"]["fees"] == "0.39"
    assert result["fifo_match_count"] == 3
    print("IBKR journal FIFO 1.61 USD, fees 0.39 USD, 3 matches")
