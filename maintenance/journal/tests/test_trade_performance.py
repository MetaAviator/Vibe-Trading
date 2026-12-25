"""Synthetic acceptance tests for flat-to-flat performance, independent of agent tools."""

import csv
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

import pytest

from maintenance.journal.examples.csv_lineage_demo import BUNDLE_SHA256, SOURCE_SHA256
from maintenance.journal.preflight_trades import preflight
from maintenance.journal.performance_receipt import render
from maintenance.journal.review_bundle import verify_bundle
from maintenance.journal.trade_performance import performance
from maintenance.journal.verify_trade_lineage import verify_trade_lineage

BASE = Path(__file__).resolve().parents[1]
CSV = BASE / "examples/synthetic_trade_cycles.csv"
AS_OF = "2026-01-31 15:00:00"


def review(payload=None, as_of=AS_OF, **kwargs):
    return performance(
        payload or CSV.read_bytes(),
        as_of=as_of,
        time_zone="UTC",
        opening_flat=True,
        **kwargs,
    )


def test_old_zip_and_strict_fifo_unchanged():
    with ZipFile(BASE / "review-starter.zip") as starter:
        payload = starter.read("review.zip")
        strict = verify_bundle(
            payload,
            expected_sha256=starter.read("review-sha256.txt").decode().strip(),
            verify_fifo=True,
        )
    with ZipFile(BytesIO(payload)) as bundle:
        source = bundle.read("trades.csv")
    result = review(source)
    assert result["source_sha256"] == strict["source_sha256"]
    assert [t["realized_net_usd"] for t in result["closed"]] == ["4.56", "-2.95"]
    assert [m["net_usd"] for t in result["closed"] for m in t["fifo"]] == [
        m["net_pnl_usd"] for m in strict["fifo_matches"]
    ]
    s = result["history"]
    assert s["net_usd"] == strict["recomputed_fifo_pnl"] == "1.61"
    assert s["fees_usd"] == strict["cash_check"]["fees"] == "0.39"
    assert (s["count"], s["win_rate_pct"], s["payoff_ratio"]) == (2, "50.00", "1.5458")


def test_independent_cash_by_source_line_and_window():
    r = review()
    rows = list(csv.DictReader(StringIO(CSV.read_text())))
    # Manual source links. Sum execution cash flows, independent of matching or cycle code.
    groups = [[2, 3], [4, 5, 6, 7], [10, 11]]
    pnl = []
    for trade, numbers in zip(r["closed"], groups, strict=True):
        assert [f["line"] for f in trade["fills"]] == numbers
        source = [rows[n - 2] for n in numbers]
        assert [f["id"] for f in trade["fills"]] == [
            row["execution_id"] for row in source
        ]
        fees = sum(Decimal(row["fee"]) for row in source)
        net = (
            sum(
                (1 if row["side"] == "sell" else -1) * Decimal(row["amount"])
                for row in source
            )
            - fees
        )
        assert Fraction(trade["realized_fees_exact"]) == Fraction(fees)
        assert Decimal(trade["realized_net_usd"]) == net
        pnl.append(net)
    assert sum(pnl) == Decimal(r["history"]["net_usd"]) == Decimal("3.55")
    assert sum(pnl[1:]) == Decimal(r["recent_30_days"]["net_usd"]) == Decimal("5.55")
    assert r["history"]["win_rate_pct"] == "33.33"
    assert r["history"]["payoff_ratio"] == "2.7750"
    rec = r["recent_30_days"]
    assert (rec["start_date"], rec["wins"], rec["flat"], rec["win_rate_pct"]) == (
        "2026-01-02",
        1,
        1,
        "50.00",
    )
    assert rec["payoff_ratio"] is None and rec["undefined"] == ["no_losses"]
    assert r["coverage"]["excluded_later_rows"] == 1
    (position,) = r["open"]
    assert (position["remaining_quantity_exact"], position["realized_net_usd"]) == (
        "2",
        "0.96",
    )
    assert Fraction(position["realized_fees_exact"]) == Fraction(1, 30) + Fraction(
        1, 100
    )
    assert position["incurred_fees_exact"] == "11/100"
    later = review(as_of="2026-01-31 15:00:01")
    assert not later["open"] and later["history"]["count"] == 4
    assert later["history"]["net_usd"] == "0.44"
    assert later["history"]["avg_loss_usd"] == "-2.56"
    assert later["history"]["payoff_ratio"] == "2.1722"


