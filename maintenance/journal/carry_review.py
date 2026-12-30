"""Replay an explicit window of daily trade-date statements and Flex pairs offline."""

import argparse
from decimal import Decimal, localcontext
from fractions import Fraction
from html import escape
from pathlib import Path
import re
import sys

from . import ibkr_flex as flex
from . import review_trades as journal
from .ibkr_flex import check, digest, encode, number
from .statement_review import parse_statement

INPUTS = ("trades.xml", "fees.xml", "statement.json")


def boundary(snapshot, cash, positions):
    """Return observed minus running balances, including absent zero quantities."""
    delta = {}
    if number(snapshot["cash"]) != cash:
        delta["cash"] = str(number(snapshot["cash"]) - cash)
    actual = snapshot["positions"]
    for symbol in sorted(actual.keys() | positions.keys()):
        if symbol not in actual or symbol not in positions:
            delta[symbol] = "missing" if symbol not in actual else "unexpected"
        elif number(actual[symbol]) != positions[symbol]:
            delta[symbol] = str(number(actual[symbol]) - positions[symbol])
    return delta


def _fifo(payload):
    fills = journal._check_fills(payload)["fills"]
    pairs = []
    for match in journal._match_fills(fills):
        buy, sell = match.buy, match.sell
        paid, charged = match.allocated_fees()
        net = (Fraction(sell.price) - Fraction(buy.price)) * match.quantity - paid - charged
        pairs.append(
            dict(
                buy=buy.identity,
                sell=sell.identity,
                quantity=str(match.quantity),
                buy_fee=str(paid),
                sell_fee=str(charged),
                net_exact=str(net),
                net_cents=match.net_cents(),
            )
        )
    return pairs


def compare(folder, days):
    check(2 <= len(days) <= 31 and all(re.fullmatch("[0-9]{8}", d) for d in days))
    check(list(days) == sorted(set(days)), "days must be unique and ordered")
    check(not folder.is_symlink() and {p.name for p in folder.iterdir()} == set(days), "unexpected or missing day")
    result = dict(days={}, issues=[], verified=None, pairs=[])
    symbols = set()
    seen = set()
    records = []
    chunks = []
    for day in days:
        path = folder / day
        check(not path.is_symlink() and {p.name for p in path.iterdir()} == set(INPUTS))
        trades, fees, statement = [flex.read(path / name) for name in INPUTS]
        report, part, scope, source = flex._normalize_day(trades, fees)
        if not records:
            account = scope[0]
        check(scope == (account, day), "account or date mismatch")
        doc, index = parse_statement(statement, scope)
        check(not seen.intersection(source), "duplicate execution across days")
        seen.update(source)
        check(len(seen) <= 5000)
        symbols.update(row["symbol"] for _, row in source.values())
        audit = dict(flex=report, statement_sha256=digest(statement), issues=[], entries=[])
        result["days"][day] = audit
        if report["block"]:
            audit["issues"].append("flex_blocked")
            result["issues"].append(day)
        for ref in report["rows"]:
            ref.pop("csv_line", None)
        chunks.append(part if not records else part.split(b"\n", 1)[1])
        records.append((day, source, doc, index, audit))
    if result["issues"]:
        return result, None
    with localcontext() as ctx:
        ctx.prec = 60
        opening = cash = number(records[0][2]["opening"]["cash"])
        positions = dict.fromkeys(sorted(symbols), Decimal(0))
        total_fee = Decimal(0)
        for day, source, doc, index, audit in records:
            issues = audit["issues"]
            audit["opening_delta"] = boundary(doc["opening"], cash, positions)
            if audit["opening_delta"]:
                issues.append("opening")
            if number(doc["other_cash"]):
                issues.append("non_trade_cash")
            ordered = sorted(source, key=lambda tid: source[tid][1]["dateTime"])
            if list(index) != ordered or len({r["dateTime"] for _, r in source.values()}) != len(source):
                issues.append("sequence")
            for tid in dict.fromkeys([*ordered, *index]):
                n, row = index.get(tid, (None, None))
                errors = []
                entry = dict(id=tid, statement=f"/entries/{n}" if row else None, issues=errors)
                audit["entries"].append(entry)
                if tid not in source:
                    errors.append("missing_flex")
                    continue
                ordinal, trade = source[tid]
                entry["ref"] = audit["flex"]["rows"][ordinal - 1]["ref"]
                symbol = trade["symbol"]
                qty = number(trade["quantity"])
                gross = number(trade["proceeds"])
                fee = -number(trade["ibCommission"])
                total_fee += fee
                cash += gross - fee
                positions[symbol] += qty
                if positions[symbol] < 0:
                    errors.append("short")
                expected = dict(
                    quantity=qty, gross=gross, fee=fee, net=gross - fee, cash=cash, position=positions[symbol]
                )
                entry["expected"] = {k: format(v, "f") for k, v in expected.items()}
                if row is None:
                    errors.append("missing_statement")
                    continue
                if row["symbol"] != symbol or row["at"] != trade["dateTime"]:
                    errors.append("identity")
                errors.extend(k for k, v in expected.items() if number(row[k]) != v)
            if any(e["issues"] for e in audit["entries"]):
                issues.append("entries")
            audit["closing_delta"] = boundary(doc["closing"], cash, positions)
            if audit["closing_delta"]:
                issues.append("closing")
            audit["computed_close"] = dict(
                cash=format(cash, "f"), positions={k: format(v, "f") for k, v in positions.items()}
            )
            if issues:
                result["issues"].append(day)
        if any(positions.values()):
            result["issues"].append("open_end")
        if result["issues"]:
            return result, None
        payload = b"".join(chunks)
        pairs = _fifo(payload)
        check(sum(Fraction(p["net_exact"]) for p in pairs) == Fraction(cash - opening), "cash vs FIFO")
        line = 2
        for audit in result["days"].values():
            for ref in audit["flex"]["rows"]:
                ref["window_line"] = line
                line += 1
        result["pairs"] = pairs
        result["verified"] = dict(
            opening=str(opening),
            closing=str(cash),
            net=str(cash - opening),
            fees=str(total_fee),
            csv_sha256=digest(payload),
        )
        return result, payload


