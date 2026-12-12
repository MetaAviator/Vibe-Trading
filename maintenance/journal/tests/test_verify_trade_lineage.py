"""Verify original export linkage through the documented offline entry point."""

from hashlib import sha256
from base64 import b64encode
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from maintenance.journal.preflight_trades import preflight
from maintenance.journal.review_bundle import build_bundle
from maintenance.journal.review_trades import build_report


JOURNAL = Path(__file__).resolve().parents[1]


@pytest.fixture
def lineage(tmp_path):
    root = tmp_path / "clean receiver"
    modules = root / "maintenance/journal"
    modules.mkdir(parents=True)
    for name in ("verify_trade_lineage", "review_bundle", "review_trades", "preflight_trades", "review_receipt"):
        shutil.copyfile(JOURNAL / f"{name}.py", modules / f"{name}.py")

    header, buy, *trades = (JOURNAL / "examples/synthetic_review_trades.csv").read_text().splitlines()
    mapping = {name: f"Source {name}" for name in header.split(",")}
    export = "\ufeff" + ",".join(mapping.values()) + ",note\r\n"
    buy = buy.replace("S001,", '" S<0\r\n01 ",', 1)
    export += buy + ',"private\r\nnote"\r\n\r\n' + "".join(trade + ",\r\n" for trade in trades)
    source = root / "local export.csv"
    source.write_bytes(export.encode("utf-8"))
    column_map = root / "map.json"
    column_map.write_bytes(json.dumps(mapping).encode("utf-8"))

    prepared, normalized = preflight(source.read_bytes(), column_map.read_bytes())
    assert prepared["status"] == "ready"
    report = build_report(normalized)
    bundle = root / "review.zip"
    audit = build_bundle(normalized, json.dumps(report).encode(), bundle, verify_fifo=True)
    return source, column_map, bundle, prepared, audit, normalized, report


def check(source, mapping, bundle, source_pin, bundle_pin, *options):
    return subprocess.run(
        [
            sys.executable, "-BS", "-m", "maintenance.journal.verify_trade_lineage", str(source), str(bundle),
            "--map", str(mapping), "--expected-source-sha256", source_pin, "--expected-bundle-sha256", bundle_pin,
            *options,
        ],
        cwd=source.parent, env={key: value for key, value in os.environ.items() if key != "PYTHONPATH"},
        capture_output=True, check=False,
    )


def test_rebuilds_fifo_and_traces_repeated_lots_to_physical_rows(lineage):
    source, mapping, bundle, prepared, audit, _, _ = lineage
    original_bytes = source.read_bytes()
    bundle_bytes = bundle.read_bytes()
    result = check(source, mapping, bundle, prepared["source_sha256"].upper(), audit["bundle_sha256"])
    assert result.returncode == 0, result.stderr
    receipt = json.loads(result.stdout)
    assert receipt["original_source_sha256"] == sha256(original_bytes).hexdigest()
    assert receipt["normalized_sha256"] == receipt["review"]["source_sha256"] == prepared["normalized_sha256"]
    assert receipt["column_map"] == prepared["column_map"]
    assert receipt["review"]["report_sha256"] == audit["report_sha256"]
    assert receipt["review"]["fifo_match_count"] == 3
    assert receipt["review"]["recomputed_fifo_pnl"] == "1.61"
    assert [
        (row["buy_execution_id"], row["buy_source"], row["sell_execution_id"], row["sell_source"])
        for row in receipt["review"]["fifo_matches"]
    ] == [
        ("S<0\r\n01", {"normalized_record": 2, "source_line": 2, "source_end_line": 4},
         "S003", {"normalized_record": 4, "source_line": 7, "source_end_line": 7}),
        ("S<0\r\n01", {"normalized_record": 2, "source_line": 2, "source_end_line": 4},
         "S004", {"normalized_record": 5, "source_line": 8, "source_end_line": 8}),
        ("S002", {"normalized_record": 3, "source_line": 6, "source_end_line": 6},
         "S005", {"normalized_record": 6, "source_line": 9, "source_end_line": 9}),
    ]
    assert b"private" not in result.stdout and b"local export.csv" not in result.stdout
    assert source.read_bytes() == original_bytes and bundle.read_bytes() == bundle_bytes


