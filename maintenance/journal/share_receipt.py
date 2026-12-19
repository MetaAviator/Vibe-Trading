"""Separate static receipts for the recipient and the local audit owner."""

from base64 import b64encode
from fractions import Fraction
from hashlib import sha256
from html import escape
from pathlib import Path

from . import p3_receipt
from .venue_adapters import exact

ACTIONS = dict(grant="授权", read="读取", audit="查阅审计", revoke="撤销", unknown="未知操作")
REASONS = dict(
    **p3_receipt.STATUS,
    allowed="通过",
    invalid_key="无效凭据",
    bad_request="请求无效",
    owner_only="仅所有者",
    id_used="授权编号已使用",
    unknown_recipient="接收方不存在",
    invalid_interval="授权期限无效",
    unavailable_version="版本或归因不可用",
    unknown_grant="授权不存在",
    wrong_recipient="接收方不符",
    outside_version="策略或版本不符",
    revoked="已撤销",
    not_started="尚未生效",
    expired="已到期",
    evidence_gap="证据缺失或变更",
)
OUTCOME = dict(win="盈利", loss="亏损", flat="持平")


def _fee(value):
    amount = Fraction(value)
    denominator = amount.denominator
    for prime in (2, 5):
        while denominator % prime == 0:
            denominator //= prime
    return exact(amount) if denominator == 1 else value


def _window(label, m):
    refs = "".join(f'<a href="#{i}">{i}</a>' for i in m["samples"])
    rate = m["win_rate_pct"] + "%" if m["win_rate_pct"] is not None else "—"
    return f"""<article><b>{label}</b><div class="metrics">
    <div><small>净收益 · USD</small><b>{m["net_usd"]}</b></div>
    <div><small>胜率</small><b>{rate}</b></div>
    <div><small>赔率</small><b>{m["payoff_ratio"] or "—"}</b></div>
    <div><small>费用 · USD</small><b>{m["fees_usd"]}</b></div></div>
    <p>{m["count"]} 个样本　·　{m["wins"]} 赢 / {m["losses"]} 亏 / {m["flat"]} 平</p>
    <div class="refs">{refs or "本期无已平仓样本"}</div></article>"""


def _sample(label, sample):
    fills = "".join(
        f'<div class="item" id="{f["ref"]}"><b>{f["ref"]}</b>　{"买入" if f["side"]=="buy" else "卖出"}　·　分摊费用 {_fee(f["fee_exact"])} USD</div>'
        for f in sample["fills"]
    )
    return f"""<article id="{label}"><b>{label}　{OUTCOME[sample["outcome"]]}</b>
    <p>净收益 {sample["net_usd"]} USD　·　费用 {_fee(sample["fees_exact"])} USD</p>{fills}</article>"""


def _recipient(data):
    s = data["snapshot"]
    return f"""<header><div>RIX JOURNAL　/　接收方副本　·　模拟数据</div>
    <h1>{escape(s["strategy"])} · v{escape(s["version"])}</h1>
    绩效截止 {s["as_of"]} UTC　·　授权 #{data["issued"]}　·　读取 #{data["access"]}</header>
    <h2>已平仓绩效</h2><div class="grid">
    {_window("近 30 日 · 自 "+s["start_date"],s["windows"]["recent_30_days"])}
    {_window("导入历史累计",s["windows"]["history"])}</div>
    <p>以平仓日归组，净收益已扣分摊费用。赔率为平均盈利与平均亏损绝对值之比。无样本或缺少对应盈亏时以横线表示未定义的指标。</p>
    <h2>脱敏样本与分摊证据</h2><div class="grid">
    {"".join(_sample(k,v) for k,v in s["samples"].items())}</div>
    <h2>授权记录</h2><article>读取时间　{data["accessed_at"]}
    <p>有效期　{data["starts"]} 至 {data["expires"]}，到期秒失效。</p>
    <small>仅限本版本。核对时向所有者提供读取编号、样本编号和证据编号。到期或撤销会阻断再次读取，已保存的副本仍可查看。</small></article>"""


def _event(e, links):
    req = e["request"] or {}
    title = (
        " · ".join([req.get("grant_id", ""), req["strategy"] + " v" + req["version"]])
        if "strategy" in req
        else req.get("grant_id", "")
    )
    passed = e["decision"] == "allowed"
    seq = e["seq"]
    refs = []
    if "trace_sha256" in e:
        refs.append(f'<a href="#trace-{seq}">私有原行</a>')
        title += f' → {req["recipient"]}'
    if "issued" in e:
        refs.append(f'<a href="#event-{e["issued"]}">授权 #{e["issued"]}</a>')
    if "revoked_by" in e:
        refs.append(f'<a href="#event-{e["revoked_by"]}">撤销 #{e["revoked_by"]}</a>')
    if seq in links:
        refs.append(f'<a href="../{links[seq]}/index.html">脱敏副本</a>')
    note = f'<small>有效期　{req["starts"]} 至 {req["expires"]}</small>' if "starts" in req else ""
    proof = f'<small>接收方 JSON　{e["result_sha256"]}</small>' if "result_sha256" in e else ""
    return f"""<article class="entry" id="event-{seq}"><div class="row">
    <div><b>#{seq}　{ACTIONS[e["action"]]} · {escape(e["actor"])}</b><small>{e["at"]}</small></div>
    <div>{escape(title)}<div class="refs">{"".join(refs)}</div></div>
    <div class="{'pass' if passed else 'breach'}"><strong>{'' if passed else '拒绝 · '}{REASONS[e["decision"]]}</strong></div>
    </div>{note}{proof}</article>"""


