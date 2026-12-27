"""Replay research over the verified synthetic identity projection and fee evidence."""

import argparse
import csv
import json
from pathlib import Path
import sqlite3
import sys

from . import combined_scope
from .cross_market_trial import CASES, sample
from ..cross_market import _compare
from ..cross_market_receipt import render
from ..review_bundle import _read_bounded
from ..strategy_card import digest, encode
from ..venue_events import ASSETS

FIXED_REPORTS = "f2bfdddeeec820e35a0e5f6ba5f9091ba66befa0a0abfad71d99a59e87da7910"


def _reports(scope):
    ledger = json.loads(_read_bounded(scope / "identity.json"))
    original = json.loads(_read_bounded(scope / "index.json"))
    if not ledger["complete"] or ledger["scope"] != original["scope"]:
        raise ValueError("different venue scope")
    checked = set()
    for panel, source in zip(ledger["venues"], original["venues"], strict=True):
        if panel["venue"] != source["venue"] or panel["rows"][: len(source["rows"])] != source["rows"]:
            raise ValueError("original executions or fees changed")
        for row in source["rows"]:
            checked.add(panel["venue"] + "-" + row["trade"]["execution_id"])
        for row in panel["rows"]:
            # The fixed identity fixture uses ASSETS column order. Recover the clock
            # from the authenticated physical row without modifying the earlier report.
            asset = row["asset"]
            (ref,) = asset["refs"]
            mapping = dict(zip(ASSETS, next(csv.reader([ref["raw"]])), strict=True))
            if mapping["venue"] != panel["venue"] or mapping["base_id"] != asset["base_id"]:
                raise ValueError("mapping evidence differs")
            asset["obtained_at"] = mapping["obtained_at"]
    files = {}
    for case in CASES:
        report = _compare(ledger, sample(case))
        files[f"{case}.json"] = encode(report) + b"\n"
        files[f"{case}.html"] = render(report, case, CASES, checked=checked)
    pins = {k: digest(v) for k, v in files.items() if k.endswith(".json")}
    if digest(encode(pins)) != FIXED_REPORTS:
        raise ValueError("fixed research evidence changed")
    return files


def _check(root, baseline, expected):
    if {p.name for p in root.iterdir()} != expected.keys() | {"scope"}:
        raise ValueError("missing or extra market evidence")
    files = {"scope/" + k: v for k, v in baseline["files"].items()}
    for name, raw in expected.items():
        path = root / name
        if path.is_symlink() or _read_bounded(path) != raw:
            raise ValueError(f"market evidence differs from recomputation: {name}")
        files[name] = digest(raw)
    return dict(scope_sha256=baseline["scope_sha256"], market_sha256=digest(encode(files)), files=files)


def verify(root: Path):
    baseline = combined_scope.verify(root / "scope")
    return _check(root, baseline, _reports(root / "scope"))


def trial(root: Path):
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    baseline = combined_scope.trial(root / "scope")
    expected = _reports(root / "scope")
    for name, raw in expected.items():
        (root / name).write_bytes(raw)
    return _check(root, baseline, expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--verify", action="store_true", help="recompute without updating existing evidence")
    args = parser.parse_args()
    try:
        result = (verify if args.verify else trial)(args.directory)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        print(f"market trial: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
