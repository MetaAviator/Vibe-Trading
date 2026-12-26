"""Rehearse a missing stop allocation, restoring the original run under separate local roles."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from .lifecycle_trial import cli, trial
from ..strategy_card import encode


def review_trial(root: Path, *, reviewed=None) -> dict:
    status = trial(root, reviewed=reviewed)
    desk = root / "cases"
    full = root / "full" / "allocations.json"
    manifest = json.loads(full.read_bytes())
    missing = manifest["allocations"].pop()
    gap = root / "gap.json"
    gap.write_bytes(encode(manifest))
    case = "missing-stop"
    command = [sys.executable, "-BS", "-m", "maintenance.journal.exception_cases"]
    subprocess.run([*command, "init", desk], check=True, stdout=subprocess.DEVNULL)

    def key(actor):
        return desk / "keys" / (actor + ".key")

    opened = cli(
        "open-case", root / "desk", "--head", status["head"], "--run", "full",
        "--desk", desk, "--key", key("lead"), "--case-id", case,
        "--request", "open", "--note", "模拟止损成交缺少归因", "--evidence", gap,
    )
    head = opened["state"]["head"]

    def act(actor, action, *args):
        nonlocal head
        flags = ["--request", action] if action != "show" else []
        record = json.loads(subprocess.check_output([
            *command, action, desk, case, "--key", key(actor), "--head", head, *flags, *args
        ]))
        head = record["state"]["head"]
        return record

    act("lead", "assign", "--owner", "ops", "--note", "核对模拟运行与原始成交")
    act("ops", "submit", "--evidence", full, "--note", "补回原运行的止损卖出分配")
    pending = act("check", "show")
    if (missing["execution_id"] != "full.2" or pending["state"]["status"] != "pending"
            or pending["performance"]["v2"] != json.loads((root / "full/attribution.json").read_bytes())):
        raise ValueError("unexpected paper run or recomputed performance")
    act("check", "approve", "--minutes", "15", "--note", "复算成交及双窗绩效与确认版本一致")
    act("lead", "close", "--note", "核对审批覆盖当前补件并关闭")
    return act("check", "show", "--export", root / "evidence", "--output-html", root / "review.html")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    print(json.dumps(review_trial(args.directory), indent=2))
