"""Minimize authenticated local evidence before transferring a paper strategy review."""

from contextlib import closing
from datetime import datetime
from fractions import Fraction
from itertools import permutations
import json
from string import ascii_uppercase

from .case_store import _connection, _object
from .review_trades import _COLUMNS
from .strategy_card import RULES, digest, encode
from .strategy_history import read
from .strategy_overview import _decimal, build

DECISION = (
    "cutoff",
    "reference_close_cents",
    "direction",
    "decision",
    "trade_stop",
    "invalidation_cents",
    "sessions",
)


class Aliases:
    """Local to one export. No mapping or original digest crosses the boundary."""

    def __init__(self):
        self.ids = {}
        self.symbols = {}
        self.codes = permutations(ascii_uppercase[1:], 4)

    def name(self, kind, original):
        table = self.ids.setdefault(kind, {})
        return table.setdefault(original, f"{kind}{len(table)+1}")

    def symbol(self, original):
        if original not in self.symbols:
            code = next(self.codes, None)
            if code is None:
                raise ValueError("too many symbols")
            self.symbols[original] = "Z" + "".join(code)
        return self.symbols[original]

    def run(self, ref):
        return dict(
            strategy_id=self.name("S", ref["strategy_id"]),
            version=self.name("V", (ref["strategy_id"], ref["version"])),
            run_id=self.name("R", ref["run_id"]),
        )


def _ledger(fills, aliases):
    lines = [",".join(_COLUMNS)]
    # Retain UTC days and order only. Midnight is a placeholder, not an execution time.
    for f in sorted(fills.values(), key=lambda f: (f["time"], f["line"])):
        qty, price, fee = (Fraction(f[k]) for k in ("quantity", "price", "fee"))
        lines.append(
            ",".join(
                (
                    aliases.name("F", f["id"]),
                    f["time"][:10] + " 00:00:00",
                    aliases.symbol(f["symbol"]),
                    f["side"],
                    _decimal(qty),
                    _decimal(price),
                    _decimal(qty * price),
                    ("-" if fee < 0 else "") + _decimal(abs(fee)),
                    "USD",
                )
            )
        )
    return ("\n".join(lines) + "\n").encode()


def _allocation(doc, aliases, included, selected, source):
    return dict(
        schema="journal.allocations.v1",
        account_id="hidden",
        portfolio_id="hidden",
        mode="paper",
        map_sha256=None,
        source_sha256=digest(source),
        runs=[aliases.run(r) for r in doc["runs"] if r["run_id"] in selected],
        allocations=[
            dict(
                execution_id=aliases.name("F", a["execution_id"]),
                quantity=_decimal(Fraction(a["quantity"])),
                run_id=aliases.name("R", a["run_id"]),
                order_id=aliases.name("O", a["order_id"]),
                decision_id=aliases.name("D", a["decision_id"]),
            )
            for a in doc["allocations"]
            if a["execution_id"] in included
        ],
    )


def _history(paths, heads):
    by_strategy = {}
    for path in paths:
        history = read(path)
        sid = history.scope["strategy_id"]
        if heads.get(sid) != history.head:
            raise ValueError("lifecycle changed during export")
        by_strategy[sid] = history
    return by_strategy


def _strategies(history, selected, aliases, as_of):
    versions, runs = {}, []
    for ref in selected.values():
        hist = history.get(ref["strategy_id"])
        run = hist.runs.get(ref["run_id"]) if hist else None
        if not run or run.spec.version != ref["version"]:
            raise ValueError("supply the confirmed lifecycle version for each selected run")
        alias = aliases.run(ref)
        d = run.spec.decision
        version = versions.setdefault(
            alias["version"],
            dict(
                strategy_id=alias["strategy_id"],
                version=alias["version"],
                symbol=aliases.symbol(d["case_id"]),
                decision_id=aliases.name("D", digest(encode(d))),
                decision={k: d[k] for k in DECISION},
                sessions=[],
            ),
        )
        checked = [
            dict(date=r["date"], open=r["open"], low=r["low"])
            for r in run.spec.rows[: run.cursor]
            if r["date"] <= as_of[:10]
        ]
        if len(checked) > len(version["sessions"]):
            version["sessions"] = checked
        runs.append(dict(**alias, checked=len(checked)))
    return dict(as_of=as_of, rules=RULES.copy(), versions=list(versions.values()), runs=runs)


def _events(record, desk, aliases, project):
    if not record:
        return []
    events = []
    with closing(_connection(desk)) as db:
        start = datetime.fromisoformat(record["events"][0]["at"])
        for e in record["events"]:
            cmd = e["command"]
            delta = datetime.fromisoformat(e["at"]) - start
            event = dict(
                action=cmd["action"],
                actor=aliases.name("P", cmd["actor"]),
                elapsed_us=(delta.days * 86400 + delta.seconds) * 1000000 + delta.microseconds,
            )
            if cmd["action"] in ("open", "submit"):
                # The authenticated replay already bound these immutable revisions.
                raw = _object(db, cmd["objects"]["evidence"])
                event["revision"] = project(json.loads(raw.decode("utf-8-sig")))
            if cmd["action"] == "assign":
                event["owner"] = aliases.name("P", cmd["args"]["owner"])
            if cmd["action"] == "approve":
                event["minutes"] = cmd["args"]["minutes"]
            events.append(event)
    return events


def project(source, manifest, **opts):
    view = build(source, manifest, **opts)
    if not view["monitor"] or not view["fills"]:
        raise ValueError("supply paper lifecycle records and executions at cutoff")
    selected = {item["run_id"]: item for item in view["deviation"]["items"]}
    if not selected:
        raise ValueError("no declared run to verify at cutoff")
    aliases = Aliases()
    ledger = _ledger(view["fills"], aliases)
    histories = _history(opts["lifecycle"], view["monitor"]["heads"])
    strategies = _strategies(histories, selected, aliases, opts["as_of"])

    def allocation(doc):
        return _allocation(doc, aliases, view["fills"], selected, ledger)

    current = allocation(json.loads(manifest.decode("utf-8-sig")))
    events = _events(view["record"], opts.get("desk"), aliases, allocation)
    return view, {
        "fills.csv": ledger,
        "allocations.json": encode(current),
        "strategies.json": encode(strategies),
        "review.json": encode(dict(events=events)),
    }
