"""Compare two saved SEC Form 4 index snapshots after checking both file hashes."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any

from .research_bundle_check import _json_bytes
from .sec_form4_evidence import _with_offset, build_form4_receipt

_FIELDS = ("form", "filing_date", "period_of_report")
_MICROSECOND = timedelta(microseconds=1)


def _comparison(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    """Compare receipts already verified against the same CIK and accession."""
    fields = {}
    for field in _FIELDS:
        first, second = left[field], right[field]
        if first is None or second is None:
            fields[field] = "missing"
        else:
            fields[field] = "match" if first == second else "conflict"

    first = left["edgar_accepted_at"]
    second = right["edgar_accepted_at"]
    difference = None
    fields["edgar_accepted_at"] = "missing"
    if first is not None and second is not None:
        first_time = _with_offset(first, "left EDGAR acceptance time")
        second_time = _with_offset(second, "right EDGAR acceptance time")
        difference = abs(second_time - first_time) // _MICROSECOND
        fields["edgar_accepted_at"] = "conflict" if difference else "match"
    status = next(
        (value for value in ("conflict", "missing") if value in fields.values()),
        "match",
    )
    return {
        "schema_version": 1,
        "kind": "sec_form4_index_comparison",
        "status": status,
        "field_status": fields,
        "acceptance_difference_microseconds": (
            str(difference) if difference is not None else None
        ),
        "same_snapshot": left["source"]["sha256"] == right["source"]["sha256"],
        "left": left,
        "right": right,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("left", type=Path, help="first saved submissions JSON")
    parser.add_argument("right", type=Path, help="second saved submissions JSON")
    parser.add_argument("--cik", required=True)
    parser.add_argument("--accession", required=True)
    parser.add_argument("--as-of", help="shared cutoff for the two retrieval records")
    parser.add_argument(
        "--output", type=Path, help="write the report to a new JSON file"
    )
    for side in ("left", "right"):
        parser.add_argument(
            f"--{side}-sha256", required=True, help="recorded file hash"
        )
        parser.add_argument(f"--{side}-retrieved-at", required=True)
        parser.add_argument(f"--{side}-retrieved-from", help="public acquisition URL")
    args = parser.parse_args(argv)

    snapshots = []
    for side in ("left", "right"):
        try:
            receipt = build_form4_receipt(
                getattr(args, side),
                cik=args.cik,
                accession=args.accession,
                retrieved_at=getattr(args, f"{side}_retrieved_at"),
                expected_sha256=getattr(args, f"{side}_sha256"),
                as_of=args.as_of,
                retrieved_from=getattr(args, f"{side}_retrieved_from"),
            )
        except (OSError, ValueError) as error:
            print(f"error: {side} snapshot: {error}", file=sys.stderr)
            return 2
        snapshots.append(receipt)

    report = _json_bytes(_comparison(*snapshots))
    if args.output is None:
        sys.stdout.write(report.decode("utf-8"))
    else:
        from .review_bundle import _publish_new_file

        try:
            _publish_new_file(args.output, report)
        except OSError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
