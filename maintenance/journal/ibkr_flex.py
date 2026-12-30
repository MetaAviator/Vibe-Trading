"""Reconcile one day of two local IBKR Activity Flex XML sections, without network access."""

import argparse
import csv
from datetime import datetime
from decimal import Decimal, localcontext
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import sys
from xml.etree import ElementTree as ET

from . import review_trades

PARTS = (
    "brokerExecutionCharge",
    "brokerClearingCharge",
    "thirdPartyExecutionCharge",
    "thirdPartyClearingCharge",
    "thirdPartyRegulatoryCharge",
    "other",
)
SECTIONS = {"Trades": "Trade", "UnbundledCommissionDetails": "UnbundledCommissionDetail"}
LIMIT = 8_000_000


def check(ok, message="unsupported Flex evidence"):
    if not ok:
        raise ValueError(message)


def read(path):
    check(path.is_file() and not path.is_symlink())
    with path.open("rb") as f:
        raw = f.read(LIMIT + 1)
    check(len(raw) <= LIMIT)
    return raw


def digest(raw):
    return sha256(raw).hexdigest()


def encode(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2) + "\n").encode()


def number(text):
    check(isinstance(text, str) and re.fullmatch(r"-?[0-9]{1,12}(?:\.[0-9]{1,8})?", text), "invalid decimal")
    return Decimal(text)


def section(raw, name):
    text = raw.decode("utf-8-sig")
    check(len(raw) <= LIMIT and "<!" not in text and "\x00" not in text)
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        raise ValueError("invalid XML") from None
    check(root.tag == "FlexQueryResponse" and [c.tag for c in root] == ["FlexStatements"])
    statements = root[0]
    check(statements.get("count") == "1" and len(statements) == 1)
    statement = statements[0]
    check(statement.tag == "FlexStatement" and [c.tag for c in statement] == [name])
    day = statement.get("fromDate")
    account = statement.get("accountId")
    check(account and day and day == statement.get("toDate") and re.fullmatch("[0-9]{8}", day))
    check(0 < len(statement[0]) <= 5000)
    rows = {}
    for i, el in enumerate(statement[0], 1):
        row = el.attrib
        tid = row.get("tradeID", "")
        check(el.tag == SECTIONS[name] and not len(el) and re.fullmatch("[A-Za-z0-9][A-Za-z0-9._-]{0,63}", tid))
        check(tid not in rows, f"{name}[{i}] duplicate tradeID, first at {rows.get(tid, (0,))[0]}")
        check(
            row.get("accountId") == account and row.get("currency") == "USD" and row.get("assetCategory") == "STK",
            f"{name}[{i}] scope",
        )
        check(re.fullmatch("[A-Z]{1,12}", row.get("symbol", "")) and row.get("buySell") in ("BUY", "SELL"))
        stamp = row.get("dateTime", "")
        check(re.fullmatch(day + ";[0-9]{6}", stamp))
        try:
            datetime.strptime(stamp, "%Y%m%d;%H%M%S")
        except ValueError:
            raise ValueError(f"{name}[{i}] invalid timestamp") from None
        rows[tid] = (i, row)
    return (account, day), rows


def fee_math(values):
    issues = []
    parsed = {}
    for key in ("ibCommission", "totalCommission", *PARTS):
        try:
            parsed[key] = number(values[key])
        except ValueError:
            issues.append("invalid_" + key)
    delta = {}
    if "ibCommission" in parsed and "totalCommission" in parsed:
        delta["trade_minus_detail"] = format(parsed["ibCommission"] - parsed["totalCommission"], "f")
    if all(k in parsed for k in ("totalCommission", *PARTS)):
        delta["detail_minus_parts"] = format(parsed["totalCommission"] - sum(parsed[k] for k in PARTS), "f")
    issues.extend(k for k, v in delta.items() if Decimal(v))
    return issues, delta


def _normalize_day(trades, fees):
    """Validate paired rows in memory. Position checks belong to the enclosing window."""
    scope, left = section(trades, "Trades")
    other, right = section(fees, "UnbundledCommissionDetails")
    check(scope == other, "account or day mismatch")
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(review_trades._COLUMNS)
    audit = []
    seen = set()
    with localcontext() as ctx:
        ctx.prec = 60
        for tid in dict.fromkeys([*left, *right]):
            i, t = left.get(tid, (None, {}))
            j, f = right.get(tid, (None, {}))
            issues = []
            entry = dict(ref=f"R{len(audit) + 1:04d}", tradeID=tid, trade_row=i, fee_row=j, issues=issues)
            audit.append(entry)
            if not t or not f:
                issues.append("missing_detail" if t else "missing_trade")
                continue
            for field in ("dateTime", "symbol", "buySell"):
                if t[field] != f[field]:
                    issues.append("mismatch_" + field)
            if t.get("levelOfDetail") != "EXECUTION" or t.get("ibCommissionCurrency") != "USD":
                issues.append("unsupported_scope")
            if t.get("transactionType") != "ExchTrade" or t.get("origTradeID", "") not in ("", "0"):
                issues.append("correction_or_nontrade")
            values = {"ibCommission": t.get("ibCommission"), **{k: f.get(k) for k in ("totalCommission", *PARTS)}}
            errors, delta = fee_math(values)
            issues.extend(errors)
            entry.update(fees=values, delta=delta)
            try:
                qty = number(t.get("quantity"))
                price = number(t.get("tradePrice"))
                proceeds = number(t.get("proceeds"))
                if qty != number(f.get("quantity")) or price != number(f.get("price")):
                    issues.append("quantity_or_price")
                if price <= 0 or not qty or (qty > 0) != (t["buySell"] == "BUY") or proceeds != -qty * price:
                    issues.append("gross_or_side")
                if number(t.get("taxes")) != 0 or number(t.get("multiplier")) != 1:
                    issues.append("tax_or_multiplier")
            except ValueError:
                issues.append("invalid_trade_number")
            if issues:
                continue
            stamp = t["dateTime"]
            # A shared second does not establish execution order.
            order = (t["symbol"], stamp)
            if order in seen:
                issues.append("ambiguous_order")
                continue
            seen.add(order)
            entry["csv_line"] = len(audit) + 1
            writer.writerow(
                [
                    tid,
                    datetime.strptime(stamp, "%Y%m%d;%H%M%S").isoformat(" "),
                    t["symbol"],
                    t["buySell"].lower(),
                    format(abs(qty), "f"),
                    format(price, "f"),
                    format(abs(proceeds), "f"),
                    format(-number(t["ibCommission"]), "f"),
                    "USD",
                ]
            )
        report = dict(trades_sha256=digest(trades), fees_sha256=digest(fees), rows=audit, block=None)
        payload = buf.getvalue().encode()
        if any(r["issues"] for r in audit):
            report["block"] = "row_discrepancy"
        return report, payload, scope, left


