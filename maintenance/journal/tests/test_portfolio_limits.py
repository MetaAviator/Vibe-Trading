"""Independent expectations for the fixed portfolio and its as-of evidence gates."""

from fractions import Fraction
from hashlib import sha256
import json

import pytest

from maintenance.journal.examples.portfolio_trial import AS_OF, CASES, snapshot, trial
from maintenance.journal.portfolio_limits import evaluate, main


def run(doc):
    return evaluate(json.dumps(doc).encode(), as_of=AS_OF)


def rows(data):
    return {(r["kind"], r["subject"]): r for r in data["checks"]}


def test_normal_totals_exact_ratios_and_sources():
    doc = snapshot("index")
    data = run(doc)
    assert data["passed"] and data["nav_cents"] == 1000000 and data["cash_cents"] == 300000
    assert data["cash_weight_pct"] == "30"
    by_key = rows(data)
    assert {k: int(v["observed"]) for k, v in by_key.items()} == {
        ("budget", "Alpha@2"): 400000,
        ("budget", "Beta@1"): 300000,
        ("weight", "Alpha@2"): 40,
        ("weight", "Beta@1"): 30,
        ("concentration", "AAA"): 30,
        ("concentration", "BBB"): 20,
        ("concentration", "CCC"): 20,
        ("invested", "core"): 70,
        ("planned", "core"): 80,
    }
    assert by_key["budget", "Alpha@2"]["headroom"] == "50000"
    assert set(by_key["weight", "Alpha@2"]["refs"]) == {
        "inventory",
        "allocation",
        "cash",
        "AAA",
        "BBB",
        "CCC",
    }
    for r in by_key.values():
        rule = data["policy"]
        for k in r["rule"].split("/"):
            rule = rule[k]
        assert rule == r["limit"]
        assert all(data["sources"][key]["state"] == "ok" for key in r["refs"])
    data["policy"]["budget_cents"]["Alpha@2"] = 0
    assert run(doc)["passed"]


def test_joint_position_alone_breaks_symbol_cap():
    data = run(snapshot("shared"))
    assert not data["passed"] and data["breaches"] == 1 and data["unknown"] == 0
    row = rows(data)["concentration", "AAA"]
    assert row["observed"] == "40" and row["headroom"] == "-5"
    assert row["state"] == "breach"


def test_breaches_do_not_short_circuit():
    data = run(snapshot("breach"))
    assert {k: r["headroom"] for k, r in rows(data).items() if r["state"] == "breach"} == {
        ("budget", "Alpha@2"): "-150000",
        ("weight", "Alpha@2"): "-15",
        ("concentration", "AAA"): "-15",
        ("invested", "core"): "-10",
    }


@pytest.mark.parametrize(
    "case,state,breaches", [("missing", "missing", 0), ("mixed", "missing", 1), ("stale", "stale", 0)]
)
def test_partial_data_never_reweights(case, state, breaches):
    data = run(snapshot(case))
    assert not data["passed"] and data["breaches"] == breaches and data["unknown"] == 8
    assert data["cash_weight_pct"] is None
    assert data["nav_cents"] is None and data["sources"]["CCC"]["state"] == state
    for key, r in rows(data).items():
        if key == ("budget", "Alpha@2"):
            assert r["state"] == ("breach" if breaches else "pass")
            assert "CCC" not in r["refs"]
        else:
            assert r["gaps"] == ["CCC"] and r["observed"] is r["headroom"] is None


@pytest.mark.parametrize(
    "field,unknown", [("cash", 7), ("inventory", 9), ("allocation", 4), ("AAA", 9), ("BBB", 8)]
)
def test_missing_record_invalidates_only_dependents(field, unknown):
    doc = snapshot("index")
    del doc["sources"][field]
    data = run(doc)
    assert not data["passed"] and data["unknown"] == unknown
    assert all(field in r["gaps"] for r in data["checks"] if r["state"] == "unknown")


def test_observation_age_boundary_and_future_availability():
    doc = snapshot("index")
    quote = doc["sources"]["AAA"]
    quote.update(observed_at="2026-01-30T14:55:00Z", available_at=AS_OF)
    assert run(doc)["passed"]
    quote.update(available_at="2026-01-30T15:00:01Z", value=123456789)
    data = run(doc)
    assert data["unknown"] == 9 and "123456789" not in json.dumps(data)
    assert data["sources"]["AAA"] == {"state": "not_available"}


@pytest.mark.parametrize("field", ["cash", "inventory", "allocation"])
def test_fresh_arrival_does_not_refresh_stale_balances(field):
    doc = snapshot("index")
    doc["sources"][field]["observed_at"] = "2026-01-30T14:54:59Z"
    data = run(doc)
    assert not data["passed"] and data["sources"][field]["state"] == "stale"


