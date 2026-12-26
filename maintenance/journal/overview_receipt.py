"""Render an offline, drillable overview. Financial values come from the journal engine."""

from base64 import b64encode
from fractions import Fraction
from hashlib import sha256
from html import escape
import json
from importlib.resources import files
from shlex import quote

from .case_receipt import _ACTIONS, _STATUS, _describe
from .monitor_receipt import panel
from .deviation_receipt import _number, panel as deviation_panel

_FILES = files(__package__)
_MODES = {"synthetic": "合成演练", "paper": "模拟交易", "backtest": "历史回测"}


def _profit(value):
    sign = "up" if Fraction(value) > 0 else "down" if Fraction(value) < 0 else ""
    prefix = "+" if sign == "up" else ""
    return f'<strong class="{sign}">{prefix}{value}</strong>'


def _metrics(group, label):
    rate = group["win_rate_pct"]
    payoff = group["payoff_ratio"]
    hint = "没有已平仓样本" if rate is None else "需同时有盈利和亏损样本"
    return f"""<div class="numbers" aria-label="{label}">
        <span>{rate + "%" if rate is not None else "—"}</span>
        <span title="{hint if payoff is None else "平均盈利 ÷ 平均亏损绝对值"}">{payoff or "—"}</span>
        <span title="盈利 {group["wins"]} · 亏损 {group["losses"]} · 持平 {group["flat"]}">{group["count"]}</span>
        <span title="精确费用 {group["fees_exact"]} USD">{group["fees_usd"]}</span>
        {_profit(group["net_usd"])}</div>"""


def _row(title, book, kind, href):
    return f"""<a class="line {kind}" href="#{href}"><div class="name">{title}</div>
        {_metrics(book["recent_30_days"], "近 30 日")}{_metrics(book["history"], "历史累计")}</a>"""


def _version_label(value):
    if len(value) == 64 and all(c in "0123456789abcdef" for c in value):
        # The version detail retains the full digest. Never use the display prefix as an ID.
        return value[:12] + "…"
    return value if value.startswith(("V", "v")) and value[1:].isdigit() else "v" + value


def _comparison(report):
    account = report["account"]
    partial = bool(report["withheld"])
    rows = [
        _row("账户整体", account, "account", "rounds"),
        _row("已覆盖部分" if partial else "策略合计", report["attributed"], "total", "versions"),
    ]
    for i, s in enumerate(report["strategies"]):
        title = f'<i class="mark color{i % 4}"></i>{escape(s["strategy_id"])}'
        rows.append(_row(title, s, "strategy", f"s{i}"))
        for j, v in enumerate(s["versions"]):
            name = f"<small>{escape(_version_label(v['version']))}</small>"
            rows.append(_row(name, v, "version", f"s{i}v{j}"))
    if not report["strategies"]:
        rows.append('<p class="empty">当前截止时点暂无可统计的策略成交。</p>')
    columns = '<div class="numbers"><span>胜率</span><span>赔率</span><span>样本</span><span>费用</span><span>净盈亏</span></div>'
    note = "仅统计整轮已分配的交易，策略数据仅代表已覆盖部分。" if partial else ""
    return f"""<section class="panel comparison" id="comparison">
    <div class="heading"><h2>绩效对照</h2><div class="tools"><span>USD</span>
    <button hidden id="fold" aria-expanded="true">收起版本</button></div></div>
    <div class="line periods"><b>统计范围</b><b>近 30 日 <small>{account["recent_30_days"]["start_date"]} 起</small></b>
    <b>历史累计 <small>截至同一时点的导入记录</small></b></div>
    <div class="line labels"><span>策略 / 版本</span>{columns}{columns}</div>
    {"".join(rows)}
    <div class="foot">{note}账户与策略分别按清仓日计入样本，同一轮中个别策略可先平仓。费用随已平仓交易归集。胜率含持平单，无样本显示 —。赔率为平均盈利 ÷ 平均亏损绝对值，缺少任一方显示 —。</div></section>"""


def _link(fill):
    return f'<a class="chip" href="#fill-{fill["line"]}">{escape(fill["id"])} ↗</a>'


