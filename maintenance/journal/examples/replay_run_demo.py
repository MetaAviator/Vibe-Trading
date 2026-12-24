"""Recompute two outcomes and export a verified summary or offline report."""

import argparse
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import sys

from ..replay_session_calendar import verify_review_calendar
from .replay_run_report import render_report


INPUTS = Path(__file__).with_name("replay_run_demo_inputs")
DECISION_SHA256 = "e0819e07fea7ee788516e3b9de62ed4e8a57f23dedeec9066e6901a798d4ad4b"
CALENDAR_SHA256 = "0ddfa23802dd867fd64617d892f193a3fc2a24664604ed29344db820fb2f473d"
REVIEWS = {
    "manual": "a4e4677feb19af9dae29acd4d1a61690b69b2c9671397084bcf8aad4c511f8e4",
    "hold": "ba3ab0f5e847b2dddb3f357f5bc99a94cc4a6afdc614ad137492cf038215dc11",
}


def _dollars(cents: int) -> str:
    return format(Decimal(cents) / 100, ".2f")


def _verified_demo_runs() -> dict:
    if sha256((INPUTS / "decision.json").read_bytes()).hexdigest() != DECISION_SHA256:
        raise ValueError("decision SHA256 does not match the frozen example")
    snapshot = (INPUTS / "snapshot.json").read_bytes()
    calendar = (INPUTS / "session-calendar.json").read_bytes()
    return {
        name: verify_review_calendar(
            (INPUTS / f"{name}.json").read_bytes(),
            expected_decision_sha256=DECISION_SHA256,
            expected_review_sha256=digest,
            snapshot=snapshot,
            run_summary=True, session_calendar=calendar, expected_calendar_sha256=CALENDAR_SHA256,
        )
        for name, digest in REVIEWS.items()
    }


def _compare_runs(runs: dict) -> dict:
    manual, hold = runs["manual"], runs["hold"]
    for run in (manual, hold):
        if (run["source"].get("session_calendar_verified") is not True
                or run.get("session_calendar", {}).get("sha256") != CALENDAR_SHA256):
            raise ValueError("both runs require the frozen session calendar")
    changed = {
        name for name, value in manual["parameters"].items() if value != hold["parameters"][name]
    }
    if changed != {"exit_requested_on"} or any(manual[key] != hold[key] for key in ("source", "window", "execution")):
        raise ValueError("the frozen runs must share all inputs except the exit request")

    sold = manual["result"]["simulation"]
    held = hold["result"]["simulation"]
    buy, sell = sold["fills"]
    if held["fills"] != [buy] or buy["shares"] != sell["shares"] or held["shares_at_horizon"] != buy["shares"]:
        raise ValueError("the frozen runs must have the same entry and full position size")
    mark = hold["result"]["horizon_close_cents"]
    difference = (mark - sell["price_cents"]) * buy["shares"]
    if difference != int(held["pnl_cents"]) - int(sold["pnl_cents"]):
        raise ValueError("the sale and horizon prices do not explain the difference")

    return {
        "status": "ok",
        "decision_sha256": DECISION_SHA256,
        "session_calendar_sha256": CALENDAR_SHA256,
        "snapshot_sha256": manual["source"]["snapshot_sha256"],
        "observation_window": [manual["window"]["first_observation"], manual["window"]["last_observation"]],
        "buy": {
            "execution_id": buy["execution_id"], "shares": buy["shares"], "price_usd": _dollars(buy["price_cents"]),
        },
        "exit": {
            "execution_id": sell["execution_id"], "request_date": sold["exit_requested_on"],
            "fill_price_usd": _dollars(sell["price_cents"]), "realized_pnl_usd": _dollars(int(sold["pnl_cents"])),
        },
        "hold": {
            "mark_date": hold["window"]["last_observation"], "mark_price_usd": _dollars(mark),
            "marked_pnl_usd": _dollars(int(held["pnl_cents"])),
        },
        "fees_usd_each": _dollars(manual["execution"]["fees_cents"]),
        "slippage_usd_each": _dollars(manual["execution"]["slippage_cents"]),
        "hold_minus_exit_usd": _dollars(difference),
    }


def compare_demo() -> dict:
    return _compare_runs(_verified_demo_runs())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--summary", choices=REVIEWS, help="emit the selected run summary as UTF-8 JSON")
    output.add_argument("--report", action="store_true", help="emit the offline comparison as UTF-8 HTML")
    args = parser.parse_args()
    try:
        runs = _verified_demo_runs()
        if args.report:
            payload = render_report(_compare_runs(runs), runs)
        else:
            result = runs[args.summary] if args.summary else _compare_runs(runs)
            payload = (json.dumps(result, indent=2) + "\n").encode("utf-8")
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
