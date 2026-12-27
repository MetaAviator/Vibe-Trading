"""Offline cross-market acceptance against verified scope and fee records."""

from fractions import Fraction
from html import escape
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from maintenance.journal.examples.combined_market import trial, verify
from maintenance.journal.examples.cross_market_trial import CASES, sample


class MarketIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.root = Path(folder.name) / "reports"
        cls.summary = trial(cls.root)
        cls.data = {k: json.loads((cls.root / f"{k}.json").read_bytes()) for k in CASES}

    def test_native_results_and_fee_units(self):
        self.assertEqual(verify(self.root), self.summary)
        self.assertEqual(len(self.summary["files"]), 116)
        self.assertEqual(
            self.summary["scope_sha256"], "70736992eab48fe2bacd37fff3169cb3807dec62006713309b038bb43edf2723"
        )
        with self.assertRaises(FileExistsError):
            trial(self.root)
        for key, data in self.data.items():
            self.assertEqual(len(data["positions"]), 7)
            self.assertEqual(len(data["fills"]), 11)
            self.assertEqual(data["visible_fees"], dict(USD="0.417", XCO="0.00025", EUR="0.03"))
            self.assertEqual(data["native"]["USD"]["net"], "51.2705")
            self.assertEqual(data["native"]["EUR"]["net"], None if key == "gap" else "0.77")
            self.assertEqual(data["combined"]["net"], "52.1175" if key == "index" else None)
            self.assertEqual(data["complete"], key == "index")
            for p in data["positions"]:
                if p["net"] is None:
                    self.assertEqual((key, p["currency"]), ("gap", "EUR"))
                    continue
                mark = Fraction(p["mark"]["value"]) if p["mark"] else 0
                cash = Fraction(p["cash_before_fees"])
                self.assertEqual(
                    Fraction(p["net"]), cash + Fraction(p["units"]) * mark - Fraction(p["fees"].get(p["currency"], "0"))
                )
        print("Market: 5 cases, 116 files SHA256", self.summary["market_sha256"])

    def test_trade_and_valuation_citations(self):
        self.assertEqual(len(self.data["index"]["evidence"]), 23)
        for key, data in self.data.items():
            page = (self.root / f"{key}.html").read_text(encoding="utf-8")
            self.assertIn("default-src 'none'", page)
            self.assertNotIn("<script", page)
            ids = re.findall(r' id="([^"]+)"', page)
            self.assertEqual(len(ids), len(set(ids)))
            for href in re.findall(r'href="([^"]+)"', page):
                name, _, tag = href.partition("#")
                if name:
                    self.assertTrue((self.root / name).is_file())
                if tag:
                    target = (self.root / name).read_text(encoding="utf-8") if name else page
                    self.assertEqual(target.count(f'id="{tag}"'), 1, href)

            def check(anchor, refs, when):
                block = page.split(f'id="{anchor}"')[1].split("</article>")[0].split('class="position"')[0]
                for i in refs:
                    e = data["evidence"][i]
                    self.assertLessEqual(max(e[k] for k in ("occurred_at", "published_at", "obtained_at")), when)
                    raw = sample(key).decode().splitlines()[e["ref"]["line"] - 1]
                    self.assertEqual(raw, e["ref"]["raw"])
                    proof = page.split(f'id="source-{i}"')[1].split("</article>")[0]
                    self.assertIn(escape(raw), proof)
                    self.assertIn(f'href="#{anchor}"', proof)
                    self.assertIn(f'href="#source-{i}"', block)

            for f in data["fills"]:
                ident = f["id"]
                check("fill-" + ident, f["context"]["events"] + f["context"]["quote"]["refs"], f["executed_at"])
                block = page.split(f'id="fill-{ident}"')[1].split("</article>")[0]
                self.assertIn(f'href="scope/identity.html#{ident}"', block)
                extra = ident in ("harbor-T3", "harbor-T4", "orbit-T4", "orbit-T5")
                self.assertEqual("无独立结单" in block, extra)
                self.assertEqual(f'href="scope/index.html#{ident}"' in block, not extra)
            for n, p in enumerate(data["positions"], 1):
                if p["mark"]:
                    check(f"position-{n}", p["mark"]["refs"], data["scope"]["as_of"])
            if data["combined"]["fx"]:
                check("conversion", data["combined"]["fx"]["refs"], data["scope"]["as_of"])

    def test_refuse_replaced_market_records(self):
        for name, old, new in (
            ("index.html", b"scope/index.html#north-T1", b"scope/index.html#harbor-T1"),
            ("late.json", b"fx_gap", b"ok"),
            ("gap.html", b"source-Q10", b"source-M4"),
            ("scope/identity.json", b"EQ-101", b"EQ-303"),
            ("index.json", b"0.00025", b"0.00050"),
        ):
            path = self.root / name
            raw = path.read_bytes()
            try:
                self.assertIn(old, raw)
                path.write_bytes(raw.replace(old, new))
                with self.assertRaises(ValueError):
                    verify(self.root)
            finally:
                path.write_bytes(raw)
