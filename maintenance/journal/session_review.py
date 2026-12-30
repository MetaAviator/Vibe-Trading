"""Gate a synthetic overnight review on a separately pinned calendar and daily counts."""

import argparse
from datetime import datetime, timedelta
from decimal import Decimal
from html import escape
import json
from pathlib import Path
import re
import sys

from . import carry_review as carry
from .ibkr_flex import check, digest, encode, number, read, LIMIT
from .review_trades import _unique_object, _reject_json_constant


def decode(raw):
    obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_reject_json_constant)
    check(isinstance(obj, dict))
    return obj


def schedule(raw, pin):
    check(digest(raw) == pin, "schedule digest mismatch")
    doc = decode(raw)
    check(
        set(doc) == {"schema", "account", "start", "end", "calendar", "counts"}
        and doc["schema"] == "synthetic-sessions-v1"
    )
    check(isinstance(doc["account"], str) and doc["account"].strip())
    rows = doc["calendar"]
    counts = doc["counts"]
    check(isinstance(rows, list) and 2 <= len(rows) <= 31 and isinstance(counts, dict))
    for edge in ("start", "end"):
        check(isinstance(doc[edge], str) and re.fullmatch("[0-9]{8}", doc[edge]))
    start = datetime.strptime(doc["start"], "%Y%m%d")
    sessions = {}
    for i, row in enumerate(rows):
        check(isinstance(row, dict) and set(row) == {"day", "open", "close"})
        day = row["day"]
        check(day == (start + timedelta(days=i)).strftime("%Y%m%d"), "calendar gap or duplicate")
        if row["open"] is None:
            check(row["close"] is None and day not in counts)
            status = "closed"
        else:
            for key in ("open", "close"):
                value = row[key]
                check(isinstance(value, str) and re.fullmatch("[0-9]{6}", value))
                datetime.strptime(value, "%H%M%S")
            check(row["open"] < row["close"])
            check(type(counts.get(day)) is int and 0 <= counts[day] <= 5000)
            status = "active" if counts[day] else "quiet"
        sessions[day] = dict(
            status=status,
            open=row["open"],
            close=row["close"],
            expected=counts.get(day),
            calendar=f"/calendar/{i}",
            issues=[],
        )
    check(day == doc["end"] and set(counts) == {d for d, v in sessions.items() if v["status"] != "closed"})
    check(sum(n > 0 for n in counts.values()) >= 2)
    return doc, sessions


def quiet_day(raw, account, day, cash, positions, info):
    doc = decode(raw)
    check(set(doc) == {"account", "day", "currency", "entries", "other_cash", "opening", "closing"})
    check(doc["account"] == account and doc["day"] == day and doc["currency"] == "USD", "quiet scope mismatch")
    info.update(sha256=digest(raw), observed=0)
    if doc["entries"] != []:
        info["issues"].append("not_empty")
        info["observed"] = None
    if number(doc["other_cash"]):
        info["issues"].append("non_trade_cash")
    for edge in ("opening", "closing"):
        snap = doc[edge]
        check(isinstance(snap, dict) and set(snap) == {"cash", "positions"} and isinstance(snap["positions"], dict))
        delta = carry.boundary(snap, cash, positions)
        info[edge + "_delta"] = delta
        if delta:
            info["issues"].append(edge + "_difference")


