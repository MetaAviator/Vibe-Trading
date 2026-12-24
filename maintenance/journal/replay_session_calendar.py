"""Check independently recomputed review dates against a pinned session calendar."""

from __future__ import annotations

import argparse
from bisect import bisect_left
from hashlib import sha256
from itertools import pairwise
import json
from pathlib import Path
import sys

from .replay_thesis_evidence import (
    _MAX_BYTES,
    _day,
    _match_digest,
    _read_object,
    _reject_constant,
    verify_review,
)


def _verify_session_calendar(
    data: bytes, expected_sha256: str, cutoff: str, observations: list[dict],
) -> str:
    if len(data) > _MAX_BYTES:
        raise ValueError("session calendar is too large")
    digest = sha256(data).hexdigest()
    _match_digest(digest, expected_sha256, "session calendar")
    try:
        raw = json.loads(data.decode("utf-8"), parse_constant=_reject_constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError("invalid UTF-8 session calendar JSON") from error
    if not isinstance(raw, list) or not raw:
        raise ValueError("session calendar must be a non-empty list of dates")
    dates = [_day(value, "session calendar date") for value in raw]
    if any(left >= right for left, right in pairwise(dates)):
        raise ValueError("session calendar dates must strictly increase")

    start = bisect_left(dates, cutoff)
    if start == len(dates) or dates[start] != cutoff:
        raise ValueError("decision cutoff is absent from the session calendar")
    expected = dates[start + 1:start + 1 + len(observations)]
    if len(expected) != len(observations):
        raise ValueError("session calendar does not cover the full observation horizon")
    for day, observation in zip(expected, observations, strict=True):
        if day != observation["date"]:
            raise ValueError(
                f"expected trading session {day}, found observation {observation['date']}"
            )
    return digest


def verify_review_calendar(
    data: bytes, *, expected_decision_sha256: str, session_calendar: bytes,
    expected_calendar_sha256: str, expected_review_sha256: str | None = None,
    snapshot: bytes | None = None, run_summary: bool = False,
) -> dict:
    """Recompute the review, then require its observed dates to match the calendar."""
    verified = verify_review(
        data, expected_decision_sha256=expected_decision_sha256,
        expected_review_sha256=expected_review_sha256, snapshot=snapshot, run_summary=run_summary,
    )
    review = _read_object(data, "review")
    digest = _verify_session_calendar(
        session_calendar, expected_calendar_sha256,
        verified["window"]["cutoff"] if run_summary else verified["cutoff"], review["observations"],
    )
    if run_summary:
        # Preserve the exact pinned bytes for an independent date and digest check in the browser.
        verified["schema_version"] = 2
        verified["source"]["session_calendar_verified"] = True
        verified["session_calendar"] = {"sha256": digest, "json": session_calendar.decode("utf-8")}
        verified["evidence"]["calendar_verifier_sha256"] = sha256(Path(__file__).read_bytes()).hexdigest()
        return verified
    return {**verified, "session_calendar_sha256": digest}


def _read(path: Path) -> bytes:
    with path.expanduser().open("rb") as file:
        return file.read(_MAX_BYTES + 1)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("review", type=Path)
    parser.add_argument("--expected-decision-sha256", required=True)
    parser.add_argument("--expected-review-sha256")
    parser.add_argument("--snapshot", type=Path, help="Original OHLCV JSON file")
    parser.add_argument("--session-calendar", type=Path, required=True, help="JSON array of session dates")
    parser.add_argument("--expected-calendar-sha256", required=True, help="Previously recorded calendar SHA256")
    parser.add_argument("--summarize", action="store_true", help="Emit a calendar-checked replay run summary")
    args = parser.parse_args()
    try:
        snapshot = _read(args.snapshot) if args.snapshot is not None else None
        if snapshot is not None and len(snapshot) > _MAX_BYTES:
            raise ValueError("snapshot is too large")
        result = verify_review_calendar(
            _read(args.review), expected_decision_sha256=args.expected_decision_sha256,
            expected_review_sha256=args.expected_review_sha256, snapshot=snapshot,
            session_calendar=_read(args.session_calendar),
            expected_calendar_sha256=args.expected_calendar_sha256, run_summary=args.summarize,
        )
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write((json.dumps(result, indent=2) + "\n").encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
