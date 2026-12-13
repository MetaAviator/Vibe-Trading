"""Run the two-stage synthetic decision-card exercise from the starter folder."""

import argparse
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys
from zipfile import BadZipFile, ZipFile

from ..replay_decision_card import fingerprint, review_card
from ..replay_thesis_evidence import _match_digest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reveal", type=Path, help="the matching reveal ZIP, kept zipped")
    parser.add_argument("--expected-card-sha256", required=True)
    args = parser.parse_args()
    try:
        card_bytes = Path("card.json").read_bytes()
        _match_digest(sha256(card_bytes).hexdigest(), args.expected_card_sha256, "card")
        fingerprint(card_bytes, Path("decision.json").read_bytes())
        reveal_digest = Path("reveal.sha256").read_text(encoding="ascii").strip()
        with args.reveal.open("rb") as handle:
            reveal_bytes = handle.read(1024 * 1024 + 1)
        if len(reveal_bytes) > 1024 * 1024:
            raise ValueError("reveal ZIP exceeds 1 MiB")
        _match_digest(sha256(reveal_bytes).hexdigest(), reveal_digest, "reveal ZIP")
        with ZipFile(BytesIO(reveal_bytes)) as archive:
            first = json.loads(archive.read("first-session.json"))
            close = Decimal(first["close_cents"]) / 100
            print(
                f"Session 1 ({first['date']}): close {close:.2f} USD; position {first['shares']} shares.",
                file=sys.stderr,
            )
            print("Queue an exit for the next open (exit) or continue (hold)?", file=sys.stderr, flush=True)
            choice = sys.stdin.readline().strip().lower()
            if choice not in ("exit", "hold"):
                raise ValueError("enter exit or hold before revealing the result")
            result = review_card(
                card_bytes, archive.read(f"{choice}.json"), archive.read("snapshot.json"),
                expected_card_sha256=args.expected_card_sha256,
                session_calendar=Path("session-calendar.json").read_bytes(),
                expected_calendar_sha256=Path("session-calendar.sha256").read_text(encoding="ascii").strip(),
            )
        result["practice"] = {"choice": choice, "reveal_sha256": reveal_digest}
        payload = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    except (OSError, ValueError, BadZipFile) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
