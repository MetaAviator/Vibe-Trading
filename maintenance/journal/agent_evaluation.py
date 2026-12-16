"""Versioned synthetic Agent evaluations. Local files only, optional SDK loopback."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .a2a_analysis import pack, PROFILES
from .evaluation_run import collect
from .evaluation_score import compare, score
from .evaluation_suite import suite, suite_id, tasks
from .evaluation_receipt import render
from .replay_thesis_evidence import _MAX_BYTES, _read_object
from .review_bundle import _publish_new_file
from .strategy_card import encode, digest


def _load(path):
    with path.open("rb") as f:
        raw = f.read(_MAX_BYTES + 1)
    return _read_object(raw, "evaluation")


def _capture(path, expected):
    obj = _load(path)
    if digest(encode(obj)) != expected:
        raise ValueError("capture digest mismatch")
    return obj


def execute(args):
    if args.command == "pack":
        raw = pack(args.scope, args.directory, _load(args.options))
        _publish_new_file(args.output, raw)
        return dict(scope=args.scope, expectedSha256=digest(raw))
    if args.command == "suite":
        pinned = suite_id()
        args.directory.mkdir(mode=0o700, parents=True, exist_ok=False)
        for t in tasks():
            _publish_new_file(args.directory / (t.name + ".json"), t.raw)
        _publish_new_file(args.directory / "suite.json", encode(suite()))
        return dict(suite_sha256=pinned, tasks=len(tasks()))
    if args.command == "compare":
        result = compare(_capture(args.left, args.left_sha256), _capture(args.right, args.right_sha256))
        _publish_new_file(args.output, encode(result))
        return dict(
            before=result["before"]["gate"],
            after=result["after"]["gate"],
            changes=[t["id"] for t in result["changes"]],
            candidate_changes=result["candidate_changes"],
        )
    traces = {}
    if args.command == "run":
        capture = collect(args.task, args.sdk, traces)
    else:
        capture = _capture(args.capture, args.sha256)
    report = score(capture)
    root = args.directory
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    if traces:
        _publish_new_file(
            root / "trace.json", encode(dict(capture_sha256=report["capture_sha256"], tasks=traces))
        )
    for name, data in (
        ("observations.json", encode(capture)),
        ("score.json", encode(report)),
        ("score.html", render(report)),
    ):
        _publish_new_file(root / name, data)
    return {k: report[k] for k in ("gate", "counts", "blockers", "capture_sha256", "suite_sha256")}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    for name in ("suite", "run", "score", "compare", "pack"):
        op = sub.add_parser(name, allow_abbrev=False)
        if name != "compare":
            op.add_argument("directory", type=Path)
        if name == "run":
            op.add_argument("--sdk", action="store_true")
            op.add_argument("--task")
        if name == "score":
            op.add_argument("--capture", type=Path, required=True)
            op.add_argument("--sha256", required=True)
        if name in ("pack", "compare"):
            op.add_argument("--output", type=Path, required=True)
        if name == "compare":
            for side in ("left", "right"):
                op.add_argument("--" + side, type=Path, required=True)
                op.add_argument("--" + side + "-sha256", required=True)
        if name == "pack":
            op.add_argument("--scope", choices=PROFILES, required=True)
            op.add_argument("--options", type=Path, required=True)
    try:
        result = execute(p.parse_args())
        print(json.dumps(result, indent=2))
        gate = result.get("gate", result.get("after", "passed"))
        return 0 if gate == "passed" else 1
    except (ValueError, TypeError, OverflowError, RecursionError, OSError, ImportError) as error:
        print(f"evaluation: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