def _rounds(view):
    source_label = "脱敏成交" if view.get("redacted") else "原始成交"
    blocks = []
    options = []
    strategies = view["report"]["strategies"]
    for idx, group in enumerate(view["rounds"]):
        trade = group["account"]
        options.append(f'<option value="{idx}">{trade["symbol"]} · {trade["opened_at"][:10]} 开仓</option>')
        closed = trade["closed_at"]
        result = _profit(trade["realized_net_usd"]) if closed else f"持仓 {trade['remaining_quantity_exact']} 股"
        if not closed and trade["fifo"]:
            result += f' · 已实现 {_profit(trade["realized_net_usd"])} USD'
        bars = []
        if group["pending"]:
            bars.append('<p class="pending">该轮次待补证，暂缓计入策略统计。<a href="#supplement">查看缺口 ↗</a></p>')
        else:
            portions = group["portions"]
            scale = max((abs(Fraction(p["trade"]["realized_net_usd"])) for p in portions), default=0) or 1
            for p in portions:
                i, j = p["strategy"], p["version"]
                s = strategies[i]
                cycle = p["trade"]
                value = cycle["realized_net_usd"]
                width = float(abs(Fraction(value)) / scale)
                side = "negative" if Fraction(value) < 0 else "positive"
                label = f"{s['strategy_id']} · {_version_label(s['versions'][j]['version'])}"
                status = "" if cycle["closed_at"] else " · 持仓中"
                if status and cycle["fifo"]:
                    status += " · 已实现"
                bars.append(f"""<a class="bar" href="#s{i}v{j}"><span>{escape(label)}
                {status}</span>
                <span class="track {side}"><meter aria-label="相对盈亏幅度" value="{width}"></meter></span>
                {_profit(value) if cycle["closed_at"] or cycle["fifo"] else "—"}</a>""")
        links = " ".join(_link(f) for f in trade["fills"])
        blocks.append(
            f"""<article class="round"><div class="pair"><b>{trade["symbol"]} <small>{closed[:10] + " 平仓" if closed else "未平仓"}</small></b>
            <span>账户　{result}</span></div>{"".join(bars)}
            <div class="links">{source_label}　{links}</div></article>"""
        )
    return f"""<section class="panel" id="rounds"><div class="heading"><h2>单轮盈亏拆解</h2>
        <select hidden id="choose" aria-label="选择账户交易轮次">{"".join(options)}</select></div>
        {"".join(blocks) or '<p class="empty">暂无成交</p>'}</section>"""


def _review(view):
    record = view["record"]
    if not record:
        return '<section class="panel" id="review"><div class="heading"><h2>复核记录</h2></div><p class="empty">本次导出未关联分配案件。</p></section>'
    state = record["state"]
    status = "审批已过期" if record["approval_expired"] else _STATUS[state["status"]]
    clock = "操作顺序 · 不验证当前审批时效" if view.get("redacted") else "导出时状态 / UTC"
    if view.get("redacted") and state["status"] == "approved":
        status = "已复核 · 当前时效未验"
    events = []
    for number, event in enumerate(record["events"], 1):
        cmd = event["command"]
        result = event["result"]
        extra = (
            "".join(f"<p>{escape(_describe(i))}</p>" for i in result["check"]["issues"])
            if cmd["action"] in ("open", "submit")
            else ""
        )
        evidence = cmd["objects"].get("evidence")
        if evidence:
            extra += f"<code>清单 SHA256　{evidence}</code>"
            check = result["check"]
            coverage = check["coverage"]
            extra += f"<p>第 {result['revision']} 版 · 已归因 {coverage['attributed_rows']} / {coverage['included_rows']} 条</p>"
            if "performance_sha256" in check:
                extra += f"<code>绩效 SHA256　{check['performance_sha256']}</code>"
            extra += " ".join(
                _link(view["fills"][gap["execution_id"]]) for issue in check["issues"] for gap in issue["gaps"]
            )
        anchor = f"review-{number}"
        events.append(f"""<details id="{anchor}"><summary><b>{number} · {_ACTIONS[cmd["action"]]}</b> · {escape(cmd["actor"])}
        <time>{event["at"][:19].replace("T", " ")}</time></summary><p>{escape(cmd["note"])}</p>
        {extra}<code>事件 SHA256　{event["head"]}</code><a href="#{anchor}">定位第 {number} 步</a></details>""")
    return f"""<section class="panel" id="review"><div class="heading"><h2>复核记录</h2><span class="badge">{status}</span></div>
    <div class="timeline"><small>案件 {escape(record["case_id"])}　·　清单第 {state["revision"]} 版　·　{clock}</small>
    {"".join(events)}</div></section>"""


