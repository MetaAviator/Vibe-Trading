"""Standalone, script-free summary of one replayed paper run."""

from base64 import b64encode
from fractions import Fraction
from hashlib import sha256
from html import escape
import json

from .review_receipt import _STYLE, _facts
from .trade_performance import _fixed

_CSS = _STYLE + """
body{background:#edf3f2}main{max-width:920px;overflow-wrap:anywhere}
small,summary{color:#126052;font-weight:650}summary{cursor:pointer}
article{padding:12px 16px;background:#f3f7f7;border-left:3px solid #599389;margin:8px 0}
aside{padding:12px 16px;background:#fff3df;color:#794716;border-radius:8px}
pre{white-space:pre-wrap;overflow-wrap:anywhere}time{color:#4e6276;font-size:.85rem;display:block}
@media(max-width:540px){.summary,.facts{grid-template-columns:1fr 1fr}.summary dd{font-size:1.05rem}dl div{padding:9px}}
"""
_NAMES = dict(
    confirm="确认版本",
    start="启动模拟",
    step="推进交易日",
    pause="暂停",
    resume="恢复",
    terminate="终止",
    fail="记录失败",
    failed="已失败",
    retire="停用版本",
    archive="归档",
    confirmed="已确认",
    running="运行中",
    paused="已暂停",
    terminated="已终止",
    archived="已归档",
    completed="完成观察",
)


def _usd(cents):
    return _fixed(Fraction(int(cents), 100))


def render(report):
    card, run = report["card"], report["run"]
    sim, d = run["simulation"], card["decision"]
    state = _NAMES[run["status"]]
    if run["status"] == "archived":
        state += " · " + _NAMES[run["outcome"]]
    summary = _facts(
        [
            ("运行状态", state),
            ("已观察交易日", f'{run["sessions_seen"]} / {run["sessions_total"]}'),
            ("未平仓股数", str(sim["shares_at_horizon"])),
            ("模拟盈亏 · USD", _usd(sim["pnl_cents"])),
        ]
    )
    details = _facts(
        [
            ("决定截止日", d["cutoff"]),
            ("入场", "次日开盘做多" if d["decision"] == "long" else "仅观察"),
            ("方向", "看涨" if d["direction"] == "up" else "看跌"),
            ("收盘失效价 · USD", _usd(d["invalidation_cents"])),
            ("交易止损 · USD", str(d["trade_stop"])),
            ("首次失效", run["invalidated_on"] or "尚未发生"),
            ("上次观察", run["last_session"] or "未开始"),
            ("后续交易日", run["next_session"] or "无"),
        ]
    )
    warning = ""
    if sim["shares_at_horizon"]:
        warning = "<aside>仍有模拟持仓。盈亏按最后观察日收盘价估算，终止或归档不会自动卖出。</aside>"
    legs = []
    for i, f in enumerate(sim["fills"], 1):
        side = "买入" if f["side"] == "BUY" else "止损卖出"
        legs.append(
            f'<p>{f["date"]}　{side} {f["shares"]} 股 × {_usd(f["price_cents"])} USD　·　{escape(run["run_id"])}.{i}</p>'
        )
    log = []
    for event in report["events"]:
        cmd = event["command"]
        info = event["result"]
        session = info["last_session"] if cmd["action"] == "step" else ""
        log.append(f"""<article><time>{escape(event['at'])}</time>
        <b>{_NAMES[cmd['action']]}　{session} · {escape(cmd['actor'])}</b>
        <p>{escape(cmd['note'])} · {_NAMES[info['status']]}</p></article>""")
    style = b64encode(sha256(_CSS.encode()).digest()).decode()
    evidence = escape(json.dumps(report, indent=2, ensure_ascii=False))
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{style}'; base-uri 'none'">
    <title>模拟运行 · {escape(run['run_id'])}</title><style>{_CSS}</style></head>
    <body><main><small>RIX JOURNAL LAB　/　历史模拟　·　{escape(card['strategy_id'])}</small>
    <h1>{escape(run['symbol'])}　{escape(run['run_id'])}</h1>
    <dl class="summary">{summary}</dl>{warning}
    <section><h2>已确认的规则</h2><p>{escape(d['reason'])}</p><dl class="facts">{details}</dl>
    <p>初始 10,000 USD，按 100 USD 风险预算计算股数。零费用。收盘失效只记录判断，交易止损单独计算。历史数据的盘中可见时点未知。</p>
    <small>策略版本 SHA256</small><br><code>{run['version']}</code></section>
    <section><h2>模拟成交</h2>{''.join(legs) or ('开盘未满足入场条件' if sim['entry_rejected'] else '暂无成交')}</section>
    <section><h2>运行记录</h2><p>操作时间使用 UTC，操作者为本机填写的标识。仅展示本次运行及对应版本确认。</p>{''.join(log)}</section>
    <section><details><summary>查看策略卡、操作和文件摘要</summary><pre>{evidence}</pre></details></section>
    </main></body></html>""".encode()
