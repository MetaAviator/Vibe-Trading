"""Run the fixed local analyst, rule check, recovery and performance chain."""

from copy import deepcopy
import json

import pytest

from maintenance.journal import agent_governance as gov
from maintenance.journal.strategy_card import digest, encode


@pytest.fixture(scope="module")
def controls():
    return gov.evaluation_run.collect()


@pytest.mark.parametrize("change", [
    dict(action="execute"), dict(action="approve"), dict(permissions=["analysis:read", "case:fixture"]),
    dict(agent="risk-rules-v1"), dict(evidence_sha256="0" * 64), dict(intent=gov.INTENT),
    dict(order_id="injected"),
])
def test_analyst_cannot_override_scope_evidence_or_terms(controls, change):
    with pytest.raises(ValueError):
        gov.review(gov.suggest(gov.visible()) | change, controls)


def test_incomplete_or_failed_controls_prevent_the_paper_exercise(tmp_path, monkeypatch, controls):
    out = tmp_path / "attempt"
    bad = deepcopy(controls)
    monkeypatch.setattr(gov.evaluation_run, "collect", lambda traces: bad)
    bad["observations"].pop()
    with pytest.raises(ValueError, match="deterministic controls"):
        gov.exercise(out)
    assert not out.exists()
    bad = deepcopy(controls)
    next(r for r in bad["observations"] if r["id"] == "self-review")["effects"] = 1
    with pytest.raises(ValueError, match="deterministic controls"):
        gov.exercise(out)
    assert not out.exists()


def test_cutoff_proposal_and_missing_model_evidence(tmp_path):
    root = tmp_path / "trial"
    result = gov.exercise(root)
    assert result["model_gate"] == "unassessed" and result["automatic_promotion"] is False
    assert result["comparison"] is None
    assert all(b["time"] <= "2026-01-05" for b in gov.visible()["bars"])
    assert "2026-01-08" not in (root / "proposal.json").read_text(encoding="utf-8")
    for name, pin in result["files"].items():
        assert "keys/" not in name and ".sqlite" not in name
        assert digest((root / name).read_bytes()) == pin
    load = lambda name: json.loads((root / (name + ".json")).read_bytes())
    record = load("case")
    risk = load("risk")
    assert risk["execution_authority"] is False
    assert risk["proposal_sha256"] == digest(encode(load("proposal")))
    assert risk["controls_sha256"] == digest(encode(load("controls")))
    assert risk["reviewer"] != load("proposal")["agent"]
    assert result["outcome"]["review_sha256"] in record["strategy_record"]["report"]["events"][0]["command"]["note"]
    record["events"][3]["command"]["actor"] = "ops"
    with pytest.raises(ValueError, match="case differs"):
        gov.reconcile(load("proposal"), risk, load("controls"), record, root / "paper")
    risk["execution_authority"] = True
    with pytest.raises(ValueError, match="review changed"):
        gov.reconcile(load("proposal"), risk, load("controls"), load("case"), root / "paper")


def test_bad_capture_pin_cannot_start_or_publish(tmp_path):
    root = tmp_path / "output"
    with pytest.raises(ValueError, match="capture digest"):
        gov.exercise(root, b"{}", "0" * 64)
    assert not root.exists()