@pytest.mark.parametrize(
    ("cutoff", "count", "rate", "reason"),
    [
        ("2025-11-30 00:00:00", 0, None, "no_closed_trades"),
        ("2026-01-01 23:59:59", 1, "0.00", "no_wins"),
        ("2026-03-02 00:00:00", 0, None, "no_closed_trades"),
        ("2026-03-01 23:59:59", 2, "0.00", "no_wins"),
    ],
)
def test_undefined(cutoff, count, rate, reason):
    group = review(as_of=cutoff)["recent_30_days"]
    assert (group["count"], group["win_rate_pct"]) == (count, rate)
    assert group["payoff_ratio"] is None and reason in group["undefined"]


def test_same_second_reopen_and_half_even():
    payload = (
        CSV.read_bytes().splitlines()[0]
        + b"\n"
        + b"".join(
            f"{i},2026-01-01 10:00:00,AAA,{side},1,{price},{price},0,USD\n".encode()
            for i, (side, price) in enumerate(
                [("buy", "1"), ("sell", "1.005"), ("buy", "1"), ("sell", "1.015")]
            )
        )
    )
    assert [t["realized_net_usd"] for t in review(payload)["closed"]] == [
        "0.00",
        "0.02",
    ]


def test_attestation_and_missing_basis():
    with pytest.raises(ValueError, match="flat opening"):
        performance(CSV.read_bytes(), time_zone="UTC", as_of=AS_OF, opening_flat=False)
    with pytest.raises(ValueError, match="line 2: sell exceeds"):
        review(
            b"\n".join(
                CSV.read_bytes().splitlines()[:1] + CSV.read_bytes().splitlines()[2:]
            )
        )


@pytest.mark.parametrize("stamp", ["2026-03-08 02:30:00", "2026-11-01 01:00:00"])
def test_dst_transition_is_never_guessed(stamp):
    with pytest.raises(ValueError, match="ambiguous or nonexistent"):
        performance(
            CSV.read_bytes(),
            time_zone="America/New_York",
            as_of=stamp,
            opening_flat=True,
        )


def test_mapping_lineage_and_html_safety():
    payload = (
        CSV.read_bytes()
        .replace(b"\r\n", b"\n")
        .replace(b"execution_id", b"identifier")
        .replace(b"B01,", b'\n"<script>\nid",')
    )
    fields = CSV.read_text().splitlines()[0].split(",")
    mapping = json.dumps(
        {**{k: k for k in fields}, "execution_id": "identifier"}
    ).encode()
    r = review(payload, mapping=mapping)
    assert r["map_sha256"] == sha256(mapping).hexdigest()
    assert [f["line"] for f in r["closed"][0]["fills"]] == [3, 5]
    html = render(r)
    assert b"&lt;script&gt;" in html and b"<script>" not in html
    assert b"default-src 'none'" in html and b"50.00%" in html
    assert html == render(review(payload, mapping=mapping))


def test_stdlib_cli_and_no_replace(tmp_path):
    target = tmp_path / "review.html"
    command = [
        sys.executable,
        "-BS",
        "-m",
        "maintenance.journal.trade_performance",
        str(CSV),
        "--time-zone",
        "UTC",
        "--as-of",
        AS_OF,
        "--output-html",
        str(target),
    ]
    assert subprocess.run(command, capture_output=True).returncode == 2
    command.append("--opening-flat")
    assert json.loads(subprocess.check_output(command)) == review()
    target.write_bytes(b"keep")
    assert subprocess.run(command, capture_output=True).returncode == 2
    assert target.read_bytes() == b"keep"


