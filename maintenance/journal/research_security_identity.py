"""Check a local research ZIP's stock identifiers against its original TICKERS snapshot."""

from __future__ import annotations

import argparse
import csv
import io
import sys
import zipfile
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from .research_bundle_check import (
    MAX_BUNDLE_BYTES,
    _date,
    _digest,
    _json_bytes,
    _parse_json,
    verify_bundle,
)

_MAX_MANIFEST_BYTES = 1024 * 1024
_TICKER_COLUMNS = (
    "table",
    "ticker",
    "permaticker",
    "firstpricedate",
    "lastpricedate",
)


def _read_local(path: str | Path, limit: int, label: str) -> bytes:
    with Path(path).open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"{label} exceeds its byte limit")
    return data


def _match_stocks(
    ticker_bytes: bytes, facts: dict[str, Any], coverage: dict[str, Any]
) -> dict[str, Any]:
    if (
        facts.get("sha256") != _digest(ticker_bytes)
        or type(facts.get("bytes")) is not int
        or facts["bytes"] != len(ticker_bytes)
    ):
        raise ValueError(
            "TICKERS snapshot hash or byte count does not match the manifest"
        )
    candidates: dict[str, dict[str, tuple[str, str]]] = {
        ticker: {} for ticker in coverage
    }
    with io.TextIOWrapper(
        io.BytesIO(ticker_bytes), encoding="utf-8", newline=""
    ) as text:
        reader = csv.reader(text, strict=True)
        header = next(reader, [])
        if (
            header != facts.get("cols")
            or len(header) != len(set(header))
            or not set(_TICKER_COLUMNS).issubset(header)
        ):
            raise ValueError(
                "TICKERS snapshot columns do not match the manifest or contract"
            )
        table, ticker, permaticker, first, last = (
            header.index(column) for column in _TICKER_COLUMNS
        )
        count = 0
        for count, row in enumerate(reader, start=1):
            if len(row) != len(header):
                raise ValueError("invalid TICKERS row width")
            symbol = row[ticker].strip().upper()
            if row[table] != "stocks" or symbol not in coverage:
                continue
            start, end = row[first], row[last]
            if start:
                _date(start)
            if end:
                _date(end)
            if start and end and start > end:
                raise ValueError("invalid TICKERS price coverage interval")
            observed = coverage[symbol]
            if (start and start > observed["last_date"]) or (
                end and end < observed["first_date"]
            ):
                continue
            identifier = row[permaticker].strip()
            if not identifier:
                raise ValueError(
                    "missing permanent identifier in a candidate stock row"
                )
            if identifier in candidates[symbol]:
                raise ValueError(
                    "duplicate permanent identifier in candidate stock rows"
                )
            candidates[symbol][identifier] = (start, end)
        if (
            type(facts.get("lines_minus_header")) is not int
            or count != facts["lines_minus_header"]
        ):
            raise ValueError("TICKERS row count does not match the manifest")

    matches: dict[str, Any] = {}
    for symbol, observed in coverage.items():
        stock_rows = candidates[symbol]
        if len(stock_rows) > 1:
            matches[symbol] = {"status": "ambiguous", "candidates": len(stock_rows)}
            continue
        if not stock_rows:
            matches[symbol] = {"status": "no_match"}
            continue
        identifier, (start, end) = next(iter(stock_rows.items()))
        if (
            not start
            or not end
            or start > observed["first_date"]
            or end < observed["last_date"]
        ):
            matches[symbol] = {"status": "insufficient_coverage"}
            continue
        matches[symbol] = {
            "status": "matched",
            "permaticker": identifier,
            "first_price_date": start,
            "last_price_date": end,
        }
    return matches


def verify_research_security_identity(
    bundle_path: str | Path,
    manifest_path: str | Path,
    tickers_path: str | Path,
    *,
    expected_package_id: str | None = None,
) -> dict[str, Any]:
    """Return provider-scoped identifiers and archived extraction times."""
    summary = verify_bundle(bundle_path, expected_package_id=expected_package_id)
    archive_bytes = _read_local(bundle_path, MAX_BUNDLE_BYTES, "research ZIP")
    if _digest(archive_bytes) != summary["archive_sha256"]:
        raise ValueError("research ZIP changed after verification")
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        metadata = _parse_json(archive.read("metadata.json"))
    manifest_bytes = _read_local(manifest_path, _MAX_MANIFEST_BYTES, "source manifest")
    manifest_sha256 = _digest(manifest_bytes)
    if metadata["manifest_sha256"] is None:
        raise ValueError("research ZIP has no bound source manifest")
    if manifest_sha256 != metadata["manifest_sha256"]:
        raise ValueError("source manifest hash does not match the research ZIP")
    manifest = _parse_json(manifest_bytes)
    stocks = manifest.get("stocks") if isinstance(manifest, dict) else None
    tickers = manifest.get("tickers") if isinstance(manifest, dict) else None
    if not isinstance(stocks, dict) or not isinstance(tickers, dict):
        raise ValueError("source manifest must include stocks and tickers records")
    if (
        stocks.get("sha256") != summary["snapshot_sha256"]
        or stocks.get("pulled_at") != metadata["extracted_at"]
    ):
        raise ValueError("source manifest stock record disagrees with the research ZIP")

    ticker_bytes = _read_local(tickers_path, MAX_BUNDLE_BYTES, "TICKERS snapshot")
    matches = _match_stocks(ticker_bytes, tickers, summary["observed_coverage"])
    extracted = tickers.get("pulled_at")
    timezone = "unknown"
    if extracted is not None:
        if not isinstance(extracted, str):
            raise ValueError("invalid TICKERS extraction timestamp")
        if datetime.fromisoformat(extracted).tzinfo is not None:
            timezone = "recorded_in_timestamp"
    return {
        "package_id": summary["package_id"],
        "archive_sha256": summary["archive_sha256"],
        "price_snapshot_sha256": summary["snapshot_sha256"],
        "price_extracted_at": metadata["extracted_at"],
        "price_extracted_at_timezone": metadata["extracted_at_timezone"],
        "source_manifest_sha256": manifest_sha256,
        "identity_source": "Sharadar TICKERS stocks",
        "ticker_snapshot_sha256": tickers["sha256"],
        "ticker_extracted_at": extracted,
        "ticker_extracted_at_timezone": timezone,
        "point_in_time_verified": False,
        "matches": matches,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--tickers", type=Path, required=True)
    parser.add_argument("--expected-id")
    args = parser.parse_args(argv)
    try:
        receipt = verify_research_security_identity(
            args.bundle,
            args.manifest,
            args.tickers,
            expected_package_id=args.expected_id,
        )
    except (OSError, ValueError, csv.Error, zipfile.BadZipFile) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    sys.stdout.write(_json_bytes(receipt).decode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
