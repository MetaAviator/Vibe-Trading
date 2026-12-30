"""Separate statement evidence must agree before a normalized file is released."""

import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from maintenance.journal import statement_review as sr
from maintenance.journal.examples import statement_trial as demo
from maintenance.journal.ibkr_flex import encode, reconcile
from maintenance.journal.review_trades import _check_fills, _match_fills


class StatementReview(unittest.TestCase):
    def test_replay_manifest_and_links(self):
        with TemporaryDirectory() as tmp:
            dest = Path(tmp) / "trial"
            result = demo.trial(dest)
            self.assertEqual(len(result["files"]), 66)
            for case in demo.CASES:
                folder = dest / case / "review"
                html = (folder / "index.html").read_text(encoding="utf-8")
                for name in re.findall('href="([^"]+)"', html):
                    self.assertIn(name, {"trades.csv", "trace.json"})
                    self.assertTrue((folder / name).is_file())
                self.assertEqual((folder / "trades.csv").exists(), case == "matched")
                self.assertEqual(html.count('id="trade-S003"'), 1)
            print("Statement: 13 cases, 66 files SHA256", result["sha256"])

    def test_lineage_cash_and_fifo(self):
        inputs = demo.sample("matched")
        result, csv = sr.compare(*inputs)
        self.assertEqual(csv, reconcile(*inputs[:2])[1])
        self.assertEqual(
            result["verified"], dict(opening="1000.00", closing="1001.61", net="1.61", fees="0.39", currency="USD")
        )
        matches = _match_fills(_check_fills(csv)["fills"])
        self.assertEqual([m.net_cents() for m in matches], [178, 278, -295])
        for n, item in enumerate(result["entries"]):
            self.assertEqual(item["statement_pointer"], f"/entries/{n}")
            ref = result["flex"]["rows"][n]
            self.assertEqual(item["ref"], ref["ref"])
            self.assertEqual((ref["trade_row"], ref["fee_row"], ref["csv_line"]), (n + 1, 5 - n, n + 2))
            self.assertEqual(item["id"], json.loads(inputs[2])["entries"][n]["id"])

    def test_closed_pair_missing_on_both_sides(self):
        inputs = demo.sample("omitted_pair")
        self.assertIsNotNone(reconcile(*inputs[:2])[1])
        result, csv = sr.compare(*inputs)
        self.assertIsNone(csv)
        self.assertEqual([r["id"] for r in result["entries"] if "missing_flex" in r["issues"]], ["S002", "S005"])
        self.assertEqual(result["closing_delta"], "-2.95")

    def test_balances_and_blocked_parent(self):
        for case, issue in dict(
            balance="closing_cash",
            opening="opening_not_flat",
            position="closing_not_flat",
            coverage="closing_coverage",
            transfer="non_trade_cash",
            reordered="statement_sequence",
            fee_gap="flex_blocked",
            fee_offset="flex_blocked",
        ).items():
            result, csv = sr.compare(*demo.sample(case))
            self.assertIsNone(csv)
            self.assertIsNone(result["verified"])
            self.assertIn(issue, result["issues"])

    def test_offset_and_intermediate_discrepancies(self):
        for case, field, ids in [
            ("offset", "fee", ["S003", "S004"]),
            ("missing_entry", "missing_statement", ["S003"]),
            ("running_cash", "cash", ["S002"]),
        ]:
            result, csv = sr.compare(*demo.sample(case))
            self.assertIsNone(csv)
            self.assertEqual(result["closing_delta"], "0.00")
            self.assertEqual([r["id"] for r in result["entries"] if field in r["issues"]], ids)

    def test_scope_duplicate_and_numbers(self):
        t, f, raw = demo.sample("matched")
        for change in (
            dict(account="DEMO124"),
            dict(day="20260106"),
            dict(currency="CAD"),
            dict(other_cash="NaN"),
            dict(other_cash=0),
            dict(entries=[]),
            dict(extra="unsupported"),
        ):
            with self.assertRaises(ValueError):
                sr.compare(t, f, encode({**json.loads(raw), **change}))
        for data in (
            raw.replace(b"S002", b"S001"),
            raw.replace(b'"account":', b'"account":"x","account":'),
            raw.replace(b'"S001"', b'"<script>"'),
        ):
            with self.assertRaises(ValueError):
                sr.compare(t, f, data)

    def test_per_field_changes(self):
        t, f, raw = demo.sample("matched")
        for field, value in dict(
            symbol="CCC", at="20260105;100001", quantity="1", gross="-39", net="-40.23", position="1"
        ).items():
            statement = json.loads(raw)
            statement["entries"][0][field] = value
            result, csv = sr.compare(t, f, encode(statement))
            self.assertIsNone(csv)
            self.assertIn(field, result["entries"][0]["issues"])

    def test_read_only_rejects_replacements(self):
        inputs = demo.sample("matched")
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "review"
            sr.review(*inputs, root)
            with self.assertRaises(FileExistsError):
                sr.review(*inputs, root)
            for name in ("index.html", "trace.json", "trades.csv", "unexpected"):
                path = root / name
                original = path.read_bytes() if path.exists() else None
                path.write_bytes(b"changed")
                with self.assertRaises(ValueError):
                    sr.review(*inputs, root, True)
                self.assertEqual(path.read_bytes(), b"changed")
                if original is None:
                    path.unlink()
                else:
                    path.write_bytes(original)
            with self.assertRaises(ValueError):
                sr.review(*inputs[:2], inputs[2] + b" ", root, True)
