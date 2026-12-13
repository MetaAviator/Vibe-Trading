"""Check the advertised sample ZIP from a clean standard-library receiver."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

import pytest

from maintenance.journal.examples.build_csv_lineage_starter import build_starter


JOURNAL = Path(__file__).resolve().parents[1]
STARTER = JOURNAL / "csv-lineage-starter.zip"
COMMAND = (sys.executable, "-BS", "-m", "maintenance.journal.examples.csv_lineage_demo")


@pytest.fixture
def receiver(tmp_path):
    with ZipFile(STARTER) as archive:
        archive.extractall(tmp_path)
    return tmp_path / "csv-lineage-starter"


def run_demo(receiver, *options):
    return subprocess.run(
        [*COMMAND, *options], cwd=receiver, capture_output=True, check=False,
        env={key: value for key, value in os.environ.items() if key != "PYTHONPATH"},
    )


def test_starter_rebuilds_the_advertised_zip(tmp_path):
    output = tmp_path / "rebuild.zip"
    build_starter(output)
    original = STARTER.read_bytes()
    assert output.read_bytes() == original
    assert sha256(original).hexdigest() in (JOURNAL / "LOCAL_TRADES.md").read_text(encoding="utf-8")
    with ZipFile(output) as archive:
        filenames = {Path(name).name for name in archive.namelist()}
        assert {
            "README.md", "LICENSE", "NOTICE", "original.csv", "column-map.json", "review.zip", "csv_lineage_demo.py",
        } <= filenames
        assert "build_csv_lineage_starter.py" not in filenames
    with pytest.raises(FileExistsError):
        build_starter(output)
    assert output.read_bytes() == original


def test_receives_and_traces_the_original_rows_without_dependencies(receiver):
    result = run_demo(receiver)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["review"]["recomputed_fifo_pnl"] == "1.61"
    assert report["review"]["cash_check"]["fees"] == "0.39"
    matches = report["review"]["fifo_matches"]
    assert len(matches) == 3
    assert all(match["buy_source"] == {"normalized_record": 2, "source_line": 2, "source_end_line": 3}
               for match in matches[:2])
    html = (receiver / "source-lineage.html").read_bytes()
    assert "原始行 2–3".encode() in html
    assert "合成备注".encode() not in html
    again = run_demo(receiver, "--output-html", "repeat report.html")
    assert again.returncode == 0, again.stderr
    assert (receiver / "repeat report.html").read_bytes() == html


def test_starter_detects_a_changed_unmapped_note(receiver):
    original = next(receiver.rglob("original.csv"))
    original.write_bytes(original.read_bytes().replace("合成备注".encode(), "修改备注".encode()))
    result = run_demo(receiver)
    assert result.returncode == 2 and result.stdout == b""
    assert b"original CSV SHA256" in result.stderr
    assert not (receiver / "source-lineage.html").exists()
