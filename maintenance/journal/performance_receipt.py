"""Render a standalone, script-free trade performance comparison."""

from base64 import b64encode
from fractions import Fraction
from hashlib import sha256
from html import escape

from .review_receipt import _STYLE
from .trade_performance import _fixed

_CSS = _STYLE + """
body{background:#eef3f2}main{max-width:900px}h1{font-size:1.8rem}
small{font-weight:600;color:#176857;letter-spacing:.08em}
.compare td,.compare th{min-width:0;white-space:normal;padding:9px 5px}
.compare td{text-align:right}.compare tr:first-child td,.compare tr:nth-child(3) td{font-weight:700}
.compare thead th:not(:first-child){text-align:right;background:#e4f3ed}
details{padding:14px 0;border-bottom:1px solid #dfe5ed}
summary{cursor:pointer;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
summary b{display:inline-block;min-width:6rem}
code{overflow-wrap:anywhere;white-space:pre-wrap}
@media(max-width:480px){main{padding:12px}h1{font-size:1.4rem}p{font-size:.9rem}}
"""


def _source_lines(fill: dict) -> str:
    if "end_line" in fill:
        return f'{fill["line"]}–{fill["end_line"]}'
    return str(fill["line"])


def _trade(t: dict, start: str) -> str:
    label = {"win": "盈利", "loss": "亏损", "flat": "持平", "open": "未平仓"}[
        t["outcome"]
    ]
    if t["closed_at"]:
        period = "近 30 日" if t["closed_at"][:10] >= start else "更早"
        end = t["closed_at"]
    else:
        period = f'剩余 {t["remaining_quantity_exact"]} 股'
        end = "尚未平仓"
    rows = "".join(
        f'<tr><td>{_source_lines(f)}</td><td><code>{escape(f["id"])}</code></td><td>{f["time"]}</td>'
        f'<td>{"买入" if f["side"]=="buy" else "卖出"}</td><td>{f["quantity"]}</td>'
        f'<td>{f["price"]}</td><td>{f["fee"]}</td></tr>'
        for f in t["fills"]
    )
    legs = "".join(
        f'<p><code>{escape(m["buy_id"])} → {escape(m["sell_id"])}</code> · {m["quantity_exact"]} 股'
        f' · 买卖分摊费用 {m["buy_fee_exact"]} / {m["sell_fee_exact"]} · 净额 {m["net_usd"]}</p>'
        for m in t["fifo"]
    )
    fees = _fixed(Fraction(t["incurred_fees_exact"]))
    return f"""<details><summary><b>{t['symbol']}</b> {label}　{t['realized_net_usd']} USD　·　{period}
    <br>{t['opened_at']} → {end}</summary>
    <p>已发生费用 {fees} USD　·　已实现部分分摊费用 {t['realized_fees_exact']} USD</p>
    <div class="scroll"><table><thead><tr><th>原行</th><th>成交 ID</th><th>时间</th><th>方向</th>
    <th>数量</th><th>价格</th><th>费用</th></tr></thead><tbody>{rows}</tbody></table></div>{legs}</details>"""


def render(report: dict) -> bytes:
    recent, history, coverage = (
        report["recent_30_days"],
        report["history"],
        report["coverage"],
    )
    start = recent["start_date"]
    style_hash = b64encode(sha256(_CSS.encode()).digest()).decode()

    def value(group: dict, key: str) -> str:
        if key == "outcomes":
            return f'{group["wins"]} / {group["losses"]} / {group["flat"]}'
        if group[key] is None:
            return "—"
        return str(group[key]) + ("%" if key == "win_rate_pct" else "")

    metrics = [
        ("净盈亏", "net_usd"),
        ("胜率", "win_rate_pct"),
        ("赔率", "payoff_ratio"),
        ("完整交易", "count"),
        ("赢 / 亏 / 平", "outcomes"),
        ("平均盈利", "avg_win_usd"),
        ("平均亏损", "avg_loss_usd"),
        ("费用", "fees_usd"),
    ]
    rows = "".join(
        f'<tr><th scope="row">{label}</th><td>{value(recent,k)}</td><td>{value(history,k)}</td></tr>'
        for label, k in metrics
    )

    def details(status: str) -> str:
        return (
            "".join(_trade(t, start) for t in reversed(report[status]))
            or "<p>无记录</p>"
        )

    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{style_hash}'; base-uri 'none'">
    <title>逐单绩效 · Rix Journal Lab</title><style>{_CSS}</style></head>
    <body><main><small>RIX JOURNAL LAB　 /　 USD</small><h1>逐单绩效</h1>
    <p>截至 {report['as_of']}（{escape(report['time_zone'])}）<br>近 30 个自然日从 {start} 起，按最终平仓时间归属。</p>
    <table class="compare"><thead><tr><th>指标</th><th>近 30 日</th><th>导入历史</th></tr></thead><tbody>{rows}</tbody></table>
    <p>胜率按盈利笔数占完整交易的比例计算，含持平单。赔率为平均净盈利除以平均净亏损绝对值。
    缺样本时显示 —，赔率需同时有盈利和亏损。</p>
    <section><h2>完整交易 · {history['count']} 笔</h2><p>展开查看原始行和 FIFO 配对。金额以美元计，费用分摊可显示为分数。</p>{details('closed')}</section>
    <section><h2>未平仓 · {len(report['open'])} 笔</h2><p>部分卖出的已实现净额与已发生费用单列，清仓前不计入上表。持仓估值不参与统计。</p>{details('open')}</section>
    <section><h2>资料范围</h2><p>{coverage['first_fill'] or '无'} 至 {coverage['last_fill'] or '无'}，
    共 {coverage['included_rows']} 条成交，排除截止后 {coverage['excluded_later_rows']} 条。
    期初空仓由提供者声明。历史仅限所给成交，资料缺口未知。</p>
    <p>CSV SHA256<br><code>{report['source_sha256']}</code></p>
    <p>列映射 SHA256<br><code>{report['map_sha256'] or '使用标准列'}</code></p></section>
    </main></body></html>""".encode()
