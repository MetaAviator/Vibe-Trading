"""Record a rule before an offline replay and check its execution afterward."""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

from .replay_thesis_evidence import (
    _check_version,
    _day,
    _decision,
    _match_digest,
    _object,
    _read_object,
    _text,
    verify_review,
)


_KIND = "replay_decision_card"
_RULE = "exit_on_first_close_invalidation"


def _require_supported_replay(*, schema: int, bound: bool, entry: str, direction: str, sessions: int) -> None:
    if schema != 3 or not bound or entry != "long" or direction != "up" or sessions < 2:
        raise ValueError("the card needs a snapshot-bound bullish long replay with at least two observation sessions")


def _plan(decision_bytes: bytes) -> dict:
    decision = _decision(decision_bytes)
    _require_supported_replay(
        schema=decision["schema_version"], bound="snapshot_sha256" in decision["source"],
        entry=decision["decision"], direction=decision["direction"], sessions=decision["sessions"],
    )
    return decision


def template(decision_bytes: bytes) -> dict:
    _plan(decision_bytes)
    return {
        "schema_version": 1,
        "kind": _KIND,
        "decision_sha256": sha256(decision_bytes).hexdigest(),
        "source": {"reference": "", "seen_on": None, "takeaway": ""},
        "rule": _RULE,
    }


def _card(card_bytes: bytes) -> dict:
    card = _object(
        _read_object(card_bytes, "decision card"),
        {"schema_version", "kind", "decision_sha256", "source", "rule"}, "decision card",
    )
    _check_version(card, _KIND)
    digest = _text(card["decision_sha256"], "decision SHA256")
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("decision SHA256 must be a 64-character lowercase hex digest")
    source = _object(card["source"], {"reference", "seen_on", "takeaway"}, "card source")
    _text(source["reference"], "source reference")
    _text(source["takeaway"], "source takeaway")
    if source["seen_on"] is not None:
        _day(source["seen_on"], "source seen date")
    if card["rule"] != _RULE:
        raise ValueError("unsupported decision card rule")
    return card


def _source_date(source: dict, cutoff: str) -> str:
    seen = source["seen_on"]
    if seen is None:
        return "unknown"
    if seen > cutoff:
        raise ValueError("recorded source date is after the replay decision cutoff")
    return "same_day_unverified" if seen == cutoff else "recorded_before_cutoff_day"


def _card_context(card_bytes: bytes, card: dict, *, cutoff: str, sessions: int, threshold: int) -> dict:
    return {
        "card_sha256": sha256(card_bytes).hexdigest(),
        "decision_sha256": card["decision_sha256"],
        "decision_cutoff": cutoff,
        "source_note": {
            **card["source"],
            "date_relation": _source_date(card["source"], cutoff),
            "available_at_decision": None,
        },
        "rule": {
            "kind": card["rule"], "first_close_at_or_below_cents": threshold,
            "observation_sessions": sessions,
        },
    }


def fingerprint(card_bytes: bytes, decision_bytes: bytes) -> dict:
    card = _card(card_bytes)
    _match_digest(sha256(decision_bytes).hexdigest(), card["decision_sha256"], "decision")
    decision = _plan(decision_bytes)
    return _card_context(
        card_bytes, card, cutoff=decision["cutoff"], sessions=decision["sessions"],
        threshold=decision["invalidation_cents"],
    )


def review_card(
    card_bytes: bytes, review_bytes: bytes, snapshot: bytes, *, expected_card_sha256: str,
    expected_review_sha256: str | None = None,
) -> dict:
    _match_digest(sha256(card_bytes).hexdigest(), expected_card_sha256, "card")
    card = _card(card_bytes)
    run = verify_review(
        review_bytes, expected_decision_sha256=card["decision_sha256"],
        expected_review_sha256=expected_review_sha256, snapshot=snapshot, run_summary=True,
    )
    parameters = run["parameters"]
    _require_supported_replay(
        schema=run["evidence"]["decision_schema_version"], bound=run["source"]["snapshot_checked"],
        entry=parameters["decision"], direction=parameters["direction"], sessions=parameters["sessions"],
    )
    window = run["window"]
    context = _card_context(
        card_bytes, card, cutoff=window["cutoff"], sessions=parameters["sessions"],
        threshold=parameters["invalidation_cents"],
    )
    first = window["first_observation"]
    triggered = run["result"]["invalidated_on"] == first
    simulation = run["result"]["simulation"]
    fills = simulation["fills"]
    open_at_first_close = bool(fills) and not any(
        fill["side"] == "SELL" and fill["date"] == first for fill in fills
    )
    expected = first if triggered and open_at_first_close else None
    actual = simulation["exit_requested_on"]
    adherence = "not_applicable"
    if open_at_first_close:
        adherence = "followed" if actual == expected else "deviated"
    if simulation["shares_at_horizon"]:
        pnl_kind = "marked"
    else:
        pnl_kind = "realized" if fills else "no_entry"
    return {
        "schema_version": 1,
        "kind": "replay_decision_card_review",
        **context,
        "replay_evidence": {
            "case_id": run["instrument"]["case_id"], "snapshot_sha256": run["source"]["snapshot_sha256"],
            "review_sha256": run["evidence"]["review_sha256"],
            "review_hash_checked": run["evidence"]["review_hash_checked"],
            "last_observation": window["last_observation"],
        },
        "process": {
            "first_observation": first, "trigger_observed": triggered,
            "position_open_at_first_close": open_at_first_close, "adherence": adherence,
            "planned_exit_request_on": expected, "recorded_exit_request_on": actual,
        },
        "simulated_pnl": {
            "kind": pnl_kind, "currency": run["instrument"]["currency"],
            "pnl_cents": simulation["pnl_cents"],
            "execution_ids": [fill["execution_id"] for fill in fills],
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    draft = commands.add_parser("template", help="create an editable card from a locked decision")
    draft.add_argument("decision", type=Path)
    seal = commands.add_parser("fingerprint", help="validate the filled card and emit the digest to record")
    seal.add_argument("card", type=Path)
    seal.add_argument("decision", type=Path)
    review = commands.add_parser("review", help="recompute execution against the recorded card")
    review.add_argument("card", type=Path)
    review.add_argument("review", type=Path)
    review.add_argument("--snapshot", type=Path, required=True)
    review.add_argument("--expected-card-sha256", required=True)
    review.add_argument("--expected-review-sha256")
    args = parser.parse_args()
    try:
        if args.command == "template":
            result = template(args.decision.read_bytes())
        elif args.command == "fingerprint":
            result = fingerprint(args.card.read_bytes(), args.decision.read_bytes())
        else:
            result = review_card(
                args.card.read_bytes(), args.review.read_bytes(), args.snapshot.read_bytes(),
                expected_card_sha256=args.expected_card_sha256, expected_review_sha256=args.expected_review_sha256,
            )
        payload = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
