"""Verify a separate execution manifest before exporting a reconciled session window."""

import argparse
from collections import Counter
from html import escape
import re
from pathlib import Path
import sys

from . import session_review as sessions
from .ibkr_flex import LIMIT, check, digest, encode, number, read

FIELDS = {"id", "symbol", "at", "quantity", "gross", "fee"}


def fingerprint(row):
    identifier, symbol, timestamp = (row.get(k) for k in ("id", "symbol", "at"))
    check(isinstance(identifier, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", identifier))
    check(isinstance(symbol, str) and re.fullmatch("[A-Z]{1,12}", symbol))
    check(isinstance(timestamp, str) and re.fullmatch(r"[0-9]{8};[0-9]{6}", timestamp))
    return symbol, timestamp, *(number(row.get(k)) for k in ("quantity", "gross", "fee"))


def compare(source, calendar_pin, raw, manifest_pin):
    check(digest(raw) == manifest_pin, "execution manifest digest mismatch")
    calendar, days = sessions.schedule(read(source / "schedule.json"), calendar_pin)
    manifest = sessions.decode(raw)
    check(set(manifest) == {"schema", "account", "schedule_sha256", "executions"})
    check(manifest["schema"] == "execution-manifest-v1" and manifest["account"] == calendar["account"])
    check(manifest["schedule_sha256"] == calendar_pin)
    rows = manifest["executions"]
    check(isinstance(rows, list) and 0 < len(rows) <= 5000)
    expected = {}
    tally = Counter()
    for index, row in enumerate(rows):
        check(isinstance(row, dict) and set(row) == FIELDS)
        values = fingerprint(row)
        identifier = row["id"]
        check(identifier not in expected, "duplicate expected execution")
        expected[identifier] = (index, values)
        tally[values[1][:8]] += 1
    check(dict(tally) == {d: info["expected"] for d, info in days.items() if info["status"] == "active"})
    result = dict(manifest_sha256=manifest_pin, schedule_sha256=calendar_pin, rows=[], verified=None, session=None)
    check(not source.is_symlink() and not (source / "active").is_symlink())
    seen, statement_hashes = Counter(), {}
    for day in tally:
        folder = source / "active" / day
        check(not folder.is_symlink())
        path = folder / "statement.json"
        if not path.exists() and not path.is_symlink():
            continue
        statement_bytes = read(path)
        statement_hashes[day] = digest(statement_bytes)
        statement = sessions.decode(statement_bytes)
        check(statement.get("account") == calendar["account"] and statement.get("day") == day)
        entries = statement.get("entries")
        check(isinstance(entries, list) and len(entries) <= 5000)
        for index, row in enumerate(entries):
            check(isinstance(row, dict))
            actual = fingerprint(row)
            identifier = row["id"]
            seen[identifier] += 1
            match = expected.get(identifier)
            issues = []
            if actual[1][:8] != day or (match and match[1][1][:8] != day):
                issues.append("wrong_day")
            if match is None:
                issues.append("unexpected_id")
            else:
                issues.extend(
                    name
                    for name, left, right in zip(
                        ("symbol", "at", "quantity", "gross", "fee"), match[1], actual, strict=True
                    )
                    if left != right
                )
            result["rows"].append(
                dict(
                    id=identifier,
                    day=day,
                    statement=f"/entries/{index}",
                    expected=f"/executions/{match[0]}" if match else None,
                    issues=issues,
                )
            )
    for row in result["rows"]:
        if seen[row["id"]] > 1:
            row["issues"].append("duplicate_id")
    for identifier, (index, values) in expected.items():
        if not seen[identifier]:
            result["rows"].append(
                dict(
                    id=identifier,
                    day=values[1][:8],
                    statement=None,
                    expected=f"/executions/{index}",
                    issues=["missing_id"],
                )
            )
    if any(row["issues"] for row in result["rows"]):
        return result, None
    session, payload = sessions.compare(source, calendar_pin)
    result["session"] = session
    if payload:
        check(
            {day: audit["statement_sha256"] for day, audit in session["days"].items()} == statement_hashes,
            "statement changed during review",
        )
        result["verified"] = {"execution_count": len(expected), **session["verified"]}
    return result, payload


def render(result):
    content = [
        '<!doctype html><html lang="zh"><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'">',
        "<title>逐笔成交身份核验</title><h1>逐笔成交身份核验</h1>",
        '<p>本机私有 · <a href="trace.json">逐笔证据</a></p>',
    ]
    content.append(
        '<p>核验通过 · <a href="trades.csv">规范化成交</a></p>'
        if result["verified"]
        else "<p>待复核，未导出规范化成交。证据索引保留日期门槛与现金持仓复核结果。</p>"
    )
    for index, row in enumerate(result["rows"], 1):
        expected, observed = row["expected"] or "—", row["statement"] or "—"
        verdict = ", ".join(row["issues"]) or "身份一致"
        content.append(
            f'<article id="row-{index}"><p>{row["day"]} · {escape(row["id"])} · {verdict}'
            f"<br>独立清单 {expected} · 结单 {observed}</p></article>"
        )
    return "\n".join(content).encode()


def review(source, calendar_pin, manifest_path, manifest_pin, destination, verify=False):
    result, payload = compare(source, calendar_pin, read(manifest_path), manifest_pin)
    files = {"trace.json": encode(result), "index.html": render(result)}
    if payload:
        files["trades.csv"] = payload
    check(all(len(value) <= LIMIT for value in files.values()))
    if verify:
        check(not destination.is_symlink() and {p.name for p in destination.iterdir()} == files.keys())
        for name, value in files.items():
            check(read(destination / name) == value, "identity replay mismatch")
    else:
        check(source.resolve() not in destination.resolve().parents)
        destination.mkdir(mode=0o700, parents=True, exist_ok=False)
        for name, value in files.items():
            with (destination / name).open("xb") as output:
                output.write(value)
    return bool(payload)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "manifest", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--schedule-sha256", required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    try:
        verified = review(
            args.source, args.schedule_sha256, args.manifest, args.manifest_sha256, args.output, args.verify
        )
    except (OSError, ValueError, TypeError, RecursionError, OverflowError) as error:
        print("Invalid execution evidence, destination, or replay", file=sys.stderr)
        if type(error) is ValueError:
            print(str(error), file=sys.stderr)
        return 2
    print("matched" if verified else "blocked")
    return 0 if verified else 1


if __name__ == "__main__":
    sys.exit(main())
