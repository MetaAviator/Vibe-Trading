from copy import deepcopy
import json
from hashlib import sha256
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from maintenance.journal.replay_decision_card import fingerprint, review_card, template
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


def _bind_simulation(review):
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
    return _encode(decision), raw


def test_simulation_uses_original_snapshot_open_and_low(simulated_receipt):
    review, _ = simulated_receipt
    decision_bytes, raw = _bind_simulation(review)
    digest = sha256(decision_bytes).hexdigest()
    assert verify_review(_encode(review), expected_decision_sha256=digest, snapshot=raw)["snapshot_checked"]
    review["observations"][0]["low"] = 45
    with pytest.raises(ValueError, match="snapshot sessions"):
        verify_review(_encode(review), expected_decision_sha256=digest, snapshot=raw)


_SESSIONS = _encode(["2025-03-12", "2025-03-13", "2025-03-14"])
_CALENDAR_PIN = sha256(_SESSIONS).hexdigest()


def _filled_card(decision_bytes, seen_on="2025-03-11"):
    card = template(decision_bytes)
    card["source"].update(reference="合成读书笔记 1", seen_on=seen_on, takeaway="先定失效条件")
    return _encode(card)


@pytest.mark.parametrize(("scenario", "triggered", "expected", "pnl_kind", "pnl_cents"), [
    ("manual", True, "followed", "realized", "3825"),
    ("hold_after_trigger", True, "deviated", "marked", "7200"),
    ("hold_without_trigger", False, "followed", "marked", "7200"),
    ("exit_without_trigger", False, "deviated", "realized", "3825"),
    ("no_entry", True, "not_applicable", "no_entry", "0"),
    ("stopped_first_day", True, "not_applicable", "realized", "-9900"),
    ("stop_after_request", True, "followed", "realized", "-16650"),
])
def test_card_scores_exit_request_separately_from_pnl(
    simulated_receipt, scenario, triggered, expected, pnl_kind, pnl_cents,
):
    review, _ = simulated_receipt
    first = review["observations"][0]
    simulation = review["simulation"]
    if scenario in ("hold_without_trigger", "exit_without_trigger"):
        review["result"]["invalidated_on"] = None
        first["close_cents"] = 4510
    if scenario in ("hold_after_trigger", "hold_without_trigger"):
        simulation.update(exit_requested_on=None, shares_at_horizon=45, pnl_cents="7200")
        simulation["fills"].pop()
    if scenario == "no_entry":
        first.update(open=43.0, low=42.0)
        simulation.update(exit_requested_on=None, entry_rejected=True, fills=[], pnl_cents="0")
    if scenario == "stopped_first_day":
        first["low"] = 43.0
        simulation.update(exit_requested_on=None, pnl_cents="-9900")
        simulation["fills"][1].update(
            execution_id="SELL@2025-03-13", date="2025-03-13", price_cents=4350, reason="stop",
        )
    if scenario == "stop_after_request":
        review["observations"][1].update(open=42.0, low=41.5)
        simulation["fills"][1].update(price_cents=4200, reason="stop")
        simulation["pnl_cents"] = "-16650"
    decision_bytes, snapshot = _bind_simulation(review)
    card = _filled_card(decision_bytes)
    pinned = fingerprint(card, decision_bytes)
    result = review_card(
        card, _encode(review), snapshot, expected_card_sha256=pinned["card_sha256"],
        session_calendar=_SESSIONS, expected_calendar_sha256=_CALENDAR_PIN,
    )
    assert result["session_calendar"]["status"] == "verified"
    assert result["session_calendar"]["sha256"] == _CALENDAR_PIN
    assert result["decision_sha256"] == pinned["decision_sha256"]
    assert result["rule"] == pinned["rule"]
    assert result["process"]["trigger_observed"] is triggered
    assert result["process"]["adherence"] == expected
    assert result["process"]["position_open_at_first_close"] is (expected != "not_applicable")
    assert result["simulated_pnl"]["kind"] == pnl_kind
    assert result["simulated_pnl"]["pnl_cents"] == pnl_cents


@pytest.mark.parametrize(("seen_on", "relation"), [
    (None, "unknown"),
    ("2025-03-11", "recorded_before_cutoff_day"),
    ("2025-03-12", "same_day_unverified"),
])
def test_card_never_infers_source_availability(simulated_receipt, seen_on, relation):
    decision, _ = _bind_simulation(simulated_receipt[0])
    source = fingerprint(_filled_card(decision, seen_on), decision)["source_note"]
    assert source["date_relation"] == relation
    assert source["available_at_decision"] is None


