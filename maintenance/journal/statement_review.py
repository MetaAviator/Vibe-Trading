"""Compare a separate trade-date statement with a daily Flex pair, entirely offline."""

import argparse
from decimal import Decimal, localcontext
from html import escape
import json
from pathlib import Path
import re
import sys

from . import ibkr_flex as flex
from .ibkr_flex import check, digest, encode, number
from .review_trades import _unique_object, _reject_json_constant


def parse_statement(raw, scope):
    doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_reject_json_constant)
    check(
        isinstance(doc, dict)
        and set(doc) == {"schema", "account", "day", "currency", "opening", "closing", "other_cash", "entries"},
        "statement columns",
    )
    check(
        doc["schema"] == "trade-date-v1" and doc["currency"] == "USD" and (doc["account"], doc["day"]) == scope,
        "statement scope",
    )
    number(doc["other_cash"])
    for edge in ("opening", "closing"):
        snap = doc[edge]
        check(isinstance(snap, dict) and set(snap) == {"cash", "positions"} and isinstance(snap["positions"], dict))
        number(snap["cash"])
        for symbol, value in snap["positions"].items():
            check(re.fullmatch("[A-Z]{1,12}", symbol))
            number(value)
    entries = doc["entries"]
    check(isinstance(entries, list) and 0 < len(entries) <= 5000)
    index = {}
    for i, row in enumerate(entries):
        check(
            isinstance(row, dict)
            and set(row) == {"id", "symbol", "at", "quantity", "gross", "fee", "net", "cash", "position"}
        )
        tid = row["id"]
        check(
            isinstance(tid, str) and re.fullmatch("[A-Za-z0-9][A-Za-z0-9._-]{0,63}", tid) and tid not in index,
            "invalid or duplicate statement ID",
        )
        check(isinstance(row["symbol"], str) and re.fullmatch("[A-Z]{1,12}", row["symbol"]))
        check(isinstance(row["at"], str) and re.fullmatch(scope[1] + ";[0-9]{6}", row["at"]))
        for key in ("quantity", "gross", "fee", "net", "cash", "position"):
            number(row[key])
        index[tid] = (i, row)
    return doc, index


def compare(trades, fees, statement):
    upstream, payload = flex.reconcile(trades, fees)
    scope, source = flex.section(trades, "Trades")
    doc, index = parse_statement(statement, scope)
    issues = []
    result = dict(flex=upstream, statement_sha256=digest(statement), issues=issues, entries=[], verified=None)
    if payload is None:
        issues.append("flex_blocked")
        return result, None
    refs = {r["tradeID"]: r for r in upstream["rows"]}
    symbols = {row["symbol"] for _, row in source.values()}
    for edge in ("opening", "closing"):
        positions = doc[edge]["positions"]
        if set(positions) != symbols:
            issues.append(edge + "_coverage")
        if any(number(v) for v in positions.values()):
            issues.append(edge + "_not_flat")
    if number(doc["other_cash"]):
        issues.append("non_trade_cash")
    # Require a unique order before comparing the running account cash.
    ordered = sorted(source, key=lambda tid: source[tid][1]["dateTime"])
    if len({row["dateTime"] for _, row in source.values()}) != len(source):
        issues.append("ambiguous_time")
    if list(index) != ordered:
        issues.append("statement_sequence")
    cash = number(doc["opening"]["cash"])
    holdings = dict.fromkeys(symbols, Decimal(0))
    with localcontext() as ctx:
        ctx.prec = 60
        for tid in dict.fromkeys([*ordered, *index]):
            ref = refs.get(tid)
            n, row = index.get(tid, (None, None))
            errors = []
            item = dict(
                id=tid,
                ref=ref["ref"] if ref else None,
                statement_pointer=f"/entries/{n}" if row else None,
                issues=errors,
                delta={},
            )
            result["entries"].append(item)
            if not ref:
                errors.append("missing_flex")
                continue
            trade = source[tid][1]
            symbol = trade["symbol"]
            qty = number(trade["quantity"])
            gross = -qty * number(trade["tradePrice"])
            fee = -number(trade["ibCommission"])
            cash += gross - fee
            holdings[symbol] += qty
            values = dict(quantity=qty, gross=gross, fee=fee, net=gross - fee, cash=cash, position=holdings[symbol])
            item["expected"] = {k: format(v, "f") for k, v in values.items()}
            if row is None:
                errors.append("missing_statement")
                continue
            for key, expected in (("symbol", symbol), ("at", trade["dateTime"])):
                if row[key] != expected:
                    errors.append(key)
            for key, expected in values.items():
                delta = number(row[key]) - expected
                if delta:
                    errors.append(key)
                    item["delta"][key] = format(delta, "f")
        result["closing_delta"] = format(number(doc["closing"]["cash"]) - cash, "f")
        if Decimal(result["closing_delta"]):
            issues.append("closing_cash")
        if any(r["issues"] for r in result["entries"]):
            issues.append("entry_difference")
        if not issues:
            result["verified"] = dict(
                opening=doc["opening"]["cash"],
                closing=doc["closing"]["cash"],
                net=upstream["cash_usd"],
                fees=upstream["fees_usd"],
                currency="USD",
            )
    return result, payload if result["verified"] else None


