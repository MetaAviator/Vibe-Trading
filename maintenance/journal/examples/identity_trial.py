"""Reproduce execution-identity checks from a hand-authored independent manifest."""

import argparse
import json
from pathlib import Path

from . import session_trial
from ..execution_identity import review
from ..ibkr_flex import digest, encode

CASES = ("matched", "substituted", "duplicate", "wrong_day", "same_id_changed", "missing", "fees", "off_hours")


def manifest():
    rows = (
        ("S001", "AAA", "20260105;100000", "2", "-40", "0.24"),
        ("S002", "BBB", "20260105;103000", "1", "-100", "0"),
        ("S003", "AAA", "20260107;110000", "-1", "22", "0.10"),
        ("S004", "AAA", "20260109;110001", "-1", "23", "0.10"),
        ("S005", "BBB", "20260109;150000", "-1", "97", "-0.05"),
    )
    fields = ("id", "symbol", "at", "quantity", "gross", "fee")
    return encode(
        dict(
            schema="execution-manifest-v1",
            account="DEMO123",
            schedule_sha256=session_trial.PIN,
            executions=[dict(zip(fields, row, strict=True)) for row in rows],
        )
    )


def inputs(root, case):
    source = root / "source"
    source_case = {"missing": "missing_day", "fees": "fee_gap", "off_hours": "late"}.get(case, "matched")
    session_trial.inputs(source, source_case)
    for day, old, new in {
        "substituted": [("20260107", b"S003", b"X003")],
        "duplicate": [("20260105", b"S002", b"S001")],
        "wrong_day": [("20260107", b"S003", b"S004"), ("20260109", b"S004", b"S003")],
        "same_id_changed": [("20260107", b";110000", b";110001")],
    }.get(case, []):
        for path in (source / "active" / day).iterdir():
            path.write_bytes(path.read_bytes().replace(old, new))
    (root / "manifest.json").write_bytes(manifest())


def trial(root):
    root.mkdir(parents=True)
    pin = digest(manifest())
    for case in CASES:
        path = root / case
        inputs(path, case)
        args = (path / "source", session_trial.PIN, path / "manifest.json", pin, path / "review")
        for verify in (False, True):
            if review(*args, verify) != (case == "matched"):
                raise ValueError("unexpected identity outcome")
    files = {p.relative_to(root).as_posix(): digest(p.read_bytes()) for p in root.rglob("*") if p.is_file()}
    return dict(manifest_pin=pin, files=files, sha256=digest(encode(files)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    print(json.dumps(trial(parser.parse_args().directory), sort_keys=True, indent=2))
