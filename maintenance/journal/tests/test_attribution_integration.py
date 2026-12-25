"""Reconcile fixed, synthetic allocations across the installed Journal readers."""

from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

from maintenance.journal.attribution_receipt import render
from maintenance.journal.preflight_trades import preflight
from maintenance.journal.strategy_attribution import attribution
from maintenance.journal.trade_performance import performance


def manifest(source, splits, mapping=None):
    return dict(
        schema="journal.allocations.v1", mode="synthetic", account_id="demo", portfolio_id="core",
        source_sha256=sha256(source).hexdigest(),
        map_sha256=sha256(mapping).hexdigest() if mapping else None,
        runs=[
            dict(run_id=run, strategy_id=strategy, version=version)
            for run, strategy, version in [("A1", "Alpha", "1"), ("A2", "Alpha", "2"), ("B1", "Beta", "1")]
        ],
        allocations=[
            dict(execution_id=key, run_id=run, order_id="O-" + key, decision_id="D-" + run, quantity=str(q))
            for key, parts in splits.items() for run, q in parts.items()
        ],
    )


def shared_aaa():
    rows = ["execution_id,datetime,symbol,side,quantity,price,amount,fee,currency"]
    splits = {}
    # One older cycle, three within the window (including day one), then an open buy.
    runs = ("A1", "A2", "B1")
    for day, prices in [
        ("01", ("96.97", "100.97", "102.97")),
        ("02", ("94.97", "103.97", "97.97")),
        ("15", ("101.97", "96.97", "98.97")),
        ("30", ("98.97", "101.97", "101.97")),
    ]:
        for i, (run, price) in enumerate(zip(runs, prices, strict=True)):
            key = f"B{day}-{run}"
            rows.append(f"{key},2026-01-{day} 10:00:0{i},AAA,buy,1,{price},{price},0.01,USD")
            splits[key] = {run: 1}
        rows.append(f"S{day},2026-01-{day} 11:00:00,AAA,sell,3,100,300,0.06,USD")
        splits["S" + day] = dict.fromkeys(runs, 1)
    rows.append("OPEN,2026-01-31 15:00:00,AAA,buy,6,100,600,0.12,USD")
    splits["OPEN"] = dict(A1=1, A2=2, B1=3)
    source = ("\n".join(rows) + "\n").encode()
    return source, manifest(source, splits)


def review(source, doc, mapping=None, cutoff="2026-01-31 15:00:00"):
    options = dict(mapping=mapping, as_of=cutoff, time_zone="UTC", opening_flat=True)
    report = attribution(source, json.dumps(doc).encode(), **options)
    assert report["account"] == performance(source, **options)
    ledger = report["reconciliation"]
    assert ledger["account"] == ledger["recombined"]
    return report


def metrics(book, window):
    return tuple(book[window][k] for k in ("count", "net_usd", "fees_usd", "win_rate_pct", "payoff_ratio"))