def _trace(seq, trace, grant):
    if trace is None:
        return f'<article id="trace-{seq}" class="breach"><strong>授权 #{seq} · 证据缺失或变更</strong></article>'
    if trace.get("kind") == "market":
        return p3_receipt.trace_card(seq, trace, grant)
    q = grant["request"]
    records = []
    for key, row in trace["evidence"].items():
        fill = row["fill"]
        records.append(
            f"""<div class="item"><b>{row["sample"]} / {key}　·　成交 L{fill["line"]}　·　分配 #{fill["allocation_index"]}</b>
        <small>运行 {escape(fill["run_id"])}　·　决定 {escape(fill["decision_id"])}　·　订单 {escape(fill["order_id"])}　·　分摊 {_fee(fill["fee"])} USD</small>
        <pre>{escape(row["raw"])}</pre></div>"""
        )
    return f"""<article id="trace-{seq}"><b>{escape(q["strategy"])} v{escape(q["version"])}</b>
    <a href="#event-{seq}">授权 #{seq}</a>{"".join(records)}
    <small>成交 SHA256　{trace["source_sha256"]}<br>分配 SHA256　{trace["allocations_sha256"]}</small></article>"""


def _owner(data, links):
    events = data["events"]
    allowed = [e for e in events if e["decision"] == "allowed"]
    reads = sum(e["action"] == "read" for e in allowed)
    revoked = sum(e["action"] == "revoke" for e in allowed)
    return f"""<header><div>RIX JOURNAL　/　仅所有者　·　模拟数据</div><h1>策略共享与访问审计</h1>
    截至 {events[-1]["at"]}　·　UTC　·　含私有原行，请勿分发</header>
    <h2>访问概览</h2><section class="summary">
    <div><small>已签发授权</small><b>{len(data["traces"])}</b></div>
    <div><small>成功读取</small><b>{reads}</b></div>
    <div><small>拒绝请求</small><b>{len(events)-len(allowed)}</b></div>
    <div><small>主动撤销</small><b>{revoked}</b></div></section>
    <p>授权限单个接收方和策略版本。撤销及到期阻断后续读取，已导出的副本仍可查看。</p>
    <h2>请求记录 · {len(events)} 条</h2>
    {"".join(_event(e,links) for e in events)}
    <h2>私有证据 · 仅供所有者核对</h2>
    <p>按授权编号对应脱敏样本和成交。原行可能同时包含其他策略的成交量及费用，分摊值只属于所列版本。</p>
    <div class="grid">{"".join(_trace(k,v,events[int(k)-1]) for k,v in data["traces"].items())}</div>
    <p>审计链末端 SHA256　{data["head"]}</p>"""


def render(data, name="index", *, links=None):
    css = Path(__file__).with_name("portfolio_receipt.css").read_text(encoding="utf-8") + """
    main{overflow-wrap:anywhere}.metrics,.row{display:grid;gap:12px;align-items:center}
    .metrics{grid-template-columns:repeat(4,1fr);margin:16px 0}.metrics b{font-size:21px;color:#175e56}
    .row{grid-template-columns:1fr 1.6fr .9fr}.entry{margin:7px 0;padding:14px 18px}
    .entry>small{margin:8px 0 0}.item{border-top:1px solid #e1e6e9;padding:10px 0}
    .refs:not(:empty){margin-top:5px}pre{white-space:pre-wrap;font-size:13px}
    @media(max-width:850px){.row{grid-template-columns:1fr 1fr}.row>div:last-child{grid-column:1/-1}header div{letter-spacing:0}}
    @media(max-width:540px){.row{grid-template-columns:100%}.metrics{grid-template-columns:1fr 1fr}}
    """
    style = b64encode(sha256(css.encode()).digest()).decode()
    if data["schema"] == "journal.share.v1":
        body = p3_receipt.recipient(data) if data["snapshot"].get("kind") == "market" else _recipient(data)
    elif data["schema"] == "journal.share-audit.v1":
        body = _owner(data, links or {})
    else:
        raise ValueError("unknown report")
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{style}'; base-uri 'none'; form-action 'none'">
    <title>策略共享 · Rix Journal</title><style>{css}</style><main id="top">
    {body}<footer><a href="{name}.json">本页 JSON</a>　<a href="#top">回到顶部 ↑</a></footer></main></html>""".encode()
