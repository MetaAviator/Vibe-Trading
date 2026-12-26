"""AAA execution comparison with separate synthetic paper fills and an allocation review."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from ..case_store import initialize, process
from ..strategy_card import digest, encode
from .monitor_trial import trial as monitor_trial

OPTIONS = dict(as_of="2026-01-08 23:59:59", time_zone="UTC")
OBSERVED = b"""execution_id,datetime,symbol,side,quantity,price,amount,fee,currency
A01,2026-01-06 14:30:00,AAA,buy,50,100.00,5000.00,0,USD
A02,2026-01-08 14:30:00,AAA,sell,20,97.00,1940.00,0.20,USD
A03,2026-01-08 14:30:01,AAA,sell,25,96.64,2416.00,0.25,USD
"""


def trial(root: Path):
    original = monitor_trial(root)
    doc = json.loads((root / "full/allocations.json").read_bytes())
    entry, stop = doc["allocations"]
    doc["allocations"] = [
        dict(entry, execution_id="A01", order_id="entry"),
        dict(stop, execution_id="A02", order_id="stop", quantity="20"),
        dict(stop, execution_id="A03", order_id="stop", quantity="25"),
    ]
    return review_observed(root, original, OBSERVED, doc)


def review_observed(root, original, observed, doc, *, alpha=None, final_name="deviation"):
    doc["source_sha256"] = digest(observed)
    full = encode(doc)
    missing = encode(dict(doc, allocations=[a for a in doc["allocations"] if a["execution_id"] != "A03"]))
    source = root / "observed.csv"
    source.write_bytes(observed)
    desk = root / "review"
    initialize(desk)
    head = None

    def key(user):
        return desk / "keys" / f"{user}.key"

    def act(user, action, note, **options):
        nonlocal head
        result = process(
            desk,
            key(user).read_bytes(),
            "allocation-aaa",
            action,
            request=action,
            note=note,
            head=head,
            **options,
        )
        head = result["applied_head"]

    def export(name, payload):
        evidence = root / f"{name}.json"
        evidence.write_bytes(payload)
        result = subprocess.check_output(
            [
                sys.executable,
                "-BS",
                "-m",
                "maintenance.journal.strategy_overview",
                source,
                evidence,
                "--opening-flat",
                "--time-zone",
                "UTC",
                "--as-of",
                OPTIONS["as_of"],
                "--lifecycle",
                alpha or root / "desk",
                "--lifecycle-head",
                original["lifecycle_heads"]["alpha"],
                "--lifecycle",
                root / "beta",
                "--lifecycle-head",
                original["lifecycle_heads"]["beta"],
                "--desk",
                desk,
                "--key",
                key("check"),
                "--case-id",
                "allocation-aaa",
                "--head",
                head,
                "--output-html",
                root / f"{final_name if name == 'deviation' else name}.html",
            ]
        )
        return json.loads(result)

    act(
        "lead",
        "open",
        "AAA 止损订单的第二笔成交 A03 缺少分配",
        args=dict(kind="allocation", options=OPTIONS, source_sha256=digest(observed)),
        objects=dict(source=observed, evidence=missing),
    )
    act("lead", "assign", "核对止损订单与原始成交", args=dict(owner="ops"))
    gap = export("gap", missing)
    act("ops", "submit", "按止损订单补交 A03 的 25 股分配", objects=dict(evidence=full))
    act("check", "approve", "已复核分配。本笔止损订单卖出合计 45 股，保留执行差异。", args=dict(minutes=30))
    act("lead", "close", "仅关闭分配案件，未豁免执行偏离")
    return dict(baseline=original, gap=gap, comparison=export("deviation", full))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    print(json.dumps(trial(parser.parse_args().directory), indent=2))
