"""Build either public archive for a synthetic two-stage decision-card exercise."""

import argparse
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import stat
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from ..replay_decision_card import review_card, template
from ..replay_thesis_evidence import _cents
from ..review_bundle import _publish_new_file


ROOT = Path(__file__).resolve().parents[3]
MODULES = (
    "LICENSE",
    "NOTICE",
    "maintenance/journal/replay_thesis_evidence.py",
    "maintenance/journal/replay_session_calendar.py",
    "maintenance/journal/replay_decision_card.py",
    "maintenance/journal/examples/decision_card_practice.py",
)
README = """# 在新案例试用下一次决定卡

这是 USD 合成日线练习。从打开本说明开始计时。使用 Python 3.12，进入本解压目录。
截至 {cutoff} 的参考收盘价是 {reference} USD，观察两日。
事前包附上预设的合成交易日历和摘要。日历仅列预期日期，不含观察行情。

## 写下计划

读这条练习笔记。判断有时会在第一日收盘失效，退出决定和下一日成交价属于两个时点。
将你准备验证的条件写进 card.json 的 source.takeaway，把笔记名称写进 source.reference。
合成练习的 source.seen_on 可以保留 null。请保持 decision.json 原样。

本例失效价为 {invalidation} USD。首日收盘小于或等于失效价且仍持仓时，计划为次日开盘退出。
按原计划继续时仍保留原模拟止损。先记清楚自己的条件和行动，再运行下面的命令。

    python3.12 -BS -m maintenance.journal.replay_decision_card fingerprint card.json decision.json

将 card_sha256 单独记下。有人主持时，可在收到下一份 ZIP 前把摘要交给主持人。

## 依次揭晓

取得配套的 {reveal}，保留为 ZIP。在同一目录运行，
路径指向下载文件，替换 CARD_SHA256 为刚刚记下的值。

    python3.12 -BS -m maintenance.journal.examples.decision_card_practice /path/to/{reveal} --expected-card-sha256 CARD_SHA256

Windows PowerShell 可将 python3.12 换成 py -3.12。
屏幕先出现第一日收盘价和持股数。键入 exit 申请退出，或输入 hold 继续，按回车后得到复核结果。

先确认 session_calendar.status 为 verified。日历未通过时不评价执行。
读 process.trigger_observed、process.adherence 和 simulated_pnl，说明条件是否触发、
做法是否遵守规则、金额属于已实现或估值。用 execution_ids 指向原始模拟成交。
记下完成时间、有无协助，以及你在输入选择前是否已见过完整行情。
标准输出可保存到本机。回访时可以只交耗时和完成情况。
"""


@dataclass(frozen=True)
class _Case:
    folder: str
    calendar: tuple[str, str, str]
    snapshot: dict
    invalidation_cents: int
    shares: int


_CASES = {
    "first": _Case(
        "decision-card-practice", ("2025-04-07", "2025-04-08", "2025-04-09"),
        {
            "symbol": "PRACTICE-APR", "source": "Synthetic April exercise", "snapshotId": "decision-card-practice-v1",
            "currency": "USD", "adjustment": "raw", "decisionDate": "2025-04-07", "stop": 56.70,
            "bars": [
                {"time": "2025-04-07", "open": 59.40, "high": 60.40, "low": 59.00, "close": 60.00, "volume": 1000},
                {"time": "2025-04-08", "open": 59.20, "high": 59.60, "low": 57.90, "close": 58.40, "volume": 1100},
                {"time": "2025-04-09", "open": 57.80, "high": 58.10, "low": 57.00, "close": 57.10, "volume": 1200},
            ],
        },
        invalidation_cents=5850, shares=40,
    ),
    "transfer": _Case(
        "decision-card-practice-transfer", ("2025-04-21", "2025-04-22", "2025-04-23"),
        {
            "symbol": "PRACTICE-APR-B", "source": "Synthetic April transfer exercise",
            "snapshotId": "decision-card-practice-transfer-v1",
            "currency": "USD", "adjustment": "raw", "decisionDate": "2025-04-21", "stop": 73.50,
            "bars": [
                {"time": "2025-04-21", "open": 76.60, "high": 77.50, "low": 76.20, "close": 77.00, "volume": 1000},
                {"time": "2025-04-22", "open": 76.70, "high": 77.10, "low": 75.90, "close": 76.40, "volume": 1100},
                {"time": "2025-04-23", "open": 77.50, "high": 77.80, "low": 74.95, "close": 75.20, "volume": 1200},
            ],
        },
        invalidation_cents=7600, shares=31,
    ),
}


def _json(value: dict | tuple[str, ...]) -> bytes:
    return (json.dumps(value, indent=2) + "\n").encode("utf-8")


def _zip(members: dict[str, bytes]) -> bytes:
    payload = BytesIO()
    with ZipFile(payload, "w") as archive:
        for name, body in members.items():
            entry = ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | 0o644) << 16
            entry.compress_type = ZIP_STORED
            archive.writestr(entry, body)
    return payload.getvalue()


