"""Exercise the public CLI in separate processes with synthetic data only."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

INTENT = (
    "AAA 在 2026-01-05 收盘后看涨，次日开盘做多，观察 3 个交易日，收盘不高于 99.00 美元失效，止损 98.00 美元"
)
DATES = ["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08"]
SNAPSHOT = dict(
    symbol="AAA",
    source="Synthetic USD daily",
    snapshotId="fixture-1",
    adjustment="raw",
    currency="USD",
    decisionDate=DATES[0],
    stop=98,
    bars=[
        dict(time=day, open=o, low=low, close=close, high=max(o, close) + 1, volume=5000)
        for day, (o, low, close) in zip(
            DATES, [(100, 99, 100), (100, 99, 101), (101, 99, 100), (97, 96, 97)], strict=True
        )
    ],
)


def cli(*args):
    data = subprocess.check_output(
        [sys.executable, "-BS", "-m", "maintenance.journal.strategy_lifecycle", *args]
    )
    return json.loads(data)


def trial(root: Path, *, reviewed=None):
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    db = root / "desk"
    snapshot = root / "market.json"
    calendar = root / "calendar.json"
    snapshot.write_text(json.dumps(SNAPSHOT), encoding="utf-8")
    calendar.write_text(json.dumps(DATES), encoding="utf-8")
    inputs = ["--snapshot", snapshot, "--calendar", calendar]
    head = cli("init", db)["head"]
    count = 0

    def act(action, note, *args):
        nonlocal count, head
        count += 1
        flags = ["--head", head] if head else []
        response = cli(
            action, db, "--actor", "demo", "--note", note, "--request", f"op{count}", *flags, *args
        )
        head = response["head"]

    def confirm(name, text, expected=None):
        card = root / name
        info = cli(
            "draft",
            "--intent",
            text,
            "--strategy",
            "alpha",
            "--portfolio",
            "sample",
            "--account",
            "paper",
            "--output",
            card,
            *inputs,
        )
        version = info["version"]
        note = "演练确认规则"
        if expected is not None:
            if version != expected["version"]:
                raise ValueError("draft differs from independently reviewed version")
            note += " · 风险复核 " + expected["review_sha256"]
        act("confirm", note, "--card", card, "--version", version, *inputs)
        return version

    first = confirm("first.json", INTENT)
    a = ["--run", "early"]
    act("start", "开始首轮", *a, "--version", first)
    act("step", "观察首日", *a)
    act("pause", "检查持仓", *a)
    text = reviewed["intent"] if reviewed else INTENT.replace("99.00", "99.50")
    second = confirm("second.json", text, reviewed)
    act("terminate", "保留持仓记录", *a)
    act("archive", "归档提前终止的任务", *a)
    act("retire", "停用旧版", "--version", first)
    b = ["--run", "full"]
    act("start", "使用新版", *b, "--version", second)
    act("step", "观察首日", *b)
    act("pause", "暂停检查", *b)
    act("resume", "从下个交易日继续", *b)
    act("step", "观察第二日", *b)
    act("step", "观察最后一日", *b)
    act("archive", "归档完整回放", *b)
    for run in ("early", "full"):
        cli(
            "show",
            db,
            "--head",
            head,
            "--run",
            run,
            "--export",
            root / run,
            "--output-html",
            root / (run + ".html"),
        )
    return cli("status", db, "--head", head)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    print(json.dumps(trial(parser.parse_args().directory), indent=2))
