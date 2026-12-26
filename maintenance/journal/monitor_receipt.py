"""Offline status panel for the paper strategy overview."""

from html import escape

from .strategy_receipt import _NAMES, _usd

_LABELS = {**_NAMES, "retired": "已停用", "unstarted": "未启动"}


def _next(row):
    if not row["next_session"]:
        return '<span class="quiet">无后续检查</span>'
    checks = row["checks"]
    conditions = []
    if "next_open_entry" in checks:
        conditions.append("开盘尝试做多")
    if "trade_stop" in checks:
        stop = str(row["stop"])
        if float(f'{row["stop"]:.2f}') == row["stop"]:
            stop = f'{row["stop"]:.2f}'
        conditions.append(f"持仓且最低价 ≤ {stop} 止损")
    if "close_invalidation" in checks:
        sign = "≤" if row["direction"] == "up" else "≥"
        conditions.append(f'收盘价 {sign} {_usd(row["threshold"])} 失效')
    if "mark_close" in checks:
        conditions.append("收盘计价")
    prefix = "恢复后 · " if row["status"] == "paused" else ""
    return f'<b>{prefix}{row["next_session"]}</b><small>{"，".join(conditions)}</small>'


def _events(row, idx):
    events = []
    for number, event in enumerate(row["events"], 1):
        at = event["at"].removesuffix("+00:00").replace("T", " ")
        session = f' · 交易日 {event["session"]}' if event["session"] else ""
        anchor = f"operation-{idx}-{number}"
        events.append(f"""<li id="{anchor}"><small>{at} UTC　{escape(event["actor"])}</small>
            <b>{_LABELS[event["action"]]}</b>　{escape(event["note"])}{session}
            <a href="#{anchor}">#{number}</a><code>事件 SHA256　{event["head"]}</code></li>""")
    return f"""<details class="audit"><summary>查看运行记录</summary>
        <ol>{''.join(events)}</ol><code>版本 SHA256　{row["version"]}</code>
        <code>策略历史 head　{row["head"]}</code></details>"""


def _tags(row):
    tags = [row["status"]]
    if row["status"] == "archived":
        tags.insert(0, row["outcome"])
    if row["retired"]:
        tags.append("retired")
    return tags


def _item(row, idx, view, comparison):
    tags = _tags(row)
    status = "".join(f'<span class="state {tag}">{_LABELS[tag]}</span>' for tag in tags)
    position = f'{row["shares"]} 股' if row["shares"] is not None else "—"
    stamp = row["checked_at"]
    checked = (
        f'<time datetime="{stamp}">{stamp[:19].replace("T"," ")}</time><small>交易日 {row["last_session"]}</small>'
        if stamp
        else "尚未检查"
    )
    links = ""
    if view["report"]:
        for identity in row["verified_fills"]:
            fill = view["fills"][identity]
            links += f'<a class="chip" href="#fill-{fill["line"]}">{escape(identity)} ↗</a>'
        if comparison is not None:
            links += f'<a class="chip" href="#execution-{comparison}">执行对照 ↗</a>'
        if not links:
            links = "<small>未关联成交</small>"
    run = escape(row["run_id"] or "未创建运行")
    return f"""<article class="watch" id="run-{idx}" data-states="{' '.join(tags)}">
        <div class="watch-grid">
        <div><b>{escape(row["strategy_id"])} · {run}</b><small>版本 {row["version"][:12]}</small></div>
        <div class="states">{status}</div>
        <div><b>{position}</b><small>{escape(row["symbol"])}</small></div>
        <div class="checked">{checked}</div>
        <div class="trigger">{_next(row)}</div></div>
        <div class="watch-links">{links}</div>{_events(row, idx)}</article>"""


def panel(view):
    monitor = view["monitor"]
    rows = monitor["rows"]
    options = []
    for tag in ("running", "paused", "failed", "terminated", "completed", "archived", "retired", "unstarted"):
        count = sum(tag in _tags(row) for row in rows)
        if count:
            options.append(f'<option value="{tag}">{_LABELS[tag]} · {count}</option>')
    comparisons = (
        {item["monitor_index"]: i for i, item in enumerate(view["deviation"]["items"])}
        if view["deviation"]
        else {}
    )
    items = "".join(_item(row, idx, view, comparisons.get(idx)) for idx, row in enumerate(rows))
    note = "仅链接绩效截止前已核对原行和分配的成交。" if view["report"] else "本页未导入绩效资料。"
    return f"""<section class="panel monitor" id="monitor">
        <div class="heading"><h2>运行监控</h2><div class="tools">{len(monitor["heads"])} 个策略
        <select id="run-filter" aria-label="按运行或版本状态筛选" hidden>
        <option value="">全部记录 · {len(rows)}</option>{''.join(options)}</select></div></div>
        <p class="scope">历史模拟 · 导出时快照　持仓取自每次独立的规则回放，需手动推进。{note}</p>
        <div class="watch-grid watch-labels"><span>策略 / 运行</span><span>运行状态</span><span>持仓</span>
        <span>最近检查 · UTC</span><span>下一触发条件 · USD</span></div>{items}
        <p class="foot">最近检查取最后一次成功推进的时间。暂停期间不检查，终止、失败、归档及停用保留原持仓。收盘失效只记录判断。</p></section>"""
