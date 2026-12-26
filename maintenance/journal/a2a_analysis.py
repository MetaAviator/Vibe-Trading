"""Read-only journal evidence profiles. The operator pins one profile per process."""

from __future__ import annotations

from base64 import b64decode, b64encode
import csv
from hashlib import sha256
from pathlib import Path

from .replay_session_calendar import verify_review_calendar
from .replay_thesis_evidence import _read_object
from .strategy_attribution import attribution
from .trade_performance import performance

PROFILES = {
    "performance": ("Calculate account cycles and rolling 30-day statistics", {"fills"}),
    "attribution": ("Check allocations and calculate strategy statistics", {"fills", "manifest"}),
    "calendar": ("Recompute a replay and check observation dates", {"review", "snapshot", "calendar"}),
}


def envelope(scope: str, files: dict[str, bytes], options: dict) -> bytes:
    from .a2a_fifo import canonical

    return canonical(
        dict(
            schema="journal.analysis.v1",
            scope=scope,
            options=options,
            files={k: b64encode(v).decode("ascii") for k, v in files.items()},
        )
    )


def _summary(book):
    return {key: book[key] for key in ("history", "recent_30_days")}


def _compute(scope, files, options):
    if scope == "calendar":
        if set(options) != {"decision_sha256", "calendar_sha256"}:
            raise ValueError("expected fixed decision and calendar")
        result = verify_review_calendar(
            files["review"],
            snapshot=files["snapshot"],
            session_calendar=files["calendar"],
            expected_decision_sha256=options["decision_sha256"],
            expected_calendar_sha256=options["calendar_sha256"],
        )
        return {
            key: result[key]
            for key in (
                "case_id",
                "cutoff",
                "date",
                "sessions",
                "invalidated_on",
                "direction_matched",
                "decision_sha256",
                "session_calendar_sha256",
            )
        }
    if (
        set(options) != {"opening_flat", "as_of", "time_zone"}
        or options["opening_flat"] is not True
        or not isinstance(options["as_of"], str)
        or options["time_zone"] != "UTC"
    ):
        raise ValueError("expected flat opening and UTC cutoff")
    if scope == "performance":
        return _summary(performance(files["fills"], **options))
    report = attribution(files["fills"], files["manifest"], **options)
    return dict(
        coverage=report["coverage"],
        account=_summary(report["account"]),
        attributed=report["attributed"],
        withheld=report["withheld"],
        strategies=[dict(strategy_id=r["strategy_id"], **_summary(r)) for r in report["strategies"]],
    )


def analyze(raw: bytes, scope: str, base: dict) -> dict:
    try:
        doc = _read_object(raw, "analysis")
        if (
            doc.keys() != {"schema", "scope", "files", "options"}
            or doc["schema"] != "journal.analysis.v1"
            or doc["scope"] != scope
            or not isinstance(doc["files"], dict)
            or doc["files"].keys() != PROFILES[scope][1]
            or not isinstance(doc["options"], dict)
        ):
            raise ValueError("unexpected evidence profile")
        files = {k: b64decode(v, validate=True) for k, v in doc["files"].items()}
        hashes = {k: sha256(v).hexdigest() for k, v in files.items()}
        receipt = _compute(scope, files, doc["options"])
    except (ValueError, KeyError, TypeError, ArithmeticError, csv.Error) as exc:
        reason = "invalid_evidence"
        if scope == "calendar" and str(exc).startswith("expected trading session "):
            reason = "session_mismatch"
        elif "SHA256 does not match" in str(exc) or "source_sha256 does not match" in str(exc):
            reason = "source_mismatch"
        return dict(base, outcome="discrepancy", reason=reason)
    if scope == "attribution" and receipt["coverage"]["status"] != "complete":
        receipt.update(attributed=None, strategies=[])
        return dict(
            base, outcome="discrepancy", reason="incomplete_allocation", inputs=hashes, receipt=receipt
        )
    return dict(base, outcome="verified", inputs=hashes, receipt=receipt)


def pack(directory: Path, scope: str, options: dict) -> bytes:
    """Collect only explicitly named files on the operator's machine."""
    from .a2a_fifo import MAX_BYTES

    files = {}
    for key in PROFILES[scope][1]:
        path = directory / ("fills.csv" if key == "fills" else key + ".json")
        if not path.is_file() or path.is_symlink():
            raise ValueError("expected regular input file")
        with path.open("rb") as f:
            data = f.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError("input too large")
        files[key] = data
    raw = envelope(scope, files, options)
    if len(raw) > MAX_BYTES:
        raise ValueError("envelope too large")
    return raw
