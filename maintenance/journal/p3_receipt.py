"""Offline receipts for the integrated synthetic replay."""

from html import escape

STATUS = dict(
    ready="通过",
    source_denied="源权限被拒绝",
    input_gap="输入缺失",
    ledger_gap="成交、映射或结算待核",
    fee_gap="结单缺失或不一致",
    research_gap="行情或研究证据不足",
    fx_gap="缺少有效汇率",
    version_gap="版本归因缺口",
    batch_changed="批次已变更",
)


def amounts(values):
    return " · ".join(f"{value} {key}" for key, value in sorted(values.items()))


def recipient(data):
    s = data["snapshot"]
    cards = []
    for key, part in s["samples"].items():
        entries = "".join(
            f'<div class="item" id="{f["ref"]}">{f["ref"]}　·　费用 {f["fee"]} {f["asset"]}</div>'
            for f in part["fills"]
        )
        cards.append(f"""<article id="{key}"><b>{key}　·　{"已平仓" if part["closed"] else "期末持仓"}</b>
        <p>净收益 {part["net"]} {part["currency"]}</p>{entries}</article>""")
    return f"""<header><div>RIX JOURNAL　/　模拟接收方副本</div><h1>Blend · v{s["version"]}</h1>
    截止 {s["as_of"]}　·　授权 #{data["issued"]}　·　读取 #{data["access"]}</header>
    <h2>本版本净收益</h2><article><strong>{s["net_usd"]} USD</strong>
    <p>原币净收益　{amounts(s["native"])}<br>原币费用　{amounts(s["fees"])}</p>
    <b>{s["fill_count"]} 笔成交　·　{len(cards)} 个持仓组　·　{s["closed_count"]} 组已平仓</b>
    <small>按平台、资产身份与计价币分组。含未实现盈亏，持仓组数不能用作已平仓交易胜率的分母。</small></article>
    <h2>按组核对费用</h2><div class="grid">{"".join(cards)}</div>
    <h2>本次读取</h2><article>{data["accessed_at"]}<p>有效期 {data["starts"]} 至 {data["expires"]}，到期秒失效。</p>
    只限本版本。向所有者提供授权、读取和证据编号可复核。撤销无法回收已导出的副本。</article>"""


def trace_card(seq, trace, grant):
    records = []
    for ref, proof in trace["evidence"].items():
        row = proof["row"]
        link = proof["assignment"]
        source = [*row["refs"], *row["asset"]["refs"], *row["settlement"]["refs"]]
        texts = [f"{r['resource']} L{r['line']}　{escape(r['raw'])}" for r in source]
        texts.extend(
            [
                f"结单 L{link['fee_line']}　{escape(proof['statement']['raw'])}",
                f"归因 L{link['line']}　{escape(link['raw'])}",
            ]
        )
        ids = row["context"]["events"] + row["context"]["quote"]["refs"]
        if proof["mark"]:
            ids += proof["mark"]["refs"]
        anchors = "".join(f'<a href="#source-{seq}-{i}">{i}</a>' for i in ids)
        records.append(
            f"""<div id="proof-{seq}-{ref}" class="item"><b>{proof["sample"]} / {ref}　·　{row["id"]}</b>
        <div class="refs">{anchors}</div><pre>{"<br>".join(texts)}</pre></div>"""
        )
    sources = "".join(
        f'<div class="item" id="source-{seq}-{k}"><b>{k} · {e["kind"]} L{e["ref"]["line"]}</b><pre>{escape(e["ref"]["raw"])}</pre></div>'
        for k, e in trace["research"].items()
    )
    return f"""<article id="trace-{seq}"><b>Blend v{grant["request"]["version"]}</b>　<a href="#event-{seq}">授权 #{seq}</a>
    <small>批次 SHA256　{trace["batch_sha256"]}</small>{"".join(records)}
    <h2>行情、事件与汇率</h2><small>原行时间依次为发生、公开、取得。</small>{sources}</article>"""


