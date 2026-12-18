"""Regression checks for information time, original units and blocked conversions."""

import json
import re

import pytest

from maintenance.journal import venue_access, venue_scope
from maintenance.journal.cross_market import _compare, main
from maintenance.journal.cross_market_receipt import render
from maintenance.journal.examples.cross_market_trial import CASES, sample, trial
from maintenance.journal.examples.scope_samples import samples
from maintenance.journal.examples.scope_trial import ACCESS, CUTOFF, END, START, _demo
from maintenance.journal.strategy_card import encode

RAW = sample("index")


@pytest.fixture
def ledger(tmp_path):
    return _demo(tmp_path / "desk", "identity")


def contexts(report):
    return {r["id"]: r["context"] for r in report["fills"]}


def test_native_fees_and_positions(ledger):
    report = _compare(ledger, RAW)
    assert report["complete"]
    assert len(report["fills"]) == 11
    assert report["visible_fees"] == dict(USD="0.417", XCO="0.00025", EUR="0.03")
    assert [(m["asset_class"], m["currency"], m["net"]) for m in report["markets"]] == [
        ("spot", "EUR", "0.77"),
        ("equity", "USD", "49.59"),
        ("spot", "USD", "1.6805"),
    ]
    positions = {p["fills"][0]: p for p in report["positions"]}
    assert len(positions) == 7
    assert positions["north-T1"]["net"] == "19.8"
    assert positions["north-T1"]["mark"] is None
    xco = positions["orbit-T1"]
    assert xco["units"] == "0.03975"
    assert xco["gross"] == "1.5"
    assert xco["fees"] == {"XCO": "0.00025", "USD": "-0.003"}
    assert xco["net"] == "1.4905"
    assert report["native"]["USD"]["net"] == "51.2705"
    assert report["combined"]["net"] == "52.1175"


def test_alias_identities_and_trade_cutoff(ledger):
    report = _compare(ledger, RAW)
    rows = contexts(report)
    assert rows["north-T1"]["events"] == ["E1", "A1"]
    assert rows["north-T2"]["events"] == rows["harbor-T3"]["events"] == ["E1", "A1", "A2"]
    assert rows["harbor-T4"]["events"] == ["E1"]
    assert rows["orbit-T5"]["events"] == ["S1"]
    assert rows["orbit-T5"]["quote"]["refs"] == ["Q11"]
    assert rows["orbit-T3"]["quote"]["refs"] == ["Q9"]
    assert rows["orbit-T4"]["quote"]["refs"] == ["Q10"]
    for row in report["fills"]:
        ctx = row["context"]
        for key in ctx["events"] + ctx["quote"]["refs"]:
            e = report["evidence"][key]
            assert max(e[k] for k in ("occurred_at", "published_at", "obtained_at")) <= row["executed_at"]
            assert RAW.splitlines()[e["ref"]["line"] - 1].decode() == e["ref"]["raw"]


@pytest.mark.parametrize(
    "clock", ["15:00:01,14:58:00,14:59:00", "14:59:00,15:00:01,15:00:02", "14:58:00,14:59:00,15:00:01"]
)
def test_no_hindsight_at_fill(ledger, clock):
    stamps = ",".join("2026-01-05T" + t + "Z" for t in clock.split(","))
    extra = f"X,announcement,equity/EQ-101,{stamps},later\n".encode()
    rows = contexts(_compare(ledger, RAW + extra))
    assert "X" not in rows["north-T1"]["events"]
    assert "X" in rows["north-T2"]["events"]


def test_cutoff_excludes_late_bytes_and_incomplete_ledger(tmp_path):
    ledger = _demo(tmp_path / "desk", "cutoff")
    r = _compare(ledger, RAW)
    assert not r["complete"] and r["combined"]["state"] == "ledger_gap"
    assert r["native"] == {} and not r["positions"]
    assert len(r["fills"]) == 5
    for artifact in [render(r), encode(r)]:
        assert b"TOKEN-18" not in artifact and b"2026-01-31T23:" not in artifact
        assert b"EUR/USD" not in artifact and b"Q9" not in artifact


def test_mapping_received_after_trade_not_used_for_context(tmp_path):
    files = samples("identity")
    files["north"]["assets"] = files["north"]["assets"].replace(
        b"2025-12-01T00:00:00Z", b"2026-01-05T15:00:01Z"
    )
    folder = tmp_path / "desk"
    venue_access.provision(folder, files, starts=START, expires=END)
    snapshot = venue_scope._snapshot(
        folder,
        (folder / "reader.key").read_bytes(),
        at=ACCESS,
        as_of=START,
        venues=list(files),
        account="demo",
        month="2026-01",
        action=venue_access.READ,
    )
    r = _compare(snapshot, RAW)
    rows = contexts(r)
    assert not r["complete"]
    assert rows["north-T1"] == dict(events=[], quote=dict(state="identity_gap", refs=[]))
    assert "A1" in rows["north-T2"]["events"]
    assert "Q1" not in r["evidence"]


@pytest.mark.parametrize("case,state", [("missing", "missing"), ("late", "missing"), ("stale", "stale")])
def test_fx_gap_retains_native_results(ledger, case, state):
    report = _compare(ledger, sample(case))
    assert report["native"] == _compare(ledger, RAW)["native"]
    assert report["combined"]["net"] is None
    assert report["combined"]["fx"]["state"] == state
    assert not report["complete"]
    if case == "late":
        assert encode(report) == encode(_compare(ledger, sample("missing")))
        assert b"23:50:" not in render(report)


