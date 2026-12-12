"""Inspect a local export before preparing a normalized USD trade CSV."""

from __future__ import annotations

import argparse
import csv
from fractions import Fraction
from hashlib import sha256
import io
import json
from pathlib import Path
import sys

from .review_trades import _COLUMNS, _apply_fill, _read_fill


def _mapping_object(pairs: list[tuple[str, object]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("column map contains a duplicate JSON key")
    return result


def _column_map(header: list[str], mapping: bytes | None) -> dict[str, str]:
    if any(not name.strip() for name in header):
        raise ValueError("CSV header contains a blank column name")
    if len(set(header)) != len(header):
        raise ValueError("CSV contains a duplicate header name")
    if mapping is None:
        if set(header) != set(_COLUMNS):
            raise ValueError("CSV header requires the normalized fields, or an explicit --map")
        return {name: name for name in _COLUMNS}
    try:
        columns = json.loads(mapping.decode("utf-8-sig"), object_pairs_hook=_mapping_object)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("column map must contain valid UTF-8 JSON") from error
    if not isinstance(columns, dict):
        raise ValueError("column map must be a JSON object")
    if set(columns) != set(_COLUMNS) or not all(isinstance(name, str) and name for name in columns.values()):
        raise ValueError("column map must assign all nine normalized fields to source column names")
    if len(set(columns.values())) != len(columns):
        raise ValueError("column map must use a distinct source column for each field")
    if missing := sorted(set(columns.values()) - set(header)):
        raise ValueError(f"mapped source columns are missing from the header: {', '.join(missing)}")
    return {name: columns[name] for name in _COLUMNS}


def _issue(message: str, source_line: int | None = None, source_end_line: int | None = None) -> dict:
    return {"source_line": source_line, "source_end_line": source_end_line, "message": message}


def preflight(payload: bytes, mapping: bytes | None = None) -> tuple[dict, bytes]:
    """Return a local receipt and, when the full export passes, normalized CSV bytes."""
    issues = []
    receipt = {
        "status": "blocked",
        "source_sha256": sha256(payload).hexdigest(),
        "source_columns": [],
        "column_map": {},
        "unmapped_columns": [],
        "source_records": 0,
        "date_range": None,
        "position_check": "not_evaluated",
        "ending_positions": None,
        "normalized_sha256": None,
        "row_map": [],
        "issues": issues,
    }
    try:
        text = payload.decode("utf-8-sig")
    except UnicodeDecodeError:
        issues.append(_issue("CSV must use UTF-8 (an optional BOM is supported)"))
        return receipt, b""
    rows = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        header = next(rows, None)
        if not header:
            raise ValueError("CSV must start with a header")
        receipt["source_columns"] = header
        columns = _column_map(header, mapping)
    except csv.Error:
        issues.append(_issue("invalid CSV syntax in the header", 1, rows.line_num))
        return receipt, b""
    except ValueError as error:
        issues.append(_issue(str(error), 1, rows.line_num or None))
        return receipt, b""

    receipt["column_map"] = columns
    receipt["unmapped_columns"] = [name for name in header if name not in columns.values()]
    indexes = [header.index(columns[name]) for name in _COLUMNS]
    ids: set[str] = set()
    fills = []
    row_map = []
    normalized = io.StringIO(newline="")
    writer = csv.writer(normalized, lineterminator="\n")
    writer.writerow(_COLUMNS)
    source_line = rows.line_num + 1
    try:
        for record in rows:
            first_line, last_line = source_line, rows.line_num
            source_line = last_line + 1
            if not record:
                continue
            receipt["source_records"] += 1
            if len(record) != len(header):
                issues.append(_issue("CSV record has a different column count from the header", first_line, last_line))
                continue
            values = [record[index] for index in indexes]
            try:
                fill, _ = _read_fill(dict(zip(_COLUMNS, values, strict=True)), first_line, ids)
                # The report generator recognizes US stocks by a .US suffix or a 1–5 letter bare ticker.
                if not fill.symbol.endswith(".US") and len(fill.symbol) > 5:
                    raise ValueError("expected a US equity symbol with .US or a bare ticker of up to five letters")
            except (ValueError, ArithmeticError) as error:
                issues.append(_issue(str(error), first_line, last_line))
                continue
            fills.append(fill)
            writer.writerow(values)
            row_map.append(
                {"normalized_record": len(fills) + 1, "source_line": first_line, "source_end_line": last_line}
            )
    except csv.Error:
        issues.append(_issue("invalid CSV syntax; remaining records could not be read", source_line, rows.line_num))
    if issues:
        return receipt, b""
    if not fills:
        issues.append(_issue("trade CSV contains no fills"))
        return receipt, b""

    ordered = sorted(fills, key=lambda fill: (fill.timestamp, fill.line))
    receipt["date_range"] = f"{ordered[0].timestamp[:10]} ~ {ordered[-1].timestamp[:10]}"
    end_line = {entry["source_line"]: entry["source_end_line"] for entry in row_map}
    quantities: dict[str, Fraction] = {}
    for fill in ordered:
        if _apply_fill(quantities, fill) < 0:
            issues.append(_issue("sell exceeds recorded long holdings", fill.line, end_line[fill.line]))
    remaining = {symbol: str(quantity) for symbol, quantity in quantities.items() if quantity}
    receipt["ending_positions"] = remaining
    if remaining:
        issues.append(_issue("all recorded positions must be closed at the end of the CSV"))
    if issues:
        receipt["position_check"] = "unbalanced"
        return receipt, b""

    output = normalized.getvalue().encode("utf-8")
    receipt.update(
        status="ready", position_check="closed", normalized_sha256=sha256(output).hexdigest(), row_map=row_map
    )
    return receipt, output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Local UTF-8 trade export")
    parser.add_argument("--map", type=Path, help="JSON object mapping normalized fields to source column names")
    parser.add_argument("--emit-normalized", action="store_true", help="Write checked CSV to stdout instead of JSON")
    args = parser.parse_args()
    try:
        receipt, output = preflight(args.source.read_bytes(), args.map.read_bytes() if args.map else None)
        if args.emit_normalized and output:
            sys.stdout.buffer.write(output)
        else:
            print(json.dumps(receipt, indent=2), file=sys.stderr if args.emit_normalized else sys.stdout)
    except OSError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    return 0 if output else 2


if __name__ == "__main__":
    raise SystemExit(main())
