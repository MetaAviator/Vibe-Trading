"""Verify a trade replay thesis and its observations with the standard library."""

from __future__ import annotations

import argparse
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sys
from typing import Any

_MAX_BYTES = 16 * 1024 * 1024
_MAX_SAFE_INTEGER = 2**53 - 1
_DECISION_FIELDS = {
    "schema_version", "kind", "case_id", "currency", "source", "cutoff",
    "reference_close_cents", "decision", "reason", "direction", "sessions", "invalidation_cents",
}
_REVIEW_FIELDS = {"schema_version", "kind", "decision_json", "observations", "result"}
_SOURCE_FIELDS = {"kind", "label", "snapshot_id", "adjustment"}
_OBSERVATION_FIELDS = {"date", "close_cents"}
_SIMULATION_FIELDS = {"exit_requested_on", "entry_rejected", "fills", "shares_at_horizon", "pnl_cents"}
_FILL_FIELDS = {"execution_id", "date", "side", "price_cents", "shares", "reason"}
_REPLAY_CASH_CENTS = 1_000_000
_REPLAY_RISK_CENTS = 10_000
_ADJUSTMENTS = ("raw", "split", "split_dividend", "split_dividend_additive")
_BROWSER_WHITESPACE = (
    " \t\n\r\v\f\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006"
    "\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
)


def _unique_object(pairs: list[tuple[str, Any]]) -> dict:
    result: dict = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON field: {key}")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON value: {value}")


def _read_object(data: bytes, name: str) -> dict:
    if len(data) > _MAX_BYTES:
        raise ValueError("evidence is too large")
    try:
        value = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError("invalid UTF-8 JSON evidence") from error
    if not isinstance(value, dict):
        raise ValueError(f"invalid {name} fields")
    return value


def _object(value: Any, fields: set[str], name: str) -> dict:
    if not isinstance(value, dict) or value.keys() != fields:
        raise ValueError(f"invalid {name} fields")
    return value


def _check_version(record: dict, kind: str, versions: tuple[int, ...] = (1,)) -> None:
    if record["kind"] != kind or type(record["schema_version"]) is not int or record["schema_version"] not in versions:
        raise ValueError(f"unsupported version of {kind} evidence")


def _text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip(_BROWSER_WHITESPACE):
        raise ValueError(f"{name} must be non-empty text")
    return value


def _day(value: Any, name: str) -> str:
    try:
        value = _text(value, name)
        # JavaScript accepts Gregorian year zero. It has the same leap days as 2000.
        check = "2000" + value[4:] if value.startswith("0000-") else value
        if date.fromisoformat(check).isoformat() == check:
            return value
    except ValueError:
        pass
    raise ValueError(f"{name} must be an ISO calendar date")


def _positive_integer(value: Any, name: str) -> int:
    if type(value) is not int or not 1 <= value <= _MAX_SAFE_INTEGER:
        raise ValueError(f"{name} must be a positive safe integer")
    return value


def _match_digest(actual: str, expected: str, name: str) -> None:
    if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", expected) or actual != expected.lower():
        raise ValueError(f"{name} SHA256 does not match the recorded digest")


def _decision(data: bytes) -> dict:
    record = _read_object(data, "decision")
    simulation = record.get("schema_version") == 3
    _object(record, _DECISION_FIELDS | {"trade_stop"} if simulation else _DECISION_FIELDS, "decision")
    _check_version(record, "replay_thesis_decision", (1, 2, 3))
    if record["currency"] != "USD" or record["decision"] not in ("long", "pass") or record["direction"] not in ("up", "down"):
        raise ValueError("invalid currency, decision, or direction")
    _day(record["cutoff"], "cutoff")
    _text(record["case_id"], "case ID")
    _text(record["reason"], "reason")
    _positive_integer(record["sessions"], "observation sessions")
    close = _positive_integer(record["reference_close_cents"], "reference close")
    threshold = _positive_integer(record["invalidation_cents"], "invalidation price")
    if (record["direction"] == "up" and threshold >= close) or (record["direction"] == "down" and threshold <= close):
        raise ValueError("invalidation price is on the wrong side of the reference close")

    if simulation:
        _price(record["trade_stop"])
    source = record["source"]
    bound = record["schema_version"] == 2 or (simulation and isinstance(source, dict) and "snapshot_sha256" in source)
    fields = _SOURCE_FIELDS | {"snapshot_sha256"} if bound else _SOURCE_FIELDS
    source = _object(source, fields, "source")
    _text(source["label"], "source label")
    if bound:
        digest = _text(source["snapshot_sha256"], "snapshot SHA256")
        if source["kind"] != "local_snapshot" or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("invalid bound snapshot source")
    if source["kind"] == "local_snapshot":
        _text(source["snapshot_id"], "snapshot ID")
        if source["adjustment"] not in _ADJUSTMENTS:
            raise ValueError("invalid source adjustment")
    elif source["kind"] != "synthetic" or source["snapshot_id"] is not None or source["adjustment"] is not None:
        raise ValueError("invalid synthetic source")
    return record


