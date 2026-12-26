"""Deterministic USD limits for one fixed, long-only synthetic portfolio."""

from datetime import datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path
import argparse
import sys

from .replay_thesis_evidence import _read_object
from .review_bundle import _publish_new_file, _read_bounded
from .strategy_card import digest, encode

IDENTITY = dict(
    schema="journal.portfolio.v1",
    account_id="demo",
    portfolio_id="core",
    mode="synthetic",
    currency="USD",
    policy="paper-v1",
)
SYMBOLS = ("AAA", "BBB", "CCC")
BUDGETS = {"Alpha@2": 450000, "Beta@1": 350000}
POLICY = dict(
    version=IDENTITY["policy"],
    budget_cents=BUDGETS,
    max_strategy_pct=45,
    max_symbol_pct=35,
    max_invested_pct=80,
    max_budget_pct=100,
    max_age_seconds=300,
)
SOURCES = ("inventory", "allocation", "cash", *SYMBOLS)


def _utc(stamp):
    if not isinstance(stamp, str):
        raise ValueError("expected UTC time")
    instant = datetime.fromisoformat(stamp)
    if instant.tzinfo != timezone.utc or instant.strftime("%Y-%m-%dT%H:%M:%SZ") != stamp:
        raise ValueError("use YYYY-MM-DDTHH:MM:SSZ")
    return instant


def _integer(value, *, minimum=0):
    if type(value) is not int or not minimum <= value <= 10**12:
        raise ValueError("invalid shares or USD cents")


def _vector(value):
    if not isinstance(value, dict) or set(value) != set(SYMBOLS):
        raise ValueError("expected explicit shares for all symbols")
    for shares in value.values():
        _integer(shares)


def _source(name, record, cutoff):
    if record is None:
        return {"state": "missing"}
    if not isinstance(record, dict) or set(record) != {"observed_at", "available_at", "value"}:
        raise ValueError(f"invalid {name} evidence")
    observed, available = _utc(record["observed_at"]), _utc(record["available_at"])
    if available < observed:
        raise ValueError("availability predates observation")
    if available > cutoff:
        return {"state": "not_available"}
    value = record["value"]
    if name == "inventory":
        _vector(value)
    elif name == "allocation":
        if not isinstance(value, dict) or set(value) != set(BUDGETS):
            raise ValueError("expected both strategy versions")
        for shares in value.values():
            _vector(shares)
    else:
        _integer(value, minimum=0 if name == "cash" else 1)
    stale = cutoff - observed > timedelta(seconds=POLICY["max_age_seconds"])
    return dict(record, state="stale" if stale else "ok")


def _reconcile(sources):
    account, split = sources["inventory"], sources["allocation"]
    if account["state"] == split["state"] == "ok":
        if account["observed_at"] != split["observed_at"]:
            split["state"] = "time_mismatch"
        elif any(sum(v[s] for v in split["value"].values()) != account["value"][s] for s in SYMBOLS):
            split["state"] = "unbalanced"
    cash = sources["cash"]
    if account["state"] == cash["state"] == "ok" and account["observed_at"] != cash["observed_at"]:
        cash["state"] = "time_mismatch"


def evaluate(raw: bytes, *, as_of: str) -> dict:
    """All monetary quantities are cents. Percentage ratios stay exact until display."""
    doc = _read_object(raw, "portfolio")
    if set(doc) != {*IDENTITY, "sources"} or any(doc[k] != v for k, v in IDENTITY.items()):
        raise ValueError("expected fixed synthetic demo/core USD portfolio and paper-v1 policy")
    records = doc["sources"]
    if not isinstance(records, dict) or records.keys() - set(SOURCES):
        raise ValueError("unexpected evidence")
    cutoff = _utc(as_of)
    sources = {name: _source(name, records.get(name), cutoff) for name in SOURCES}
    _reconcile(sources)

    def usable(name):
        item = sources[name]
        return item["value"] if item["state"] == "ok" else None

    inventory, split, cash = map(usable, ("inventory", "allocation", "cash"))

    def position(s):
        if inventory is None or (inventory[s] and usable(s) is None):
            return None
        return inventory[s] * usable(s) if inventory[s] else 0

    def market(shares):
        if shares is None:
            return None, []
        held = [s for s in SYMBOLS if shares[s]]
        if any(usable(s) is None for s in held):
            return None, held
        return sum(shares[s] * usable(s) for s in held), held

    invested, held = market(inventory)
    nav_refs = ["inventory", "cash", *held]
    nav = invested + cash if invested is not None and cash is not None else None
    rows = []

    def check(kind, subject, key, value, refs, *, percent=True):
        cap = POLICY[key] if percent else BUDGETS[subject]
        refs = list(dict.fromkeys(refs))
        gaps = [ref for ref in refs if sources[ref]["state"] != "ok"]
        if percent and nav == 0:
            gaps.append("zero_nav")
        ratio = None
        if not gaps:
            ratio = Fraction(value * 100, nav) if percent else Fraction(value)
        state = "unknown" if ratio is None else "breach" if ratio > cap else "pass"
        rows.append(
            dict(
                kind=kind,
                subject=subject,
                state=state,
                rule=key if percent else f"{key}/{subject}",
                limit=cap,
                unit="pct" if percent else "cents",
                exposure_cents=value,
                observed=str(ratio) if ratio is not None else None,
                headroom=str(cap - ratio) if ratio is not None else None,
                refs=refs,
                gaps=gaps,
            )
        )

    if inventory is None:
        split = None
    for strategy in BUDGETS:
        amount, prices = market(split[strategy] if split else None)
        refs = ["inventory", "allocation", *prices]
        check("budget", strategy, "budget_cents", amount, refs, percent=False)
        check("weight", strategy, "max_strategy_pct", amount, [*refs, *nav_refs])
    for s in SYMBOLS:
        amount = position(s)
        check("concentration", s, "max_symbol_pct", amount, nav_refs)
    check("invested", "core", "max_invested_pct", invested, nav_refs)
    check("planned", "core", "max_budget_pct", sum(BUDGETS.values()), nav_refs)
    breaches = sum(row["state"] == "breach" for row in rows)
    unknown = sum(row["state"] == "unknown" for row in rows)
    doc_policy = dict(POLICY, budget_cents=dict(BUDGETS))
    return dict(
        schema="journal.limits.v1",
        identity=dict(IDENTITY),
        as_of=as_of,
        input_sha256=digest(raw),
        policy_sha256=digest(encode(POLICY)),
        policy=doc_policy,
        sources=sources,
        nav_cents=nav,
        nav_refs=nav_refs,
        cash_cents=cash,
        cash_weight_pct=str(Fraction(cash * 100, nav)) if nav else None,
        checks=rows,
        breaches=breaches,
        unknown=unknown,
        passed=not (breaches or unknown),
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--as-of", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        data = evaluate(_read_bounded(args.snapshot), as_of=args.as_of)
        _publish_new_file(args.output, encode(data) + b"\n")
    except (ValueError, OSError) as exc:
        print(exc, file=sys.stderr)
        return 2
    return 0 if data["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