def overview(batch, market, audit, *, routes=None):
    links = {}
    for seq, trace in audit["traces"].items():
        for ref, proof in trace["evidence"].items():
            links[proof["row"]["id"]] = (seq, ref)
    lines = []
    for f in market["fills"]:
        i = f["id"]
        v = f["venue"]
        t = f["trade"]
        seq, ref = links[i]
        mapping = batch["assignments"][i]
        line = mapping["fee_line"]
        extra = ""
        anchor = ""
        if routes is not None:
            route = routes[i]
            anchor = f' id="trade-{i}"'
            extra = "".join(f'<a href="{path}">{label}</a>' for label, path in route["links"].items())
        lines.append(
            f"""<div class="path"{anchor}><b>{i}</b><span>{t["fee"]} {t["fee_asset"]}</span>
        <div class="refs"><a href="index/scope.html#{i}">成交与结算</a>
        <a href="index/{v}/index.html#{v}-ledger-{line}">结单 L{line}</a>
        <a href="index/market.html#fill-{i}">当时事件</a>
        <a href="index/audit/index.html#proof-{seq}-{ref}">v{mapping["version"]} · {ref} 原行</a>{extra}</div></div>"""
        )
    return f"""<section class="summary">
    <div><small>通过结单核对</small><b>{len(lines)} 笔</b></div>
    <div><small>研究证据</small><b>{len(market["evidence"])} 条</b></div>
    <div><small>持仓组</small><b>{len(market["positions"])} 组</b></div>
    <div><small>折算净收益 · USD</small><b>{market["combined"]["net"]}</b></div></section>
    <article class="intro"><b>原币净收益　{amounts({k: m["net"] for k, m in market["native"].items()})}</b>
    <p>费用　{amounts(market["visible_fees"])}　·　含未实现盈亏</p>
    <small>Harbor 有两组未平仓股票，保留期末估值，继续阻断全平仓 CSV 导出。</small>
    <div class="refs"><a href="index/market.html#source-F1">汇率证据</a>
    <a href="index/version1/index.html">Blend v1 副本</a><a href="index/version2/index.html">Blend v2 副本</a>
    <a href="index/audit/index.html">所有者审计</a></div></article>
    <h2>逐笔追溯</h2><section>{"".join(lines)}</section>"""


def render(cases, summary, *, integrated=False):
    from base64 import b64encode
    from hashlib import sha256
    from pathlib import Path

    names = dict(
        index="完整批次",
        restricted="只授权一家平台",
        missing="Orbit 缺一条结单",
        mismatch="North 两笔费用差异抵消",
        late="Harbor 结单迟到一秒",
        quote="期末报价不可用",
        fx="缺 EUR/USD",
        allocation="Orbit T5 缺版本",
        settlement="North T2 结算待证",
    )
    cards = []
    for k, row in cases.items():
        refs = [f'<a href="{k}/audit/index.html">访问审计</a>']
        if "counts" in row:
            refs.append(f'<a href="{k}/scope.html">只读核对</a>')
        for venue, c in row["fee_checks"].items():
            if not c["verified"] or k == "index":
                refs.append(f'<a href="{k}/{venue}/index.html">{venue} 结单</a>')
        if row["research"]:
            refs.append(f'<a href="{k}/market.html">估值</a>')
        anchor = f' id="case-{k}"' if integrated else ""
        cards.append(f"""<article class="{"pass" if k == "index" else "breach"}"{anchor}><b>{names[k]}</b>
        <p><strong>{"可签发" if k == "index" else "阻断签发"}</strong>　{STATUS[row["status"]]}</p>
        <div class="refs">{"".join(refs)}</div></article>""")
    css = (
        Path(__file__).with_name("portfolio_receipt.css").read_text(encoding="utf-8")
        + """
    main{overflow-wrap:anywhere}.path{display:grid;grid-template-columns:1fr 1fr 3fr;padding:12px 18px;gap:6px}
    .path+.path{border-top:1px solid #dce5eb}.intro{margin:12px 0}.refs{gap:8px}
    @media(max-width:850px){.path{grid-template-columns:1fr 1fr}.path .refs{grid-column:1/-1}header div{letter-spacing:0}}
    """
    )
    nav = ""
    if integrated:
        nav = """<a href="trace.json">逐笔索引</a><a href="baseline/market/index.html">多资产研究</a>
        <a href="baseline/index.html">Alpha 与 Beta 共享复核</a>"""
        css += ".path:target{outline:2px solid #15836e;background:#effcf7}.path{grid-template-columns:1fr 1fr 4fr}@media(max-width:850px){.path{grid-template-columns:1fr 1fr}}"
    style = b64encode(sha256(css.encode()).digest()).decode()
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{style}'; base-uri 'none'; form-action 'none'">
    <title>P3 组合验收 · Rix Journal</title><style>{css}</style><main id="top">
    <header><div>RIX JOURNAL　/　P3　·　所有者模拟验收</div><h1>从平台成交到策略共享</h1>
    截止 2026-02-01 00:00:00 UTC　·　仅限本机核对，含私有原行</header>
    <nav><a href="#cases">异常与缺证</a><a href="#access">访问与撤销</a><a href="index.json">批次索引</a>{nav}</nav>
    {summary}
    <h2 id="access">越权与撤销</h2>
    <article>两份副本均在撤销前生成。首次授权后复核接收方、策略版本与源权限。已保存的静态副本仍可打开。
    <p>以下请求均已拒绝，可查看对应的审计记录。</p>
    <div class="refs"><a href="index/audit/index.html#event-5">跨接收方</a>
    <a href="index/audit/index.html#event-6">跨版本</a><a href="index/audit/index.html#event-7">越权审计</a>
    <a href="index/audit/index.html#event-9">共享撤销后重读</a><a href="index/audit/index.html#event-10">源权限撤销后重读</a></div></article>
    <h2 id="cases">批次验收 · 九个场景</h2><div class="grid">{"".join(cards)}</div>
    <footer>模拟结单与版本归因仅用于回放。原币结果在汇率缺证时保留，暂停整批签发。　<a href="#top">回到顶部 ↑</a></footer></main></html>""".encode()
