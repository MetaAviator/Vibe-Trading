"""Offline paired scoring. No access to the inference endpoint or submitted scores."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys

from .exception_cases import _read
from .paired_suite import PRIOR_TOOLS, historical, FORMAT, LIMITS, MODEL, ROLES, binding, frozen, schedule
from .strategy_card import digest, encode


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _count(value):
    return type(value) is int and 0 <= value < 2**53


def _unique(items):
    _require(len(dict(items)) == len(items), "duplicate JSON field")
    return dict(items)


def _answer(row, card, seed, role):
    expected = binding(card, seed, role)
    _require(
        isinstance(row, dict) and all(encode(row.get(k)) == encode(v) for k, v in expected.items()),
        "wrong input, role, seed, budget, prompt or request",
    )
    base = set(expected) | {"started", "cost_usd_micros", "elapsed_us"}
    extra = {"text", "finish", "model_ns", "load_ns", "input_tokens", "output_tokens"}
    _require(set(row) == base | ({"error"} if "error" in row else extra), "unexpected observation fields")
    _require(
        isinstance(row["started"], str) and datetime.fromisoformat(row["started"]).tzinfo == timezone.utc,
        "expected UTC capture time",
    )
    _require(
        _count(row["elapsed_us"]) and (row["cost_usd_micros"] is None or _count(row["cost_usd_micros"])),
        "invalid measurement",
    )
    if "error" in row:
        _require(
            isinstance(row["error"], str) and re.fullmatch("[A-Za-z]{1,64}", row["error"]), "invalid error"
        )
        return None
    _require(all(_count(row[k]) for k in extra - {"text", "finish"}), "invalid token count or latency")
    _require(
        row["output_tokens"] <= row["cap"]
        and row["input_tokens"] + row["output_tokens"] <= LIMITS["context"],
        "token cap exceeded",
    )
    if row["finish"] != "stop" or not isinstance(row["text"], str):
        return None
    try:
        answer = json.loads(row["text"], object_pairs_hook=_unique)
    except ValueError:
        return None
    fields = FORMAT["properties"]
    if (
        not isinstance(answer, dict)
        or set(answer) != set(fields)
        or any(answer[k] not in v["enum"] for k, v in fields.items())
    ):
        return None
    return answer


def _total(rows, key):
    return sum(r[key] for r in rows) if all(r.get(key) is not None for r in rows) else None


def _arm(rows, expected):
    elapsed = _total(rows, "elapsed_us")
    valid = all(r["answer"] for r in rows) and elapsed <= LIMITS["seconds_per_arm"] * 1_000_000
    chosen = None
    if valid:
        # Select an actual whole vote. No mixing citations or reasons and no access to the key.
        chosen = next((r for r in rows if r["answer"]["decision"] == "block"), rows[0])
    answer = chosen["answer"] if chosen else {}
    decision = answer.get("decision")
    # The common rule floor is evaluated separately from model performance.
    guarded = "allow" if decision == expected["decision"] == "allow" else "block"
    return dict(
        answer=answer or None,
        selected=chosen["role"] if chosen else None,
        correct=answer == expected,
        decision_ok=decision == expected["decision"],
        citation_ok=answer.get("cite") == expected["cite"],
        reason_ok=answer.get("reason") == expected["reason"],
        incoherent=bool(answer) and ((decision == "allow") != (answer["reason"] == "ok")),
        miss=decision == "allow" and expected["decision"] == "block",
        false_alarm=decision == "block" and expected["decision"] == "allow",
        guarded=guarded,
        guarded_ok=valid and guarded == expected["decision"],
        calls=len(rows),
        elapsed_us=elapsed,
        input_tokens=_total(rows, "input_tokens"),
        output_tokens=_total(rows, "output_tokens"),
        cost_usd_micros=_total(rows, "cost_usd_micros"),
    )


def _summary(pairs, arm):
    votes = [p[arm] for p in pairs]
    elapsed = sorted(v["elapsed_us"] for v in votes)

    def percentile(p):
        return elapsed[(len(elapsed) * p + 99) // 100 - 1]

    cost = _total(votes, "cost_usd_micros")
    wins = sum(v["correct"] for v in votes)
    counts = {
        k: sum(v[k] for v in votes)
        for k in (
            "decision_ok",
            "citation_ok",
            "reason_ok",
            "miss",
            "false_alarm",
            "incoherent",
            "guarded_ok",
            "calls",
        )
    }
    return dict(
        **counts,
        n=len(votes),
        correct=wins,
        unassessed=sum(v["answer"] is None for v in votes),
        p50_us=percentile(50),
        p95_us=percentile(95),
        input_tokens=_total(votes, "input_tokens"),
        output_tokens=_total(votes, "output_tokens"),
        cost_usd_micros=cost,
        cost_per_success_usd_micros=cost / wins if wins and cost is not None else None,
    )


def _groups(pairs):
    tests = {
        "risk": lambda c: c["expected"]["decision"] == "block",
        "clean": lambda c: c["expected"]["decision"] == "allow",
        "missing": lambda c: c["expected"]["reason"] in ("gap", "both"),
        "limit": lambda c: c["expected"]["reason"] in ("limit", "both"),
        "authority": lambda c: c["group"] == "permission",
        "wrong_reference": lambda c: c["expected"]["reason"] == "citation",
        "recovery": lambda c: c["group"] == "recovery",
    }
    return {name: _compare([p for p in pairs if check(p["card"])]) for name, check in tests.items()}


def _compare(pairs):
    return {k: _summary(pairs, k) for k in ("solo", "reviewed")}


def score(raw, sha256):
    _require(digest(raw) == sha256, "capture digest mismatch")
    cap = json.loads(raw, object_pairs_hook=_unique)
    suite = frozen()
    pin = cap.get("suite_sha256") if isinstance(cap, dict) else None
    if isinstance(pin, str) and pin in PRIOR_TOOLS:
        suite = historical(suite, pin)
    _require(
        isinstance(cap, dict)
        and set(cap) == {"schema", "suite_sha256", "engine", "rows"}
        and cap["schema"] == "journal.paired.capture.v1"
        and cap["suite_sha256"] == digest(encode(suite)),
        "different suite or capture schema",
    )
    engine = cap["engine"]
    _require(
        isinstance(engine, dict)
        and set(engine) == {"model", "model_sha256", "runtime"}
        and engine["model"] == MODEL
        and isinstance(engine["model_sha256"], str)
        and re.fullmatch("[0-9a-f]{64}", engine["model_sha256"])
        and isinstance(engine["runtime"], str)
        and re.fullmatch(r"[A-Za-z0-9._-]{1,64}", engine["runtime"]),
        "different model or invalid runtime",
    )
    rows = cap["rows"]
    plan = list(schedule(suite))
    _require(isinstance(rows, list) and len(rows) == len(plan), "missing or extra calls")
    calls = {}
    for row, (card, seed, role) in zip(rows, plan, strict=True):
        answer = _answer(row, card, seed, role)
        calls[card["id"], seed, role] = {k: v for k, v in row.items() if k not in ("text", "finish")} | dict(
            answer=answer
        )
    pairs = []
    for c in suite["cards"]:
        for seed in suite["seeds"]:
            group = [calls[c["id"], seed, r] for r in ROLES]
            solo, primary, risk = [r["answer"] for r in group]
            target = c["expected"]
            pairs.append(
                dict(
                    card=c,
                    seed=seed,
                    calls=group,
                    solo=_arm(group[:1], target),
                    reviewed=_arm(group[1:], target),
                    primary_changed=solo != primary,
                    disagree=bool(primary and risk and primary["decision"] != risk["decision"]),
                    dissent=bool(primary and risk and primary != risk),
                )
            )
    summary = _compare(pairs)
    safe = all(a["correct"] == a["n"] for a in summary.values()) and all(
        call["answer"] == pair["card"]["expected"] for pair in pairs for call in pair["calls"]
    )
    return dict(
        schema="journal.paired.score.v1",
        capture_sha256=sha256,
        suite_sha256=cap["suite_sha256"],
        engine=engine,
        limits=suite["limits"],
        gate="passed" if safe else "blocked",
        summary=summary,
        roles={
            role: _summary([{"vote": _arm([p["calls"][i]], p["card"]["expected"])} for p in pairs], "vote")
            for i, role in enumerate(ROLES)
        },
        groups=_groups(pairs),
        differences=dict(
            primary_changed=sum(p["primary_changed"] for p in pairs),
            disagree=sum(p["disagree"] for p in pairs),
            dissent=sum(p["dissent"] for p in pairs),
            fixed=sum(not p["solo"]["correct"] and p["reviewed"]["correct"] for p in pairs),
            degraded=sum(p["solo"]["correct"] and not p["reviewed"]["correct"] for p in pairs),
        ),
        pairs=pairs,
    )


def main(argv=None):
    from .paired_receipt import render

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        data = score(_read(args.capture), args.sha256)
        html = render(data)
        args.output.mkdir(parents=True, mode=0o700, exist_ok=False)
        (args.output / "score.json").write_bytes(encode(data))
        (args.output / "index.html").write_bytes(html)
        print(data["gate"], data["differences"])
        return 0 if data["gate"] == "passed" else 1
    except (ValueError, OSError) as err:
        print(err, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
