"""Run an offline missing-allocation exercise with separate CLI calls and local test roles."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

EXAMPLES = Path(__file__).resolve().parent


def trial(root: Path) -> dict:
    cli = [sys.executable, "-BS", "-m", "maintenance.journal.exception_cases"]
    subprocess.run([*cli, "init", str(root)], check=True, stdout=subprocess.DEVNULL)
    csv = EXAMPLES / "strategy_fills.csv"
    full = EXAMPLES / "strategy_allocations.json"
    doc = json.loads(full.read_bytes())
    doc["allocations"].pop()
    gap = root / "missing.json"
    gap.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    head = None

    def step(action, actor, *args):
        nonlocal head
        cmd = [*cli, action, str(root), "allocation-01", "--key", str(root / "keys" / (actor + ".key"))]
        if head:
            cmd.extend(["--head", head])
        if action != "show":
            cmd.extend(["--request", action])
        result = json.loads(subprocess.check_output([*cmd, *map(str, args)]))
        head = result["state"]["head"]
        return result

    step(
        "open",
        "lead",
        "--kind",
        "allocation",
        "--source",
        csv,
        "--source-sha256",
        sha256(csv.read_bytes()).hexdigest(),
        "--evidence",
        gap,
        "--as-of",
        "2026-01-31 15:00:00",
        "--time-zone",
        "UTC",
        "--note",
        "F05 缺少一股分配记录",
    )
    step("assign", "lead", "--owner", "ops", "--note", "由交易运营核对原订单与成交分配")
    step("submit", "ops", "--evidence", full, "--note", "补入 O05 对应 Beta 的一股分配")
    step("approve", "check", "--minutes", 30, "--note", "重新计算后五条成交均已分配，持仓与费用相符")
    step("close", "lead", "--note", "核对当前版本和独立审批，关闭本次差异")
    result = step("show", "check", "--output-html", root / "case.html", "--export", root / "evidence")
    if (
        result["state"]["status"] != "closed"
        or (root / "evidence/v2-evidence").read_bytes() != full.read_bytes()
    ):
        raise ValueError("case trial failed")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("new_directory", type=Path)
    args = parser.parse_args()
    print(json.dumps(trial(args.new_directory), indent=2))
