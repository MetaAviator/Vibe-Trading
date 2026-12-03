"""Synthetic acceptance for the source-bound research identity receipt."""

import hashlib
import json

import pytest

from maintenance.journal import research_bundle, research_security_identity
from tests.test_journal_research_bundle import make_package, setup_task, write_task

COLUMNS = ["table", "ticker", "permaticker", "firstpricedate", "lastpricedate"]


def make_inputs(tmp_path, stock_rows):
    task, source, config = setup_task(tmp_path)
    ticker_path = tmp_path / "tickers.csv"
    ticker_path.write_bytes(
        ("\n".join([",".join(COLUMNS), *stock_rows]) + "\n").encode()
    )
    manifest = tmp_path / "pull_manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "stocks": {
                    "sha256": config["expected_sha256"],
                    "bytes": source.stat().st_size,
                    "lines_minus_header": 4,
                    "cols": source.read_text().splitlines()[0].split(","),
                    "pulled_at": "2026-01-06T15:20:30",
                },
                "tickers": {
                    "sha256": hashlib.sha256(ticker_path.read_bytes()).hexdigest(),
                    "bytes": ticker_path.stat().st_size,
                    "lines_minus_header": len(stock_rows),
                    "cols": COLUMNS,
                    "pulled_at": "2026-01-06T15:21:30+00:00",
                },
            }
        )
    )
    config["manifest"] = manifest.name
    write_task(task, config)
    archive = tmp_path / "research.zip"
    summary = research_bundle.build_bundle(task, archive)
    return archive, manifest, ticker_path, summary


def test_complete_identifier_match_and_raw_extraction_times(tmp_path, capsys):
    archive, manifest, tickers, summary = make_inputs(
        tmp_path,
        [
            "stocks,AAA,old-id,2020-01-01,2026-01-01",
            "stocks,AAA,fixture-a,2026-01-02,2026-01-05",
            "funds,AAA,another-table,2026-01-01,2026-01-31",
            "stocks,BBB,fixture-b,2025-01-01,2026-12-31",
        ],
    )
    assert (
        research_security_identity.main(
            [
                str(archive),
                "--manifest",
                str(manifest),
                "--tickers",
                str(tickers),
                "--expected-id",
                summary["package_id"],
            ]
        )
        == 0
    )
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["package_id"] == summary["package_id"]
    assert receipt["price_snapshot_sha256"] == summary["snapshot_sha256"]
    assert (
        receipt["ticker_snapshot_sha256"]
        == hashlib.sha256(tickers.read_bytes()).hexdigest()
    )
    assert (
        receipt["source_manifest_sha256"]
        == hashlib.sha256(manifest.read_bytes()).hexdigest()
    )
    assert receipt["price_extracted_at"] == "2026-01-06T15:20:30"
    assert receipt["price_extracted_at_timezone"] == "unknown"
    assert receipt["ticker_extracted_at"] == "2026-01-06T15:21:30+00:00"
    assert receipt["ticker_extracted_at_timezone"] == "recorded_in_timestamp"
    assert receipt["point_in_time_verified"] is False
    assert receipt["matches"]["AAA"] == {
        "status": "matched",
        "permaticker": "fixture-a",
        "first_price_date": "2026-01-02",
        "last_price_date": "2026-01-05",
    }
    assert receipt["matches"]["BBB"]["permaticker"] == "fixture-b"


@pytest.mark.parametrize(
    "extra, expected",
    [
        (
            ["stocks,AAA,second,2026-01-05,2026-02-01"],
            {"status": "ambiguous", "candidates": 2},
        ),
        ([], {"status": "insufficient_coverage"}),
        (
            ["stocks,AAA,unknown-first,,2026-03-01"],
            {"status": "ambiguous", "candidates": 2},
        ),
    ],
)
def test_partial_or_reused_ticker_does_not_return_an_identifier(
    tmp_path, extra, expected
):
    archive, manifest, tickers, _ = make_inputs(
        tmp_path, ["stocks,AAA,fixture-a,2026-01-02,2026-01-04", *extra]
    )
    receipt = research_security_identity.verify_research_security_identity(
        archive, manifest, tickers
    )
    assert receipt["matches"] == {"AAA": expected, "BBB": {"status": "no_match"}}


@pytest.mark.parametrize("change", ["manifest", "tickers", "bundle_id", "no_manifest"])
def test_cli_rejects_mismatched_input_without_printing_a_receipt(
    tmp_path, capsys, change
):
    archive, manifest, tickers, summary = make_inputs(
        tmp_path, ["stocks,AAA,fixture-a,2026-01-01,2026-02-01"]
    )
    expected_id = summary["package_id"]
    if change == "manifest":
        manifest.write_bytes(manifest.read_bytes() + b"\n")
    elif change == "tickers":
        tickers.write_bytes(tickers.read_bytes().replace(b"fixture-a", b"fixture-z"))
    elif change == "bundle_id":
        expected_id = "0" * 64
    else:
        legacy_dir = tmp_path / "legacy"
        legacy_dir.mkdir()
        _, _, _, archive, legacy = make_package(legacy_dir)
        expected_id = legacy["package_id"]
    assert (
        research_security_identity.main(
            [
                str(archive),
                "--manifest",
                str(manifest),
                "--tickers",
                str(tickers),
                "--expected-id",
                expected_id,
            ]
        )
        == 2
    )
    output = capsys.readouterr()
    assert output.out == ""
    assert "error:" in output.err
