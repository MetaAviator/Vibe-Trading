"""Verify the fixed BTC replay and every evidence destination using only the standard library."""

from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from maintenance.journal.examples import combined_btc as btc


class BTCIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name) / "trial"
        cls.summary = btc.trial(cls.root)
        cls.trace = cls.read("trace.json")

    @classmethod
    def read(cls, path):
        return json.loads((cls.root / path).read_bytes())

    def test_thirteen_cases_and_confirmation_progress(self):
        self.assertEqual(btc.verify(self.root), self.summary)
        self.assertEqual(
            self.summary["stress_sha256"], "d669fc3c383bddee58c3733edf42c8c50e0406df4cd4968c452467f3e52a25c9"
        )
        self.assertEqual(len(self.summary["files"]), 460)
        with self.assertRaises(FileExistsError):
            btc.trial(self.root)
        reasons = dict(
            early="shallow",
            pending="pending",
            reorg="inactive",
            lag="tip",
            absent="absent",
            identity="identity",
            no_fee="fee_missing",
            no_prevout="prevout",
            offset="fee_math",
            balance="balance",
            swapped="balance",
            late="late",
        )
        self.assertEqual(set(self.trace), reasons.keys() | {"index"})
        for key, issue in reasons.items():
            record = self.read(key + ".json")
            self.assertFalse(record["valid"])
            self.assertIsNone(record["verified_sat"])
            self.assertIn(issue, record["issues"])
        normal = self.read("index.json")
        self.assertTrue(normal["valid"])
        self.assertEqual(normal["verified_sat"], 4996500)
        self.assertEqual(normal["account_fees_sat"], 3500)
        for name in ("A", "B"):
            early = self.read("early.json")["nodes"][name]["rows"]
            final = normal["nodes"][name]["rows"]
            self.assertEqual([r["depth"] for r in final.values()], [4, 3, 2])
            for tid, row in early.items():
                self.assertEqual(row["txid"], final[tid]["txid"])
                self.assertEqual(row["depth"] + 1, final[tid]["depth"])
        print("BTC: 13 cases, 460 files SHA256", self.summary["btc_sha256"])

    def test_receipt_sources_and_original_assets(self):
        def pointer(data, ref):
            for field in ref.split("/")[1:]:
                data = data[int(field)] if isinstance(data, list) else data[field]
            return data

        for key, trace in self.trace.items():
            raw = (self.root / trace["raw"]).read_bytes()
            self.assertEqual(sha256(raw).hexdigest(), trace["sha256"])
            data = json.loads(raw)
            report = self.read(trace["report"])
            self.assertEqual(trace["sha256"], report["sha256"])
            for tid, ref in trace["entries"].items():
                self.assertEqual(pointer(data, ref["book"])["txid"], ref["txid"])
                for node, link in ref["nodes"].items():
                    if link["receipt"] is None:
                        self.assertEqual((key, node), ("late", "B"))
                        continue
                    tx = pointer(data, link["receipt"])
                    result = pointer(report, link["result"])
                    if tx is None:
                        self.assertEqual(result["issues"], ["absent"])
                        continue
                    self.assertEqual(tx["txid"], result["txid"])
                    if link["header"]:
                        self.assertEqual(tx["blockhash"], pointer(data, link["header"])["hash"])
            page = (self.root / (key + ".html")).read_text(encoding="utf-8")
            for url in re.findall('href="([^"]+)"', page):
                path, _, anchor = url.partition("#")
                target = self.root / (path or key + ".html")
                self.assertTrue(target.is_file(), url)
                if anchor:
                    self.assertEqual(target.read_text(encoding="utf-8").count(f'id="{anchor}"'), 1, url)
        original = self.read(btc.P3 + "/index/market.json")
        self.assertEqual(original["combined"]["net"], "52.1175")
        self.assertFalse(any("BTC" in row["asset"]["key"] for row in original["fills"]))

    def test_reject_modified_receipt_links_and_extra_files(self):
        baseline = dict(
            files={
                k.removeprefix("baseline/"): v
                for k, v in self.summary["files"].items()
                if k.startswith("baseline/")
            },
            stress_sha256=self.summary["stress_sha256"],
        )
        expected = btc._reports(self.root)
        for name in ("index.input.json", "early.json", "trace.json", "offset.html"):
            path = self.root / name
            try:
                path.write_bytes(b"{}")
                with self.assertRaises(ValueError):
                    btc._check(self.root, baseline, expected)
            finally:
                path.write_bytes(expected[name])
        extra = self.root / "unexpected.json"
        try:
            extra.write_bytes(b"{}")
            with self.assertRaises(ValueError):
                btc._check(self.root, baseline, expected)
        finally:
            extra.unlink()