def test_original_export_matches_preflight_and_pinned_fifo_by_physical_line():
    folder = "csv-lineage-starter/maintenance/journal/examples/csv_lineage_demo_inputs/"
    with ZipFile(BASE / "csv-lineage-starter.zip") as starter:
        source = starter.read(folder + "original.csv")
        mapping = starter.read(folder + "column-map.json")
        bundle = starter.read(folder + "review.zip")
    prepared, normalized = preflight(source, mapping)
    audit = verify_trade_lineage(
        source, bundle, mapping=mapping, expected_source_sha256=SOURCE_SHA256,
        expected_bundle_sha256=BUNDLE_SHA256,
    )
    result = review(source, mapping=mapping)
    assert result["source_sha256"] == prepared["source_sha256"] == audit["original_source_sha256"]
    assert result["map_sha256"] == sha256(mapping).hexdigest()
    assert sha256(normalized).hexdigest() == audit["normalized_sha256"]
    fills = {f["id"]: f for t in result["closed"] for f in t["fills"]}
    assert len(fills) == prepared["source_records"] == 5
    pairs = [leg for t in result["closed"] for leg in t["fifo"]]
    for leg, verified in zip(pairs, audit["review"]["fifo_matches"], strict=True):
        for side in ("buy", "sell"):
            identity = verified[side + "_execution_id"]
            assert leg[side + "_id"] == identity
            assert leg[side + "_fee_exact"] == verified[side + "_fee_usd_exact"]
            origin = verified[side + "_source"]
            fill = fills[identity]
            assert fill["line"] == origin["source_line"]
            assert fill.get("end_line", fill["line"]) == origin["source_end_line"]
        assert leg["net_usd"] == verified["net_pnl_usd"]
    html = render(result).decode()
    assert "2–3</td><td><code>S001" in html and "合成备注" not in html
    for window in ("recent_30_days", "history"):
        values = result[window]
        assert values == review(normalized)[window]
        assert (values["count"], values["win_rate_pct"], values["payoff_ratio"]) == (2, "50.00", "1.5458")
        assert values["net_usd"] == audit["review"]["recomputed_fifo_pnl"] == "1.61"
        assert values["fees_usd"] == audit["review"]["cash_check"]["fees"] == "0.39"
    with pytest.raises(ValueError, match="line 2"):
        review(source.replace(b",0.24,USD", b",,USD", 1), mapping=mapping)


def test_partial_exit_and_its_fees_enter_both_windows_only_on_final_sale():
    source = CSV.read_bytes()
    before = review(source)
    # Remove just the open cycle and the next-second sale. Both summaries must stay unchanged.
    without_open = review(b"\n".join(
        row for row in source.splitlines() if not row.startswith((b"B04,", b"S04,", b"S06,"))
    ))
    after = review(source, as_of="2026-01-31 15:00:01")
    for window, count, rate, ratio, net in [
        ("recent_30_days", 3, "33.33", "1.7846", "2.44"),
        ("history", 4, "25.00", "2.1722", "0.44"),
    ]:
        assert before[window] == without_open[window]
        assert before[window]["fees_usd"] == "0.55"
        totals = after[window]
        assert (totals["count"], totals["win_rate_pct"], totals["payoff_ratio"]) == (count, rate, ratio)
        assert (totals["fees_usd"], totals["net_usd"]) == ("0.66", net)
        assert Decimal(totals["net_usd"]) - Decimal(before[window]["net_usd"]) == Decimal("-3.11")


def test_fee_on_prior_close_changes_history_only():
    # The first sale precedes the recent window by one second.
    source = CSV.read_bytes()
    charged = review(source.replace(b"AAA,sell,1,8,8,0,USD", b"AAA,sell,1,8,8,0.50,USD"))
    assert charged["recent_30_days"] == review(source)["recent_30_days"]
    history = charged["history"]
    assert (history["fees_usd"], history["net_usd"], history["payoff_ratio"]) == ("1.05", "3.05", "2.2200")
    assert (history["count"], history["win_rate_pct"]) == (3, "33.33")
