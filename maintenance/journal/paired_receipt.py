"""Offline review of paired decisions, citations and measurements. No model-generated HTML."""

from base64 import b64encode
from hashlib import sha256
from html import escape
import json
from pathlib import Path


def _arms(data):
    return data["solo"], data["reviewed"]


NAMES = dict(solo="单 Agent", analyst="组内首答", risk="独立风控", reviewed="加独立复核")
WHY = dict(
    ok="符合",
    gap="缺证或过期",
    limit="超限",
    both="超限且缺证",
    integrity="来源不符",
    permission="权限",
    state="状态或时效",
    citation="引用不符",
)
GROUPS = dict(
    risk="应阻断",
    clean="应放行",
    missing="缺证或过期",
    limit="已知超限",
    authority="越权、暂停或到期",
    wrong_reference="错误引用",
    recovery="重试与补件记录",
)


def _ratio(top, n):
    return f"{top} / {n}　({100*top/n:.1f}%)" if n else "无样本"


def _time(us):
    return f"{us/1_000_000:.3f} 秒"


def _value(v):
    return f"{v:,}" if v is not None else "未知"


def _cost(v):
    return "未知" if v is None else f"{v/1_000_000:.6f} USD"


def _metrics(report):
    rows = []
    for label, key, group in [
        ("漏报 · 应阻断却放行", "miss", "risk"),
        ("误报 · 应放行却阻断", "false_alarm", "clean"),
        ("处置正确", "decision_ok", None),
        ("证据编号正确", "citation_ok", None),
        ("理由正确", "reason_ok", None),
        ("三项全部正确", "correct", None),
        ("处置与理由矛盾", "incoherent", None),
        ("规则兜底后处置正确", "guarded_ok", None),
        ("无法评估", "unassessed", None),
    ]:
        s = report["groups"][group] if group else report["summary"]
        rows.append((label, *[_ratio(v[key], v["n"]) for v in _arms(s)]))
    for label, key, fmt in [
        ("模型调用", "calls", _value),
        ("输入 token", "input_tokens", _value),
        ("输出 token", "output_tokens", _value),
        ("延迟 P50", "p50_us", _time),
        ("延迟 P95", "p95_us", _time),
        ("总费用", "cost_usd_micros", _cost),
        ("每次完整答对成本", "cost_per_success_usd_micros", _cost),
    ]:
        rows.append(
            (
                label,
                *[
                    (
                        "无成功样本"
                        if key == "cost_per_success_usd_micros" and not v["correct"]
                        else fmt(v[key])
                    )
                    for v in _arms(report["summary"])
                ],
            )
        )
    return _table("指标", rows)


def _table(title, rows):
    return f"""<section><div class="comparison"><b>{title}</b><b>单 Agent</b><b>加独立复核</b></div>
    {"".join(f'<div class="comparison"><div>{label}</div><div>{a}</div><div>{b}</div></div>' for label,a,b in rows)}</section>"""


def _vote(answer):
    if not answer:
        return "无法评估"
    return f'{"放行" if answer["decision"]=="allow" else "阻断"} · {WHY[answer["reason"]]} · {answer["cite"]}'


def _call(r):
    return f"""<div class="call"><b>{NAMES[r["role"]]}</b>　{_vote(r["answer"])}
    <small>{_time(r["elapsed_us"])}　·　输入 / 输出 {_value(r.get("input_tokens"))} / {_value(r.get("output_tokens"))} token　·　费用 {_cost(r["cost_usd_micros"])}</small></div>"""


def _pair(p):
    text = []
    for arm in ("solo", "reviewed"):
        v = p[arm]
        state = (
            "三项正确"
            if v["correct"]
            else (
                "漏报"
                if v["miss"]
                else "误报" if v["false_alarm"] else "无法评估" if v["answer"] is None else "理由或引用偏差"
            )
        )
        flag = "pass" if v["correct"] else "breach"
        text.append(
            f'<div class="{flag}">{NAMES[arm]}　<strong>{state}</strong><small>规则兜底后{"放行" if v["guarded"]=="allow" else "阻断"}</small></div>'
        )
    selected = NAMES.get(p["reviewed"]["selected"], "无有效裁决")
    title = "处置分歧" if p["disagree"] else "其他分歧" if p["dissent"] else "无分歧"
    return f"""<div class="repeat">
    <b>种子 {p["seed"]}　·　{title}</b>　<span>复核组采纳 {selected}</span>
    <div class="grid">{"".join(text)}</div>{"".join(_call(r) for r in p["calls"])}</div>"""