@pytest.mark.parametrize("value", [b"", b"-1", b"0", b"NaN", b"2e3"])
def test_invalid_rate_does_not_become_zero_or_parity(ledger, value):
    data = _compare(ledger, RAW.replace(b",1.1", b"," + value))
    assert data["combined"]["net"] is None
    assert data["combined"]["fx"]["state"] == "invalid"
    assert data["native"]["EUR"]["net"] == "0.77"


def test_direct_only_conflicts_and_age_boundary(ledger):
    inverse = RAW.replace(b"EUR/USD", b"USD/EUR")
    assert _compare(ledger, inverse)["combined"]["net"] is None
    duplicate = RAW + RAW.splitlines(keepends=True)[-1].replace(b"F1,", b"F2,")
    assert _compare(ledger, duplicate)["combined"]["fx"] == dict(state="ambiguous", refs=["F1", "F2"])
    boundary = RAW.replace(b"2026-01-31T23:50:00Z", b"2026-01-31T00:00:00Z")
    assert _compare(ledger, boundary)["combined"]["net"] == "52.1175"
    expired = boundary.replace(b"2026-01-31T00:00:00Z", b"2026-01-30T23:59:59Z")
    assert _compare(ledger, expired)["combined"]["net"] is None


def test_unknown_mark_does_not_erase_other_markets(ledger):
    r = _compare(ledger, sample("gap"))
    assert "M4" not in r["evidence"]
    assert r["native"]["EUR"]["net"] is None
    assert r["native"]["USD"]["net"] == "51.2705"
    assert r["combined"]["net"] is None
    assert r["visible_fees"]["EUR"] == "0.03"


def test_visibility_before_latest_and_ties(ledger):
    quote = b"QX,quote,spot/TOKEN-91/EUR,2026-01-07T16:59:59Z,2026-01-07T17:00:00Z,2026-01-07T17:00:01Z,800\n"
    assert contexts(_compare(ledger, RAW + quote))["orbit-T4"]["quote"]["value"] == "34"
    conflict = quote.replace(b"16:59:59", b"16:59:00").replace(b"17:00:01", b"17:00:00")
    result = _compare(ledger, RAW + conflict)
    assert contexts(result)["orbit-T4"]["quote"]["state"] == "ambiguous"
    assert not result["complete"] and result["combined"]["net"] == "52.1175"


@pytest.mark.parametrize(
    "raw",
    [
        RAW + RAW.splitlines()[1],
        RAW.replace(b"13:03:00Z", b"13:00:00Z", 1),
        RAW.replace(b"14:58:01Z", b"14:58:01"),
        b"bad,header\n",
    ],
)
def test_invalid_events(ledger, raw):
    with pytest.raises(ValueError):
        _compare(ledger, raw)


def test_untrusted_headline(ledger):
    data = _compare(ledger, RAW.replace("公司公布新订单".encode(), b"<script>alert(1)</script>"))
    html = render(data)
    assert b"<script>" not in html and b"&lt;script&gt;" in html


def test_cli_reauthorizes_before_feed_and_output(tmp_path, monkeypatch):
    root = tmp_path / "desk"
    out = tmp_path / "output"
    feed = tmp_path / "feed.csv"
    feed.write_bytes(RAW)
    monkeypatch.setattr(venue_access, "_now", lambda: ACCESS)
    assert (
        venue_scope.main(
            [
                "init",
                str(root),
                "--sample",
                "identity",
                "--venues",
                "north",
                "harbor",
                "orbit",
                "--starts",
                START,
                "--expires",
                END,
            ]
        )
        == 0
    )
    args = [str(root), "--key", str(root / "reader.key"), "--feed", str(feed), "--as-of", START, "--output"]
    assert main(args + [str(root / "write")]) == 2
    assert not (root / "write").exists()
    assert main(args + [str(out)]) == 0
    assert json.loads((out / "result.json").read_bytes())["combined"]["net"] == "52.1175"
    assert main(args + [str(out)]) == 2
    assert main([CUTOFF if i == START else i for i in args] + [str(tmp_path / "early")]) == 1
    venue_access.revoke(root)
    feed.unlink()
    assert main(args + [str(tmp_path / "denied")]) == 3
    assert not (tmp_path / "denied").exists()


def test_all_local_links(tmp_path):
    out = tmp_path / "demo"
    trial(out)
    for case in CASES:
        html = (out / f"{case}.html").read_text(encoding="utf-8")
        ids = re.findall(r' id="([^"]+)"', html)
        assert len(ids) == len(set(ids))
        for link in re.findall(r'href="([^"]+)"', html):
            assert link[1:] in ids if link.startswith("#") else (out / link).is_file()


@pytest.mark.parametrize("stamp", [b"2026-01-31T23:50:00Z", b"2026-01-31T23:50:01Z", b"2026-01-31T23:50:02Z"])
def test_undated_fx_is_not_evidence(ledger, stamp):
    assert _compare(ledger, RAW.replace(stamp, b"")) == _compare(ledger, sample("missing"))


def test_incomplete_mappings_and_settlement_do_not_produce_totals(tmp_path):
    r = _compare(_demo(tmp_path / "desk", "gaps"), RAW)
    assert r["combined"]["state"] == "ledger_gap"
    assert not r["markets"] and not r["native"]
    assert not contexts(r)["orbit-T1"]["events"]
    assert "结算时间异常" in render(r).decode()