def test_shared_sales_reconcile_versions_and_exclude_open_costs():
    source, doc = shared_aaa()
    report = review(source, doc)
    before = review(source, doc, cutoff="2026-01-31 14:59:59")
    assert report["coverage"]["attributed_rows"] == 17
    assert report["reconciliation"]["account"] == dict(
        positions_exact={"AAA": "6"}, incurred_fees_exact="12/25", net_trade_cash_exact="-14978/25",
    )
    recent, history = "recent_30_days", "history"
    assert metrics(report["account"], recent) == (3, "2.00", "0.27", "66.67", "0.8333")
    assert metrics(report["account"], history) == (4, "1.00", "0.36", "50.00", "1.2500")
    alpha, beta = report["strategies"]
    assert (alpha["strategy_id"], beta["strategy_id"]) == ("Alpha", "Beta")
    versions = alpha["versions"] + beta["versions"]
    assert [v["version"] for v in versions] == ["1", "2", "1"]
    assert [metrics(v, recent) for v in versions] == [
        (3, "4.00", "0.09", "66.67", "1.5000"),
        (3, "-3.00", "0.09", "33.33", "1.0000"),
        (3, "1.00", "0.09", "66.67", "0.7500"),
    ]
    assert [metrics(v, history) for v in versions] == [
        (4, "7.00", "0.12", "75.00", "1.5000"),
        (4, "-4.00", "0.12", "25.00", "1.2857"),
        (4, "-2.00", "0.12", "50.00", "0.6000"),
    ]
    for i, version in enumerate(versions, 1):
        held, = version["open"]
        assert held["remaining_quantity_exact"] == str(i)
        assert Fraction(held["fills"][0]["fee"]) == Fraction(i, 50)
        for cycle in version["closed"]:
            buy, sale = cycle["fills"]
            assert (sale["id"], sale["run_id"]) == ("S" + buy["id"][1:3], buy["run_id"])
            assert Fraction(sale["quantity"]) == 1 and Fraction(sale["fee"]) == Fraction(1, 50)
    for window, count in [(recent, 9), (history, 12)]:
        assert report["attributed"][window]["count"] == count
        assert report["reconciliation"]["closed_net_minus_account_usd"][window] == "0.00"
        assert report["account"][window]["fees_exact"] == report["attributed"][window]["fees_exact"]
        for scope in ("account", "attributed"):
            assert report[scope][window] == before[scope][window]
        for current, prior in zip(report["strategies"], before["strategies"], strict=True):
            assert current[window] == prior[window]
            for version, earlier in zip(current["versions"], prior["versions"], strict=True):
                assert version[window] == earlier[window]


def test_missing_shared_sale_withholds_only_the_affected_aaa_cycle():
    source, doc = shared_aaa()
    doc["allocations"] = [r for r in doc["allocations"] if (r["execution_id"], r["run_id"]) != ("S15", "A2")]
    report = review(source, doc)
    assert report["coverage"] == dict(status="partial", included_rows=17, attributed_rows=13, withheld_rows=4)
    gap, = report["withheld"]
    assert gap["execution_ids"] == ["B15-A1", "B15-A2", "B15-B1", "S15"]
    assert gap["gaps"] == [dict(execution_id="S15", line=13, missing_quantity_exact="1")]
    ledger = report["reconciliation"]
    assert ledger["closed_net_minus_account_usd"] is None
    assert ledger["withheld"] == dict(net_trade_cash_exact="2", incurred_fees_exact="9/100", positions_exact={})
    assert report["attributed"]["history"]["net_usd"] == "-1.00"
    assert report["attributed"]["history"]["count"] == 9
    assert ledger["attributed"]["positions_exact"] == {"AAA": "6"}


def test_mapped_multiline_fill_and_missing_share_retain_source_range():
    folder = "csv-lineage-starter/maintenance/journal/examples/csv_lineage_demo_inputs/"
    with ZipFile(Path(__file__).resolve().parents[1] / "csv-lineage-starter.zip") as starter:
        source = starter.read(folder + "original.csv")
        mapping = starter.read(folder + "column-map.json")
    prepared, _ = preflight(source, mapping)
    doc = manifest(source, dict(S001=dict(A1=1, B1=1), S002=dict(A2=1), S003=dict(A1=1),
                                S004=dict(B1=1), S005=dict(A2=1)), mapping)
    report = review(source, doc, mapping)
    assert report["account"]["source_sha256"] == prepared["source_sha256"]
    assert report["attributed"]["history"]["net_usd"] == "1.61"
    assert report["attributed"]["history"]["fees_usd"] == "0.39"
    for owner in report["strategies"]:
        fill = owner["versions"][0]["closed"][0]["fills"][0]
        assert (fill["id"], fill["line"], fill["end_line"]) == ("S001", 2, 3)
        assert Fraction(fill["fee"]) == Fraction(12, 100)
    html = render(report).decode()
    assert html.count("原行 2–3") == 2 and "合成备注" not in html
    doc["allocations"].pop(1)
    partial = review(source, doc, mapping)
    assert "S001（行 2–3，缺 1 股）" in render(partial).decode()
    assert partial["attributed"]["history"]["net_usd"] == "-2.95"
