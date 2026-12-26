"""Rule and execution comparisons for the offline journal."""

from fractions import Fraction
from html import escape

from .strategy_receipt import _usd
from .trade_performance import _fixed

_LABELS = {"matched": "一致", "deviated": "有偏离", "pending": "待核对"}


def _number(value, signed=False):
    # Keep small differences visible even when smaller than a cent.
    for digits in (2, 4, 6):
        text = _fixed(value, digits)
        if Fraction(text) == value:
            break
    else:
        text = str(value)
    return ("+" if signed and value > 0 else "") + text


def _evidence(view, ids):
    links = [f'<a class="chip" href="#fill-{view["fills"][key]["line"]}">{escape(key)} ↗</a>' for key in ids]
    if any(key in view["affected"] for key in ids):
        links.append('<a class="chip" href="#review">分配复核 ↗</a>')
    return "".join(links)


def _leg(leg, view, row, idx):
    plan, actual = leg["plan"], leg["actual"]
    label = "买入" if leg["side"] == "buy" else "卖出"
    expected = "无此动作"
    if plan:
        label = "开盘买入" if plan["reason"] == "next_open" else "止损卖出"
        expected = (
            f'<b>{plan["shares"]} 股 × {_usd(plan["price_cents"])}</b><small>{plan["date"]} · 零费用</small>'
        )
        for number, event in enumerate(row.get("events", []), 1):
            if event["session"] == plan["date"]:
                expected += f'<a href="#operation-{idx}-{number}">规则检查 #{number} ↗</a>'
    observed = "未见成交"
    if actual:
        observed = f"""<b>{actual['quantity']} 股 × {_number(actual['price'])}</b>
        <small>{'、'.join(actual['days'])} · 费用 {_number(actual['fee'])}</small>"""
    changes = leg.get("reason") or "、".join(leg["changes"]) or "核对项一致"
    impact = "—"
    if leg["impact"] is not None:
        css = "down" if leg["impact"] < 0 else "up" if leg["impact"] > 0 else ""
        impact = f'<strong class="{css}">{_number(leg["impact"],True)}</strong>'
        if leg["changes"]:
            qty = leg["quantity_delta"]
            delta = _number(leg["price_delta"], True)
            changes += f'<small>差额 {"+" if qty>0 else ""}{qty} 股 · 均价差 {delta}</small>'
    return f"""<div class="leg {leg['status']}">
        <div><b>{label}</b> <span class="state">{_LABELS[leg["status"]]}</span></div>
        <div data-label="规则预期">{expected}</div>
        <div data-label="导入成交">{observed}</div>
        <div data-label="核对结果">{changes}</div>
        <div data-label="价格及费用影响">{impact}</div>
        <div class="trace">{_evidence(view,leg["ids"])}</div></div>"""


def _rules(row):
    plan = row["benchmark"]
    rules = plan["rules"]
    entry = "次日开盘尝试做多" if plan["entry"] == "long" else "仅观察"
    sign = "≤" if row["direction"] == "up" else "≥"
    return f"""<details class="rules"><summary>查看原定规则与版本摘要</summary>
        <p>{plan["cutoff"]} 决定 · {entry}。初始资金 {_usd(rules["cash_cents"])} USD，风险预算 {_usd(rules["risk_cents"])} USD。
        持仓时最低价 ≤ {row["stop"]} 触发止损，按开盘价和止损价中较低者模拟卖出。收盘价 {sign} {_usd(row["threshold"])} 仅记录失效。</p>
        <code>策略版本　{row["version"]}</code><code>决定　{plan["decision_id"]}</code></details>"""


def _item(item, view, i, versions):
    idx = item["monitor_index"]
    row = view["monitor"]["rows"][idx] if idx is not None else None
    title = escape(f'{item["strategy_id"]} · {item["run_id"]}')
    key = item["strategy_id"], item["version"]
    version = f'版本 {escape(item["version"][:12])}'
    if key in versions:
        version = f'<a href="#{versions[key]}">{version} ↗</a>'
    if row:
        title += f'　{escape(row["symbol"])}'
        if not view.get("redacted"):
            version += f'　<a href="#run-{idx}">运行历史 ↗</a>'
        if item["ids"] and set(item["ids"]) <= set(row["verified_fills"]):
            title += "　<small>成交与回放原行相同</small>"
    if item["reason"]:
        remedy = '<a href="#supplement">补交分配 ↗</a>' if item["gap"] else ""
        if view.get("redacted"):
            remedy = remedy.replace("补交分配", "查看缺口")
        body = f'<p class="pending">待核对 · {item["reason"]}　{remedy} {_evidence(view,item["ids"])}</p>'
    else:
        body = """<div class="leg leg-title"><span>动作</span><span>规则预期</span><span>导入成交</span>
            <span>核对结果</span><span>价格及费用影响</span></div>"""
        body += "".join(_leg(leg, view, row, idx) for leg in item["legs"])
    position = item["position"]
    if position:
        body += f'<p class="balances">截止持仓　规则预期 <b>{position["planned"]} 股</b>　导入成交 <b>{position["observed"]} 股</b></p>'
    return f"""<article class="execution" id="execution-{i}">
        <div class="pair"><strong>{title}</strong><small>{version}</small></div>
        {body}{_rules(row) if row else ""}</article>"""


def panel(view):
    data = view["deviation"]
    versions = {
        (s["strategy_id"], v["version"]): f"s{i}v{j}"
        for i, s in enumerate(view["report"]["strategies"])
        for j, v in enumerate(s["versions"])
    }
    items = "".join(_item(item, view, i, versions) for i, item in enumerate(data["items"]))
    if not items:
        items = '<p class="empty">暂无可对照的运行。请核对截止时点及分配清单中的运行与版本。</p>'
    c = data["counts"]
    return f"""<section class="panel" id="deviation">
        <div class="heading"><h2>执行偏离</h2><div class="score">
        <span>偏离 {c["deviated"]}</span><span>一致 {c["matched"]}</span><span>待核对 {c["pending"]}</span></div></div>
        <p class="scope">历史模拟 · USD　按绩效截止时点对照规则与导入成交。交易日按 UTC 核对，日内时机未验证。</p>
        {items}
        <p class="foot">按运行和买卖方向核对，证据不足的整次运行计一项待核对。拆单显示加权均价，逐笔检查价格。影响按成交股数计算，买入低于预期或卖出高于预期为正，再扣费用。未成交部分不估算损益。分配复核只确认归因。</p></section>"""
