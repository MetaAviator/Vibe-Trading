import json
from hashlib import sha256

import pytest

from maintenance.journal.replay_thesis_evidence import decision_summary, verify_review


def _encode(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()


@pytest.fixture
def receipt():
    decision = _encode({
        "schema_version": 1,
        "kind": "replay_thesis_decision",
        "case_id": "DEMO-A",
        "currency": "USD",
        "source": {"kind": "synthetic", "label": "Built-in synthetic OHLCV", "snapshot_id": None, "adjustment": None},
        "cutoff": "2025-03-12",
        "reference_close_cents": 4580,
        "decision": "pass",
        "reason": "原始判断\nTwo sessions.",
        "direction": "up",
        "sessions": 2,
        "invalidation_cents": 4500,
    })
    return {
        "schema_version": 1,
        "kind": "replay_thesis_review",
        "decision_json": decision.decode(),
        "observations": [
            {"date": "2025-03-13", "close_cents": 4500},
            {"date": "2025-03-14", "close_cents": 4730},
        ],
        "result": {"date": "2025-03-14", "direction_matched": True, "invalidated_on": "2025-03-13"},
    }, sha256(decision).hexdigest()


def test_computes_direction_and_invalidation_independently(receipt):
    review, digest = receipt
    assert decision_summary(review["decision_json"].encode())["decision_sha256"] == digest
    result = verify_review(_encode(review), expected_decision_sha256=digest)
    assert result["price_change_percent"] == "3.28"
    assert result["direction_matched"] is True
    assert result["invalidated_on"] == "2025-03-13"
    assert result["reason"] == "原始判断\nTwo sessions."


@pytest.mark.parametrize("edit", ["reason", "extra_bar", "cutoff", "reorder", "result", "integer_bool", "wrong_review_hash"])
def test_rejects_inconsistent_or_replaced_evidence(receipt, edit):
    review, digest = receipt
    kwargs = {"expected_decision_sha256": digest}
    if edit == "reason":
        review["decision_json"] = review["decision_json"].replace("原始", "替换")
    elif edit == "extra_bar":
        review["observations"].append({"date": "2025-03-17", "close_cents": 4900})
    elif edit == "cutoff":
        review["observations"][0]["date"] = "2025-03-12"
    elif edit == "reorder":
        review["observations"].reverse()
    elif edit == "result":
        review["result"]["invalidated_on"] = None
    elif edit == "integer_bool":
        review["result"]["direction_matched"] = 1
    else:
        kwargs["expected_review_sha256"] = "0" * 64
    with pytest.raises(ValueError):
        verify_review(_encode(review), **kwargs)


def test_decision_rejects_embedded_future_rows_even_with_a_new_hash(receipt):
    review, _ = receipt
    decision = json.loads(review["decision_json"])
    decision["observations"] = review["observations"]
    with pytest.raises(ValueError, match="decision fields"):
        decision_summary(_encode(decision))
