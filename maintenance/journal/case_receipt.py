"""Script-free local case record, including superseded evidence and approvals."""

from base64 import b64encode
from hashlib import sha256
from fractions import Fraction
from html import escape
import json
from .review_receipt import _STYLE, _facts
from .trade_performance import _fixed

_CSS = _STYLE + """
main{max-width:900px;overflow-wrap:anywhere}body{background:#eef3f2}
small{color:#176857;font-weight:700;letter-spacing:.08em}
article{margin:12px 0 0;padding:12px 16px;border-left:3px solid #93afaa;background:#f5f8f9}
.closed article:last-child{background:#e6f4ee;border-color:#267260}
summary{cursor:pointer;color:#175949}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:.84rem}
time{font-size:.85rem;color:#485971;display:block}
.issue{margin:6px 0;background:#fff3e3;color:#78430c;padding:9px;border-radius:6px}
@media(max-width:540px){.summary{grid-template-columns:1fr 1fr}.summary dd{font-size:1rem}article{padding:10px}}
"""
_KINDS = {"statement": "模拟结单对账", "allocation": "策略成交归因", "calendar": "回放交易日历"}
_STATUS = {
    "open": "待分派",
    "assigned": "待补证",
    "returned": "已退回",
    "pending": "待复核",
    "approved": "已复核，待关闭",
    "closed": "已关闭",
}
_ACTIONS = {
    "open": "发现异常",
    "assign": "分派",
    "submit": "补交证据",
    "return": "退回补证",
    "approve": "独立复核通过",
    "close": "关闭",
}
_CODES = {
    "missing_execution": "缺成交",
    "extra_execution": "多余成交",
    "fee": "费用差异",
    "position": "持仓差异",
    "cash": "现金差异",
    "missing_allocation": "成交分配不足",
    "session_mismatch": "观察日与日历不符",
    "symbol": "标的差异",
    "side": "方向差异",
    "quantity": "数量差异",
    "price": "价格差异",
}


def _json(value: object) -> str:
    return escape(json.dumps(value, indent=2, ensure_ascii=False))


def _describe(issue: dict) -> str:
    code = issue["code"]
    if code == "missing_allocation":
        return "、".join(
            f'{g["execution_id"]} 第 {g["line"]} 行缺 {g["missing_quantity_exact"]} 股' for g in issue["gaps"]
        )
    if code == "session_mismatch":
        return f'预期 {issue["expected"]}，实际观察到 {issue["observed"]}'
    lines = "、".join(map(str, issue.get("internal_lines", [])))
    location = issue.get("execution_id", issue.get("symbol", ""))
    if lines:
        location += f" 原件第 {lines} 行"
    if code in ("missing_execution", "extra_execution"):
        return location
    expected = issue.get("internal", issue.get("internal_exact"))
    if code == "cash":
        expected = _fixed(Fraction(expected)) + " USD"
    observed = issue["observed"]
    return f'{location} · 内部 {expected if expected is not None else "缺记录"}，结单 {observed if observed is not None else "缺记录"}'


def render(record: dict) -> bytes:
    state = record["state"]
    log = []
    for n, event in enumerate(record["events"], 1):
        cmd, result = event["command"], event["result"]
        action = cmd["action"]
        note = escape(cmd["note"])
        extra = ""
        if action == "assign":
            extra = f' → {escape(cmd["args"]["owner"])}'
        if action == "approve":
            extra = f'<p>审批有效至 {escape(result["approval"]["expires_at"])}</p>'
        if action in ("open", "submit"):
            for issue in result["check"]["issues"]:
                extra += f'<div class="issue">{_CODES[issue["code"]]} · {escape(_describe(issue))}</div>'
        log.append(
            f"""<article><time>{escape(event['at'])}</time>
        <strong>{n}　{_ACTIONS[action]} · {escape(cmd['actor'])} · v{result['revision']}</strong>{extra}
        <p>{note}</p><details><summary>查看证据摘要、操作与核验结果</summary><pre>{_json(event)}</pre></details></article>"""
        )
    intro = _facts(
        [
            ("记录状态", "审批已过期" if record["approval_expired"] else _STATUS[state["status"]]),
            ("经办人", state.get("owner", "待分派")),
            ("证据版本", f'v{state["revision"]}'),
            ("当前差异", str(len(state["check"]["issues"]))),
        ]
    )
    style = b64encode(sha256(_CSS.encode()).digest()).decode()
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{style}'; base-uri 'none'">
    <title>异常复核 · {escape(record['case_id'])}</title><style>{_CSS}</style></head>
    <body><main><small>RIX JOURNAL LAB　/　离线演练</small><h1>{_KINDS[state['kind']]} · {escape(record['case_id'])}</h1>
    <dl class="summary">{intro}</dl><p>按保存的原件重新核对。身份基于本机角色密钥，时间使用 UTC。记录反映导出时的状态，关闭时重新检查审批期限。</p>
    <section class="{state['status']}"><h2>处置记录</h2>{''.join(log)}</section><section><h2>最新事件 SHA256</h2>
    <code>{state['head']}</code><p>请将摘要另存，用于验证后续移交的历史版本。</p></section>
    </main></body></html>""".encode()
