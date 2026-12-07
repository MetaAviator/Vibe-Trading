"""Package the frozen replay comparison and its standard-library verifier."""

import argparse
from io import BytesIO
from pathlib import Path
import stat
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from ..review_bundle import _publish_new_file
from .replay_run_demo import INPUTS, compare_demo


ROOT = Path(__file__).resolve().parents[3]
FILES = (
    "LICENSE",
    "NOTICE",
    "maintenance/journal/replay_thesis_evidence.py",
    "maintenance/journal/examples/replay_run_demo.py",
)
README = """# 复算两次合成回放 / Recompute two synthetic replays

解压后进入包含本 README 的目录，使用 Python 3.12。
Open a terminal in this extracted folder and use Python 3.12.

macOS / Linux

    python3.12 -BS -m maintenance.journal.examples.replay_run_demo

Windows PowerShell

    py -3.12 -BS -m maintenance.journal.examples.replay_run_demo

两次均以 45.70 USD 买入 45 股。次日开盘卖出已实现 38.25 USD，持仓按期末收盘价估值盈亏 72.00 USD。
Both runs buy 45 shares at 45.70 USD. Exiting realizes 38.25 USD; holding ends with 72.00 USD marked P/L.
期末估值与已实现盈亏相差 33.75 USD。费用与滑点均为零，所有数据均为合成。
Expect a 33.75 USD difference with zero simulated fees and slippage. All data is synthetic.

原始行情、锁定判断和两份复核在 maintenance/journal/examples/replay_run_demo_inputs/。
The same folder contains the original bars, locked decision and both reviews.
"""


def build_starter(output: Path) -> None:
    compare_demo()
    payload = BytesIO()
    with ZipFile(payload, "w") as archive:
        members = [("README.md", README.encode("utf-8"))]
        members.extend((name, (ROOT / name).read_bytes().replace(b"\r\n", b"\n")) for name in FILES)
        members.extend(
            ((INPUTS / name).relative_to(ROOT).as_posix(), (INPUTS / name).read_bytes())
            for name in ("decision.json", "snapshot.json", "manual.json", "hold.json")
        )
        for name, content in members:
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            info.compress_type = ZIP_STORED
            archive.writestr(info, content)
    _publish_new_file(output, payload.getvalue())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build_starter(parser.parse_args().output)


if __name__ == "__main__":
    main()
