"""Owner-only index. No private navigation is added to a recipient receipt."""

from base64 import b64encode
from hashlib import sha256
from pathlib import Path

from .share_receipt import ACTIONS, REASONS, _fee


def _card(copy, brief):
    issued = copy["issued"]
    access = copy["access"]
    target = copy["folder"] + "/index.html"
    periods = []
    for key, title in (("recent_30_days", "近 30 日"), ("history", "导入历史")):
        w = copy["windows"][key]
        periods.append(
            f"<div><small>{title} · {w['count']} 个样本</small><b>{w['net_usd']} USD</b><small>费用 {w['fees_usd']} USD</small></div>"
        )
    rows = []
    for ref, r in copy["records"].items():
        rows.append(f"""<div class="record" id="read-{access}-{ref}">
        <b>{r["execution"]} · 分摊费用 {_fee(r["fee"])} USD</b>
        <div class="refs"><a href="{target}#{r["sample"]}">{r["sample"]}</a><a href="{target}#{ref}">{ref}</a>
        <a href="owner/index.html#trace-{issued}">私有原行</a>
        <a href="{brief}#f{r["line"]}">成交 L{r["line"]}</a>
        <a href="{brief}#allocation-{r["allocation"]}">分配 #{r["allocation"]}</a>
        <a href="{brief}#cycle-{r["cycle"]}">平仓复盘</a></div></div>""")
    return f"""<article id="grant-{issued}"><small>接收方 · {copy["recipient"]}</small>
    <h2>{copy["version"].replace("@", " · v")}</h2>
    <div class="refs"><a href="owner/index.html#event-{issued}">授权 #{issued}</a>
    <a href="owner/index.html#event-{access}">读取 #{access}</a><a href="{target}">脱敏副本</a></div>
    <div class="periods">{"".join(periods)}</div>{"".join(rows)}</article>"""


def render(matrix, brief):
    css = (
        Path(__file__).with_name("portfolio_receipt.css").read_text(encoding="utf-8")
        + """
    main{overflow-wrap:anywhere}.cards{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;align-items:start}
    .cards h2{margin:3px 0 10px}.periods{display:flex;gap:14px;margin:16px 0;flex-wrap:wrap}
    .periods b{font-size:18px;color:#125d55}.record,.event{padding:12px 0;border-top:1px solid #dce5eb}
    .record:target,.event:target{outline:2px solid #15836e;background:#effcf7}.refs{margin-top:6px}
    .event{display:flex;justify-content:space-between;gap:6px;flex-wrap:wrap;margin:0 16px}
    @media(max-width:980px){.cards{grid-template-columns:100%}header div{letter-spacing:0}}
    """
    )
    style = b64encode(sha256(css.encode()).digest()).decode()
    copies = matrix["copies"]
    events = []
    for e in matrix["events"]:
        seq = e["seq"]
        state = e["decision"]
        links = ""
        if "issued" in e:
            links += f'<a href="#grant-{e["issued"]}">授权 #{e["issued"]}</a>'
        if "revoked_by" in e:
            links += f'<a href="#audit-{e["revoked_by"]}">撤销 #{e["revoked_by"]}</a>'
        events.append(f"""<div class="event" id="audit-{seq}">
        <div><a href="owner/index.html#event-{seq}">#{seq} · {ACTIONS[e["action"]]} · {e["actor"]}</a>
        <small>{e["at"]}</small></div><div class="refs">{links}</div>
        <div class="{"pass" if state == "allowed" else "breach"}"><strong>{REASONS[state]}</strong></div></div>""")
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{style}'; base-uri 'none'; form-action 'none'">
    <title>策略共享复核 · Rix Journal</title><style>{css}</style><main id="top">
    <header><div>RIX JOURNAL　/　模拟共享　·　仅所有者</div><h1>策略版本与授权复核</h1>
    整个目录含私有证据，请勿分发。到期和撤销会阻止再次读取，已导出的副本仍可查看。</header>
    <nav><a href="#events">访问记录</a><a href="owner/index.html">所有者审计</a>
    <a href="{brief}#books">交易员简报</a><a href="market/index.html">多资产研究</a><a href="index.json">核对 JSON</a></nav>
    <h2>授权版本 · 已平仓净收益</h2>
    <p>共享截止 {copies[0]["as_of"]} UTC，近 30 日从 {copies[0]["start"]} 起。
    简报截止 {matrix["brief_as_of"]}，从 {matrix["brief_start"]} 起。两组窗口起止相差一天，本例入选样本与费用逐笔一致。</p>
    <div class="cards">{"".join(_card(c, brief) for c in copies)}</div>
    <h2 id="events">访问记录 · {len(events)} 条</h2><section>{"".join(events)}</section>
    <footer>模拟账户与本机授权　<a href="#top">回到顶部 ↑</a></footer></main></html>""".encode()