def test_card_rejects_late_notes_unsupported_plans_and_changed_evidence(simulated_receipt):
    review, _ = simulated_receipt
    decision, snapshot = _bind_simulation(review)
    with pytest.raises(ValueError, match="after the replay decision cutoff"):
        fingerprint(_filled_card(decision, "2025-03-13"), decision)
    with pytest.raises(ValueError, match="source reference"):
        fingerprint(_encode(template(decision)), decision)
    card = _filled_card(decision)
    with pytest.raises(ValueError, match="decision SHA256"):
        fingerprint(card, decision + b"\n")
    short = json.loads(decision)
    short["sessions"] = 1
    with pytest.raises(ValueError, match="at least two"):
        template(_encode(short))
    pinned = fingerprint(card, decision)["card_sha256"]
    with pytest.raises(ValueError, match="card SHA256"):
        review_card(card + b"\n", _encode(review), snapshot, expected_card_sha256=pinned)
    with pytest.raises(ValueError, match="snapshot SHA256"):
        review_card(card, _encode(review), snapshot + b"\n", expected_card_sha256=pinned)
    review["decision_json"] += "\n"
    with pytest.raises(ValueError, match="decision SHA256"):
        review_card(card, _encode(review), snapshot, expected_card_sha256=pinned)


def test_card_cli_round_trip_preserves_utf8_notes_and_verified_fills(simulated_receipt, tmp_path):
    review, _ = simulated_receipt
    decision, snapshot = _bind_simulation(review)
    decision_file = tmp_path / "decision.json"
    card_file = tmp_path / "card.json"
    snapshot_file = tmp_path / "snapshot.json"
    review_file = tmp_path / "review.json"
    decision_file.write_bytes(decision)
    snapshot_file.write_bytes(snapshot)
    review_file.write_bytes(_encode(review))
    cli = (sys.executable, "-BS", "-m", "maintenance.journal.replay_decision_card")
    card = json.loads(subprocess.check_output([*cli, "template", decision_file]))
    card["source"].update(reference="案例笔记", takeaway="第一日收盘失效就排队退出")
    card_file.write_bytes(_encode(card))
    pin = json.loads(subprocess.check_output([*cli, "fingerprint", card_file, decision_file]))
    arguments = [
        *cli, "review", card_file, review_file, "--snapshot", snapshot_file,
        "--expected-card-sha256", pin["card_sha256"],
        "--expected-review-sha256", sha256(review_file.read_bytes()).hexdigest(),
    ]
    unchecked = json.loads(subprocess.check_output(arguments))
    assert unchecked["process"]["adherence"] == "unverified"
    calendar = tmp_path / "sessions.json"
    calendar.write_bytes(_SESSIONS)
    arguments.extend(["--session-calendar", calendar, "--expected-calendar-sha256", _CALENDAR_PIN])
    result = json.loads(subprocess.check_output(arguments))
    assert result["simulated_pnl"] == unchecked["simulated_pnl"]
    assert result["source_note"]["reference"] == "案例笔记"
    assert result["replay_evidence"]["review_hash_checked"] is True
    assert result["process"]["adherence"] == "followed"
    assert result["simulated_pnl"]["execution_ids"] == ["BUY@2025-03-13", "SELL@2025-03-14"]
    card_file.write_bytes(card_file.read_bytes() + b"\n")
    rejected = subprocess.run(arguments, capture_output=True, check=False)
    assert rejected.returncode == 2 and rejected.stdout == b""
    assert b"card SHA256" in rejected.stderr


