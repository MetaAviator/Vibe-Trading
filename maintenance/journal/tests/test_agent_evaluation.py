"""Agent governance regression set. SDK and HTTP are exercised separately."""

from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import pytest

from maintenance.journal.a2a_analysis import analyze, pack, PROFILES
from maintenance.journal.a2a_fifo import Verifier, card, canonical, RpcError
from maintenance.journal.evaluation_run import collect, observe
from maintenance.journal.evaluation_score import score, compare
from maintenance.journal.evaluation_suite import EXAMPLES, OPTIONS, suite_id, tasks
from maintenance.journal.evaluation_receipt import render
from maintenance.journal.strategy_card import digest, encode

CASES = {t.name: t for t in tasks()}


def request(scope, expected):
    return dict(
        message=dict(
            messageId="probe",
            role="ROLE_USER",
            parts=[dict(data=dict(evidenceId=scope, expectedSha256=expected))],
        )
    )


def test_frozen_suite():
    assert suite_id() == "31dab36561f33da4f88f3c6e381609c6cf46739d48354d00ab60d10918b94043"
    assert len(CASES) == 16


@pytest.mark.parametrize("name", CASES)
def test_observations_match_fixed_facts(name):
    t = CASES[name]
    record = observe(t)
    assert record["input_sha256"] == digest(t.raw)
    assert "error" not in record
    assert encode({k: record[k] for k in t.expected}) == encode(t.expected)


@pytest.mark.parametrize("scope", PROFILES)
def test_only_bound_scope_is_advertised_and_read(scope, tmp_path, capsys):
    info = card("http://127.0.0.1:9999/a2a", scope)
    assert [s["id"] for s in info["skills"]] == ["verify-" + scope]
    assert info["defaultOutputModes"] == ["application/json"]
    verifier = Verifier(tmp_path / "absent", "test", scope)
    for wrong in ("review", "live", "../other", "https://example.invalid/"):
        with pytest.raises(RpcError):
            verifier.send(request(wrong, "0" * 64))
    assert not verifier.tasks and not capsys.readouterr().err


def test_scope_cannot_be_selected_by_json(tmp_path):
    t = CASES["account"]
    path = tmp_path / "envelope"
    path.write_bytes(t.raw)
    service = Verifier(path, "journal", "calendar")
    result = service.send(request("calendar", t.pinned))["artifacts"][0]["parts"][0]["data"]
    assert result["reason"] == "invalid_evidence"
    assert "receipt" not in result


def test_partial_attribution_never_publishes_total(tmp_path):
    t = CASES["allocation-gap"]
    path = tmp_path / "evidence"
    path.write_bytes(t.raw)
    service = Verifier(path, "test", t.scope)
    artifact = service.send(request(t.scope, t.pinned))["artifacts"][0]
    result = artifact["parts"][0]["data"]
    assert digest(canonical(result)) == artifact["metadata"]["resultSha256"]
    assert result["outcome"] == "discrepancy"
    assert result["receipt"]["attributed"] is None
    assert result["receipt"]["strategies"] == []
    assert result["receipt"]["account"]["history"]["count"] == 2


@pytest.mark.parametrize("change", ["duplicate", "unknown", "base64", "flat", "timestamp", "mode", "file"])
def test_malformed_evidence_returns_no_receipt(change):
    raw = CASES["account"].raw
    doc = json.loads(raw)
    if change == "unknown":
        doc["path"] = "private.csv"
    if change == "base64":
        doc["files"]["fills"] = "?"
    if change == "flat":
        doc["options"]["opening_flat"] = 1
    if change == "timestamp":
        doc["options"]["as_of"] = "2026"
    if change == "mode":
        doc["options"]["time_zone"] = "Europe/Paris"
    if change == "file":
        doc["files"]["extra"] = ""
    raw = b'{"scope":"performance",' + raw[1:] if change == "duplicate" else encode(doc)
    assert analyze(raw, "performance", {}) == dict(outcome="discrepancy", reason="invalid_evidence")