def reconcile(trades, fees):
    report, payload, _, _ = _normalize_day(trades, fees)
    with localcontext() as ctx:
        ctx.prec = 60
        if not report["block"]:
            try:
                observed = review_trades._check_fills(payload)
            except ValueError:
                report["block"] = "journal_scope"
            else:
                report.update(
                    csv_sha256=digest(payload),
                    fees_usd=format(observed["fees"], "f"),
                    cash_usd=format(observed["sell_gross"] - observed["buy_gross"] - observed["fees"], "f"),
                )
        if report["block"]:
            for r in report["rows"]:
                r.pop("csv_line", None)
            payload = None
        return report, payload


def receipt(report):
    # Share only numeric fee evidence, never source text, account or trade identifiers.
    rows = []
    for row in report["rows"]:
        if "fees" not in row or any(x.startswith("invalid_") for x in row["issues"]):
            rows.append(dict(ref=row["ref"], state="withheld"))
            continue
        errors, delta = fee_math(row["fees"])
        state = "fee_difference" if errors else ("other_issue" if row["issues"] else "matched")
        rows.append(dict(ref=row["ref"], state=state, fees=row["fees"], delta=delta))
    return encode(dict(schema="fee-review-v1", rows=rows, blocked=bool(report["block"])))


def verify_receipt(raw, pin):
    check(digest(raw) == pin, "receipt digest mismatch")
    data = json.loads(raw)
    check(type(data) is dict and set(data) == {"schema", "rows", "blocked"} and data["schema"] == "fee-review-v1")
    check(type(data["blocked"]) is bool and isinstance(data["rows"], list) and 0 < len(data["rows"]) <= 10000)
    for i, row in enumerate(data["rows"], 1):
        check(isinstance(row, dict) and row.get("ref") == f"R{i:04d}")
        if row.get("state") == "withheld":
            check(data["blocked"] and set(row) == {"ref", "state"})
            continue
        check(set(row) == {"ref", "state", "fees", "delta"} and isinstance(row["fees"], dict))
        check(set(row["fees"]) == {"ibCommission", "totalCommission", *PARTS})
        errors, delta = fee_math(row["fees"])
        check(not any(x.startswith("invalid_") for x in errors) and row["delta"] == delta)
        allowed = ("fee_difference",) if errors else ("matched", "other_issue")
        check(row["state"] in allowed and (data["blocked"] or row["state"] == "matched"))
    check(encode(data) == raw)
    return len(data["rows"])


def export(trades, fees, dest):
    report, payload = reconcile(trades, fees)
    redacted = receipt(report)
    verify_receipt(redacted, digest(redacted))
    dest.mkdir(mode=0o700, parents=True, exist_ok=False)
    owner = dest / "private"
    owner.mkdir(mode=0o700)
    (owner / "trace.json").write_bytes(encode(report))
    if payload:
        (owner / "trades.csv").write_bytes(payload)
    (dest / "fees.json").write_bytes(redacted)
    return dict(blocked=bool(report["block"]), rows=len(report["rows"]), receipt_sha256=digest(redacted))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    build = sub.add_parser("review")
    for name in ("trades", "fees", "dest"):
        build.add_argument(name, type=Path)
    verify = sub.add_parser("verify")
    verify.add_argument("receipt", type=Path)
    verify.add_argument("sha256")
    args = p.parse_args()
    try:
        if args.command == "verify":
            raw = read(args.receipt)
            count = verify_receipt(raw, args.sha256)
            blocked = json.loads(raw)["blocked"]
            print(json.dumps(dict(fee_rows_checked=count, blocked=blocked)))
            return 1 if blocked else 0
        result = export(read(args.trades), read(args.fees), args.dest)
        print(json.dumps(result))
        return 1 if result["blocked"] else 0
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        reason = str(exc) if type(exc) is ValueError else "invalid input or output"
        print("Flex review failed", reason, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
