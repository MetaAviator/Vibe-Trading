"""Run the offline index comparison on synthetic snapshots and their hashes."""

import hashlib
import json
from pathlib import Path

import pytest

from maintenance.journal import sec_form4_index_compare as comparison

FIXTURE = Path(__file__).resolve().parents[1] / "examples/sec_form4_submissions.json"
OFFSET_FIXTURE = FIXTURE.with_name("sec_form4_submissions_offset.json")
ACCESSION = "0000000123-26-000001"


def _compare_args(left, right):
    return [
        str(left),
        str(right),
        "--cik",
        "420",
        "--accession",
        ACCESSION,
        "--left-sha256",
        hashlib.sha256(left.read_bytes()).hexdigest(),
        "--right-sha256",
        hashlib.sha256(right.read_bytes()).hexdigest(),
        "--left-retrieved-at",
        "2026-01-07T00:45:00Z",
        "--right-retrieved-at",
        "2026-01-07T01:45:00Z",
    ]


def _write_snapshot(path, **changes):
    source = json.loads(FIXTURE.read_bytes())
    recent = source["filings"]["recent"]
    index = recent["accessionNumber"].index(ACCESSION)
    for column, value in changes.items():
        recent[column][index] = value
    path.write_text(json.dumps(source), encoding="utf-8")


def test_comparison_preserves_both_receipts_and_exact_difference(tmp_path, capsys):
    alternative = tmp_path / "alternative.json"
    _write_snapshot(alternative, acceptanceDateTime="2026-01-07T02:30:00Z")
    args = [
        *_compare_args(FIXTURE, alternative),
        "--as-of",
        "2026-01-07T09:00:00+08:00",
        "--left-retrieved-from",
        "https://index-a.example/submissions.json",
        "--right-retrieved-from",
        "https://index-b.example/submissions.json",
    ]
    assert comparison.main(args) == 0
    output = capsys.readouterr().out
    report = json.loads(output)
    assert report["kind"] == "sec_form4_index_comparison"
    assert report["status"] == "conflict"
    assert report["field_status"] == {
        "form": "match",
        "filing_date": "match",
        "period_of_report": "match",
        "edgar_accepted_at": "conflict",
    }
    assert report["acceptance_difference_microseconds"] == "14400000000"
    assert report["same_snapshot"] is False
    left, right = report["left"], report["right"]
    assert left["edgar_accepted_at"] == "2026-01-06T22:30:00Z"
    assert right["edgar_accepted_at"] == "2026-01-07T02:30:00Z"
    assert left["source"]["retrieved_from"] == args[-3]
    assert right["source"]["retrieved_from"] == args[-1]
    assert left["retrieved_by_cutoff"] is True
    assert right["retrieved_by_cutoff"] is False
    assert left["first_public_at"] is right["first_public_at"] is None
    assert comparison.main(args) == 0
    assert capsys.readouterr().out == output


def test_writes_the_same_utf8_report_without_shell_redirection(tmp_path, capsys):
    args = _compare_args(FIXTURE, OFFSET_FIXTURE)
    assert comparison.main(args) == 0
    stdout = capsys.readouterr().out
    assert json.loads(stdout)["acceptance_difference_microseconds"] == "14400000000"

    destination = tmp_path / "comparison.json"
    assert comparison.main([*args, "--output", str(destination)]) == 0
    assert capsys.readouterr().out == ""
    assert destination.read_bytes() == stdout.encode("utf-8")
    assert comparison.main([*args, "--output", str(destination)]) == 2
    assert destination.read_bytes() == stdout.encode("utf-8")


@pytest.mark.parametrize(
    "changes,expected_status,expected_difference",
    [
        ({"acceptanceDateTime": "2026-01-07T06:30:00+08:00"}, "match", "0"),
        ({"acceptanceDateTime": "2026-01-07T06:30:00.000001+08:00"}, "conflict", "1"),
        ({"acceptanceDateTime": "2026-01-07T06:29:59.999999+08:00"}, "conflict", "1"),
        ({"acceptanceDateTime": None}, "missing", None),
        ({"reportDate": ""}, "missing", "0"),
        ({"reportDate": "2026-01-01", "acceptanceDateTime": None}, "conflict", None),
    ],
)
def test_compares_instants_and_distinguishes_absent_fields(
    tmp_path, capsys, changes, expected_status, expected_difference
):
    alternative = tmp_path / "alternative.json"
    _write_snapshot(alternative, **changes)
    assert comparison.main(_compare_args(FIXTURE, alternative)) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == expected_status
    assert report["acceptance_difference_microseconds"] == expected_difference


def test_identifies_the_same_snapshot_even_with_two_retrieval_records(capsys):
    assert comparison.main(_compare_args(FIXTURE, FIXTURE)) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["same_snapshot"] is True
    assert report["status"] == "match"
    assert report["left"]["retrieved_at"] != report["right"]["retrieved_at"]


@pytest.mark.parametrize("invalid_side", ["left", "right"])
def test_rejects_unverified_bytes_without_a_partial_report(capsys, invalid_side):
    args = _compare_args(FIXTURE, FIXTURE)
    args[args.index(f"--{invalid_side}-sha256") + 1] = "0" * 64
    assert comparison.main(args) == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert (
        f"{invalid_side} snapshot: SEC submissions snapshot SHA256 mismatch"
        in output.err
    )


def test_requires_the_same_filing_in_both_snapshots(tmp_path, capsys):
    alternative = tmp_path / "alternative.json"
    _write_snapshot(alternative, accessionNumber="0000000123-26-000003")
    assert comparison.main(_compare_args(FIXTURE, alternative)) == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert "right snapshot: accession must occur once" in output.err
