"""Script-free review of the fixed paper scenarios."""

from base64 import b64encode
from fractions import Fraction
from hashlib import sha256
from html import escape
from pathlib import Path

from .trade_performance import _fixed

KINDS = dict(
    budget="资金预算",
    weight="策略权重",
    concentration="标的集中度",
    invested="持仓总权重",
    planned="预算总额占比",
)
STATES = {"pass": "通过", "breach": "超限", "unknown": "待核"}
LABELS = dict(
    inventory="总持仓", allocation="策略分配", cash="现金", AAA="AAA 报价", BBB="BBB 报价", CCC="CCC 报价"
)
REASONS = dict(
    missing="缺失",
    stale="已过期",
    not_available="截止时不可见",
    unbalanced="与总持仓不符",
    time_mismatch="与持仓时点不符",
    ok="有效",
)


def _money(cents):
    if cents is None:
        return "待核"
    whole, part = divmod(cents, 100)
    return f"{whole:,}.{part:02d}"


def _links(refs):
    return " ".join(f'<a href="#{name}">{LABELS[name]}</a>' for name in refs)


def _row(row, sources):
    pct = row["unit"] == "pct"
    cap = f'{row["limit"]}%' if pct else _money(row["limit"])
    actual, margin = "待核", "—"
    if row["observed"] is not None:
        value = Fraction(row["observed"])
        diff = abs(Fraction(row["headroom"]))
        actual = _fixed(value) + "%" if pct else _money(int(value))
        margin = "超出 " if row["state"] == "breach" else "剩余 "
        margin += (
            ("&lt;0.01" if 0 < diff < Fraction(1, 100) else _fixed(diff)) + " 个百分点"
            if pct
            else _money(int(diff))
        )
    problems = [
        "净值为零" if r == "zero_nav" else LABELS[r] + REASONS[sources[r]["state"]] for r in row["gaps"]
    ]
    reason = f'<small>{" · ".join(problems)}</small>' if problems else ""
    subject = "全组合" if row["subject"] == "core" else row["subject"].replace("@", " v")
    amount = (
        ""
        if not pct or row["exposure_cents"] is None
        else f'<small>{_money(row["exposure_cents"])} USD</small>'
    )
    return f"""<div class="line {row["state"]}">
    <div><b>{subject}</b><small>{KINDS[row["kind"]]}</small></div>
    <div class="num">{actual}{amount}</div>
    <div>≤ {cap}<small>{margin}</small></div>
    <div><strong>{STATES[row["state"]]}</strong>{reason}</div>
    <div class="refs"><a href="#policy" title="{row["rule"]}">{KINDS[row["kind"]]}规则</a> {_links(row["refs"])}</div></div>"""


def _source(key, item):
    value = item.get("value")
    text = "请补充截止时点可用的同源记录"

    def holdings(v):
        return " · ".join(f"{symbol} × {qty}" for symbol, qty in v.items())

    if value is not None:
        if key == "allocation":
            text = "<br>".join(f"{name}　{holdings(v)}" for name, v in value.items())
        elif key == "inventory":
            text = holdings(value)
        else:
            text = _money(value) + " USD" + (" / 股" if key != "cash" else "")
        text += f'<small>观测 {item["observed_at"]}　可用 {item["available_at"]}</small>'
    return f"""<article id="{key}"><b>{LABELS[key]} · {REASONS[item["state"]]}</b>
    <small>/sources/{key}</small><p>{text}</p></article>"""


def render(data, key, cases, *, projected=False):
    heading = "模拟调整后 · 未执行" if projected else "组合风控复核"
    css = Path(__file__).with_name("portfolio_receipt.css").read_text(encoding="utf-8")
    style_hash = b64encode(sha256(css.encode()).digest()).decode()
    tabs = "".join(
        f'<a href="{escape(k)}.html" aria-current="{str(key==k).lower()}">{escape(label)}</a>'
        for k, label in cases.items()
    )
    rows = "".join(_row(item, data["sources"]) for item in data["checks"])
    evidence = "".join(_source(k, item) for k, item in data["sources"].items())
    policy = data["policy"]
    rules = "".join(f"<div>{k}　{v}%</div>" for k, v in policy.items() if k.endswith("_pct"))
    budgets = "".join(
        f"<div>budget_cents/{k}　{_money(v)} USD</div>" for k, v in policy["budget_cents"].items()
    )
    status = "存在超限" if data["breaches"] else "证据不足" if data["unknown"] else "全部通过"
    cash_pct = data["cash_weight_pct"]
    cash_label = "现金 · USD" + (" / " + _fixed(Fraction(cash_pct)) + "%" if cash_pct else "")
    good = len(data["checks"]) - data["unknown"] - data["breaches"]
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{style_hash}'; base-uri 'none'; form-action 'none'">
    <title>组合风控 · {escape(cases[key])} | Rix Journal</title><style>{css}</style>
    <main id="top"><header><div>RIX JOURNAL　/　模拟组合　·　demo / core</div>
    <h1>{heading}</h1>截止 {data["as_of"]}　 ·　美元现货　 ·　仅供离线核对</header>
    <nav aria-label="固定场景">{tabs}</nav>
    <section class="summary"><div><small>校验结论</small><b>{status}</b></div>
    <div><small>通过 / 超限 / 待核</small><b>{good} / {data["breaches"]} / {data["unknown"]}</b></div>
    <div><small>组合净值 · USD</small><b>{_money(data["nav_cents"])}</b></div>
    <div><small>{cash_label}</small><b>{_money(data["cash_cents"])}</b></div></section>
    <p>净值为现金与持仓市值之和。权重按含现金净值计算，同标的跨策略合计。金额以 USD 计，按未舍入值判定。</p>
    <div class="refs">净值依据　{_links(data["nav_refs"])}　<a href="#policy">规则 {policy["version"]}</a></div>
    <h2>逐项检查</h2><section><div class="line head"><div>检查项</div><div>实际</div><div>上限与余量</div>
    <div>结论</div><div>规则与原始证据 ↘</div></div>{rows}</section>
    <h2>证据明细</h2><div class="grid">{evidence}
    <article id="policy"><b>规则 · {policy["version"]}</b><div>{budgets}{rules}
    最长有效期 {policy["max_age_seconds"]} 秒，含边界。只使用截止时已可见的记录。</div>
    <small>规则 SHA256　{data["policy_sha256"]}</small></article>
    <article><b>输入与复算</b><p><a href="{escape(key)}.input.json">原始快照</a>
    <a href="{escape(key)}.json">逐项结果</a>　<a href="#top">返回顶部 ↑</a></p>
    <small>输入 SHA256　{data["input_sha256"]}</small></article></div>
    <footer>固定模拟样例 · 无交易权限。待核项需补证后重新计算。通过仅代表本页所列规则。</footer>
    </main></html>""".encode()
