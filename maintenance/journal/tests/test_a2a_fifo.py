"""Exercise service logic offline. The optional SDK trial covers HTTP separately."""

from base64 import b64decode
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from maintenance.journal.a2a_fifo import MAX_BYTES, RpcError, Verifier, canonical, card

with ZipFile(Path(__file__).resolve().parents[1] / "review-starter.zip") as archive:
    RAW = archive.read("review.zip")
    DIGEST = archive.read("review-sha256.txt").decode().strip()


def request(key="1", ref="review", digest=DIGEST, **fields):
    return {
        "message": dict(
            messageId=key,
            role="ROLE_USER",
            parts=[dict(data=dict(evidenceId=ref, expectedSha256=digest))],
            **fields,
        )
    }


@pytest.fixture
def agent(tmp_path):
    return Verifier(tmp_path / "review.zip", "reader")


def test_public_card():
    info = card("http://127.0.0.1:1234/a2a")
    assert info["skills"][0]["id"] == "verify-fifo"
    assert info["securityRequirements"] == [{"schemes": {"local": {"list": []}}}]
    assert DIGEST not in json.dumps(info)


def test_flow(agent, capsys):
    missing = agent.dispatch("SendMessage", request())["task"]
    tid = missing["id"]
    assert missing["status"]["state"] == "TASK_STATE_INPUT_REQUIRED"
    agent.path.write_bytes(RAW)
    assert (
        agent.dispatch("SendMessage", request())["task"]["status"]["state"]
        == "TASK_STATE_INPUT_REQUIRED"
    )
    fields = dict(taskId=tid, contextId=missing["contextId"])
    with pytest.raises(RpcError):
        agent.send(request("next", digest="0" * 64, **fields))
    with pytest.raises(RpcError):
        agent.send(request("next", taskId=tid, contextId="unrelated"))
    done = agent.dispatch("SendMessage", request("next", **fields))["task"]
    assert done["id"] == tid
    assert done["status"]["state"] == "TASK_STATE_COMPLETED"
    (artifact,) = done["artifacts"]
    result = artifact["parts"][0]["data"]
    assert result["receipt"]["fifo_match_count"] == 3
    assert result["receipt"]["cash_check"]["fees"] == "0.39"
    assert result["receipt"]["recomputed_fifo_pnl"] == "1.61"
    assert sha256(canonical(result)).hexdigest() == artifact["metadata"]["resultSha256"]
    assert (
        sha256(b64decode(artifact["parts"][1]["raw"])).hexdigest()
        == result["htmlSha256"]
    )
    assert agent.path.read_bytes() == RAW
    agent.path.write_bytes(RAW + b"x")
    assert (
        agent.send(request())
        == agent.send(request("next", **fields))
        == agent.dispatch("GetTask", {"id": tid})
        == done
    )
    with pytest.raises(RpcError):
        agent.send(request("other", **fields))
    changed = agent.send(request("fresh"))
    assert changed["status"]["state"] == "TASK_STATE_COMPLETED"
    (part,) = changed["artifacts"][0]["parts"]
    assert part["data"]["reason"] == "bundle_digest_mismatch"
    assert "receipt" not in part["data"]
    log = [json.loads(line) for line in capsys.readouterr().err.splitlines()]
    assert sum(row["event"] == "read" for row in log) == 3
    assert all(row["scope"] == "review" and row["caller"] == "reader" for row in log)
    assert str(agent.path) not in str(log)


def test_invalid_zip_is_a_business_discrepancy(agent):
    raw = b"not a zip"
    agent.path.write_bytes(raw)
    task = agent.send(request(digest=sha256(raw).hexdigest()))
    assert task["status"]["state"] == "TASK_STATE_COMPLETED"
    assert task["artifacts"][0]["parts"][0]["data"]["reason"] == "invalid_evidence"


def test_io_failure_does_not_report_a_discrepancy(agent):
    agent.path.write_bytes(b"x" * (MAX_BYTES + 1))
    task = agent.send(request())
    assert task["status"]["state"] == "TASK_STATE_FAILED" and "artifacts" not in task


def test_cancel_and_duplicate_conflict(agent):
    task = agent.send(request())
    with pytest.raises(RpcError):
        agent.send(request(digest="1" * 64))
    assert (
        agent.dispatch("CancelTask", dict(id=task["id"]))["status"]["state"]
        == "TASK_STATE_CANCELED"
    )
    with pytest.raises(RpcError):
        agent.dispatch("CancelTask", dict(id=task["id"]))
    with pytest.raises(RpcError):
        agent.send(request("later", taskId=task["id"], contextId=task["contextId"]))


@pytest.mark.parametrize(
    "params",
    [
        request(ref="another"),
        request(ref="../other.zip"),
        request(ref="https://example.com"),
        request(key=""),
        request(digest="wrong"),
        request(taskId="unknown"),
        {"message": {}},
        {"message": {"role": "ROLE_USER", "parts": [], "messageId": "empty"}},
    ],
)
def test_no_unscoped_reads(agent, params, capsys):
    with pytest.raises(RpcError):
        agent.dispatch("SendMessage", params)
    assert not agent.tasks and not capsys.readouterr().err
