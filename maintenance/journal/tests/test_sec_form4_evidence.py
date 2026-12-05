"""Check the Form 4 timeline against synthetic SEC index snapshots."""

import hashlib
import json
from pathlib import Path

import pytest

from maintenance.journal import sec_form4_evidence as form4

FIXTURE = Path(__file__).resolve().parents[1] / "examples/sec_form4_submissions.json"
ACCESSION = "0000000123-26-000001"
RETRIEVED = "2026-01-07T00:45:00+00:00"


def test_receipt_keeps_dates_separate_and_compares_cutoff_offsets(capsys):
    args = [
        str(FIXTURE),
        "--cik",
        "420",
        "--accession",
        ACCESSION,
        "--retrieved-at",
        RETRIEVED,
        "--expected-sha256",
        hashlib.sha256(FIXTURE.read_bytes()).hexdigest(),
        "--as-of",
        "2026-01-07T08:45:00+08:00",
    ]
    assert form4.main(args) == 0
    output = capsys.readouterr().out
    result = json.loads(output)
    assert result["indexed_cik"] == "0000000420"
    assert result["indexed_tickers"] == ["AAA"]
    assert result["form"] == "4"
    assert result["period_of_report"] == "2026-01-02"
    assert result["filing_date"] == "2026-01-06"
    assert result["edgar_accepted_at"] == "2026-01-06T22:30:00Z"
    assert result["first_public_at"] is None
    assert result["retrieved_at"] == RETRIEVED
    assert result["retrieval_evidence"] == "caller_recorded"
    assert result["retrieved_by_cutoff"] is True
    assert "retrieved_from" not in result["source"]
    assert form4.main(args) == 0
    assert capsys.readouterr().out == output
    args[-1] = "2026-01-06T23:00:00Z"
    assert form4.main(args) == 0
    assert json.loads(capsys.readouterr().out)["retrieved_by_cutoff"] is False
    archive = "https://archive.example/snapshots/CIK0000000420.json"
    assert form4.main([*args, "--retrieved-from", archive]) == 0
    captured = json.loads(capsys.readouterr().out)
    assert captured["source"] == {**result["source"], "retrieved_from": archive}


@pytest.mark.parametrize(
    "url",
    [
        "http://archive.example/doc.txt",
        "https://user@archive.example/doc.txt",
        "https://archive.example/doc.txt?token=example",
        "https://archive.example/doc.txt#fragment",
        "https://archive.example/doc.txt\n",
    ],
)
def test_rejects_unshareable_retrieval_url(url):
    with pytest.raises(ValueError, match="retrieval URL must be HTTPS"):
        form4.build_form4_receipt(
            FIXTURE,
            cik="420",
            accession=ACCESSION,
            retrieved_at=RETRIEVED,
            retrieved_from=url,
        )


def test_amendment_is_selected_by_its_own_accession():
    receipt = form4.build_form4_receipt(
        FIXTURE,
        cik="0000000420",
        accession="0000000123-26-000002",
        retrieved_at="2026-01-09T00:00:00Z",
    )
    assert receipt["form"] == "4/A"
    assert receipt["as_of"] is None
    assert receipt["retrieved_by_cutoff"] is None


def test_legacy_index_and_snapshot_ticker_mapping(tmp_path):
    source = tmp_path / "source.json"
    document = json.loads(FIXTURE.read_bytes())
    args = dict(cik="420", accession=ACCESSION, retrieved_at=RETRIEVED)
    document.pop("tickers")
    source.write_text(json.dumps(document))
    assert "indexed_tickers" not in form4.build_form4_receipt(source, **args)
    document["tickers"] = [" aaa ", "BBB.B", "AAA"]
    source.write_text(json.dumps(document))
    assert form4.build_form4_receipt(source, **args)["indexed_tickers"] == [
        "AAA",
        "BBB.B",
    ]
    document["tickers"] = [True]
    source.write_text(json.dumps(document))
    with pytest.raises(ValueError, match="invalid ticker"):
        form4.build_form4_receipt(source, **args)


@pytest.mark.parametrize(
    "column,value,detail",
    [
        ("form", "10-K", "not Form 4"),
        ("filingDate", "2026-02-31", "valid ISO"),
        ("acceptanceDateTime", "2026-01-06T22:30:00", "UTC offset"),
        ("accessionNumber", "0000000123-26-000002", "accession must occur once"),
    ],
)
def test_invalid_or_ambiguous_row_fails_closed(tmp_path, column, value, detail):
    snapshot = tmp_path / "input.json"
    document = json.loads(FIXTURE.read_bytes())
    document["filings"]["recent"][column][1] = value
    snapshot.write_text(json.dumps(document))
    with pytest.raises(ValueError, match=detail):
        form4.build_form4_receipt(
            snapshot, cik="420", accession=ACCESSION, retrieved_at=RETRIEVED
        )


def test_missing_report_or_acceptance_remains_unknown(tmp_path):
    snapshot = tmp_path / "input.json"
    document = json.loads(FIXTURE.read_bytes())
    row = document["filings"]["recent"]
    row["reportDate"][1] = ""
    row["acceptanceDateTime"][1] = None
    snapshot.write_text(json.dumps(document))
    receipt = form4.build_form4_receipt(
        snapshot, cik="420", accession=ACCESSION, retrieved_at=RETRIEVED
    )
    assert receipt["edgar_accepted_at"] is None
    assert receipt["period_of_report"] is None
    assert receipt["first_public_at"] is None


def test_misaligned_index_columns_are_rejected(tmp_path):
    snapshot = tmp_path / "input.json"
    document = json.loads(FIXTURE.read_bytes())
    document["filings"]["recent"]["form"].pop()
    snapshot.write_text(json.dumps(document))
    with pytest.raises(ValueError, match="misaligned"):
        form4.build_form4_receipt(
            snapshot, cik="420", accession=ACCESSION, retrieved_at=RETRIEVED
        )


@pytest.mark.parametrize(
    "flags",
    [
        ["--cik", "421"],
        ["--expected-sha256", "0" * 64],
        ["--retrieved-at", "2026-01-07T08:00:00"],
        ["--as-of", "2026-01-07T08:00:00-00:00"],
    ],
)
def test_cli_rejects_wrong_identity_hash_or_time_without_receipt(flags, capsys):
    assert (
        form4.main(
            [
                str(FIXTURE),
                "--cik",
                "420",
                "--accession",
                ACCESSION,
                "--retrieved-at",
                RETRIEVED,
                *flags,
            ]
        )
        == 2
    )
    output = capsys.readouterr()
    assert output.out == ""
    assert "error:" in output.err
