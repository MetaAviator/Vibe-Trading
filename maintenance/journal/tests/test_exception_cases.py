"""Local case workflow, integrity, role separation and regression probes."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from maintenance.journal import case_store as store
from maintenance.journal.case_receipt import render
from maintenance.journal.examples.exception_trial import trial

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
CSV = (EXAMPLES / "strategy_fills.csv").read_bytes()
FULL = (EXAMPLES / "strategy_allocations.json").read_bytes()
OPTIONS = {"as_of": "2026-01-31 15:00:00", "time_zone": "UTC"}
NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def encode(value):
    return json.dumps(value).encode()


def digest(raw):
    return sha256(raw).hexdigest()


def gap():
    doc = json.loads(FULL)
    doc["allocations"].pop()
    return encode(doc)


@pytest.fixture
def team(tmp_path):
    root = tmp_path / "audit"
    store.initialize(root)
    return root


def act(root, who, action, request, prior=None, objects=None, **args):
    key = (root / "keys" / (who + ".key")).read_bytes()
    return store.process(
        root,
        key,
        "C1",
        action,
        request=request,
        head=prior,
        note="check <script>",
        args=args,
        objects=objects,
    )["applied_head"]


def show(root, **kwargs):
    return store.process(root, (root / "keys/check.key").read_bytes(), "C1", **kwargs)


def start(root, kind="allocation", source=CSV, bad=None, **extra):
    return act(
        root,
        "lead",
        "open",
        "start",
        objects=dict(source=source, evidence=bad or gap(), **extra),
        kind=kind,
        options=OPTIONS if kind == "allocation" else {},
        source_sha256=digest(source),
    )


def assign(root):
    return act(root, "lead", "assign", "assign", start(root), owner="ops")


def submit(root):
    return act(root, "ops", "submit", "supply", assign(root), objects={"evidence": FULL})


def approve(root):
    return act(root, "check", "approve", "review", submit(root), minutes=10)


def test_persistent_replay_and_export(team, tmp_path):
    approved = approve(team)
    last = act(team, "lead", "close", "close", approved)
    export = tmp_path / "export"
    record = show(team, head=last, export=export)
    assert record["state"]["status"] == "closed"
    assert record["state"]["approval"]["reviewer"] == "check"
    assert (export / "v1-source").read_bytes() == CSV
    assert (export / "v1-evidence").read_bytes() == gap()
    assert (export / "v2-evidence").read_bytes() == FULL
    assert record["events"][0]["result"]["check"]["issues"][0]["gaps"][0]["line"] == 6
    assert [e["command"]["prior"] for e in record["events"]] == [None] + [
        e["head"] for e in record["events"][:-1]
    ]
    with pytest.raises(FileExistsError):
        show(team, export=export)
    assert act(team, "lead", "close", "close", approved) == last
    with pytest.raises(ValueError, match="closed"):
        act(team, "ops", "submit", "retry", last, objects={"evidence": FULL})
    html = render(record)
    assert b"<script>" not in html and b"&lt;script&gt;" in html and b"default-src 'none'" in html
    assert b"F05" in html and last.encode() in html
    assert all(key.read_bytes() not in html for key in (team / "keys").iterdir())


@pytest.mark.parametrize("actor", ["ops", "lead", "data"])
def test_no_self_or_unrelated_review(team, actor):
    head = submit(team)
    with pytest.raises(ValueError, match="reviewer"):
        act(team, actor, "approve", "bad", head, minutes=30)
    assert show(team)["state"]["head"] == head


@pytest.mark.parametrize("actor", ["ops", "data", "check"])
def test_only_coordinator_closes(team, actor):
    head = approve(team)
    with pytest.raises(ValueError, match="coordinator"):
        act(team, actor, "close", "bad", head)


def test_no_wrong_desk_or_unassigned_submission(team):
    head = start(team)
    with pytest.raises(ValueError, match="owner role"):
        act(team, "lead", "assign", "wrong", head, owner="data")
    with pytest.raises(ValueError, match="owner required"):
        act(team, "ops", "submit", "early", head, objects={"evidence": FULL})
    assigned = act(team, "lead", "assign", "ok", head, owner="ops")
    with pytest.raises(ValueError, match="owner required"):
        act(team, "data", "submit", "bad", assigned, objects={"evidence": FULL})
    with pytest.raises(ValueError, match="approval required"):
        act(team, "lead", "close", "bad", assigned)


def test_reject_unresolved_return_correct_and_close(team):
    head = assign(team)
    pending = act(team, "ops", "submit", "bad", head, objects={"evidence": gap()})
    with pytest.raises(ValueError, match="unresolved"):
        act(team, "check", "approve", "bad-review", pending, minutes=30)
    returned = act(team, "check", "return", "return", pending)
    with pytest.raises(ValueError, match="submission"):
        act(team, "check", "approve", "bad-review", returned, minutes=30)
    new = act(team, "ops", "submit", "new", returned, objects={"evidence": FULL})
    approved = act(team, "check", "approve", "ok", new, minutes=2)
    act(team, "lead", "close", "done", approved)
    assert show(team)["state"]["revision"] == 3


def test_stale_head_and_superseded_approval(team):
    approved = approve(team)
    newer = act(team, "ops", "submit", "replacement", approved, objects={"evidence": FULL + b"\n"})
    with pytest.raises(ValueError, match="stale"):
        act(team, "lead", "close", "close", approved)
    with pytest.raises(ValueError, match="approval required"):
        act(team, "lead", "close", "close", newer)
    assert show(team)["state"]["approval"] is None
    with pytest.raises(ValueError, match="unexpected case head"):
        show(team, head=approved)


def test_expiry_boundary_renewal_and_historical_validity(team, monkeypatch):
    monkeypatch.setattr(store, "_now", lambda: NOW)
    old = approve(team)
    monkeypatch.setattr(store, "_now", lambda: NOW + timedelta(minutes=10))
    with pytest.raises(ValueError, match="expired"):
        act(team, "lead", "close", "expire", old)
    fresh = act(team, "check", "approve", "renew", old, minutes=1)
    act(team, "lead", "close", "close", fresh)
    monkeypatch.setattr(store, "_now", lambda: NOW + timedelta(days=5))
    assert show(team)["state"]["status"] == "closed"


@pytest.mark.parametrize("minutes", [0, -1, True, 0.5])
def test_invalid_lifetime(team, minutes):
    prior = submit(team)
    with pytest.raises(ValueError, match="lifetime"):
        act(team, "check", "approve", "invalid", prior, minutes=minutes)


def test_concurrent_retries_are_idempotent(team):
    head = assign(team)

    def retry(_):
        return act(team, "ops", "submit", "same", head, objects={"evidence": FULL})

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert len(set(pool.map(retry, range(6)))) == 1
    assert len(show(team)["events"]) == 3
    with pytest.raises(ValueError, match="request ID"):
        act(team, "ops", "submit", "same", head, objects={"evidence": gap()})


def test_competing_commands_cannot_both_advance(team):
    head = submit(team)

    def attempt(command):
        try:
            act(team, "check", command, command, head, **({"minutes": 10} if command == "approve" else {}))
            return "applied"
        except ValueError as exc:
            return str(exc)

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(attempt, ["approve", "return"])) == ["applied", "stale case head"]
    assert len(show(team)["events"]) == 4


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE objects SET payload=x'00'",
        "DELETE FROM objects",
        "UPDATE events SET payload=x'00' WHERE seq=2",
        "DELETE FROM events WHERE seq=2",
    ],
)
def test_storage_damage_blocks_closure(team, sql):
    last = approve(team)
    with sqlite3.connect(team / "cases.sqlite") as db:
        db.execute(sql)
    with pytest.raises(ValueError, match="integrity|evidence"):
        act(team, "lead", "close", "closed", last)


def test_invalid_key_and_changed_team(team):
    start(team)
    with pytest.raises(ValueError, match="key"):
        store.process(team, b"wrong", "C1")
    path = team / "team.json"
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="team"):
        show(team)


def test_source_digest_and_no_clean_case(team):
    with pytest.raises(ValueError, match="SHA256"):
        act(
            team,
            "lead",
            "open",
            "try",
            objects={"source": CSV, "evidence": gap()},
            kind="allocation",
            source_sha256="0" * 64,
            options=OPTIONS,
        )
    with pytest.raises(ValueError, match="no exception"):
        start(team, bad=FULL)
    with pytest.raises(ValueError, match="unknown case"):
        show(team)


def test_no_reassignment_or_scope_switch(team):
    head = assign(team)
    for old, new in [(b"Alpha", b"Other"), (b"demo", b"other"), (b"D01-A1", b"D99-A1")]:
        with pytest.raises(ValueError, match="changed"):
            act(team, "ops", "submit", "bad", head, objects={"evidence": FULL.replace(old, new)})
    assert len(show(team)["events"]) == 2


def test_existing_partial_quantity_can_be_completed(team):
    doc = json.loads(FULL)
    doc["allocations"][1]["quantity"] = "1.5"
    first = start(team, bad=encode(doc))
    assigned = act(team, "lead", "assign", "assign", first, owner="ops")
    act(team, "ops", "submit", "fix", assigned, objects={"evidence": FULL})
    assert show(team)["state"]["check"]["issues"] == []


def test_cli_demo_in_separate_processes(tmp_path):
    root = tmp_path / "trial"
    record = trial(root)
    assert record["state"]["status"] == "closed"
    cli = [
        sys.executable,
        "-BS",
        "-m",
        "maintenance.journal.exception_cases",
        "list",
        str(root),
        "--key",
        str(root / "keys/check.key"),
    ]
    assert json.loads(subprocess.check_output(cli))["cases"][0]["head"] == record["state"]["head"]
    cli[-1] = str(root / "team.json")
    denied = subprocess.run(cli, capture_output=True)
    assert denied.returncode == 2 and not denied.stdout


def statement():
    return dict(
        id="S",
        scope="synthetic USD",
        executions={"a": ["ABC", "buy", "2", "5", "0.05"], "b": ["ABC", "sell", "1", "6", "-0.01"]},
        net_trade_cash="-4.04",
        ending_positions={"ABC": "1"},
    )


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (lambda s: s["executions"].pop("b"), "missing_execution"),
        (lambda s: s["executions"].update(extra=s["executions"]["a"]), "extra_execution"),
        (lambda s: s["executions"]["a"].__setitem__(4, "0.2"), "fee"),
        (lambda s: s["executions"]["b"].__setitem__(3, "9"), "price"),
        (lambda s: s.update(net_trade_cash="-4"), "cash"),
        (lambda s: s["ending_positions"].update(ABC="0"), "position"),
        (lambda s: s["ending_positions"].clear(), "position"),
    ],
)
def test_statement_reconciliation(team, change, code):
    csv = (
        CSV.splitlines()[0]
        + b"\na,2026-01-01 10:00:00,ABC,buy,2,5,10,0.05,USD\nb,2026-01-02 10:00:00,ABC,sell,1,6,6,-0.01,USD\n"
    )
    broken = statement()
    change(broken)
    head = start(team, "statement", csv, encode(broken))
    (issue,) = show(team)["state"]["check"]["issues"]
    assert issue["code"] == code
    head = act(team, "lead", "assign", "assign", head, owner="ops")
    with pytest.raises(ValueError, match="scope"):
        act(
            team,
            "ops",
            "submit",
            "wrong",
            head,
            objects={"evidence": encode(dict(statement(), scope="other"))},
        )
    head = act(team, "ops", "submit", "fixed", head, objects={"evidence": encode(statement())})
    assert not show(team)["state"]["check"]["issues"]
    approved = act(team, "check", "approve", "ok", head, minutes=10)
    act(team, "lead", "close", "close", approved)


def replay(missing, reason="check next session", last=53):
    days = ["2026-01-05", "2026-01-06", "2026-01-07"]
    bars = [dict(time=day, close=price) for day, price in zip(days, [50, 52, last], strict=True)]
    if missing:
        bars.pop(1)
    ident = "broken" if missing else "original"
    snapshot = encode(
        dict(
            symbol="ABC",
            source="synthetic",
            snapshotId=ident,
            currency="USD",
            adjustment="raw",
            decisionDate=days[0],
            bars=bars,
        )
    )
    source = dict(
        kind="local_snapshot",
        label="synthetic",
        snapshot_id=ident,
        adjustment="raw",
        snapshot_sha256=digest(snapshot),
    )
    decision = dict(
        schema_version=2,
        kind="replay_thesis_decision",
        source=source,
        case_id="ABC",
        cutoff=days[0],
        reference_close_cents=5000,
        decision="pass",
        reason=reason,
        currency="USD",
        direction="up",
        sessions=1,
        invalidation_cents=4900,
    )
    obs = bars[1]
    review = dict(
        schema_version=1,
        kind="replay_thesis_review",
        decision_json=json.dumps(decision),
        observations=[dict(date=obs["time"], close_cents=obs["close"] * 100)],
        result=dict(date=obs["time"], direction_matched=True, invalidated_on=None),
    )
    return dict(evidence=encode(review), snapshot=snapshot)


def test_calendar_requires_same_thesis_snapshot_history_and_full_repair(team):
    dates = encode(["2026-01-05", "2026-01-06", "2026-01-07"])
    broken = replay(True)
    head = start(team, "calendar", dates, broken["evidence"], snapshot=broken["snapshot"])
    result = show(team)["state"]["check"]
    assert result["issues"][0]["expected"] == "2026-01-06"
    assert result["issues"][0]["observed"] == "2026-01-07"
    assert result["review_sha256"] == digest(broken["evidence"])
    with pytest.raises(ValueError, match="owner role"):
        act(team, "lead", "assign", "ops", head, owner="ops")
    assigned = act(team, "lead", "assign", "desk", head, owner="data")
    with pytest.raises(ValueError, match="scope"):
        act(team, "data", "submit", "new", assigned, objects=replay(False, reason="different"))
    with pytest.raises(ValueError, match="bars changed"):
        act(team, "data", "submit", "bad", assigned, objects=replay(False, last=60))
    with pytest.raises(ValueError, match="snapshot SHA256"):
        act(team, "data", "submit", "id", assigned, objects=dict(replay(False), snapshot=broken["snapshot"]))
    fixed = act(team, "data", "submit", "repair", assigned, objects=replay(False))
    checked = act(team, "check", "approve", "verified", fixed, minutes=5)
    act(team, "lead", "close", "done", checked)
    assert show(team)["state"]["status"] == "closed"


def test_custom_team_only_assignee_may_supply(tmp_path):
    root = tmp_path / "desk"
    store.initialize(root, dict(store.DEFAULT_TEAM, another="trade_operations"))
    head = assign(root)
    with pytest.raises(ValueError, match="owner required"):
        act(root, "another", "submit", "fix", head, objects={"evidence": FULL})


def test_replay_recomputes_even_if_recorded_result_and_hash_are_changed(team):
    submit(team)
    with sqlite3.connect(team / "cases.sqlite") as db:
        item = json.loads(db.execute("SELECT payload FROM events WHERE seq=3").fetchone()[0])
        item["result"]["check"]["coverage"]["attributed_rows"] = 900
        data = encode(item)
        db.execute("UPDATE events SET payload=?,digest=? WHERE seq=3", (data, digest(data)))
    with pytest.raises(ValueError, match="replay disagrees"):
        show(team)


def test_allocation_review_binds_both_windows_to_evidence_and_closure(team, tmp_path):
    head = submit(team)
    pending = show(team, head=head)
    assert pending["state"]["status"] == "pending" and pending["state"]["approval"] is None
    with pytest.raises(ValueError, match="approval required"):
        act(team, "lead", "close", "early", head)
    approved = act(team, "check", "approve", "approve", head, minutes=15)
    last = act(team, "lead", "close", "close", approved)
    folder = tmp_path / "receipt"
    record = show(team, head=last, export=folder)
    assert pending["performance"] == record["performance"]
    initial, _, submitted, review, closed = record["events"]
    before, after = record["performance"]["v1"], record["performance"]["v2"]
    assert before["account"] == after["account"]
    assert before["coverage"]["withheld_rows"] == 3
    assert after["coverage"]["attributed_rows"] == 5
    assert before["attributed"]["recent_30_days"]["win_rate_pct"] is None
    assert before["attributed"]["history"]["count"] == 2
    recent, total = after["attributed"]["recent_30_days"], after["attributed"]["history"]
    assert (recent["count"], recent["win_rate_pct"], recent["payoff_ratio"]) == (2, "50.00", "1.0000")
    assert (total["count"], total["win_rate_pct"], total["payoff_ratio"]) == (4, "75.00", "0.4283")
    assert total["net_usd"] == after["account"]["history"]["net_usd"] == "2.85"
    assert total["fees_usd"] == "0.15"
    for n, event in enumerate([initial, submitted], 1):
        raw = (folder / f"v{n}-performance.json").read_bytes()
        report = json.loads(raw)
        assert report == record["performance"][f"v{n}"]
        assert report["manifest_sha256"] == event["command"]["objects"]["evidence"]
        assert report["account"]["source_sha256"] == digest(CSV)
        assert digest(raw) == event["result"]["check"]["performance_sha256"]
    for event in [review, closed]:
        result = event["result"]
        assert result["approval"]["submission"] == submitted["result"]["submission"]
        assert result["check"]["performance_sha256"] == digest(raw)
    html = render(record).decode()
    assert 'href="#v2"' in html and 'id="v2"' in html
    assert "F05 · 原行 6" in html and "0.4283" in html and digest(raw) in html


def test_changed_performance_blocks_close_even_if_coverage_is_unchanged(team, monkeypatch):
    from maintenance.journal import case_checks

    approved = approve(team)
    original = case_checks.attribution

    def changed(source, manifest, **options):
        report = original(source, manifest, **options)
        if manifest == FULL:
            report["attributed"]["history"]["net_usd"] = "99.00"
        return report

    with monkeypatch.context() as patch:
        patch.setattr(case_checks, "attribution", changed)
        with pytest.raises(ValueError, match="replay disagrees"):
            act(team, "lead", "close", "no", approved)
    assert show(team, head=approved)["state"]["status"] == "approved"


def test_shared_aaa_repair_restores_withheld_cycle_only(team):
    from maintenance.journal.tests.test_attribution_integration import shared_aaa

    source, complete = shared_aaa()
    partial = dict(complete, allocations=[
        a for a in complete["allocations"] if (a["execution_id"], a["run_id"]) != ("S15", "A2")
    ])
    head = start(team, source=source, bad=encode(partial))
    head = act(team, "lead", "assign", "assign", head, owner="ops")
    head = act(team, "ops", "submit", "fix", head, objects={"evidence": encode(complete)})
    head = act(team, "check", "approve", "approve", head, minutes=15)
    head = act(team, "lead", "close", "close", head)
    reports = show(team, head=head)["performance"]
    before, after = reports["v1"], reports["v2"]
    assert before["withheld"][0]["gaps"] == [dict(execution_id="S15", line=13, missing_quantity_exact="1")]
    assert before["account"] == after["account"]
    assert before["reconciliation"]["closed_net_minus_account_usd"] is None
    for window, count, net, fees in [("recent_30_days", 9, "2.00", "0.27"), ("history", 12, "1.00", "0.36")]:
        initial, corrected = before["attributed"][window], after["attributed"][window]
        assert initial["count"] + 3 == corrected["count"] == count
        assert (corrected["net_usd"], corrected["fees_usd"]) == (net, fees)
        assert after["reconciliation"]["closed_net_minus_account_usd"][window] == "0.00"
    assert before["attributed"]["history"]["net_usd"] == "-1.00"
    assert after["reconciliation"]["attributed"]["positions_exact"] == {"AAA": "6"}
    restored = after["strategies"][0]["versions"][1]["closed"][2]["fills"][-1]
    assert (restored["id"], restored["run_id"], restored["fee"]) == ("S15", "A2", "1/50")
