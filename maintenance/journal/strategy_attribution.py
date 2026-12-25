"""Reconcile strategy books against one local, hash-bound execution ledger."""

from __future__ import annotations

import argparse
from collections import defaultdict
import csv
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfoNotFoundError

from .review_bundle import _publish_new_file, _read_bounded
from .review_trades import Fill, _unique_object, _reject_json_constant
from .trade_performance import _fixed, _performance_with_fills, _positions, _summary

Book = tuple[str, str]
_HEADER = {
    "schema",
    "account_id",
    "portfolio_id",
    "mode",
    "source_sha256",
    "map_sha256",
    "runs",
    "allocations",
}
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")
_QUANTITY = re.compile(r"[0-9]{1,40}(?:\.[0-9]{1,40})?")


def _require(valid: object, message: str) -> None:
    if not valid:
        raise ValueError(message)


def _ids(row: dict, *fields: str) -> None:
    for field in fields:
        value = row.get(field)
        _require(isinstance(value, str) and _ID.fullmatch(value), f"invalid {field}")


def _allocations(raw: bytes, account: dict, fills: dict[str, Fill]) -> tuple[dict, dict]:
    doc = json.loads(
        raw.decode("utf-8-sig"), object_pairs_hook=_unique_object, parse_constant=_reject_json_constant
    )
    _require(
        isinstance(doc, dict) and set(doc) == _HEADER and doc["schema"] == "journal.allocations.v1",
        "expected a journal.allocations.v1 manifest",
    )
    _ids(doc, "account_id", "portfolio_id")
    _require(doc["mode"] in ("synthetic", "paper", "backtest"), "expected synthetic, paper or backtest data")
    for field in ("source_sha256", "map_sha256"):
        _require(doc[field] == account[field], f"{field} does not match input")
    _require(
        isinstance(doc["runs"], list) and isinstance(doc["allocations"], list),
        "expected runs and allocations lists",
    )
    runs: dict[str, Book] = {}
    for row in doc["runs"]:
        _require(
            isinstance(row, dict) and set(row) == {"strategy_id", "version", "run_id"}, "invalid run fields"
        )
        _ids(row, "strategy_id", "version", "run_id")
        _require(row["run_id"] not in runs, "duplicate run_id")
        runs[row["run_id"]] = (row["strategy_id"], row["version"])
    parts = defaultdict(dict)
    orders = {}
    order_for_fill = {}
    totals = defaultdict(Fraction)
    for index, row in enumerate(doc["allocations"], 1):
        _require(
            isinstance(row, dict)
            and set(row) == {"execution_id", "run_id", "decision_id", "order_id", "quantity"},
            f"allocation {index}: invalid fields",
        )
        _ids(row, "run_id", "decision_id", "order_id")
        execution, run, order = row["execution_id"], row["run_id"], row["order_id"]
        _require(
            isinstance(execution, str) and execution in fills, f"allocation {index}: unknown execution_id"
        )
        _require(run in runs, f"allocation {index}: unknown run_id")
        fill = fills[execution]
        book = runs[run]
        _require(book not in parts[execution], f"line {fill.line}: duplicate strategy version allocation")
        _require(
            order_for_fill.setdefault(execution, order) == order, f"line {fill.line}: conflicting order_id"
        )
        terms = (fill.symbol, fill.side)
        _require(orders.setdefault(order, terms) == terms, f"line {fill.line}: conflicting order terms")
        q = row["quantity"]
        _require(
            isinstance(q, str) and _QUANTITY.fullmatch(q) and Decimal(q) > 0,
            f"allocation {index}: invalid quantity",
        )
        qty = Fraction(q)
        totals[execution] += qty
        _require(
            totals[execution] <= Fraction(fill.quantity), f"line {fill.line}: allocated quantity exceeds fill"
        )
        # Fraction keeps recurring fee shares exact through FIFO and cent rounding.
        fee = Fraction(fill.fee) * qty / Fraction(fill.quantity)
        portion = replace(fill, quantity=Decimal(q), fee=fee)
        link = dict(run_id=run, decision_id=row["decision_id"], order_id=order, allocation_index=index)
        parts[execution][book] = (portion, link)
    return doc, parts


def _windows(closed: list[dict], start: str) -> dict:
    return dict(
        recent_30_days=dict(
            start_date=start, **_summary([t for t in closed if t["closed_at"][:10] >= start])
        ),
        history=_summary(closed),
    )


def _totals(rows: list[Fill]) -> dict:
    cash = fees = Fraction()
    positions = defaultdict(Fraction)
    for fill in rows:
        signed = Fraction(fill.quantity) * (1 if fill.side == "buy" else -1)
        positions[fill.symbol] += signed
        cash -= signed * Fraction(fill.price) + Fraction(fill.fee)
        fees += Fraction(fill.fee)
    return dict(
        net_trade_cash_exact=str(cash),
        incurred_fees_exact=str(fees),
        positions_exact={s: str(v) for s, v in sorted(positions.items()) if v},
    )


