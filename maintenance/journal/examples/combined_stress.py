"""Replay the three stress groups over the verified paper-v1 snapshots, without model access."""

import argparse
from datetime import date, timedelta
import json
from pathlib import Path
import sqlite3
import sys

from . import combined_macro
from .portfolio_trial import AS_OF, CASES, snapshot
from .. import stress_paths as paths, stress_receipt, stress_review as review
from ..portfolio_limits import evaluate
from ..portfolio_receipt import check_id
from ..review_bundle import _read_bounded
from ..strategy_card import digest, encode

PORTFOLIO = "baseline/baseline/" + combined_macro.BRIEF + "/simulation/baseline/portfolio"
FIXTURE = "2b36b81caba77da01586b116369c504278282e8228e70aea0b3d4144016dae62"
HISTORY = "478629487536f9e40b96fd8c9ab937fe2e0a566a784856b4deb5fbd75ad3e571"


def synthetic_history():
    """The original synchronized-block unit test series. Dates are synthetic labels."""
    return [
        dict(
            date=(date(2024, 1, 1) + timedelta(days=i)).isoformat(),
            **{s: [str(100 + i), str(101 + i), str(99 + i), str(100 + i), 900] for s in paths.SYMBOLS},
        )
        for i in range(51)
    ]


def fixture_report(inputs):
    data = synthetic_history()
    paths.require(digest(encode(data)) == HISTORY)
    vectors = paths.read(Path(__file__).with_name("kronos_cents.json"), FIXTURE)
    paths.require(len(vectors) == paths.N * len(paths.SEEDS))
    generated = []
    for n, vector in enumerate(vectors):
        group, sample = divmod(n, paths.N)
        origin = dict(seed=paths.SEEDS[group], sample=sample, vector=n, cents_sha256=digest(encode(vector)))
        steps = [{s: row[2 * j : 2 * j + 2] for j, s in enumerate(paths.SYMBOLS)} for row in vector]
        generated.append((origin, steps))
    initial, runs = review.compare_paths(data, generated, inputs=inputs)
    comparison = review.decide(runs, None, None)
    return dict(
        schema="journal.stress.v1",
        mode="synthetic_replay",
        fixture_sha256=FIXTURE,
        spec=paths.specification(data),
        stop_cents=review.STOP,
        shares=review.SHARES,
        initial=initial,
        runs=runs,
        **comparison,
    )


def _inputs(root):
    inputs = {}
    for case in CASES:
        stem = root / PORTFOLIO / case
        raw = _read_bounded(stem.with_suffix(".input.json"))
        current = json.loads(_read_bounded(stem.with_suffix(".json")))
        # The original stress reviewer hashes compact JSON, the portfolio hashes the formatted file.
        canonical = encode(json.loads(raw))
        if (
            evaluate(raw, as_of=AS_OF) != current
            or evaluate(canonical, as_of=AS_OF) != current | {"input_sha256": digest(canonical)}
            or canonical != encode(snapshot(case))
        ):
            raise ValueError(f"stress starting point differs from portfolio: {case}")
        inputs[case] = raw
    return inputs


def _trace(report, inputs):
    cases = {}
    for case, raw in inputs.items():
        initial = report["initial"][case]
        cases[case] = dict(
            input=f"{PORTFOLIO}/{case}.input.json",
            sha256=digest(raw),
            canonical_sha256=initial["input_sha256"],
            rules=[f"{PORTFOLIO}/{case}.html#{check_id(c)}" for c in initial["checks"]],
        )
    traces = {}
    for method, records in report["runs"].items():
        for item in records:
            key = item["id"]
            route = dict(
                origin=item["origin"],
                source=f"{key}.html#origin" if item["valid"] else f"{key}.json",
                record=key + ".json",
                valid=item["valid"],
            )
            traces[key] = route
            if not item["valid"]:
                continue
            risk = {}
            for kind, hits in item["risk"].items():
                risk[kind] = []
                for hit in hits:
                    step, case, j = hit["step"], hit["case"], hit["check"]
                    risk[kind].append(
                        dict(
                            link=f"{key}.html#step-{step}",
                            check=f"/estimates/{step-1}/{case}/checks/{j}",
                            rule=cases[case]["rules"][j],
                            quote=f"/steps/{step-1}",
                        )
                    )
            execution = item["execution"]
            route.update(
                risk=risk,
                execution=dict(
                    key=execution["key"],
                    status=execution["status"],
                    link=f"{key}.html#execution",
                    step=execution.get("step"),
                ),
            )
    return dict(cases=cases, paths=traces, new=report["new"], seed_support=report["seed_support"])


def _reports(root, captures):
    inputs = _inputs(root)
    report = fixture_report(inputs) if captures is None else review.review(*captures, inputs=inputs)
    files = {
        "trace.json": encode(_trace(report, inputs)),
        "result.json": encode({k: v for k, v in report.items() if k != "runs"}),
        "index.html": stress_receipt._index(report, PORTFOLIO),
    }
    for records in report["runs"].values():
        for item in records:
            files[item["id"] + ".json"] = encode(item)
            files[item["id"] + ".html"] = stress_receipt._detail(item, report, PORTFOLIO)
    return files


def _check(root, baseline, expected):
    if {p.name for p in root.iterdir()} != expected.keys() | {"baseline"}:
        raise ValueError("missing or extra stress evidence")
    files = {"baseline/" + k: v for k, v in baseline["files"].items()}
    for name, raw in expected.items():
        path = root / name
        if path.is_symlink() or not path.is_file() or _read_bounded(path) != raw:
            raise ValueError(f"stress evidence differs from replay: {name}")
        files[name] = digest(raw)
    return dict(macro_sha256=baseline["macro_sha256"], stress_sha256=digest(encode(files)), files=files)


def trial(root, captures=None):
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    baseline = combined_macro.trial(root / "baseline")
    expected = _reports(root, captures)
    for name, raw in expected.items():
        with (root / name).open("xb") as output:
            output.write(raw)
    return _check(root, baseline, expected)


def verify(root, captures=None):
    if (root / "baseline").is_symlink():
        raise ValueError("linked baseline")
    baseline = combined_macro.verify(root / "baseline")
    return _check(root, baseline, _reports(root, captures))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--verify", action="store_true", help="verify in place without rewriting")
    for k in ("history", "first", "repeat"):
        parser.add_argument("--" + k, type=Path)
        parser.add_argument("--" + k + "-sha256")
    args = parser.parse_args()
    try:
        captures = None
        parts = [args.history, args.history_sha256, args.first, args.first_sha256, args.repeat, args.repeat_sha256]
        if any(p is not None for p in parts):
            if not all(parts):
                raise ValueError("supply all three files and all three digests")
            captures = (paths.history(*parts[:2]), paths.read(*parts[2:4]), paths.read(*parts[4:]))
        result = (verify if args.verify else trial)(args.directory, captures)
    except (OSError, ValueError, RecursionError, KeyError, TypeError, sqlite3.Error) as exc:
        print(f"stress trial: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
