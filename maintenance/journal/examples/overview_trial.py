"""Generate two offline views of the same synthetic trades, before and after review."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from ..case_store import initialize, process
from ..strategy_card import digest

EXAMPLES = Path(__file__).resolve().parent
OPTIONS = dict(as_of="2026-01-31 15:00:00", time_zone="UTC")


def trial(root: Path, *, pause=False):
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    desk = root / "desk"
    initialize(desk)
    csv = EXAMPLES / "strategy_fills.csv"
    full = EXAMPLES / "strategy_allocations.json"
    source = csv.read_bytes()
    doc = json.loads(full.read_bytes())
    doc["allocations"].pop()
    missing = root / "missing.json"
    missing.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    head = None

    def key(actor):
        return desk / "keys" / (actor + ".key")

    def act(actor, action, note, **kwargs):
        nonlocal head
        result = process(
            desk,
            key(actor).read_bytes(),
            "allocation-01",
            action,
            request=action,
            note=note,
            head=head,
            **kwargs,
        )
        head = result["applied_head"]

    def export(manifest, name):
        subprocess.run(
            [
                sys.executable,
                "-BS",
                "-m",
                "maintenance.journal.strategy_overview",
                str(csv),
                str(manifest),
                "--opening-flat",
                "--as-of",
                OPTIONS["as_of"],
                "--time-zone",
                "UTC",
                "--desk",
                str(desk),
                "--key",
                str(key("check")),
                "--case-id",
                "allocation-01",
                "--head",
                head,
                "--output-html",
                str(root / (name + ".html")),
            ],
            check=True,
        )

    act(
        "lead",
        "open",
        "F05 卖出两股，清单只分配一股",
        args=dict(kind="allocation", options=OPTIONS, source_sha256=digest(source)),
        objects=dict(source=source, evidence=missing.read_bytes()),
    )
    act("lead", "assign", "由交易运营核对原始订单", args=dict(owner="ops"))
    export(missing, "gap")
    if pause:
        return
    act("ops", "submit", "按 O05 补交 Beta 的一股分配", objects=dict(evidence=full.read_bytes()))
    act("check", "approve", "复算成交、现金、费用及持仓后确认分配", args=dict(minutes=30))
    act("lead", "close", "核对最新版本与审批时效后关闭")
    export(full, "overview")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("new_directory", type=Path)
    parser.add_argument(
        "--pause", action="store_true", help="Leave the local case assigned for hands-on correction"
    )
    args = parser.parse_args()
    trial(args.new_directory, pause=args.pause)
