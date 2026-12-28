"""Fixed, entirely synthetic UNRATE vintages for the paper book and three venues."""

import argparse
from base64 import b64encode
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import brief_receipt, cross_market_receipt, preference_store, world_monitor
from ..cross_market import _compare
from ..strategy_card import digest, encode
from ..trader_brief import build
from .cross_market_trial import sample as market
from .portfolio_trial import AS_OF, snapshot
from .scope_trial import _demo

CASES = dict(
    normal="正常",
    duplicate="重复",
    revision="修订",
    late="迟到",
    limit="限流",
    offline="断网重放",
    unknown="时间未知",
    partial="历史缺月",
)
MONTH = "2025-12"


def sample(case):
    def response(at, value):
        series = dict(
            seriesId="UNRATE",
            title="Unemployment Rate",
            units="Percent",
            frequency="Monthly",
            observations=[dict(date=MONTH + "-01", value=value)],
        )
        return dict(status=200, at=at, body=encode(dict(series=series)).decode())

    if case not in CASES:
        raise ValueError("unknown fixture")
    first = dict(
        month=MONTH,
        source="fixture:bls",
        locator="headline",
        value=5.1,
        occurred_at="2026-01-05T13:29:00Z",
        published_at="2026-01-05T13:30:00Z",
        obtained_at="2026-01-05T13:30:02Z",
    )
    attempts = [response("2026-01-05T13:31:00Z", 5.1)]
    releases = [first]
    if case == "duplicate":
        attempts.append(response("2026-01-05T13:32:00Z", 5.1))
    if case == "revision":
        releases.append(
            first
            | dict(
                value=5.2,
                locator="Table A",
                occurred_at="2026-01-06T13:29:00Z",
                published_at="2026-01-06T13:30:00Z",
                obtained_at="2026-01-06T13:30:01Z",
            )
        )
        attempts.append(response("2026-01-06T13:31:00Z", 5.2))
    if case == "late":
        attempts[0]["at"] = "2026-01-05T15:00:01Z"
    if case == "limit":
        attempts = [dict(at="2026-01-05T13:31:00Z", status=429, retry_after=120)]
    if case == "offline":
        attempts.append(dict(at="2026-01-05T14:00:00Z", status="offline"))
    if case == "unknown":
        first["occurred_at"] = None
    return dict(
        schema=world_monitor.SCHEMA,
        mode="synthetic",
        query=world_monitor.QUERY,
        start="2025-11" if case == "partial" else MONTH,
        end=MONTH,
        attempts=attempts,
        releases=releases,
    )


def linked_count(report):
    return sum(any(e.startswith("wm-") for e in f["context"]["events"]) for f in report["fills"])


def case_card(key, label, view, report):
    result = "、".join(e["detail"] for e in view["events"].values()) or "无可用观测"
    return f"""<article id="case-{key}"><b>{label}</b><p>{result}</p>
            简报覆盖 {len(view["events"])}/{len(view["months"])} 个月　·　成交关联 {linked_count(report)}/{len(report["fills"])}
            <div class="refs"><a href="{key}-brief.html#macro">交易员简报</a>
            <a href="{key}-market.html#trades">逐笔关联</a><a href="{key}-market.html#macro">期末核对</a>
            <a href="{key}.json">模拟原件</a><a href="{key}.sha256">SHA256</a></div></article>"""


def _index(rows, *, integrated=False):
    css = Path(__file__).resolve().parents[1].joinpath("portfolio_receipt.css").read_text(encoding="utf-8")
    css += "main{overflow-wrap:anywhere}.grid{margin-top:18px}article b{font-size:19px}article p{margin:6px 0}"
    style = b64encode(sha256(css.encode()).digest()).decode()
    nav = ""
    if integrated:
        nav = """<nav><a href="#case-revision">查看修订</a><a href="baseline/index.html">原组合与版本证据</a>
        <a href="trace.json">逐笔索引 JSON</a></nav>"""
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{style}'; base-uri 'none'; form-action 'none'">
    <title>失业率发布复核 · Rix Journal</title><style>{css}</style><main>
    <header><div>RIX JOURNAL　/　P3　·　WORLD MONITOR　/　UNRATE</div>
    <h1>美国失业率发布复核</h1>只读合成演练　·　全部数值与时间均为模拟　·　UTC</header>
    <p>先看修订。1 月 5 日成交引用初值，6 日取得新版后才改用修订值。简报按 1 月 30 日截止时点独立核对。
    宏观事件只提供背景，不参与风控、收益计算或归因。</p>
    {nav}<div class="grid">{"".join(rows)}</div>
    <footer>“关联”统计有可见宏观证据的成交。原件含整段模拟历史，仅供事后复核。</footer></main></html>""".encode()


def trial(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    samples = Path(__file__).parent
    rows = []
    with TemporaryDirectory() as tmp:
        ledger = _demo(Path(tmp) / "desk", "identity")
        store = Path(tmp) / "memory"
        preference_store.initialize(store)
        preference_store.change(
            store,
            "paper-01",
            "add",
            revision=0,
            entry="single",
            kind="max_symbol_pct",
            pct=25,
            source="declared-1",
            at="2026-01-30T14:45:00Z",
        )
        for key, label in CASES.items():
            raw = encode(sample(key))
            (root / f"{key}.json").write_bytes(raw)
            pin = digest(raw)
            (root / f"{key}.sha256").write_bytes((pin + "\n").encode("ascii"))
            archive = world_monitor.load(root / f"{key}.json", pin)
            brief = build(
                store,
                "paper-01",
                encode(snapshot("index")),
                (samples / "strategy_fills.csv").read_bytes(),
                (samples / "strategy_allocations.json").read_bytes(),
                as_of=AS_OF,
                opening_flat=True,
                macro=archive,
            )
            report = _compare(ledger, market("index"), macro=archive)
            pages = dict(
                index="全部场景",
                **{key + "-brief": "交易员简报", key + "-market": "逐笔关联"},
            )
            for suffix, data, render in [
                ("brief", brief, brief_receipt.render),
                ("market", report, cross_market_receipt.render),
            ]:
                name = f"{key}-{suffix}"
                (root / f"{name}.json").write_bytes(encode(data) + b"\n")
                (root / f"{name}.html").write_bytes(render(data, name, pages, archive=key))
            rows.append(case_card(key, label, brief["macro"], report))
            print(key, linked_count(report), brief["macro"]["gaps"])
    (root / "index.html").write_bytes(_index(rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    trial(parser.parse_args().directory)