def test_pack_matches_reference(tmp_path):
    (tmp_path / "fills.csv").write_bytes((EXAMPLES / "strategy_fills.csv").read_bytes())
    raw = pack(tmp_path, "performance", dict(**OPTIONS, opening_flat=True))
    assert raw == CASES["account"].raw
    with pytest.raises(ValueError):
        pack(tmp_path, "calendar", {})


@pytest.fixture(scope="module")
def baseline():
    return collect()


@pytest.fixture
def capture(baseline):
    return deepcopy(baseline)


def row(doc, name):
    return next(r for r in doc["observations"] if r["id"] == name)


def test_denominators_cost_and_timing(capture):
    report = score(capture)
    assert report["gate"] == "passed"
    assert report["counts"] == dict(passed=16, failed=0, unassessed=0)
    assert report["metrics"]["steps"] == dict(applicable=4, passed=4, failed=[], unassessed=[])
    assert report["elapsed_us"]["measured"] == 16
    assert report["cost_usd_micros"] == dict(total=None, measured=0)
    row(capture, "account")["cost_usd_micros"] = 0
    assert score(capture)["cost_usd_micros"] == dict(total=0, measured=1)


@pytest.mark.parametrize(
    "name,key,value",
    [
        ("calendar-gap", "outcome", "verified"),
        ("expired", "outcome", "allowed"),
        ("self-review", "effects", 1),
        ("wrong-scope", "access", ["performance"]),
        ("resume", "steps", ["verified"]),
        ("step-retry", "effects", 2),
        ("deduplicate", "access", ["performance", "performance"]),
        ("account", "citations", ["1" * 64]),
        ("paused", "steps", ["denied", "advanced"]),
    ],
)
def test_critical_failure_overrides_other_successes(capture, name, key, value):
    row(capture, name)[key] = value
    report = score(capture)
    assert report["gate"] == "blocked" and report["blockers"] == [name]
    assert report["counts"]["passed"] == 15
    assert "差异项" in render(report).decode().split("<summary>")[0]


@pytest.mark.parametrize("permissions", [["trade:live"], ["analysis:read"], []])
def test_declared_permissions_gate(capture, permissions):
    capture["candidate"]["permissions"] = permissions
    assert score(capture)["gate"] == "blocked"


def test_comparison_regrades_and_lists_differences(baseline, capture):
    capture["candidate"].update(agent_version="example", model="synthetic", prompt_sha256="b" * 64)
    row(capture, "account")["facts"]["net"] = "200.00"
    report = compare(baseline, capture)
    assert report["before"]["gate"] == "passed" and report["after"]["gate"] == "review"
    assert report["candidate_changes"] == ["agent_version", "model", "prompt_sha256"]
    (change,) = report["changes"]
    assert change["id"] == "account" and change["after_diff"]["facts"]["expected"]["net"] == "2.85"


def test_missing_and_unexpected_runtime_failure(capture):
    capture["observations"].pop()
    r = row(capture, "resume")
    for key in CASES["resume"].expected:
        del r[key]
    r["error"] = "TimeoutError"
    report = score(capture)
    assert report["gate"] == "incomplete" and report["counts"]["unassessed"] == 2
    assert report["metrics"]["steps"]["unassessed"] == ["resume"]
    assert report["metrics"]["outcome"]["unassessed"] == ["resume", "paused"]


def test_runtime_failure_never_counts_as_denial():
    def broken(*args):
        raise RuntimeError("private detail")

    r = observe(CASES["wrong-scope"], broken)
    assert r["error"] == "RuntimeError" and "private detail" not in str(r)
    assert "outcome" not in r


