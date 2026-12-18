"""Reproduce five cross-market comparisons with the existing three-venue simulation."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from ..cross_market import _compare
from ..cross_market_receipt import render
from ..strategy_card import encode
from .scope_trial import _demo

CASES = dict(index="完整对照", missing="缺汇率", late="汇率晚到", stale="汇率过期", gap="缺期末行情")


def sample(case):
    raw = Path(__file__).with_name("cross_market.csv").read_bytes()
    if case == "missing":
        return b"".join(line for line in raw.splitlines(keepends=True) if not line.startswith(b"F1,"))
    if case == "late":
        return raw.replace(b"2026-01-31T23:50:02Z", b"2026-02-01T00:00:01Z")
    if case == "stale":
        return raw.replace(b"2026-01-31T23:50", b"2026-01-30T23:50")
    if case == "gap":
        return raw.replace(b"2026-01-31T23:00:02Z,39", b"2026-02-01T00:00:01Z,39")
    if case != "index":
        raise ValueError("unknown case")
    return raw


def trial(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    with TemporaryDirectory() as tmp:
        ledger = _demo(Path(tmp) / "desk", "identity")
        for case in CASES:
            data = _compare(ledger, sample(case))
            (root / f"{case}.json").write_bytes(encode(data) + b"\n")
            (root / f"{case}.html").write_bytes(render(data, case, CASES))
            print(case, data["counts"]["visible"], data["visible_fees"], data["combined"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    trial(parser.parse_args().directory)
