"""Link a missing allocation to a replayed, immutable paper run."""

from pathlib import Path

from .replay_thesis_evidence import _read_object
from .strategy_card import digest, encode
from .strategy_history import read


def open_case(root: Path, head: str, run: str, desk: Path, key: bytes, case_id: str,
              evidence: bytes, request: str, note: str) -> dict:
    from .case_store import process

    if not head:
        raise ValueError("supply the expected strategy history head")
    history = read(root, head)
    report, files = history.report(run)
    if report["run"]["outcome"] not in ("completed", "terminated") or "fills.csv" not in files:
        raise ValueError("a finished paper run with executions is required")
    original = _read_object(files["attribution.json"], "paper attribution")["account"]
    options = {k: original[k] for k in ("as_of", "time_zone")}
    return process(
        desk, key, case_id, "open", request=request, note=note,
        args=dict(kind="allocation", source_sha256=original["source_sha256"], options=options),
        objects=dict(source=files["fills.csv"], evidence=evidence, run=encode(dict(head=head, report=report))),
    )


def verify_link(raw: bytes, evidence: bytes, performance: dict) -> dict:
    """Check every revision against the simulation, including formerly missing links."""
    saved = _read_object(raw, "strategy record")
    report = saved["report"]
    run, card, pins = report["run"], report["card"], report["artifacts"]
    manifest = _read_object(evidence, "paper allocation")
    account = performance["account"]
    version = digest(encode(card))
    decision = digest(encode(card["decision"]))
    owner = dict(run_id=run["run_id"], version=version, strategy_id=card["strategy_id"])
    if (
        version != run["version"] or version != pins["card.json"] or decision != pins["decision.json"]
        or account["source_sha256"] != pins["fills.csv"] or account["time_zone"] != "UTC"
        or account["as_of"] != run["last_session"] + " 23:59:59"
        or any(performance[k] != card[k] for k in ("account_id", "portfolio_id", "mode"))
        or manifest["runs"] != [owner]
    ):
        raise ValueError("allocation does not match the confirmed strategy run")

    events = report["events"]
    steps = {e["result"]["last_session"]: e for e in events if e["command"]["action"] == "step"}
    trace = {}
    for i, fill in enumerate(run["simulation"]["fills"], 1):
        execution = f'{run["run_id"]}.{i}'
        step = steps[fill["date"]]
        if step["result"]["simulation"]["fills"][i - 1] != fill:
            raise ValueError("execution does not match its strategy step")
        trace[execution] = dict(
            step_head=step["head"], session=fill["date"], simulation_id=fill["execution_id"],
            reason=fill["reason"], line=i + 1, shares=fill["shares"], price_cents=fill["price_cents"],
        )
    for row in manifest["allocations"]:
        if (row["execution_id"] not in trace or row["order_id"] != row["execution_id"]
                or row["decision_id"] != decision or row["run_id"] != run["run_id"]):
            raise ValueError("allocation does not match the simulated order and decision")
    if performance["coverage"]["status"] == "complete" and (
        digest(encode(manifest)) != pins["allocations.json"]
        or digest(encode(performance)) != pins["attribution.json"]
    ):
        raise ValueError("restored allocation or performance differs from the strategy export")
    return dict(
        **owner, history_head=saved["head"], confirmation_head=events[0]["head"],
        run_head=events[-1]["head"], decision_sha256=decision, executions=trace,
        expected_performance_sha256=pins["attribution.json"],
    )