def _split(account: dict, fills: dict[str, Fill], parts: dict) -> tuple[dict, list, list]:
    # An incomplete flat-to-flat cycle can change the owner of every subsequent
    # FIFO leg. Keep the whole cycle outside strategy results until corrected.
    books = defaultdict(list)
    withheld = []
    excluded = []
    for cycle in account["closed"] + account["open"]:
        group = [fills[f["id"]] for f in cycle["fills"]]
        gaps = []
        for fill, original in zip(group, cycle["fills"], strict=True):
            total = sum(Fraction(p.quantity) for p, _ in parts[fill.identity].values())
            if total != Fraction(fill.quantity):
                gaps.append(
                    dict(
                        execution_id=fill.identity,
                        line=fill.line,
                        **({"end_line": original["end_line"]} if "end_line" in original else {}),
                        missing_quantity_exact=str(Fraction(fill.quantity) - total),
                    )
                )
        if gaps:
            withheld.append(
                dict(
                    symbol=cycle["symbol"],
                    execution_ids=[f.identity for f in group],
                    gaps=gaps,
                    closed_at=cycle["closed_at"],
                    realized_net_usd=cycle["realized_net_usd"],
                )
            )
            excluded.extend(group)
        else:
            for fill in group:
                for book, (portion, _) in parts[fill.identity].items():
                    books[book].append(portion)
    return books, withheld, excluded


def attribution(
    source: bytes,
    manifest: bytes,
    *,
    as_of: str,
    time_zone: str,
    opening_flat: bool,
    mapping: bytes | None = None,
    expected_manifest_sha256: str | None = None,
) -> dict:
    digest = sha256(manifest).hexdigest()
    if expected_manifest_sha256 is not None:
        _require(
            isinstance(expected_manifest_sha256, str) and expected_manifest_sha256.lower() == digest,
            "manifest SHA256 does not match expected digest",
        )
    account, ordered, end_lines = _performance_with_fills(
        source, as_of=as_of, time_zone=time_zone, opening_flat=opening_flat, mapping=mapping
    )
    fills = {f.identity: f for f in ordered}
    doc, parts = _allocations(manifest, account, fills)
    start = account["recent_30_days"]["start_date"]
    books, withheld, excluded = _split(account, fills, parts)
    by_strategy = defaultdict(list)
    all_closed = []
    allocated = []
    for book, rows in sorted(books.items()):
        strategy, version = book
        rows.sort(key=lambda f: (f.timestamp, f.line))
        try:
            closed, opened = _positions(rows, end_lines)
        except ValueError as error:
            raise ValueError(f"strategy {strategy} version {version}: {error}") from error
        for cycle in closed + opened:
            for row in cycle["fills"]:
                row.update(parts[row["id"]][book][1])
        by_strategy[strategy].append(
            dict(version=version, **_windows(closed, start), closed=closed, open=opened)
        )
        all_closed.extend(closed)
        allocated.extend(rows)
    strategies = []
    for strategy, versions in by_strategy.items():
        closed = [t for v in versions for t in v["closed"]]
        strategies.append(dict(strategy_id=strategy, versions=versions, **_windows(closed, start)))
    selected = ordered[: account["coverage"]["included_rows"]]
    original = _totals(selected)
    recombined = _totals(allocated + excluded)
    _require(original == recombined, "allocated and withheld records do not reconcile to account")
    combined = _windows(all_closed, start)
    # Separate rounding and different close dates can change booked P&L.
    # Cash, inventory and incurred fees must always reconcile exactly.
    delta = (
        {
            key: _fixed(Fraction(combined[key]["net_usd"]) - Fraction(account[key]["net_usd"]))
            for key in ("history", "recent_30_days")
        }
        if not withheld
        else None
    )
    return dict(
        schema="journal.attribution.v1",
        account_id=doc["account_id"],
        portfolio_id=doc["portfolio_id"],
        mode=doc["mode"],
        manifest_sha256=digest,
        manifest_digest_checked=expected_manifest_sha256 is not None,
        account=account,
        coverage=dict(
            status="empty" if not selected else "partial" if withheld else "complete",
            included_rows=len(selected),
            attributed_rows=len(selected) - len(excluded),
            withheld_rows=len(excluded),
        ),
        withheld=withheld,
        reconciliation=dict(
            account=original,
            attributed=_totals(allocated),
            withheld=_totals(excluded),
            recombined=recombined,
            closed_net_minus_account_usd=delta,
        ),
        attributed=combined,
        strategies=strategies,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--map", type=Path)
    parser.add_argument("--expected-manifest-sha256", help="Previously recorded allocation digest")
    parser.add_argument("--as-of", required=True, help="Inclusive YYYY-MM-DD HH:MM:SS")
    parser.add_argument("--time-zone", required=True)
    parser.add_argument("--opening-flat", required=True, action="store_true")
    parser.add_argument("--output-html", type=Path)
    args = parser.parse_args()
    try:
        result = attribution(
            _read_bounded(args.source),
            _read_bounded(args.manifest),
            as_of=args.as_of,
            time_zone=args.time_zone,
            opening_flat=args.opening_flat,
            expected_manifest_sha256=args.expected_manifest_sha256,
            mapping=_read_bounded(args.map) if args.map else None,
        )
        if args.output_html:
            from .attribution_receipt import render

            _require(args.output_html.suffix.lower() == ".html", "expected a new .html output path")
            _publish_new_file(args.output_html, render(result))
        print(json.dumps(result, indent=2))
    except (OSError, ValueError, ArithmeticError, ZoneInfoNotFoundError, csv.Error, RecursionError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
