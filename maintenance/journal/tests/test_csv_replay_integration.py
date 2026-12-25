"""Exercise the CSV and replay readers together in one installed Journal process."""

from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from maintenance.journal.examples.csv_lineage_demo import BUNDLE_SHA256, SOURCE_SHA256
from maintenance.journal.examples.replay_run_demo import (
    CALENDAR_SHA256, DECISION_SHA256, INPUTS, REVIEWS, _compare_runs, _verified_demo_runs,
)
from maintenance.journal.preflight_trades import preflight
from maintenance.journal.replay_decision_card import fingerprint, review_card, template
from maintenance.journal.replay_session_calendar import verify_review_calendar
from maintenance.journal.review_bundle import build_bundle
from maintenance.journal.review_trades import build_report
from maintenance.journal.strategy_attribution import attribution
from maintenance.journal.trade_performance import performance
from maintenance.journal.verify_trade_lineage import verify_trade_lineage


JOURNAL = Path(__file__).resolve().parents[1]


def _card():
    decision = (INPUTS / "decision.json").read_bytes()
    card = template(decision)
    card["source"].update(reference="Synthetic exercise", takeaway="Exit on first-close invalidation.")
    data = json.dumps(card).encode()
    recorded = fingerprint(data, decision)
    assert recorded["decision_sha256"] == DECISION_SHA256
    return data, recorded["card_sha256"]


def _review(card, pin, name, calendar, calendar_pin):
    return review_card(
        card, (INPUTS / f"{name}.json").read_bytes(), (INPUTS / "snapshot.json").read_bytes(),
        expected_card_sha256=pin, expected_review_sha256=REVIEWS[name],
        session_calendar=calendar, expected_calendar_sha256=calendar_pin,
    )


def _fill_csv(run):
    # Daily replays have no ticker or intraday timestamp. These are test labels only.
    rows = ["execution_id,datetime,symbol,side,quantity,price,amount,fee,currency"]
    assert run["execution"]["fees_cents"] == run["execution"]["slippage_cents"] == 0
    for fill in run["result"]["simulation"]["fills"]:
        price = Decimal(fill["price_cents"]).scaleb(-2)
        shares = fill["shares"]
        rows.append(
            f"{fill['execution_id']},{fill['date']} 09:30:00,DEMO,{fill['side'].lower()},"
            f"{shares},{price},{price * shares},0,USD"
        )
    return ("\n".join(rows) + "\n").encode()


def test_closed_replay_matches_fifo_but_open_mark_is_not_a_sale(tmp_path):
    card, pin = _card()
    calendar = (INPUTS / "session-calendar.json").read_bytes()
    runs = _verified_demo_runs()
    for name, adherence in (("manual", "followed"), ("hold", "deviated")):
        checked = _review(card, pin, name, calendar, CALENDAR_SHA256)
        run = runs[name]
        assert checked["process"]["adherence"] == adherence
        assert checked["session_calendar"]["sha256"] == run["session_calendar"]["sha256"]
        assert checked["replay_evidence"]["review_sha256"] == run["evidence"]["review_sha256"]
        assert checked["simulated_pnl"]["pnl_cents"] == run["result"]["simulation"]["pnl_cents"]

    source = _fill_csv(runs["manual"])
    ready, trades = preflight(source)
    assert ready["status"] == "ready"
    report = json.dumps(build_report(trades)).encode()
    bundle = tmp_path / "simulation.zip"
    receipt = build_bundle(trades, report, bundle, verify_fifo=True)
    audit = verify_trade_lineage(
        source, bundle.read_bytes(), expected_source_sha256=ready["source_sha256"],
        expected_bundle_sha256=receipt["bundle_sha256"],
    )["review"]
    match, = audit["fifo_matches"]
    assert (match["buy_execution_id"], match["sell_execution_id"]) == ("BUY@2025-03-13", "SELL@2025-03-14")
    assert (match["buy_source"]["source_line"], match["sell_source"]["source_line"]) == (2, 3)
    comparison = _compare_runs(runs)
    assert audit["recomputed_fifo_pnl"] == comparison["exit"]["realized_pnl_usd"] == "38.25"
    held, output = preflight(_fill_csv(runs["hold"]))
    assert held["status"] == "blocked" and held["ending_positions"] == {"DEMO": "45"}
    assert not output and held["normalized_sha256"] is None
    assert comparison["hold"]["marked_pnl_usd"] == "72.00"
    assert comparison["hold_minus_exit_usd"] == "33.75"


