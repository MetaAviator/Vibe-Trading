"""Offline, script-free evidence index for the paper stress comparison."""

from base64 import b64encode
from fractions import Fraction
from hashlib import sha256
from html import escape
from pathlib import Path

from .examples.portfolio_trial import CASES
from .portfolio_limits import SYMBOLS
from .portfolio_receipt import KINDS, STATES, _money, check_id
from .strategy_card import encode
from .stress_review import METHODS, MAX_BYTES, MAX_US
from .stress_paths import BASE
from .trade_performance import _fixed

NAMES = dict(fixed="固定冲击", bootstrap="历史重采样", kronos="Kronos Base")
CHECKS = dict(repeat="双跑一致", valid="路径完整", time="推理耗时", memory="峰值内存", gain="新增类别可复现")
CSS = Path(__file__).with_name("portfolio_receipt.css").read_text(encoding="utf-8") + """
main{overflow-wrap:anywhere}article{margin-top:10px}.line{display:grid;grid-template-columns:2fr repeat(3,1fr);gap:8px;padding:10px 14px}
.line+.line{border-top:1px solid #e3ebef}.line>div{min-width:0}.line.head{font-weight:700;background:#e6edf1}
.bad{color:#8b4105}.ok{color:#136055}.stat{font-size:24px;margin:3px 0}.refs a{padding:5px 7px}
details{padding:9px 0}summary{cursor:pointer;color:#125682}pre{white-space:pre-wrap}
@media(max-width:600px){.line{font-size:13px;padding:9px 7px;grid-template-columns:1.55fr repeat(3,1fr);gap:5px}}
"""