def _versions(view):
    books = []
    linked = _run_links(view)
    for i, s in enumerate(view["report"]["strategies"]):
        versions = []
        for j, v in enumerate(s["versions"]):
            rows = []
            for cycle in v["open"] + v["closed"]:
                closed = cycle["closed_at"]
                value = _profit(cycle["realized_net_usd"]) if closed else f"持仓 {cycle['remaining_quantity_exact']} 股"
                if not closed and cycle["fifo"]:
                    value += f"<small>部分卖出已实现 {_profit(cycle['realized_net_usd'])} USD，未计入平仓样本</small>"
                end = closed[:10] if closed else "未平仓"
                in_window = closed and closed[:10] >= v["recent_30_days"]["start_date"]
                window = "近 30 日 · 历史" if in_window else "仅历史" if closed else "样本外"
                traces = []
                for f in cycle["fills"]:
                    traces.append(
                        f"""<div>{_link(f)}　{"买入" if f["side"] == "buy" else "卖出"} {escape(f["quantity"])} 股
                        <small><a href="#allocation-{f["allocation_index"]}">清单 #{f["allocation_index"]} ↗</a>　分摊费用 {_number(Fraction(f["fee"]))} USD</small>
                        <small>运行 {linked.get(f["id"], escape(f["run_id"]))}　决定 {escape(f["decision_id"])}　订单 {escape(f["order_id"])}</small></div>"""
                    )
                review = (
                    '<a href="#review">关联复核 ↗</a>'
                    if any(f["id"] in view["affected"] for f in cycle["fills"])
                    else ""
                )
                rows.append(f"""<div class="cycle"><div><b>{cycle["symbol"]}</b>　{value}
                    <small>{cycle["opened_at"][:10]} → {end}　·　{window}</small>{review}</div>
                    <div>{"".join(traces)}</div></div>""")
            versions.append(
                f"""<details class="book" id="s{i}v{j}"><summary>版本 {escape(v["version"])}
                <small>{len(v["closed"])} 笔平仓 · {len(v["open"])} 笔持仓</small></summary>{"".join(rows)}</details>"""
            )
        books.append(
            f"""<div class="bookgroup" id="s{i}"><b><i class="mark color{i % 4}"></i>{escape(s["strategy_id"])}</b>
            <div>{"".join(versions)}</div></div>"""
        )
    return f"""<section class="panel" id="versions"><div class="heading"><h2>策略版本与交易</h2><a href="#comparison">返回对照 ↑</a></div>
        {"".join(books) or '<p class="empty">暂无可追溯的完整分配。</p>'}</section>"""


def _run_links(view):
    if not view["monitor"]:
        return {}
    return {
        fill_id: f'<a href="#run-{idx}">{escape(row["run_id"])} · 运行记录 ↗</a>'
        for idx, row in enumerate(view["monitor"]["rows"])
        for fill_id in row["verified_fills"]
    }


def _fills(view):
    source_label = "脱敏成交" if view.get("redacted") else "原始成交"
    rows = []
    linked = _run_links(view)
    comparisons = {}
    if view["deviation"]:
        for i, item in enumerate(view["deviation"]["items"]):
            for identity in item["ids"]:
                comparisons[identity, item["run_id"]] = f'<a class="chip" href="#execution-{i}">执行偏离 ↗</a>'
    addresses = {
        (s["strategy_id"], v["version"]): f"s{i}v{j}"
        for i, s in enumerate(view["report"]["strategies"])
        for j, v in enumerate(s["versions"])
    }
    pending = {identity for issue in view["report"]["withheld"] for identity in issue["execution_ids"]}
    for f in sorted(view["fills"].values(), key=lambda x: x["line"], reverse=True):
        links = []
        for link in f["links"]:
            key = (link["strategy_id"], link["version"])
            name = escape(f"{key[0]} · {_version_label(key[1])}")
            if f["id"] not in pending:
                name = f'<a href="#{addresses[key]}">{name}</a>'
            links.append(
                f"""<p id="allocation-{link["index"]}">清单 #{link["index"]}　{name}　{escape(link["quantity"])} 股
                运行 {linked.get(f["id"], escape(link["run_id"]))}　决定 {escape(link["decision_id"])}　订单 {escape(link["order_id"])} {comparisons.get((f["id"], link["run_id"]), "")}</p>"""
            )
        if f["id"] in view["affected"]:
            links.append('<a class="chip" href="#review">查看复核记录 ↗</a>')
            for number, event in enumerate(view["record"]["events"], 1):
                action = _ACTIONS[event["command"]["action"]]
                links.append(f'<a class="chip" href="#review-{number}">{number} · {action}</a>')
        if f["id"] in pending:
            links.append('<a class="chip" href="#supplement">整轮待补证 ↗</a>')
        rows.append(f"""<details class="fill" id="fill-{f["line"]}"><summary>
            <b>{escape(f["id"])} · {f["symbol"]}</b>　{"买入" if f["side"] == "buy" else "卖出"} {escape(f["quantity"])} 股 × {escape(f["price"])}
            <small>CSV 第 {f["line"]} 行　·　{escape(f["time"])}</small></summary>
            <code>{escape(f["raw"])}</code>{"".join(links)}</details>""")
    r = view["report"]
    return f"""<section class="panel" id="fills"><div class="heading"><h2>{source_label}</h2><a href="#comparison">返回对照 ↑</a></div>
    {"".join(rows)}<details class="fill"><summary>核对文件摘要</summary>
    <code>成交 SHA256　{r["account"]["source_sha256"]}</code><code>分配清单 SHA256　{r["manifest_sha256"]}</code></details></section>"""


