"""Offline owner review of three synthetic pilots against one frozen composite."""

import argparse
from html import escape
import json
from pathlib import Path
import sqlite3
import sys

from . import combined_btc as btc
from ..btc_reconcile import require
from ..review_bundle import _read_bounded
from ..strategy_card import digest, encode

PIN = "381f78b6d943913c8c48b16a01e449a67c4f37b3afe99fe4a3619a6861c81622"
BTC = "evidence/"
STRESS = BTC + "baseline/"
WORLD = STRESS + "baseline/"
P3 = WORLD + "baseline/"


def review(root, parent):
    require(parent["btc_sha256"] == PIN)

    def load(path):
        raw = _read_bounded(root / path)
        require(digest(raw) == parent["files"][path.removeprefix(BTC)])
        return json.loads(raw)

    market = load(P3 + "index/market.json")
    prior = load(P3 + "trace.json")
    macro = load(WORLD + "trace.json")
    chain = load(BTC + "trace.json")
    stress = load(STRESS + "trace.json")
    result = load(STRESS + "result.json")
    fills = {}
    for i, row in enumerate(market["fills"]):
        key = row["id"]
        source = prior["fills"][key]
        events = {}
        for case, trace in macro.items():
            item = trace["fills"][key]
            require(item["version"] == source["version"] and item["at"] == row["executed_at"])
            require(WORLD + item["original"] == P3 + "index.html#trade-" + key)
            events[case] = item
        fills[key] = dict(
            row=f"/fills/{i}",
            symbol=row["trade"]["symbol"],
            source=source,
            world=events,
            btc_template=None,
        )
    for case, trace in chain.items():
        report = load(BTC + trace["report"])
        require(trace["valid"] == (case == "index") == (report["verified_sat"] is not None))
        trace["verified_sat"] = report["verified_sat"]
        for tid, entry in trace["entries"].items():
            key = "orbit-" + tid
            require(BTC + entry["template"] == P3 + "index.html#trade-" + key)
            require(BTC + entry["statement"] == P3 + fills[key]["source"]["statement"])
            fills[key]["btc_template"] = tid
    checks = 0
    for name, case in stress["cases"].items():
        snapshot = load(STRESS + case["input"])
        require(snapshot["portfolio_id"] == "core" and snapshot["account_id"] == market["scope"]["account"])
        checks += len(case["rules"])
    for path in stress["paths"].values():
        record = load(STRESS + path["record"])
        require(len(record["estimates"]) == 10)
        path["checks"] = {
            case: [f"{path['record'][:-5]}.html#check-{step + 1}-{case}-0" for step in range(10)]
            for case in stress["cases"]
        }
    return dict(
        baseline_sha256=PIN,
        batch_sha256=prior["batch_sha256"],
        net=market["combined"]["net"],
        roots=dict(p3=P3, world=WORLD, stress=STRESS, btc=BTC),
        fills=fills,
        world={k: {a: b for a, b in v.items() if a != "fills"} for k, v in macro.items()},
        stress=dict(
            **stress, decision=result["decision"], gates=result["gates"], check_count=checks * 10 * len(stress["paths"])
        ),
        btc=chain,
    )


def link(url, label):
    return f'<a href="{escape(url)}">{escape(str(label))}</a> '


