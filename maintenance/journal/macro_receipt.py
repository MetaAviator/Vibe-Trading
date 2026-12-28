"""Local evidence cards shared by point-in-time reports."""

from html import escape

GAP = dict(
    no_release="没有可见的原稿凭据",
    unknown_time="发生或公开时间未知",
    conflict="同一发布有冲突",
    no_point="缺当版观测",
    mismatch="观测与原稿不一致",
)
MODE = dict(synthetic="合成演练", recorded="本机留存")
STATUS = {200: "留存响应", 429: "限流", 403: "访问被拒", "offline": "断网重放"}


def missing(gaps):
    if not gaps:
        return ""
    return "<p>宏观缺口　" + "　·　".join(f"{m} {GAP[why]}" for m, why in gaps.items()) + "</p>"


def source(event, prefix, uses=""):
    ref = event["ref"]
    r = ref["release"]
    p = ref["point"]
    return f"""<article id="{prefix}{event["event_id"]}">
    <b>{escape(event["detail"])} · {MODE[ref["mode"]]}</b>
    <p>发生 {event["occurred_at"]}<br>公开 {event["published_at"]}<br>双侧取得 {event["obtained_at"]}</p>
    <small>BLS · LNS14000000　原稿凭据 /releases/{r["index"]} · {r["locator"]}<br>
    {escape(r["source"])}　{r["value"]}%　取得 {r["obtained_at"]}<br>凭据 SHA256　{r["sha256"]}</small>
    <p>World Monitor · FRED UNRATE<br>{escape(ref["query"])}<br>
    /attempts/{ref["attempt"]}/body → {p["pointer"]}<br>{p["date"]}　{p["value"]}%　取得 {ref["at"]}</p>
    <small>响应 SHA256　{ref["sha256"]}</small><a href="#macro">回到宏观概览 ↑</a>{uses}</article>"""


def panel(data, *, archive=None):
    if "macro" not in data:
        return ""
    v = data["macro"]
    months = v["months"]
    links = "".join(f'<a href="#macro-{k}">{e["detail"]}</a>' for k, e in v["events"].items())
    if archive:
        links += f'<a href="{escape(archive)}.json">模拟采集原件</a><a href="{escape(archive)}.sha256">核对摘要</a>'
    audit = []
    for a in v["attempts"]:
        note = STATUS[a["status"]]
        if a["status"] == 429:
            note += f' 429 · 至少等 {a["retry_after"]} 秒，未自动重试'
        if a["status"] == 200:
            note += f' · 返回 {a["returned"]} 条'
        audit.append(f'/attempts/{a["index"]}　{a["at"]}　{note}')
    return f"""<h2 id="macro">美国月度失业率 · {MODE[v["mode"]]}</h2>
    <article><b>{months[0]} 至 {months[-1]}　双侧核对 {len(v["events"])}/{len(months)} 个月</b>
    <p>World Monitor · UNRATE 最近 24 条　/　BLS 季调原稿　·　去重 {v["duplicates"]} 条<br>
    按截止时点展示各月可核版本，仅供研究。覆盖只计所列月份，无法证明修订历史完整。未实时刷新。</p>
    <div class="refs">{links}</div>{missing(v["gaps"])}
    <small>{"<br>".join(audit) or "截至当时没有请求记录"}</small></article>
    <div class="grid">{"".join(source(e,"macro-") for e in v["events"].values())}</div>"""
