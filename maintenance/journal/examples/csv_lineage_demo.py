"""Verify the frozen synthetic export and write its offline lineage receipt."""

import argparse
from pathlib import Path

from ..verify_trade_lineage import main as verify_lineage


INPUTS = Path(__file__).resolve().with_name("csv_lineage_demo_inputs")
SOURCE_SHA256 = "7ab320fe0af4137058b8649487a63bb7dce114d95ec1414434237fb0bd68285b"
BUNDLE_SHA256 = "f3ed5c5800d9ca7aaf706326f183728aefc108787e41b327c736e833c784a4d6"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-html", type=Path, default=Path("source-lineage.html"))
    args = parser.parse_args()
    return verify_lineage([
        str(INPUTS / "original.csv"), str(INPUTS / "review.zip"),
        "--map", str(INPUTS / "column-map.json"),
        "--expected-source-sha256", SOURCE_SHA256, "--expected-bundle-sha256", BUNDLE_SHA256,
        "--output-html", str(args.output_html),
    ])


if __name__ == "__main__":
    raise SystemExit(main())
