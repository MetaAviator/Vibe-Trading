"""Render the verified synthetic exit comparison as a standalone page."""

from base64 import b64encode
from hashlib import sha256
from html import escape


_STYLE = """*{box-sizing:border-box}
:root{font:16px/1.55 system-ui,sans-serif;color:#192640;background:#edf1f6}
body{margin:0;padding:clamp(12px,4vw,36px)}
main{max-width:860px;margin:auto;padding:clamp(16px,4vw,36px);background:#fff;border-radius:12px}
h1{font-size:clamp(1.55rem,4vw,2.25rem);margin:0}
h2{font-size:1.12rem;margin:0 0 6px}
p{margin:6px 0}
.muted{color:#44536b}
section,footer{border-top:1px solid #dfe5ed;margin-top:16px;padding-top:14px}
dl{margin:8px 0}
.outcomes{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,210px),1fr));gap:8px}
.outcomes div{background:#f3f6fa;padding:9px 12px;border-radius:6px}
.outcomes dd{font-size:1.3rem;font-weight:700;font-variant-numeric:tabular-nums}
dd{margin:1px 0 0}
code{overflow-wrap:anywhere}
.hashes{font-size:.84rem}
.hashes div{display:grid;grid-template-columns:minmax(0,7.2rem) 1fr;gap:6px}
@media(max-width:440px){.hashes div{display:block;margin-bottom:4px}}
@media print{
  :root{font-size:10pt;background:white}
  body,main{padding:0}
  section,footer{margin-top:8px;padding-top:7px;break-inside:avoid}
  .outcomes div{border:1px solid #dfe5ed}
}
"""
_STYLE_HASH = b64encode(sha256(_STYLE.encode("utf-8")).digest()).decode("ascii")


def _text(value: object) -> str:
    return escape(str(value))


def render_report(comparison: dict, runs: dict) -> bytes:
    buy, sold, held = (comparison[key] for key in ("buy", "exit", "hold"))
    window = runs["manual"]["window"]
    hashes = (
        ("session-calendar.json", comparison["session_calendar_sha256"]),
        ("snapshot.json", comparison["snapshot_sha256"]),
        ("decision.json", comparison["decision_sha256"]),
        ("manual.json", runs["manual"]["evidence"]["review_sha256"]),
        ("hold.json", runs["hold"]["evidence"]["review_sha256"]),
    )
    evidence = "".join(
        f"<div><dt><code>{name}</code></dt><dd><code>{_text(digest)}</code></dd></div>"
        for name, digest in hashes
    )
    page = f"""<!doctype html>
<html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{_STYLE_HASH}'; base-uri 'none'; form-action 'none'">
<title>交易回放退出对照</title><style>{_STYLE}</style></head>
<body><main><header>
<h1>交易回放退出对照</h1>
<p class="muted">合成模拟 · 判断截止 {_text(window["cutoff"])} 收盘 ·
观察窗 {_text(window["first_observation"])} 至 {_text(window["last_observation"])}</p>
</header>
<section><h2>只改变是否申请提前退出</h2>
<p>共同买入 <code>{_text(buy["execution_id"])}</code>，{_text(buy["shares"])} 股，每股 {_text(buy["price_usd"])} USD。
每笔模拟费用 {_text(comparison["fees_usd_each"])} USD，滑点 {_text(comparison["slippage_usd_each"])} USD。</p>
<dl class="outcomes">
<div><dt>提前退出 · 已实现盈亏</dt><dd>{_text(sold["realized_pnl_usd"])} USD</dd></div>
<div><dt>持有到期 · 收盘估值盈亏</dt><dd>{_text(held["marked_pnl_usd"])} USD</dd></div>
<div><dt>持有减退出</dt><dd>{_text(comparison["hold_minus_exit_usd"])} USD</dd></div>
</dl>
<p>{_text(sold["request_date"])} 申请退出。
<code>{_text(sold["execution_id"])}</code> 按开盘价 {_text(sold["fill_price_usd"])} USD 成交，
持有按 {_text(held["mark_date"])} 收盘价 {_text(held["mark_price_usd"])} USD 估值。</p>
<p>差额 = {_text(buy["shares"])} × ({_text(held["mark_price_usd"])} − {_text(sold["fill_price_usd"])}) USD。</p>
</section>
<section><h2>下一次回放前写下要检验的规则</h2>
<p>在未揭晓的新案例里，先写下什么条件触发退出、什么条件使判断失效、观察到哪一天。
回放后，分别记录是否按规则行动以及成交或期末估值的结果。</p></section>
<footer><h2>独立复算</h2>
<p>解压同一试用包，在解压目录运行 <code>python3.12 -BS -m maintenance.journal.examples.replay_run_demo</code>。
已按固定合成交易日历逐日核对观察窗口。原始证据位于 <code>maintenance/journal/examples/replay_run_demo_inputs/</code>，可核对下列 SHA256。</p>
<dl class="hashes">{evidence}</dl></footer>
</main></body></html>
"""
    return page.encode("utf-8")