def test_run_summary_is_portable_and_keeps_costs_and_fills(simulated_receipt, tmp_path):
    review, digest = simulated_receipt
    module = Path(__file__).resolve().parents[1] / "replay_thesis_evidence.py"
    local = tmp_path / module.name
    shutil.copyfile(module, local)
    source = tmp_path / "review.json"
    source.write_bytes(_encode(review))
    args = [
        sys.executable, "-BS", str(local), "summarize", str(source),
        "--expected-decision-sha256", digest,
        "--expected-review-sha256", sha256(source.read_bytes()).hexdigest(),
    ]
    run = subprocess.run(args, cwd=tmp_path, capture_output=True, check=True)
    result = json.loads(run.stdout)
    assert result["schema_version"] == 1 and result["kind"] == "trade_replay_run_summary"
    assert result["evidence"]["verifier_sha256"] == sha256(local.read_bytes()).hexdigest()
    assert result["evidence"]["decision_sha256"] == digest
    assert result["evidence"]["review_hash_checked"] is True
    assert result["instrument"] == {"case_id": "DEMO-A", "currency": "USD", "market": None}
    assert result["window"]["cutoff"] == "2025-03-12"
    assert result["window"]["first_observation"] == "2025-03-13"
    assert result["window"]["last_observation"] == "2025-03-14"
    assert result["window"]["snapshot_through_cutoff"] is None
    assert result["execution"]["initial_cash_cents"] == 1_000_000
    assert result["execution"]["risk_budget_cents"] == 10_000
    assert result["execution"]["fees_cents"] == result["execution"]["slippage_cents"] == 0
    assert result["parameters"]["trade_stop_usd"] == 43.5
    assert result["parameters"]["exit_requested_on"] == "2025-03-13"
    assert result["result"]["simulation"]["fills"] == review["simulation"]["fills"]
    assert result["result"]["simulation"]["pnl_cents"] == "3825"

    unverified = subprocess.run([*args[:-1], "0" * 64], cwd=tmp_path, capture_output=True, check=False)
    assert unverified.returncode == 2 and unverified.stdout == b""
    assert b"review SHA256" in unverified.stderr


def test_run_summary_covers_bound_older_evidence_without_a_simulation(bound_receipt):
    review, digest, raw = bound_receipt
    result = verify_review(_encode(review), expected_decision_sha256=digest, snapshot=raw, run_summary=True)
    assert result["source"]["snapshot_sha256"] == sha256(raw).hexdigest()
    assert result["source"]["snapshot_checked"] is True and result["source"]["available_at_decision"] is None
    assert result["window"]["snapshot_through_cutoff"] == {
        "first_date": "2025-03-11", "last_date": "2025-03-12", "rows": 2,
    }
    assert result["execution"] is None
    assert result["result"]["simulation"] is None
    assert result["evidence"]["decision_schema_version"] == 2
    assert result["evidence"]["review_schema_version"] == 1


def test_run_summary_explains_manual_exit_versus_open_position(simulated_receipt):
    review, digest = simulated_receipt
    exited = verify_review(_encode(review), expected_decision_sha256=digest, run_summary=True)
    review["simulation"].update(exit_requested_on=None, shares_at_horizon=45, pnl_cents="7200")
    review["simulation"]["fills"].pop()
    held = verify_review(_encode(review), expected_decision_sha256=digest, run_summary=True)
    assert exited["source"] == held["source"]
    assert exited["window"] == held["window"]
    assert exited["execution"] == held["execution"]
    assert exited["evidence"]["decision_sha256"] == held["evidence"]["decision_sha256"]
    assert {key for key in held["parameters"] if held["parameters"][key] != exited["parameters"][key]} == {
        "exit_requested_on",
    }
    assert exited["result"]["simulation"]["pnl_cents"] == "3825"
    assert held["result"]["simulation"]["pnl_cents"] == "7200"
    assert held["result"]["simulation"]["shares_at_horizon"] == 45
    assert exited["result"]["simulation"]["fills"][-1]["execution_id"] == "SELL@2025-03-14"


@pytest.mark.parametrize(("calendar", "pin", "reason"), [
    (_SESSIONS, "0" * 64, "SHA256"),
    (_SESSIONS, None, "both"),
    (None, _CALENDAR_PIN, "both"),
    (b"invalid", "match", "JSON"),
    (_encode(["2025-03-12", "2025-03-13"]), "match", "horizon"),
    (_encode(["2025-03-12", "2025-03-13", "2025-03-17"]), "match", "2025-03-17"),
])
def test_card_withholds_score_for_calendar_errors(simulated_receipt, calendar, pin, reason):
    review, _ = simulated_receipt
    decision, snapshot = _bind_simulation(review)
    card = _filled_card(decision)
    options = dict(
        expected_card_sha256=sha256(card).hexdigest(), session_calendar=calendar,
        expected_calendar_sha256=sha256(calendar).hexdigest() if pin == "match" else pin,
    )
    result = review_card(card, _encode(review), snapshot, **options)
    assert result["process"]["adherence"] == "insufficient_evidence"
    assert result["process"]["trigger_observed"] is None
    assert result["process"]["planned_exit_request_on"] is None
    assert reason in result["session_calendar"]["reason"]
    assert result["simulated_pnl"]["pnl_cents"] == "3825"
    with pytest.raises(ValueError, match="snapshot SHA256"):
        review_card(card, _encode(review), snapshot + b" ", **options)