def _instructions(view):
    record = view["record"]
    base = "python3.12 -BS -m maintenance.journal.exception_cases"
    if not record:
        a = view["report"]["account"]
        return f"""<p>由协调人用原成交和待补清单立案。将 DESK、KEY、FILLS 和 MANIFEST 替换为工作目录、角色密钥、原 CSV 和原清单路径。分派后由经办人提交新版。</p>
            <code>{base} open DESK allocation-01 --key KEY --kind allocation --source FILLS --source-sha256 {a["source_sha256"]} --evidence MANIFEST --as-of {escape(quote(a["as_of"]))} --time-zone {escape(quote(a["time_zone"]))} --request open-01 --note '成交缺分配'</code>"""
    state = record["state"]
    if state["status"] == "open":
        return "<p>请协调人先分派给交易运营，再由经办人提交新版。</p>"
    return f"""<p>由经办人 {escape(state["owner"])} 核对后在仓库根目录提交，再交复核人审批。将 DESK、KEY 和 FILE 替换为案件目录、经办人密钥路径和更正文件路径。提交后重新导出总览。</p>
        <code>{base} submit DESK {escape(record["case_id"])} --key KEY --head {state["head"]} --evidence FILE --request fix-{state["head"][:16]} --note '补交分配清单'</code>"""


def _supplement(view):
    if not view["gaps"]:
        return ""
    if view.get("redacted"):
        gaps = "".join(
            f"<p>{_link(view['fills'][key])}　缺 {gap['missing']} 股</p>" for key, gap in view["gaps"].items()
        )
        return f'<section class="panel" id="supplement"><div class="heading"><h2>归因待补证</h2></div><div class="foot">{gaps}请原记录保管人补证后重新导出。</div></section>'
    doc = view["editable"]
    forms = []
    for identity, gap in view["gaps"].items():
        f = view["fills"][identity]
        inputs = ""
        if doc:
            choices = []
            for run in doc["runs"]:
                label = f"{run['strategy_id']} · v{run['version']} / {run['run_id']}"
                choices.append(f'<option value="{escape(run["run_id"])}">{escape(label)}</option>')
            order = escape(f["links"][0]["order_id"]) if f["links"] else ""
            inputs = f"""<div class="fields"><label>运行<select name="run" required><option value="">按原记录选择</option>{"".join(choices)}</select></label>
            <label>决定编号<input name="decision" required maxlength="80"></label>
            <label>订单编号<input name="order" value="{order}" {"readonly" if order else ""} required maxlength="80"></label></div>"""
        forms.append(f"""<fieldset data-id="{escape(identity)}"><legend>{f["symbol"]} · {_link(f)}
        第 {f["line"]} 行　缺 {gap["missing"]} 股</legend>{inputs}</fieldset>""")
    editor = ""
    if doc:
        data = json.dumps(dict(manifest=doc, gaps=view["gaps"]), ensure_ascii=True).replace("<", r"\u003c")
        editor = f"""<script type="application/json" id="draft-data">{data}</script>
        <button type="submit" class="action" hidden>下载更正清单</button><output aria-live="polite"></output>"""
    guidance = (
        "请依据订单记录选择运行，填写决定与订单编号。每个缺口一次补给一个策略版本。拆分到多个版本时请直接编辑原清单副本。"
        if doc
        else "原件含截止时点以后的成交。请在原清单副本中补齐下列缺口，保留其他分配。"
    )
    return f"""<section class="panel" id="supplement"><div class="heading"><h2>补交分配证据</h2><a href="#comparison">返回对照 ↑</a></div>
        <form id="correction"><p>{guidance}</p>{"".join(forms)}{editor}<noscript>请按缺口更正原清单副本。</noscript>
        {_instructions(view)}</form></section>"""