def _exercise(case: _Case) -> tuple[bytes, bytes]:
    source = case.snapshot
    snapshot = _json(source)
    cutoff, first, last = source["bars"]
    first_date, last_date = first["time"], last["time"]
    reference_close = _cents(cutoff["close"])
    decision = _json({
        "schema_version": 3, "kind": "replay_thesis_decision", "case_id": source["symbol"], "currency": "USD",
        "source": {
            "kind": "local_snapshot", "label": source["source"], "snapshot_id": source["snapshotId"],
            "adjustment": "raw", "snapshot_sha256": sha256(snapshot).hexdigest(),
        },
        "cutoff": cutoff["time"], "reference_close_cents": reference_close, "decision": "long",
        "reason": "Synthetic exercise for a first-close decision rule",
        "direction": "up", "sessions": 2, "invalidation_cents": case.invalidation_cents, "trade_stop": source["stop"],
    })
    observations = [
        {"date": bar["time"], "open": bar["open"], "low": bar["low"], "close_cents": _cents(bar["close"])}
        for bar in (first, last)
    ]
    invalidated_on = next(
        (row["date"] for row in observations if row["close_cents"] <= case.invalidation_cents), None,
    )
    common = {
        "schema_version": 2, "kind": "replay_thesis_review", "decision_json": decision.decode("utf-8"),
        "observations": observations,
        "result": {"date": last_date, "direction_matched": observations[-1]["close_cents"] > reference_close,
                   "invalidated_on": invalidated_on},
    }
    buy = {"execution_id": f"BUY@{first_date}", "date": first_date, "side": "BUY",
           "price_cents": _cents(first["open"]), "shares": case.shares, "reason": "next_open"}
    sell = {"execution_id": f"SELL@{last_date}", "date": last_date, "side": "SELL",
            "price_cents": _cents(last["open"]), "shares": case.shares, "reason": "manual"}
    members = {
        "snapshot.json": snapshot,
        "first-session.json": _json({
            "date": first_date, "close_cents": observations[0]["close_cents"], "shares": case.shares,
        }),
        "exit.json": _json({**common, "simulation": {
            "exit_requested_on": first_date, "entry_rejected": False, "fills": [buy, sell],
            "shares_at_horizon": 0, "pnl_cents": str((sell["price_cents"] - buy["price_cents"]) * case.shares),
        }}),
        "hold.json": _json({**common, "simulation": {
            "exit_requested_on": None, "entry_rejected": False, "fills": [buy],
            "shares_at_horizon": case.shares,
            "pnl_cents": str((observations[-1]["close_cents"] - buy["price_cents"]) * case.shares),
        }}),
    }
    card = template(decision)
    card["source"].update(reference="Synthetic practice", takeaway="Check the exit after first close invalidation.")
    card_bytes = _json(card)
    digest = sha256(card_bytes).hexdigest()
    calendar = _json(case.calendar)
    for name in ("exit.json", "hold.json"):
        result = review_card(
            card_bytes, members[name], snapshot, expected_card_sha256=digest,
            session_calendar=calendar, expected_calendar_sha256=sha256(calendar).hexdigest(),
        )
        if result["session_calendar"]["status"] != "verified":
            raise ValueError("exercise does not match its planned session dates")
    return decision, _zip(members)


def build_practice(part: str, output: Path, *, case_name: str = "first") -> None:
    case = _CASES[case_name]
    decision, reveal = _exercise(case)
    if part == "reveal":
        _publish_new_file(output, reveal)
        return
    if part != "starter":
        raise ValueError("part must be starter or reveal")
    readme = README.format(
        cutoff=case.snapshot["decisionDate"], reference=f"{case.snapshot['bars'][0]['close']:.2f}",
        invalidation=f"{Decimal(case.invalidation_cents) / 100:.2f}", reveal=f"{case.folder}-reveal.zip",
    )
    calendar = _json(case.calendar)
    start = {
        "session-calendar.json": calendar,
        "session-calendar.sha256": (sha256(calendar).hexdigest() + "\n").encode("ascii"),
        "README.md": readme.encode("utf-8"),
        "decision.json": decision,
        "card.json": _json(template(decision)),
        "reveal.sha256": (sha256(reveal).hexdigest() + "\n").encode("ascii"),
    }
    start.update((name, (ROOT / name).read_bytes().replace(b"\r\n", b"\n")) for name in MODULES)
    _publish_new_file(output, _zip({f"{case.folder}/{name}": body for name, body in start.items()}))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("part", choices=("starter", "reveal"))
    parser.add_argument("output", type=Path)
    parser.add_argument("--case", choices=_CASES, default="first")
    args = parser.parse_args()
    build_practice(args.part, args.output, case_name=args.case)


if __name__ == "__main__":
    main()
