"""One authorized input batch for venue fees, as-of research and version sharing."""

from fractions import Fraction

from . import venue_access
from .cross_market import _compare
from .exception_cases import _read
from .portfolio_limits import _utc
from .strategy_card import digest, encode
from .venue_adapters import PROFILES, exact, parse
from .venue_events import SPOT_QUOTES, combine, project
from .venue_fees import reconcile

CUTOFF = "2026-02-01T00:00:00Z"
ASSIGN = {k: k for k in ("venue", "execution_id", "asset_key", "strategy", "version")}
EXTRA = (*[f"{venue}.fees" for venue in PROFILES], "versions", "research")


def _inputs(root, at):
    archive = root / "venues"
    scope, bindings = venue_access._authorize(
        archive,
        _read(archive / "reader.key"),
        at=at,
        venues=list(PROFILES),
        account="demo",
        month="2026-01",
        action=venue_access.READ,
        as_of=CUTOFF,
    )
    files = {v: venue_access.load(archive, v, b) for v, b in bindings.items()}
    extra = {}
    receipts = {}
    for name in EXTRA:
        folder = root / "inputs"
        path = folder / (name + ".csv")
        if folder.is_symlink() or path.is_symlink():
            raise PermissionError("unbound_source")
        if not path.exists():
            continue
        obtained = _read(folder / (name + ".utc")).decode("ascii").strip()
        if _utc(obtained) > _utc(CUTOFF):
            continue
        extra[name] = _read(path)
        receipts[name] = dict(obtained_at=obtained, sha256=digest(extra[name]))
    pins = dict(archive=bindings, receipts=receipts, cutoff=CUTOFF)
    return scope, files, extra, pins


def _assign(raw, rows):
    doc = parse(raw, ASSIGN)
    if doc["issues"] or doc["unmapped_columns"]:
        return None
    lookup = {}
    versions = {}
    for row in doc["rows"][1:]:
        f = row["fields"]
        identity = (f["venue"], f["execution_id"])
        if identity in lookup or f["strategy"] != "Blend" or f["version"] not in ("1", "2"):
            return None
        lookup[identity] = row
    if len(lookup) != len(rows):
        return None
    result = {}
    for r in rows:
        venue = r["venue"]
        row = lookup.get((venue, r["trade"]["execution_id"]))
        if not row or row["fields"]["asset_key"] != r["asset"]["key"]:
            return None
        version = row["fields"]["version"]
        # This fixture only admits whole positions, never split a buy and sell across versions.
        if versions.setdefault((venue, r["asset"]["key"]), version) != version:
            return None
        result[r["id"]] = dict(line=row["line"], raw=row["raw"], version=version)
    return result if set(versions.values()) == {"1", "2"} else None


