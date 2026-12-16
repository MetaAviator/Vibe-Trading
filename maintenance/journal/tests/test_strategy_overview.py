"""Cutoff, evidence linkage and supplementation regressions for the overview."""

from hashlib import sha256
import json
from pathlib import Path
import re

import pytest

from maintenance.journal.examples.overview_trial import OPTIONS, trial
from maintenance.journal.overview_receipt import render
from maintenance.journal.strategy_overview import build

SAMPLES = Path(__file__).resolve().parents[1] / "examples"
CSV = (SAMPLES / "strategy_fills.csv").read_bytes()
FULL = (SAMPLES / "strategy_allocations.json").read_bytes()


def gap():
    doc = json.loads(FULL)
    doc["allocations"].pop()
    return json.dumps(doc, indent=2).encode()


def overview(manifest=FULL, **options):
    return build(CSV, manifest, opening_flat=True, **{**OPTIONS, **options})


def test_two_windows_and_cross_version_evidence():
    data = overview()
    report = data["report"]
    assert report["account"]["recent_30_days"]["flat"] == 1
    expected = [(2, "50.00", "1.0000", "0.00"), (4, "75.00", "0.4283", "0.15")]
    for name, metrics in zip(("recent_30_days", "history"), expected, strict=True):
        row = report["attributed"][name]
        assert tuple(row[k] for k in ("count", "win_rate_pct", "payoff_ratio", "fees_usd")) == metrics
    assert data["rounds"][0]["account"]["symbol"] == "AAA"
    assert [p["trade"]["realized_net_usd"] for p in data["rounds"][0]["portions"]] == ["10.00", "-10.00"]
    assert data["fills"]["F05"]["raw"] == CSV.decode().splitlines()[5]
    links = data["fills"]["F05"]["links"]
    assert [(link["strategy_id"], link["version"], link["order_id"]) for link in links] == [
        ("Alpha", "2", "O05"),
        ("Beta", "1", "O05"),
    ]
    assert report["strategies"][0]["history"]["payoff_ratio"] is None
    assert report["strategies"][0]["versions"][0]["recent_30_days"]["win_rate_pct"] is None


@pytest.mark.parametrize(
    "at,rows,closed",
    [("2025-12-22 00:00:00", 0, 0), ("2026-01-05 09:59:59", 4, 2), ("2026-01-05 10:00:00", 5, 4)],
)
def test_no_future_execution_or_unearned_sample(at, rows, closed):
    data = overview(as_of=at)
    assert len(data["fills"]) == rows
    # The two December BBB trades still fall inside the January 5 rolling window.
    assert data["report"]["attributed"]["recent_30_days"]["count"] == closed
    if rows < 5:
        assert b"F05" not in render(data)
    if rows == 4:
        assert data["rounds"][0]["account"]["remaining_quantity_exact"] == "2"


def test_missing_excludes_whole_aaa_cycle():
    data = overview(gap())
    assert data["report"]["coverage"]["withheld_rows"] == 3
    assert data["rounds"][0]["pending"] and not data["rounds"][0]["portions"]
    assert data["report"]["attributed"]["history"]["count"] == 2
    assert data["report"]["account"]["history"]["count"] == 2
    assert data["gaps"]["F05"] == {"missing": "1", "increments": {"A2": "2"}}
    assert 'href="#supplement"' in render(data).decode()


def test_fractional_top_up_without_embedding_later_rows():
    doc = json.loads(FULL)
    doc["allocations"][0]["quantity"] = "0.999999999999999999999"
    data = overview(json.dumps(doc).encode(), as_of="2026-01-05 09:59:59")
    assert data["gaps"]["F01"]["missing"] == "0.000000000000000000001"
    assert data["gaps"]["F01"]["increments"]["A1"] == "1"
    assert data["editable"] is None
    assert b"F05" not in render(data)


def test_escaped_original_and_inline_manifest():
    bad = "Z</script><script>alert(1)</script>"
    source = CSV.replace(b"F05", bad.encode())
    doc = json.loads(gap().replace(b"F05", bad.encode()))
    doc["source_sha256"] = sha256(source).hexdigest()
    page = render(build(source, json.dumps(doc).encode(), opening_flat=True, **OPTIONS)).decode()
    assert bad not in page and "&lt;script&gt;" in page
    assert "default-src 'none'" in page


@pytest.fixture(scope="module")
def reviewed(tmp_path_factory):
    root = tmp_path_factory.mktemp("demo") / "trial"
    trial(root)
    desk = root / "desk"
    return dict(desk=desk, key=(desk / "keys/check.key").read_bytes(), case_id="allocation-01")


def test_review_is_bound_to_affected_round_and_key_never_exported(reviewed):
    data = overview(**reviewed)
    assert data["affected"] == {"F03", "F04", "F05"}
    assert data["record"]["state"]["status"] == "closed"
    assert len(data["record"]["events"]) == 5
    page = render(data)
    assert reviewed["key"] not in page
    assert str(reviewed["desk"]).encode() not in page
    assert page.count("查看复核记录".encode()) == 3
    assert page.count("关联复核".encode()) == 2
    for href in re.findall(rb'href="#([^"]+)"', page):
        assert b'id="' + href + b'"' in page


@pytest.mark.parametrize(
    "options",
    [
        {"as_of": "2026-01-31 15:00:01"},
        {"time_zone": "Asia/Taipei"},
        {"head": "0" * 64},
        {"key": b"unknown"},
        {"key": None},
        {"manifest": gap()},
        {"manifest": FULL + b" "},
    ],
)
def test_reject_stale_unrelated_or_unauthorized_review(reviewed, options):
    with pytest.raises(ValueError):
        overview(**{**reviewed, **options})