def _page(title, subtitle, body):
    style = b64encode(sha256(CSS.encode()).digest()).decode()
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{style}'; base-uri 'none'; form-action 'none'">
    <title>{title} · Rix Journal</title><style>{CSS}</style><main id="top">
    <header><div>RIX JOURNAL　/　P2　·　离线压力对照</div><h1>{title}</h1>{subtitle}</header>
    {body}<footer>合成压力测试　·　模拟持仓　·　仅供研究　<a href="#top">返回顶部 ↑</a></footer></main></html>""".encode()


def _line(*cells, head=False):
    return (
        '<div class="line'
        + (" head" if head else "")
        + '">'
        + "".join(f"<div>{c}</div>" for c in cells)
        + "</div>"
    )


def label(key):
    if "+" in key:
        return " ＋ ".join(map(label, key.split("+")))
    kind, subject, *extra = key.split("/")
    if kind == "sell":
        return (
            ("开盘触发" if subject == "gap" else "收盘触发")
            + " · 延迟卖价"
            + dict(higher="更高", lower="更低", flat="持平")[extra[0]]
        )
    return KINDS[kind] + " · " + ("组合" if subject == "core" else subject)


def _links(ids, suffix=""):
    return '<div class="refs">' + "".join(f'<a href="{i}.html{suffix}">{i}</a>' for i in ids) + "</div>"


def _matrix(r, kind, integrated=False):
    s = r["summary"]
    if kind == "counts":
        keys = [c["kind"] + "/" + c["subject"] for c in r["initial"]["index"]["checks"]]
        keys.extend(
            f"sell/{trigger}/{delta}" for trigger in ("gap", "cross") for delta in ("lower", "flat", "higher")
        )
    else:
        keys = sorted(set().union(*(v[kind] for v in s.values())))
    rows = [_line("类别 / 命中路径", *NAMES.values(), head=True)]
    for key in keys:
        cells = []
        for m in METHODS:
            ids = s[m][kind].get(key, [])
            links = _links(ids)
            if integrated and ids:
                target = "execution" if key.startswith("sell/") else "hit-" + key.split("+")[0]
                links = _links(ids, "#" + target)
            cells.append(f"<details><summary>{len(ids)} 条</summary>{links}</details>" if ids else "—")
        prefix = '<strong class="bad">新增　</strong>' if key in r["new"][kind] else ""
        rows.append(_line(prefix + label(key), *cells))
    return "<section>" + "".join(rows) + "</section>"


def _index(r, portfolio=None):
    fixture = r.get("mode") == "synthetic_replay"
    verdict = "暂不接入" if r["decision"] == "hold" else "扩大离线验证"
    if fixture:
        verdict = "仅复核合成路径覆盖"
    states = {True: "通过", False: "未达标", None: "未测"}
    gate = "　·　".join(f'{v} {states[r["gates"][k]]}' for k, v in CHECKS.items())
    new = r["new"]
    cards = []
    for m in METHODS:
        group = r["summary"][m]
        risk = sum(not k.startswith("sell/") for k in group["counts"])
        sales = len(group["counts"]) - risk
        cards.append(_line(NAMES[m], f"{risk} / 9", f"{sales} / 6", len(group["pairs"])))
    union = set(r["summary"]["fixed"]["counts"]) | set(r["summary"]["bootstrap"]["counts"])
    sales = sum(k.startswith("sell/") for k in union)
    pairs_union = set(r["summary"]["fixed"]["pairs"]) | set(r["summary"]["bootstrap"]["pairs"])
    cards.append(_line("两基线并集", f"{len(union)-sales} / 9", f"{sales} / 6", len(pairs_union)))
    pairs = sorted({i for k in new["pairs"] for i in r["summary"]["kronos"]["pairs"][k]})
    samples = r["runs"]["kronos"]
    bad = sum(x["origin"]["bad_wicks"] for x in samples) if not fixture else None
    bars = len(samples) * len(r["spec"]["days"]) * len(SYMBOLS)
    menu = "".join(
        f'<article><b>{NAMES[m]}</b>　有效 {r["summary"][m]["valid"]} / {len(r["runs"][m])}　待成交 {r["summary"][m]["pending"]}'
        + _links([x["id"] for x in r["runs"][m]])
        + "</article>"
        for m in METHODS
    )
    context = ""
    if portfolio:
        context = (
            '<nav><a href="baseline/index.html">当前组合</a><a href="trace.json">逐条索引</a>'
            + "".join(f'<a href="{portfolio}/{case}.html">{title} · 起点</a>' for case, title in CASES.items())
            + "</nav>"
        )
    if fixture:
        context += "<p>递增合成序列 · 仅重放 Kronos Base 生成的开收价。未运行推理，未测双跑、成本与影线，不能据此决定接入。</p>"
    support = "".join(
        f"<p>{label(k)}　种子 {', '.join(map(str,seeds))}</p>" for k, seeds in r["seed_support"].items()
    )
    cost = (
        ""
        if fixture
        else "".join(
            _line(
                name,
                f'{v["setup_us"]/1e6:.3f} 秒',
                f'{v["inference_us"]/1e6:.3f} 秒',
                f'{v["peak_bytes"]/2**30:.2f} GiB',
            )
            for name, v in [("首次", r["cost"]), ("复跑", r["repeat_cost"])]
        )
    )
    cost_panel = (
        '<h2 id="cost">合成路径重放 · 未测推理成本</h2>'
        if fixture
        else f"""    <h2 id="cost">本机推理成本</h2><section>{_line("CPU 单线程","准备","推理","进程峰值",head=True)}{cost}</section>
