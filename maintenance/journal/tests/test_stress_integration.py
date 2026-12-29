"""Replay public synthetic vectors and verify the owner links without importing a model runtime."""

from collections import defaultdict
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from maintenance.journal.examples import combined_stress as stress
from maintenance.journal.strategy_card import digest, encode


class StressIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name) / "trial"
        cls.summary = stress.trial(cls.root)
        cls.trace = cls.load("trace.json")
        cls.report = cls.load("result.json")

    @classmethod
    def load(cls, name):
        return json.loads((cls.root / name).read_bytes())

    def test_replay_equal_groups_and_seed_support(self):
        self.assertEqual(stress.verify(self.root), self.summary)
        self.assertEqual(len(self.summary["files"]), 420)
        self.assertEqual(
            self.summary["macro_sha256"], "8dc83cf72f1e69bd3d84195a1ab34b1208020f45140b134369edd6f0e1476bb6"
        )
        with self.assertRaises(FileExistsError):
            stress.trial(self.root)
        self.assertEqual(self.report["decision"], "hold")
        self.assertEqual(self.report["gates"], dict(memory=None, time=None, gain=True, valid=True, repeat=None))
        self.assertEqual(
            self.report["seed_support"],
            {"sell/cross/higher": [89], "sell/gap/higher": [43, 89], "sell/gap/lower": [17, 89]},
        )
        self.assertEqual(self.report["new"]["counts"], sorted(self.report["seed_support"]))
        self.assertEqual(self.report["new"]["pairs"], [])
        self.assertEqual([v["valid"] for v in self.report["summary"].values()], [24] * 3)
        print("Stress: 72 paths, 38880 checks, 420 files SHA256", self.summary["stress_sha256"])

    def test_all_six_cases_and_exact_evidence_links(self):
        self.assertEqual(len(self.trace["paths"]), 72)
        self.assertEqual(len(self.trace["cases"]), 6)
        counts = defaultdict(lambda: defaultdict(list))
        total = 0
        for case, info in self.trace["cases"].items():
            raw = (self.root / info["input"]).read_bytes()
            self.assertEqual(digest(raw), info["sha256"])
            self.assertEqual(digest(encode(json.loads(raw))), info["canonical_sha256"])
        for key, route in self.trace["paths"].items():
            item = self.load(route["record"])
            method = key.split("-")[0]
            self.assertEqual(route["origin"], item["origin"])
            self.assertEqual(route["execution"]["key"], item["execution"]["key"])
            if item["execution"]["key"]:
                counts[method][item["execution"]["key"]].append(key)
            hits = defaultdict(list)
            html = (self.root / (key + ".html")).read_text(encoding="utf-8")
            for step, estimates in enumerate(item["estimates"]):
                for case, data in estimates.items():
                    for j, check in enumerate(data["checks"]):
                        previous = self.report["initial"][case]["checks"][j]
                        total += 1
                        if previous["state"] == "pass" and check["state"] == "breach":
                            hits[check["kind"] + "/" + check["subject"]].append(
                                f"/estimates/{step}/{case}/checks/{j}"
                            )
                        link = self.trace["cases"][case]["rules"][j]
                        self.assertIn(f'id="check-{step+1}-{case}-{j}" href="{link}"', html)
            self.assertEqual(
                {k: sorted(v) for k, v in hits.items()},
                {k: sorted(r["check"] for r in refs) for k, refs in route["risk"].items()},
            )
            for kind in hits:
                counts[method][kind].append(key)
        self.assertEqual(total, 38880)
        for method, summary in self.report["summary"].items():
            self.assertEqual(counts[method], summary["counts"])
        anchors = {}
        for path in self.root.glob("*.html"):
            html = path.read_text(encoding="utf-8")
            for url in set(re.findall('href="([^"]+)"', html)):
                name, _, anchor = url.partition("#")
                target = self.root / name if name else path
                if target not in anchors:
                    self.assertTrue(target.is_file())
                    anchors[target] = (
                        set(re.findall('id="([^"]+)"', target.read_text(encoding="utf-8"))) if anchor else set()
                    )
                if anchor:
                    if not anchors[target]:
                        anchors[target] = set(re.findall('id="([^"]+)"', target.read_text(encoding="utf-8")))
                    self.assertIn(anchor, anchors[target])

    def test_reject_changed_evidence_or_mixed_outputs(self):
        baseline = dict(
            files={
                k.removeprefix("baseline/"): v
                for k, v in self.summary["files"].items()
                if k.startswith("baseline/")
            },
            macro_sha256=self.summary["macro_sha256"],
        )
        expected = {p.name: p.read_bytes() for p in self.root.iterdir() if p.is_file()}
        for name in ("result.json", "trace.json", "kronos-03.json", "bootstrap-01.html", "fixed-02.json"):
            path = self.root / name
            try:
                path.write_bytes(b"{}")
                with self.assertRaises(ValueError):
                    stress._check(self.root, baseline, expected)
            finally:
                path.write_bytes(expected[name])
        extra = self.root / "foreign.json"
        try:
            extra.write_bytes(b"{}")
            with self.assertRaises(ValueError):
                stress._check(self.root, baseline, expected)
        finally:
            extra.unlink()
        snap = self.root / stress.PORTFOLIO / "index.input.json"
        raw = snap.read_bytes()
        try:
            snap.write_bytes(raw + b" ")
            with self.assertRaises(ValueError):
                stress._inputs(self.root)
        finally:
            snap.write_bytes(raw)
