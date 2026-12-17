"""Export a data-only paper strategy review or verify it independently offline."""

from __future__ import annotations

import argparse
import csv
from fractions import Fraction
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import stat
import sys
from zipfile import BadZipFile, ZIP_STORED, ZipFile, ZipInfo

from .redacted_evidence import project
from .redacted_replay import replay
from .review_bundle import MAX_BUNDLE_BYTES, _publish_new_file, _read_bounded
from .strategy_card import digest, encode
from .strategy_overview import input_arguments

INPUTS = ("fills.csv", "strategies.json", "allocations.json", "review.json")
OUTPUTS = ("performance.json", "deviation.json", "review-results.json")
README = """Rix Journal · 脱敏复核包 v1
本包只含数据。请用单独取得并核对过的 Python 3.12 核验器读取整个 ZIP，无须解压。
python3.12 -I -S verify.pyz review.zip --expected-sha256 SHA256 --output-html checked.html
将 SHA256 换为独立可信渠道提供的整包摘要。不提供时只核对内部一致性。
fills.csv 为重建的脱敏成交，仅保留 UTC 交易日和顺序，零点为占位值。
策略、版本、标的、成交、订单、决定和人员仅有包内代号。复核时间相对首个操作。
保留日期、价格、数量、费用和必要的模拟规则与开盘、最低价。不得视为完全匿名。
仅限授权复核。结果不能证明原始数据真实性、完整性、人员身份或审批当前有效性。
""".encode()


def _zip(files):
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        for name, raw in sorted(files.items()):
            entry = ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | 0o600) << 16
            archive.writestr(entry, raw)
    raw = output.getvalue()
    if len(raw) > MAX_BUNDLE_BYTES:
        raise ValueError("review exceeds 128 MiB")
    return raw


def _json(value):
    def exact(obj):
        if isinstance(obj, Fraction):
            return str(obj)
        raise TypeError("unexpected result type")

    return json.dumps(
        value, default=exact, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()


def _results(view):
    record = view["record"]
    events = []
    if record:
        for event in record["events"]:
            result = event["result"]
            events.append(
                dict(
                    action=event["command"]["action"],
                    actor=event["command"]["actor"],
                    revision=result["revision"],
                    status=result["status"],
                    head=event["head"],
                    issues=result["check"]["issues"],
                )
            )
    return {
        "performance.json": _json(view["report"]),
        "deviation.json": _json(view["deviation"]),
        "review-results.json": encode(dict(events=events)),
    }


def _assemble(inputs, view):
    contents = {**inputs, **_results(view), "README.txt": README}
    manifest = dict(
        schema="journal.redacted.v1", sha256={name: digest(data) for name, data in contents.items()}
    )
    return _zip({**contents, "manifest.json": encode(manifest)})


def _checks(view):
    # Redaction changes the labels and order of books, never the measurements.
    report = view["report"]
    groups = [report["account"], report["attributed"]]
    books = report["strategies"]
    versions = [v for s in books for v in s["versions"]]

    def metrics(rows):
        return sorted(encode([r["recent_30_days"], r["history"]]) for r in rows)

    deviations = [
        dict(
            reason=i["reason"],
            position=i["position"],
            legs=[{k: v for k, v in leg.items() if k != "ids"} for leg in i["legs"]],
        )
        for i in view["deviation"]["items"]
    ]
    statuses = [e["result"]["status"] for e in view["record"]["events"]] if view["record"] else []
    return (
        report["coverage"],
        metrics(groups),
        metrics(books),
        metrics(versions),
        _json(deviations),
        statuses,
    )


def export_bundle(source, manifest, **options):
    original, inputs = project(source, manifest, **options)
    checked = replay(inputs)
    if _checks(original) != _checks(checked):
        raise ValueError("redaction changed the measured results")
    return _assemble(inputs, checked)


def verify_bundle(payload, expected_sha256=None):
    if len(payload) > MAX_BUNDLE_BYTES:
        raise ValueError("review exceeds 128 MiB")
    if expected_sha256 is not None and digest(payload) != expected_sha256.lower():
        raise ValueError("independent SHA256 mismatch")
    with ZipFile(BytesIO(payload)) as archive:
        members = archive.infolist()
        if sorted(e.filename for e in members) != sorted((*INPUTS, *OUTPUTS, "manifest.json", "README.txt")):
            raise ValueError("unexpected review members")
        if any(
            e.orig_filename != e.filename
            or e.flag_bits
            or e.compress_type != ZIP_STORED
            or e.compress_size != e.file_size
            or not stat.S_ISREG(e.external_attr >> 16)
            for e in members
        ):
            raise ValueError("invalid review member type")
        if sum(e.file_size for e in members) > MAX_BUNDLE_BYTES:
            raise ValueError("oversized review members")
        inputs = {name: archive.read(name) for name in INPUTS}
    # Rebuild the complete canonical ZIP, including every derived file, checksum and header.
    view = replay(inputs)
    if _assemble(inputs, view) != payload:
        raise ValueError("review differs from canonical offline replay")
    return view


def _summary(view, payload, pinned):
    r = view["record"]
    return dict(
        bundle_sha256=digest(payload),
        independent_digest_checked=pinned,
        coverage=view["report"]["coverage"],
        deviation=view["deviation"]["counts"],
        review=r["state"]["status"] if r else None,
    )


def _verify_args(p):
    p.add_argument("bundle", type=Path)
    p.add_argument("--expected-sha256")
    p.add_argument("--output-html", type=Path)


def main(argv=None, *, verify_only=False):
    p = argparse.ArgumentParser(description=__doc__)
    if verify_only:
        _verify_args(p)
    else:
        commands = p.add_subparsers(dest="command", required=True)
        export = commands.add_parser("export")
        input_arguments(export)
        export.add_argument("--output-zip", type=Path, required=True)
        _verify_args(commands.add_parser("verify"))
        commands.add_parser("verifier").add_argument("--output", type=Path, required=True)
    opts = vars(p.parse_args(argv))
    command = opts.pop("command", "verify")
    try:
        if command == "verifier":
            from .review_verifier import portable

            payload = portable()
            if opts["output"].suffix.lower() != ".pyz":
                raise ValueError("use a new .pyz output")
            _publish_new_file(opts["output"], payload)
            print(json.dumps(dict(verifier_sha256=digest(payload))))
            return 0
        if command == "export":
            out = opts.pop("output_zip")
            if (
                out.suffix.lower() != ".zip"
                or not opts["lifecycle"]
                or not opts["source"]
                or not opts["manifest"]
            ):
                raise ValueError("provide source, manifest, --lifecycle and a new .zip output")
            for name in ("source", "manifest", "key"):
                if opts[name] is not None:
                    opts[name] = _read_bounded(opts[name])
            payload = export_bundle(**opts)
            view = verify_bundle(payload)
            _publish_new_file(out, payload)
            pinned = False
        else:
            payload = _read_bounded(opts["bundle"])
            view = verify_bundle(payload, opts["expected_sha256"])
            pinned = opts["expected_sha256"] is not None
            if out := opts["output_html"]:
                from .overview_receipt import render

                if out.suffix.lower() != ".html":
                    raise ValueError("use a new .html output")
                view["pinned"] = pinned
                view["bundle_sha256"] = digest(payload)
                _publish_new_file(out, render(view))
        print(json.dumps(_summary(view, payload, pinned), indent=2))
        return 0
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        ArithmeticError,
        RecursionError,
        OSError,
        csv.Error,
        sqlite3.Error,
        BadZipFile,
        RuntimeError,
    ) as err:
        print(f"review: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
