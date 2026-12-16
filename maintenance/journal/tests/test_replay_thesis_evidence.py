import json
from hashlib import sha256

import pytest

from maintenance.journal.replay_thesis_evidence import decision_summary, verify_review
from maintenance.journal.replay_session_calendar import verify_review_calendar


def _encode(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()


@pytest.fixture
def receipt():
    decision = _encode({
        "schema_version": 1,
        "kind": "replay_thesis_decision",
        "case_id": "DEMO-A",
        "currency": "USD",
        "source": {"kind": "synthetic", "label": "Built-in synthetic OHLCV", "snapshot_id": None, "adjustment": None},
        "cutoff": "2025-03-12",
        "reference_close_cents": 4580,
        "decision": "pass",
        "reason": "原始判断\nTwo sessions.",
        "direction": "up",
        "sessions": 2,
        "invalidation_cents": 4500,
    })
    return {
        "schema_version": 1,
        "kind": "replay_thesis_review",
        "decision_json": decision.decode(),
        "observations": [
            {"date": "2025-03-13", "close_cents": 4500},
            {"date": "2025-03-14", "close_cents": 4730},
        ],
        "result": {"date": "2025-03-14", "direction_matched": True, "invalidated_on": "2025-03-13"},
    }, sha256(decision).hexdigest()


def test_computes_direction_and_invalidation_independently(receipt):
    review, digest = receipt
    assert decision_summary(review["decision_json"].encode())["decision_sha256"] == digest
    result = verify_review(_encode(review), expected_decision_sha256=digest)
    assert result["price_change_percent"] == "3.28"
    assert result["direction_matched"] is True
    assert result["invalidated_on"] == "2025-03-13"
    assert result["reason"] == "原始判断\nTwo sessions."


@pytest.mark.parametrize("edit", ["reason", "extra_bar", "cutoff", "reorder", "result", "integer_bool", "wrong_review_hash"])
def test_rejects_inconsistent_or_replaced_evidence(receipt, edit):
    review, digest = receipt
    kwargs = {"expected_decision_sha256": digest}
    if edit == "reason":
        review["decision_json"] = review["decision_json"].replace("原始", "替换")
    elif edit == "extra_bar":
        review["observations"].append({"date": "2025-03-17", "close_cents": 4900})
    elif edit == "cutoff":
        review["observations"][0]["date"] = "2025-03-12"
    elif edit == "reorder":
        review["observations"].reverse()
    elif edit == "result":
        review["result"]["invalidated_on"] = None
    elif edit == "integer_bool":
        review["result"]["direction_matched"] = 1
    else:
        kwargs["expected_review_sha256"] = "0" * 64
    with pytest.raises(ValueError):
        verify_review(_encode(review), **kwargs)


def test_decision_rejects_embedded_future_rows_even_with_a_new_hash(receipt):
    review, _ = receipt
    decision = json.loads(review["decision_json"])
    decision["observations"] = review["observations"]
    with pytest.raises(ValueError, match="decision fields"):
        decision_summary(_encode(decision))


@pytest.fixture
def bound_receipt(receipt):
    review, _ = receipt
    snapshot = {
        "symbol": " DEMO-A ",
        "source": "\ufeff \u5feb\u7167 ",
        "snapshotId": "raw-1",
        "adjustment": "raw",
        "currency": "USD",
        "decisionDate": "2025-03-12",
        "bars": [
            {"time": "2025-03-17", "close": 51.0},
            {"time": "2025-03-14", "close": 47.3},
            {"time": "2025-03-12", "close": 45.8},
            {"time": "2025-03-13", "close": 45},
            {"time": "2025-03-11", "close": 1.005},
        ],
    }
    raw = b"\xef\xbb\xbf" * 2 + _encode(snapshot).replace(b"\n", b"\r\n")
    decision = json.loads(review["decision_json"])
    decision["schema_version"] = 2
    decision["source"] = {
        "kind": "local_snapshot", "label": "\u5feb\u7167", "snapshot_id": "raw-1", "adjustment": "raw",
        "snapshot_sha256": sha256(raw).hexdigest(),
    }
    review["decision_json"] = _encode(decision).decode()
    return review, sha256(_encode(decision)).hexdigest(), raw


def test_bound_source_matches_the_cutoff_and_the_first_snapshot_sessions(bound_receipt):
    review, digest, raw = bound_receipt
    assert decision_summary(review["decision_json"].encode())["snapshot_sha256"] == sha256(raw).hexdigest()
    result = verify_review(_encode(review), snapshot=raw, expected_decision_sha256=digest)
    assert result["snapshot_checked"] is True
    assert (result["price_change_percent"], result["invalidated_on"]) == ("3.28", "2025-03-13")


def test_bound_source_requires_exact_original_bytes(bound_receipt):
    review, digest, raw = bound_receipt
    with pytest.raises(ValueError, match="original bound snapshot is required"):
        verify_review(_encode(review), expected_decision_sha256=digest)
    with pytest.raises(ValueError, match="snapshot SHA256"):
        verify_review(_encode(review), expected_decision_sha256=digest, snapshot=raw + b"\r\n")


def test_bound_source_rejects_a_self_consistent_result_that_skips_an_observed_day(bound_receipt):
    review, digest, raw = bound_receipt
    review["observations"] = [
        {"date": "2025-03-14", "close_cents": 4730},
        {"date": "2025-03-17", "close_cents": 5100},
    ]
    review["result"] = {"date": "2025-03-17", "direction_matched": True, "invalidated_on": None}
    with pytest.raises(ValueError, match="first snapshot sessions"):
        verify_review(_encode(review), expected_decision_sha256=digest, snapshot=raw)


def test_checks_expected_sessions_when_a_held_out_calendar_is_provided(receipt):
    review, digest = receipt
    review["observations"][1]["date"] = review["result"]["date"] = "2025-03-17"
    calendar = _encode(["2025-03-12", "2025-03-13", "2025-03-17", "2025-03-18"])
    expected = sha256(calendar).hexdigest()
    legacy = verify_review(_encode(review), expected_decision_sha256=digest)
    checked = verify_review_calendar(
        _encode(review), expected_decision_sha256=digest, session_calendar=calendar,
        expected_calendar_sha256=expected,
    )
    assert checked == {**legacy, "session_calendar_sha256": expected}


def test_expected_calendar_catches_a_day_missing_from_both_snapshot_and_review(bound_receipt):
    review, _, raw = bound_receipt
    snapshot = json.loads(raw.decode().lstrip("\ufeff"))
    snapshot["bars"] = [row for row in snapshot["bars"] if row["time"] != "2025-03-13"]
    raw = _encode(snapshot)
    decision = json.loads(review["decision_json"])
    decision["source"]["snapshot_sha256"] = sha256(raw).hexdigest()
    locked = _encode(decision)
    review["decision_json"] = locked.decode()
    review["observations"] = [
        {"date": "2025-03-14", "close_cents": 4730},
        {"date": "2025-03-17", "close_cents": 5100},
    ]
    review["result"] = {"date": "2025-03-17", "direction_matched": True, "invalidated_on": None}
    options = {"snapshot": raw, "expected_decision_sha256": sha256(locked).hexdigest()}
    assert verify_review(_encode(review), **options)["snapshot_checked"] is True

    calendar = _encode(["2025-03-12", "2025-03-13", "2025-03-14", "2025-03-17"])
    with pytest.raises(ValueError, match="expected trading session 2025-03-13, found observation 2025-03-14"):
        verify_review_calendar(
            _encode(review), **options, session_calendar=calendar,
            expected_calendar_sha256=sha256(calendar).hexdigest(),
        )


@pytest.mark.parametrize(("dates", "message"), [
    (["2025-03-13", "2025-03-14", "2025-03-17"], "cutoff is absent"),
    (["2025-03-12", "2025-03-13"], "does not cover"),
    (["2025-03-12", "2025-03-13", "2025-03-13", "2025-03-14"], "strictly increase"),
    (["2025-03-13", "2025-03-12", "2025-03-14"], "strictly increase"),
    (["2025-02-29", "2025-03-12", "2025-03-13"], "ISO calendar date"),
])
def test_rejects_incomplete_or_malformed_session_calendars(receipt, dates, message):
    review, digest = receipt
    calendar = _encode(dates)
    with pytest.raises(ValueError, match=message):
        verify_review_calendar(
            _encode(review), expected_decision_sha256=digest, session_calendar=calendar,
            expected_calendar_sha256=sha256(calendar).hexdigest(),
        )


def test_calendar_requires_a_matching_independently_recorded_digest(receipt):
    review, digest = receipt
    calendar = _encode(["2025-03-12", "2025-03-13", "2025-03-14"])
    with pytest.raises(ValueError, match="session calendar SHA256"):
        verify_review_calendar(
            _encode(review), expected_decision_sha256=digest, session_calendar=calendar + b"\n",
            expected_calendar_sha256=sha256(calendar).hexdigest(),
        )


def test_bound_source_rejects_a_different_reference_close(bound_receipt):
    review, _, raw = bound_receipt
    decision = json.loads(review["decision_json"])
    decision["reference_close_cents"] = 4600
    modified = _encode(decision)
    review["decision_json"] = modified.decode()
    with pytest.raises(ValueError, match="snapshot reference close"):
        verify_review(_encode(review), expected_decision_sha256=sha256(modified).hexdigest(), snapshot=raw)


@pytest.fixture
def simulated_receipt(receipt):
    review, _ = receipt
    decision = json.loads(review["decision_json"])
    decision.update(schema_version=3, decision="long", trade_stop=43.5)
    locked = _encode(decision)
    review.update(schema_version=2, decision_json=locked.decode())
    review["observations"][0].update(open=45.7, low=44.0)
    review["observations"][1].update(open=46.55, low=46.0)
    review["simulation"] = {
        "exit_requested_on": "2025-03-13", "entry_rejected": False, "shares_at_horizon": 0, "pnl_cents": "3825",
        "fills": [
            {"execution_id": "BUY@2025-03-13", "date": "2025-03-13", "side": "BUY",
             "price_cents": 4570, "shares": 45, "reason": "next_open"},
            {"execution_id": "SELL@2025-03-14", "date": "2025-03-14", "side": "SELL",
             "price_cents": 4655, "shares": 45, "reason": "manual"},
        ],
    }
    return review, sha256(locked).hexdigest()


def test_replays_valid_fills_and_exact_pnl(simulated_receipt):
    review, digest = simulated_receipt
    assert verify_review(_encode(review), expected_decision_sha256=digest)["simulation"] == review["simulation"]


def test_open_position_is_marked_at_horizon(simulated_receipt):
    review, digest = simulated_receipt
    review["simulation"].update(exit_requested_on=None, shares_at_horizon=45, pnl_cents="7200")
    review["simulation"]["fills"].pop()
    assert verify_review(_encode(review), expected_decision_sha256=digest)["simulation"]["pnl_cents"] == "7200"


@pytest.mark.parametrize(("opening", "low", "price", "reason", "pnl"), [
    (42, 41.5, 4200, "stop", "-16650"),
    (43.501, 43.5005, 4350, "manual", "-9900"),
])
def test_gap_and_subcent_execution_follow_browser_stop_order(simulated_receipt, opening, low, price, reason, pnl):
    review, digest = simulated_receipt
    review["observations"][1].update(open=opening, low=low)
    review["simulation"]["fills"][1].update(price_cents=price, reason=reason)
    review["simulation"]["pnl_cents"] = pnl
    assert verify_review(_encode(review), expected_decision_sha256=digest)["simulation"]["pnl_cents"] == pnl


@pytest.mark.parametrize("field", ["execution_id", "shares", "price", "pnl", "date"])
def test_rejects_unreproducible_trade_evidence(simulated_receipt, field):
    review, digest = simulated_receipt
    simulation = review["simulation"]
    if field == "execution_id":
        simulation["fills"][0]["execution_id"] = "other"
    elif field == "shares":
        simulation["fills"][0]["shares"] = 44
    elif field == "price":
        simulation["fills"][1]["price_cents"] = 4654
    elif field == "date":
        simulation["exit_requested_on"] = "2025-03-14"
    else:
        simulation["pnl_cents"] = "3800"
    with pytest.raises(ValueError):
        verify_review(_encode(review), expected_decision_sha256=digest)


def test_simulation_uses_original_snapshot_open_and_low(simulated_receipt):
    review, _ = simulated_receipt
    snapshot = {
        "symbol": "DEMO-A", "source": "raw", "snapshotId": "fixture",
        "currency": "USD", "adjustment": "raw", "decisionDate": "2025-03-12", "stop": 43.5,
        "bars": [
            {"time": "2025-03-12", "open": 44, "low": 43, "close": 45.8},
            *({"time": row["date"], "open": row["open"], "low": row["low"], "close": row["close_cents"] / 100}
              for row in review["observations"]),
        ],
    }
    raw = _encode(snapshot)
    decision = json.loads(review["decision_json"])
    decision["source"] = {
        "kind": "local_snapshot", "label": "raw", "snapshot_id": "fixture",
        "adjustment": "raw", "snapshot_sha256": sha256(raw).hexdigest(),
    }
    review["decision_json"] = _encode(decision).decode()
    digest = sha256(_encode(decision)).hexdigest()
    assert verify_review(_encode(review), expected_decision_sha256=digest, snapshot=raw)["snapshot_checked"]
    review["observations"][0]["low"] = 45
    with pytest.raises(ValueError, match="snapshot sessions"):
        verify_review(_encode(review), expected_decision_sha256=digest, snapshot=raw)
