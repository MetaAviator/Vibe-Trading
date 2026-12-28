"""Version isolation, minimal disclosures, audit integrity and read/revoke ordering."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from fractions import Fraction
from hashlib import sha256
import json
import re
import sqlite3

import pytest

from maintenance.journal import share_store as store
from maintenance.journal.examples.sharing_trial import ALPHA, BETA, END, FIRST, START, trial
from maintenance.journal.share_receipt import render
from maintenance.journal.strategy_card import encode
from maintenance.journal.strategy_sharing import main

GRANT = ALPHA | dict(recipient="research", starts=START, expires=END)


@pytest.fixture
def desk(tmp_path, monkeypatch):
    folder = tmp_path / "private"
    store.initialize(folder, ["research", "review"])
    monkeypatch.setattr(store, "_now", lambda: START)
    return folder


def run(root, actor="owner", action="audit", **fields):
    token = (root / "keys" / (actor + ".key")).read_bytes() if actor else b"a-private-invalid-key"
    return store.process(root, token, action, **fields)


def grant(root, **kwargs):
    return run(root, "owner", "grant", **(GRANT | kwargs))


@pytest.mark.parametrize("members", [[], ["owner"], ["Unknown"], ["abc", "ABC"], ["../key"], ["a/b"]])
def test_separate_aliases(tmp_path, members):
    with pytest.raises(ValueError):
        store.initialize(tmp_path / "private", members)
    assert not (tmp_path / "private").exists()


@pytest.mark.parametrize(
    "actor,action,request_data,reason",
    [
        ("review", "read", ALPHA, "wrong_recipient"),
        ("owner", "read", ALPHA, "wrong_recipient"),
        ("research", "read", ALPHA | dict(strategy="Beta"), "outside_version"),
        ("research", "read", ALPHA | dict(version="1"), "outside_version"),
        ("research", "read", BETA, "unknown_grant"),
        ("review", "revoke", dict(grant_id="G1"), "owner_only"),
        ("research", "grant", GRANT, "owner_only"),
        ("research", "audit", {}, "owner_only"),
        ("research", "read", ALPHA | dict(recipient="review"), "bad_request"),
        ("research", "read", ALPHA | dict(at=START), "bad_request"),
        ("research", "read", ALPHA | dict(version="*"), "bad_request"),
        ("research", "download_raw", ALPHA, "bad_request"),
        (None, "read", ALPHA, "invalid_key"),
    ],
)
def test_denied_attempt_committed_without_opening_objects(
    desk, monkeypatch, actor, action, request_data, reason
):
    grant(desk)
    with monkeypatch.context() as guard:
        guard.setattr(store, "_get", lambda *a: pytest.fail("accessed evidence"))
        with pytest.raises(PermissionError, match="^access denied$"):
            run(desk, actor, action, **request_data)
    report = run(desk)
    event = report["events"][1]
    assert event["decision"] == reason
    assert event["actor"] == (actor or "unknown")
    assert "result_sha256" not in event
    assert b"a-private-invalid-key" not in encode(report)
    assert run(desk, "research", "read", **ALPHA)["issued"] == 1


@pytest.mark.parametrize(
    "options,reason",
    [
        (dict(recipient="unknown"), "unknown_recipient"),
        (dict(version="77"), "unavailable_version"),
        (dict(starts=END), "invalid_interval"),
        (dict(expires=START), "invalid_interval"),
        (dict(starts="2026-01-01"), "bad_request"),
    ],
)
def test_bad_grant_never_becomes_effective(desk, options, reason):
    with pytest.raises(PermissionError):
        grant(desk, **options)
    with pytest.raises(PermissionError):
        run(desk, "research", "read", **ALPHA)
    assert [e["decision"] for e in run(desk)["events"]] == [reason, "unknown_grant", "allowed"]


def test_start_inclusive_expiry_exclusive_and_rollback(desk, monkeypatch):
    clock = ["2026-02-01T23:59:59Z"]
    monkeypatch.setattr(store, "_now", lambda: clock[0])
    grant(desk)
    with pytest.raises(PermissionError):
        run(desk, "research", "read", **ALPHA)
    for at in (START, "2026-02-02T23:59:59Z"):
        clock[0] = at
        assert run(desk, "research", "read", **ALPHA)["accessed_at"] == at
    clock[0] = END
    with pytest.raises(PermissionError):
        run(desk, "research", "read", **ALPHA)
    assert [e["decision"] for e in run(desk)["events"]][1:-1] == [
        "not_started",
        "allowed",
        "allowed",
        "expired",
    ]
    clock[0] = START
    with pytest.raises(ValueError, match="backwards"):
        run(desk, "research", "read", **ALPHA)


def test_revocation_cannot_be_reused_or_applied_to_another_grant(desk):
    grant(desk)
    grant(desk, **FIRST, recipient="review")
    first = run(desk, "research", "read", **ALPHA)
    assert first["snapshot"]["windows"]["history"]["net_usd"] == "10.00"
    assert run(desk, "owner", "revoke", grant_id="G1")["revoked"] == 4
    with pytest.raises(PermissionError):
        grant(desk)
    for _ in range(2):
        with pytest.raises(PermissionError):
            run(desk, "research", "read", **ALPHA)
    assert run(desk, "review", "read", **FIRST)["snapshot"]["windows"]["history"]["net_usd"] == "0.95"
    events = run(desk)["events"]
    assert events[4]["decision"] == "id_used"
    assert events[5]["revoked_by"] == events[6]["revoked_by"] == 4


def test_snapshot_pinned_at_grant(desk, monkeypatch):
    grant(desk)
    monkeypatch.setattr(store, "snapshot", lambda *_: pytest.fail("rebuilt after issue"))
    first = run(desk, "research", "read", **ALPHA)
    second = run(desk, "research", "read", **ALPHA)
    assert first["snapshot"] == second["snapshot"] and first["access"] != second["access"]


def test_ordering_with_concurrent_revocation(desk):
    grant(desk)

    def access(i):
        if i == 4:
            return run(desk, "owner", "revoke", grant_id="G1")
        try:
            return run(desk, "research", "read", **ALPHA)
        except PermissionError:
            return None

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(access, range(10)))
    cutoff = results[4]["revoked"]
    assert all(x["access"] < cutoff for x in results if x and "access" in x)
    events = run(desk)["events"]
    assert len(events) == 12
    assert all(e["decision"] == "revoked" for e in events[cutoff:-1])


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM events WHERE seq=2",
        "DELETE FROM events WHERE seq=1",
        "UPDATE events SET payload=cast(replace(cast(payload as text),'revoke','grant') as blob) WHERE seq=2",
        "UPDATE events SET payload=replace(cast(payload as text),'revoke','grant') WHERE seq=2",
        "UPDATE state SET policy=replace(cast(policy as text),'research','other')",
    ],
)
def test_tampering_cannot_undo_revocation(desk, sql):
    grant(desk)
    run(desk, "owner", "revoke", grant_id="G1")
    with closing(sqlite3.connect(desk / "sharing.sqlite")) as db, db:
        db.execute(sql)
    with pytest.raises(ValueError):
        run(desk, "research", "read", **ALPHA)


@pytest.mark.parametrize("field", ["snapshot_sha256", "trace_sha256"])
def test_lost_evidence_prevents_release_but_leaves_auditable_denial(desk, field):
    grant(desk)
    key = run(desk)["events"][0][field]
    with closing(sqlite3.connect(desk / "sharing.sqlite")) as db, db:
        db.execute("DELETE FROM objects WHERE hash=?", (key,))
    with pytest.raises(PermissionError):
        run(desk, "research", "read", **ALPHA)
    audit = run(desk)
    assert audit["events"][-2]["decision"] == "evidence_gap"
    assert audit["traces"] == {"1": None}
    assert "证据缺失" in render(audit).decode()


def test_no_response_without_audit_commit(desk):
    grant(desk)
    with closing(sqlite3.connect(desk / "sharing.sqlite")) as db, db:
        db.execute("CREATE TRIGGER stop BEFORE INSERT ON events BEGIN SELECT RAISE(ABORT,'blocked'); END")
    with pytest.raises(sqlite3.IntegrityError, match="blocked"):
        run(desk, "research", "read", **ALPHA)


def test_cli_no_private_output_on_denial(tmp_path, monkeypatch):
    root = tmp_path / "desk"
    monkeypatch.setattr(store, "_now", lambda: START)
    assert main(["init", str(root), "--recipients", "research", "review"]) == 0

    def request(action, actor, **fields):
        args = [action, str(root), "--key", str(root / "keys" / (actor + ".key"))]
        for k, v in fields.items():
            args.extend(["--" + k.replace("_", "-"), str(v)])
        return main(args)

    assert request("grant", "owner", **GRANT) == 0
    assert request("read", "review", **ALPHA, output=tmp_path / "denied") == 3
    assert request("audit", "review", output=tmp_path / "denied") == 3
    assert request("read", "research", **ALPHA, output=root / "unsafe") == 2
    assert request("read", "research", **ALPHA, output=tmp_path / "ok") == 0
    assert request("read", "research", **ALPHA, output=tmp_path / "ok") == 2
    assert request("revoke", "owner", grant_id="G1") == 0
    assert request("read", "research", **ALPHA, output=tmp_path / "denied") == 3
    assert request("audit", "owner", output=tmp_path / "owner") == 0
    assert not (tmp_path / "denied").exists()
    assert not (root / "unsafe").exists()
    assert (tmp_path / "ok/index.html").exists()
    assert b"revoked" in (tmp_path / "owner/index.json").read_bytes()


def test_all_evidence_links_and_disclosure_boundaries(tmp_path):
    root = tmp_path / "reports"
    trial(root)
    audit = json.loads((root / "owner/index.json").read_bytes())
    prior = None
    for event in audit["events"]:
        assert event["previous"] == prior
        prior = event.pop("hash")
        assert sha256(encode(event)).hexdigest() == prior
    assert prior == audit["head"]
    assert len(audit["events"]) == 17
    assert sum(e["decision"] != "allowed" for e in audit["events"]) == 9
    for case, expected, raw_ids in [
        ("alpha1", (0, 1, "0.95", "0.05"), ["F01", "F02"]),
        ("alpha2", (1, 1, "10.00", "0.00"), ["F03", "F05"]),
        ("beta1", (1, 2, "-8.10", "0.10"), ["F01", "F02", "F04", "F05"]),
    ]:
        raw = (root / case / "index.json").read_bytes()
        html = (root / case / "index.html").read_bytes()
        for hidden in (
            "../",
            "research",
            "review",
            "owner",
            "account",
            "portfolio",
            "decision_id",
            "run_id",
            "order_id",
            "F01",
            "F05",
            "AAA",
            "BBB",
            "2025-12-23",
            "Alpha" if case == "beta1" else "Beta",
        ):
            assert hidden.encode() not in raw + html
        result = json.loads(raw)
        s = result["snapshot"]
        read = audit["events"][result["access"] - 1]
        issued = audit["events"][result["issued"] - 1]
        trace = audit["traces"][str(result["issued"])]
        assert sha256(raw).hexdigest() == read["result_sha256"]
        assert sha256(encode(s)).hexdigest() == issued["snapshot_sha256"]
        assert sha256(encode(trace)).hexdigest() == issued["trace_sha256"]
        assert [e["fill"]["id"] for e in trace["evidence"].values()] == raw_ids
        history = s["windows"]["history"]
        assert (
            s["windows"]["recent_30_days"]["count"],
            history["count"],
            history["net_usd"],
            history["fees_usd"],
        ) == expected
        assert history["payoff_ratio"] == ("0.1900" if case == "beta1" else None)
        for label, sample in s["samples"].items():
            assert sum(Fraction(f["fee_exact"]) for f in sample["fills"]) == Fraction(sample["fees_exact"])
            for f in sample["fills"]:
                item = trace["evidence"][f["ref"]]
                assert item["sample"] == label and item["fill"]["fee"] == f["fee_exact"]
                assert item["raw"].startswith(item["fill"]["id"] + ",")
    for path in root.glob("*/index.html"):
        page = path.read_text(encoding="utf-8")
        ids = re.findall(r' id="([^"]+)"', page)
        assert len(ids) == len(set(ids))
        for link in re.findall(r'href="([^"]+)"', page):
            assert link[1:] in ids if link.startswith("#") else (path.parent / link).is_file()
