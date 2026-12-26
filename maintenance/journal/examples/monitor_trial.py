"""Build a synthetic two-strategy paper monitor using the lifecycle demo."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from .lifecycle_trial import DATES, INTENT, SNAPSHOT, trial as lifecycle_trial
from ..strategy_card import digest, draft, encode, parse_intent
from ..strategy_history import initialize, write


def second_desk(path, *, include_complete=False):
    initialize(path)
    snapshot, calendar = encode(SNAPSHOT), encode(DATES)
    decision = parse_intent(INTENT, snapshot)
    card = encode(draft(decision, calendar, account_id="paper", portfolio_id="sample", strategy_id="beta"))
    version = digest(card)
    head = None
    seq = 0

    def act(action, note, **params):
        nonlocal head, seq
        seq += 1
        result = write(path, action, request=f"demo{seq}", actor="demo", note=note, head=head, **params)
        head = result["head"]

    act(
        "confirm",
        "确认模拟规则",
        version=version,
        files=dict(card=card, snapshot=snapshot, calendar=calendar),
    )
    for run, action, note in (
        ("daily", None, None),
        ("hold", "pause", "等待持仓复核"),
        ("stopped", "terminate", "结束本次演练"),
        ("failed", "fail", "演练故障，无法继续核验输入"),
    ):
        act("start", "启动独立模拟", run=run, version=version)
        act("step", "检查首个交易日", run=run)
        if action:
            act(action, note, run=run)
        else:
            act("step", "检查第二个交易日", run=run)
    if include_complete:
        act("start", "核对共享买入", run="settled", version=version)
        for day in DATES[1:]:
            act("step", f"检查交易日 {day}", run="settled")
    return head


def trial(root):
    alpha = lifecycle_trial(root)
    beta = second_desk(root / "beta")
    result = subprocess.check_output(
        [
            sys.executable,
            "-BS",
            "-m",
            "maintenance.journal.strategy_overview",
            root / "full/fills.csv",
            root / "full/allocations.json",
            "--as-of",
            "2026-01-08 23:59:59",
            "--time-zone",
            "UTC",
            "--opening-flat",
            "--lifecycle",
            root / "desk",
            "--lifecycle-head",
            alpha["head"],
            "--lifecycle",
            root / "beta",
            "--lifecycle-head",
            beta,
            "--output-html",
            root / "monitor.html",
        ]
    )
    return json.loads(result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    print(json.dumps(trial(parser.parse_args().directory), indent=2))
