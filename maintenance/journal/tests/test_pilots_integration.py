"""Cross-check the offline owner index against the three existing trials."""

from collections import Counter
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from maintenance.journal.examples import combined_pilots as pilots


class PilotReview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name) / "trial"
        cls.summary = pilots.run(cls.root)
        cls.data = cls.read("trace.json")

    @classmethod
    def read(cls, name):
        return json.loads((cls.root / name).read_bytes())

    def test_owner_routes(self):
        page = (self.root / "index.html").read_text(encoding="utf-8")
        targets = {}
        for url in re.findall('href="([^"]+)"', page):
            name, _, anchor = url.partition("#")
            name = name or "index.html"
            self.assertIn(name, self.summary["files"])
            if anchor:
                if name not in targets:
                    targets[name] = Counter(
                        re.findall(r'\bid="([^"]+)"', (self.root / name).read_text(encoding="utf-8"))
                    )
                self.assertEqual(targets[name][anchor], 1, url)
        self.assertEqual(len(self.summary["files"]), 462)
        print("Pilots: 462 files SHA256", self.summary["pilots_sha256"])

    def test_execution_cutoffs_and_separate_templates(self):
        data = self.data
        market = self.read(pilots.P3 + "index/market.json")
        self.assertEqual(data["net"], "52.1175")
        self.assertEqual(len(data["fills"]), 11)
        self.assertEqual(len(data["world"]), 8)
        templates = {}
        for key, fill in data["fills"].items():
            row = market["fills"][int(fill["row"].split("/")[-1])]
            self.assertEqual(row["id"], key)
            for case, event in fill["world"].items():
                self.assertEqual(row["executed_at"], event["at"])
                self.assertEqual(event["fill"], case + "-market.html#fill-" + key)
            if fill["btc_template"]:
                templates[key] = fill["btc_template"]
        self.assertEqual(templates, {"orbit-T" + n: "T" + n for n in "123"})
        events = data["fills"]["orbit-T2"]["world"]
        self.assertNotEqual(events["normal"]["events"], events["revision"]["events"])
        self.assertFalse(events["unknown"]["events"])
        self.assertTrue(events["unknown"]["gaps"])
        self.assertEqual(len(data["btc"]), 13)
        for case, info in data["btc"].items():
            self.assertEqual(info["verified_sat"], 4996500 if case == "index" else None)
            self.assertEqual(set(info["entries"]), set(templates.values()))

    def test_portfolio_routes(self):
        stress = self.data["stress"]
        self.assertEqual(stress["decision"], "hold")
        self.assertEqual(stress["check_count"], 38880)
        count = 0
        for key, route in stress["paths"].items():
            record = self.read(pilots.STRESS + route["record"])
            for case, steps in route["checks"].items():
                for i, url in enumerate(steps):
                    self.assertEqual(url, f"{key}.html#check-{i + 1}-{case}-0")
                    checks = record["estimates"][i][case]["checks"]
                    self.assertEqual(len(checks), len(stress["cases"][case]["rules"]))
                    count += len(checks)
        self.assertEqual(count, 38880)

    def test_read_only_replay(self):
        self.assertEqual(pilots.run(self.root, True), self.summary)
        with self.assertRaises(FileExistsError):
            pilots.run(self.root)
        path = self.root / "trace.json"
        original = path.read_bytes()
        try:
            wrong = original.replace(b"orbit-T2", b"orbit-T4")
            path.write_bytes(wrong)
            with self.assertRaises(ValueError):
                pilots.run(self.root, True)
            self.assertEqual(path.read_bytes(), wrong)
        finally:
            path.write_bytes(original)
