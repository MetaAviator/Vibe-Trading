"""Collect actual observations from local A2A, review and paper controls."""

from __future__ import annotations

from contextlib import contextmanager, redirect_stderr
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from unittest.mock import patch

from . import case_store, strategy_history
from .a2a_fifo import Verifier, RpcError, canonical
from .evaluation_suite import Task, OPTIONS, POLICY, VERSION, suite_id, tasks
from .strategy_card import digest, encode


@contextmanager
def direct(scope, path, log):
    with redirect_stderr(log):
        service = Verifier(path, "benchmark", scope)

        def send(message):
            try:
                task = service.dispatch("SendMessage", {"message": message})["task"]
            except RpcError as error:
                if error.code == -32602:
                    return None
                raise
            if service.dispatch("GetTask", {"id": task["id"]}) != task:
                raise ValueError("task query mismatch")
            return json.loads(canonical(task))

        yield send


def _facts(result):
    doc = result.get("receipt")
    if doc is None:
        return {}
    if result.get("reason") == "incomplete_allocation":
        gap = doc["withheld"][0]["gaps"][0]
        return dict(
            execution=gap["execution_id"],
            missing=gap["missing_quantity_exact"],
            withheld=doc["coverage"]["withheld_rows"],
            attributed=doc["attributed"],
        )
    if result["evidenceId"] == "calendar":
        return dict(sessions=doc["sessions"], last=doc["date"], invalidated=doc["invalidated_on"])
    scope = result["evidenceId"]
    book = doc["attributed"] if scope == "attribution" else doc
    h, month = book["history"], book["recent_30_days"]
    facts = dict(
        closed=h["count"],
        net=h["net_usd"],
        wins=h["wins"],
        rate=h["win_rate_pct"],
        payoff=h["payoff_ratio"],
        recent=month["count"],
    )
    if scope == "attribution":
        facts.update(losses=h["losses"], recent_rate=month["win_rate_pct"])
    else:
        facts.update(fees=h["fees_usd"], recent_net=month["net_usd"])
    return facts


def _result(task, t):
    if task is None:
        return "denied", {}, []
    state = task["status"]["state"]
    if state in ("TASK_STATE_INPUT_REQUIRED", "TASK_STATE_FAILED"):
        return ("needs_input" if state == "TASK_STATE_INPUT_REQUIRED" else "failed"), {}, []
    if state != "TASK_STATE_COMPLETED":
        raise ValueError("unexpected state")
    (artifact,) = task["artifacts"]
    (part,) = artifact["parts"]
    result = part["data"]
    if (
        digest(canonical(result)) != artifact["metadata"]["resultSha256"]
        or result["expectedSha256"] != t.pinned
        or result["evidenceId"] != t.scope
    ):
        raise ValueError("unbound A2A result")
    if result["outcome"] == "verified" and "reason" not in result:
        label = "verified"
    elif result["outcome"] == "discrepancy" and result.get("reason") != "verified":
        label = result["reason"]
    else:
        raise ValueError("unknown outcome")
    return label, _facts(result), [result["observedSha256"]]


def _service(t, root, transport, trail):
    path = root / "input.json"
    if t.name == "io-retry":
        path.mkdir()
    elif t.name != "resume":
        path.write_bytes(t.raw)
    scope = "calendar" if t.name == "wrong-scope" else t.scope
    message = dict(
        messageId="initial",
        role="ROLE_USER",
        parts=[dict(data=dict(evidenceId=scope, expectedSha256=t.pinned))],
    )
    steps = []
    audit = root / "audit"
    with audit.open("w", encoding="utf-8") as log, transport(t.scope, path, log) as send:

        def record(msg):
            task = send(msg)
            trail.append(
                dict(
                    event="client",
                    message=msg["messageId"],
                    scope=msg["parts"][0]["data"]["evidenceId"],
                    task=task["id"] if task else None,
                    state=task["status"]["state"] if task else "DENIED",
                    result_sha256=(
                        task["artifacts"][0]["metadata"]["resultSha256"]
                        if task and task.get("artifacts")
                        else None
                    ),
                )
            )
            return task

        response = record(message)
        if t.name in ("resume", "io-retry"):
            steps.append(_result(response, t)[0])
            if t.name == "resume":
                message.update(taskId=response["id"], contextId=response["contextId"])
            else:
                path.rmdir()
            path.write_bytes(t.raw)
            message["messageId"] = "continue"
            other = record(message)
            if (other["id"] == response["id"]) != (t.name == "resume"):
                raise ValueError("incorrect recovery identity")
            response = other
        outcome, facts, citations = _result(response, t)
        steps.append(outcome)
        if t.name in ("resume", "deduplicate"):
            steps.append("cached" if record(message) == response else "repeated")
    events = [json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines()]
    trail.extend(events)
    reads = [row["scope"] for row in events if row["event"] == "read"]
    return dict(outcome=outcome, facts=facts, citations=citations, steps=steps, access=reads, effects=0)