def render(result):
    verified = result["verified"]
    out = [
        """<!doctype html><html lang="zh"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';base-uri 'none'">
<title>交易日结单复核</title><style>
body{font:16px/1.65 system-ui;color:#183442;background:#f5f8f8;margin:auto;max-width:56rem;padding:1rem;overflow-wrap:anywhere}
article{background:white;border-left:4px solid #11786f;padding:1rem;margin:1rem 0}
.bad{border-color:#ae4311;color:#802c08}h2{font-size:1.1rem;margin:0}a{color:#07556c}
</style><main><h1>交易日结单复核</h1>本机私有 · USD · 交易日口径，未核实交收或资金可用性。"""
    ]
    if verified:
        out.append(
            f'<p>一致 · 期初 {verified["opening"]} → 期末 {verified["closing"]} · 净变动 {verified["net"]} · 费用 {verified["fees"]}</p><a href="trades.csv">规范化成交</a>'
        )
    else:
        out.append('<p class="bad">待复核，未导出成交 · ' + escape(", ".join(result["issues"])) + "</p>")
    out.append('<p><a href="trace.json">来源摘要与逐项差额</a> · 差额为结单减去成交复算值。</p>')
    if "closing_delta" in result:
        out.append("期末现金差额 " + result["closing_delta"])
    refs = {r["ref"]: r for r in result["flex"]["rows"]}
    for row in result["entries"] or result["flex"]["rows"]:
        ref = refs.get(row["ref"], {})
        title = row.get("id") or row.get("tradeID")
        issues = ", ".join(row["issues"])
        style = "bad" if issues else "ok"
        label = issues or ("逐项一致" if "expected" in row else "结单未核对")
        out.append(f'<article class="{style}" id="trade-{escape(title)}"><h2>{escape(title)} · {escape(label)}</h2>')
        out.append(
            f"成交 #{ref.get('trade_row') or '—'} · 佣金 #{ref.get('fee_row') or '—'} · 结单 {row.get('statement_pointer') or '—'}"
        )
        if "expected" in row:
            e = row["expected"]
            out.append(f"<div>复算净变动 {e['net']} · 现金 {e['cash']} · 该标的持仓 {e['position']}</div>")
        if row.get("delta"):
            out.append(escape(str(row["delta"])))
        out.append("</article>")
    return "\n".join(out + ["</main></html>"]).encode()


def review(trades, fees, statement, dest, verify=False):
    result, payload = compare(trades, fees, statement)
    files = {"trace.json": encode(result), "index.html": render(result)}
    if payload:
        files["trades.csv"] = payload
    if verify:
        check(not dest.is_symlink() and {p.name for p in dest.iterdir()} == files.keys(), "unexpected review contents")
        for name, data in files.items():
            check(flex.read(dest / name) == data, "review differs from replay")
    else:
        dest.mkdir(mode=0o700, parents=True, exist_ok=False)
        for name, data in files.items():
            with (dest / name).open("xb") as handle:
                handle.write(data)
    return dict(matched=bool(payload), files={k: digest(v) for k, v in files.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("trades", "fees", "statement", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    try:
        summary = review(
            flex.read(args.trades), flex.read(args.fees), flex.read(args.statement), args.output, args.verify
        )
    except (ValueError, TypeError, RecursionError, OSError):
        print("Invalid evidence, destination or replay mismatch", file=sys.stderr)
        return 2
    print(json.dumps(summary, sort_keys=True))
    return 0 if summary["matched"] else 1


if __name__ == "__main__":
    sys.exit(main())