def decision_summary(data: bytes) -> dict:
    record = _decision(data)
    summary = {"decision_sha256": sha256(data).hexdigest(), "case_id": record["case_id"], "cutoff": record["cutoff"]}
    if "snapshot_sha256" in record["source"]:
        summary["snapshot_sha256"] = record["source"]["snapshot_sha256"]
    return summary


def _price(value: Any) -> float:
    # The browser parses JSON numbers as binary64 and rounds positive USD prices to cents.
    if type(value) not in (int, float):
        raise ValueError("replay price must be numeric")
    try:
        price = float(value)
    except OverflowError as error:
        raise ValueError("replay price exceeds the supported range") from error
    if not 0.5 <= price * 100 <= _MAX_SAFE_INTEGER:
        raise ValueError("replay price exceeds the supported range")
    return price


def _cents(price: float) -> int:
    fraction, integral = math.modf(price * 100)
    return int(integral) + int(fraction >= 0.5)


def _verify_snapshot(data: bytes, record: dict, observations: list) -> dict:
    source = record["source"]
    _match_digest(sha256(data).hexdigest(), source["snapshot_sha256"], "snapshot")
    try:
        # Match the browser's UTF-8 File read and JSON.parse behavior on source bytes.
        text = data.decode("utf-8-sig", errors="replace").removeprefix("\ufeff")
        snapshot = json.loads(text, parse_constant=_reject_constant)
    except (json.JSONDecodeError, RecursionError) as error:
        raise ValueError("invalid original snapshot JSON") from error
    if not isinstance(snapshot, dict):
        raise ValueError("original snapshot must be an object")
    for field, expected in {
        "symbol": record["case_id"],
        "source": source["label"],
        "snapshotId": source["snapshot_id"],
        "adjustment": source["adjustment"],
        "currency": record["currency"],
        "decisionDate": record["cutoff"],
    }.items():
        actual = _text(snapshot.get(field), f"snapshot {field}")
        if field in ("symbol", "source", "snapshotId"):
            actual = actual.strip(_BROWSER_WHITESPACE)
        if actual != expected:
            raise ValueError(f"snapshot {field} does not match the decision")

    rows = snapshot.get("bars")
    if not isinstance(rows, list):
        raise ValueError("snapshot bars must be an array")
    simulation = record["schema_version"] == 3
    if simulation and _price(snapshot.get("stop")) != record["trade_stop"]:
        raise ValueError("snapshot stop does not match the decision")
    indexed = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("snapshot bar must be an object")
        day = _day(row.get("time"), "snapshot date")
        if day in indexed:
            raise ValueError(f"duplicate snapshot date: {day}")
        values = {"date": day, "close_cents": _cents(_price(row.get("close")))}
        if simulation:
            values.update(open=_price(row.get("open")), low=_price(row.get("low")))
        indexed[day] = values

    cutoff = record["cutoff"]
    if indexed.get(cutoff, {}).get("close_cents") != record["reference_close_cents"]:
        raise ValueError("snapshot reference close does not match the decision cutoff")
    dates = sorted(day for day in indexed if day > cutoff)[:record["sessions"]]
    expected = [indexed[day] for day in dates]
    if expected != observations:
        raise ValueError("observations differ from the first snapshot sessions after the cutoff")
    return {
        "first_date": min(indexed),
        "last_date": cutoff,
        "rows": sum(day <= cutoff for day in indexed),
    }


def _fill(side: str, day: str, price: float, shares: int, reason: str) -> dict:
    return {
        "execution_id": f"{side}@{day}", "date": day, "side": side, "price_cents": _cents(price),
        "shares": shares, "reason": reason,
    }


