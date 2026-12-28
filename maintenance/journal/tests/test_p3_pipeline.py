"""No downstream release without a single, complete, currently authorized batch."""

from collections import Counter
from fractions import Fraction
from hashlib import sha256
import json
import re

import pytest

from maintenance.journal import p3_pipeline as pipeline, share_store, venue_access
from maintenance.journal.examples import p3_trial as trial
from maintenance.journal.strategy_card import encode

V1 = dict(grant_id="G1", strategy="Blend", version="1")
OWNER = dict(**V1, recipient="research", starts=trial.START, expires=trial.END)


@pytest.fixture
def desk(tmp_path, monkeypatch):
    root = tmp_path / "private"
    trial.prepare(root, "index")
    monkeypatch.setattr(share_store, "_now", lambda: trial.ACCESS)
    return root


def review(root):
    return pipeline._review(root, trial.ACCESS)


def audit(root):
    return trial.run(root, "owner", "audit")


def issue(root):
    trial.run(root, "owner", "grant", **OWNER)


def read(root):
    return trial.run(root, "research", "read", **V1)


def test_join_all_rows_and_reconcile_native_totals(desk):
    b = review(desk)
    assert b["status"] == "ready" and len(b["assignments"]) == 11
    assert b["checks"]["harbor"]["equity_preflight"]["position_check"] == "unbalanced"
    assert set(b["normalized"]) == {"north"}
    assert b["market"]["combined"]["net"] == "52.1175"
    assert b["market"]["visible_fees"] == dict(USD="0.417", EUR="0.03", XCO="0.00025")
    assert b["market"]["fills"][0]["context"]["events"] == ["E1", "A1"]
    assert b["market"]["fills"][1]["context"]["events"] == ["E1", "A1", "A2"]
    assert len(b["market"]["evidence"]) == 23
    net = Fraction()
    fees = Counter()
    seen = set()
    for version, count, pnl in [("1", 7, "22.3275"), ("2", 4, "29.79")]:
        public, trace = pipeline.version_snapshot(b, version)
        assert public["net_usd"] == pnl and public["fill_count"] == count
        assert public["closed_count"] == 1
        assert ("F1" in trace["research"]) == (version == "1")
        net += Fraction(pnl)
        fees.update({k: Fraction(v) for k, v in public["fees"].items()})
        for proof in trace["evidence"].values():
            r = proof["row"]
            assert r["id"] not in seen
            seen.add(r["id"])
            entry = proof["statement"]
            assert entry["fields"]["venue"] == r["venue"]
            assert entry["fields"]["execution_id"] == r["trade"]["execution_id"]
            assert entry["normalized"]["fee"] == r["trade"]["fee"]
            assert entry["normalized"]["fee_asset"] == r["trade"]["fee_asset"]
            assert proof["assignment"]["fee_line"] == entry["line"]
            assert proof["assignment"]["version"] == version
            assert r["refs"][0]["raw"] in (desk / "venues" / r["venue"] / "trades.csv").read_text(encoding="utf-8")
    assert seen == set(b["assignments"])
    assert net == Fraction(b["market"]["combined"]["net"])
    assert fees == {k: Fraction(v) for k, v in b["market"]["visible_fees"].items()}


@pytest.mark.parametrize("case,status", list(trial.CASES.items())[1:])
def test_no_partial_grant(tmp_path, monkeypatch, case, status):
    root = tmp_path / case
    trial.prepare(root, case)
    monkeypatch.setattr(share_store, "_now", lambda: trial.ACCESS)
    b = review(root)
    assert b["status"] == status
    with pytest.raises(PermissionError):
        issue(root)
    info = audit(root)
    assert not info["traces"] and info["events"][0]["decision"] == status
    if case == "restricted":
        assert set(b) == {"status", "reason"}
    if case == "missing":
        assert (
            next(p for p in b["checks"]["orbit"]["pairs"] if p["execution_id"] == "T4")["reason"]
            == "missing_evidence"
        )
    if case == "mismatch":
        north = b["checks"]["north"]
        assert north["compared_totals"]["USD"]["delta"] == "0" and north["mismatches"] == 2
    if case == "late":
        assert "H-JAN-EXT" not in encode(b).decode()
    if case == "fx":
        assert b["market"]["combined"]["net"] is None
        assert b["market"]["native"]["EUR"]["net"] == "0.77"
    if case == "quote":
        assert b["market"]["native"]["EUR"]["net"] is None
    if case == "allocation":
        assert b["unassigned"] == ["orbit-T5"]
    if case == "settlement":
        assert b["counts"]["pending"] == 1 and "checks" not in b


def test_deny_before_loading_unauthorized_archive(tmp_path, monkeypatch):
    root = tmp_path / "test"
    trial.prepare(root, "restricted")
    monkeypatch.setattr(venue_access, "load", lambda *_: pytest.fail("read before authorization"))
    assert review(root)["reason"] == "venue_denied"


