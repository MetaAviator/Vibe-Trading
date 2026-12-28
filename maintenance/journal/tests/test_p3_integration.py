"""Cross-check the integrated owner routes and fail-closed P3 replay without dependencies."""

from collections import Counter
from fractions import Fraction
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from maintenance.journal.examples.combined_p3 import trial, verify
from maintenance.journal.examples.p3_trial import CASES


class P3Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name) / "reports"
        cls.summary = trial(cls.root)
        cls.cases = cls.load("index.json")
        cls.page = (cls.root / "index.html").read_text(encoding="utf-8")

    @classmethod
    def load(cls, name):
        return json.loads((cls.root / name).read_bytes())

    def test_nine_cases_and_two_revocations(self):
        self.assertEqual(verify(self.root), self.summary)
        self.assertEqual(len(self.summary["files"]), 223)
        self.assertEqual(
            self.summary["sharing_sha256"], "ebe7aed3c77b74f21288648b4d4f1bd9cdb3c38e7e9487bd962d31565e34a094"
        )
        with self.assertRaises(FileExistsError):
            trial(self.root)
        self.assertEqual(len(CASES), 9)
        for case, status in CASES.items():
            report = self.cases[case]
            self.assertEqual(report["status"], status)
            audit = self.load(f"{case}/audit/index.json")
            self.assertEqual(report["audit_head"], audit["head"])
            self.assertIn(f'id="case-{case}"', self.page)
            if case != "index":
                self.assertEqual(report["decisions"], [status, "allowed"])
                self.assertFalse(audit["traces"])
                self.assertFalse(list((self.root / case).glob("version*")))
        self.assertEqual({p.name for p in (self.root / "restricted").iterdir()}, {"audit"})
        self.assertNotIn("harbor.fees", self.cases["late"]["pins"]["receipts"])
        self.assertEqual(self.cases["settlement"]["counts"]["pending"], 1)
        self.assertEqual(self.cases["allocation"]["unassigned"], ["orbit-T5"])
        self.assertEqual(self.cases["mismatch"]["fee_checks"]["north"]["mismatches"], 2)
        self.assertEqual(self.cases["missing"]["fee_checks"]["orbit"]["unknown"], 1)
        self.assertEqual(self.cases["index"]["decisions"][-3:], ["revoked", "source_denied", "allowed"])
        for case, prior in (("fx", "missing"), ("quote", "gap"), ("index", "index")):
            self.assertEqual(self.load(f"{case}/market.json"), self.load(f"baseline/market/{prior}.json"))
        print("P3: 9 cases, 223 files SHA256", self.summary["p3_sha256"])

    def test_all_owner_paths_and_version_totals(self):
        trace = self.load("trace.json")
        self.assertEqual(trace["batch_sha256"], self.cases["index"]["batch_sha256"])
        audit = self.load("index/audit/index.json")
        market = self.load("index/market.json")
        self.assertEqual(len(trace["fills"]), 11)
        self.assertEqual(len(market["evidence"]), 23)
        self.assertEqual(self.page.count("原七笔结单"), 7)
        self.assertEqual(self.page.count("扩展结单核对"), 4)
        self.assertIn("default-src 'none'", self.page)
        self.assertNotIn("<script", self.page)
        ids = re.findall(r' id="([^"]+)"', self.page)
        self.assertEqual(len(ids), len(set(ids)))
        for href in re.findall(r'href="([^"]+)"', self.page):
            name, _, tag = href.partition("#")
            path = self.root / (name or "index.html")
            self.assertTrue(path.is_file() and path.resolve().is_relative_to(self.root.resolve()), href)
            if tag:
                self.assertEqual(path.read_text(encoding="utf-8").count(f'id="{tag}"'), 1, href)
        seen = set()
        for key, r in trace["fills"].items():
            block = self.page.split(f'id="trade-{key}"')[1].split("</div></div>")[0]
            for href in [r[k] for k in ("settlement", "statement", "proof", "context")] + list(r["links"].values()):
                self.assertIn(f'href="{href}"', block)
            proof = audit["traces"][str(r["grant"])]["evidence"][r["ref"]]
            self.assertEqual(proof["row"]["id"], key)
            self.assertEqual(proof["statement"]["line"], r["fee_line"])
            self.assertEqual(proof["assignment"]["version"], r["version"])
            self.assertEqual(proof["assignment"]["line"], r["assignment_line"])
            seen.update(set(r["links"]) & market["evidence"].keys())
        self.assertEqual(seen, market["evidence"].keys())
        total = Fraction()
        fees = Counter()
        for v, n, amount in ((1, 7, "22.3275"), (2, 4, "29.79")):
            folder = self.root / f"index/version{v}"
            self.assertEqual({f.name for f in folder.iterdir()}, {"index.json", "index.html"})
            payload = b"".join(f.read_bytes() for f in folder.iterdir())
            for private in [
                b"../",
                b"baseline",
                b"orbit",
                b"harbor",
                b"north",
                b"AAA",
                b"Alpha",
                b"Beta",
                b"research",
                b"review",
                b"assignment",
            ]:
                self.assertNotIn(private, payload)
            s = self.load(f"index/version{v}/index.json")["snapshot"]
            self.assertEqual((s["fill_count"], s["net_usd"]), (n, amount))
            total += Fraction(amount)
            fees.update({k: Fraction(val) for k, val in s["fees"].items()})
        self.assertEqual(total, Fraction(market["combined"]["net"]))
        self.assertEqual(dict(fees), {k: Fraction(val) for k, val in market["visible_fees"].items()})

    def test_reject_changed_batch_and_blocked_copies(self):
        for name, old, new in [
            ("index.html", b"proof-1-E06", b"proof-1-E05"),
            ("trace.json", b"orbit-T4", b"orbit-T5"),
            ("index/version1/index.json", b"22.3275", b"23.3275"),
            ("index/orbit/result.json", b"O-JAN-EXT", b"O-JAN"),
            ("baseline/market/index.json", b"52.1175", b"52.1100"),
            ("fx/audit/index.json", b"fx_gap", b"allowed"),
        ]:
            path = self.root / name
            raw = path.read_bytes()
            try:
                self.assertIn(old, raw)
                path.write_bytes(raw.replace(old, new))
                with self.assertRaises(ValueError):
                    verify(self.root)
            finally:
                path.write_bytes(raw)
        path = self.root / "restricted/version1"
        path.mkdir()
        try:
            (path / "index.json").write_bytes((self.root / "index/version1/index.json").read_bytes())
            with self.assertRaises(ValueError):
                verify(self.root)
        finally:
            (path / "index.json").unlink()
            path.rmdir()
