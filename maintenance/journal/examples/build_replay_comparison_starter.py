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
    "maintenance/journal/replay_session_calendar.py",
    "maintenance/journal/examples/replay_run_demo.py",
    "maintenance/journal/examples/replay_run_report.py",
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

合成交易日历、原始行情、锁定判断和两份复核在 maintenance/journal/examples/replay_run_demo_inputs/。
The same folder contains the synthetic session calendar, original bars, locked decision and both reviews.

## 分享离线报告 / Share an offline report

在解压目录生成中文 HTML，可离线打开和打印。
Generate a Chinese-language HTML report in the extracted folder to open offline or print.

macOS / Linux

    python3.12 -BS -m maintenance.journal.examples.replay_run_demo --report > replay-comparison.html

Windows PowerShell

    cmd /c "py -3.12 -BS -m maintenance.journal.examples.replay_run_demo --report > replay-comparison.html"

报告记录改变的条件、成交 ID、两个盈亏口径和五个证据文件的 SHA256。分享时可附上同一试用包供接收者复算。
The report gives the changed condition, execution IDs, both P/L definitions and five evidence hashes. Share the same starter ZIP so the recipient can recompute it.

## 在 Web 核对 / Check the runs in the Web app

可在解压目录生成供判断历史打开的两份 JSON。
Generate the two JSON files for Judgment history from the extracted folder.

macOS / Linux

    python3.12 -BS -m maintenance.journal.examples.replay_run_demo --summary manual > manual-summary.json
    python3.12 -BS -m maintenance.journal.examples.replay_run_demo --summary hold > hold-summary.json

Windows PowerShell

    cmd /c "py -3.12 -BS -m maintenance.journal.examples.replay_run_demo --summary manual > manual-summary.json"
    cmd /c "py -3.12 -BS -m maintenance.journal.examples.replay_run_demo --summary hold > hold-summary.json"

在支持日历核验与退出对照的 Rix Journal Lab Web 中，导入上述目录的 snapshot.json。
In a Rix Journal Lab Web build with calendar checks and exit comparison, import snapshot.json from that folder.

两轮均填写判断理由 Synthetic replay comparison、方向上涨、观察交易日数 2 和失效价 45.00 USD。
For both runs, set the reason to Synthetic replay comparison, direction to up, observation sessions to 2 and invalidation to 45.00 USD.

1. 模拟做多，推进一天，下单退出，再推进一天，保存复核到历史。
   Go long, advance one session, queue exit, advance one more session and save the review to history.
2. 重新开始并填写相同判断，模拟做多，推进两天，保存复核到历史。
   Restart, enter the same thesis, go long, advance two sessions and save the review to history.
3. 在判断历史打开两条复核的运行摘要。将 manual-summary.json 导入有 SELL@2025-03-14 的条目，
   将 hold-summary.json 导入持仓条目。按提前退出、持有的顺序加入对照，核对 33.75 USD。
   In Judgment history, open Replay run summary for both runs. Import manual-summary.json into the
   entry with SELL@2025-03-14 and hold-summary.json into the held run. Add them in that order and check 33.75 USD.
"""


def build_starter(output: Path) -> None:
    compare_demo()
    payload = BytesIO()
    with ZipFile(payload, "w") as archive:
        members = [("README.md", README.encode("utf-8"))]
        members.extend((name, (ROOT / name).read_bytes().replace(b"\r\n", b"\n")) for name in FILES)
        members.extend(
            ((INPUTS / name).relative_to(ROOT).as_posix(), (INPUTS / name).read_bytes())
            for name in ("decision.json", "snapshot.json", "session-calendar.json", "manual.json", "hold.json")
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