def _verify_simulation(value: Any, record: dict, observations: list[dict]) -> dict:
    declared = _object(value, _SIMULATION_FIELDS, "simulation")
    request = declared["exit_requested_on"]
    if request is not None and request not in [row["date"] for row in observations[:-1]]:
        raise ValueError("exit request must precede a session in the observation window")

    stop = _price(record["trade_stop"])
    stop_cents = _cents(stop)
    cash = _REPLAY_CASH_CENTS
    shares = 0
    fills = []
    entry_rejected = False
    exit_pending = False
    for index, row in enumerate(observations):
        day, opening, low = row["date"], _price(row["open"]), _price(row["low"])
        if low > opening or _cents(low) > row["close_cents"]:
            raise ValueError("observation low exceeds its open or close")
        if index == 0 and record["decision"] == "long":
            open_cents = _cents(opening)
            risk = open_cents - stop_cents
            shares = min(_REPLAY_RISK_CENTS // risk, cash // open_cents) if risk > 0 else 0
            entry_rejected = shares == 0
            if shares:
                fills.append(_fill("BUY", day, opening, shares, "next_open"))
                cash -= open_cents * shares
        if shares and (exit_pending or low <= stop):
            manual = exit_pending and opening > stop
            price = opening if manual or opening <= stop else stop
            fills.append(_fill("SELL", day, price, shares, "manual" if manual else "stop"))
            cash += _cents(price) * shares
            shares = 0
        exit_pending = day == request
        if exit_pending and not shares:
            raise ValueError("exit requests require an open position")

    pnl_cents = cash + observations[-1]["close_cents"] * shares - _REPLAY_CASH_CENTS
    expected = {
        "exit_requested_on": request, "entry_rejected": entry_rejected, "fills": fills,
        "shares_at_horizon": shares, "pnl_cents": str(pnl_cents),
    }
    if type(declared["entry_rejected"]) is not bool or type(declared["shares_at_horizon"]) is not int:
        raise ValueError("invalid simulation result types")
    if not isinstance(declared["fills"], list) or len(declared["fills"]) != len(fills):
        raise ValueError("invalid simulation fills")
    for claimed in declared["fills"]:
        fill = _object(claimed, _FILL_FIELDS, "fill")
        _positive_integer(fill["price_cents"], "fill price")
        _positive_integer(fill["shares"], "fill shares")
    if expected != declared:
        raise ValueError("simulation result does not match the observations and exit request")
    return expected


def verify_review(
    data: bytes, *, expected_decision_sha256: str, expected_review_sha256: str | None = None,
    snapshot: bytes | None = None, run_summary: bool = False,
) -> dict:
    """Verify the evidence and optionally describe the independently recomputed run."""
    review_digest = sha256(data).hexdigest()
    if expected_review_sha256 is not None:
        _match_digest(review_digest, expected_review_sha256, "review")
    review = _read_object(data, "review")
    simulation = review.get("schema_version") == 2
    _object(review, _REVIEW_FIELDS | {"simulation"} if simulation else _REVIEW_FIELDS, "review")
    _check_version(review, "replay_thesis_review", (1, 2))
    original = _text(review["decision_json"], "embedded decision").encode("utf-8")
    decision_digest = sha256(original).hexdigest()
    _match_digest(decision_digest, expected_decision_sha256, "decision")
    record = _decision(original)
    if simulation != (record["schema_version"] == 3):
        raise ValueError("review and decision simulation versions do not match")
    observations = review["observations"]
    if not isinstance(observations, list) or len(observations) != record["sessions"]:
        raise ValueError("observations must cover exactly the specified number of sessions")

    direction_is_up = record["direction"] == "up"
    invalidation = None
    last_date = record["cutoff"]
    threshold = record["invalidation_cents"]
    close = record["reference_close_cents"]
    fields = _OBSERVATION_FIELDS | {"open", "low"} if simulation else _OBSERVATION_FIELDS
    for value in observations:
        row = _object(value, fields, "observation")
        day = _day(row["date"], "observation date")
        if day <= last_date:
            raise ValueError("observations must strictly increase after the decision cutoff")
        last_date = day
        close = _positive_integer(row["close_cents"], "observed close")
        reached = close <= threshold if direction_is_up else close >= threshold
        if reached and invalidation is None:
            invalidation = day

    change = close - record["reference_close_cents"]
    percent = (Decimal(change) * 100 / record["reference_close_cents"]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    result = {
        "date": last_date,
        "direction_matched": change > 0 if direction_is_up else change < 0,
        "invalidated_on": invalidation,
    }
    declared = _object(review["result"], set(result), "result")
    if type(declared["direction_matched"]) is not bool or declared != result:
        raise ValueError("declared result does not match the observed closes")

    bound = "snapshot_sha256" in record["source"]
    snapshot_history = None
    if bound:
        if snapshot is None:
            raise ValueError("the original bound snapshot is required")
        snapshot_history = _verify_snapshot(snapshot, record, observations)
    elif snapshot is not None:
        raise ValueError("this decision has no bound snapshot SHA256")
    trade_result = _verify_simulation(review["simulation"], record, observations) if simulation else None

    verified = {
        "status": "ok", "decision_sha256": decision_digest, "review_sha256": review_digest,
        "review_hash_checked": expected_review_sha256 is not None,
        "case_id": record["case_id"], "source": record["source"], "reason": record["reason"],
        "decision": record["decision"], "direction": record["direction"], "sessions": record["sessions"],
        "cutoff": record["cutoff"], "reference_close_cents": record["reference_close_cents"],
        "invalidation_cents": threshold, "close_cents": close, "price_change_percent": str(percent),
        **result,
        **({"snapshot_checked": True} if bound else {}),
        **({"simulation": trade_result} if trade_result is not None else {}),
    }
    if run_summary:
        return _run_summary(verified, record, review, snapshot_history)
    return verified


def _run_summary(verified: dict, record: dict, review: dict, snapshot_history: dict | None) -> dict:
    simulation = verified.get("simulation")
    execution = None
    if simulation is not None:
        execution = {
            "initial_cash_cents": _REPLAY_CASH_CENTS,
            "risk_budget_cents": _REPLAY_RISK_CENTS,
            "fees_cents": 0,
            "slippage_cents": 0,
            "entry_fill": "next_session_open",
            "requested_exit_fill": "next_session_open",
            "stop_fill": {"open_at_or_below_stop": "session_open", "stop_touched_intraday": "stop_price"},
            "horizon_mark": "last_observation_close",
        }
    return {
        "schema_version": 1,
        "kind": "trade_replay_run_summary",
        "evidence": {
            "decision_sha256": verified["decision_sha256"],
            "review_sha256": verified["review_sha256"],
            "review_hash_checked": verified["review_hash_checked"],
            "decision_schema_version": record["schema_version"],
            "review_schema_version": review["schema_version"],
            "verifier_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
            "producer_revision": None,
        },
        "instrument": {"case_id": record["case_id"], "currency": record["currency"], "market": None},
        "source": {
            **record["source"],
            "snapshot_checked": snapshot_history is not None,
            "available_at_decision": None,
            "session_calendar_verified": False,
        },
        "window": {
            "granularity": "daily",
            "cutoff": record["cutoff"],
            "snapshot_through_cutoff": snapshot_history,
            "first_observation": review["observations"][0]["date"],
            "last_observation": verified["date"],
        },
        "parameters": {
            "decision": record["decision"], "direction": record["direction"], "reason": record["reason"],
            "sessions": record["sessions"], "invalidation_cents": record["invalidation_cents"],
            "trade_stop_usd": record.get("trade_stop"),
            "exit_requested_on": simulation["exit_requested_on"] if simulation is not None else None,
        },
        "execution": execution,
        "result": {
            "reference_close_cents": verified["reference_close_cents"],
            "horizon_close_cents": verified["close_cents"],
            "price_change_percent": verified["price_change_percent"],
            "direction_matched": verified["direction_matched"],
            "invalidated_on": verified["invalidated_on"],
            "simulation": simulation,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("fingerprint").add_argument("file", type=Path)
    for command in ("verify", "summarize"):
        evidence = commands.add_parser(command)
        evidence.add_argument("file", type=Path)
        evidence.add_argument("--expected-decision-sha256", required=True)
        evidence.add_argument("--expected-review-sha256")
        evidence.add_argument("--snapshot", type=Path, help="Original OHLCV JSON for a decision with a bound snapshot")
    args = parser.parse_args()
    try:
        with args.file.expanduser().open("rb") as file:
            data = file.read(_MAX_BYTES + 1)
        if len(data) > _MAX_BYTES:
            raise ValueError("evidence is too large")
        if args.command == "fingerprint":
            result = decision_summary(data)
        else:
            result = verify_review(data, expected_decision_sha256=args.expected_decision_sha256,
                                   expected_review_sha256=args.expected_review_sha256,
                                   snapshot=args.snapshot.expanduser().read_bytes() if args.snapshot else None,
                                   run_summary=args.command == "summarize")
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    output = json.dumps(result, indent=2)
    if args.command == "summarize":
        sys.stdout.buffer.write((output + "\n").encode("utf-8"))
    else:
        print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
