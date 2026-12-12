"""Recompute a trade review ZIP and trace its FIFO matches to the source CSV."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
import sys
from zipfile import BadZipFile

from .preflight_trades import preflight
from .review_bundle import _SHA256, _publish_new_file, _read_bounded, verify_bundle


def verify_trade_lineage(
    source: bytes,
    bundle: bytes,
    *,
    expected_source_sha256: str,
    expected_bundle_sha256: str,
    mapping: bytes | None = None,
) -> dict:
    """Check the pre-recorded inputs, then link strict FIFO results to physical source rows."""
    for name, digest in (("source", expected_source_sha256), ("bundle", expected_bundle_sha256)):
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            raise ValueError(f"expected {name} SHA256 must contain 64 hexadecimal characters")
    source_sha256 = sha256(source).hexdigest()
    if source_sha256 != expected_source_sha256.lower():
        raise ValueError("original CSV SHA256 does not match the expected source SHA256")

    prepared, normalized = preflight(source, mapping)
    if prepared["status"] != "ready":
        raise ValueError("original CSV did not pass preflight; run preflight_trades for source row diagnostics")
    audit = verify_bundle(bundle, expected_sha256=expected_bundle_sha256, verify_fifo=True)
    if audit["source_sha256"] != prepared["normalized_sha256"]:
        raise ValueError("normalized CSV SHA256 does not match the review ZIP trades.csv")

    # Count logical records here. Embedded newlines can also appear in a normalized ID.
    records = csv.DictReader(io.StringIO(normalized.decode("utf-8"), newline=""), strict=True)
    originals = {
        row["execution_id"].strip(): original
        for row, original in zip(records, prepared["row_map"], strict=True)
    }
    for match in audit["fifo_matches"]:
        match["buy_source"] = originals[match["buy_execution_id"]]
        match["sell_source"] = originals[match["sell_execution_id"]]
    return {
        "status": "ok",
        "original_source_sha256": source_sha256,
        "normalized_sha256": prepared["normalized_sha256"],
        "column_map": prepared["column_map"],
        "review": audit,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="The original trade export")
    parser.add_argument("bundle", type=Path, help="The normalized trade and report ZIP")
    parser.add_argument("--map", type=Path, help="The column mapping used during preflight")
    parser.add_argument("--expected-source-sha256", required=True)
    parser.add_argument("--expected-bundle-sha256", required=True)
    parser.add_argument("--output-html", type=Path, help="Write the verified source rows to a new HTML receipt")
    args = parser.parse_args(argv)
    try:
        result = verify_trade_lineage(
            _read_bounded(args.source),
            _read_bounded(args.bundle),
            expected_source_sha256=args.expected_source_sha256,
            expected_bundle_sha256=args.expected_bundle_sha256,
            mapping=_read_bounded(args.map) if args.map else None,
        )
        if args.output_html is not None:
            from .review_receipt import render_receipt

            output = args.output_html.expanduser()
            if output.suffix.lower() != ".html":
                raise ValueError("HTML receipt output must be a new .html file")
            html = render_receipt(
                result["review"], matched_expected_sha256=True,
                original_source_sha256=result["original_source_sha256"],
            )
            _publish_new_file(output, html)
    except (OSError, ValueError, OverflowError, RecursionError, BadZipFile, csv.Error) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
