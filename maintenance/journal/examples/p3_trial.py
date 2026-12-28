"""Replay the integrated venue-to-recipient acceptance against the synthetic January batch."""

import argparse
from fractions import Fraction
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from .. import cross_market_receipt, p3_pipeline, p3_receipt, share_store, venue_access, venue_fees
from .. import scope_receipt
from ..strategy_card import digest, encode
from ..strategy_sharing import write_report
from .cross_market_trial import sample
from .scope_samples import DIR, samples
from .scope_trial import ACCESS, END, START
from .venue_trial import example

CASES = dict(
    index="ready",
    restricted="source_denied",
    missing="fee_gap",
    mismatch="fee_gap",
    late="fee_gap",
    quote="research_gap",
    fx="fx_gap",
    allocation="version_gap",
    settlement="ledger_gap",
)


def prepare(root, case, *, trades=None):
    if case not in CASES:
        raise ValueError("unknown scenario")
    share_store.initialize(root, ["research", "review"])
    files = samples("identity", trades=trades)
    if case == "restricted":
        files = {"north": files["north"]}
    if case == "settlement":
        files["north"]["events"] = files["north"]["events"].replace(
            b"2026-01-07T14:05:00Z", b"2026-02-02T00:00:00Z"
        )
    venue_access.provision(root / "venues", files, starts=START, expires=END)
    inputs = root / "inputs"
    inputs.mkdir()
    raw = {
        "north.fees": example("north", "mismatch" if case == "mismatch" else "index")[1],
        "harbor.fees": (DIR / "p3/harbor.fees.csv").read_bytes(),
        "orbit.fees": (DIR / "p3/orbit.fees.csv").read_bytes(),
        "research": sample({"fx": "missing", "quote": "gap"}.get(case, "index")),
        "versions": (DIR / "p3/versions.csv").read_bytes(),
    }
    if case == "missing":
        raw["orbit.fees"] = raw["orbit.fees"].split(b"orbit,demo,2026-01,O-JAN-EXT,T4")[0]
    if case == "allocation":
        raw["versions"] = raw["versions"].split(b"orbit,T5,")[0]
    for name, value in raw.items():
        obtained = "2026-02-01T00:00:01Z" if case == "late" and name == "harbor.fees" else START
        (inputs / (name + ".utc")).write_text(obtained, encoding="ascii")
        (inputs / (name + ".csv")).write_bytes(value)


def run(root, actor, action, **params):
    return share_store.process(root, (root / "keys" / (actor + ".key")).read_bytes(), action, **params)


def _exercise(root, out, ready):
    def deny(actor, action, **params):
        try:
            run(root, actor, action, **params)
        except PermissionError:
            return
        raise AssertionError("expected a denial")

    first = dict(grant_id="B1", strategy="Blend", version="1")
    second = dict(grant_id="B2", strategy="Blend", version="2")
    links = {}
    if not ready:
        deny("owner", "grant", **first, recipient="research", starts=START, expires=END)
    else:
        for request, actor in [(first, "research"), (second, "review")]:
            run(root, "owner", "grant", **request, recipient=actor, starts=START, expires=END)
            result = run(root, actor, "read", **request)
            name = "version" + request["version"]
            links[result["access"]] = name
            write_report(out / name, result)
        deny("review", "read", **first)
        deny("research", "read", **(first | dict(version="2")))
        deny("research", "audit")
        run(root, "owner", "revoke", grant_id="B1")
        deny("research", "read", **first)
        venue_access.revoke(root / "venues")
        deny("review", "read", **second)
    audit = run(root, "owner", "audit")
    write_report(out / "audit", audit, links=links)
    return audit


def _verify_release(out, batch, audit):
    """Never publish a passing index for a stale, partial or differently scoped copy."""
    events = audit["events"]
    decisions = ["allowed"] * 4 + [
        "wrong_recipient",
        "outside_version",
        "owner_only",
        "allowed",
        "revoked",
        "source_denied",
        "allowed",
    ]
    if [e["decision"] for e in events] != decisions:
        raise AssertionError("unexpected access sequence")
    seen = set()
    total = Fraction()
    for version, grant, read in [("1", events[0], events[1]), ("2", events[2], events[3])]:
        raw = (out / ("version" + version) / "index.json").read_bytes()
        receipt = json.loads(raw)
        snap = receipt["snapshot"]
        trace = audit["traces"][str(grant["seq"])]
        if not (
            grant["batch_sha256"] == read["batch_sha256"] == trace["batch_sha256"] == batch["batch_sha256"]
            and digest(raw) == read["result_sha256"]
            and digest(encode(snap)) == grant["snapshot_sha256"]
            and digest(encode(trace)) == grant["trace_sha256"]
            and grant["request"]["recipient"] == read["actor"]
            and snap["version"] == version
            and receipt["issued"] == grant["seq"]
            and receipt["access"] == read["seq"]
        ):
            raise AssertionError("copy does not match the audited grant")
        for item in trace["evidence"].values():
            identity = item["row"]["id"]
            if identity in seen or batch["assignments"][identity]["version"] != version:
                raise AssertionError("duplicate or wrong version")
            seen.add(identity)
        total += Fraction(snap["net_usd"])
    if seen != set(batch["assignments"]) or total != Fraction(batch["market"]["combined"]["net"]):
        raise AssertionError("versions do not reconcile to the complete batch")


def trial(directory, *, trades=None, verbose=True):
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    cases = {}
    with TemporaryDirectory() as tmp, patch("maintenance.journal.share_store._now", return_value=ACCESS):
        for case, expected in CASES.items():
            root = Path(tmp) / case
            out = directory / case
            prepare(root, case, trades=trades)
            batch = p3_pipeline._review(root, ACCESS)
            if batch["status"] != expected:
                raise AssertionError((case, batch["status"], expected))
            audit = _exercise(root, out, expected == "ready")
            events = audit["events"]
            if expected == "ready":
                _verify_release(out, batch, audit)
            elif events[0]["decision"] != expected:
                raise AssertionError("inconsistent grant decision")
            market = batch.pop("market", None)
            checks = batch.pop("checks", {})
            normalized = batch.pop("normalized", {})
            ledger = batch.pop("ledger", None)
            if ledger:
                (out / "scope.json").write_bytes(encode(ledger))
                (out / "scope.html").write_bytes(scope_receipt.render(ledger, "scope"))
            for venue, report in checks.items():
                venue_fees.export(out / venue, report, normalized.get(venue, "").encode())
            if market:
                (out / "market.json").write_bytes(encode(market))
                (out / "market.html").write_bytes(cross_market_receipt.render(market, "market"))
            cases[case] = dict(
                **batch,
                fee_checks={
                    v: dict(verified=c["verified"], mismatches=c["mismatches"], unknown=c["unknown"])
                    for v, c in checks.items()
                },
                research=bool(market),
                audit_head=audit["head"],
                decisions=[e["decision"] for e in events],
            )
            if case == "index":
                overview = p3_receipt.overview(batch, market, audit)
            if verbose:
                print(case, expected, cases[case]["decisions"])
    (directory / "index.json").write_bytes(encode(cases))
    (directory / "index.html").write_bytes(p3_receipt.render(cases, overview))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    trial(parser.parse_args().directory)
