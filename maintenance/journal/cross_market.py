"""Point-in-time trade context and native P&L for the three simulated venues."""

import argparse
from collections import defaultdict
from datetime import timedelta
from fractions import Fraction
from pathlib import Path
import sys

from . import venue_scope, world_monitor
from .exception_cases import _read
from .portfolio_limits import _utc
from .strategy_card import encode
from .venue_adapters import ID, PROFILES, decimal, exact, parse
from .venue_events import _ref

COLUMNS = {
    k: k for k in ("event_id", "kind", "target", "occurred_at", "published_at", "obtained_at", "detail")
}
CLOCKS = ("occurred_at", "published_at", "obtained_at")
MAX_AGE = timedelta(days=1)


class Feed:
    """Only cited, visible records leave this index. Always select by observation time."""

    def __init__(self, raw, cutoff, macro=None):
        self.macro = macro
        self.sources = {}
        self.index = defaultdict(list)
        doc = parse(raw, COLUMNS)
        # An empty price is evidence of a gap. Do not fall back to an older observation.
        gaps = {r["line"] for r in doc["rows"][1:] if r.get("fields", {}).get("kind") in ("quote", "fx")}
        if doc["unmapped_columns"] or any(
            i["code"] != "no_records"
            and not (i["code"] == "missing_field" and i["line"] in gaps and i["field"] in (*CLOCKS, "detail"))
            for i in doc["issues"]
        ):
            raise ValueError("invalid research feed")
        seen = set()
        for row in doc["rows"][1:]:
            event = row["fields"]
            if any(not event[k].strip() for k in CLOCKS):
                # Without all three clocks there is no admissible observation or raw citation.
                continue
            occurred, public, received = (_utc(event[k]) for k in CLOCKS)
            visible = max(occurred, public, received)
            if visible > cutoff:
                continue
            key, kind = event["event_id"], event["kind"]
            if (
                received < public
                or not ID.fullmatch(key)
                or (self.macro and key.startswith("wm-"))
                or key in seen
                or kind not in ("market", "announcement", "quote", "fx")
            ):
                raise ValueError("invalid research event, duplicate ID or premature acquisition")
            seen.add(key)
            self.index[kind, event["target"]].append(
                (occurred, visible, event | {"ref": _ref("research", row)})
            )

    def _visible(self, kind, target, when):
        return sorted(
            ((at, event) for at, ready, event in self.index[kind, target] if ready <= when),
            key=lambda item: (item[0], item[1]["event_id"]),
        )

    def _cite(self, event):
        self.sources[event["event_id"]] = event
        return event["event_id"]

    def price(self, kind, target, when):
        choices = self._visible(kind, target, when)
        if not choices:
            return dict(state="missing", refs=[])
        latest = choices[-1][0]
        selected = [event for at, event in choices if at == latest]
        refs = [self._cite(e) for e in selected]
        if len(refs) != 1:
            return dict(state="ambiguous", refs=refs)
        if when - latest > MAX_AGE:
            return dict(state="stale", refs=refs)
        try:
            value = decimal(selected[0]["detail"])
        except ValueError:
            return dict(state="invalid", refs=refs)
        if value <= 0:
            return dict(state="invalid", refs=refs)
        return dict(state="ok", value=exact(value), refs=refs)

    def context(self, row):
        asset = row["asset"]
        when = _utc(row["executed_at"])
        if asset["state"] != "mapped" or _utc(asset["obtained_at"]) > when:
            return dict(events=[], quote=dict(state="identity_gap", refs=[]))
        kind = asset["asset_class"]
        news = self._visible("market", kind, when) + self._visible(
            "announcement", kind + "/" + asset["base_id"], when
        )
        result = dict(events=[self._cite(e) for _, e in news], quote=self.price("quote", asset["key"], when))
        if self.macro:
            view = self.macro.at(row["executed_at"])
            result["events"].extend(self._cite(event) for event in view["events"].values())
            result["macro_gaps"] = view["gaps"]
        return result


def _fees(rows):
    amounts = defaultdict(Fraction)
    for row in rows:
        t = row["trade"]
        amounts[t["fee_asset"]] += Fraction(t["fee"])
    return {k: exact(v) for k, v in amounts.items()}


