import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from maintenance.journal import execution_identity as identity
from maintenance.journal.examples import identity_trial as demo
from maintenance.journal.examples import session_trial


class ExecutionIdentity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name) / "demo"
        cls.summary = demo.trial(cls.root)

    def trace(self, case):
        return json.loads((self.root / case / "review/trace.json").read_bytes())

    def test_equal_count_replacement_and_cross_day_swap(self):
        for case, issue in (("substituted", "unexpected_id"), ("wrong_day", "wrong_day"), ("same_id_changed", "at")):
            old, payload = identity.sessions.compare(self.root / case / "source", session_trial.PIN)
            self.assertIsNotNone(payload)
            self.assertEqual(old["verified"]["net"], "1.61")
            trace = self.trace(case)
            self.assertIsNone(trace["verified"])
            self.assertTrue(any(issue in row["issues"] for row in trace["rows"]))
            self.assertFalse((self.root / case / "review/trades.csv").exists())
        bad = [r for r in self.trace("wrong_day")["rows"] if "wrong_day" in r["issues"]]
        self.assertEqual(
            [(r["id"], r["expected"], r["statement"]) for r in bad],
            [("S004", "/executions/3", "/entries/0"), ("S003", "/executions/2", "/entries/0")],
        )

    def test_duplicate_marks_both_observations(self):
        rows = self.trace("duplicate")["rows"]
        self.assertEqual([r["statement"] for r in rows if "duplicate_id" in r["issues"]], ["/entries/0", "/entries/1"])
        self.assertEqual([r["id"] for r in rows if "missing_id" in r["issues"]], ["S002"])

    def test_matched_output_and_inherited_controls(self):
        self.assertEqual(len(self.summary["files"]), 118)
        matched = self.trace("matched")
        self.assertEqual(matched["verified"]["execution_count"], 5)
        self.assertEqual(matched["verified"]["net"], "1.61")
        self.assertEqual(len(matched["session"]["pairs"]), 3)
        for case in ("missing", "fees", "off_hours"):
            self.assertIsNone(self.trace(case)["verified"])
        self.assertTrue(self.trace("fees")["session"]["issues"])
        print("Identity: 8 cases, 118 files SHA256", self.summary["sha256"])

    def test_pins_schema_and_replay(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "inputs"
            demo.inputs(root, "matched")
            source, manifest = root / "source", root / "manifest.json"
            raw = manifest.read_bytes()
            with self.assertRaises(ValueError):
                identity.compare(source, session_trial.PIN, raw, "0" * 64)
            for field, value in (("account", "OTHER"), ("schedule_sha256", "0" * 64), ("executions", [])):
                doc = json.loads(raw)
                doc[field] = value
                changed = identity.encode(doc)
                with self.assertRaises(ValueError):
                    identity.compare(source, session_trial.PIN, changed, identity.digest(changed))
            args = (source, session_trial.PIN, manifest, identity.digest(raw), root / "review")
            self.assertTrue(identity.review(*args))
            (root / "review/trace.json").write_bytes(b"{}")
            with self.assertRaises(ValueError):
                identity.review(*args, verify=True)
