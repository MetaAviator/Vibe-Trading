"""Offline strategy attribution, including gaps and the original execution trail."""

from base64 import b64encode
from fractions import Fraction
from hashlib import sha256
from html import escape

from .performance_receipt import _CSS, _source_lines, _trade
from .trade_performance import _fixed

_STYLE = _CSS + """
h1{letter-spacing:0} h2{font-size:1.1rem} h3{margin:14px 0 4px}
main{max-width:1000px} .note{padding:12px;background:#eef7f4;border-left:4px solid #267260}
.gap{background:#fff2de;border-left-color:#aa580a;color:#653403}
.rollup th,.rollup td{text-align:right;min-width:0;white-space:nowrap}
.rollup th:first-child{text-align:left;white-space:normal;overflow-wrap:anywhere}
.rollup{table-layout:fixed}.rollup th:first-child{width:25%}
.rollup tbody th{background:white}.rollup .sum>*{background:#e4f3ed;font-weight:700}
.rollup td{white-space:normal;overflow-wrap:anywhere}
a{color:#175949;text-underline-offset:3px}
section,details{scroll-margin-top:12px}summary{line-height:1.9}
details details{padding:8px 0;border:0}details[open]>summary{color:#175949}
p,summary,h3{overflow-wrap:anywhere}.trace{font-size:.87rem;background:#f6f8fa;padding:8px}
@media(max-width:620px){
.rollup thead{display:none}.rollup tr{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));margin:8px 0}
.rollup th:first-child{grid-column:1/-1;width:auto;background:#f3f6fa}
.rollup td{display:block;text-align:left;padding:6px}
.rollup td:before{content:attr(data-label);display:block;color:#44536b;font-size:.76rem}
}
"""
_LABELS = ("完整单", "赢 / 亏 / 平", "胜率", "赔率", "净盈亏", "费用")


def _row(label: str, group: dict, total: bool = False) -> str:
    rate = group["win_rate_pct"]
    values = (
        group["count"],
        f'{group["wins"]} / {group["losses"]} / {group["flat"]}',
        f"{rate}%" if rate is not None else "—",
        group["payoff_ratio"] or "—",
        group["net_usd"],
        group["fees_usd"],
    )
    cells = "".join(f'<td data-label="{title}">{v}</td>' for title, v in zip(_LABELS, values, strict=True))
    return f'<tr class="{"sum" if total else ""}"><th scope="row">{label}</th>{cells}</tr>'


def _table(report: dict, window: str, title: str) -> str:
    rows = [
        _row("账户整体", report["account"][window]),
        _row("已归因合计", report["attributed"][window], True),
    ]
    for n, s in enumerate(report["strategies"]):
        rows.append(_row(f'<a href="#s{n}">{escape(s["strategy_id"])}</a>', s[window]))
    headers = "".join(f"<th>{title}</th>" for title in _LABELS)
    return f'<section><h2>{title}</h2><table class="rollup"><thead><tr><th>口径</th>{headers}</tr></thead><tbody>{"".join(rows)}</tbody></table></section>'


def _linked_cycle(trade: dict, start: str) -> str:
    refs = "".join(
        f'<p class="trace">原行 {_source_lines(f)} · <code>{escape(f["id"])}</code> · 分配 #{f["allocation_index"]}'
        f'<br>运行 {f["run_id"]} → 决定 {f["decision_id"]} → 订单 {f["order_id"]}</p>'
        for f in trade["fills"]
    )
    return _trade(trade, start).removesuffix("</details>") + refs + "</details>"


def _detail(strategy: dict, n: int, start: str) -> str:
    sections = []
    for version in strategy["versions"]:
        rows = _row("近 30 日", version["recent_30_days"]) + _row("历史累计", version["history"])
        headers = "".join(f"<th>{label}</th>" for label in _LABELS)
        cycles = "".join(_linked_cycle(t, start) for t in version["open"] + list(reversed(version["closed"])))
        sections.append(
            f"""<h3>版本 {version['version']}</h3><table class="rollup"><thead><tr><th>期间</th>{headers}</tr></thead>
            <tbody>{rows}</tbody></table>{cycles}"""
        )
    return f'<section id="s{n}"><h2>{escape(strategy["strategy_id"])} · 版本与逐单明细</h2>{"".join(sections)}</section>'


