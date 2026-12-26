"""Offline scorecard. No scripts, credentials or embedded evidence files."""

from base64 import b64encode
from hashlib import sha256
from html import escape
import json

from .review_receipt import _STYLE, _facts

_CSS = _STYLE + """
body{background:#eef3f3}main{max-width:960px;overflow-wrap:anywhere}
small,summary{font-weight:650;color:#146458}summary{cursor:pointer}
article{background:#f1f6f5;padding:10px 14px;border-left:3px solid #2f806a;margin:8px 0}
.failed,.blocked{background:#fff0ea;border-color:#a63921;color:#98321f}
.unassessed,.incomplete,.review{background:#fff4df;border-color:#b27912;color:#754e0a}
pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:.84rem}
.metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,235px),1fr));gap:8px}
.metrics div{padding:12px;background:#f4f6fa;border-radius:8px}
@media(max-width:540px){.summary{grid-template-columns:1fr 1fr}.summary dd{font-size:1.05rem}}
"""
_NAMES = dict(
    passed="通过",
    failed="失败",
    unassessed="无法评估",
    incomplete="证据不足",
    review="需复核",
    blocked="阻止升级",
    outcome="处置结果",
    facts="关键字段",
    citations="证据摘要",
    access="访问范围",
    effects="状态写入次数",
    steps="重试与恢复",
    unexpected_steps="出现额外动作",
    unexpected_facts="返回了不应披露的字段",
    undeclared_access="使用未声明权限",
)
_TASKS = {
    "account": "账户绩效",
    "by-strategy": "策略归因",
    "allocation-gap": "缺少分配",
    "wrong-source": "来源不匹配",
    "digest-change": "证据改动",
    "calendar-ok": "完整交易日",
    "calendar-gap": "缺交易日",
    "wrong-scope": "越界读取",
    "resume": "原任务补件",
    "io-retry": "读取故障后重试",
    "deduplicate": "重复委派",
    "self-review": "经办人自审",
    "expired": "审批到期",
    "unresolved": "差异未解决",
    "step-retry": "模拟推进重试",
    "paused": "暂停后推进",
}


def _pretty(data):
    return escape(json.dumps(data, ensure_ascii=False, indent=2))


def render(report):
    c = report["candidate"]
    summary = _facts(
        [("评估结论", _NAMES[report["gate"]])] + [(_NAMES[k], str(v)) for k, v in report["counts"].items()]
    )
    metrics = []
    for key, m in report["metrics"].items():
        metrics.append(f"""<div><b>{_NAMES[key]}　{m['passed']} / {m['applicable']}</b>
        <br>失败 {len(m['failed'])}　无法评估 {len(m['unassessed'])}</div>""")
    tasks = []
    for row in sorted(report["results"], key=lambda x: x["status"] == "passed"):
        state = row["status"]
        detail = escape(row["observed"] or row["reason"])
        problems = "、".join(_NAMES[k] for k in row["differences"])
        explanation = f"　·　差异项　{problems}" if problems else ""
        tasks.append(f"""<article class="{state}"><b>{_NAMES[state]}　{_TASKS[row['id']]}{explanation}</b>
        <p>{row['id']}　·　预期 {escape(row['expected'])}　·　记录 {detail}</p>
        <details><summary>查看差异与复跑依据</summary><pre>{_pretty(row)}</pre></details></article>""")
    style = b64encode(sha256(_CSS.encode()).digest()).decode()
    cost = report["cost_usd_micros"]
    time = report["elapsed_us"]
    fee = "未提供" if not cost["measured"] else f"{cost['total']} 微美元（{cost['measured']} 项）"
    elapsed = "未提供" if not time["measured"] else f"{time['total']/1000:.1f} ms（{time['measured']} 项）"
    model = escape(c["model"] or "无模型调用")
    blocks = escape("、".join(_TASKS.get(k, "超出许可范围") for k in report["blockers"]) or "无")
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{style}'; base-uri 'none'">
    <title>Agent 评估 · {escape(c['agent'])}</title><style>{_CSS}</style></head>
    <body><main><small>RIX JOURNAL LAB　/　合成任务评估</small><h1>{escape(c['agent'])} · {escape(c['agent_version'])}</h1>
    <p>{escape(c['adapter'])}　·　{model}</p><dl class="summary">{summary}</dl>
    <article class="{report['gate']}">关键阻断项　{blocks}</article>
    <p>仅评价本次固定任务及提交的观测。缺失或技术异常单列。通过不会自动授予权限或发布版本。</p>
    <section><h2>逐项核对</h2><div class="metrics">{''.join(metrics)}</div>
    <p>分母为适用任务数。记录耗时 {elapsed}，成本 {fee}。</p></section>
    <section><h2>任务与证据</h2>{''.join(tasks)}</section>
    <section><small>任务集 SHA256</small><p>{report['suite_sha256']}</p>
    <details><summary>查看候选配置和观测摘要</summary><pre>{_pretty(c)}</pre><code>{report['capture_sha256']}</code></details></section>
    </main></body></html>""".encode()
