"""Deterministic checks for local operations, allocation and replay cases."""

from __future__ import annotations

from collections import defaultdict
from datetime import timezone
from fractions import Fraction
from hashlib import sha256
import json
import re

from .replay_session_calendar import _verify_session_calendar
from .replay_thesis_evidence import _read_object, verify_review
from .strategy_attribution import attribution
from .trade_performance import _load

ROUTES = {
    "statement": "trade_operations",
    "allocation": "trade_operations",
    "calendar": "market_data_quality",
}


def _number(value: object) -> Fraction:
    if not isinstance(value, str) or not re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?", value):
        raise ValueError("expected an explicit decimal string")
    return Fraction(value)


def _statement(source: bytes, data: bytes) -> dict:
    stmt = _read_object(data, "statement")
    if (
        set(stmt) != {"id", "scope", "executions", "net_trade_cash", "ending_positions"}
        or not all(isinstance(stmt[k], str) and stmt[k].strip() for k in ("id", "scope"))
        or not isinstance(stmt["executions"], dict)
        or not isinstance(stmt["ending_positions"], dict)
    ):
        raise ValueError("invalid simulated statement")
    rows, _ = _load(source, None, timezone.utc)
    issues = []
    positions = defaultdict(Fraction)
    lines = defaultdict(list)
    cash = Fraction()
    actual = stmt["executions"]
    for f in rows:
        signed = Fraction(f.quantity) * (1 if f.side == "buy" else -1)
        positions[f.symbol] += signed
        if positions[f.symbol] < 0:
            raise ValueError(f"line {f.line}: sell exceeds recorded holdings")
        lines[f.symbol].append(f.line)
        cash -= signed * Fraction(f.price) + Fraction(f.fee)
        ref = dict(execution_id=f.identity, internal_lines=[f.line], statement_id=stmt["id"])
        if f.identity not in actual:
            issues.append(dict(code="missing_execution", **ref))
            continue
        entry = actual[f.identity]
        if not isinstance(entry, list) or len(entry) != 5:
            raise ValueError("expected symbol, side, quantity, price and fee")
        expected = [f.symbol, f.side, str(f.quantity), str(f.price), str(f.fee)]
        for index, key in enumerate(("symbol", "side", "quantity", "price", "fee")):
            a, b = expected[index], entry[index]
            differs = a != b if index < 2 else _number(a) != _number(b)
            if differs:
                issues.append(dict(code=key, internal=a, observed=b, **ref))
    for identity in sorted(set(actual) - {f.identity for f in rows}):
        issues.append(dict(code="extra_execution", execution_id=identity, statement_id=stmt["id"]))
    if cash != _number(stmt["net_trade_cash"]):
        issues.append(
            dict(
                code="cash",
                internal_exact=str(cash),
                observed=stmt["net_trade_cash"],
                internal_lines=[f.line for f in rows],
                statement_id=stmt["id"],
            )
        )
    ending = stmt["ending_positions"]
    for symbol in sorted(set(positions) | set(ending)):
        if symbol not in ending or symbol not in positions or positions[symbol] != _number(ending[symbol]):
            issues.append(
                dict(
                    code="position",
                    symbol=symbol,
                    internal_lines=lines[symbol],
                    internal_exact=str(positions.get(symbol)) if symbol in positions else None,
                    observed=ending.get(symbol),
                    statement_id=stmt["id"],
                )
            )
    return dict(scope=stmt["scope"], statement_id=stmt["id"], cash_exact=str(cash), issues=issues)


def _allocation(source: bytes, data: bytes, options: dict, initial: bytes) -> dict:
    if set(options) != {"as_of", "time_zone"} or not all(isinstance(x, str) for x in options.values()):
        raise ValueError("allocation requires as_of and time_zone")
    result = attribution(source, data, opening_flat=True, **options)
    if result["coverage"]["status"] == "empty":
        raise ValueError("no executions at cutoff")
    doc = _read_object(data, "allocation")
    # Corrections may add the missing links, but must not silently move any
    # previously attributed executions or change a declared run's identity.
    old = _read_object(initial, "original allocation")

    def links(doc):
        return {
            (row["execution_id"], row["run_id"], row["decision_id"], row["order_id"]): Fraction(
                row["quantity"]
            )
            for row in doc["allocations"]
        }

    def runs(doc):
        return {tuple(sorted(row.items())) for row in doc["runs"]}

    if not runs(old) <= runs(doc):
        raise ValueError("existing runs changed")
    current = links(doc)
    if any(current.get(key, 0) < qty for key, qty in links(old).items()):
        raise ValueError("existing allocations changed")
    scope = {k: result[k] for k in ("account_id", "portfolio_id", "mode")}
    return dict(
        scope=scope,
        coverage=result["coverage"],
        performance=result,
        issues=[dict(code="missing_allocation", **group) for group in result["withheld"]],
    )


def _bars(raw: bytes) -> dict:
    # Browser snapshot exports may have two UTF-8 BOMs.
    raw = raw.removeprefix(b"\xef\xbb\xbf").removeprefix(b"\xef\xbb\xbf")
    return {row["time"]: row for row in _read_object(raw, "snapshot")["bars"]}


def _calendar(source: bytes, data: bytes, snapshot: bytes, original_snapshot: bytes) -> dict:
    review = _read_object(data, "review")
    original = review.get("decision_json")
    if not isinstance(original, str) or not snapshot:
        raise ValueError("bound review and snapshot required")
    decision = original.encode()
    verified = verify_review(data, expected_decision_sha256=sha256(decision).hexdigest(), snapshot=snapshot)
    cutoff = verified["cutoff"]
    # Validate the entire pinned calendar before using its dates for diagnostics.
    _verify_session_calendar(source, sha256(source).hexdigest(), cutoff, [])
    dates = json.loads(source)
    start = dates.index(cutoff) + 1
    observed = review["observations"]
    expected = dates[start : start + len(observed)]
    if len(expected) != len(observed):
        raise ValueError("insufficient calendar coverage")
    issues = []
    for day, row in zip(expected, observed, strict=True):
        if row["date"] != day:
            issues.append(
                dict(
                    code="session_mismatch",
                    expected=day,
                    observed=row["date"],
                    review_sha256=verified["review_sha256"],
                )
            )
    # A new snapshot identity is expected. Lock the actual decision terms
    # and the history available through its cutoff across all revisions.
    terms = _read_object(decision, "decision")
    for key in ("snapshot_id", "snapshot_sha256"):
        terms["source"].pop(key)
    bars = _bars(snapshot)
    if any(bars.get(day) != bar for day, bar in _bars(original_snapshot).items()):
        raise ValueError("original snapshot bars changed")
    history = [bars[day] for day in sorted(bars) if day <= cutoff]
    scope = sha256(json.dumps([terms, history], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return dict(
        scope=scope,
        symbol=verified["case_id"],
        cutoff=cutoff,
        decision_sha256=verified["decision_sha256"],
        review_sha256=verified["review_sha256"],
        availability_time="unknown",
        issues=issues,
    )


def assess(
    kind: str,
    source: bytes,
    evidence: bytes,
    snapshot: bytes | None,
    options: dict,
    initial: bytes,
    original_snapshot: bytes | None,
) -> dict:
    if kind != "allocation" and options:
        raise ValueError("unexpected case options")
    if kind == "calendar" and snapshot is not None and original_snapshot is not None:
        return _calendar(source, evidence, snapshot, original_snapshot)
    if kind == "statement" and snapshot is None:
        return _statement(source, evidence)
    if kind == "allocation" and snapshot is None:
        return _allocation(source, evidence, options, initial)
    raise ValueError("invalid evidence for case kind")