def _position(rows, feed, cutoff):
    """One venue and identity. Base fees reduce units, quote fees reduce cash."""
    asset = rows[0]["asset"]
    quote = asset["quote"]
    units = cash = base_fee = Fraction(0)
    short = False
    for row in sorted(rows, key=lambda r: r["executed_at"]):
        t = row["trade"]
        sign = 1 if t["side"] == "buy" else -1
        units += sign * Fraction(t["quantity"])
        cash -= sign * Fraction(t["amount"])
        if t["fee_asset"] != quote:
            base_fee += Fraction(t["fee"])
        short |= units - base_fee < 0
    fees = _fees(rows)
    result = dict(
        venue=rows[0]["venue"],
        key=asset["key"],
        asset_class=asset["asset_class"],
        currency=quote,
        fills=[r["id"] for r in rows],
        fees=fees,
        units_before_fees=exact(units),
        units=exact(units - base_fee),
        cash_before_fees=exact(cash),
        gross=None,
        net=None,
        mark=None,
    )
    if short:
        return result | dict(state="opening_gap")
    price = Fraction(0)
    if units or base_fee:
        mark = feed.price("quote", asset["key"], cutoff)
        result["mark"] = mark
        if mark["state"] != "ok":
            return result | dict(state=mark["state"])
        price = Fraction(mark["value"])
    gross = cash + units * price
    return result | dict(
        state="ok", gross=exact(gross), net=exact(gross - base_fee * price - Fraction(fees.get(quote, "0")))
    )


def _subtotal(positions):
    totals = dict(gross=None, net=None)
    if all(p["state"] == "ok" for p in positions):
        totals = {k: exact(sum(Fraction(p[k]) for p in positions)) for k in totals}
    return totals | dict(fills=[i for p in positions for i in p["fills"]])


def _convert(native, feed, cutoff):
    result = dict(currency="USD", net=None, fx=None)
    if not native or any(s["net"] is None for s in native.values()):
        return result | dict(state="valuation_gap")
    total = Fraction(native.get("USD", {}).get("net", "0"))
    if "EUR" in native:
        rate = feed.price("fx", "EUR/USD", cutoff)
        result["fx"] = rate
        if rate["state"] != "ok":
            return result | dict(state="fx_gap")
        total += Fraction(native["EUR"]["net"]) * Fraction(rate["value"])
    return result | dict(state="ok", net=exact(total))


def _compare(snapshot, raw, *, macro=None):
    scope = snapshot["scope"]
    cutoff = _utc(scope["as_of"])
    feed = Feed(raw, cutoff, macro)
    fills = []
    groups = defaultdict(list)
    for panel in snapshot["venues"]:
        venue = panel["venue"]
        for row in panel["rows"]:
            entry = row | dict(
                venue=venue, id=venue + "-" + row["trade"]["execution_id"], context=feed.context(row)
            )
            fills.append(entry)
            if row["asset"]["state"] == "mapped":
                groups[venue, row["asset"]["key"]].append(entry)
    # Do not report P&L on a partial ledger, even for apparently closed balances.
    positions = []
    native = {}
    markets = []
    if snapshot["complete"]:
        positions = [_position(rows, feed, cutoff) for rows in groups.values()]
        for currency in sorted({p["currency"] for p in positions}):
            same = [p for p in positions if p["currency"] == currency]
            native[currency] = _subtotal(same)
            for kind in sorted({p["asset_class"] for p in same}):
                part = _subtotal([p for p in same if p["asset_class"] == kind])
                markets.append(
                    part
                    | dict(
                        asset_class=kind,
                        currency=currency,
                        fees=_fees([r for r in fills if r["id"] in part["fills"]]),
                    )
                )
        combined = _convert(native, feed, cutoff)
    else:
        combined = dict(state="ledger_gap", currency="USD", net=None, fx=None)
    return dict(
        schema="journal.cross-market.v1",
        mode="synthetic",
        scope=scope,
        counts=snapshot["counts"],
        opening_flat=True,
        max_price_age_seconds=int(MAX_AGE.total_seconds()),
        fills=fills,
        positions=positions,
        markets=markets,
        native=native,
        visible_fees=_fees(fills),
        combined=combined,
        evidence=feed.sources,
        **({"macro": macro.at(scope["as_of"])} if macro else {}),
        complete=combined["state"] == "ok" and all(f["context"]["quote"]["state"] == "ok" for f in fills),
    )


def main(argv=None):
    from .cross_market_receipt import render

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--key", type=Path, required=True)
    parser.add_argument("--feed", type=Path, required=True)
    parser.add_argument("--as-of", required=True)
    parser.add_argument("--output", type=Path, required=True)
    world_monitor.options(parser)
    args = parser.parse_args(argv)
    try:
        if args.output.resolve().is_relative_to(args.root.resolve()):
            raise ValueError("choose an output outside the read-only archive")
        snapshot = venue_scope.read(
            args.root,
            _read(args.key),
            venues=list(PROFILES),
            account="demo",
            month="2026-01",
            as_of=args.as_of,
        )
        report = _compare(snapshot, _read(args.feed), macro=world_monitor.load(args.macro, args.macro_sha256))
        html = render(report)
        args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
        (args.output / "index.html").write_bytes(html)
        (args.output / "result.json").write_bytes(encode(report) + b"\n")
        return 0 if report["complete"] else 1
    except PermissionError as error:
        print("denied", error, file=sys.stderr)
        return 3
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