def _hash(raw):
    return b64encode(sha256(raw.encode()).digest()).decode()


def _performance(view):
    r = view["report"]
    a = r["account"]
    c = r["coverage"]
    badge = f"""<span class="badge">已归因 {c["attributed_rows"]} / {c["included_rows"]} 条成交</span>"""
    alert = ""
    if view["gaps"]:
        badge = f"""<span class="badge caution">已归因 {c["attributed_rows"]} / {c["included_rows"]} 条成交</span>"""
        key = next(iter(view["gaps"]))
        first = view["fills"][key]
        alert = f"""<aside><div><b>归因证据缺口　{first["symbol"]} · {escape(key)} 缺 {view["gaps"][key]["missing"]} 股</b>
        <div>共 {len(view["gaps"])} 处缺口，{c["withheld_rows"]} 条成交暂缓归因。下表保留账户全量及已覆盖部分。</div></div>
        <a class="action" href="#supplement">补交分配 ↗</a></aside>"""
    elif not c["included_rows"]:
        badge = '<span class="badge caution">截止前无成交</span>'
    cutoff = f"""<div class="asof"><small>{"绩效截止时点" if view["monitor"] else "统一截止时点"}</small><b>{escape(a["as_of"])}　{escape(a["time_zone"])}</b></div>"""
    body = f"""{_comparison(r)}<div class="split">{_rounds(view)}{_review(view)}</div>
        {_supplement(view)}{_versions(view)}{_fills(view)}"""
    foot = f"已排除截止时间后的 {a['coverage']['excluded_later_rows']} 条成交。历史范围取决于导入原件。"
    if view.get("redacted"):
        alert = alert.replace("补交分配 ↗", "查看缺口 ↗")
        foot = "范围仅限脱敏包内成交。原始账户、订单完整性、人员身份与盘中时机未核验。"
    return badge, cutoff, alert, body, foot


def render(view):
    r = view["report"] or view["monitor"]
    mode = _MODES[r.get("mode", "paper")]
    nav = deviation = monitor = cutoff = alert = body = foot = ""
    badge = '<span class="badge">仅运行记录</span>'
    if view["monitor"] and not view.get("redacted"):
        nav = '<a href="#monitor">运行监控</a>'
        monitor = panel(view)
    if view["deviation"]:
        nav = '<a href="#deviation">执行偏离</a>' + nav
        deviation = deviation_panel(view)
    if view["report"]:
        badge, cutoff, alert, body, foot = _performance(view)
        label = "绩效对照" if monitor or deviation else "策略总览"
        nav += f'<a href="#comparison">{label}</a><a href="#fills">成交追溯</a><a href="#review">复核记录</a>'
    title = "策略总览"
    identity = f"账户 {escape(r['account_id'])}　/　组合 {escape(r['portfolio_id'])}"
    if view.get("redacted"):
        title = "脱敏复核"
        check = "已匹配指定摘要" if view.get("pinned") else "未核对外部摘要"
        identity = f"离线复算通过 · {check}。代号仅在包内有效，成交仅保留交易日和顺序，零点为占位时间。"
        if view.get("bundle_sha256"):
            foot += f"<br>ZIP SHA256　{view['bundle_sha256']}"
    css = (_FILES / "strategy_overview.css").read_text(encoding="utf-8")
    js = (_FILES / "strategy_overview.js").read_text(encoding="utf-8")
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{_hash(css)}'; script-src 'sha256-{_hash(js)}'; form-action 'none'; base-uri 'none'">
    <title>{title} · {escape(r["portfolio_id"])}</title><style>{css}</style></head>
    <body id="top"><header><div class="wrap"><a class="brand" href="#top"><i></i>Rix Journal</a>
    <nav>{nav}</nav>
    <span class="mode">{mode}</span></div></header>
    <main class="wrap"><div class="intro"><div><h1>{title}</h1>{badge}
    <p>{identity}</p></div>
    {cutoff}</div>
    {alert}{deviation}{monitor}{body}
    <footer>{foot}<a href="#top">回到顶部 ↑</a></footer>
    </main><script>{js}</script></body></html>""".encode()
