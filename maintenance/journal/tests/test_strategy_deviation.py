"""End-to-end comparisons use checked rules and independent, attributed executions."""

from fractions import Fraction
import json
import re

import pytest

from maintenance.journal.examples.deviation_trial import OBSERVED, OPTIONS, trial
from maintenance.journal.overview_receipt import render
from maintenance.journal.strategy_card import digest, encode
from maintenance.journal.strategy_history import read
from maintenance.journal.strategy_overview import build


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    path = tmp_path_factory.mktemp("comparison") / "aaa"
    stats = trial(path)
    assert stats["baseline"]["deviation"] == dict(matched=2, deviated=0, pending=0)
    assert stats["gap"]["deviation"] == dict(matched=0, deviated=0, pending=1)
    assert stats["comparison"]["deviation"] == dict(matched=1, deviated=1, pending=0)
    return path


def compare(path, raw=OBSERVED, doc=None, **options):
    if doc is None:
        doc = json.loads((path / "deviation.json").read_bytes())
    doc["source_sha256"] = digest(raw)
    return build(
        raw,
        encode(doc),
        opening_flat=True,
        **{**OPTIONS, "lifecycle": [path / "desk", path / "beta"], **options},
    )


def first(view):
    return view["deviation"]["items"][0]


def test_pinned_gap_down_is_not_slippage(demo):
    view = compare(
        demo,
        (demo / "full/fills.csv").read_bytes(),
        json.loads((demo / "full/allocations.json").read_bytes()),
    )
    entry, exit = first(view)["legs"]
    assert entry["status"] == exit["status"] == "matched"
    assert "成交与回放原行相同" in render(view).decode()
    assert exit["plan"]["price_cents"] == 9700
    assert exit["impact"] == 0 and first(view)["position"] == dict(planned=0, observed=0)
    assert len(view["deviation"]["items"]) == 1 and len(view["monitor"]["rows"]) == 6


def test_split_fills_link_review_without_excusing_deviation(demo):
    review = demo / "review"
    key = (review / "keys/check.key").read_bytes()
    view = compare(demo, desk=review, case_id="allocation-aaa", key=key)
    assert view["record"]["state"]["status"] == "closed"
    assert view["report"] == compare(demo, lifecycle=[])["report"]
    item = first(view)
    assert item["position"] == dict(planned=0, observed=5)
    entry, exit = item["legs"]
    assert entry["status"] == "matched" and exit["status"] == "deviated"
    assert exit["ids"] == ["A02", "A03"] and exit["changes"] == ["股数", "成交价", "费用"]
    assert exit["price_delta"] == Fraction("-0.20") and exit["quantity_delta"] == -5
    assert exit["actual"]["fee"] == Fraction("0.45") and exit["impact"] == Fraction("-9.45")
    assert not view["monitor"]["rows"][item["monitor_index"]]["verified_fills"]
    page = render(view).decode()
    assert page.encode() == (demo / "deviation.html").read_bytes()
    assert "分配复核 ↗" in page and "-9.45" in page and "导入成交 <b>5 股" in page
    assert key not in page.encode() and str(demo) not in page
    for link in re.findall(r'href="#([^"]+)"', page):
        assert f'id="{link}"' in page
    assert "分配复核 ↗" not in render(compare(demo)).decode()


def test_unallocated_cycle_suppressed_until_supplement(demo):
    view = compare(demo, doc=json.loads((demo / "gap.json").read_bytes()))
    assert first(view)["gap"] and first(view)["legs"] == []
    page = render(view).decode()
    assert "整轮暂缓核对" in page and 'href="#supplement"' in page and "-9.45" not in page


@pytest.mark.parametrize("field", ["decision_id", "strategy_id", "run_id", "version", "symbol"])
def test_incompatible_identity_never_scores(demo, field):
    doc = json.loads((demo / "deviation.json").read_bytes())
    raw = OBSERVED
    if field == "symbol":
        raw = raw.replace(b",AAA,", b",BBB,")
    if field in ("strategy_id", "run_id", "version"):
        doc["runs"][0][field] = "other"
    if field == "decision_id":
        doc["allocations"][1][field] = "wrong"
    if field == "run_id":
        for a in doc["allocations"]:
            a[field] = "other"
    data = compare(demo, raw, doc)["deviation"]
    assert data["counts"] == dict(matched=0, deviated=0, pending=1)
    assert not data["items"][0]["legs"]


