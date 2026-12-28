"""Static drill-down from native returns to marks, trade context and source lines."""

from base64 import b64encode
from hashlib import sha256
from html import escape
from pathlib import Path

from .macro_receipt import panel, source, missing
from .scope_receipt import RES, STATUS

KIND = dict(macro="宏观", market="市场", announcement="公告", quote="行情", fx="汇率")
CLASS = dict(equity="股票", spot="数字资产")
WHY = dict(
    missing="缺少可用证据",
    stale="已超过 24 小时",
    ambiguous="同一时点有多条记录",
    invalid="数值无效",
    identity_gap="成交时身份待核",
    opening_gap="期初持仓待核",
    valuation_gap="期末估值不完整",
    ledger_gap="成交、映射或结算待核",
)


def _amount(value, currency):
    return f"{value} {currency}" if value is not None else "待补证"


def _fees(values):
    return " · ".join(_amount(v, k) for k, v in values.items()) or "无可见费用"


def _price(price):
    if price is None:
        return "无需估值"
    label = price["value"] if price["state"] == "ok" else WHY[price["state"]]
    return label + "".join(f' <a href="#source-{i}">{i}</a>' for i in price["refs"])


def _links(part):
    return '<div class="refs">' + "".join(f'<a href="#fill-{i}">{i}</a>' for i in part["fills"]) + "</div>"


def _combined(data):
    result = data["combined"]
    rate = result["fx"]
    if result["state"] == "ok":
        text = f"<strong>{result['net']} USD</strong>"
    else:
        reason = "请补齐 EUR/USD 汇率" if rate else WHY[result["state"]]
        text = f'<span class="unknown"><strong>已阻断</strong></span>　{reason}'
    if rate:
        text += f"　·　EUR/USD　{_price(rate)}"
    return text


def _market(item):
    currency = item["currency"]
    return f"""<article><small>{CLASS[item["asset_class"]]} / {currency}　·　{len(item["fills"])} 笔</small>
    <b class="value">{_amount(item["net"], currency)}</b>
    <p>毛收益 {_amount(item["gross"], currency)}<br>费用 {_fees(item["fees"])}</p>{_links(item)}</article>"""


def _position(p, tag):
    mark = _price(p["mark"]) if p["state"] != "opening_gap" else WHY[p["state"]]
    return f"""<div class="position"{tag}><div><b>{p["venue"]}</b><small>{p["key"]}</small></div>
    <div>余量 {p["units"]}<small>扣费前现金流 {p["cash_before_fees"]}</small></div>
    <div>期末价 {mark}<small>费用 {_fees(p["fees"])}</small></div>
    <div><b>{_amount(p["net"], p["currency"])}</b>{_links(p)}</div></div>"""


def _fill(f, sources, originals, checked, owner):
    t = f["trade"]
    a = f["asset"]
    settlement = f["settlement"]
    links = []
    for ref in f["refs"] + a["refs"] + settlement["refs"]:
        tag = f"{f['venue']}-{ref['resource']}-{ref['line']}"
        label = f"{RES[ref['resource']]} L{ref['line']}"
        if ref["end"] != ref["line"]:
            label += f"–{ref['end']}"
        originals[tag] = f'<article id="{tag}"><b>{f["venue"]} · {label}</b><pre>{escape(ref["raw"])}</pre></article>'
        links.append(f'<a href="#{tag}">{label}</a>')
    if checked is not None:
        ident = f["id"]
        links.append(f'<a href="scope/identity.html#{ident}">身份与结算</a>')
        if ident in checked:
            links.append(f'<a href="scope/index.html#{ident}">费用与独立结单</a>')
        else:
            links.append("<small>费用仅据成交行，无独立结单</small>")
    if owner:
        links.append(f'<a href="baseline/index.html#trade-{f["id"]}">核对原组合、结单与版本</a>')
    ctx = f["context"]
    notes = "".join(
        f'<div><a href="#source-{i}">{KIND[sources[i]["kind"]]} {i}</a>　{escape(sources[i]["detail"])}</div>'
        for i in ctx["events"]
    )
    notes += missing(ctx.get("macro_gaps", {}))
    side = "买入" if t["side"] == "buy" else "卖出"
    identity = a["key"] if a["state"] == "mapped" else STATUS[a["state"]]
    return f"""<article class="trade" id="fill-{f["id"]}">
    <b>{f["id"]}　{t["symbol"]}　{side} {t["quantity"]} × {t["price"]} {t["currency"]}</b>
    <small>成交 {f["executed_at"]}　·　取得 {f["obtained_at"]}</small>
    <p>{identity}　·　{STATUS[settlement["state"]]}<br>费用 {t["fee"]} {t["fee_asset"]}　·　当时行情 {_price(ctx["quote"])}</p>
    {notes or "无可关联事件"}<div class="refs">{"".join(links)}</div></article>"""


def _source(e, uses):
    if e["kind"] == "macro":
        return source(e, "source-", uses)
    ref = e["ref"]
    return f"""<article id="source-{e["event_id"]}">
    <b>{KIND[e["kind"]]} {e["event_id"]}　{escape(e["target"])} · L{ref["line"]}–{ref["end"]}</b>
    <p>{escape(e["detail"])}</p>
    <small>发生 {e["occurred_at"]}<br>公开 {e["published_at"]}<br>取得 {e["obtained_at"]}</small>
    <pre>{escape(ref["raw"])}</pre>{uses}</article>"""


