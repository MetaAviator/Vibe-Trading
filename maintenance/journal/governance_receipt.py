"""Offline index of fixed governance, paired model and paper outcome evidence."""

from base64 import b64encode
from fractions import Fraction
from hashlib import sha256
from html import escape
from pathlib import Path

from .trade_performance import _fixed


def _money(cents):
    return _fixed(Fraction(int(cents), 100))


def _paired(data):
    if not data:
        return "<p>未提供模型观测，不能评价模型或升级。</p>"
    rows = []
    for key, title in (("solo", "单 Agent"), ("reviewed", "增加独立风险复核")):
        s = data["summary"][key]
        rows.append(f"""<article><b>{title}</b><p>处置正确 {s['decision_ok']} / {s['n']}　
        三项全对 {s['correct']} / {s['n']}</p>漏报 {s['miss']}　误报 {s['false_alarm']}　
        无法评估 {s['unassessed']}　调用 {s['calls']}</article>""")
    return f"""<p>{escape(data['engine']['model'])} · 已有观测离线复评。风险角色独立作答，任一方否决即阻断。
    处置分歧 {data['differences']['disagree']} 次。本组不参与下方 AAA 演练的审批或执行。</p>
    <div class="grid">{''.join(rows)}</div><nav><a href="paired/index.html">逐题与各轮对照</a>
    <a href="paired/index.html#wrong-scope">权限</a><a href="paired/index.html#self-review">自审</a>
    <a href="paired/index.html#portfolio-breach">组合超限</a></nav>"""


def render(report):
    out, risk = report["outcome"], report["risk"]
    status = {"blocked": "阻止升级", "unassessed": "未评估", "passed": "评估通过"}[report["model_gate"]]
    css = Path(__file__).with_name("portfolio_receipt.css").read_text(encoding="utf-8") + """
    header p{color:#d4e7f2}main{max-width:1000px;overflow-wrap:anywhere}code{font-size:12px}
    .loss{color:#a12a14}section{padding:16px}summary{cursor:pointer}h3{margin-top:0}
    """
    pin = b64encode(sha256(css.encode()).digest()).decode()
    evidence = "".join(
        f'<li><a href="{escape(name)}">{escape(name)}</a><br><code>{sha}</code></li>'
        for name, sha in report["files"].items()
    )
    windows = []
    for key, title in (("recent_30_days", "近 30 日"), ("history", "导入历史累计")):
        w = out[key]
        windows.append(f"""<article><h3>{title}</h3><b class="loss">{w['net_usd']} USD</b>
        <p>{w['count']} 笔完整交易 · 费用 {w['fees_usd']} USD<br>胜率 {w['win_rate_pct']}% ·
        赔率 {w['payoff_ratio'] or '样本不足'}</p></article>""")
    trades = "".join(
        f'<a href="paper/review.html#step-{row["step_head"]}">{name} · 原行 {row["line"]} · '
        f'{row["shares"]} 股 × {_money(row["price_cents"])} USD</a>'
        for name, row in out["strategy_run"]["executions"].items()
    )
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{pin}'; base-uri 'none'">
    <title>Agent 治理与模拟绩效</title><style>{css}</style><main>
    <header><div>RIX JOURNAL LAB　/　离线复核</div><h1>Agent 治理与模拟绩效</h1>
    <p>确定性检查 {report['controls']['passed']} / 16 通过　·　模型{status}　·　不自动升级</p></header>
    <nav><a href="controls.html">16 项控制检查</a><a href="trace.json">逐步访问记录</a>
    <a href="report.json">评估摘要</a></nav>
    <h2>同题风险复核</h2>{_paired(report['comparison'])}
    <h2>AAA · 固定建议与规则复核</h2><div class="grid">
    <article><h3>01　只读建议</h3>{escape(report['proposal']['intent'])}
    <p>合成建议仅可读取截止资料，无下单、运行或审批权。</p>
    <nav><a href="visible.json">截止输入</a><a href="proposal.json">建议原件</a></nav></article>
    <article><h3>02　独立规则核对</h3>仅供模拟 · 风险预算 {_money(risk['risk_cents'])} USD
    <p>确认版本 <code>{risk['version']}</code></p>
    <nav><a href="risk.json">复核依据</a><a href="paper/full.html">确认与运行</a></nav></article>
    <article><h3>03　买入与止损</h3>逐笔跳到触发该成交的模拟步骤。
    <nav>{trades}</nav><a href="paper/full/fills.csv">原始成交</a></article>
    <article><h3>04　缺口与复核</h3>缺少 full.2 分配，暂缓整轮。经办人补件，独立角色复核后由协调人关闭。
    <nav><a href="paper/review.html#v1">原缺口</a><a href="paper/review.html#v2">补件与重算</a>
    <a href="case.json">案件全记录</a></nav></article></div>
    <h2>已关闭案件的策略绩效</h2><div class="grid">{''.join(windows)}</div>
    <p>跳空止损，亏损超过风险预算 {_money(out['loss_above_budget_cents'])} USD。
    <a href="paper/early.html">另一提前终止运行</a>仍有 {out['open_run']['shares_at_horizon']} 股，
    浮盈 {_money(out['open_run']['pnl_cents'])} USD，未计入上述结果。</p>
    <section><details><summary>逐项查看证据文件及 SHA256</summary><ol>{evidence}</ol></details></section>
    <footer>仅使用本机模拟角色，未验证真实身份和实盘绩效。目录内另有本机演练密钥，请勿整体分享。</footer>
    </main></html>""".encode()