def test_csv_and_calendar_failures_do_not_invalidate_unrelated_evidence():
    folder = "csv-lineage-starter/maintenance/journal/examples/csv_lineage_demo_inputs/"
    with ZipFile(JOURNAL / "csv-lineage-starter.zip") as package:
        source = package.read(folder + "original.csv")
        mapping = package.read(folder + "column-map.json")
        bundle = package.read(folder + "review.zip")
    bad, output = preflight(source.replace(b",0.24,USD", b",,USD", 1), mapping)
    assert bad["status"] == "blocked" and not output
    assert bad["issues"][0]["source_line"] == 2
    card, pin = _card()
    assert _compare_runs(_verified_demo_runs())["hold_minus_exit_usd"] == "33.75"

    # Pin a calendar with insufficient coverage so the date check itself must reject it.
    short = b'["2025-03-12","2025-03-13"]'
    short_pin = sha256(short).hexdigest()
    for name in REVIEWS:
        checked = _review(card, pin, name, short, short_pin)
        assert checked["process"]["adherence"] == "insufficient_evidence"
        with pytest.raises(ValueError, match="full observation horizon"):
            verify_review_calendar(
                (INPUTS / f"{name}.json").read_bytes(), expected_decision_sha256=DECISION_SHA256,
                expected_review_sha256=REVIEWS[name], snapshot=(INPUTS / "snapshot.json").read_bytes(),
                session_calendar=short, expected_calendar_sha256=short_pin, run_summary=True,
            )
    audit = verify_trade_lineage(
        source, bundle, mapping=mapping, expected_source_sha256=SOURCE_SHA256, expected_bundle_sha256=BUNDLE_SHA256,
    )["review"]
    assert audit["cash_check"]["fees"] == "0.39"
    assert audit["recomputed_fifo_pnl"] == "1.61" and audit["fifo_match_count"] == 3


def test_performance_separates_pinned_replay_mark_from_closed_trade():
    runs = _verified_demo_runs()
    comparison = _compare_runs(runs)
    manual = _fill_csv(runs["manual"])
    hold = _fill_csv(runs["hold"])
    assert manual.startswith(hold)
    assert comparison["hold"]["marked_pnl_usd"] == "72.00"

    def at_cutoff(source, time):
        return performance(source, as_of="2025-03-14 " + time, time_zone="UTC", opening_flat=True)

    closed = at_cutoff(manual, "16:00:00")
    open_only = at_cutoff(hold, "16:00:00")
    before_sale = at_cutoff(manual, "09:29:59")
    assert before_sale["coverage"]["excluded_later_rows"] == 1
    assert before_sale["open"] == open_only["open"]
    assert open_only["open"][0]["remaining_quantity_exact"] == "45"
    assert open_only["open"][0]["realized_net_usd"] == "0.00"
    assert [f["id"] for f in closed["closed"][0]["fills"]] == [
        comparison["buy"]["execution_id"], comparison["exit"]["execution_id"]
    ]
    for window in ("recent_30_days", "history"):
        assert closed[window]["net_usd"] == comparison["exit"]["realized_pnl_usd"] == "38.25"
        assert (closed[window]["count"], closed[window]["win_rate_pct"]) == (1, "100.00")
        assert closed[window]["payoff_ratio"] is None
        empty = open_only[window]
        assert before_sale[window] == empty
        assert (empty["count"], empty["net_usd"], empty["fees_usd"]) == (0, "0.00", "0.00")
        assert empty["win_rate_pct"] is None and empty["payoff_ratio"] is None


def test_replay_split_between_versions_never_books_the_hold_mark():
    runs = _verified_demo_runs()
    comparison = _compare_runs(runs)
    assert comparison["hold"]["marked_pnl_usd"] == "72.00"
    for name in ("manual", "hold"):
        source = _fill_csv(runs[name])
        # The replay itself has no strategy owners. These splits are test inputs only.
        doc = dict(
            schema="journal.allocations.v1", mode="synthetic", account_id="demo", portfolio_id="core",
            source_sha256=sha256(source).hexdigest(), map_sha256=None,
            runs=[dict(run_id="run" + v, strategy_id="Alpha", version=v) for v in ("1", "2")],
            allocations=[
                dict(execution_id=fill["execution_id"], run_id="run" + v, decision_id="d" + v,
                     order_id=fill["side"], quantity=quantity)
                for fill in runs[name]["result"]["simulation"]["fills"]
                for v, quantity in [("1", "15"), ("2", "30")]
            ],
        )
        report = attribution(source, json.dumps(doc).encode(), as_of="2025-03-14 16:00:00",
                             time_zone="UTC", opening_flat=True)
        versions = report["strategies"][0]["versions"]
        assert report["coverage"]["status"] == "complete"
        for window in ("recent_30_days", "history"):
            assert report["reconciliation"]["closed_net_minus_account_usd"][window] == "0.00"
            if name == "manual":
                assert report["attributed"][window]["net_usd"] == comparison["exit"]["realized_pnl_usd"]
                assert [v[window]["net_usd"] for v in versions] == ["12.75", "25.50"]
            else:
                assert [v["open"][0]["remaining_quantity_exact"] for v in versions] == ["15", "30"]
                for v in versions:
                    assert v[window]["count"] == 0 and v[window]["net_usd"] == "0.00"
                    assert v[window]["win_rate_pct"] is None and v[window]["payoff_ratio"] is None
