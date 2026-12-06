"""Create an offline timeline receipt for a Form 4 in an SEC submissions snapshot."""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from .research_bundle_check import (
    _check_digest,
    _date,
    _digest,
    _json_bytes,
    _parse_json,
)

MAX_SOURCE_BYTES = 16 * 1024 * 1024
_ACCESSION = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
_TICKER = re.compile(r"[A-Z0-9][A-Z0-9./^\-]{0,31}")
_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-5][0-9])"
)
_COLUMNS = ("accessionNumber", "form", "filingDate", "reportDate", "acceptanceDateTime")
_RETRIEVAL_URL = re.compile(r"https://[A-Za-z0-9.-]+/[!-~]*")


def _form4_source(url: str, sha256: str, retrieved_from: str | None) -> dict[str, str]:
    source = {"url": url, "sha256": sha256}
    if retrieved_from is not None:
        if (
            not isinstance(retrieved_from, str)
            or len(retrieved_from) > 512
            or not _RETRIEVAL_URL.fullmatch(retrieved_from)
            or any(char in retrieved_from for char in "?#\\")
        ):
            raise ValueError(
                "retrieval URL must be HTTPS without credentials, query or fragment"
            )
        source["retrieved_from"] = retrieved_from
    return source


def _indexed_cik(value: Any) -> str:
    raw = str(value) if type(value) is int else value
    if (
        not isinstance(raw, str)
        or not re.fullmatch(r"[0-9]{1,10}", raw)
        or not int(raw)
    ):
        raise ValueError("CIK must contain one to ten digits and be nonzero")
    return raw.zfill(10)


def _with_offset(value: Any, label: str) -> datetime:
    if (
        not isinstance(value, str)
        or not _TIMESTAMP.fullmatch(value)
        or value.endswith("-00:00")
    ):
        raise ValueError(f"{label} needs an ISO timestamp with a known UTC offset")
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{label} is not a valid timestamp") from None


def _recent_filing(document: dict[str, Any], accession: str) -> dict[str, Any]:
    filings = document.get("filings")
    recent = filings.get("recent") if isinstance(filings, dict) else None
    if not isinstance(recent, dict):
        raise ValueError("expected an SEC company submissions filings.recent object")
    columns = [recent.get(key) for key in _COLUMNS]
    if (
        any(not isinstance(column, list) for column in columns)
        or len({len(column) for column in columns}) != 1
    ):
        raise ValueError("SEC submissions columns are missing or misaligned")
    indexes = [index for index, value in enumerate(columns[0]) if value == accession]
    if len(indexes) != 1:
        raise ValueError("accession must occur once in filings.recent")
    return {
        key: values[indexes[0]] for key, values in zip(_COLUMNS, columns, strict=True)
    }


def _indexed_tickers(value: Any) -> list[str]:
    if not isinstance(value, list):
        raise ValueError("SEC index tickers must be an array")
    tickers = set()
    for item in value:
        if not isinstance(item, str):
            raise ValueError("invalid ticker in the SEC index")
        ticker = item.strip()
        if not ticker.isascii() or not _TICKER.fullmatch(ticker.upper()):
            raise ValueError("invalid ticker in the SEC index")
        tickers.add(ticker.upper())
    return sorted(tickers)


def build_form4_receipt(
    snapshot: str | Path | bytes,
    *,
    cik: str,
    accession: str,
    retrieved_at: str,
    expected_sha256: str | None = None,
    as_of: str | None = None,
    retrieved_from: str | None = None,
) -> dict[str, Any]:
    """Verify one locally archived index row and preserve each distinct date."""
    expected_cik = _indexed_cik(cik)
    if not _ACCESSION.fullmatch(accession):
        raise ValueError("invalid accession number")
    retrieval_time = _with_offset(retrieved_at, "retrieval time")
    cutoff = _with_offset(as_of, "research cutoff") if as_of is not None else None
    if expected_sha256 is not None:
        _check_digest(expected_sha256)
    if isinstance(snapshot, bytes):
        raw = snapshot
    else:
        with Path(snapshot).open("rb") as stream:
            raw = stream.read(MAX_SOURCE_BYTES + 1)
    if len(raw) > MAX_SOURCE_BYTES:
        raise ValueError("SEC submissions snapshot exceeds its byte limit")
    sha256 = _digest(raw)
    if expected_sha256 is not None and expected_sha256 != sha256:
        raise ValueError("SEC submissions snapshot SHA256 mismatch")
    document = _parse_json(raw)
    if (
        not isinstance(document, dict)
        or _indexed_cik(document.get("cik")) != expected_cik
    ):
        raise ValueError("indexed CIK does not match the requested CIK")

    row = _recent_filing(document, accession)
    if row["form"] not in ("4", "4/A"):
        raise ValueError("accession is not Form 4 or Form 4/A")
    filing_date = _date(row["filingDate"]).isoformat()
    period = row["reportDate"]
    report_date = None if period in ("", None) else _date(period).isoformat()
    accepted = row["acceptanceDateTime"]
    if accepted in ("", None):
        accepted = None
    else:
        _with_offset(accepted, "EDGAR acceptance time")

    result = {
        "schema_version": 1,
        "kind": "sec_form4_filing_index",
        "indexed_cik": expected_cik,
        "accession_number": accession,
        "form": row["form"],
        "period_of_report": report_date,
        "filing_date": filing_date,
        "edgar_accepted_at": accepted,
        "first_public_at": None,
        "retrieved_at": retrieved_at,
        "retrieval_evidence": "caller_recorded",
        "as_of": as_of,
        "retrieved_by_cutoff": retrieval_time <= cutoff if cutoff is not None else None,
        "source": _form4_source(
            f"https://data.sec.gov/submissions/CIK{expected_cik}.json",
            sha256,
            retrieved_from,
        ),
    }
    if "tickers" in document:
        result["indexed_tickers"] = _indexed_tickers(document["tickers"])
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--cik", required=True)
    parser.add_argument("--accession", required=True)
    parser.add_argument("--retrieved-at", required=True)
    parser.add_argument("--expected-sha256")
    parser.add_argument("--as-of")
    parser.add_argument(
        "--retrieved-from", help="public HTTPS URL where the local file was obtained"
    )
    args = parser.parse_args(argv)
    try:
        result = build_form4_receipt(
            args.snapshot,
            cik=args.cik,
            accession=args.accession,
            retrieved_at=args.retrieved_at,
            expected_sha256=args.expected_sha256,
            as_of=args.as_of,
            retrieved_from=args.retrieved_from,
        )
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    sys.stdout.write(_json_bytes(result).decode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
