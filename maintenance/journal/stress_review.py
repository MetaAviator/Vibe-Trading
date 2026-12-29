"""Replay the frozen experiment without importing PyTorch or accepting model scores."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import sys

from . import stress_paths as paths
from .examples.lifecycle_trial import SNAPSHOT
from .examples.portfolio_trial import AS_OF, CASES, snapshot
from .portfolio_limits import SYMBOLS, evaluate
from .strategy_card import encode, digest
from .strategy_deviation import _compare
from .stress_paths import require

METHODS = ("fixed", "bootstrap", "kronos")
STOP = SNAPSHOT["stop"] * 100
SHARES = snapshot("index")["sources"]["allocation"]["value"]["Alpha@2"]["AAA"]
MAX_US = 60_000_000
MAX_BYTES = 4 * 1024**3


def probe(steps, days):
    """Standalone execution counterfactual. Does not trade the static stress portfolio."""
    for i, row in enumerate(steps):
        opening, close = row["AAA"]
        if min(opening, close) > STOP:
            continue
        trigger = "gap" if opening <= STOP else "cross"
        plan = dict(date=days[i], price_cents=min(opening, STOP), shares=SHARES)
        fills = []
        if i + 1 < len(steps):
            cents = steps[i + 1]["AAA"][0]
            fills.append(
                dict(
                    id="delayed",
                    time=days[i + 1],
                    quantity=SHARES,
                    price=f"{cents//100}.{cents%100:02d}",
                    fee=0,
                )
            )
        result = _compare("sell", plan, fills)
        key = None
        if result["status"] == "deviated":
            delta = result["price_delta"]
            direction = "lower" if delta < 0 else "higher" if delta > 0 else "flat"
            key = f"sell/{trigger}/{direction}"
        return dict(
            status=result["status"],
            step=i + 1,
            trigger=trigger,
            plan=plan,
            fills=fills,
            changes=result["changes"],
            impact_usd=str(result["impact"]) if fills else None,
            key=key,
        )
    return dict(status="not_triggered", key=None)


def mark(case, step=None, *, inputs=None):
    doc = snapshot(case) if inputs is None else json.loads(inputs[case])
    if step:
        for s in SYMBOLS:
            if s in doc["sources"]:
                doc["sources"][s]["value"] = step[s][1]
    return evaluate(encode(doc), as_of=AS_OF)


def replay(name, origin, steps, initial, days, *, inputs=None):
    result = dict(id=name, origin=origin, steps=steps, valid=paths.acceptable(steps))
    if not result["valid"]:
        return result
    execution = probe(steps, days)
    hits = {}
    rows = []
    for day, step in enumerate(steps, 1):
        estimates = {}
        for case, base in initial.items():
            review = mark(case, step, inputs=inputs)
            estimates[case] = {
                k: review[k] for k in ("input_sha256", "nav_cents", "checks", "unknown", "breaches")
            }
            for j, (before, now) in enumerate(zip(base["checks"], review["checks"], strict=True)):
                if before["state"] == "pass" and now["state"] == "breach":
                    key = now["kind"] + "/" + now["subject"]
                    hits.setdefault(key, []).append(dict(step=day, case=case, check=j))
        rows.append(estimates)
    return dict(result, execution=execution, risk=hits, estimates=rows)


def _fields(doc, keys):
    require(isinstance(doc, dict) and set(doc) == set(keys.split()))


def _positive(n):
    return type(n) is int and 0 < n < 2**53


def check_capture(data, doc):
    _fields(doc, "spec environment groups setup_us peak_bytes")
    require(encode(doc["spec"]) == encode(paths.specification(data)))
    require(_positive(doc["setup_us"]) and _positive(doc["peak_bytes"]))
    _fields(doc["environment"], "python os arch torch pandas numpy")
    require(all(isinstance(v, str) and 0 < len(v) < 100 for v in doc["environment"].values()))
    require(isinstance(doc["groups"], list) and len(doc["groups"]) == len(paths.SEEDS))
    observations = []
    for group, seed in zip(doc["groups"], paths.SEEDS, strict=True):
        _fields(group, "paths seed inference_us")
        require(type(group["seed"]) is int and group["seed"] == seed and _positive(group["inference_us"]))
        require(isinstance(group["paths"], list) and len(group["paths"]) == paths.N)
        for j, raw in enumerate(group["paths"]):
            steps, bad = paths.generated(data, raw)
            origin = dict(seed=seed, sample=j, sha256=digest(encode(raw)), bad_wicks=bad)
            observations.append((origin, steps))
    return observations


def coverage(records):
    counts = defaultdict(list)
    pairs = defaultdict(list)
    valid = 0
    pending = 0
    for item in records:
        if not item["valid"]:
            continue
        valid += 1
        for risk in item["risk"]:
            counts[risk].append(item["id"])
        key = item["execution"]["key"]
        pending += int(item["execution"]["status"] == "pending")
        if key:
            counts[key].append(item["id"])
            for risk in item["risk"]:
                pairs[risk + "+" + key].append(item["id"])
    return dict(valid=valid, pending=pending, counts=dict(counts), pairs=dict(pairs))


def decide(runs, cost, identical):
    summary = {method: coverage(runs[method]) for method in METHODS}
    new = {}
    for kind in ("counts", "pairs"):
        baseline = set(summary["fixed"][kind]) | set(summary["bootstrap"][kind])
        new[kind] = sorted(set(summary["kronos"][kind]) - baseline)
    reproduced = {}
    for key in new["counts"]:
        ids = summary["kronos"]["counts"][key]
        reproduced[key] = sorted({rec["origin"]["seed"] for rec in runs["kronos"] if rec["id"] in ids})
    gates = dict(
        repeat=identical,
        valid=all(v["valid"] == len(paths.SEEDS) * paths.N for v in summary.values()),
        time=None if cost is None else cost["inference_us"] <= MAX_US,
        memory=None if cost is None else cost["peak_bytes"] <= MAX_BYTES,
        gain=any(len(seeds) >= 2 for seeds in reproduced.values()),
    )
    return dict(
        summary=summary,
        new=new,
        seed_support=reproduced,
        gates=gates,
        decision="extend_offline" if all(gates.values()) else "hold",
    )


def compare_paths(data, generated, *, inputs=None):
    """Use the same cases and rule engine for full captures and normalized fixture replay."""
    initial = {case: mark(case, inputs=inputs) for case in CASES}
    days = paths.future(data)
    routes = dict(
        fixed=list(paths.fixed()),
        bootstrap=[r for seed in paths.SEEDS for r in paths.bootstrap(data, seed)],
        kronos=generated,
    )
    runs = {
        method: [
            replay(f"{method}-{i+1:02}", origin, steps, initial, days, inputs=inputs)
            for i, (origin, steps) in enumerate(entries)
        ]
        for method, entries in routes.items()
    }

    return initial, runs


def review(data, first, repeat, *, inputs=None):
    a, b = (check_capture(data, doc) for doc in (first, repeat))
    require(first["environment"] == repeat["environment"])
    require(digest(encode(first)) != digest(encode(repeat)))
    initial, runs = compare_paths(data, a, inputs=inputs)

    def metrics(doc):
        return dict(
            sha256=digest(encode(doc)),
            inference_us=sum(g["inference_us"] for g in doc["groups"]),
            setup_us=doc["setup_us"],
            peak_bytes=doc["peak_bytes"],
        )

    cost = metrics(first)
    comparison = decide(runs, cost, a == b)
    return dict(
        schema="journal.stress.v1",
        spec=first["spec"],
        environment=first["environment"],
        stop_cents=STOP,
        shares=SHARES,
        cost=cost,
        repeat_cost=metrics(repeat),
        initial=initial,
        runs=runs,
        **comparison,
    )


def main(argv=None):
    from .stress_receipt import export

    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("history", "first", "repeat"):
        parser.add_argument("--" + name, type=Path, required=True)
        parser.add_argument("--" + name + "-sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        data = paths.history(args.history, args.history_sha256)
        first = paths.read(args.first, args.first_sha256)
        repeat = paths.read(args.repeat, args.repeat_sha256)
        report = review(data, first, repeat)
        export(args.output, report)
        print(report["decision"], report["gates"])
    except (OSError, ValueError, RecursionError) as exc:
        print(exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
