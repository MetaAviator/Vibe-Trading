"""Package the Form 4 verifier and public synthetic evidence for a first run."""

from __future__ import annotations

import argparse
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo

from .. import sec_form4_index_bundle, sec_form4_index_compare
from ..review_bundle import _publish_new_file

ROOT = Path(__file__).resolve().parents[3]
EXAMPLES = Path(__file__).resolve().parent
FILES = (
    "LICENSE",
    "NOTICE",
    "maintenance/journal/research_bundle_check.py",
    "maintenance/journal/review_bundle.py",
    "maintenance/journal/review_trades.py",
    "maintenance/journal/sec_form4_evidence.py",
    "maintenance/journal/sec_form4_index_bundle.py",
    "maintenance/journal/sec_form4_index_compare.py",
    "maintenance/journal/sharadar_prices.py",
)
EVIDENCE_SHA256 = "8875c301444338c8851336c1405d7b487e3f5bc081cba8decd8d5e0dcdc4a420"
README = f"""# 复算 Form 4 合成索引 / Verify a synthetic Form 4 comparison

解压后进入此目录，用 Python 3.12 运行对应命令。
Open a terminal in this extracted folder and use Python 3.12.

macOS / Linux

    python3.12 -S -m maintenance.journal.sec_form4_index_bundle verify evidence.zip --expected-sha256 {EVIDENCE_SHA256}

Windows PowerShell

    py -3.12 -S -m maintenance.journal.sec_form4_index_bundle verify evidence.zip --expected-sha256 {EVIDENCE_SHA256}

`comparison.status` 为 `conflict`，受理时间相差四小时（14,400,000,000 微秒）。
Expect a `conflict` with an acceptance difference of 14,400,000,000 microseconds.
两份索引和报告都可在 evidence.zip 中找到，所有示例输入均为合成数据。
The two synthetic indexes and their comparison report are inside evidence.zip.
"""


def build_starter(output: Path) -> None:
    left = EXAMPLES / "sec_form4_submissions.json"
    right = EXAMPLES / "sec_form4_submissions_offset.json"
    with TemporaryDirectory() as temporary:
        report = Path(temporary) / "comparison.json"
        evidence = Path(temporary) / "evidence.zip"
        result = sec_form4_index_compare.main(
            [
                str(left),
                str(right),
                "--cik",
                "420",
                "--accession",
                "0000000123-26-000001",
                "--left-sha256",
                "ddde9e84c7b69e39d144a141f4a46bf0de446341e7883e4cbd4c06b991fbe58d",
                "--right-sha256",
                "4052a6ed6186d488e92fe345a5beeb604c9d73ac6956cfddc5934b40e3873d43",
                "--left-retrieved-at",
                "2026-01-07T00:45:00Z",
                "--right-retrieved-at",
                "2026-01-07T01:45:00Z",
                "--as-of",
                "2026-01-07T01:00:00Z",
                "--output",
                str(report),
            ]
        )
        if result != 0:
            raise ValueError("could not recompute the synthetic Form 4 comparison")
        packed = sec_form4_index_bundle.build_bundle(left, right, report, evidence)
        if packed["bundle_sha256"] != EVIDENCE_SHA256:
            raise ValueError("synthetic evidence differs from the pinned quickstart")

        data = BytesIO()
        with ZipFile(data, "w") as archive:
            archive.writestr(ZipInfo("README.md"), README)
            archive.writestr(ZipInfo("evidence.zip"), evidence.read_bytes())
            for name in FILES:
                archive.writestr(
                    ZipInfo(name), (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
                )
    _publish_new_file(output, data.getvalue())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build_starter(parser.parse_args().output)


if __name__ == "__main__":
    main()
