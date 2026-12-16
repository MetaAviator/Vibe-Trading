"""Build a single-cutoff strategy overview from the journal's original evidence."""

from __future__ import annotations

import argparse
import csv
from fractions import Fraction
from hashlib import sha256
import io
import json
from pathlib import Path
import sqlite3
import sys
from zoneinfo import ZoneInfoNotFoundError

from .case_store import process
from .exception_cases import _read
from .review_bundle import _publish_new_file
from .strategy_attribution import attribution


def _verify_case(record, report, options):
    state = record["state"]
    revisions = [
        e["command"]["objects"]["evidence"]
        for e in record["events"]
        if e["command"]["action"] in ("open", "submit")
    ]
    if (
        state["kind"] != "allocation"
        or state["source"] != report["account"]["source_sha256"]
        or state["options"] != options
        or revisions[-1] != report["manifest_sha256"]
    ):
        raise ValueError("case must match the source, cutoff, time zone and latest allocation evidence")
    # Follow only cycles in which a version of this case recorded an actual gap.
    affected = set()
    for event in record["events"]:
        for issue in event["result"]["check"]["issues"]:
            affected.update(issue["execution_ids"])
    return affected


def _original_rows(raw, selected):
    # reader.line_num counts physical lines even for a quoted field containing a newline.
    stream = io.StringIO(raw.decode("utf-8-sig"), newline="")
    lines = stream.readlines()
    reader = csv.reader(lines, strict=True)
    start = 0
    rows = {}
    for _ in reader:
        if start + 1 in selected:
            rows[start + 1] = "".join(lines[start : reader.line_num]).rstrip("\r\n")
        start = reader.line_num
    return rows


def _decimal(value):
    """Quantities originate in finite decimals. Preserve sub-cent and fractional shares."""
    n = value.numerator
    d = value.denominator
    digits = []
    whole, remainder = divmod(n, d)
    while remainder:
        digit, remainder = divmod(remainder * 10, d)
        digits.append(str(digit))
    return str(whole) + ("." + "".join(digits) if digits else "")


def build(
    source: bytes,
    manifest: bytes,
    *,
    as_of: str,
    time_zone: str,
    opening_flat: bool,
    desk: Path | None = None,
    case_id: str | None = None,
    key: bytes | None = None,
    head: str | None = None,
    expected_manifest_sha256: str | None = None,
):
    options = dict(as_of=as_of, time_zone=time_zone)
    report = attribution(
        source,
        manifest,
        opening_flat=opening_flat,
        expected_manifest_sha256=expected_manifest_sha256,
        **options,
    )
    record = None
    affected = []
    if any(x is not None for x in (desk, key, case_id, head)):
        if not (desk and key and case_id):
            raise ValueError("provide desk, key and case ID together")
        record = process(desk, key, case_id, head=head)
        affected = _verify_case(record, report, options)

    account = report["account"]
    cycles = sorted(account["open"] + account["closed"], key=lambda c: c["fills"][-1]["time"], reverse=True)
    fills = {fill["id"]: dict(fill, symbol=c["symbol"], links=[]) for c in cycles for fill in c["fills"]}
    originals = _original_rows(source, {f["line"] for f in fills.values()})
    for fill in fills.values():
        fill["raw"] = originals[fill["line"]]
    doc = json.loads(manifest.decode("utf-8-sig"))
    runs = {r["run_id"]: r for r in doc["runs"]}
    for index, allocation in enumerate(doc["allocations"], 1):
        fill = fills.get(allocation["execution_id"])
        if fill is not None:
            fill["links"].append(
                dict(
                    **allocation,
                    index=index,
                    strategy_id=runs[allocation["run_id"]]["strategy_id"],
                    version=runs[allocation["run_id"]]["version"],
                )
            )

    gaps = {}
    for issue in report["withheld"]:
        for gap in issue["gaps"]:
            missing = Fraction(gap["missing_quantity_exact"])
            identity = gap["execution_id"]
            gaps[identity] = dict(
                missing=_decimal(missing),
                increments={
                    link["run_id"]: _decimal(Fraction(link["quantity"]) + missing)
                    for link in fills[identity]["links"]
                },
            )

    # Index each strategy cycle by its account round, even if the strategy closed earlier.
    rounds = [dict(account=c, portions=[], pending=False) for c in cycles]
    lookup = {f["id"]: group for group in rounds for f in group["account"]["fills"]}
    for item in report["withheld"]:
        lookup[item["execution_ids"][0]]["pending"] = True
    for i, strategy in enumerate(report["strategies"]):
        for j, version in enumerate(strategy["versions"]):
            for trade in version["closed"] + version["open"]:
                group = lookup[trade["fills"][0]["id"]]
                group["portions"].append(dict(strategy=i, version=j, trade=trade))
    return dict(
        report=report,
        record=record,
        affected=affected,
        rounds=rounds,
        fills=fills,
        gaps=gaps,
        editable=doc if gaps and not account["coverage"]["excluded_later_rows"] else None,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("manifest", type=Path)
    p.add_argument("--opening-flat", action="store_true", required=True)
    p.add_argument("--as-of", required=True)
    p.add_argument("--time-zone", required=True)
    p.add_argument("--expected-manifest-sha256")
    p.add_argument("--desk", type=Path)
    p.add_argument("--key", type=Path)
    p.add_argument("--case-id")
    p.add_argument("--head")
    p.add_argument("--output-html", type=Path, required=True)
    opts = vars(p.parse_args())
    try:
        from .overview_receipt import render

        path = opts.pop("output_html")
        if path.suffix.lower() != ".html":
            raise ValueError("use a new .html output")
        for name in ("source", "manifest", "key"):
            if opts[name] is not None:
                opts[name] = _read(opts[name])
        overview = build(**opts)
        page = render(overview)
        _publish_new_file(path, page)
        report = overview["report"]
        record = overview["record"]
        print(
            json.dumps(
                dict(
                    coverage=report["coverage"],
                    source_sha256=report["account"]["source_sha256"],
                    manifest_sha256=report["manifest_sha256"],
                    head=record["state"]["head"] if record else None,
                    html_sha256=sha256(page).hexdigest(),
                ),
                indent=2,
            )
        )
        return 0
    except (
        ValueError,
        OSError,
        ArithmeticError,
        csv.Error,
        sqlite3.Error,
        ZoneInfoNotFoundError,
        RecursionError,
    ) as err:
        print(f"overview: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
