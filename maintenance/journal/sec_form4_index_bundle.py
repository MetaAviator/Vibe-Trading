"""Transfer and independently recompute a Form 4 comparison from a local ZIP."""

from __future__ import annotations

import argparse
import stat
import sys
from collections.abc import Sequence
from io import BytesIO
from pathlib import Path
from typing import Any
from zipfile import BadZipFile, ZIP_STORED, ZipFile, ZipInfo

from .research_bundle_check import _check_digest, _digest, _json_bytes, _parse_json
from .review_bundle import _publish_new_file
from .sec_form4_evidence import MAX_SOURCE_BYTES, build_form4_receipt
from .sec_form4_index_compare import _comparison

MEMBERS = {
    "left.json": MAX_SOURCE_BYTES,
    "right.json": MAX_SOURCE_BYTES,
    "comparison.json": 4 * MAX_SOURCE_BYTES,
}
MAX_BUNDLE_BYTES = sum(MEMBERS.values()) + 4096


def _read_bounded(path: Path, limit: int) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"{path.name} exceeds the evidence size limit")
    return data


def _verify_comparison(left: bytes, right: bytes, report: bytes) -> dict[str, Any]:
    recorded = _parse_json(report)
    try:
        cik = recorded["left"]["indexed_cik"]
        accession = recorded["left"]["accession_number"]
        cutoff = recorded["left"]["as_of"]
    except (KeyError, TypeError):
        raise ValueError("invalid Form 4 comparison metadata") from None

    receipts = []
    for side, raw in (("left", left), ("right", right)):
        try:
            receipt = recorded[side]
            source = receipt["source"]
            expected_sha256 = source["sha256"]
            _check_digest(expected_sha256)
            retrieved_from = source.get("retrieved_from")
            retrieved_at = receipt["retrieved_at"]
        except (KeyError, TypeError, ValueError):
            raise ValueError(
                f"invalid {side} snapshot metadata in comparison"
            ) from None
        try:
            receipts.append(
                build_form4_receipt(
                    raw,
                    cik=cik,
                    accession=accession,
                    expected_sha256=expected_sha256,
                    retrieved_at=retrieved_at,
                    retrieved_from=retrieved_from,
                    as_of=cutoff,
                )
            )
        except (TypeError, ValueError) as error:
            raise ValueError(f"{side} snapshot: {error}") from None

    comparison = _comparison(*receipts)
    if _json_bytes(recorded) != _json_bytes(comparison):
        raise ValueError("Form 4 comparison differs from offline recomputation")
    return comparison


def build_bundle(left: Path, right: Path, report: Path, output: Path) -> dict[str, Any]:
    """Verify the originals and report before publishing a deterministic ZIP."""
    if output.suffix.lower() != ".zip":
        raise ValueError("output must be a new ZIP file")
    left_bytes = _read_bounded(left, MEMBERS["left.json"])
    right_bytes = _read_bounded(right, MEMBERS["right.json"])
    report_bytes = _read_bounded(report, MEMBERS["comparison.json"])
    comparison = _verify_comparison(left_bytes, right_bytes, report_bytes)
    canonical_report = _json_bytes(comparison)
    if len(canonical_report) > MEMBERS["comparison.json"]:
        raise ValueError("comparison.json exceeds the evidence size limit")
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        for name, content in zip(
            MEMBERS, (left_bytes, right_bytes, canonical_report), strict=True
        ):
            info = ZipInfo(name)
            info.compress_type = ZIP_STORED
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o600) << 16
            archive.writestr(info, content)
    payload = data.getvalue()
    _publish_new_file(output, payload)
    return {"bundle_sha256": _digest(payload), "comparison": comparison}


def verify_bundle(bundle: Path, *, expected_sha256: str) -> dict[str, Any]:
    """Check a pre-recorded ZIP digest and recompute without extracting files."""
    _check_digest(expected_sha256)
    payload = _read_bounded(bundle, MAX_BUNDLE_BYTES)
    digest = _digest(payload)
    if digest != expected_sha256:
        raise ValueError("ZIP SHA256 does not match the expected bundle SHA256")
    with ZipFile(BytesIO(payload)) as archive:
        entries = archive.infolist()
        if sorted(entry.filename for entry in entries) != sorted(MEMBERS):
            raise ValueError(
                "ZIP must contain exactly one of each Form 4 evidence file"
            )
        for entry in entries:
            if (
                entry.orig_filename != entry.filename
                or entry.flag_bits & ~0x800
                or entry.compress_type != ZIP_STORED
                or entry.compress_size != entry.file_size
                or stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG)
                or entry.external_attr & 0x10
            ):
                raise ValueError(
                    "ZIP members must be regular, unencrypted, uncompressed files"
                )
            if entry.file_size > MEMBERS[entry.filename]:
                raise ValueError(f"{entry.filename} exceeds the evidence size limit")
        comparison = _verify_comparison(*(archive.read(name) for name in MEMBERS))
    return {"bundle_sha256": digest, "comparison": comparison}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser(
        "build", help="check the two snapshots and comparison JSON"
    )
    build.add_argument("left", type=Path)
    build.add_argument("right", type=Path)
    build.add_argument("report", type=Path)
    build.add_argument("--output", required=True, type=Path)
    verify = commands.add_parser(
        "verify", help="verify and recompute the packaged comparison"
    )
    verify.add_argument("bundle", type=Path)
    verify.add_argument("--expected-sha256", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            result = build_bundle(args.left, args.right, args.report, args.output)
        else:
            result = verify_bundle(args.bundle, expected_sha256=args.expected_sha256)
    except (OSError, ValueError, BadZipFile) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    sys.stdout.write(_json_bytes(result).decode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
