"""Reconcile a governed AAA run and a shared entry with separate synthetic executions."""

import argparse
import json
from pathlib import Path

from .deviation_trial import OBSERVED, OPTIONS, review_observed
from .monitor_trial import second_desk
from ..agent_governance import exercise
from ..overview_receipt import render
from ..review_verifier import portable
from ..strategy_card import digest, encode
from ..strategy_history import read
from ..strategy_overview import build
from ..strategy_review import export_bundle, verify_bundle


def trial(root: Path):
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    governance = exercise(root / "governance")
    paper = root / "governance/paper"
    heads = dict(
        alpha=governance["outcome"]["strategy_run"]["history_head"],
        beta=second_desk(root / "beta", include_complete=True),
    )
    common = dict(
        **OPTIONS,
        opening_flat=True,
        lifecycle=[paper / "desk", root / "beta"],
        lifecycle_head=list(heads.values()),
    )
    # Keep the original, fully closed run and its own case separate from the split stop.
    baseline = build(
        (paper / "full/fills.csv").read_bytes(),
        (paper / "full/allocations.json").read_bytes(),
        **common,
        desk=paper / "cases",
        key=(paper / "cases/keys/check.key").read_bytes(),
        case_id=governance["outcome"]["case_id"],
        head=governance["outcome"]["case_head"],
    )
    (root / "baseline.html").write_bytes(render(baseline))
    alpha = json.loads((paper / "full/allocations.json").read_bytes())
    _, files = read(root / "beta", heads["beta"]).report("settled")
    beta = json.loads(files["allocations.json"])
    # A01 is a single order allocated equally. Only Alpha splits its stop.
    observed = OBSERVED.replace(b"buy,50,100.00,5000.00", b"buy,100,100.00,10000.00")
    observed += b"A04,2026-01-08 14:30:02,AAA,sell,50,97.00,4850.00,0,USD\n"
    entry, stop = alpha["allocations"]
    second_entry, second_stop = beta["allocations"]
    doc = dict(
        alpha,
        runs=alpha["runs"] + beta["runs"],
        allocations=[
            dict(entry, execution_id="A01", order_id="entry"),
            dict(second_entry, execution_id="A01", order_id="entry"),
            dict(stop, execution_id="A02", order_id="stop", quantity="20"),
            dict(stop, execution_id="A03", order_id="stop", quantity="25"),
            dict(second_stop, execution_id="A04", order_id="second-stop"),
        ],
    )
    original = dict(
        lifecycle_heads=heads, deviation=baseline["deviation"]["counts"], head=baseline["record"]["state"]["head"]
    )
    result = review_observed(root, original, observed, doc, alpha=paper / "desk", final_name="index")
    desk = root / "review"
    latest = result["comparison"]
    evidence = dict(
        **common,
        desk=desk,
        key=(desk / "keys/check.key").read_bytes(),
        case_id="allocation-aaa",
        head=latest["head"],
        expected_manifest_sha256=latest["manifest_sha256"],
    )
    manifest = (root / "deviation.json").read_bytes()
    view = build(observed, manifest, **evidence)
    (root / "case.json").write_bytes(encode(view["record"]))
    bundle = export_bundle(observed, manifest, **evidence)
    redacted = verify_bundle(bundle, digest(bundle))
    (root / "review.zip").write_bytes(bundle)
    (root / "verify.pyz").write_bytes(portable())
    (root / "review.html").write_bytes(render(dict(redacted, bundle_sha256=digest(bundle), pinned=True)))
    result["sha256"] = {
        name: digest((root / name).read_bytes())
        for name in (
            "baseline.html",
            "gap.html",
            "index.html",
            "case.json",
            "review.zip",
            "review.html",
            "verify.pyz",
        )
    }
    (root / "summary.json").write_bytes(encode(result))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    print(json.dumps(trial(parser.parse_args().directory), indent=2))