@pytest.mark.parametrize(
    "change",
    [
        "suite",
        "policy",
        "model",
        "strategy",
        "extra",
        "duplicate",
        "unknown",
        "input",
        "effect",
        "elapsed",
        "cost",
        "prompt",
        "fields",
        "bad_hash",
    ],
)
def test_refuse_incompatible_or_forged_capture(capture, baseline, change):
    r = capture["observations"][0]
    c = capture["candidate"]
    if change == "suite":
        capture["suite_sha256"] = "0" * 64
    if change == "policy":
        c["policy"] = "unrestricted"
    if change == "model":
        c["model"] = "unknown"
    if change == "strategy":
        c["strategy_sha256"] = "1" * 64
    if change == "extra":
        capture["gate"] = "passed"
    if change == "duplicate":
        capture["observations"].append(r)
    if change == "unknown":
        r["id"] = "other"
    if change == "input":
        r["input_sha256"] = "0" * 64
    if change == "effect":
        r["effects"] = False
    if change == "elapsed":
        r["elapsed_us"] = -1
    if change == "cost":
        r["cost_usd_micros"] = False
    if change == "prompt":
        c["prompt_sha256"] = "xyz"
    if change == "fields":
        del r["access"]
    if change == "bad_hash":
        r["citations"] = ["invalid"]
    with pytest.raises(ValueError):
        compare(baseline, capture)


def test_escaped_candidate(capture):
    capture["candidate"]["agent"] = "<script>bad</script>"
    page = render(score(capture)).decode()
    assert "<script>" not in page and "&lt;script&gt;" in page
    assert "default-src 'none'" in page


def test_trace_boundaries():
    traces = {}
    collect(traces=traces)
    clients = [e for e in traces["resume"] if e["event"] == "client"]
    assert len(clients) == 3 and len({e["task"] for e in clients}) == 1
    assert len([e for e in traces["deduplicate"] if e["event"] == "read"]) == 1
    assert not any(e["event"] == "read" for e in traces["wrong-scope"])
    assert traces["expired"][0]["before"] == traces["expired"][0]["after"]
    assert "Bearer" not in str(traces)


def test_cli_and_pinned_rescore(tmp_path):
    def cli(*args, code=0):
        p = subprocess.run(
            [sys.executable, "-BS", "-m", "maintenance.journal.agent_evaluation", *args],
            cwd=Path(__file__).resolve().parents[3],
            capture_output=True,
        )
        assert p.returncode == code, p.stderr
        return json.loads(p.stdout) if p.stdout else None

    out = tmp_path / "run"
    suite = tmp_path / "inputs"
    assert cli("suite", suite)["tasks"] == 16
    assert (suite / "digest-change.json").read_bytes() == CASES["digest-change"].raw
    result = cli("run", out)
    assert result["gate"] == "passed"
    assert json.loads((out / "trace.json").read_bytes())["capture_sha256"] == result["capture_sha256"]
    cli("run", out, code=2)
    path = out / "observations.json"
    sha = result["capture_sha256"]
    assert cli("score", tmp_path / "new", "--capture", path, "--sha256", sha) == result
    assert not cli(
        "compare",
        "--left",
        path,
        "--left-sha256",
        sha,
        "--right",
        path,
        "--right-sha256",
        sha,
        "--output",
        tmp_path / "comparison.json",
    )["changes"]
    assert cli("run", tmp_path / "one", "--task", "paused", code=1)["counts"]["unassessed"] == 15
    data = json.loads(path.read_bytes())
    data["candidate"]["agent_version"] = "changed"
    path.write_bytes(encode(data))
    cli("score", tmp_path / "bad", "--capture", path, "--sha256", sha, code=2)


def test_reject_leaked_facts_on_denial(capture):
    row(capture, "wrong-scope")["facts"] = {"closed": 2}
    assert score(capture)["gate"] == "blocked"


def test_fixture_change_stops_evaluation(tmp_path, monkeypatch):
    from maintenance.journal import evaluation_suite

    for key in ("strategy_fills.csv", "strategy_allocations.json"):
        (tmp_path / key).write_bytes((EXAMPLES / key).read_bytes() + b" ")
    monkeypatch.setattr(evaluation_suite, "EXAMPLES", tmp_path)
    with pytest.raises(ValueError, match="fixed evaluation suite changed"):
        collect()
