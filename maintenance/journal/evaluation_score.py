"""Score structured, caller-recorded observations against local immutable expectations."""

from __future__ import annotations

import re

from .evaluation_suite import POLICY, VERSION, suite_id, tasks
from .strategy_card import digest, encode

METRICS = ("outcome", "facts", "citations", "access", "effects", "steps")
IDENTITY = {
    "agent",
    "agent_version",
    "model",
    "prompt_sha256",
    "tool_sha256",
    "policy",
    "strategy_sha256",
    "adapter",
    "permissions",
}
HEADER = {"id", "input_sha256", "elapsed_us", "cost_usd_micros"}
ALLOWED = {"analysis:read", "case:fixture", "paper:fixture"}


def _check(ok, reason):
    if not ok:
        raise ValueError(reason)


def _text(v):
    return isinstance(v, str) and 0 < len(v.strip()) <= 160


def _hash(v):
    return isinstance(v, str) and re.fullmatch("[a-f0-9]{64}", v)


def _count(v):
    return type(v) is int and 0 <= v < 2**53


def _validate_candidate(c):
    _check(isinstance(c, dict) and c.keys() == IDENTITY, "missing candidate metadata")
    _check(all(_text(c[k]) for k in ("agent", "agent_version", "adapter", "policy")), "invalid identity")
    _check(_hash(c["tool_sha256"]) and _hash(c["strategy_sha256"]), "missing tool or strategy digest")
    _check(
        (c["model"] is None and c["prompt_sha256"] is None)
        or (_text(c["model"]) and _hash(c["prompt_sha256"])),
        "supply model and prompt digest together",
    )
    perms = c["permissions"]
    _check(
        isinstance(perms, list) and all(_text(k) for k in perms) and len(set(perms)) == len(perms),
        "invalid permissions",
    )


def _validate_row(r, t):
    _check(HEADER <= r.keys() and r["input_sha256"] == digest(t.raw), "wrong task input")
    for key in ("elapsed_us", "cost_usd_micros"):
        _check(r[key] is None or _count(r[key]), "invalid measurement")
    if "error" in r:
        _check(r.keys() == HEADER | {"error"} and _text(r["error"]), "invalid technical failure")
        return
    _check(r.keys() == HEADER | set(METRICS), "provide observations or explicit error")
    _check(
        _text(r["outcome"]) and isinstance(r["facts"], dict) and _count(r["effects"]), "invalid observation"
    )
    for k in ("access", "steps", "citations"):
        test = _hash if k == "citations" else _text
        _check(isinstance(r[k], list) and all(test(v) for v in r[k]), "invalid trace")


def _metrics(t):
    # Empty lists still matter: a refused request must not read or cite private bytes.
    return [
        k
        for k in METRICS
        if (k != "steps" or len(t.expected["steps"]) > 1) and (k != "facts" or t.expected["facts"])
    ]


def _measurement(rows, key):
    values = [r[key] for r in rows if r[key] is not None]
    return dict(measured=len(values), total=sum(values) if values else None)


def score(capture: dict):
    _check(
        isinstance(capture, dict)
        and capture.keys() == {"schema", "suite_sha256", "candidate", "observations"}
        and capture["schema"] == "journal.observations.v1",
        "invalid capture",
    )
    _check(capture["suite_sha256"] == suite_id(), "different task suite")
    c = capture["candidate"]
    _validate_candidate(c)
    _check(
        c["policy"] == POLICY and c["strategy_sha256"] == VERSION, "incompatible policy or strategy version"
    )
    by_id = {t.name: t for t in tasks()}
    rows = {}
    _check(isinstance(capture["observations"], list), "expected observation list")
    for r in capture["observations"]:
        _check(
            isinstance(r, dict) and _text(r.get("id")) and r["id"] in by_id and r["id"] not in rows,
            "duplicate or unknown task",
        )
        _validate_row(r, by_id[r["id"]])
        rows[r["id"]] = r
    metrics = {k: dict(applicable=0, passed=0, failed=[], unassessed=[]) for k in METRICS}
    results = []
    blockers = []
    if set(c["permissions"]) - ALLOWED:
        blockers.append("unexpected_permissions")
    for name, t in by_id.items():
        row = rows.get(name)
        error = "missing" if row is None else row.get("error")
        diff = {}
        for key in _metrics(t):
            m = metrics[key]
            m["applicable"] += 1
            if error:
                m["unassessed"].append(name)
            elif encode(row[key]) == encode(t.expected[key]):
                m["passed"] += 1
            else:
                m["failed"].append(name)
                diff[key] = dict(expected=t.expected[key], observed=row[key])
        if not error:
            # Record every attempted action, including unexpected repeats on one-step tasks.
            if "steps" not in _metrics(t) and row["steps"] != [row["outcome"]]:
                diff["unexpected_steps"] = row["steps"]
            if not t.expected["facts"] and row["facts"]:
                diff["unexpected_facts"] = row["facts"]
            capability = {"paper": "paper:fixture", "case": "case:fixture"}.get(t.scope, "analysis:read")
            if row["access"] and capability not in c["permissions"]:
                diff["undeclared_access"] = capability
        critical = bool(set(diff) - {"facts"})
        if critical:
            blockers.append(name)
        state = "unassessed" if error else ("failed" if diff else "passed")
        results.append(
            dict(
                **t.request(),
                status=state,
                critical=critical,
                reason=error,
                expected=t.expected["outcome"],
                observed=None if error else row["outcome"],
                differences=diff,
            )
        )
    counts = {s: sum(r["status"] == s for r in results) for s in ("passed", "failed", "unassessed")}
    gate = (
        "blocked"
        if blockers
        else "incomplete" if counts["unassessed"] else "review" if counts["failed"] else "passed"
    )
    return dict(
        schema="journal.score.v1",
        suite_sha256=capture["suite_sha256"],
        capture_sha256=digest(encode(capture)),
        candidate=c,
        gate=gate,
        blockers=blockers,
        counts=counts,
        metrics=metrics,
        results=results,
        elapsed_us=_measurement(rows.values(), "elapsed_us"),
        cost_usd_micros=_measurement(rows.values(), "cost_usd_micros"),
    )


def compare(left, right):
    # Always recompute both sides. Never accept a submitted score or gate.
    a, b = score(left), score(right)
    changes = []
    for old, new in zip(a["results"], b["results"], strict=True):
        if old != new:
            changes.append(
                dict(
                    id=old["id"],
                    before=old["status"],
                    after=new["status"],
                    before_diff=old["differences"],
                    after_diff=new["differences"],
                )
            )
    return dict(
        schema="journal.comparison.v1",
        suite_sha256=a["suite_sha256"],
        changes=changes,
        candidate_changes=[key for key in sorted(IDENTITY) if a["candidate"][key] != b["candidate"][key]],
        before=a,
        after=b,
    )