def render(data, key="result", cases=None, *, checked=None, owner=False, archive=None):
    css = Path(__file__).with_name("portfolio_receipt.css").read_text(encoding="utf-8") + """
    main{overflow-wrap:anywhere}.cards{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}
    .value{display:block;font-size:24px;margin-top:4px;color:#125d55}
    .position{display:grid;grid-template-columns:1fr 1fr 1.2fr 1.3fr;gap:8px;padding:14px 18px}
    .position+.position{border-top:1px solid #dce5eb}pre{white-space:pre-wrap;color:#40576b;font-size:13px}
    .refs{margin-top:9px}.result{margin-top:12px}h2 a{font-size:14px;font-weight:400}
    @media(max-width:850px){.cards{grid-template-columns:100%}.position{grid-template-columns:1fr 1fr}header div{letter-spacing:0}}
    @media(max-width:500px){.position{grid-template-columns:100%}}
    """
    if checked is not None:
        css += ".position:target,.result:target{outline:2px solid #15836e;background:#effcf7}"
    style = b64encode(sha256(css.encode()).digest()).decode()
    tabs = "".join(
        f'<a href="{k}.html" aria-current="{str(k == key).lower()}">{v}</a>' for k, v in (cases or {}).items()
    )
    uses = {i: [] for i in data["evidence"]}
    positions = []
    total_tag = ""
    if checked is not None:
        tabs += '<a href="scope/index.html">只读授权与组合</a>'
        total_tag = ' id="conversion"'
    if checked is not None or owner:
        for f in data["fills"]:
            for i in f["context"]["events"] + f["context"]["quote"]["refs"]:
                uses[i].append(f'<a href="#fill-{f["id"]}">成交 {f["id"]}</a>')
    if checked is not None:
        for i in (data["combined"]["fx"] or {}).get("refs", []):
            uses[i].append('<a href="#conversion">折算净收益</a>')
    for n, position in enumerate(data["positions"], 1):
        tag = ""
        if checked is not None:
            tag = f' id="position-{n}"'
            for i in (position["mark"] or {}).get("refs", []):
                uses[i].append(f'<a href="#position-{n}">估值 {position["venue"]} · {position["key"]}</a>')
        positions.append(_position(position, tag))
    originals = {}
    fills = "".join(_fill(f, data["evidence"], originals, checked, owner) for f in data["fills"])
    sources = "".join(
        _source(
            e,
            (
                ('<div class="refs">' + "".join(uses[e["event_id"]]) + "</div>")
                if uses[e["event_id"]] or checked is not None
                else ""
            ),
        )
        for e in sorted(data["evidence"].values(), key=lambda e: e["ref"].get("line", 0))
    )
    totals = "　·　".join(_amount(s["net"], k) for k, s in data["native"].items())
    c = data["counts"]
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{style}'; base-uri 'none'; form-action 'none'">
    <title>跨市场研究 · Rix Journal</title><style>{css}</style><main id="top">
    <header><div>RIX JOURNAL　/　模拟研究　·　{data["scope"]["month"]}</div><h1>股票与数字资产对照</h1>
    截止 {data["scope"]["as_of"]}　·　UTC　·　{c["visible"]} 笔可见　/　{c["settled"]} 笔已结算　/　{c["withheld"]} 笔未展示</header>
    <nav>{tabs}</nav><h2>各市场净收益</h2>
    <div class="cards">{"".join(_market(m) for m in data["markets"]) or "账本待核，暂停估值。"}</div>
    <article class="result"{total_tag}><b>原币净收益　{totals or "待补证"}</b><p>可见费用　{_fees(data["visible_fees"])}</p>
    折算净收益　{_combined(data)}
    <div class="refs"><a href="#trades">逐笔关联</a><a href="#research">研究证据</a><a href="#raw">平台原行</a><a href="{key}.json">完整 JSON</a></div></article>
    {panel(data, archive=archive)}<h2>期末估值与净收益</h2>
    <p>模拟期初空仓。扣费前现金流加期末余量市值，再扣计价币费用。余量已扣基础资产费用，负费用为返佣。仅使用 24 小时内的可用价格与汇率。</p>
    <section>{"".join(positions)}</section>
    <h2 id="trades">成交当时可见的事件与行情　<a href="#top">返回概览 ↑</a></h2>
    <p>发生、公开、取得均不晚于成交。{"宏观为跨市场背景。" if "macro" in data else ""}只列同一市场的事件、同一资产的公告及同一计价币的最新行情。关联不代表因果。</p>
    <div class="grid">{fills}</div>
    <h2 id="research">研究证据 · 模拟来源{'与宏观凭据' if 'macro' in data else ''}　<a href="#top">返回概览 ↑</a></h2><div class="grid">{sources}</div>
    <h2 id="raw">平台原始记录　<a href="#top">返回概览 ↑</a></h2><div class="grid">{"".join(originals.values())}</div>
    <footer>仅用于本机模拟复核。　<a href="#top">返回概览 ↑</a></footer></main></html>""".encode()
