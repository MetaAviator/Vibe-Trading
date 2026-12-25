"""Independent expectations for hash-bound, multi-strategy attribution."""

import csv
from fractions import Fraction
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys

import pytest

from maintenance.journal.attribution_receipt import render
from maintenance.journal.strategy_attribution import attribution
from maintenance.journal.trade_performance import performance

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
CSV = EXAMPLES / "strategy_fills.csv"
MANIFEST = EXAMPLES / "strategy_allocations.json"
SOURCE = CSV.read_bytes()
AS_OF = "2026-01-31 15:00:00"


def manifest():
    return json.loads(MANIFEST.read_bytes())


def run(doc=None, source=SOURCE, cutoff=AS_OF, mapping=None):
    raw = MANIFEST.read_bytes() if doc is None else json.dumps(doc).encode()
    return attribution(source, raw, as_of=cutoff, time_zone="UTC", opening_flat=True, mapping=mapping)


def test_opposing_positions_and_version_rollup():
    r = run()
    assert r["account"] == performance(SOURCE, as_of=AS_OF, time_zone="UTC", opening_flat=True)
    assert r["manifest_sha256"] == sha256(MANIFEST.read_bytes()).hexdigest()
    assert r["coverage"] == dict(status="complete", included_rows=5, attributed_rows=5, withheld_rows=0)
    account = r["account"]["recent_30_days"]
    assert (account["count"], account["flat"], account["net_usd"]) == (1, 1, "0.00")
    combined = r["attributed"]["recent_30_days"]
    assert (combined["wins"], combined["losses"], combined["win_rate_pct"], combined["payoff_ratio"]) == (
        1,
        1,
        "50.00",
        "1.0000",
    )
    alpha, beta = r["strategies"]
    assert [s["recent_30_days"]["net_usd"] for s in (alpha, beta)] == ["10.00", "-10.00"]
    assert [(v["version"], v["history"]["net_usd"]) for v in alpha["versions"]] == [
        ("1", "0.95"),
        ("2", "10.00"),
    ]
    assert alpha["history"]["net_usd"] == "10.95"
    assert beta["history"]["net_usd"] == "-8.10"
    assert r["attributed"]["history"]["win_rate_pct"] == "75.00"
    assert r["attributed"]["history"]["payoff_ratio"] == "0.4283"
    assert r["attributed"]["history"]["fees_usd"] == "0.15"
    assert r["account"]["history"]["count"] == 2
    assert r["attributed"]["history"]["count"] == 4
    assert r["account"]["history"]["net_usd"] == r["attributed"]["history"]["net_usd"] == "2.85"


def test_each_allocated_fill_against_raw_rows_and_links():
    r = run()
    source = list(csv.DictReader(StringIO(SOURCE.decode())))
    doc = manifest()
    seen = []
    for strategy in r["strategies"]:
        for version in strategy["versions"]:
            for trade in version["closed"]:
                cash = Fraction()
                for portion in trade["fills"]:
                    fill = source[portion["line"] - 2]
                    allocation = doc["allocations"][portion["allocation_index"] - 1]
                    seen.append(portion["allocation_index"])
                    assert portion["id"] == allocation["execution_id"] == fill["execution_id"]
                    for key in ("order_id", "decision_id", "run_id", "quantity"):
                        assert portion[key] == allocation[key]
                    assert (
                        dict(
                            strategy_id=strategy["strategy_id"],
                            version=version["version"],
                            run_id=portion["run_id"],
                        )
                        in doc["runs"]
                    )
                    ratio = Fraction(allocation["quantity"]) / Fraction(fill["quantity"])
                    assert Fraction(portion["fee"]) == ratio * Fraction(fill["fee"])
                    direction = 1 if fill["side"] == "sell" else -1
                    cash += ratio * (direction * Fraction(fill["amount"]) - Fraction(fill["fee"]))
                assert Fraction(trade["realized_net_usd"]) == cash
    assert sorted(seen) == list(range(1, 9))


def test_partial_or_missing_references_withhold_only_the_affected_cycle():
    doc = manifest()
    doc["allocations"].pop()
    r = run(doc)
    assert r["coverage"] == dict(status="partial", included_rows=5, attributed_rows=2, withheld_rows=3)
    (issue,) = r["withheld"]
    assert issue["execution_ids"] == ["F03", "F04", "F05"]
    assert issue["gaps"] == [dict(execution_id="F05", line=6, missing_quantity_exact="1")]
    assert r["reconciliation"]["closed_net_minus_account_usd"] is None
    assert r["account"]["recent_30_days"]["count"] == 1
    assert r["attributed"]["recent_30_days"]["win_rate_pct"] is None
    assert r["attributed"]["history"]["count"] == 2
    assert "部分成交待补证" in render(r).decode()
    doc["allocations"] = []
    assert run(doc)["strategies"] == [] and run(doc)["coverage"]["withheld_rows"] == 5


