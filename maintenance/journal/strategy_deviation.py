"""Compare paper allocations with replayed next-open-stop.v1 actions, at the CSV cutoff."""

from collections import defaultdict
from fractions import Fraction

from .strategy_card import digest, encode
from .strategy_simulation import execution_stamp


def benchmark(run, as_of):
    """Use only the checked portion of a pinned run. Sequence seconds are not market times."""
    decision = run.spec.decision
    return dict(
        decision_id=digest(encode(decision)),
        entry=decision["decision"],
        cutoff=decision["cutoff"],
        completed=run.outcome == "completed",
        rules=run.spec.card["rules"],
        legs={f["side"].lower(): f for i, f in enumerate(run.fills, 1) if execution_stamp(f, i) <= as_of},
    )


def _compare(side, plan, executions):
    # This engine offers at most one entry and one stop. Aggregate partial
    # executions of each action, never net a buy against a sell.
    row = dict(
        side=side,
        plan=plan,
        ids=[f["id"] for f in executions],
        actual=None,
        changes=[],
        impact=None,
        quantity_delta=None,
        price_delta=None,
    )
    if not executions:
        return dict(row, status="pending", reason="截止前未见对应成交")
    qty = sum(Fraction(f["quantity"]) for f in executions)
    value = sum(Fraction(f["price"]) * Fraction(f["quantity"]) for f in executions)
    fees = sum(Fraction(f["fee"]) for f in executions)
    days = sorted({f["time"][:10] for f in executions})
    row["actual"] = dict(days=days, quantity=qty, price=value / qty, fee=fees)
    if not plan:
        return dict(row, status="deviated", changes=["规则外成交"])
    target = Fraction(plan["price_cents"], 100)
    row["quantity_delta"] = qty - plan["shares"]
    row["price_delta"] = value / qty - target
    row["impact"] = (1 if side == "sell" else -1) * (value - qty * target) - fees
    if days != [plan["date"]]:
        row["changes"].append("交易日")
    if row["quantity_delta"]:
        row["changes"].append("股数")
    if any(Fraction(f["price"]) != target for f in executions):
        row["changes"].append("成交价")
    if any(Fraction(f["fee"]) for f in executions):
        row["changes"].append("费用")
    return dict(row, status="deviated" if row["changes"] else "matched")


def _block(row, executions):
    if not row:
        return "缺少对应策略版本或运行记录"
    if any(f["decision_id"] != row["benchmark"]["decision_id"] for f in executions):
        return "决定摘要不一致"
    if any(f["symbol"] != row["symbol"] for f in executions):
        return "成交标的与规则不一致"
    if not row["last_session"]:
        return "尚未推进模拟交易日"
    if not row["benchmark"]["completed"] and any(f["time"][:10] > row["last_session"] for f in executions):
        return "成交超出已检查交易日"
    inventory = Fraction()
    for f in executions:
        inventory += Fraction(f["quantity"]) * (1 if f["side"] == "buy" else -1)
        if inventory < 0:
            return "本次运行缺少对应买入证据"
    return None


def analyze(monitor, report, runs, fills):
    """Attribution supplies exact allocated shares/fees and withholds incomplete cycles."""
    if not monitor:
        return None
    history = {
        (r["strategy_id"], r["version"], r["run_id"]): (i, r)
        for i, r in enumerate(monitor["rows"])
        if r["run_id"]
    }
    allocated = defaultdict(list)
    for strategy in report["strategies"]:
        for version in strategy["versions"]:
            for trade in version["open"] + version["closed"]:
                for f in trade["fills"]:
                    allocated[f["run_id"]].append(dict(f, symbol=trade["symbol"]))
    blocked = defaultdict(list)
    for group in report["withheld"]:
        for identity in group["execution_ids"]:
            for link in fills[identity]["links"]:
                blocked[link["run_id"]].append(identity)
    result = []
    for rid, ref in runs.items():
        index, row = history.get((ref["strategy_id"], ref["version"], rid), (None, None))
        actual = sorted(allocated[rid], key=lambda f: (f["time"], f["line"]))
        plans = row["benchmark"]["legs"] if row else {}
        if not (actual or plans or blocked[rid]):
            continue
        reason = "归因未齐，整轮暂缓核对" if blocked[rid] else _block(row, actual)
        legs = []
        if not reason:
            for side in ("buy", "sell"):
                group = [f for f in actual if f["side"] == side]
                if group or side in plans:
                    legs.append(_compare(side, plans.get(side), group))
        position = None
        if not reason and all(leg["actual"] for leg in legs):
            position = dict(
                planned=sum(f["shares"] * (1 if side == "buy" else -1) for side, f in plans.items()),
                observed=sum(Fraction(f["quantity"]) * (1 if f["side"] == "buy" else -1) for f in actual),
            )
        result.append(
            dict(
                **ref,
                monitor_index=index,
                reason=reason,
                legs=legs,
                position=position,
                ids=[f["id"] for f in actual] + blocked[rid],
                gap=bool(blocked[rid]),
            )
        )
    counts = dict(matched=0, deviated=0, pending=0)
    for item in result:
        if item["reason"]:
            counts["pending"] += 1
        for leg in item["legs"]:
            counts[leg["status"]] += 1
    return dict(items=result, counts=counts)