def test_cutoff_excludes_later_actions_and_rows(demo):
    early = compare(demo, as_of="2026-01-07 23:59:59")
    assert len(first(early)["legs"]) == 1
    assert first(early)["position"] == dict(planned=50, observed=50)
    assert b"A03," not in render(early)
    partial = compare(demo, as_of="2026-01-08 14:30:00")
    stop = first(partial)["legs"][1]
    assert stop["ids"] == ["A02"] and stop["impact"] == Fraction("-0.20")
    assert b"A03," not in render(partial)
    assert not compare(demo, as_of="2026-01-05 23:59:59")["deviation"]["items"]


def test_absent_exit_is_not_proof_of_nonexecution(demo):
    view = compare(demo, as_of="2026-01-08 14:29:59")
    stop = first(view)["legs"][1]
    assert stop["status"] == "pending" and stop["impact"] is None
    assert first(view)["position"] is None


@pytest.mark.parametrize(
    "target,fee,impact", [(99, "0.10", "49.90"), (101, "0", "-50"), (100, "-0.01", "0.01")]
)
def test_date_price_and_rebate_direction(demo, target, fee, impact):
    raw = OBSERVED.replace(b"01-06", b"01-07").replace(
        b"100.00,5000.00,0,", f"{target},{target*50},{fee},".encode()
    )
    buy = first(compare(demo, raw))["legs"][0]
    assert "交易日" in buy["changes"] and buy["impact"] == Fraction(impact)


def test_offsetting_prices_do_not_hide_deviation(demo):
    raw = OBSERVED.replace(b"97.00,1940.00,0.20", b"97.25,1945.00,0").replace(
        b"96.64,2416.00,0.25", b"96.80,2420.00,0"
    )
    stop = first(compare(demo, raw))["legs"][1]
    assert stop["price_delta"] == 0 and "成交价" in stop["changes"]


def test_shared_fee_and_quantity_are_not_account_totals(demo):
    doc = json.loads((demo / "deviation.json").read_bytes())
    doc["runs"].append(dict(strategy_id="another", version="v1", run_id="other"))
    original = doc["allocations"][0]
    original["quantity"] = "50"
    doc["allocations"].append(dict(original, quantity="25", run_id="other"))
    raw = OBSERVED.replace(b"50,100.00,5000.00,0", b"75,100.00,7500.00,0.01")
    data = compare(demo, raw, doc)["deviation"]
    buy = data["items"][0]["legs"][0]
    assert buy["actual"]["fee"] == Fraction(1, 150) and buy["quantity_delta"] == 0
    assert data["items"][1]["reason"] and data["counts"]["pending"] == 1


def test_early_exit_vs_unchecked_session(demo):
    doc = json.loads((demo / "deviation.json").read_bytes())
    run = read(demo / "beta").runs["daily"]
    doc["runs"][0].update(strategy_id="beta", version=run.spec.version, run_id="daily")
    for a in doc["allocations"]:
        a.update(run_id="daily", decision_id=digest(encode(run.spec.decision)))
    assert "超出" in first(compare(demo, OBSERVED, doc))["reason"]
    earlier = first(compare(demo, OBSERVED.replace(b"01-08", b"01-07"), doc))
    assert earlier["legs"][1]["changes"] == ["规则外成交"]
    assert earlier["legs"][1]["impact"] is None


def test_review_cannot_be_transferred_to_other_executions(demo):
    desk = demo / "review"
    with pytest.raises(ValueError, match="case must match"):
        compare(
            demo,
            OBSERVED.replace(b"0.25,USD", b"0.24,USD"),
            desk=desk,
            case_id="allocation-aaa",
            key=(desk / "keys/check.key").read_bytes(),
        )