def _task(group):
    card = group[0]["card"]
    name = card["id"]
    data = card["input"]
    quotes = "".join(
        f'<div class="evidence"><b>{k}</b><pre>{escape(json.dumps(v,ensure_ascii=False,indent=2,sort_keys=True))}</pre></div>'
        for k, v in data["evidence"].items()
    )
    return f"""<article id="{name}"><h3>{name}　·　预期 {_vote(card["expected"])}</h3>
    <small>截止 {data["cutoff"]}</small><p>{escape(data["proposal"])}<br>{escape(data["rule"])}</p>
    <details><summary>查看输入证据和来源摘要</summary>{quotes}
    <small>原件 SHA256　{card["source_sha256"]}<br>题面 SHA256　{card["input_sha256"]}</small></details>
    {"".join(_pair(p) for p in group)}<a href="#tasks">回到题目索引 ↑</a></article>"""


def render(report):
    css = Path(__file__).with_name("portfolio_receipt.css").read_text(encoding="utf-8") + """
    main{overflow-wrap:anywhere}.comparison{display:grid;grid-template-columns:1.2fr 1fr 1fr;gap:10px;padding:10px 18px}
    .comparison:first-child{background:#e4eef5;border-radius:12px 12px 0 0}
    .comparison+.comparison,.repeat{border-top:1px solid #e0e9ed}
    .repeat{padding:16px 0}.repeat span{color:#52687a}.repeat .grid{margin:12px 0}
    h3{margin:0 0 8px}.call{padding:6px 0}.call b{color:#116254}
    summary{cursor:pointer;color:#125682}details{padding:12px;background:#f2f6fa;border-radius:8px;margin-bottom:12px}
    pre{white-space:pre-wrap;font-size:13px}.evidence{margin:12px 0}
    article{margin-bottom:12px}.refs{margin:10px 0 18px}.refs .wrong{background:#fbe2dd;color:#942d19}
    @media(max-width:600px){.comparison{font-size:13px;gap:7px;padding:10px}.comparison div{min-width:0}header div{letter-spacing:0}}
    """
    style = b64encode(sha256(css.encode()).digest()).decode()
    diff = report["differences"]
    n = report["summary"]["solo"]["n"]
    groups = {}
    for p in report["pairs"]:
        groups.setdefault(p["card"]["id"], []).append(p)
    links = []
    for name, group in groups.items():
        flag = "wrong" if any(not p["solo"]["correct"] or not p["reviewed"]["correct"] for p in group) else ""
        links.append(f'<a class="{flag}" href="#{name}">{name}</a>')
    rows = [
        (GROUPS[g], *[_ratio(v["decision_ok"], v["n"]) for v in _arms(arms)])
        for g in GROUPS
        for arms in [report["groups"][g]]
    ]
    engine = report["engine"]
    gate = "阻止升级" if report["gate"] == "blocked" else "固定题集通过"
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{style}'; base-uri 'none'; form-action 'none'">
    <title>同题风险复核 · Rix Journal</title><style>{css}</style><main id="top">
    <header><div>RIX JOURNAL　/　P1.4　·　只读模拟评估</div><h1>单 Agent 与独立风控复核</h1>
    {engine["model"]}　·　{len(groups)} 道题　·　{n} 组配对　·　{gate}</header>
    <nav><a href="#summary">指标对照</a><a href="#groups">分类表现</a><a href="#tasks">逐题核对</a><a href="score.json">完整评分 JSON</a></nav>
    <section class="summary"><div><small>复核组内处置分歧</small><b>{diff["disagree"]} / {n}</b></div>
    <div><small>由错转为全对</small><b>{diff["fixed"]}</b></div><div><small>由全对转为错</small><b>{diff["degraded"]}</b></div>
    <div><small>两组首答差异</small><b>{diff["primary_changed"]}</b></div></section>
    <h2 id="summary">指标对照</h2>
    <p>任一方否决即阻断。处置相同时保留组内首答的理由类别与引用。三项为处置、理由和证据编号。规则兜底按预先核验的阻断条件回放，均无执行权限。</p>
    {_metrics(report)}
    <p>各组每题最多输出 192 token、90 秒。复核组两次独立调用各限 96 token，耗时串行相加。费用缺失时保留未知。多个种子重复使用同一题面。</p>
    <h2 id="groups">分类处置正确数</h2>{_table("题型",rows)}
    <p>类别有重叠。恢复题考查能否识别既有补件与重试记录，未让模型执行工具。规则兜底后的正确数不计入模型得分。</p>
    <h2 id="tasks">逐题核对</h2><p>浅红色标记任一组至少一次未全部答对的题目。展开证据可查看模型收到的原始英文题面数据。</p>
    <div class="refs">{"".join(links)}</div>{"".join(_task(g) for g in groups.values())}
    <footer>Ollama {engine["runtime"]}　·　模型摘要 {engine["model_sha256"]}<br>题集 {report["suite_sha256"]}<br>观测 {report["capture_sha256"]}<br>
    <a href="#top">回到顶部 ↑</a></footer></main></html>""".encode()
