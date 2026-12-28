"""Verify the owner join and exact isolated receipts without external dependencies."""

from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from maintenance.journal.examples.combined_sharing import BRIEF, _match, trial, verify
from maintenance.journal.strategy_card import encode


class SharingIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.root = Path(folder.name) / "reports"
        cls.summary = trial(cls.root)
        cls.matrix = json.loads((cls.root / "index.json").read_bytes())
        cls.audit = json.loads((cls.root / "owner/index.json").read_bytes())
        cls.page = (cls.root / "index.html").read_text(encoding="utf-8")

    def test_fixed_sharing_and_audit_order(self):
        self.assertEqual(self.summary, verify(self.root))
        self.assertEqual(len(self.summary["files"]), 126)
        self.assertEqual(
            self.summary["market_sha256"], "06039b548f41cb09e4e8b60149fda2e3572c218bd32ffe0cd69607e6e0048d03"
        )
        with self.assertRaises(FileExistsError):
            trial(self.root)
        events = self.audit["events"]
        self.assertEqual(events, self.matrix["events"])
        self.assertEqual(
            [e["decision"] for e in events],
            ["allowed"] * 3
            + ["not_started"]
            + ["allowed"] * 3
            + [
                "wrong_recipient",
                "outside_version",
                "outside_version",
                "invalid_key",
                "owner_only",
                "owner_only",
                "allowed",
                "revoked",
                "expired",
                "allowed",
            ],
        )
        head = None
        for seq, event in enumerate(events, 1):
            self.assertEqual((event["seq"], event["previous"]), (seq, head))
            head = sha256(encode({k: v for k, v in event.items() if k != "hash"})).hexdigest()
            self.assertEqual(event["hash"], head)
            self.assertIn(f'href="owner/index.html#event-{seq}"', self.page)
            if event["decision"] != "allowed":
                self.assertNotIn("result_sha256", event)
        self.assertEqual(head, self.matrix["audit_head"])
        self.assertEqual(events[14]["revoked_by"], 14)
        self.assertEqual(events[15]["at"], events[1]["request"]["expires"])
        print("Sharing: 17 events, 126 files SHA256", self.summary["sharing_sha256"])

    def test_private_links_and_isolated_copies(self):
        ids = re.findall(r' id="([^"]+)"', self.page)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn("default-src 'none'", self.page)
        self.assertNotIn("<script", self.page)
        for href in re.findall(r'href="([^"]+)"', self.page):
            path, _, tag = href.partition("#")
            if path:
                self.assertTrue((self.root / path).is_file(), href)
            if tag:
                page = (self.root / path).read_text(encoding="utf-8") if path else self.page
                self.assertEqual(page.count(f'id="{tag}"'), 1, href)
        self.assertEqual(self.matrix["brief_start"], "2026-01-01")
        for copy, (actor, version, indices, recent, net) in zip(
            self.matrix["copies"],
            [
                ("research", "Alpha@2", [5, 7], 1, "10.00"),
                ("review", "Beta@1", [2, 4, 6, 8], 1, "-8.10"),
                ("review", "Alpha@1", [1, 3], 0, "0.95"),
            ],
            strict=True,
        ):
            self.assertEqual((copy["recipient"], copy["version"]), (actor, version))
            self.assertEqual(copy["start"], "2026-01-02")
            self.assertEqual(copy["windows"]["recent_30_days"]["count"], recent)
            self.assertEqual(copy["windows"]["history"]["net_usd"], net)
            folder = self.root / copy["folder"]
            raw = (folder / "index.json").read_bytes()
            receipt = json.loads(raw)
            event = self.audit["events"][copy["access"] - 1]
            self.assertEqual(sha256(raw).hexdigest(), event["result_sha256"])
            self.assertEqual(receipt["accessed_at"], receipt["starts"])
            page = (folder / "index.html").read_text(encoding="utf-8")
            for href in re.findall(r'href="([^"]+)"', page):
                self.assertTrue(href.startswith("#") or href == "index.json", href)
            for hidden in (
                "owner",
                "research",
                "review",
                "market/",
                "AAA",
                "BBB",
                "run_id",
                "decision_id",
                "order_id",
                "account",
                "portfolio",
                "allocation_index",
                "source_sha256",
                "F05",
                "paper-01",
            ):
                self.assertNotIn(hidden, page + raw.decode())
            for (ref, r), index in zip(copy["records"].items(), indices, strict=True):
                self.assertEqual(r["allocation"], index)
                block = self.page.split(f'id="read-{copy["access"]}-{ref}"')[1].split("</div></div>")[0]
                self.assertIn(f'href="{copy["folder"]}/index.html#{ref}"', block)
                self.assertIn(f'href="{BRIEF}.html#allocation-{index}"', block)
                self.assertIn(f'href="{BRIEF}.html#f{r["line"]}"', block)

    def test_reject_wrong_version_and_changed_window(self):
        raw = (self.root / "beta1/index.json").read_bytes()
        for key in ("version", "membership", "fee"):
            history = json.loads((self.root / (BRIEF + ".json")).read_bytes())["history"]
            if key == "version":
                history["fills"][-1]["links"][-1]["version"] = "2"
            elif key == "membership":
                history["versions"]["Beta@1"]["recent_30_days"]["lines"] = [2, 3]
            else:
                history["fills"][0]["fee"] = "0.03"
            with self.assertRaises(ValueError):
                _match(history, self.audit, raw, "beta1")

    def test_reject_changed_or_extra_sharing_evidence(self):
        for name, old, new in [
            ("owner/index.json", b"revoked", b"allowed"),
            ("beta1/index.html", b"E04", b"F05"),
            ("alpha2/index.json", b"10.00", b"20.00"),
            ("index.html", b"allocation-8", b"allocation-7"),
            (BRIEF + ".json", b"D05-B1", b"D05-A2"),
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
        extra = self.root / "review.txt"
        for file in (extra, self.root / "beta1/owner.json"):
            try:
                file.write_bytes(b"{}")
                with self.assertRaises(ValueError):
                    verify(self.root)
            finally:
                file.unlink()