def test_html_shows_source_rows_and_four_identities_without_changing_json(lineage):
    source, mapping, bundle, prepared, audit, _, _ = lineage
    output = source.parent / "source lineage.html"
    args = (source, mapping, bundle, prepared["source_sha256"], audit["bundle_sha256"])
    plain = check(*args)
    result = check(*args, "--output-html", str(output))
    assert plain.returncode == result.returncode == 0, result.stderr
    assert result.stdout == plain.stdout
    html = output.read_bytes().decode("utf-8")
    for label, digest in (
        ("原始导出 CSV", prepared["source_sha256"]),
        ("规范化 CSV", prepared["normalized_sha256"]),
        ("报告 JSON", audit["report_sha256"]),
        ("ZIP", audit["bundle_sha256"]),
    ):
        assert f"<dt>{label} SHA256</dt><dd><code>{digest}</code>" in html
    assert html.count("原始行 2–4") == 2
    assert all(f"原始行 {line}</div>" in html for line in (6, 7, 8, 9))
    assert "S&lt;0\r\n01" in html and "S<0" not in html
    assert all(text not in html for text in ("<script", "private", "local export.csv"))
    style = html.split("<style>", 1)[1].split("</style>", 1)[0]
    style_hash = b64encode(sha256(style.encode("utf-8")).digest()).decode("ascii")
    assert f"default-src 'none'; style-src 'sha256-{style_hash}'" in html


@pytest.mark.parametrize("extension", [".html", ".txt"])
def test_html_refuses_to_overwrite_or_use_an_invalid_extension(lineage, extension):
    source, mapping, bundle, prepared, audit, _, _ = lineage
    output = source.parent / ("out" + extension)
    if extension == ".html":
        output.write_bytes(b"original")
    result = check(source, mapping, bundle, prepared["source_sha256"], audit["bundle_sha256"],
                   "--output-html", str(output))
    assert result.returncode == 2 and result.stdout == b""
    if extension == ".html":
        assert output.read_bytes() == b"original"
    else:
        assert not output.exists()
        assert b"new .html file" in result.stderr


@pytest.mark.parametrize(("change", "message"), [
    ("unused_source_value", b"original CSV SHA256"),
    ("different_normalized_fills", b"normalized CSV SHA256"),
    ("wrong_zip_pin", b"ZIP SHA256"),
    ("invalid_column_map", b"did not pass preflight"),
    ("inconsistent_fifo", b"FIFO report sample"),
])
def test_mismatch_has_no_success_receipt(lineage, change, message):
    source, mapping, bundle, prepared, audit, normalized, report = lineage
    source_pin, bundle_pin = prepared["source_sha256"], audit["bundle_sha256"]
    if change == "unused_source_value":
        source.write_bytes(source.read_bytes().replace(b"private", b"changed", 1))
        assert preflight(source.read_bytes(), mapping.read_bytes())[1] == normalized
    elif change == "different_normalized_fills":
        source.write_bytes(source.read_bytes().replace(b",0.24,USD", b",0.25,USD", 1))
        source_pin = sha256(source.read_bytes()).hexdigest()
    elif change == "wrong_zip_pin":
        bundle_pin = "0" * 64
    elif change == "invalid_column_map":
        mapping.write_bytes(mapping.read_bytes().replace(b"Source fee", b"Missing fee"))
    elif change == "inconsistent_fifo":
        report["profile"]["roundtrips_sample"][0]["symbol"] = "ZZZ"
        bundle = source.parent / "other report.zip"
        changed = build_bundle(normalized, json.dumps(report).encode(), bundle)
        bundle_pin = changed["bundle_sha256"]
    output = source.parent / "must not exist.html"
    result = check(source, mapping, bundle, source_pin, bundle_pin, "--output-html", str(output))
    assert result.returncode == 2 and result.stdout == b""
    assert message in result.stderr
    assert not output.exists()
