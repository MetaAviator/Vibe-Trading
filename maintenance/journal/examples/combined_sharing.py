"""Reconcile three isolated grants with the verified trader brief, offline."""

import argparse
from fractions import Fraction
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

from . import combined_market, sharing_trial
from ..review_bundle import _read_bounded
from ..share_matrix import render
from ..share_snapshot import METRICS
from ..strategy_card import digest, encode

# Canonical digest of the eight original receipts, including the redacted HTML.
FIXED_RECEIPTS = "4574b915bab13ac04ccb300aa6a30a44408baa28fe3e822343376c265805d089"
COPIES = ("alpha2", "beta1", "alpha1")
BRIEF = "market/scope/venue/brief/index"


def _match(history, audit, raw, folder):
    receipt = json.loads(raw)
    snap = receipt["snapshot"]
    version = snap["strategy"] + "@" + snap["version"]
    issued, access = receipt["issued"], receipt["access"]
    grant = audit["events"][issued - 1]
    request = grant["request"]
    read = audit["events"][access - 1]
    trace = audit["traces"][str(issued)]
    if not (
        grant["action"] == "grant"
        and read["action"] == "read"
        and grant["decision"] == read["decision"] == "allowed"
        and read["issued"] == issued
        and read["actor"] == request["recipient"]
        and all(request[k] == read["request"][k] == snap[k] for k in ("strategy", "version"))
        and request["starts"] <= read["at"] < request["expires"]
        and digest(raw) == read["result_sha256"]
        and digest(encode(snap)) == grant["snapshot_sha256"]
        and digest(encode(trace)) == grant["trace_sha256"]
        and trace["source_sha256"] == history["source_sha256"]
        and trace["allocations_sha256"] == history["manifest_sha256"]
    ):
        raise ValueError("grant, receipt or brief source mismatch")
    periods = history["versions"][version]
    records = {}
    originals = {f["line"]: f for f in history["fills"]}
    for sample_id, sample in snap["samples"].items():
        lines = []
        for item in sample["fills"]:
            ref = item["ref"]
            proof = trace["evidence"][ref]
            fill = proof["fill"]
            line = fill["line"]
            lines.append(line)
            original = originals[line]
            index = fill["allocation_index"]
            (link,) = [a for a in original["links"] if a["index"] == index]
            if not (
                proof["sample"] == sample_id
                and proof["raw"] == original["raw"]
                and original["id"] == link["execution_id"] == fill["id"]
                and link["strategy_id"] + "@" + link["version"] == version
                and all(link[k] == fill[k] for k in ("decision_id", "order_id", "run_id", "quantity"))
                and item["side"] == fill["side"] == original["side"]
                and Fraction(item["fee_exact"])
                == Fraction(fill["fee"])
                == Fraction(original["fee"]) * Fraction(link["quantity"]) / Fraction(original["quantity"])
            ):
                raise ValueError("wrong version, source or allocated fee")
            records[ref] = dict(
                sample=sample_id, line=line, allocation=index, execution=fill["id"], fee=item["fee_exact"]
            )
        (cycle,) = [
            c
            for c in history["cycles"]
            if dict(strategy=version, lines=lines, net_usd=sample["net_usd"]) in c["portions"]
        ]
        for item in sample["fills"]:
            records[item["ref"]]["cycle"] = cycle["lines"][0]
    for period, window in snap["windows"].items():
        selected = [records[f["ref"]]["line"] for sid in window["samples"] for f in snap["samples"][sid]["fills"]]
        if periods[period]["lines"] != selected or any(periods[period][k] != window[k] for k in METRICS):
            raise ValueError("brief window membership or performance differs")
    return dict(
        folder=folder,
        version=version,
        issued=issued,
        access=access,
        recipient=read["actor"],
        as_of=snap["as_of"],
        start=snap["start_date"],
        windows=snap["windows"],
        records=records,
    )


def _reports(root):
    brief = json.loads(_read_bounded(root / (BRIEF + ".json")))
    with TemporaryDirectory() as tmp:
        folder = Path(tmp) / "sharing"
        sharing_trial.trial(folder, verbose=False)
        files = {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.glob("*/*")}
    if digest(encode({k: digest(v) for k, v in files.items()})) != FIXED_RECEIPTS:
        raise ValueError("original sharing receipts changed")
    audit = json.loads(files["owner/index.json"])
    history = brief["history"]
    if history["coverage"]["status"] != "complete":
        raise ValueError("incomplete attribution")
    copies = [_match(history, audit, files[f"{name}/index.json"], name) for name in COPIES]
    seen = [r["allocation"] for c in copies for r in c["records"].values()]
    expected = [link["index"] for fill in history["fills"] for link in fill["links"]]
    if sorted(seen) != sorted(expected) or len(set(seen)) != len(seen):
        raise ValueError("missing or repeated allocation")
    matrix = dict(
        brief_as_of=brief["risk"]["as_of"],
        brief_start=history["recent_start"],
        copies=copies,
        audit_head=audit["head"],
        events=audit["events"],
    )
    files["index.json"] = encode(matrix) + b"\n"
    files["index.html"] = render(matrix, BRIEF + ".html")
    return files


def _check(root, baseline, expected):
    files = {"market/" + k: v for k, v in baseline["files"].items()}
    if {p.name for p in root.iterdir()} != {"market", "index.html", "index.json", "owner", *COPIES}:
        raise ValueError("missing or extra sharing evidence")
    for name in ("owner", *COPIES):
        folder = root / name
        if folder.is_symlink() or {p.name for p in folder.iterdir()} != {"index.html", "index.json"}:
            raise ValueError("unexpected receipt contents")
    for name, raw in expected.items():
        path = root / name
        if path.is_symlink() or _read_bounded(path) != raw:
            raise ValueError(f"sharing evidence differs from replay: {name}")
        files[name] = digest(raw)
    return dict(market_sha256=baseline["market_sha256"], sharing_sha256=digest(encode(files)), files=files)


def verify(root: Path):
    baseline = combined_market.verify(root / "market")
    return _check(root, baseline, _reports(root))


def trial(root: Path):
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    baseline = combined_market.trial(root / "market")
    expected = _reports(root)
    for name, raw in expected.items():
        path = root / name
        path.parent.mkdir(mode=0o700, exist_ok=True)
        path.write_bytes(raw)
    return _check(root, baseline, expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--verify", action="store_true", help="recompute without updating existing evidence")
    args = parser.parse_args()
    try:
        result = (verify if args.verify else trial)(args.directory)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        print(f"sharing trial: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
