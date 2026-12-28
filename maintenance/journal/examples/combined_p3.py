"""Replay the nine P3 scenarios against the verified synthetic sharing composite."""

import argparse
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

from . import combined_sharing, p3_trial
from .. import p3_receipt
from ..review_bundle import _read_bounded
from ..strategy_card import digest, encode
from ..venue_adapters import PROFILES

# Canonical map of the original nine scenarios' JSON and normalized CSV digests.
FIXED_RECORDS = "5dfeeacaab3d420c92062e1df3d8ef9024e7a96af79df81a0b4b629d92674aa2"


def _prior_fees(reports):
    prior = {}
    for report in reports:
        venue = report["scope"]["venue"]
        if not report["verified"]:
            raise ValueError("unverified original fees")
        rows = {r["line"]: r for r in report["ledger"]["rows"][1:]}
        for pair in report["pairs"]:
            (line,) = pair["fee_lines"]
            prior[venue + "-" + pair["execution_id"]] = rows[line]
    return prior


def _routes(market, audit, prior):
    routes = {}
    positions = {key: n for n, p in enumerate(market["positions"], 1) for key in p["fills"]}
    fills = {row["id"]: row for row in market["fills"]}
    for event in audit["events"]:
        if "result_sha256" not in event:
            continue
        grant = event["issued"]
        trace = audit["traces"][str(grant)]
        for ref, proof in trace["evidence"].items():
            row = proof["row"]
            key = row["id"]
            if key in routes or row != fills[key]:
                raise ValueError("mismatched execution or version")
            assignment = proof["assignment"]
            version = assignment["version"]
            venue = row["venue"]
            statement = proof["statement"]
            links = {
                "期末持仓": f"baseline/market/index.html#position-{positions[key]}",
                f"授权 #{grant}": f"index/audit/index.html#event-{grant}",
                f"读取 #{event['seq']}": f"index/audit/index.html#event-{event['seq']}",
                f"副本 {proof['sample']} / {ref}": f"index/version{version}/index.html#{ref}",
            }
            if key in prior:
                original = prior[key]
                # Extended statements have a new reference, count and row ordering.
                fields = ("venue", "account", "month_utc", "execution_id", "fee_asset", "status")
                if original["normalized"] != statement["normalized"] or any(
                    original["fields"][k] != statement["fields"][k] for k in fields
                ):
                    raise ValueError("original fee or scope differs")
                links["原七笔结单"] = f"baseline/market/scope/venue/venues/index.html#{venue}-ledger-{original['line']}"
            else:
                links["扩展结单核对"] = f"index/{venue}/index.html#{venue}-pair-{row['trade']['execution_id']}"
            ctx = row["context"]
            for code in ctx["events"] + ctx["quote"]["refs"] + (proof["mark"] or {}).get("refs", []):
                links[code] = f"index/market.html#source-{code}"
            if row["trade"]["currency"] == "EUR":
                for code in market["combined"]["fx"]["refs"]:
                    links[code] = f"index/market.html#source-{code}"
            routes[key] = dict(
                version=version,
                grant=grant,
                read=event["seq"],
                sample=proof["sample"],
                ref=ref,
                assignment_line=assignment["line"],
                fee_line=statement["line"],
                links=links,
                settlement=f"index/scope.html#{key}",
                statement=f"index/{venue}/index.html#{venue}-ledger-{statement['line']}",
                proof=f"index/audit/index.html#proof-{grant}-{ref}",
                context=f"index/market.html#fill-{key}",
            )
    if routes.keys() != fills.keys() or not prior.keys() <= routes.keys():
        raise ValueError("incomplete execution coverage")
    return routes


def _reports(baseline):
    market_dir = baseline / "market"
    venues = market_dir / "scope/venue/venues"
    trades = {v: _read_bounded(venues / "index" / f"{v}.csv") for v in PROFILES}
    with TemporaryDirectory() as tmp:
        out = Path(tmp) / "cases"
        p3_trial.trial(out, trades=trades, verbose=False)
        files = {p.relative_to(out).as_posix(): p.read_bytes() for p in out.rglob("*") if p.is_file()}
    pins = {k: digest(v) for k, v in files.items() if not k.endswith(".html")}
    if digest(encode(pins)) != FIXED_RECORDS:
        raise ValueError("original P3 evidence changed")
    for case, old in (("index", "index"), ("quote", "gap"), ("fx", "missing"), ("allocation", "index")):
        if json.loads(files[f"{case}/market.json"]) != json.loads(_read_bounded(market_dir / f"{old}.json")):
            raise ValueError(f"research differs from original case: {case}")
    scope = json.loads(files["index/scope.json"])
    # The earlier projection kept mapping acquisition time only in its raw CSV.
    for panel in scope["venues"]:
        for row in panel["rows"]:
            row["asset"].pop("obtained_at")
    if scope != json.loads(_read_bounded(market_dir / "scope/identity.json")):
        raise ValueError("identity or event scope differs")
    cases = json.loads(files["index.json"])
    market = json.loads(files["index/market.json"])
    audit = json.loads(files["index/audit/index.json"])
    prior = _prior_fees(json.loads(_read_bounded(venues / "index.json")))
    routes = _routes(market, audit, prior)
    summary = p3_receipt.overview(cases["index"], market, audit, routes=routes)
    files["index.html"] = p3_receipt.render({k: cases[k] for k in p3_trial.CASES}, summary, integrated=True)
    files["trace.json"] = encode(dict(batch_sha256=cases["index"]["batch_sha256"], fills=routes)) + b"\n"
    return files


def _check(root, baseline, expected):
    files = {"baseline/" + k: v for k, v in baseline["files"].items()}
    directories = {parent.as_posix() for name in expected for parent in Path(name).parents if parent != Path(".")}
    actual = set()
    for entry in root.iterdir():
        if entry.name == "baseline":
            continue
        for path in [entry, *entry.rglob("*")]:
            name = path.relative_to(root).as_posix()
            if path.is_symlink() or (path.is_dir() and name not in directories):
                raise ValueError("unexpected P3 directory or link")
            if path.is_file():
                actual.add(name)
    if actual != expected.keys():
        raise ValueError("missing or extra P3 evidence")
    for name, raw in expected.items():
        if _read_bounded(root / name) != raw:
            raise ValueError(f"P3 evidence differs from replay: {name}")
        files[name] = digest(raw)
    return dict(sharing_sha256=baseline["sharing_sha256"], p3_sha256=digest(encode(files)), files=files)


def verify(root: Path):
    baseline = combined_sharing.verify(root / "baseline")
    return _check(root, baseline, _reports(root / "baseline"))


def trial(root: Path):
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    baseline = combined_sharing.trial(root / "baseline")
    expected = _reports(root / "baseline")
    for name, raw in expected.items():
        path = root / name
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_bytes(raw)
    return _check(root, baseline, expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--verify", action="store_true", help="recompute without updating existing evidence")
    args = parser.parse_args()
    try:
        result = (verify if args.verify else trial)(args.directory)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        print(f"P3 trial: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
