"""Static owner-only BTC reconciliation pages and links to the exact source rows."""

from base64 import b64encode
from hashlib import sha256
from html import escape
from pathlib import Path

from .strategy_card import encode

REASONS = dict(
    shallow="确认数不足",
    pending="未入块",
    inactive="非有效链",
    chain="区块链路不一致",
    depth="确认数不符",
    order="区块顺序不符",
    tip="节点链尖不同",
    anchor="期末区块不符",
    coin_block="输出区块不符",
    scan="扫描不完整",
    opening="期初不符",
    absent="缺交易回执",
    identity="交易编号不符",
    disagree="两节点记录不一致",
    late="截止后取得",
    prevout="缺前序输出",
    outpoint="前序输出不符",
    double_spend="重复花费",
    ownership="输入归属不符",
    fee_missing="未返回手续费",
    fee_math="手续费与输入输出差额不符",
    fee_ledger="手续费与台账不符",
    transfer="划转金额不符",
    delta="账户变动不符",
    balance="期末未花费输出不符",
    ledger="账面余额不符",
)
CSS = Path(__file__).with_name("portfolio_receipt.css").read_text(encoding="utf-8") + """
main,small,code,pre{overflow-wrap:anywhere}pre{white-space:pre-wrap;font-size:12px}
article,.grid{margin:12px 0}article article{background:#f6f9fb}
nav a{font-size:14px}a.current{background:#125d55;color:white}
summary{cursor:pointer;color:#125682}small{margin:6px 0}
.summary b{font-size:20px}h2{scroll-margin:15px}
@media(max-width:420px){.summary{grid-template-columns:100%}h1{font-size:24px}}
"""


def show(n):
    return "待核" if n is None else f"{n:,}"


def why(issues):
    return " · ".join(REASONS[i] for i in issues) or "一致"


def render(key, cases, doc, report, trace):
    css_hash = b64encode(sha256(CSS.encode()).digest()).decode()
    book = doc["book"]
    menu = "".join(
        f'<a class="{"current" if case==key else ""}" href="{case}.html">{label}</a>'
        for case, label in cases.items()
    )
    badges = "".join(
        f"<div><small>{title}</small><b>{show(value)}</b></div>"
        for title, value in [
            ("期初账面", book["opening_sat"]),
            ("本账户承担手续费", report["account_fees_sat"]),
            ("台账推算期末", report["ledger_sat"]),
            ("已核实期末", report["verified_sat"]),
        ]
    )
    closing = report["verified_sat"]
    confirmed = f"{closing//100000000}.{closing%100000000:08d} BTC" if closing is not None else "暂停确认余额"
    sections = []
    for i, entry in enumerate(book["entries"]):
        tid = entry["id"]
        route = trace["entries"][tid]
        cards = []
        for name, node in report["nodes"].items():
            raw = doc["nodes"][name]
            row = node["rows"].get(tid)
            ref = route["nodes"][name]
            if not row or "txid" not in row:
                content = why(row["issues"] if row else node["issues"])
            else:
                header_link = f'<a href="#chain-{name}">核对区块链路</a>' if ref["header"] else "未定位有效区块"
                content = f"""<p>{why(row["issues"])}</p>
                计算确认 {show(row["depth"])}　·　节点报告 {show(row["reported_depth"])}
                <p>输入 {show(sum(row["inputs_sat"]) if row["inputs_sat"] else None)}　输出 {show(sum(row["outputs_sat"]))}<br>
                手续费复算 {show(row["calculated_fee_sat"])}　报告 {show(row["reported_fee_sat"])}<br>
                本账户变动 {show(row["account_delta_sat"])}</p>{header_link}
                <small>{ref["receipt"]}　{ref["header"] or ""}</small>
                <details><summary>查看模拟回执与前序输出</summary><pre>{escape(encode(raw["receipts"][i]).decode())}</pre></details>"""
            cards.append(f'<article id="{name}-{tid}"><b>节点 {name}</b>　{content}</article>')
        sections.append(
            f"""<article id="tx-{tid}"><b>{tid} · {"转入" if entry["side"]=="in" else "转出"} {show(entry["amount_sat"])} 聪</b>
        <small>{entry["at"]}　·　{entry["txid"]}</small>
        全笔手续费 {show(entry["network_fee_sat"])}　·　账面变动 {show(entry["delta_sat"])}
        <div class="refs"><a href="{route["template"]}">原组合数量样例</a>
        <a href="{route["statement"]}">原交易所费用（单独核算）</a>
        <a href="#balance">期末余额</a></div><div class="grid">{"".join(cards)}</div></article>"""
        )
    scans = []
    for name, node in report["nodes"].items():
        raw = doc["nodes"][name]
        if "tip" not in node:
            detail = "截止后取得，未用于本期对账。"
        else:
            detail = f"""<p>链尖高度 {node["height"]}　·　{why(node["issues"])}</p><small>{node["tip"]}</small>
            <p>期初扫描 {show(node["opening_sat"])}　·　逐笔推算 {show(node["projected_sat"])}<br>
            期末扫描 {show(node["observed_sat"])} 聪</p>
            <details><summary>期初与期末未花费输出</summary><pre>{escape(encode([raw["opening"],raw["closing"]]).decode())}</pre></details>
            <details><summary>按高度核对区块头</summary><pre>{escape(encode(raw["headers"]).decode())}</pre></details>"""
        scans.append(f'<article id="chain-{name}"><b>节点 {name}</b>　{raw["obtained_at"]}{detail}</article>')
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{css_hash}'; base-uri 'none'; form-action 'none'">
    <title>{cases[key]} · BTC 模拟对账</title><style>{CSS}</style><main id="top">
    <header><div>RIX JOURNAL　/　BITCOIN CORE　/　REGTEST</div>
    <h1>BTC 只读模拟对账</h1>{cases[key]}　·　截止 {report["as_of"]}　·　单位为聪</header>
    <nav>{menu}</nav><section class="summary">{badges}</section>
    <article class="{"ok" if report["valid"] else "unknown"}"><strong>{confirmed}</strong>
    <p>{why(report["issues"])}</p>本例要求两节点同一链尖，每笔至少 {report["min_depth"]} 次确认。未入块或缺证不填零。
    仅借用 Orbit 样例的数量、方向和时间。BTC 模拟划转与 XCO 成交、策略收益分开，转入方不承担本例的网络费。</article>
    <nav><a href="#tx-T1">T1 转入</a><a href="#tx-T2">T2 转出</a><a href="#tx-T3">T3 转出</a>
    <a href="#balance">核对余额</a><a href="baseline/index.html">当前组合</a>
    <a href="{key}.input.json">模拟原件</a><a href="{key}.json">结果 JSON</a><a href="trace.json">逐条索引</a></nav>
    {"".join(sections)}<h2 id="balance">账户余额与区块证据</h2>
    <div class="grid">{"".join(scans)}</div><small>模拟原件 SHA256　{report["sha256"]}</small>
    <footer>仅供所有者离线复核。原件包含事后记录。未读取真实钱包或访问节点。　<a href="#top">返回顶部</a></footer></main></html>""".encode()
