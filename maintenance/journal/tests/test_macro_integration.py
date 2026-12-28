"""Cross-check macro citations and tamper rejection over the complete offline composite."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from maintenance.journal.examples.combined_macro import BRIEF, trial, verify


class MacroIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name) / "reports"
        cls.summary = trial(cls.root)
        cls.trace = cls.read("trace.json")

    @classmethod
    def read(cls, name):
        return json.loads((cls.root / name).read_bytes())

    def test_eight_archives_and_report_cutoffs(self):
        self.assertEqual(verify(self.root), self.summary)
        self.assertEqual(len(self.summary["files"]), 273)
        self.assertEqual(self.summary["p3_sha256"], "0b99fb94ab71f106047835e9a03ca3a1430cdc50818ccd7fe0674ad59bc8845f")
        with self.assertRaises(FileExistsError):
            trial(self.root)
        brief = self.read("baseline/" + BRIEF + "/index.json")
        self.assertEqual([e["pct"] for e in brief["profile"]["entries"]], [25, 35])
        for key, case in self.trace.items():
            raw = (self.root / case["archive"]).read_bytes()
            self.assertEqual(sha256(raw).hexdigest(), case["sha256"])
            self.assertEqual((self.root / (key + ".sha256")).read_bytes(), (case["sha256"] + "\n").encode())
            for kind, stamp in [("brief", "2026-01-30T15:00:00Z"), ("market", "2026-02-01T00:00:00Z")]:
                data = self.read(f"{key}-{kind}.json")
                view = data.pop("macro")
                self.assertEqual(view["as_of"], stamp)
                self.assertEqual(case[kind]["at"], stamp)
                self.assertEqual(case[kind]["events"], list(view["events"]))
                self.assertEqual(case[kind]["gaps"], view["gaps"])
                self.assertEqual(view["duplicates"], int(key == "duplicate"))
                if kind == "brief":
                    self.assertEqual(data, brief)
                if key == "limit":
                    self.assertEqual(view["attempts"][0]["retry_after"], 120)
                if key == "offline":
                    self.assertEqual(view["attempts"][-1]["status"], "offline")
        print("Macro: 8 cases, 273 files SHA256", self.summary["macro_sha256"])

    def test_visible_vintages_and_owner_links(self):
        counts = dict(normal=11, duplicate=11, revision=11, late=10, limit=0, offline=11, unknown=0, partial=11)
        self.assertEqual(self.trace.keys(), counts.keys())
        routes = self.read("baseline/trace.json")["fills"]
        for key, case in self.trace.items():
            archive = self.read(case["archive"])
            market = self.read(key + "-market.json")
            html = (self.root / (key + "-market.html")).read_text(encoding="utf-8")
            self.assertEqual(case["fills"].keys(), routes.keys())
            values = Counter()
            for fill in market["fills"]:
                ident = fill["id"]
                row = case["fills"][ident]
                self.assertEqual(row["at"], fill["executed_at"])
                self.assertEqual(row["version"], routes[ident]["version"])
                self.assertIn(f'href="{row["original"]}"', html)
                self.assertEqual(row["gaps"], fill["context"]["macro_gaps"])
                self.assertEqual(list(row["events"]), [i for i in fill["context"]["events"] if i.startswith("wm-")])
                if key == "partial":
                    self.assertEqual(row["gaps"], {"2025-11": "no_release"})
                if key == "late" and ident == "north-T1":
                    self.assertEqual(row["gaps"], {"2025-12": "no_point"})
                    self.assertFalse(row["events"])
                for event, link in row["events"].items():
                    e = market["evidence"][event]
                    ref = e["ref"]
                    revision = int(key == "revision" and row["at"] >= "2026-01-06T13:31:00Z")
                    self.assertEqual(link["release"], f"/releases/{revision}")
                    self.assertEqual(link["body"], f"/attempts/{revision}/body")
                    self.assertEqual(link["point"], "/series/observations/0")
                    attempt = archive["attempts"][revision]
                    self.assertEqual(sha256(attempt["body"].encode()).hexdigest(), ref["sha256"])
                    self.assertEqual(e["obtained_at"], attempt["at"])
                    self.assertLessEqual(e["obtained_at"], row["at"])
                    values[ref["point"]["value"]] += 1
                    source = html.split(f'id="source-{event}"', 1)[1].split("</article>", 1)[0]
                    self.assertIn(f'href="#fill-{ident}"', source)
            self.assertEqual(sum(values.values()), counts[key])
            if key == "revision":
                self.assertEqual(values, {"5.1": 3, "5.2": 8})
        for path in self.root.glob("*.html"):
            html = path.read_text(encoding="utf-8")
            for href in re.findall(r'href="([^"]+)"', html):
                filename, _, anchor = href.partition("#")
                target = self.root / filename if filename else path
                self.assertTrue(target.is_file(), href)
                if anchor:
                    self.assertEqual(target.read_text(encoding="utf-8").count(f'id="{anchor}"'), 1, href)

    def test_reject_macro_and_parent_changes(self):
        for name, before, after in [
            ("trace.json", b"/releases/1", b"/releases/0"),
            ("revision.json", b"5.2", b"5.3"),
            ("late-market.html", b"#trade-north-T1", b"#trade-north-T2"),
            ("baseline/trace.json", b"orbit-T4", b"orbit-T5"),
        ]:
            path = self.root / name
            raw = path.read_bytes()
            try:
                self.assertIn(before, raw)
                path.write_bytes(raw.replace(before, after))
                with self.assertRaises(ValueError):
                    verify(self.root)
            finally:
                path.write_bytes(raw)
        (self.root / "unverified.json").write_bytes(b"{}")
        try:
            with self.assertRaises(ValueError):
                verify(self.root)
        finally:
            (self.root / "unverified.json").unlink()