@pytest.mark.parametrize("threshold", [4490, 4500])
def test_missing_first_session_cannot_score_even_with_matching_snapshot(simulated_receipt, threshold):
    review, _ = simulated_receipt
    decision = json.loads(review["decision_json"])
    decision["invalidation_cents"] = threshold
    review["decision_json"] = _encode(decision).decode()
    review["result"].update(date="2025-03-17", invalidated_on="2025-03-14" if threshold == 4500 else None)
    review["simulation"].update(exit_requested_on=None, shares_at_horizon=45, pnl_cents="7200")
    review["simulation"]["fills"].pop()
    review["simulation"]["fills"][0].update(date="2025-03-14", execution_id="BUY@2025-03-14")
    review["observations"][0]["date"] = "2025-03-14"
    review["observations"][1]["date"] = "2025-03-17"
    locked, snapshot = _bind_simulation(review)
    card = _filled_card(locked)
    result = review_card(
        card, _encode(review), snapshot, expected_card_sha256=sha256(card).hexdigest(),
        session_calendar=_SESSIONS, expected_calendar_sha256=_CALENDAR_PIN,
    )
    assert "expected trading session 2025-03-13" in result["session_calendar"]["reason"]
    assert result["process"]["adherence"] == "insufficient_evidence"
    assert result["simulated_pnl"]["execution_ids"] == ["BUY@2025-03-14"]


def test_summary_recomputes_inputs_and_counts_only_verified_triggered_opportunities(simulated_receipt, tmp_path):
    rows = []
    (tmp_path / "sessions.json").write_bytes(_SESSIONS)
    for case in ("unverified", "insufficient", "followed", "deviated", "no_trigger", "no_position"):
        review = deepcopy(simulated_receipt[0])
        if case == "deviated":
            review["simulation"].update(exit_requested_on=None, shares_at_horizon=45, pnl_cents="7200")
            review["simulation"]["fills"].pop()
        if case == "no_trigger":
            review["observations"][0]["close_cents"] = 4510
            review["result"]["invalidated_on"] = None
        if case == "no_position":
            review["observations"][0].update(open=43.0, low=42.0)
            review["simulation"].update(exit_requested_on=None, entry_rejected=True, fills=[], pnl_cents="0")
        decision = json.loads(review["decision_json"])
        decision["reason"] = case
        review["decision_json"] = _encode(decision).decode()
        locked, snapshot = _bind_simulation(review)
        card = _filled_card(locked)
        row = {"expected_card_sha256": sha256(card).hexdigest()}
        for field, data in (("card", card), ("review", _encode(review)), ("snapshot", snapshot)):
            row[field] = case + "-" + field + ".json"
            (tmp_path / row[field]).write_bytes(data)
        if case != "unverified":
            row.update(session_calendar="sessions.json",
                       expected_calendar_sha256="0" * 64 if case == "insufficient" else _CALENDAR_PIN)
        rows.append(row)

    manifest = tmp_path / "cases.json"
    args = [sys.executable, "-BS", "-m", "maintenance.journal.replay_decision_card", "summarize", manifest]
    manifest.write_bytes(_encode({"reviews": rows[:2]}))
    excluded = json.loads(subprocess.check_output(args))
    assert excluded["opportunities"] == 0 and excluded["adherence_rate"] is None
    manifest.write_bytes(_encode({"reviews": rows}))
    summary = json.loads(subprocess.check_output(args))
    assert summary["opportunities"] == 2 and summary["adherence_rate"] == 0.5
    assert summary["counts"] == dict(
        followed=1, deviated=1, not_triggered=1, not_applicable=1, unverified=1, insufficient_evidence=1,
    )
    manifest.write_bytes(_encode({"reviews": [rows[2], rows[2]]}))
    duplicate = subprocess.run(args, capture_output=True)
    assert duplicate.returncode == 2 and b"duplicate decision" in duplicate.stderr and not duplicate.stdout
    rows[0]["expected_card_sha256"] = "0" * 64
    manifest.write_bytes(_encode({"reviews": rows}))
    changed = subprocess.run(args, capture_output=True)
    assert changed.returncode == 2 and b"card SHA256" in changed.stderr and not changed.stdout
