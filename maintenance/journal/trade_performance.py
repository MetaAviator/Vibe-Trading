"""Compare closed position cycles in the last 30 calendar days and all supplied history."""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from hashlib import sha256
import io
import json
from pathlib import Path
import sys
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .preflight_trades import _column_map
from .review_bundle import _publish_new_file, _read_bounded
from .review_trades import Fill, _apply_fill, _match_fills, _read_fill


def _fixed(value: Fraction | int, digits: int = 2) -> str:
    scale = 10**digits
    units = round(value * scale)
    return f"{'-' if units < 0 else ''}{abs(units) // scale}.{abs(units) % scale:0{digits}d}"


def _local_time(value: str, zone: ZoneInfo | timezone) -> datetime:
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is not None or dt.isoformat(sep=" ", timespec="seconds") != value:
        raise ValueError("use YYYY-MM-DD HH:MM:SS in source local time")
    if (
        dt.replace(tzinfo=zone).utcoffset()
        != dt.replace(tzinfo=zone, fold=1).utcoffset()
    ):
        raise ValueError("ambiguous or nonexistent local time")
    return dt


def _load(
    source: bytes, mapping: bytes | None, zone: ZoneInfo | timezone
) -> tuple[list[Fill], dict[int, int]]:
    # Reuse preflight fields and validation, but permit open positions at the cutoff.
    rows = csv.reader(io.StringIO(source.decode("utf-8-sig"), newline=""), strict=True)
    header = next(rows, [])
    columns = _column_map(header, mapping)
    indexes = {field: header.index(name) for field, name in columns.items()}
    ids: set[str] = set()
    fills = []
    end_lines: dict[int, int] = {}
    while True:
        line = rows.line_num + 1
        record = next(rows, None)
        if record is None:
            break
        if not record:
            continue
        if len(record) != len(header):
            raise ValueError(f"CSV line {line}: unexpected column count")
        fill, amount = _read_fill(
            {key: record[i] for key, i in indexes.items()}, line, ids
        )
        if not fill.symbol.endswith(".US") and len(fill.symbol) > 5:
            raise ValueError(f"CSV line {line}: invalid US equity symbol")
        if Fraction(amount) != Fraction(fill.quantity) * Fraction(fill.price):
            raise ValueError(f"CSV line {line}: gross amount mismatch")
        _local_time(fill.timestamp, zone)
        fills.append(fill)
        if rows.line_num > line:
            end_lines[line] = rows.line_num
    if not fills:
        raise ValueError("trade CSV contains no fills")
    return sorted(fills, key=lambda f: (f.timestamp, f.line)), end_lines


def _cycle(fills: list[Fill], remaining: Fraction, end_lines: dict[int, int]) -> dict:
    legs = []
    net_cents = 0
    allocated = Fraction(0)
    for match in _match_fills(fills):
        buy_fee, sell_fee = match.allocated_fees()
        cents = match.net_cents()
        net_cents += cents
        allocated += buy_fee + sell_fee
        legs.append(
            dict(
                buy_id=match.buy.identity,
                sell_id=match.sell.identity,
                quantity_exact=str(match.quantity),
                buy_fee_exact=str(buy_fee),
                sell_fee_exact=str(sell_fee),
                net_usd=_fixed(Fraction(cents, 100)),
            )
        )
    return dict(
        symbol=fills[0].symbol,
        opened_at=fills[0].timestamp,
        closed_at=None if remaining else fills[-1].timestamp,
        remaining_quantity_exact=str(remaining),
        outcome=(
            "open"
            if remaining
            else ("win" if net_cents > 0 else "loss" if net_cents < 0 else "flat")
        ),
        realized_net_usd=_fixed(Fraction(net_cents, 100)),
        realized_fees_exact=str(allocated),
        incurred_fees_exact=str(sum(Fraction(f.fee) for f in fills)),
        fills=[
            dict(
                id=f.identity,
                line=f.line,
                **({"end_line": end_lines[f.line]} if f.line in end_lines else {}),
                time=f.timestamp,
                side=f.side,
                quantity=str(f.quantity),
                price=str(f.price),
                fee=str(f.fee),
            )
            for f in fills
        ],
        fifo=legs,
    )