def render(data):
    out = [
        """<!doctype html><html lang="zh"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';base-uri 'none'">
<title>三项模拟试点 · 组合复核</title>
<style>
body{margin:auto;max-width:64rem;padding:1rem;color:#172f38;background:#f4f7f6;font:16px/1.65 system-ui;overflow-wrap:anywhere}
nav,article{background:white;border:1px solid #cededb;border-radius:12px;padding:1rem;margin:.8rem 0}
a{color:#005e70;display:inline-block;padding:.2rem .35rem;max-width:95%}
h2{margin-top:2rem}h3{margin:0}summary{cursor:pointer;color:#075568;padding:.45rem 0}
details{border-top:1px solid #dbe6e4}strong{color:#88360c}
</style><main id="top"><h1>组合复核 · 三项模拟试点</h1>
<nav><a href="#fills">逐笔成交</a> <a href="#world">宏观报告</a>
<a href="#stress">压力路径</a> <a href="#btc">双节点对账</a> <a href="trace.json">机器索引</a></nav>"""
    ]
    add = out.append
    add(
        link(P3 + "index.html", "P3 九场景")
        + f"原组合净额 {data['net']} USD。宏观事件仅作时点背景。压力估值和 BTC 模拟账本均不计入收益。"
    )
    add('<h2 id="fills">成交与当时可见的 World Monitor 证据</h2>')
    for key, fill in data["fills"].items():
        source = fill["source"]
        add(f'<article id="{key}"><h3>{key} · {fill["symbol"]} · 版本 {source["version"]}</h3>')
        add(
            link(P3 + "index.html#trade-" + key, "原成交")
            + link(P3 + source["statement"], "结单")
            + link(P3 + source["proof"], "授权证据")
        )
        tid = fill["btc_template"]
        add(link("#btc-" + tid, "BTC 模板 " + tid) if tid else "无 BTC 模板")
        for case, item in fill["world"].items():
            add(
                "<div>"
                + link(WORLD + item["fill"], case)
                + " ".join(link(WORLD + v["source"], k) for k, v in item["events"].items())
            )
            add("<strong>" + escape(str(item["gaps"]) if item["gaps"] else "") + "</strong></div>")
        add("</article>")
    add('<h2 id="world">World Monitor · 报告截止时点</h2>')
    for case, item in data["world"].items():
        add("<article>" + link(WORLD + item["archive"], case + " 原始样例"))
        for key, label in (("brief", "简报"), ("market", "市场")):
            add(link(WORLD + item[key]["link"], label + " " + item[key]["at"]))
        add("</article>")
    s = data["stress"]
    add(f'<h2 id="stress">Kronos · {s["check_count"]:,} 次组合检查</h2>')
    add(
        link(STRESS + "index.html", "三组对照")
        + "合成路径重放，按 core 组合规则追溯，不对应单笔成交。仅供离线研究，结论 "
        + s["decision"]
        + "。"
    )
    for key, route in s["paths"].items():
        ex = route["execution"]
        add(f'<details id="{key}"><summary>{key} · {ex["status"]} · 新超限类别 {len(route["risk"])}</summary>')
        add(
            link(STRESS + route["source"], "路径来源")
            + link(STRESS + ex["link"], "执行条件")
            + link(STRESS + route["record"], "逐项结果")
        )
        for case, steps in route["checks"].items():
            add(
                "<div>"
                + link(STRESS + s["cases"][case]["input"], case)
                + "".join(link(STRESS + url, f"第{i}步") for i, url in enumerate(steps, 1))
                + "</div>"
            )
        add("</details>")
    add(
        '<h2 id="btc">Bitcoin Core · 只读模拟对账</h2><p>仅借用 Orbit 三笔成交作模板。没有真实节点或链上归属证明。余额单位为聪。</p>'
    )
    for case, item in sorted(data["btc"].items(), key=lambda p: p[0] != "index"):
        state = str(item["verified_sat"]) + " 聪" if item["valid"] else "待核对 · " + ", ".join(item["issues"])
        add("<article><h3>" + link(BTC + item["balance"], case) + escape(state) + "</h3>")
        for tid, entry in item["entries"].items():
            anchor = f' id="btc-{tid}"' if case == "index" else ""
            add(f"<div{anchor}>" + link("#orbit-" + tid, "模板 " + tid) + link(BTC + case + ".html#tx-" + tid, "账本"))
            for node, ref in entry["nodes"].items():
                add(link(BTC + ref["link"], "节点 " + node))
            add("</div>")
        add("</article>")
    add('<a href="#top">回到目录</a></main></html>')
    return "\n".join(out).encode()


def run(root: Path, verify=False):
    if verify:
        require(not root.is_symlink() and not (root / "evidence").is_symlink())
        parent = btc.verify(root / "evidence")
    else:
        root.mkdir(mode=0o700, parents=True, exist_ok=False)
        parent = btc.trial(root / "evidence")
    data = review(root, parent)
    files = {BTC + k: v for k, v in parent["files"].items()}
    for name, raw in {"trace.json": encode(data), "index.html": render(data)}.items():
        path = root / name
        if not verify:
            with path.open("xb") as out:
                out.write(raw)
        require(not path.is_symlink() and path.is_file() and _read_bounded(path) == raw)
        files[name] = digest(raw)
    require({p.name for p in root.iterdir()} == {"index.html", "trace.json", "evidence"})
    return dict(pilots_sha256=digest(encode(files)), files=files)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    try:
        print(json.dumps(run(args.directory, args.verify), indent=2))
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        sys.exit(f"Pilot review failed: {error}")
