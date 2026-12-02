"""Verify a trade replay thesis and its observations with the standard library."""

from __future__ import annotations

import argparse
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
import json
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
_ADJUSTMENTS = ("raw", "split", "split_dividend", "split_dividend_additive")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict:
    result: dict = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON field: {key}")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON value: {value}")


def _read_object(data: bytes, fields: set[str], name: str) -> dict:
    if len(data) > _MAX_BYTES:
        raise ValueError("evidence is too large")
    try:
        value = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError("invalid UTF-8 JSON evidence") from error
    return _object(value, fields, name)


def _object(value: Any, fields: set[str], name: str) -> dict:
    if not isinstance(value, dict) or value.keys() != fields:
        raise ValueError(f"invalid {name} fields")
    return value


def _check_version(record: dict, kind: str) -> None:
    if record["kind"] != kind or type(record["schema_version"]) is not int or record["schema_version"] != 1:
        raise ValueError(f"expected version 1 {kind} evidence")


def _text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be non-empty text")
    return value


def _day(value: Any, name: str) -> str:
    try:
        value = _text(value, name)
        if date.fromisoformat(value).isoformat() == value:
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
    record = _read_object(data, _DECISION_FIELDS, "decision")
    _check_version(record, "replay_thesis_decision")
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

    source = _object(record["source"], {"kind", "label", "snapshot_id", "adjustment"}, "source")
    _text(source["label"], "source label")
    if source["kind"] == "local_snapshot":
        _text(source["snapshot_id"], "snapshot ID")
        if source["adjustment"] not in _ADJUSTMENTS:
            raise ValueError("invalid source adjustment")
    elif source["kind"] != "synthetic" or source["snapshot_id"] is not None or source["adjustment"] is not None:
        raise ValueError("invalid synthetic source")
    return record


def decision_summary(data: bytes) -> dict:
    record = _decision(data)
    return {"decision_sha256": sha256(data).hexdigest(), "case_id": record["case_id"], "cutoff": record["cutoff"]}


def verify_review(data: bytes, *, expected_decision_sha256: str, expected_review_sha256: str | None = None) -> dict:
    """Match the locked decision bytes and independently evaluate the recorded closes."""
    review_digest = sha256(data).hexdigest()
    if expected_review_sha256 is not None:
        _match_digest(review_digest, expected_review_sha256, "review")
    review = _read_object(data, _REVIEW_FIELDS, "review")
    _check_version(review, "replay_thesis_review")
    original = _text(review["decision_json"], "embedded decision").encode("utf-8")
    decision_digest = sha256(original).hexdigest()
    _match_digest(decision_digest, expected_decision_sha256, "decision")
    record = _decision(original)
    observations = review["observations"]
    if not isinstance(observations, list) or len(observations) != record["sessions"]:
        raise ValueError("observations must cover exactly the specified number of sessions")

    direction_is_up = record["direction"] == "up"
    invalidation = None
    last_date = record["cutoff"]
    threshold = record["invalidation_cents"]
    close = record["reference_close_cents"]
    for value in observations:
        row = _object(value, {"date", "close_cents"}, "observation")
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

    return {
        "status": "ok", "decision_sha256": decision_digest, "review_sha256": review_digest,
        "review_hash_checked": expected_review_sha256 is not None,
        "case_id": record["case_id"], "source": record["source"], "reason": record["reason"],
        "decision": record["decision"], "direction": record["direction"], "sessions": record["sessions"],
        "cutoff": record["cutoff"], "reference_close_cents": record["reference_close_cents"],
        "invalidation_cents": threshold, "close_cents": close, "price_change_percent": str(percent),
        **result,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("fingerprint").add_argument("file", type=Path)
    verify = commands.add_parser("verify")
    verify.add_argument("file", type=Path)
    verify.add_argument("--expected-decision-sha256", required=True)
    verify.add_argument("--expected-review-sha256")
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
                                   expected_review_sha256=args.expected_review_sha256)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
