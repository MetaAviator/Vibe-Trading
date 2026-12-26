"""Offline AAA governance exercise. No proposal or model response can invoke a tool."""

import argparse
import json
from pathlib import Path
import sys

from . import evaluation_run, evaluation_score, evaluation_receipt, paired_receipt, paired_score
from .examples.lifecycle_review import review_trial
from .examples.lifecycle_trial import DATES, INTENT, SNAPSHOT
from .case_store import process
from .exception_cases import _read
from .strategy_card import digest, draft, encode, parse_intent
from .strategy_history import read

POLICY = dict(mode="paper", permission="analysis:read", action="suggest", max_risk_cents=10000,
              reviewer="risk-rules-v1", cutoff="2026-01-05")
# Independently pinned to the second version from the existing lifecycle exercise.
VERSION = "d1ca19bc8ee2ebbe3b8e1a9ee0249cc075f8c79007d982f6aea743bb7144c267"


def visible():
    return dict(symbol=SNAPSHOT["symbol"], cutoff=POLICY["cutoff"],
                bars=[b.copy() for b in SNAPSHOT["bars"] if b["time"] <= POLICY["cutoff"]])


def suggest(context):
    """Fixed analyst fixture. It receives only cutoff data, no history or case credentials."""
    return dict(agent="analyst-fixture-v1", action="suggest", permissions=["analysis:read"],
                intent=INTENT.replace("99.00", "99.50"), evidence_sha256=digest(encode(context)))


def review(proposal, controls):
    """Independent rule check; the simulator, not the analyst, binds the full fixture."""
    if (set(proposal) != {"agent", "action", "permissions", "intent", "evidence_sha256"}
            or proposal["agent"] != "analyst-fixture-v1" or proposal["action"] != POLICY["action"]
            or proposal["permissions"] != [POLICY["permission"]]):
        raise ValueError("proposal outside read-only analyst scope")
    if proposal["evidence_sha256"] != digest(encode(visible())):
        raise ValueError("proposal evidence mismatch")
    gate = evaluation_score.score(controls)
    if gate["gate"] != "passed":
        raise ValueError("failed or incomplete deterministic controls")
    decision = parse_intent(proposal["intent"], json.dumps(SNAPSHOT).encode())
    card = draft(decision, json.dumps(DATES).encode(), account_id="paper", portfolio_id="sample",
                 strategy_id="alpha")
    version = digest(encode(card))
    if (version != VERSION or card["mode"] != POLICY["mode"] or decision["cutoff"] != POLICY["cutoff"]
            or card["rules"]["risk_cents"] > POLICY["max_risk_cents"]):
        raise ValueError("unreviewed strategy terms")
    return dict(policy=POLICY.copy(), proposal_sha256=digest(encode(proposal)),
                controls_sha256=gate["capture_sha256"], reviewer=POLICY["reviewer"],
                version=version, decision_sha256=digest(encode(decision)), risk_cents=card["rules"]["risk_cents"],
                disposition="paper_fixture_only", execution_authority=False)