def compare(folder, pin):
    check(not folder.is_symlink() and {p.name for p in folder.iterdir()} == {"schedule.json", "active", "quiet"})
    doc, sessions = schedule(read(folder / "schedule.json"), pin)
    result = dict(schedule_sha256=pin, sessions=sessions, issues=[], verified=None, pairs=[], days={})
    expected = {}
    for kind in ("active", "quiet"):
        path = folder / kind
        check(path.is_dir() and not path.is_symlink())
        entries = {p.name for p in path.iterdir()}
        suffix = ".json" if kind == "quiet" else ""
        expected[kind] = [d for d, s in sessions.items() if s["status"] == kind]
        for day in expected[kind]:
            if day + suffix not in entries:
                sessions[day]["issues"].append("missing_" + kind)
                result["issues"].append(day)
        for name in sorted(entries - {d + suffix for d in expected[kind]}):
            day = name.removesuffix(suffix)
            if day in sessions:
                sessions[day]["issues"].append("unexpected_" + kind)
                result["issues"].append(day)
            else:
                result["issues"].append("outside_window")
    if result["issues"]:
        result["issues"] = list(dict.fromkeys(result["issues"]))
        return result, None
    active = folder / "active"
    window, payload = carry.compare(active, expected["active"])
    result["days"] = window["days"]
    if not payload:
        result["issues"] = window["issues"]
        for day, audit in window["days"].items():
            if audit["issues"]:
                sessions[day]["issues"].append("carry_blocked")
        return result, None
    cash = number(window["verified"]["opening"])
    first = result["days"][expected["active"][0]]
    positions = dict.fromkeys(first["computed_close"]["positions"], Decimal(0))
    for row in doc["calendar"]:
        day = row["day"]
        info = sessions[day]
        if info["status"] == "closed":
            continue
        if info["status"] == "quiet":
            quiet_day(read(folder / "quiet" / (day + ".json")), doc["account"], day, cash, positions, info)
        else:
            audit = result["days"][day]
            raw = read(active / day / "statement.json")
            check(digest(raw) == audit["statement_sha256"], "statement changed")
            statement = decode(raw)
            check(statement["account"] == doc["account"], "schedule account mismatch")
            info["observed"] = len(audit["entries"])
            if info["observed"] != info["expected"]:
                info["issues"].append("count")
            info["outside_hours"] = [
                e["id"] for e in statement["entries"] if not row["open"] <= e["at"][9:] < row["close"]
            ]
            if info["outside_hours"]:
                info["issues"].append("time")
            close = audit["computed_close"]
            cash = number(close["cash"])
            positions = {k: number(v) for k, v in close["positions"].items()}
        info["balance"] = dict(cash=str(cash), positions={k: str(v) for k, v in positions.items()})
        if info["issues"]:
            result["issues"].append(day)
    if result["issues"]:
        for audit in result["days"].values():
            for ref in audit["flex"]["rows"]:
                ref.pop("window_line", None)
        return result, None
    result.update(verified=window["verified"], pairs=window["pairs"])
    return result, payload


def render(result):
    labels = {"active": "有成交", "quiet": "无成交", "closed": "休市"}
    rows = ["<h2>模拟日历与每日笔数</h2><p>按预期状态列示。未核对的日期不计作零笔。</p>"]
    for day, info in result["sessions"].items():
        label = labels[info["status"]]
        title = f'<a href="#day-{day}">{day}</a>' if day in result["days"] else day
        rows.append(f'<article id="session-{day}"><b>{title} · {label}</b>')
        if info["expected"] is not None:
            rows.append(f" · {info['open'][:2]}:{info['open'][2:4]}–{info['close'][:2]}:{info['close'][2:4]}")
            observed = info.get("observed")
            rows.append(f" · 预期 {info['expected']} 笔 · 实见 {observed if observed is not None else '待核'}")
        if "balance" in info:
            rows.append(
                " · 复算现金 " + info["balance"]["cash"] + " · 持仓 " + escape(str(info["balance"]["positions"]))
            )
        if info["issues"]:
            rows.append("<strong> " + escape(", ".join(info["issues"])) + "</strong>")
        for tid in info.get("outside_hours", []):
            rows.append(f'<a href="#trade-{tid}">{tid}</a>')
        rows.append("</article>")
    return carry.render(result).replace(b"</h1>", ("</h1>" + "".join(rows)).encode(), 1)


def review(folder, pin, dest, verify=False):
    result, payload = compare(folder, pin)
    files = {"trace.json": encode(result), "index.html": render(result)}
    if payload:
        files["trades.csv"] = payload
    check(all(len(v) <= LIMIT for v in files.values()))
    if verify:
        check(not dest.is_symlink() and {p.name for p in dest.iterdir()} == files.keys())
        for name, raw in files.items():
            check(read(dest / name) == raw, "replay mismatch")
    else:
        check(folder.resolve() not in dest.resolve().parents)
        dest.mkdir(mode=0o700, parents=True, exist_ok=False)
        for name, raw in files.items():
            with (dest / name).open("xb") as f:
                f.write(raw)
    return bool(payload)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--expected-sha256", required=True)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    try:
        ok = review(args.source, args.expected_sha256, args.output, args.verify)
    except (OSError, ValueError, TypeError, RecursionError, OverflowError):
        print("Invalid session evidence, pin, destination or replay", file=sys.stderr)
        sys.exit(2)
    print("matched" if ok else "blocked")
    sys.exit(0 if ok else 1)
