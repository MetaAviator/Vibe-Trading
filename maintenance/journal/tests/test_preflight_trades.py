"""Test the read-only CSV preflight through the public CLI."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

import pytest

from maintenance.journal.review_trades import build_report, verify_report

JOURNAL = Path(__file__).resolve().parents[1]
ROOT = JOURNAL.parents[1]
SOURCE = (JOURNAL / "examples/synthetic_review_trades.csv").read_bytes()
FIELDS = SOURCE.decode().splitlines()[0].split(",")


def run_preflight(source, *options):
    return subprocess.run(
        [sys.executable, "-BS", "-m", "maintenance.journal.preflight_trades", str(source), *options],
        cwd=ROOT,
        capture_output=True,
        check=False,
    )


def test_explicit_column_mapping_preserves_source_and_fifo(tmp_path):
    source = tmp_path / "local export.csv"
    mapping = tmp_path / "mapping.json"
    aliases = {field: f"Source {field}" for field in FIELDS}
    mapping.write_text(json.dumps(aliases), encoding="utf-8")
    _, *rows = SOURCE.decode().splitlines()
    header = ",".join(aliases.values()) + ",note"
    source.write_bytes(
        ("\ufeff" + header + '\r\n' + rows[0] + ',"kept\r\nlocally"\r\n\r\n'
         + "".join(row + ",\r\n" for row in rows[1:])).encode()
    )
    original = source.read_bytes()
    check = run_preflight(source, "--map", str(mapping))
    assert check.returncode == 0, check.stderr
    result = json.loads(check.stdout)
    assert result["status"] == "ready"
    assert result["source_sha256"] == sha256(original).hexdigest()
    assert result["column_map"] == aliases
    assert result["unmapped_columns"] == ["note"]
    assert result["date_range"] == "2026-01-02 ~ 2026-01-05"
    assert result["position_check"] == "closed"
    assert result["row_map"][:2] == [
        {"normalized_record": 2, "source_line": 2, "source_end_line": 3},
        {"normalized_record": 3, "source_line": 5, "source_end_line": 5},
    ]
    assert b"local export.csv" not in check.stdout
    assert b"kept" not in check.stdout
    exported = run_preflight(source, "--map", str(mapping), "--emit-normalized")
    assert exported.returncode == 0, exported.stderr
    assert exported.stdout == SOURCE
    assert result["normalized_sha256"] == sha256(exported.stdout).hexdigest()
    report = json.dumps(build_report(exported.stdout)).encode()
    audit = verify_report(exported.stdout, report, verify_fifo=True)
    assert (audit["fifo_match_count"], audit["recomputed_fifo_pnl"]) == (3, "1.61")
    assert source.read_bytes() == original
    assert sorted(path.name for path in tmp_path.iterdir()) == ["local export.csv", "mapping.json"]


def test_normalized_example_can_be_checked_without_mapping(tmp_path):
    source = tmp_path / "normalized.csv"
    source.write_bytes(SOURCE)
    check = run_preflight(source)
    assert check.returncode == 0
    result = json.loads(check.stdout)
    assert result["column_map"] == {field: field for field in FIELDS}
    assert result["source_records"] == 5
    assert result["normalized_sha256"] == result["source_sha256"]
    assert result["row_map"][-1] == {"normalized_record": 6, "source_line": 6, "source_end_line": 6}


def test_reports_distinct_source_rows_with_invalid_values_and_never_emits_partial_csv(tmp_path):
    source = tmp_path / "invalid.csv"
    source.write_bytes(
        SOURCE.replace(b",0.24,USD", b",,USD", 1)
        .replace(b"S003", b"S002", 1)
        .replace(b"11:00:00,AAA,sell,1,23", b"11:00:00Z,AAA,sell,1,23", 1)
        .replace(b"BBB,sell", b"BTCUSDT,sell", 1)
    )
    check = run_preflight(source)
    assert check.returncode == 2
    result = json.loads(check.stdout)
    assert result["position_check"] == "not_evaluated"
    assert result["date_range"] is None and result["row_map"] == []
    assert [item["source_line"] for item in result["issues"]] == [2, 4, 5, 6]
    for item, detail in zip(result["issues"], ["fee", "duplicate execution_id", "datetime", "US equity"]):
        assert detail in item["message"]
    exported = run_preflight(source, "--emit-normalized")
    assert exported.returncode == 2 and exported.stdout == b""
    assert json.loads(exported.stderr) == result


def test_reports_negative_and_open_positions_separately(tmp_path):
    source = tmp_path / "unbalanced.csv"
    header, buy, *_, sell = SOURCE.splitlines(keepends=True)
    source.write_bytes(header + buy + sell)
    check = run_preflight(source)
    result = json.loads(check.stdout)
    assert check.returncode == 2
    assert result["position_check"] == "unbalanced"
    assert result["ending_positions"] == {"AAA": "2", "BBB": "-1"}
    assert len(result["issues"]) == 2
    assert result["issues"][0]["source_line"] == 3
    assert "exceeds recorded long holdings" in result["issues"][0]["message"]
    assert "must be closed" in result["issues"][1]["message"]


@pytest.mark.parametrize(
    ("payload", "column_map", "message"),
    [
        (b"", None, "header"),
        (b"\xff\n", None, "UTF-8"),
        (SOURCE.replace(b"execution_id,datetime", b"datetime,datetime", 1), None, "duplicate header"),
        (SOURCE.replace(b",fee,", b",charge,", 1), None, "--map"),
        (SOURCE.splitlines(keepends=True)[0] + b'\"unterminated\n', None, "CSV syntax"),
        (SOURCE, b'{"fee":"fee","fee":"currency"}', "duplicate JSON key"),
        (SOURCE, b"[]", "JSON object"),
        (SOURCE, json.dumps({key: "fee" for key in FIELDS}).encode(), "distinct"),
        (SOURCE, json.dumps({**{key: key for key in FIELDS}, "fee": "missing"}).encode(), "missing"),
    ],
)
def test_reports_unsafe_or_ambiguous_mapping_and_csv(tmp_path, payload, column_map, message):
    source = tmp_path / "source.csv"
    source.write_bytes(payload)
    options = []
    if column_map is not None:
        mapping = tmp_path / "mapping.json"
        mapping.write_bytes(column_map)
        options = ["--map", str(mapping)]
    check = run_preflight(source, *options)
    assert check.returncode == 2, check.stderr
    result = json.loads(check.stdout)
    assert result["status"] == "blocked"
    assert message in result["issues"][0]["message"]
    assert result["source_sha256"] == sha256(payload).hexdigest()