def _summary(trades: list[dict]) -> dict:
    pnls = [Fraction(t["realized_net_usd"]) for t in trades]
    wins = [v for v in pnls if v > 0]
    losses = [v for v in pnls if v < 0]
    avg_win = sum(wins) / len(wins) if wins else None
    avg_loss = sum(losses) / len(losses) if losses else None
    fees = sum(Fraction(t["realized_fees_exact"]) for t in trades)
    return dict(
        count=len(pnls),
        wins=len(wins),
        losses=len(losses),
        flat=len(pnls) - len(wins) - len(losses),
        win_rate_pct=_fixed(Fraction(100 * len(wins), len(pnls))) if pnls else None,
        avg_win_usd=_fixed(avg_win) if wins else None,
        avg_loss_usd=_fixed(avg_loss) if losses else None,
        payoff_ratio=_fixed(avg_win / abs(avg_loss), 4) if wins and losses else None,
        net_usd=_fixed(sum(pnls)),
        fees_usd=_fixed(fees),
        fees_exact=str(fees),
        undefined=[
            name
            for name, missing in (
                ("no_closed_trades", not pnls),
                ("no_wins", not wins),
                ("no_losses", not losses),
            )
            if missing
        ],
    )


def _positions(fills: list[Fill], end_lines: dict[int, int]) -> tuple[list[dict], list[dict]]:
    """Group one long-only book in timestamp and source-line order."""
    balances: dict[str, Fraction] = {}
    pending: dict[str, list[Fill]] = {}
    closed = []
    for fill in fills:
        pending.setdefault(fill.symbol, []).append(fill)
        balance = _apply_fill(balances, fill)
        if balance < 0:
            raise ValueError(
                f"CSV line {fill.line}: sell exceeds recorded long holdings"
            )
        if balance == 0:
            closed.append(_cycle(pending.pop(fill.symbol), balance, end_lines))
    return closed, [
        _cycle(group, balances[symbol], end_lines) for symbol, group in pending.items()
    ]


def performance(
    source: bytes,
    *,
    as_of: str,
    time_zone: str,
    opening_flat: bool,
    mapping: bytes | None = None,
) -> dict:
    """Use a single declared source/report clock. Include cutoff-second fills."""
    report, _, _ = _performance_with_fills(
        source,
        as_of=as_of,
        time_zone=time_zone,
        opening_flat=opening_flat,
        mapping=mapping,
    )
    return report


def _performance_with_fills(
    source: bytes,
    *,
    as_of: str,
    time_zone: str,
    opening_flat: bool,
    mapping: bytes | None = None,
) -> tuple[dict, list[Fill], dict[int, int]]:
    """Use a single declared source/report clock. Include cutoff-second fills."""
    if opening_flat is not True:
        raise ValueError("confirm a flat opening balance before computing trade cycles")
    zone = timezone.utc if time_zone == "UTC" else ZoneInfo(time_zone)
    start = (_local_time(as_of, zone).date() - timedelta(days=29)).isoformat()
    ordered, end_lines = _load(source, mapping, zone)
    selected = [fill for fill in ordered if fill.timestamp <= as_of]
    included = len(selected)
    closed, opened = _positions(selected, end_lines)
    recent = [trade for trade in closed if trade["closed_at"][:10] >= start]
    report = dict(
        schema="journal.trade-cycles.v1",
        currency="USD",
        time_zone=time_zone,
        as_of=as_of,
        source_sha256=sha256(source).hexdigest(),
        map_sha256=sha256(mapping).hexdigest() if mapping else None,
        coverage=dict(
            first_fill=ordered[0].timestamp if included else None,
            last_fill=ordered[included - 1].timestamp if included else None,
            included_rows=included,
            excluded_later_rows=len(ordered) - included,
            opening="declared_flat",
            gaps="unknown",
            scope="supplied_fills_only",
        ),
        recent_30_days=dict(start_date=start, **_summary(recent)),
        history=_summary(closed),
        closed=closed,
        open=opened,
    )
    return report, ordered, end_lines


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--map", type=Path)
    parser.add_argument("--as-of", required=True, help="Inclusive YYYY-MM-DD HH:MM:SS")
    parser.add_argument(
        "--time-zone", required=True, help="Source and report time zone, e.g. UTC"
    )
    parser.add_argument(
        "--opening-flat",
        required=True,
        action="store_true",
        help="Attest to zero starting positions",
    )
    parser.add_argument("--output-html", type=Path)
    args = parser.parse_args()
    try:
        report = performance(
            _read_bounded(args.source),
            as_of=args.as_of,
            time_zone=args.time_zone,
            opening_flat=args.opening_flat,
            mapping=_read_bounded(args.map) if args.map else None,
        )
        if args.output_html:
            from .performance_receipt import render

            if args.output_html.suffix.lower() != ".html":
                raise ValueError("expected a new .html output path")
            _publish_new_file(args.output_html, render(report))
        print(json.dumps(report, indent=2))
    except (
        OSError,
        ValueError,
        ArithmeticError,
        ZoneInfoNotFoundError,
        csv.Error,
    ) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