def _review(root, at):
    """Fail closed before projecting any data from a denied or incomplete archive."""
    try:
        scope, files, extra, pins = _inputs(root, at)
    except PermissionError as exc:
        return dict(status="source_denied", reason=str(exc))
    except (OSError, ValueError):
        return dict(status="input_gap")
    result = dict(status="ledger_gap", pins=pins, batch_sha256=digest(encode(pins)), scope=scope)
    try:
        panels = [project(v, files[v], scope) for v in scope["venues"]]
        ledger = combine(scope, panels)
    except (ValueError, PermissionError):
        return result
    result["ledger"] = ledger
    result["counts"] = ledger["counts"]
    if not ledger["complete"]:
        return result
    checks = {}
    result["normalized"] = {}
    for v in scope["venues"]:
        checks[v], normalized = reconcile(
            v,
            files[v]["trades"],
            extra.get(v + ".fees"),
            account=scope["account"],
            month=scope["month"],
            spot_quotes=SPOT_QUOTES,
        )
        if normalized:
            result["normalized"][v] = normalized.decode("utf-8")
    result["checks"] = checks
    if not all(c["verified"] for c in checks.values()):
        return result | dict(status="fee_gap")
    try:
        market = _compare(ledger, extra["research"])
    except (KeyError, ValueError):
        return result | dict(status="research_gap")
    result["market"] = market
    if not market["complete"]:
        return result | dict(status="fx_gap" if market["combined"]["state"] == "fx_gap" else "research_gap")
    # Both market calendars have an event in the fixed acceptance interval.
    if not all(
        any(market["evidence"][i]["kind"] == "market" for i in r["context"]["events"])
        for r in market["fills"]
    ):
        return result | dict(status="research_gap")
    assignments = _assign(extra.get("versions"), market["fills"])
    if not assignments:
        given = parse(extra.get("versions"), ASSIGN)
        rows = [row["fields"] for row in given["rows"][1:] if "fields" in row]
        missing = [
            r["id"]
            for r in market["fills"]
            if not any(
                f["venue"] == r["venue"] and f["execution_id"] == r["trade"]["execution_id"] for f in rows
            )
        ]
        return result | dict(status="version_gap", unassigned=missing)
    pairs = {(v, p["execution_id"]): p for v, c in checks.items() for p in c["pairs"]}
    if len(pairs) != len(market["fills"]):
        return result | dict(status="fee_gap")
    for row in market["fills"]:
        v = row["venue"]
        pair = pairs.get((v, row["trade"]["execution_id"]))
        if not pair or pair["fill_lines"] != [row["refs"][0]["line"]]:
            return result | dict(status="fee_gap")
        link = assignments[row["id"]]
        link["fee_line"] = pair["fee_lines"][0]
    return result | dict(status="ready", assignments=assignments)


def version_snapshot(batch, version):
    """Recompute only the authorized version. Never filter an account total for sharing."""
    if batch["status"] != "ready" or version not in ("1", "2"):
        raise ValueError("no verified version")
    selected = {k: v for k, v in batch["assignments"].items() if v["version"] == version}
    market = batch["market"]
    positions = [p for p in market["positions"] if p["fills"][0] in selected]
    fills = {r["id"]: r for r in market["fills"] if r["id"] in selected}
    if {i for p in positions for i in p["fills"]} != set(fills) or not fills:
        raise ValueError("incomplete position")
    native = {}
    fees = {}
    samples = {}
    proof = {}
    refs = set()
    for n, p in enumerate(positions, 1):
        label = f"S{n:02}"
        cc = p["currency"]
        native[cc] = native.get(cc, 0) + Fraction(p["net"])
        for asset, amount in p["fees"].items():
            fees[asset] = fees.get(asset, 0) + Fraction(amount)
        if p["mark"]:
            refs.update(p["mark"]["refs"])
        entries = []
        for ident in p["fills"]:
            r = fills[ident]
            t = r["trade"]
            ref = f"E{len(proof)+1:02}"
            entries.append(dict(ref=ref, fee=t["fee"], asset=t["fee_asset"]))
            refs.update(r["context"]["events"] + r["context"]["quote"]["refs"])
            link = selected[ident]
            statement = next(
                row
                for row in batch["checks"][r["venue"]]["ledger"]["rows"]
                if row["line"] == link["fee_line"]
            )
            proof[ref] = dict(sample=label, row=r, assignment=link, statement=statement, mark=p["mark"])
        samples[label] = dict(currency=cc, net=p["net"], closed=p["units"] == "0", fills=entries)
    total = native.get("USD", Fraction())
    if "EUR" in native:
        fx = market["combined"]["fx"]
        refs.update(fx["refs"])
        total += native["EUR"] * Fraction(fx["value"])
    public = dict(
        kind="market",
        strategy="Blend",
        version=version,
        as_of=CUTOFF,
        samples=samples,
        native={k: exact(v) for k, v in native.items()},
        fees={k: exact(v) for k, v in fees.items()},
        net_usd=exact(total),
        fill_count=len(fills),
        closed_count=sum(s["closed"] for s in samples.values()),
    )
    trace = dict(
        kind="market",
        batch_sha256=batch["batch_sha256"],
        pins=batch["pins"],
        evidence=proof,
        research={k: market["evidence"][k] for k in sorted(refs)},
    )
    return public, trace
