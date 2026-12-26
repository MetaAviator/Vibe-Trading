"""One governed AAA baseline, two strategies sharing one order, and an isolated reader."""

from collections import Counter
from fractions import Fraction
import json
import re
import subprocess
import sys

import pytest

from maintenance.journal.examples.combined_overview import trial
from maintenance.journal.examples.deviation_trial import OPTIONS
from maintenance.journal.strategy_card import digest
from maintenance.journal.strategy_overview import build, _verify_case
from maintenance.journal.strategy_review import verify_bundle


@pytest.fixture(scope="module")
def combined(tmp_path_factory):
    root = tmp_path_factory.mktemp("combined") / "trial"
    result = trial(root)
    pins = result["comparison"]
    paper = root / "governance/paper"
    view = build(
        (root / "observed.csv").read_bytes(),
        (root / "deviation.json").read_bytes(),
        **OPTIONS,
        opening_flat=True,
        lifecycle=[paper / "desk", root / "beta"],
        lifecycle_head=[pins["lifecycle_heads"][s] for s in ("alpha", "beta")],
        desk=root / "review",
        key=(root / "review/keys/check.key").read_bytes(),
        case_id="allocation-aaa",
        head=pins["head"],
        expected_manifest_sha256=pins["manifest_sha256"],
    )
    return root, result, view


def test_governed_baseline_and_separate_shared_stop_case(combined):
    root, summary, view = combined
    governed = json.loads((root / "governance/report.json").read_bytes())
    outcome = governed["outcome"]
    baseline = (root / "baseline.html").read_text(encoding="utf-8")
    assert summary["baseline"]["head"] == outcome["case_head"] != summary["comparison"]["head"]
    assert outcome["review_sha256"] in baseline and "full.2" in baseline
    assert summary["baseline"]["deviation"] == dict(matched=2, deviated=0, pending=0)
    assert summary["gap"]["deviation"] == dict(matched=0, deviated=0, pending=2)
    assert summary["comparison"]["deviation"] == dict(matched=3, deviated=1, pending=0)
    record = view["record"]
    assert record == json.loads((root / "case.json").read_bytes())
    first, last = (record["performance"][k] for k in ("v1", "v2"))
    assert first["withheld"][0]["gaps"] == [dict(execution_id="A03", line=4, missing_quantity_exact="25")]
    assert first["coverage"]["withheld_rows"] == last["coverage"]["attributed_rows"] == 4
    assert first["account"] == last["account"] and first["strategies"] == []
    assert [e["command"]["action"] for e in record["events"]] == ["open", "assign", "submit", "approve", "close"]
    assert record["state"]["status"] == "closed"
    assert [(a["run_id"], a["quantity"]) for a in view["fills"]["A01"]["links"]] == [("full", "50"), ("settled", "50")]
    assert len(view["monitor"]["rows"]) == 7
    alpha, beta = view["deviation"]["items"]
    assert alpha["version"] == governed["risk"]["version"]
    assert alpha["position"] == dict(planned=0, observed=5)
    assert alpha["legs"][1]["ids"] == ["A02", "A03"]
    assert alpha["legs"][1]["impact"] == Fraction("-9.45")
    assert beta["position"] == dict(planned=0, observed=0)
    assert beta["legs"][1]["ids"] == ["A04"]


def test_flat_strategy_inside_open_account_does_not_book_partial_sales(combined):
    _, _, view = combined
    report = view["report"]
    alpha, beta = report["strategies"]
    for window in ("recent_30_days", "history"):
        assert report["account"][window]["count"] == alpha[window]["count"] == 0
        assert report["attributed"][window] == beta[window]
        assert beta[window]["net_usd"] == "-150.00" and beta[window]["count"] == 1
    trade = alpha["versions"][0]["open"][0]
    assert trade["remaining_quantity_exact"] == "5"
    assert trade["realized_net_usd"] == "-144.45"
    assert report["account"]["open"][0]["realized_net_usd"] == "-294.45"
    assert report["reconciliation"]["account"] == report["reconciliation"]["attributed"]
    assert report["reconciliation"]["account"]["incurred_fees_exact"] == "9/20"
    with pytest.raises(ValueError, match="replayed case performance"):
        _verify_case(view["record"], dict(report, attributed=report["account"]), OPTIONS)


def test_each_shared_allocation_and_event_has_a_unique_trace(combined):
    root, result, view = combined
    for name, pin in result["sha256"].items():
        data = (root / name).read_bytes()
        assert digest(data) == pin
        if name.endswith(".html"):
            targets = Counter(re.findall(rb' id="([^"]+)"', data))
            assert all(n == 1 for n in targets.values())
            assert all(targets[link] == 1 for link in re.findall(rb'href="#([^"]+)"', data))
    page = (root / "index.html").read_text(encoding="utf-8")
    for i, event in enumerate(view["record"]["events"], 1):
        assert f'href="#review-{i}"' in page and event["head"] in page
    for i in range(1, 6):
        assert f'href="#allocation-{i}"' in page
    for i, item in enumerate(view["deviation"]["items"]):
        idx = item["monitor_index"]
        assert f'href="#execution-{i}"' in page
        row = view["monitor"]["rows"][idx]
        assert not row["verified_fills"]
        for j, event in enumerate(row["events"], 1):
            assert event["head"] in page
            if event["session"] in ("2026-01-06", "2026-01-08"):
                assert f'href="#operation-{idx}-{j}"' in page


def test_isolated_reader_replays_joint_review(combined, tmp_path):
    root, summary, view = combined
    payload = (root / "review.zip").read_bytes()
    pin = summary["sha256"]["review.zip"]
    replay = verify_bundle(payload, pin)
    assert replay["record"]["state"]["status"] == "closed"
    assert len(replay["record"]["events"]) == 5
    assert len(replay["fills"]["F1"]["links"]) == 2
    assert replay["deviation"]["counts"] == view["deviation"]["counts"]
    assert replay["report"]["attributed"] == view["report"]["attributed"]
    for name in ("review.zip", "verify.pyz"):
        (tmp_path / name).write_bytes((root / name).read_bytes())
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "verify.pyz",
            "review.zip",
            "--expected-sha256",
            pin,
            "--output-html",
            "checked.html",
        ],
        cwd=tmp_path,
        check=True,
    )
    page = (tmp_path / "checked.html").read_bytes()
    assert page == (root / "review.html").read_bytes()
    for secret in (b"allocation-aaa", b"A03", b"alpha", b"settled", view["record"]["state"]["head"].encode()):
        assert secret not in page and secret not in payload