@pytest.mark.parametrize(
    "change,reason",
    [
        ("revoked", "source_denied"),
        ("source", "source_denied"),
        ("statement", "fee_gap"),
        ("assignment", "version_gap"),
        ("changed_feed", "batch_changed"),
        ("missing_feed", "research_gap"),
        ("late", "fee_gap"),
        ("invalid_clock", "input_gap"),
        ("bad_key", "source_denied"),
    ],
)
def test_cached_snapshot_cannot_override_source_gate(desk, change, reason):
    issue(desk)
    assert read(desk)["snapshot"]["fill_count"] == 7
    folder = desk / "inputs"
    if change == "revoked":
        venue_access.revoke(desk / "venues")
    elif change == "source":
        (desk / "venues/north/trades.csv").write_bytes(b"changed")
    elif change == "statement":
        (folder / "north.fees.csv").unlink()
    elif change == "assignment":
        (folder / "versions.csv").unlink()
    elif change == "changed_feed":
        f = folder / "research.csv"
        f.write_bytes(f.read_bytes().replace(b",1.1", b",1.2"))
        assert review(desk)["status"] == "ready"
    elif change == "missing_feed":
        (folder / "research.csv").unlink()
    elif change == "bad_key":
        (desk / "venues/reader.key").write_bytes(b"bad")
    else:
        (folder / "north.fees.utc").write_bytes(b"2026-02-01T00:00:01Z" if change == "late" else b"yesterday")
    with pytest.raises(PermissionError):
        read(desk)
    decision = audit(desk)["events"][-2]
    assert decision["decision"] == reason and "result_sha256" not in decision


@pytest.mark.parametrize(
    "fragment,replacement",
    [
        (b"orbit,T5", b"orbit,T4"),
        (b"north,T1", b"harbor,T1"),
        (b"spot/TOKEN-91/EUR", b"spot/TOKEN-91/USD"),
        (b"Blend,2", b"Blend,1"),
        (b"Blend,1", b"Other,1"),
        (b"Blend,2", b"Blend,3"),
    ],
)
def test_version_evidence_cannot_cross_venues_positions_or_currencies(desk, fragment, replacement):
    path = desk / "inputs/versions.csv"
    path.write_bytes(path.read_bytes().replace(fragment, replacement, 1))
    assert review(desk)["status"] == "version_gap"


def test_missing_market_and_invalid_receipt_fail_closed(desk):
    path = desk / "inputs/research.csv"
    path.write_bytes(
        b"".join(line for line in path.read_bytes().splitlines(keepends=True) if not line.startswith(b"S1,"))
    )
    assert review(desk)["status"] == "research_gap"
    (desk / "inputs/research.utc").unlink()
    assert review(desk)["status"] == "input_gap"


def test_version_and_recipient_gates_precede_source_read(desk, monkeypatch):
    issue(desk)
    monkeypatch.setattr(pipeline, "_review", lambda *_: pytest.fail("unauthorized data read"))
    with pytest.raises(PermissionError):
        trial.run(desk, "review", "read", **V1)
    with pytest.raises(PermissionError):
        trial.run(desk, "research", "read", **(V1 | dict(version="2")))
    trial.run(desk, "owner", "revoke", grant_id="G1")
    with pytest.raises(PermissionError):
        read(desk)
    assert audit(desk)["events"][-2]["revoked_by"] == 4


def test_receipts_are_isolated_and_all_links_resolve(tmp_path):
    root = tmp_path / "trial"
    trial.trial(root)
    index = json.loads((root / "index.json").read_bytes())
    assert list(sorted(index)) == sorted(trial.CASES)
    for case, row in index.items():
        out = root / case
        info = json.loads((out / "audit/index.json").read_bytes())
        assert info["head"] == row["audit_head"]
        if case != "index":
            assert not list(out.glob("version*"))
            continue
        for v, seq in [("1", 2), ("2", 4)]:
            target = out / ("version" + v)
            data = (target / "index.json").read_bytes()
            rendered = (target / "index.html").read_bytes()
            event = info["events"][seq - 1]
            assert event["result_sha256"] == sha256(data).hexdigest()
            assert event["batch_sha256"] == row["batch_sha256"]
            for hidden in (
                b"../",
                b"north",
                b"harbor",
                b"orbit",
                b"EQ-",
                b"AAA",
                b"TOKEN-",
                b"reader.key",
                b"demo,",
                b"research",
                b"review",
                b"accessed_by",
            ):
                assert hidden not in data + rendered
            assert json.loads(data)["snapshot"]["version"] == v
        assert row["decisions"][-3:] == ["revoked", "source_denied", "allowed"]
    for path in root.rglob("*.html"):
        page = path.read_text(encoding="utf-8")
        ids = re.findall(r' id="([^"]+)"', page)
        assert len(ids) == len(set(ids))
        for href in re.findall(r'href="([^"]+)"', page):
            file, _, anchor = href.partition("#")
            dest = path.parent / file if file else path
            assert dest.is_file() and dest.resolve().is_relative_to(root.resolve())
            if anchor:
                assert f'id="{anchor}"' in dest.read_text(encoding="utf-8")
    assert not list(root.rglob("*.key")) and not list(root.rglob("*.sqlite"))


def test_trial_rejects_changed_copy_before_index(tmp_path, monkeypatch):
    export = trial.write_report

    def changed(directory, data, **opts):
        export(directory, data, **opts)
        if directory.name == "version1":
            path = directory / "index.json"
            path.write_bytes(path.read_bytes().replace(b"22.3275", b"23.3275"))

    monkeypatch.setattr(trial, "write_report", changed)
    with pytest.raises(AssertionError, match="audited grant"):
        trial.trial(tmp_path / "changed")
    assert not (tmp_path / "changed/index.html").exists()
