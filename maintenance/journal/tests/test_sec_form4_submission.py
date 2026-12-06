"""Offline receipt coverage using an entirely synthetic EDGAR submission."""

import hashlib
import json
import re
from pathlib import Path

import pytest

from maintenance.journal import sec_form4_submission as form4

FIXTURE = (
    Path(__file__).resolve().parents[1] / "examples/sec_form4_complete_submission.txt"
)
ACCESSION = "0000000123-26-000001"
RETRIEVED = "2026-01-07T00:45:00Z"


def build(path, **overrides):
    args = {"issuer_cik": "420", "accession": ACCESSION, "retrieved_at": RETRIEVED}
    args.update(overrides)
    return form4.build_form4_submission_receipt(path, **args)


def test_complete_submission_binds_header_issuer_and_rows(capsys):
    digest = hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
    args = [
        str(FIXTURE),
        "--issuer-cik",
        "420",
        "--accession",
        ACCESSION,
        "--retrieved-at",
        RETRIEVED,
        "--as-of",
        "2026-01-07T08:00:00+08:00",
        "--expected-sha256",
        digest,
    ]
    assert form4.main(args) == 0
    output = capsys.readouterr().out
    receipt = json.loads(output)
    assert receipt["source"]["sha256"] == digest
    assert receipt["source"]["url"].endswith(f"/420/000000012326000001/{ACCESSION}.txt")
    assert receipt["issuer_cik"] == "0000000420"
    assert receipt["reported_issuer_ticker"] == "AAA"
    assert receipt["form"] == "4"
    assert receipt["period_of_report"] == "2026-01-02"
    assert receipt["filing_date"] == "2026-01-06"
    assert receipt["edgar_accepted_at_local"] == "2026-01-06T17:30:00"
    assert receipt["edgar_acceptance_offset"] is None
    assert receipt["first_public_at"] is None
    assert receipt["retrieved_by_cutoff"] is False
    assert receipt["transactions"][0] == {
        "table": "non_derivative",
        "row": 1,
        "transaction_date": "2026-01-02",
        "transaction_code": "S",
        "security_title": "Synthetic common stock",
        "shares": "100.2500",
        "price_per_share": "12.3750",
        "acquired_disposed": "D",
        "ownership": "D",
        "footnote_ids": ["F1"],
    }
    first, second = receipt["transactions"][1:]
    assert (first["row"], second["row"]) == (1, 2)
    assert first["table"] == second["table"] == "derivative"
    assert first["transaction_code"] == second["transaction_code"] == "A"
    assert first["shares"] == second["shares"] == "40"
    assert first["price_per_share"] is second["price_per_share"] is None
    assert first["footnote_ids"] == ["F2"]
    assert second["footnote_ids"] == ["F3"]
    assert form4.main(args) == 0
    assert capsys.readouterr().out == output
    archive = f"https://archive.example/filings/{ACCESSION}.txt"
    assert form4.main([*args, "--retrieved-from", archive]) == 0
    captured = json.loads(capsys.readouterr().out)
    assert "retrieved_from" not in receipt["source"]
    assert captured["source"] == {**receipt["source"], "retrieved_from": archive}


def test_crlf_and_form4_amendment_keep_their_own_metadata(tmp_path):
    source = tmp_path / "amendment.txt"
    text = (
        FIXTURE.read_text()
        .replace("CONFORMED SUBMISSION TYPE: 4", "CONFORMED SUBMISSION TYPE: 4/A")
        .replace("<TYPE>4", "<TYPE>4/A")
        .replace("<documentType>4</documentType>", "<documentType>4/A</documentType>")
        .replace(ACCESSION, "0000000123-26-000002")
    )
    source.write_bytes(text.replace("\n", "\r\n").encode())
    receipt = build(source, accession="0000000123-26-000002", as_of=RETRIEVED)
    assert receipt["form"] == "4/A"
    assert receipt["retrieved_by_cutoff"] is True
    assert len(receipt["transactions"]) == 3
    assert (
        receipt["source"]["sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    )


def test_holdings_without_transactions_return_an_empty_list(tmp_path):
    source = tmp_path / "holdings.txt"
    example = re.sub(
        r"<(nonDerivativeTable|derivativeTable)>.*?</\1>",
        "",
        FIXTURE.read_text(),
        flags=re.DOTALL,
    )
    source.write_text(example)
    assert build(source)["transactions"] == []


@pytest.mark.parametrize(
    "overrides,detail",
    [
        ({"issuer_cik": "421"}, "issuer CIK"),
        ({"accession": "0000000123-26-000002"}, "header accession"),
        ({"expected_sha256": "0" * 64}, "SHA256 mismatch"),
        ({"retrieved_at": "2026-01-07T00:45:00"}, "UTC offset"),
    ],
)
def test_rejects_wrong_identity_or_unknown_retrieval_offset(overrides, detail):
    with pytest.raises(ValueError, match=detail):
        build(FIXTURE, **overrides)


@pytest.mark.parametrize(
    "old,new,detail",
    [
        ("20260102", "20260103", "period of report differs"),
        (
            "<documentType>4</documentType>",
            "<documentType>4/A</documentType>",
            "document type disagrees",
        ),
        (
            "<ownershipDocument>",
            "<!DOCTYPE ownershipDocument>\n<ownershipDocument>",
            "DTDs or entities",
        ),
        ("<value>12.3750</value>", "<value>unknown</value>", "invalid decimal"),
    ],
)
def test_rejects_disagreeing_or_malformed_body(tmp_path, old, new, detail):
    source = tmp_path / "wrong.txt"
    source.write_text(FIXTURE.read_text().replace(old, new, 1))
    with pytest.raises(ValueError, match=detail):
        build(source)