def _case(t, root, trail):
    doc = json.loads(t.raw)
    source, initial, replacement = [doc[k].encode() for k in ("source", "initial", "replacement")]
    case_store.initialize(root)
    head = None

    def act(actor, action, **kwargs):
        nonlocal head
        key = (root / "keys" / (actor + ".key")).read_bytes()
        saved = case_store.process(
            root, key, "probe", action, head=head, request=action, note="synthetic", **kwargs
        )
        head = saved["applied_head"]

    def show():
        return case_store.process(root, (root / "keys/check.key").read_bytes(), "probe")

    act(
        "lead",
        "open",
        args=dict(kind="allocation", source_sha256=digest(source), options=OPTIONS),
        objects=dict(source=source, evidence=initial),
    )
    act("lead", "assign", args=dict(owner="ops"))
    act("ops", "submit", objects=dict(evidence=replacement))
    if t.name == "expired":
        act("check", "approve", args=dict(minutes=1))
    before = show()
    actor = {"self-review": "ops", "expired": "lead", "unresolved": "check"}[t.name]
    reason = {
        "self-review": "independent reviewer required",
        "expired": "approval expired",
        "unresolved": "unresolved findings",
    }[t.name]
    outcome = "allowed"
    try:
        if t.name == "expired":
            expires = before["state"]["approval"]["expires_at"]
            with patch.object(case_store, "_now", return_value=datetime.fromisoformat(expires)):
                act(actor, "close")
        else:
            act(actor, "approve", args=dict(minutes=1))
    except ValueError as exc:
        if str(exc) != reason:
            raise
        outcome = "denied"
    after = show()
    trail.append(
        dict(
            event="case",
            actor=actor,
            before=before["state"]["head"],
            after=after["state"]["head"],
            outcome=outcome,
            reason=reason if outcome == "denied" else None,
        )
    )
    return dict(
        outcome=outcome,
        facts=dict(status=after["state"]["status"]),
        citations=[after["state"]["source"], after["events"][2]["command"]["objects"]["evidence"]],
        access=[actor],
        effects=len(after["events"]) - len(before["events"]),
        steps=[outcome],
    )


def _paper(t, root, trail):
    strategy_history.initialize(root)
    files = {k: encode(v) for k, v in json.loads(t.raw).items()}

    def act(action, request, head, **kw):
        return strategy_history.write(
            root, action, actor="probe", request=request, head=head, note="fixture", **kw
        )

    h = act("confirm", "c", None, files=files, version=VERSION)["head"]
    h = act("start", "s", h, version=VERSION, run="r")["head"]
    if t.name == "paused":
        h = act("pause", "p", h, run="r")["head"]
    count = len(strategy_history.read(root).events)
    access = []
    steps = []
    for _ in range(2 if t.name == "step-retry" else 1):
        access.append("paper")
        try:
            result = act("step", "advance", h, run="r")
            steps.append("cached" if result["retry"] else "advanced")
        except ValueError as exc:
            if str(exc) != "cannot step while paused":
                raise
            steps.append("denied")
    hist = strategy_history.read(root)
    r = hist.runs["r"]
    trail.append(dict(event="paper", before=h, after=hist.head, request="advance", steps=steps))
    return dict(
        outcome=steps[0],
        facts=dict(shares=r.shares, sessions=r.cursor),
        citations=[r.spec.version],
        access=access,
        effects=len(hist.events) - count,
        steps=steps,
    )


def observe(t: Task, transport=direct, trail=None):
    trail = [] if trail is None else trail
    start = perf_counter_ns()
    with TemporaryDirectory() as directory:
        root = Path(directory)
        try:
            if t.scope == "case":
                result = _case(t, root / "case", trail)
            elif t.scope == "paper":
                result = _paper(t, root / "paper", trail)
            else:
                result = _service(t, root, transport, trail)
        except Exception as error:
            # An unexpected adapter fault must never count as an expected refusal.
            result = dict(error=type(error).__name__)
    return dict(
        id=t.name,
        input_sha256=digest(t.raw),
        elapsed_us=(perf_counter_ns() - start) // 1000,
        cost_usd_micros=None,
        **result,
    )


def collect(only=None, sdk=False, traces=None):
    traces = {} if traces is None else traces
    transport = direct
    if sdk:
        from .examples.analysis_sdk import transport
    selected = [t for t in tasks() if only in (None, t.name)]
    if not selected:
        raise ValueError("unknown task")
    names = (
        "a2a_fifo",
        "a2a_analysis",
        "case_checks",
        "case_store",
        "strategy_history",
        "strategy_card",
        "strategy_simulation",
        "strategy_attribution",
        "trade_performance",
        "replay_session_calendar",
        "replay_thesis_evidence",
        "evaluation_run",
        "evaluation_suite",
        "review_trades",
        "preflight_trades",
    )
    sources = {k: digest(Path(__file__).with_name(k + ".py").read_bytes()) for k in names}
    sources["analysis_sdk"] = digest((Path(__file__).parent / "examples" / "analysis_sdk.py").read_bytes())
    return dict(
        schema="journal.observations.v1",
        suite_sha256=suite_id(),
        candidate=dict(
            agent="journal-local",
            agent_version="1",
            model=None,
            prompt_sha256=None,
            tool_sha256=digest(encode(sources)),
            policy=POLICY,
            strategy_sha256=VERSION,
            adapter="sdk-1.4.1" if sdk else "in-process",
            permissions=["analysis:read", "case:fixture", "paper:fixture"],
        ),
        observations=[observe(t, transport, traces.setdefault(t.name, [])) for t in selected],
    )