def render(result):
    out = [
        """<!doctype html><html lang="zh"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';base-uri 'none'">
<title>跨日复核</title><style>
body{font:16px/1.6 system-ui;max-width:54rem;margin:auto;padding:1rem;color:#173843;background:#f2f6f6;overflow-wrap:anywhere}
section{background:white;padding:1rem;margin:1rem 0;border-left:4px solid #187d70}
article{padding:.65rem 0;border-top:1px solid #dae4e5}article:target{background:#fff2c7}
a{color:#07566b}strong{color:#a03611}h2{margin:0}
</style><main><h1>跨日复核 · USD</h1>本机私有 · 交易日口径，未核实交收。 <a href="trace.json">逐笔索引</a>"""
    ]
    v = result["verified"]
    if v:
        out.append(
            f'<p>现金 {v["opening"]} → {v["closing"]} · 净变动 {v["net"]} · 费用 {v["fees"]} <a href="trades.csv">成交 CSV</a></p>'
        )
    else:
        out.append("<p><strong>待复核，未导出成交或 FIFO · " + escape(", ".join(result["issues"])) + "</strong></p>")
    for day, audit in result["days"].items():
        out.append(f'<section id="day-{day}"><h2>{day}</h2>')
        if "computed_close" not in audit:
            out.append("成交或佣金存在缺口，整段暂停复核。请查看逐笔索引。</section>")
            continue
        close = audit["computed_close"]
        out.append(f"<p>复算期末现金 {close['cash']} · 持仓 " + escape(str(close["positions"])) + "</p>")
        if audit["issues"]:
            out.append(
                "<strong>"
                + escape(", ".join(audit["issues"]))
                + " · 期初差额 "
                + escape(str(audit["opening_delta"]))
                + " · 期末差额 "
                + escape(str(audit["closing_delta"]))
                + "</strong>"
            )
        refs = {r["ref"]: r for r in audit["flex"]["rows"]}
        for row in audit["entries"]:
            ref = refs.get(row.get("ref"), {})
            title = escape(row["id"])
            anchor = f"trade-{title}" if ref else f"orphan-{day}-{title}"
            out.append(
                f'<article id="{anchor}"><b>{title}</b> · 成交 #{ref.get("trade_row", "—")} · 佣金 #{ref.get("fee_row", "—")} · 结单 {row["statement"] or "—"}'
            )
            if row["issues"]:
                out.append("<strong>" + escape(", ".join(row["issues"])) + "</strong>")
            out.append("</article>")
        out.append("</section>")
    if v:
        out.append("<h2>FIFO 配对 · 费用按数量分摊</h2>")
        for p in result["pairs"]:
            out.append(
                f'<p><a href="#trade-{p["buy"]}">{p["buy"]}</a> → <a href="#trade-{p["sell"]}">{p["sell"]}</a> · 数量 {p["quantity"]} · 净额 {Decimal(p["net_cents"]) / 100:.2f}</p>'
            )
    return "\n".join(out + ["</main></html>"]).encode()


def review(folder, days, dest, verify=False):
    result, payload = compare(folder, days)
    files = {"trace.json": encode(result), "index.html": render(result)}
    if payload:
        files["trades.csv"] = payload
    check(all(len(data) <= flex.LIMIT for data in files.values()), "review too large")
    if verify:
        check(not dest.is_symlink() and {p.name for p in dest.iterdir()} == files.keys())
        for name, data in files.items():
            check(flex.read(dest / name) == data)
    else:
        check(folder.resolve() not in dest.resolve().parents)
        dest.mkdir(mode=0o700, parents=True, exist_ok=False)
        for name, data in files.items():
            with (dest / name).open("xb") as out:
                out.write(data)
    return bool(payload)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--days", nargs="+", required=True)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    try:
        matched = review(args.folder, args.days, args.dest, args.verify)
    except (ValueError, OSError, TypeError, RecursionError) as exc:
        print(str(exc) if type(exc) is ValueError else "Invalid evidence, output or replay mismatch", file=sys.stderr)
        sys.exit(2)
    print("matched" if matched else "blocked")
    sys.exit(0 if matched else 1)