"""
    )
    quality = "" if fixture else f"Kronos 有 {bad} / {bars} 根的高低价未包住开收价或低价非正。"
    pins = (
        ("合成路径 SHA256　" + r["fixture_sha256"])
        if fixture
        else f'首轮 SHA256　{r["cost"]["sha256"]}<br>复跑 SHA256　{r["repeat_cost"]["sha256"]}'
    )
    body = f"""{context}<nav><a href="#coverage">逐项覆盖</a><a href="#pairs">同路径共现</a><a href="#cost">推理成本</a>
    <a href="#paths">全部路径</a><a href="result.json">汇总与基准快照</a></nav>
    <article><b class="stat">{verdict}</b>
    <p>相对两组基线的并集，新增独立类别 {len(new["counts"])} 种，新增共现 {len(new["pairs"])} 种，涉及 {len(pairs)} 条共现路径。</p>
    {_links(pairs)}{support}<small>{gate}</small></article>
    <h2>各组覆盖的不同类别</h2><section>{_line("方法","风险限额","执行偏离","共现",head=True)}{"".join(cards)}</section>
    <p>六个模拟组合逐步复算九项规则。只统计相对各自起点由通过转为超限的规则与对象。待核、既有超限和重复命中不增加类别。</p>
    <h2 id="coverage">逐项覆盖 · 展开数量查看路径</h2>{_matrix(r,"counts",portfolio)}
    <p>执行探针独立于冻结持仓。AAA 以 98 美元触发，延迟至次期开盘卖出 20 股，费用设为零。按触发方式与价格方向分类。末步触发只记待核。</p>
    <h2 id="pairs">同路径共现</h2><p>风险和执行探针共享同一价格路径，可以出现在不同步骤或组合，不代表同笔交易或因果关系。共现不单独支持接入。</p>{_matrix(r,"pairs",portfolio)}
    {cost_panel}
    <p>金额与电耗未测。扩大验证需同一新增独立类别至少覆盖两个随机种子组，双跑一致，无无效路径，首轮推理 ≤ {MAX_US//1000000} 秒，峰值 ≤ {MAX_BYTES//2**30} GiB。</p>
    <article><b>价格质量与适用范围</b><p>{quality}全组只用开盘与收盘，不推断盘中触发。
    历史组同步抽取两日区块，模型独立生成三条资产序列。输入期可能与预训练重叠，未验证预测能力。</p>
    <small>历史输入 SHA256　{r["spec"]["history"]}<br>{pins}</small></article>
    <h2 id="paths">全部路径</h2>{menu}"""
    return _page("组合压力测试对照", "每组 24 条 × 10 步　·　paper-v1　·　只读", body)


def _chart(steps):
    series = {s: [100] + [row[s][1] * 100 / BASE[s] for row in steps] for s in SYMBOLS}
    low = min(min(xs) for xs in series.values()) - 1
    high = max(max(xs) for xs in series.values()) + 1

    def y(value):
        return 20 + 160 * (high - value) / (high - low)

    lines = []
    for i, (s, color) in enumerate(zip(SYMBOLS, ("#127562", "#975012", "#495bb8"), strict=True)):
        points = " ".join(f"{54+j*54},{y(v):.2f}" for j, v in enumerate(series[s]))
        lines.append(
            f'<polyline stroke="{color}" fill="none" stroke-width="2.5" points="{points}"/><text x="{60+i*145}" y="218" font-size="14" fill="{color}">{s} {series[s][-1]-100:+.2f}%</text>'
        )
    ticks = "".join(
        f'<text x="{54+j*54}" y="196" font-size="12" text-anchor="middle">{j}</text>' for j in range(11)
    )
    return f"""<article><b>收盘路径 · 起点 100</b><svg viewBox="0 0 625 230" width="100%" role="img" aria-label="三个标的的相对收盘价，逐步价格见下方">
    <path d="M54 {y(100):.2f} H594" stroke="#84949d" stroke-dasharray="4 4"/>
    <text x="4" y="20" font-size="13">{high:.1f}</text><text x="4" y="180" font-size="13">{low:.1f}</text>
    {ticks}{"".join(lines)}</svg></article>"""


def _status_link(portfolio, i, case, j, c):
    text = f'{KINDS[c["kind"]]} {c["subject"]} {STATES[c["state"]]}'
    if not portfolio:
        return text
    return f'<a id="check-{i}-{case}-{j}" href="{portfolio}/{case}.html#{check_id(c)}">{text}</a>'


def _detail(item, r, portfolio=None):
    key = item["id"]
    nav = f'<nav><a href="index.html">返回对照</a><a href="{key}.json">逐项检查与来源</a><a href="result.json">基准快照</a></nav>'
    if portfolio:
        if item["valid"]:
            nav += '<nav><a href="#origin">路径来源</a><a href="trace.json">逐条索引</a><a href="#execution">执行探针</a></nav>'
        if r.get("mode") == "synthetic_replay":
            nav += "<small>合成输入 · 固定测试向量重放</small>"
    if not item["valid"]:
        return _page(key, "路径不合格", nav + "开收价不符合单步范围，未参与统计。")
    execution = item["execution"]
    status = "未触发"
    if execution["status"] != "not_triggered":
        plan = execution["plan"]
        status = f'第 {execution["step"]} 步触发，计划 {plan["date"]} 以 {_money(plan["price_cents"])} USD 卖出 {plan["shares"]} 股。'
        if execution["fills"]:
            fill = execution["fills"][0]
            status += f'模拟 {fill["time"]} 以 {fill["price"]} USD 卖出。偏离项为 {"、".join(execution["changes"])}，卖出价差影响 {_fixed(Fraction(execution["impact_usd"]))} USD。'
        else:
            status += "下一步在窗口外，待核。"
    rows = []
    links = []
    for k, refs in sorted(item["risk"].items()):
        links.append(f'<a href="#step-{refs[0]["step"]}">{label(k)} · {len(refs)} 次</a>')
    seen = set()
    for i, (step, estimates) in enumerate(zip(item["steps"], item["estimates"], strict=True), 1):
        hits = []
        for k, refs in item["risk"].items():
            for ref in refs:
                if ref["step"] != i:
                    continue
                case, j = ref["case"], ref["check"]
                check = estimates[case]["checks"][j]
                observed = Fraction(check["observed"])
                actual = _fixed(observed, 4) + "%" if check["unit"] == "pct" else _money(int(observed))
                cap = str(check["limit"]) + "%" if check["unit"] == "pct" else _money(check["limit"])
                if portfolio and k not in seen:
                    hits.append(f'<span id="hit-{k}"></span>')
                    seen.add(k)
                if portfolio:
                    hits.append(
                        f'<a href="{portfolio}/{case}.html#{check_id(check)}">第 {i} 步 · 对照起点规则</a>'
                    )
                hits.append(
                    f'<p class="bad">{CASES[case]}　{label(k)}　{actual} &gt; {cap}<br><small>/estimates/{i-1}/{case}/checks/{j}　·　{", ".join(check["refs"])}</small></p>'
                )
        audit = []
        for case, estimate in estimates.items():
            audit.append(
                f'<p>{CASES[case]}　净值 {_money(estimate["nav_cents"])} USD　·　超限 {estimate["breaches"]}　·　待核 {estimate["unknown"]}<br><small>'
                + "　".join(_status_link(portfolio, i, case, j, c) for j, c in enumerate(estimate["checks"]))
                + f'<br>快照 SHA256　{estimate["input_sha256"]}</small></p>'
            )
        prices = [f"{_money(step[s][0])} / {_money(step[s][1])}" for s in SYMBOLS]
        rows.append(
            f'<article id="step-{i}">{_line(str(i)+" · "+r["spec"]["days"][i-1],*prices)}{"".join(hits)}<details><summary>查看六案的检查状态</summary>{"".join(audit)}</details></article>'
        )
    if portfolio and execution.get("step"):
        n = execution["step"]
        status += f' <a href="#step-{n}">触发报价</a>'
        if execution["fills"]:
            status += f' <a href="#step-{n+1}">延迟报价</a>'
    body = f"""{nav}<article id="execution"><b>AAA 执行偏离</b><p>{status}</p><div class="refs">{"".join(links) or "未新增超限"}</div></article>
    {_chart(item["steps"])}<h2>逐步报价与新增超限</h2><p>日期为模拟步标签。金额按 USD，精确分数及缺证原因见逐项 JSON。</p>
    {_line("步骤",*(s+" 开 / 收" for s in SYMBOLS),head=True)}{"".join(rows)}
    <article id="origin"><b>路径来源</b><pre>{escape(encode(item["origin"]).decode())}</pre></article>"""
    return _page(key, NAMES[key.split("-")[0]] + "　·　固定持仓重估", body)


def export(root, report):
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    summary = {k: v for k, v in report.items() if k != "runs"}
    (root / "result.json").write_bytes(encode(summary))
    for records in report["runs"].values():
        for item in records:
            (root / (item["id"] + ".json")).write_bytes(encode(item))
            (root / (item["id"] + ".html")).write_bytes(_detail(item, report))
    (root / "index.html").write_bytes(_index(report))
