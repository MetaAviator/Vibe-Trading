"""Package the frozen CSV source, report and standard-library lineage verifier."""

import argparse
from io import BytesIO
import json
from pathlib import Path
import stat
import tempfile
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from ..preflight_trades import preflight
from ..review_bundle import _publish_new_file, build_bundle
from ..verify_trade_lineage import verify_trade_lineage
from .csv_lineage_demo import BUNDLE_SHA256, INPUTS, SOURCE_SHA256


ROOT = Path(__file__).resolve().parents[3]
FILES = (
    "LICENSE",
    "NOTICE",
    "maintenance/journal/preflight_trades.py",
    "maintenance/journal/review_bundle.py",
    "maintenance/journal/review_receipt.py",
    "maintenance/journal/review_trades.py",
    "maintenance/journal/verify_trade_lineage.py",
    "maintenance/journal/examples/csv_lineage_demo.py",
)
README = """# 从原始 CSV 复算 FIFO / Trace FIFO to the original CSV

使用 Python 3.12，在解压后的 csv-lineage-starter 目录运行。全部交易与备注为合成数据。
Use Python 3.12 in the extracted csv-lineage-starter folder. All trades and notes are synthetic.

macOS / Linux

    python3.12 -BS -m maintenance.journal.examples.csv_lineage_demo

Windows PowerShell

    py -3.12 -BS -m maintenance.journal.examples.csv_lineage_demo

打开生成的 source-lineage.html。三段 FIFO 的净盈亏合计为 1.61 USD，费用合计为 0.39 USD。
Open source-lineage.html. Three FIFO matches add up to 1.61 USD net with total fees of 0.39 USD.

找到 S001。它在原始 CSV 的第 2–3 行，并分别配到卖出 S003、S004。页面列出四份文件的 SHA256。
Find S001 on original lines 2–3. It matches sales S003 and S004. The page lists four SHA256 digests.

原始导出、列映射及含报告的 ZIP 位于 maintenance/journal/examples/csv_lineage_demo_inputs/。
The original export, column map and review ZIP are under maintenance/journal/examples/csv_lineage_demo_inputs/.
重复运行时可在命令末尾加 --output-html other-name.html，使用新的文件名。
To rerun without replacing the previous result, add --output-html other-name.html.
"""


def _synthetic_export() -> tuple[bytes, bytes]:
    header, buy, *remaining = Path(__file__).with_name("synthetic_review_trades.csv").read_text(
        encoding="utf-8"
    ).splitlines()
    aliases = ("Fill Ref", "Local Time", "Ticker", "Direction", "Units", "Unit Price", "Gross Cash", "Fees Paid", "CCY")
    mapping = dict(zip(header.split(","), aliases, strict=True))
    source = "\ufeff" + ",".join(aliases) + ",Staff Notes\r\n" + buy + ',"合成备注\r\n只用于覆盖跨行解析"\r\n\r\n'
    source += "".join(trade + ",\r\n" for trade in remaining)
    return source.encode("utf-8"), (json.dumps(mapping, indent=2) + "\n").encode("utf-8")


def build_starter(output: Path) -> None:
    source, mapping = _synthetic_export()
    prepared, normalized = preflight(source, mapping)
    if prepared["status"] != "ready":
        raise ValueError("the synthetic export did not pass preflight")
    frozen_report = Path(__file__).with_name("csv_lineage_demo_report.json").read_bytes().replace(b"\r\n", b"\n")
    with tempfile.TemporaryDirectory(prefix="csv-lineage-starter-") as temporary:
        review_path = Path(temporary) / "review.zip"
        build_bundle(normalized, frozen_report, review_path, verify_fifo=True)
        bundle = review_path.read_bytes()
    verify_trade_lineage(
        source, bundle, mapping=mapping, expected_source_sha256=SOURCE_SHA256, expected_bundle_sha256=BUNDLE_SHA256,
    )

    prefix = INPUTS.relative_to(ROOT)
    members = {"README.md": README.encode("utf-8")}
    members.update((name, (ROOT / name).read_bytes().replace(b"\r\n", b"\n")) for name in FILES)
    members.update({
        (prefix / "original.csv").as_posix(): source,
        (prefix / "column-map.json").as_posix(): mapping,
        (prefix / "review.zip").as_posix(): bundle,
    })
    payload = BytesIO()
    with ZipFile(payload, "w") as archive:
        for name, body in members.items():
            info = ZipInfo("csv-lineage-starter/" + name)
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            info.compress_type = ZIP_STORED
            archive.writestr(info, body)
    _publish_new_file(output, payload.getvalue())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build_starter(parser.parse_args().output)


if __name__ == "__main__":
    main()