def test_empty_and_exact_cutoff_ignores_future_missing_allocations():
    doc = manifest()
    doc["allocations"] = doc["allocations"][:-2]
    early = run(doc, cutoff="2025-12-01 00:00:00")
    assert early["coverage"]["status"] == "empty" and not early["strategies"]
    open_report = run(doc, cutoff="2026-01-05 09:59:59")
    assert open_report["coverage"]["status"] == "complete"
    assert open_report["reconciliation"]["account"]["positions_exact"] == {"AAA": "2"}
    assert open_report["reconciliation"]["account"]["net_trade_cash_exact"] == "-4343/20"
    assert sum(len(v["open"]) for s in open_report["strategies"] for v in s["versions"]) == 2
    assert run(doc, cutoff="2026-01-05 10:00:00")["coverage"]["status"] == "partial"


def test_a_strategy_can_close_while_the_account_is_open():
    raw = SOURCE.replace(b"sell,2,110,220", b"sell,1,110,110")
    doc = manifest()
    doc["source_sha256"] = sha256(raw).hexdigest()
    doc["allocations"].pop()
    r = run(doc, raw)
    assert r["account"]["recent_30_days"]["count"] == 0
    assert r["attributed"]["recent_30_days"]["net_usd"] == "10.00"
    assert r["strategies"][1]["versions"][0]["open"][0]["remaining_quantity_exact"] == "1"
    assert r["reconciliation"]["closed_net_minus_account_usd"]["history"] == "10.00"
    assert r["reconciliation"]["account"] == r["reconciliation"]["attributed"]


def test_one_version_can_close_across_runs_but_not_versions():
    doc = manifest()
    doc["runs"].append(dict(strategy_id="Alpha", version="2", run_id="another"))
    doc["allocations"][-2]["run_id"] = "another"
    assert run(doc)["strategies"][0]["recent_30_days"]["count"] == 1
    doc["runs"][-1]["version"] = "3"
    with pytest.raises(ValueError, match="Alpha version 3: CSV line 6"):
        run(doc)


def test_fractional_split_and_half_even_rounding_delta():
    raw = SOURCE.replace(b"220,0,USD", b"220,0.01,USD")
    doc = manifest()
    doc["source_sha256"] = sha256(raw).hexdigest()
    r = run(doc, raw)
    assert r["account"]["recent_30_days"]["net_usd"] == "0.00"
    assert r["attributed"]["recent_30_days"]["net_usd"] == "0.00"
    assert r["reconciliation"]["account"]["net_trade_cash_exact"] == "71/25"
    # Split a single existing one-share lot into halves to exercise a true
    # one-cent difference between the original and two separately rounded legs.
    raw = (
        SOURCE.splitlines()[0]
        + b"\nF03,2026-01-02 09:00:00,AAA,buy,1,100,100,0.01,USD\nF05,2026-01-02 10:00:00,AAA,sell,1,110,110,0,USD\n"
    )
    doc["source_sha256"] = sha256(raw).hexdigest()
    doc["allocations"] = [
        dict(execution_id=f, decision_id="D" + f + run_id, run_id=run_id, order_id="O" + f, quantity="0.5")
        for f in ("F03", "F05")
        for run_id in ("A2", "B1")
    ]
    r = run(doc, raw)
    assert r["account"]["history"]["net_usd"] == "9.99"
    assert r["attributed"]["history"]["net_usd"] == "10.00"
    assert r["reconciliation"]["closed_net_minus_account_usd"]["history"] == "0.01"
    assert r["reconciliation"]["attributed"]["incurred_fees_exact"] == "1/100"


def test_recurring_fee_and_rebate_conserved():
    raw = SOURCE.replace(b"90,0.09", b"90,0.01").replace(b"93,0.06", b"93,-0.02")
    doc = manifest()
    doc["source_sha256"] = sha256(raw).hexdigest()
    r = run(doc, raw)
    first = r["strategies"][0]["versions"][0]["closed"][0]
    assert [f["fee"] for f in first["fills"]] == ["1/300", "-1/150"]
    assert r["reconciliation"]["account"]["incurred_fees_exact"] == "-1/100"
    assert r["reconciliation"]["attributed"] == r["reconciliation"]["account"]


