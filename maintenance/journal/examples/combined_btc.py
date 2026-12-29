"""Generate and verify the synthetic BTC side ledger over the current composite."""

import argparse
import json
from pathlib import Path
import sqlite3
import sys

from . import combined_stress
from .btc_trial import CASES, sample
from ..btc_receipt import render
from ..btc_reconcile import reconcile, require
from ..review_bundle import _read_bounded
from ..strategy_card import digest, encode

P3 = "baseline/baseline/baseline"
INPUTS = "4777424fe138beaeb11f19f0d9a35ff9e0d6214221f9196e7cb0a213c7278af6"


def _trace(key, doc, result, prior):
    entries = {}
    for i, item in enumerate(doc["book"]["entries"]):
        tid = item["id"]
        source = "orbit-" + tid
        refs = {}
        for name, node in result["nodes"].items():
            base = "/nodes/" + name
            row = node["rows"].get(tid, {})
            header = None
            if row.get("depth"):
                n = len(doc["nodes"][name]["headers"]) - row["depth"]
                header = f"{base}/headers/{n}"
            refs[name] = dict(
                receipt=f"{base}/receipts/{i}" if row else None,
                header=header,
                link=f"{key}.html#{name}-{tid}",
                result=f"{base}/rows/{tid}" if row else None,
            )
        entries[tid] = dict(
            book=f"/book/entries/{i}",
            txid=item["txid"],
            nodes=refs,
            template=f"{P3}/index.html#trade-{source}",
            statement=f'{P3}/{prior[source]["statement"]}',
        )
    return dict(
        sha256=result["sha256"],
        valid=result["valid"],
        issues=result["issues"],
        entries=entries,
        raw=f"{key}.input.json",
        report=f"{key}.json",
        balance=f"{key}.html#balance",
        scans={
            n: dict(opening=f"/nodes/{n}/opening", closing=f"/nodes/{n}/closing", link=f"{key}.html#chain-{n}")
            for n, node in result["nodes"].items()
            if node["rows"]
        },
    )


def _reports(root):
    parent = root / P3
    market = json.loads(_read_bounded(parent / "index/market.json"))
    prior = json.loads(_read_bounded(parent / "trace.json"))["fills"]
    fills = {row["id"]: row for row in market["fills"]}
    require(market["scope"]["account"] == "demo" and market["complete"])
    files, traces = {}, {}
    for case in CASES:
        doc = sample(case, fills, market["scope"]["as_of"])
        raw = encode(doc)
        result = reconcile(raw, digest(raw))
        require(result["valid"] == (case == "index"))
        traces[case] = _trace(case, doc, result, prior)
        files[case + ".input.json"] = raw
        files[case + ".json"] = encode(result)
        files[case + ".html"] = render(case, CASES, doc, result, traces[case])
    require(digest(encode({k: v["sha256"] for k, v in traces.items()})) == INPUTS)
    files["trace.json"] = encode(traces)
    return files


def _check(root, baseline, expected):
    require({p.name for p in root.iterdir()} == expected.keys() | {"baseline"})
    files = {"baseline/" + k: v for k, v in baseline["files"].items()}
    for name, raw in expected.items():
        path = root / name
        if path.is_symlink() or not path.is_file() or _read_bounded(path) != raw:
            raise ValueError(f"BTC evidence differs from replay: {name}")
        files[name] = digest(raw)
    return dict(stress_sha256=baseline["stress_sha256"], btc_sha256=digest(encode(files)), files=files)


def trial(root: Path):
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    baseline = combined_stress.trial(root / "baseline")
    expected = _reports(root)
    for name, raw in expected.items():
        with (root / name).open("xb") as out:
            out.write(raw)
    return _check(root, baseline, expected)


def verify(root: Path):
    require(not (root / "baseline").is_symlink())
    baseline = combined_stress.verify(root / "baseline")
    return _check(root, baseline, _reports(root))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--verify", action="store_true", help="verify without changing the supplied evidence")
    args = parser.parse_args()
    try:
        result = (verify if args.verify else trial)(args.directory)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        print(f"BTC trial: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