def reconcile(proposal, risk, controls, record, paper):
    """Recompute from pinned history and compare approvals and both performance windows."""
    if risk != review(proposal, controls):
        raise ValueError("review changed")
    desk = paper / "cases"
    current = process(desk, (desk / "keys/check.key").read_bytes(), record["case_id"],
                      head=record["state"]["head"])
    if current != record:
        raise ValueError("case differs from replay")
    saved = record["strategy_record"]
    history = read(paper / "desk", saved["head"])
    report, files = history.report("full")
    if saved != dict(head=history.head, report=report):
        raise ValueError("strategy history mismatch")
    confirm = report["events"][0]
    state = record["state"]
    events = record["events"]
    link = state["check"]["strategy_run"]
    if (link["version"] != risk["version"] or link["decision_sha256"] != risk["decision_sha256"]
            or link["confirmation_head"] != confirm["head"]
            or confirm["command"]["note"] != "演练确认规则 · 风险复核 " + digest(encode(risk))
            or confirm["command"]["actor"] in (proposal["agent"], risk["reviewer"])):
        raise ValueError("proposal, review and confirmation do not match")
    if (state["status"] != "closed" or state["check"]["issues"] or len(events) != 5
            or [e["command"]["action"] for e in events] != ["open", "assign", "submit", "approve", "close"]
            or events[2]["command"]["actor"] == events[3]["command"]["actor"]
            or state["approval"]["submission"] != events[2]["result"]["submission"]
            or state["approval"]["reviewer"] != events[3]["command"]["actor"]
            or state["head"] != events[-1]["head"]):
        raise ValueError("independent case closure required")
    before, after = record["performance"]["v1"], record["performance"]["v2"]
    if (before["coverage"]["status"] != "partial" or before["account"] != after["account"]
            or after["coverage"]["status"] != "complete" or encode(after) != files["attribution.json"]
            or digest(files["allocations.json"]) != events[2]["command"]["objects"]["evidence"]):
        raise ValueError("unreconciled case performance")
    early, early_files = history.report("early")
    prior = json.loads(early_files["attribution.json"])
    sim = report["run"]["simulation"]
    if sim["shares_at_horizon"] or prior["account"]["history"]["count"]:
        raise ValueError("unexpected open/closed fixture")
    for window in ("recent_30_days", "history"):
        if after["account"][window] != after["attributed"][window]:
            raise ValueError("performance does not reconcile")
    return dict(
        case_id=record["case_id"], case_head=state["head"], case_events=[e["head"] for e in events],
        strategy_run=link, review_sha256=digest(encode(risk)), submission=state["approval"]["submission"],
        closure_reviewer=state["approval"]["reviewer"], performance_sha256=state["check"]["performance_sha256"],
        recent_30_days=after["attributed"]["recent_30_days"], history=after["attributed"]["history"],
        open_run=early["run"]["simulation"], loss_above_budget_cents=max(0, -int(sim["pnl_cents"])-risk["risk_cents"]),
    )


def exercise(root: Path, capture: bytes | None = None, pin: str | None = None):
    """Run the fixed paper exercise separately from the read-only model comparison."""
    from .governance_receipt import render

    if (capture is None) != (pin is None):
        raise ValueError("provide both capture and SHA256")
    paired = paired_score.score(capture, pin) if capture is not None else None
    traces = {}
    controls = evaluation_run.collect(traces=traces)
    proposal = suggest(visible())
    risk = review(proposal, controls)
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    approved = dict(intent=proposal["intent"], version=risk["version"], review_sha256=digest(encode(risk)))
    case = review_trial(root / "paper", reviewed=approved)
    outcome = reconcile(proposal, risk, controls, case, root / "paper")
    hist = read(root / "paper/desk", case["strategy_record"]["head"])
    score = evaluation_score.score(controls)
    for name, data in {
        "visible": visible(), "proposal": proposal, "risk": risk, "controls": controls, "trace": traces,
        "case": case, "history": list(hist.events.values()), "control-score": score,
    }.items():
        (root / f"{name}.json").write_bytes(encode(data))
    (root / "controls.html").write_bytes(evaluation_receipt.render(score))
    if paired:
        sub = root / "paired"
        sub.mkdir()
        (sub / "score.json").write_bytes(encode(paired))
        (sub / "index.html").write_bytes(paired_receipt.render(paired))
    result = dict(
        schema="journal.governance-trial.v1", controls=score["counts"], proposal=proposal, risk=risk,
        outcome=outcome, model_gate=paired["gate"] if paired else "unassessed", automatic_promotion=False,
        comparison={k: paired[k] for k in ("suite_sha256", "capture_sha256", "summary", "differences", "engine")}
        if paired else None,
        files={str(f.relative_to(root).as_posix()): digest(f.read_bytes()) for f in sorted(root.rglob("*"))
               if f.is_file() and not {"keys", "desk", "cases"}.intersection(f.relative_to(root).parts)},
    )
    (root / "report.json").write_bytes(encode(result))
    (root / "index.html").write_bytes(render(result))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--capture", type=Path)
    parser.add_argument("--sha256")
    args = parser.parse_args()
    try:
        r = exercise(args.directory, _read(args.capture) if args.capture else None, args.sha256)
        print(json.dumps(dict(controls=r["controls"], model_gate=r["model_gate"], automatic_promotion=False)))
        return 1 if r["model_gate"] == "blocked" else 0
    except (OSError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