@pytest.mark.parametrize("bad", ["0", "-1", "0.0", "1e-1", "NaN", 1, True, None, " 1", "1/2", "4"])
def test_invalid_or_excess_quantity(bad):
    doc = manifest()
    doc["allocations"][0]["quantity"] = bad
    with pytest.raises(ValueError, match="quantity"):
        run(doc)


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("run_id", "missing", "unknown run"),
        ("order_id", "O05", "conflicting order"),
        ("execution_id", "missing", "unknown execution"),
        ("execution_id", [], "unknown execution"),
        ("decision_id", "", "invalid decision"),
        ("unexpected", "extra", "invalid fields"),
    ],
)
def test_invalid_links(field, value, reason):
    doc = manifest()
    doc["allocations"][0][field] = value
    with pytest.raises(ValueError, match=reason):
        run(doc)


def test_duplicate_run_and_duplicate_fill_owner():
    doc = manifest()
    doc["runs"].append(doc["runs"][0])
    with pytest.raises(ValueError, match="duplicate run"):
        run(doc)
    doc = manifest()
    doc["allocations"].append(doc["allocations"][0])
    with pytest.raises(ValueError, match="duplicate strategy"):
        run(doc)


def test_mapping_and_exact_file_identity():
    doc = manifest()
    with pytest.raises(ValueError, match="source_sha256"):
        run(doc, SOURCE + b"\n")
    raw = SOURCE.replace(b"execution_id", b"identifier")
    fields = SOURCE.decode().splitlines()[0].split(",")
    mapping = json.dumps({k: k if k != "execution_id" else "identifier" for k in fields}).encode()
    doc["source_sha256"] = sha256(raw).hexdigest()
    with pytest.raises(ValueError, match="map_sha256"):
        run(doc, raw, mapping=mapping)
    doc["map_sha256"] = sha256(mapping).hexdigest()
    assert run(doc, raw, mapping=mapping)["attributed"] == run()["attributed"]


def test_manifest_strict_and_html_escaping():
    with pytest.raises(ValueError, match="duplicate"):
        attribution(
            SOURCE, b'{"mode":"paper","mode":"backtest"}', as_of=AS_OF, time_zone="UTC", opening_flat=True
        )
    doc = manifest()
    doc["mode"] = "live"
    with pytest.raises(ValueError, match="synthetic"):
        run(doc)
    raw = SOURCE.replace(b"F01,", b"<script>,")
    doc = manifest()
    doc["source_sha256"] = sha256(raw).hexdigest()
    for row in doc["allocations"][:2]:
        row["execution_id"] = "<script>"
    html = render(run(doc, raw))
    assert b"<script>" not in html and b"&lt;script&gt;" in html
    assert b"default-src 'none'" in html


def test_cli_output_protection(tmp_path):
    path = tmp_path / "report.html"
    args = [
        sys.executable,
        "-BS",
        "-m",
        "maintenance.journal.strategy_attribution",
        str(CSV),
        str(MANIFEST),
        "--time-zone",
        "UTC",
        "--as-of",
        AS_OF,
        "--output-html",
        str(path),
    ]
    assert subprocess.run(args, capture_output=True).returncode == 2
    args.append("--opening-flat")
    assert json.loads(subprocess.check_output(args)) == run()
    assert path.read_bytes() == render(run())
    path.write_bytes(b"keep")
    assert subprocess.run(args, capture_output=True).returncode == 2 and path.read_bytes() == b"keep"


def test_external_manifest_digest_prevents_silent_reassignment():
    raw = MANIFEST.read_bytes()
    pin = sha256(raw).hexdigest()
    r = attribution(
        SOURCE, raw, expected_manifest_sha256=pin, as_of=AS_OF, time_zone="UTC", opening_flat=True
    )
    assert r["manifest_digest_checked"] and not run()["manifest_digest_checked"]
    with pytest.raises(ValueError, match="manifest SHA256"):
        attribution(
            SOURCE,
            raw.replace(b"Alpha", b"Other"),
            expected_manifest_sha256=pin,
            as_of=AS_OF,
            time_zone="UTC",
            opening_flat=True,
        )


def test_unassigned_cycle_does_not_hide_later_flat_to_flat_cycle_in_same_symbol():
    raw = SOURCE.replace(b"BBB", b"AAA")
    doc = manifest()
    doc["source_sha256"] = sha256(raw).hexdigest()
    del doc["allocations"][0]
    r = run(doc, raw)
    assert r["coverage"]["withheld_rows"] == 2
    assert r["attributed"]["history"]["count"] == 2
    assert r["attributed"]["history"]["win_rate_pct"] == "50.00"
    assert r["reconciliation"]["withheld"]["incurred_fees_exact"] == "3/20"
    assert r["reconciliation"]["account"] == r["reconciliation"]["recombined"]
