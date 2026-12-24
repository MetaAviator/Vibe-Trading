"""Record a rule before an offline replay and check its execution afterward."""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

from .replay_session_calendar import _read, _verify_session_calendar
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


def _calendar_status(
    review_bytes: bytes, cutoff: str, calendar: bytes | None, pin: str | None,
) -> dict:
    if calendar is None and pin is None:
        return {"status": "unverified", "sha256": None, "reason": "no session calendar supplied"}
    if calendar is None or pin is None:
        return {"status": "insufficient_evidence", "sha256": None,
                "reason": "provide both a session calendar and its recorded SHA256"}
    # Only a calendar failure can withhold a score. Core evidence errors must still abort.
    observations = _read_object(review_bytes, "review")["observations"]
    try:
        digest = _verify_session_calendar(calendar, pin, cutoff, observations)
    except ValueError as error:
        return {"status": "insufficient_evidence", "sha256": None, "reason": str(error)}
    return {"status": "verified", "sha256": digest, "reason": None}


def review_card(
    card_bytes: bytes, review_bytes: bytes, snapshot: bytes, *, expected_card_sha256: str,
    expected_review_sha256: str | None = None, session_calendar: bytes | None = None,
    expected_calendar_sha256: str | None = None,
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
    calendar = _calendar_status(review_bytes, window["cutoff"], session_calendar, expected_calendar_sha256)
    first = window["first_observation"]
    simulation = run["result"]["simulation"]
    fills = simulation["fills"]
    actual = simulation["exit_requested_on"]
    triggered = open_at_first_close = expected = None
    adherence = calendar["status"]
    if adherence == "verified":
        triggered = run["result"]["invalidated_on"] == first
        open_at_first_close = bool(fills) and not any(
            fill["side"] == "SELL" and fill["date"] == first for fill in fills
        )
        expected = first if triggered and open_at_first_close else None
        adherence = "not_applicable"
        if open_at_first_close:
            adherence = "followed" if actual == expected else "deviated"
    if simulation["shares_at_horizon"]:
        pnl_kind = "marked"
    else:
        pnl_kind = "realized" if fills else "no_entry"
    return {
        "schema_version": 2,
        "kind": "replay_decision_card_review",
        "session_calendar": calendar,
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


def _review_case(folder: Path, item: dict) -> dict:
    required = {"card", "review", "snapshot", "expected_card_sha256"}
    optional = {"expected_review_sha256", "session_calendar", "expected_calendar_sha256"}
    if not isinstance(item, dict) or not required <= item.keys() <= required | optional:
        raise ValueError("invalid review inputs")
    for name, value in item.items():
        _text(value, name)
    return review_card(
        _read(folder / item["card"]), _read(folder / item["review"]), _read(folder / item["snapshot"]),
        expected_card_sha256=item["expected_card_sha256"], expected_review_sha256=item.get("expected_review_sha256"),
        session_calendar=_read(folder / item["session_calendar"]) if "session_calendar" in item else None,
        expected_calendar_sha256=item.get("expected_calendar_sha256"),
    )


def summarize(manifest: Path) -> dict:
    """Recompute original evidence for each decision instead of importing prior scores."""
    data = _object(_read_object(_read(manifest), "manifest"), {"reviews"}, "manifest")
    if not isinstance(data["reviews"], list) or not data["reviews"]:
        raise ValueError("provide a non-empty list of reviews")
    counts = dict.fromkeys(
        ("followed", "deviated", "not_triggered", "not_applicable", "unverified", "insufficient_evidence"), 0,
    )
    seen = set()
    for index, item in enumerate(data["reviews"], 1):
        try:
            result = _review_case(manifest.parent, item)
        except (ValueError, OSError) as error:
            raise ValueError(f"review {index}: {error}") from error
        if result["decision_sha256"] in seen:
            raise ValueError(f"review {index}: duplicate decision, include only the recorded action")
        seen.add(result["decision_sha256"])
        process = result["process"]
        category = process["adherence"]
        if category in ("followed", "deviated") and not process["trigger_observed"]:
            category = "not_triggered"
        counts[category] += 1
    opportunities = counts["followed"] + counts["deviated"]
    return {
        "reviews": len(seen), "counts": counts, "opportunities": opportunities,
        "adherence_rate": counts["followed"] / opportunities if opportunities else None,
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
    review.add_argument("--session-calendar", type=Path, help="Independent JSON array of session dates")
    review.add_argument("--expected-calendar-sha256", help="Separately recorded session calendar SHA256")
    summary = commands.add_parser("summarize", help="recompute a manifest of decisions and count triggered exits")
    summary.add_argument("manifest", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "template":
            result = template(args.decision.read_bytes())
        elif args.command == "fingerprint":
            result = fingerprint(args.card.read_bytes(), args.decision.read_bytes())
        elif args.command == "summarize":
            result = summarize(args.manifest)
        else:
            result = review_card(
                _read(args.card), _read(args.review), _read(args.snapshot),
                session_calendar=_read(args.session_calendar) if args.session_calendar else None,
                expected_calendar_sha256=args.expected_calendar_sha256,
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
