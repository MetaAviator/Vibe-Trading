"""Recompute a data-only strategy review without source databases or role keys."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
import re
import sqlite3

from .case_store import _transition
from .redacted_evidence import DECISION, Aliases, _ledger
from .replay_thesis_evidence import _cents, _day, _fill, _positive_integer, _price, _read_object
from .strategy_card import RULES, digest, encode
from .strategy_deviation import analyze
from .strategy_overview import build, _verify_case
from .strategy_simulation import execution_stamp


def _need(ok):
    if not ok:
        raise ValueError("invalid redacted evidence or inconsistent references")


def _id(value, prefix):
    _need(isinstance(value, str) and re.fullmatch(prefix + r"[1-9][0-9]*", value))


def _symbol(value):
    _need(isinstance(value, str) and re.fullmatch("Z[A-Z]{4}", value))


def _doc(files, name):
    raw = files[name]
    data = _read_object(raw, name)
    _need(encode(data) == raw)
    return data


def _rules(version, as_of):
    _need(set(version) == {"strategy_id", "version", "decision_id", "symbol", "decision", "sessions"})
    _id(version["version"], "V")
    _id(version["strategy_id"], "S")
    _id(version["decision_id"], "D")
    _symbol(version["symbol"])
    d = version["decision"]
    _need(set(d) == set(DECISION) and d["direction"] in ("up", "down") and d["decision"] in ("long", "pass"))
    ref = _positive_integer(d["reference_close_cents"], "reference")
    threshold = _positive_integer(d["invalidation_cents"], "threshold")
    _need(threshold < ref if d["direction"] == "up" else threshold > ref)
    _price(d["trade_stop"])
    day = _day(d["cutoff"], "decision")
    sessions = version["sessions"]
    _need(isinstance(sessions, list) and len(sessions) <= _positive_integer(d["sessions"], "sessions"))
    for bar in sessions:
        _need(set(bar) == {"date", "open", "low"} and day < _day(bar["date"], "session") <= as_of[:10])
        _need(_price(bar["low"]) <= _price(bar["open"]))
        day = bar["date"]


def _row(version, ref, as_of):
    """Reconstruct the two possible actions directly from checked open/low inputs."""
    d = version["decision"]
    n = ref["checked"]
    _need(type(n) is int and 0 <= n <= len(version["sessions"]))
    bars = version["sessions"][:n]
    stop = d["trade_stop"]
    expected = []
    if bars and d["decision"] == "long":
        opening = bars[0]["open"]
        price = _cents(opening)
        risk = price - _cents(stop)
        qty = min(RULES["cash_cents"] // price, RULES["risk_cents"] // risk) if risk > 0 else 0
        if qty:
            expected.append(_fill("BUY", bars[0]["date"], opening, qty, "next_open"))
            for bar in bars:
                if bar["low"] <= stop:
                    expected.append(_fill("SELL", bar["date"], min(bar["open"], stop), qty, "stop"))
                    break
    legs = {f["side"].lower(): f for i, f in enumerate(expected, 1) if execution_stamp(f, i) <= as_of}
    return dict(
        strategy_id=ref["strategy_id"],
        version=ref["version"],
        run_id=ref["run_id"],
        symbol=version["symbol"],
        last_session=bars[-1]["date"] if bars else None,
        verified_fills=[],
        direction=d["direction"],
        threshold=d["invalidation_cents"],
        stop=stop,
        benchmark=dict(
            decision_id=version["decision_id"],
            entry=d["decision"],
            cutoff=d["cutoff"],
            completed=n == d["sessions"],
            rules=RULES,
            legs=legs,
        ),
    )


def _monitor(doc, runs):
    _need(set(doc) == {"as_of", "rules", "versions", "runs"} and encode(doc["rules"]) == encode(RULES))
    versions = {}
    for v in doc["versions"]:
        _rules(v, doc["as_of"])
        _need(v["version"] not in versions)
        versions[v["version"]] = v
    rows = []
    lengths = {}
    for ref in doc["runs"]:
        _need(set(ref) == {"strategy_id", "version", "run_id", "checked"})
        version = versions[ref["version"]]
        _need(version["strategy_id"] == ref["strategy_id"])
        rows.append(_row(version, ref, doc["as_of"]))
        lengths[ref["version"]] = max(ref["checked"], lengths.get(ref["version"], 0))
    _need(lengths == {k: len(v["sessions"]) for k, v in versions.items()})
    _need(rows and len(rows) == len(runs) and {r["run_id"] for r in rows} == set(runs))
    for row in rows:
        _need(all(row[k] == v for k, v in runs[row["run_id"]].items()))
    return dict(rows=rows)


def _identifiers(doc):
    _need(doc["account_id"] == doc["portfolio_id"] == "hidden" and doc["mode"] == "paper")
    for r in doc["runs"]:
        for k, prefix in (("strategy_id", "S"), ("run_id", "R"), ("version", "V")):
            _id(r[k], prefix)
    for a in doc["allocations"]:
        for k, prefix in (("execution_id", "F"), ("order_id", "O"), ("decision_id", "D")):
            _id(a[k], prefix)


def _case(db, events, source, options):
    team, state, log = {}, {}, []
    roles = {
        "open": "coordinator",
        "assign": "coordinator",
        "close": "coordinator",
        "submit": "trade_operations",
        "approve": "reviewer",
        "return": "reviewer",
    }

    def register(actor, role):
        _id(actor, "P")
        _need(team.setdefault(actor, dict(role=role))["role"] == role)

    def store(raw):
        key = digest(raw)
        db.execute("INSERT OR IGNORE INTO objects VALUES(?,?)", (key, raw))
        return key

    db.execute("CREATE TABLE objects(digest TEXT PRIMARY KEY,payload BLOB)")
    elapsed = 0
    for i, e in enumerate(events, 1):
        action, actor = e["action"], e["actor"]
        register(actor, roles[action])
        _need(type(e["elapsed_us"]) is int and e["elapsed_us"] >= elapsed and (i > 1 or e["elapsed_us"] == 0))
        elapsed = e["elapsed_us"]
        at = datetime(2000, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=elapsed)
        fields = {"actor", "action", "elapsed_us"}
        args, refs = {}, {}
        if action in ("open", "submit"):
            fields.add("revision")
            _identifiers(e["revision"])
            refs["evidence"] = store(encode(e["revision"]))
            if action == "open":
                refs["source"] = store(source)
                args = dict(kind="allocation", options=options, source_sha256=refs["source"])
        if action == "assign":
            fields.add("owner")
            register(e["owner"], "trade_operations")
            args = dict(owner=e["owner"])
        if action == "approve":
            fields.add("minutes")
            args = dict(minutes=e["minutes"])
        _need(set(e) == fields)
        note = {"coordinator": "协调人", "trade_operations": "交易运营", "reviewer": "复核人"}[roles[action]]
        if action == "assign":
            note += " · 经办人 " + args["owner"]
        if action == "approve":
            note += f' · 审批有效期 {args["minutes"]} 分钟'
        cmd = dict(actor=actor, action=action, args=args, objects=refs, prior=state.get("head"), note=note)
        result = _transition(db, team, state, cmd, at)
        state["head"] = digest(encode(dict(event=e, prior=cmd["prior"], result=result)))
        log.append(dict(command=cmd, result=result, at=f"步骤 {i}", head=state["head"]))
    return dict(case_id="C1", state=state, events=log, approval_expired=False)


def replay(files):
    rules = _doc(files, "strategies.json")
    doc = _doc(files, "allocations.json")
    review = _doc(files, "review.json")
    _need(set(review) == {"events"} and isinstance(review["events"], list))
    _identifiers(doc)
    opts = dict(as_of=rules["as_of"], time_zone="UTC")
    source = files["fills.csv"]
    view = build(source, files["allocations.json"], opening_flat=True, **opts)
    _need(not view["report"]["account"]["coverage"]["excluded_later_rows"])
    for i, f in enumerate(sorted(view["fills"].values(), key=lambda f: f["line"]), 1):
        _symbol(f["symbol"])
        _need(f["id"] == f"F{i}" and f["time"].endswith(" 00:00:00"))
    _need(_ledger(view["fills"], Aliases()) == source)
    runs = {r["run_id"]: r for r in doc["runs"]}
    view["monitor"] = _monitor(rules, runs)
    view["deviation"] = analyze(view["monitor"], view["report"], runs, view["fills"])
    if review["events"]:
        with closing(sqlite3.connect(":memory:")) as db:
            record = _case(db, review["events"], source, opts)
        view["affected"] = _verify_case(record, view["report"], opts)
        view["record"] = record
    view["redacted"] = True
    view["editable"] = None
    return view
