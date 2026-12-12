"""Project only the archived Form 4 evidence available at a research cutoff."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path
import sys
from typing import Any

from .research_bundle_check import _check_digest, _json_bytes
from .sec_form4_evidence import _with_offset, build_form4_receipt
from .sec_form4_submission import build_form4_submission_receipt


def build_form4_as_of_view(
    source: str | Path,
    *,
    kind: str,
    cik: str,
    accession: str,
    as_of: str,
    retrieved_at: str | None = None,
    expected_sha256: str | None = None,
    retrieved_from: str | None = None,
) -> dict[str, Any]:
    """Require a recorded retrieval time and hash before reading the source."""
    if kind not in ("index", "submission"):
        raise ValueError("expected an index or complete submission")
    cutoff = _with_offset(as_of, "research cutoff")
    if expected_sha256 is not None:
        _check_digest(expected_sha256)

    evidence = None
    if retrieved_at is None:
        status = "retrieval_time_unknown"
    elif _with_offset(retrieved_at, "retrieval time") > cutoff:
        status = "retrieved_after_cutoff"
    elif expected_sha256 is None:
        status = "source_digest_unknown"
    else:
        common = {
            "accession": accession, "retrieved_at": retrieved_at, "as_of": as_of,
            "expected_sha256": expected_sha256, "retrieved_from": retrieved_from,
        }
        if kind == "index":
            evidence = build_form4_receipt(source, cik=cik, **common)
        else:
            evidence = build_form4_submission_receipt(source, issuer_cik=cik, **common)
        status = "available_from_capture"

    return {
        "schema_version": 1,
        "kind": "sec_form4_as_of",
        "as_of": as_of,
        "status": status,
        "evidence": evidence,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--kind", choices=("index", "submission"), required=True)
    parser.add_argument("--cik", required=True)
    parser.add_argument("--accession", required=True)
    parser.add_argument("--as-of", required=True)
    parser.add_argument("--retrieved-at")
    parser.add_argument("--expected-sha256")
    parser.add_argument(
        "--retrieved-from", help="public HTTPS URL where the local file was obtained"
    )
    args = parser.parse_args(argv)
    try:
        result = build_form4_as_of_view(
            args.source, kind=args.kind, cik=args.cik, accession=args.accession,
            as_of=args.as_of, retrieved_at=args.retrieved_at,
            expected_sha256=args.expected_sha256,
            retrieved_from=args.retrieved_from,
        )
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    sys.stdout.write(_json_bytes(result).decode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
