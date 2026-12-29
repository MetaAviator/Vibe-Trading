"""Exercise the BTC checker independently of the case runner."""

from copy import deepcopy
import json

import pytest

from maintenance.journal.btc_reconcile import reconcile, sats
from maintenance.journal.examples.btc_trial import sample, tag
from maintenance.journal.strategy_card import digest, encode


@pytest.fixture
def fixture():
    fills = {}
    for i, quantity in enumerate(["0.25", "0.20", "0.01"], 1):
        key = f"T{i}"
        fills["orbit-" + key] = dict(
            asset={"key": "spot/TOKEN-91/USD"},
            settlement={"state": "settled"},
            executed_at=f"2026-01-0{i+4}T12:00:00Z",
            trade=dict(symbol="XCO/USD", side="buy" if i == 1 else "sell", quantity=quantity, execution_id=key),
        )
    return sample("index", fills, "2026-02-01T00:00:00Z")


def check(doc):
    raw = encode(doc)
    return reconcile(raw, digest(raw))


def test_fee_payer_change_and_balance(fixture):
    r = check(fixture)
    assert r["valid"] and r["verified_sat"] == 4996500
    assert r["account_fees_sat"] == 3500
    for node in r["nodes"].values():
        assert [i["calculated_fee_sat"] for i in node["rows"].values()] == [1000, 2000, 1500]
        assert [i["account_delta_sat"] for i in node["rows"].values()] == [25000000, -20002000, -1001500]
        assert node["opening_sat"] == 1000000
        assert node["projected_sat"] == node["observed_sat"] == 4996500


@pytest.mark.parametrize(
    "invalid", ["0.000000001", "-0.1", "1e-8", "1.0 ", "01.0", 0.1, True, "21000000.00000001"]
)
def test_exact_satoshis(invalid):
    assert sats("0.00000001") == 1
    with pytest.raises(ValueError):
        sats(invalid)


@pytest.mark.parametrize(
    "case", ["wallet", "method", "chain", "script", "network", "duplicate", "sequence", "negative"]
)
def test_reject_wrong_scope_or_structure(fixture, case):
    node = fixture["nodes"]["A"]
    if case == "wallet":
        node["scope"]["account"] = "other"
    if case == "method":
        node["methods"].append("write")
    if case == "chain":
        node["scope"]["chain"] = "main"
    if case == "script":
        node["script"] = "unknown"
    if case == "network":
        fixture["book"]["scope"]["asset"] = "XCO"
    if case == "duplicate":
        node["closing"]["unspents"] *= 2
    if case == "sequence":
        node["receipts"][0]["vout"][0]["n"] = True
    if case == "negative":
        node["receipts"][2]["fee"] = "-0.1"
    with pytest.raises(ValueError):
        check(fixture)


def test_cutoff_inclusive_and_late_evidence_hidden(fixture):
    fixture["as_of"] = "2026-01-07T16:30:00Z"
    assert check(fixture)["valid"]
    fixture["nodes"]["B"]["obtained_at"] = "2026-01-07T16:30:01Z"
    result = check(fixture)
    assert result["nodes"]["B"] == dict(issues=["late"], rows={})
    assert result["verified_sat"] is None


@pytest.mark.parametrize(
    "kind", ["depth", "chain", "outpoint", "double_spend", "scan", "balance", "fee_math", "fee_ledger", "transfer"]
)
def test_both_nodes_wrong_does_not_pass(fixture, kind):
    a = fixture["nodes"]["A"]
    tx = a["receipts"][2]
    if kind == "depth":
        tx["confirmations"] = 3
    if kind == "chain":
        a["headers"][2]["previousblockhash"] = tag("fork")
    if kind == "outpoint":
        tx["vin"][0]["vout"] = 0
    if kind == "double_spend":
        tx["vin"][0].update(txid=tag("T1"), vout=0)
    if kind == "scan":
        a["closing"]["success"] = False
    if kind == "balance":
        a["closing"]["unspents"][1]["txid"] = tag("substitute")
    if kind == "fee_math":
        tx["fee"] = "0.00001501"
    if kind == "fee_ledger":
        fixture["book"]["entries"][0]["network_fee_sat"] = 999
    if kind == "transfer":
        tx["vout"][0]["value"] = "0.01000001"
        tx["vout"][1]["value"] = "0.03996499"
    fixture["nodes"]["B"] = deepcopy(a)
    result = check(fixture)
    assert not result["valid"] and result["verified_sat"] is None and kind in result["issues"]


def test_pinned_and_canonical(fixture):
    original = encode(fixture)
    with pytest.raises(ValueError):
        reconcile(original, "0" * 64)
    for malformed in [json.dumps(fixture).encode(), b'{"schema":"other",' + original[1:]]:
        with pytest.raises(ValueError):
            reconcile(malformed, digest(malformed))
