"""Verify the advertised sample from a clean standard-library receiver."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

import pytest

from maintenance.journal.examples.build_replay_comparison_starter import build_starter


JOURNAL = Path(__file__).resolve().parents[1]
STARTER = JOURNAL / "replay-comparison-starter.zip"
FIXTURES = Path("maintenance/journal/examples/replay_run_demo_inputs")
COMMAND = [sys.executable, "-BS", "-m", "maintenance.journal.examples.replay_run_demo"]


def test_starter_builds_exact_advertised_bytes_and_recomputes_offline(tmp_path):
    rebuilt = tmp_path / "starter.zip"
    build_starter(rebuilt)
    data = rebuilt.read_bytes()
    assert data == STARTER.read_bytes()
    assert sha256(data).hexdigest() in (JOURNAL / "REPLAY_THESIS_EVIDENCE.md").read_text(encoding="utf-8")
    receiver = tmp_path / "receiver"
    with ZipFile(rebuilt) as archive:
        assert {"README.md", "LICENSE", "NOTICE"} <= set(archive.namelist())
        assert all(info.create_system == 3 for info in archive.infolist())
        archive.extractall(receiver)
    result = json.loads(subprocess.check_output(COMMAND, cwd=receiver))
    assert result["status"] == "ok"
    assert result["buy"] == {"execution_id": "BUY@2025-03-13", "shares": 45, "price_usd": "45.70"}
    assert result["exit"]["execution_id"] == "SELL@2025-03-14"
    assert result["exit"]["realized_pnl_usd"] == "38.25"
    assert result["hold"]["marked_pnl_usd"] == "72.00"
    assert result["hold_minus_exit_usd"] == "33.75"

    report = subprocess.check_output([*COMMAND, "--report"], cwd=receiver).decode("utf-8")
    for value in ("合成模拟", "2025-03-12", "已实现盈亏", "收盘估值盈亏",
                  "38.25 USD", "72.00 USD", "33.75 USD",
                  "BUY@2025-03-13", "SELL@2025-03-14", "45 × (47.30 − 46.55) USD",
                  "下一次回放前写下要检验的规则"):
        assert value in report
    assert "default-src 'none'" in report
    assert "<script" not in report
    for name in ("session-calendar.json", "snapshot.json", "decision.json", "manual.json", "hold.json"):
        assert name in report
        assert sha256((receiver / FIXTURES / name).read_bytes()).hexdigest() in report

    for name, pnl, shares in (("manual", "3825", 0), ("hold", "7200", 45)):
        raw_summary = subprocess.check_output([*COMMAND, "--summary", name], cwd=receiver)
        summary = json.loads(raw_summary.decode("utf-8"))
        calendar = (receiver / FIXTURES / "session-calendar.json").read_bytes()
        assert summary["schema_version"] == 2
        assert summary["source"]["session_calendar_verified"] is True
        assert summary["session_calendar"] == {"sha256": sha256(calendar).hexdigest(), "json": calendar.decode()}
        assert summary["session_calendar"]["sha256"] == result["session_calendar_sha256"]
        assert summary["source"]["snapshot_sha256"] == result["snapshot_sha256"]
        assert summary["source"]["snapshot_checked"] is True
        assert summary["evidence"]["decision_sha256"] == result["decision_sha256"]
        assert summary["evidence"]["review_sha256"] == sha256((receiver / FIXTURES / f"{name}.json").read_bytes()).hexdigest()
        assert summary["evidence"]["review_hash_checked"] is True
        assert summary["result"]["simulation"]["pnl_cents"] == pnl
        assert summary["result"]["simulation"]["shares_at_horizon"] == shares


@pytest.mark.parametrize(
    ("member", "diagnostic"),
    [
        ("decision.json", b"decision SHA256"),
        ("manual.json", b"review SHA256"),
        ("hold.json", b"review SHA256"),
        ("snapshot.json", b"snapshot SHA256"),
        ("session-calendar.json", b"session calendar SHA256"),
    ],
)
def test_changed_extracted_evidence_produces_no_comparison(tmp_path, member, diagnostic):
    with ZipFile(STARTER) as archive:
        archive.extractall(tmp_path)
    source = tmp_path / FIXTURES / member
    source.write_bytes(source.read_bytes() + b"\n")
    for flags in ([], ["--summary", "manual"], ["--summary", "hold"], ["--report"]):
        result = subprocess.run([*COMMAND, *flags], cwd=tmp_path, capture_output=True, check=False)
        assert result.returncode == 2 and result.stdout == b""
        assert diagnostic in result.stderr


def test_starter_builder_preserves_existing_destination(tmp_path):
    output = tmp_path / "starter.zip"
    output.write_bytes(b"already here")
    with pytest.raises(FileExistsError):
        build_starter(output)
    assert output.read_bytes() == b"already here"