def test_inventory_still_protects_against_omitted_allocation():
    doc = snapshot("shared")
    doc["sources"]["allocation"]["value"]["Alpha@2"]["AAA"] -= 1
    data = run(doc)
    assert data["unknown"] == 4 and data["breaches"] == 1
    assert data["sources"]["allocation"]["state"] == "unbalanced"
    assert rows(data)["concentration", "AAA"]["state"] == "breach"


@pytest.mark.parametrize("field", ["cash", "allocation"])
def test_unaligned_observations_cannot_be_merged(field):
    doc = snapshot("index")
    doc["sources"][field]["observed_at"] = "2026-01-30T14:58:59Z"
    data = run(doc)
    assert not data["passed"] and data["sources"][field]["state"] == "time_mismatch"


def test_cash_only_needs_no_quotes_zero_nav_is_not_a_zero_weight():
    doc = snapshot("index")
    src = doc["sources"]
    for s in ("AAA", "BBB", "CCC"):
        del src[s]
        src["inventory"]["value"][s] = 0
        for shares in src["allocation"]["value"].values():
            shares[s] = 0
    src["cash"]["value"] = 800000
    assert run(doc)["passed"]
    src["cash"]["value"] -= 1
    row = rows(run(doc))["planned", "core"]
    assert row["state"] == "breach" and Fraction(row["observed"]) == Fraction(80000000, 799999)
    src["cash"]["value"] = 0
    data = run(doc)
    assert not data["passed"] and data["unknown"] == 7
    assert rows(data)["planned", "core"]["gaps"] == ["zero_nav"]


def test_exact_limit_and_one_cent_over_at_same_display_precision():
    doc = snapshot("index")
    src = doc["sources"]
    src["inventory"]["value"]["AAA"] += 5
    src["allocation"]["value"]["Alpha@2"]["AAA"] += 5
    src["cash"]["value"] -= 50000
    assert run(doc)["passed"]
    src["cash"]["value"] -= 1
    data = run(doc)
    assert data["breaches"] == 2
    assert rows(data)["weight", "Alpha@2"]["state"] == "breach"
    assert rows(data)["concentration", "AAA"]["state"] == "breach"


@pytest.mark.parametrize(
    "key,bad",
    [
        ("mode", "live"),
        ("policy", "paper-v2"),
        ("currency", "EUR"),
        ("portfolio_id", "other"),
        ("account_id", "other"),
        ("passed", True),
    ],
)
def test_scope_and_rule_overrides_rejected(key, bad):
    with pytest.raises(ValueError):
        run({**snapshot("index"), key: bad})


@pytest.mark.parametrize("value", [True, -1, 0, 0.01, "100", None, 10**13])
def test_invalid_mark(value):
    doc = snapshot("index")
    doc["sources"]["AAA"]["value"] = value
    with pytest.raises(ValueError):
        run(doc)


@pytest.mark.parametrize("stamp", ["2026-01-30", "2026-01-30T15:00:00", "2026-01-30T15:00:00+01:00"])
def test_bad_cutoff(stamp):
    with pytest.raises(ValueError):
        evaluate(json.dumps(snapshot("index")).encode(), as_of=stamp)


def test_duplicate_or_partial_or_negative_positions_are_not_a_complete_book():
    raw = json.dumps(snapshot("index")).replace('"AAA": 30', '"AAA": 0,"AAA": 30')
    with pytest.raises(ValueError):
        evaluate(raw.encode(), as_of=AS_OF)
    doc = snapshot("index")
    doc["sources"]["inventory"]["value"]["AAA"] = -1
    with pytest.raises(ValueError):
        run(doc)
    del doc["sources"]["inventory"]["value"]["AAA"]
    with pytest.raises(ValueError):
        run(doc)


def test_trial_roundtrip_cli_and_immutable_outputs(tmp_path):
    root = tmp_path / "trial"
    trial(root)
    for key in CASES:
        src = root / f"{key}.input.json"
        out = tmp_path / f"{key}.result"
        args = [str(src), "--as-of", AS_OF, "--output", str(out)]
        assert main(args) == (0 if key == "index" else 1)
        assert main(args) == 2
        assert out.read_bytes() == (root / f"{key}.json").read_bytes()
        result = json.loads(out.read_bytes())
        assert result["input_sha256"] == sha256(src.read_bytes()).hexdigest()
        html = (root / f"{key}.html").read_text(encoding="utf-8")
        assert result["input_sha256"] in html and result["policy_sha256"] in html
        assert "default-src 'none'" in html and "<script" not in html
    with pytest.raises(FileExistsError):
        trial(root)