def render(report: dict) -> bytes:
    account = report["account"]
    start = account["recent_30_days"]["start_date"]
    coverage = report["coverage"]
    mode = {"synthetic": "合成", "paper": "模拟", "backtest": "回测"}[report["mode"]]
    state = {
        "empty": "截止时暂无成交",
        "complete": "截至此时的已导入成交均已归因",
        "partial": "部分成交待补证",
    }[coverage["status"]]
    issues = []
    for group in report["withheld"]:
        missing = "、".join(
            f'{escape(g["execution_id"])}（行 {_source_lines(g)}，缺 {g["missing_quantity_exact"]} 股）'
            for g in group["gaps"]
        )
        ids = "、".join(escape(i) for i in group["execution_ids"])
        issues.append(
            f'<p>{group["symbol"]} 缺少分配依据的成交为 {missing}。本轮暂缓归因的成交为 {ids}。</p>'
        )
    ledger = report["reconciliation"]
    diff = ledger["closed_net_minus_account_usd"]
    explanation = (
        f'已归因净额减账户完整交易净额，近 30 日 {diff["recent_30_days"]} USD，历史 {diff["history"]} USD。'
        if diff is not None
        else "存在待补证交易，暂不比较完整净额差值。"
    )
    totals = ledger["account"]
    detail = "".join(_detail(s, n, start) for n, s in enumerate(report["strategies"]))
    account_rows = "".join(_trade(t, start) for t in account["open"] + list(reversed(account["closed"])))
    coverage_note = "已匹配预记摘要" if report["manifest_digest_checked"] else "仅记录摘要，未独立核对"
    style_hash = b64encode(sha256(_STYLE.encode()).digest()).decode()
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{style_hash}'; base-uri 'none'">
<title>策略绩效归因 · Rix Journal Lab</title><style>{_STYLE}</style></head>
<body><main><small>RIX JOURNAL LAB　/　{mode}数据　/　USD</small><h1>策略绩效归因</h1>
<p>账户 {report['account_id']}　·　组合 {report['portfolio_id']}<br>截至 {account['as_of']}（{escape(account['time_zone'])}）</p>
<div class="note {'gap' if issues else ''}"><b>{state}</b>　{coverage['attributed_rows']} / {coverage['included_rows']} 条成交纳入策略统计
{''.join(issues)}</div>
{_table(report,'recent_30_days',f'近 30 日 · {start} 起')}
{_table(report,'history','导入历史累计')}
<p>账户按标的清仓计一单，各策略按版本独立清仓计数。按最终平仓时间归属，持平也计入胜率分母。
赔率为平均盈利除以平均亏损绝对值。— 表示样本不足。未平仓单列。</p>
<section><h2>账户核对</h2><p>已归因和待补证部分加总后，持仓数量、成交现金与已发生费用均与原始成交相符。
净成交现金 {_fixed(Fraction(totals['net_trade_cash_exact']))} USD，已发生费用 {_fixed(Fraction(totals['incurred_fees_exact']))} USD。</p>
<p>{explanation} 清仓时间、未平仓和各段独立舍入至美分都可能影响差值。</p>
<details><summary>查看账户原始交易与费用</summary>{account_rows or '暂无交易'}</details></section>
{detail}
<section><h2>证据范围</h2><p>仅核对给定文件及分配记录。期初空仓由提供者声明，资料缺口未知。点击交易可追溯到分配记录与 CSV。
分数表示精确的数量或费用。</p>
<p>成交 SHA256<br><code>{account['source_sha256']}</code></p>
<p>分配清单 SHA256 · {coverage_note}<br><code>{report['manifest_sha256']}</code></p>
<p>列映射 SHA256<br><code>{account['map_sha256'] or '使用标准列'}</code></p></section>
</main></body></html>""".encode()
