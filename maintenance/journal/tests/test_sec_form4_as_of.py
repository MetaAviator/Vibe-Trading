"""Check the evidence boundary through the offline Form 4 CLI."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest


JOURNAL = Path(__file__).resolve().parents[1]
ROOT = JOURNAL.parents[1]
SOURCES = {
    "index": JOURNAL / "examples/sec_form4_submissions.json",
    "submission": JOURNAL / "examples/sec_form4_complete_submission.txt",
}
ACCESSION = "0000000123-26-000001"
CAPTURED = "2026-01-07T00:45:00Z"
ORIGIN = "https://archive.example/downloads/form4"


def run_view(kind, path, cutoff, *, retrieved=CAPTURED, digest=None, origin=None):
    arguments = [
        sys.executable, "-BS", "-m", "maintenance.journal.sec_form4_as_of", str(path),
        "--kind", kind, "--cik", "420", "--accession", ACCESSION, "--as-of", cutoff,
    ]
    if retrieved is not None:
        arguments.extend(("--retrieved-at", retrieved))
    if digest is not None:
        arguments.extend(("--expected-sha256", digest))
    if origin is not None:
        arguments.extend(("--retrieved-from", origin))
    return subprocess.run(arguments, cwd=ROOT, capture_output=True, check=False)


@pytest.mark.parametrize("kind", SOURCES)
@pytest.mark.parametrize(
    ("cutoff", "expected"),
    [
        ("2026-01-07T08:44:59.999999+08:00", "retrieved_after_cutoff"),
        ("2026-01-07T08:45:00+08:00", "available_from_capture"),
        ("2026-01-07T08:45:00.000001+08:00", "available_from_capture"),
    ],
)
def test_form4_projects_only_evidence_known_at_cutoff(kind, cutoff, expected):
    source = SOURCES[kind]
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    run = run_view(kind, source, cutoff, digest=digest, origin=ORIGIN)
    assert run.returncode == 0 and not run.stderr
    view = json.loads(run.stdout)
    assert view["as_of"] == cutoff
    assert view["status"] == expected
    if expected == "retrieved_after_cutoff":
        assert view["evidence"] is None
        assert ACCESSION.encode() not in run.stdout
        assert digest.encode() not in run.stdout
        assert ORIGIN.encode() not in run.stdout
    else:
        evidence = view["evidence"]
        assert evidence["accession_number"] == ACCESSION
        assert evidence["source"]["sha256"] == digest
        assert evidence["source"]["retrieved_from"] == ORIGIN
        assert evidence["source"]["url"] != ORIGIN
        assert evidence["retrieved_by_cutoff"] is True
        assert evidence["first_public_at"] is None
        assert evidence["retrieval_evidence"] == "caller_recorded"
        if kind == "submission":
            assert len(evidence["transactions"]) == 3


@pytest.mark.parametrize(
    ("retrieved", "digest", "status"),
    [
        (None, "0" * 64, "retrieval_time_unknown"),
        (CAPTURED, None, "source_digest_unknown"),
        ("2026-01-07T00:45:00.000001Z", "0" * 64, "retrieved_after_cutoff"),
    ],
)
def test_excluded_evidence_does_not_require_source_access(tmp_path, retrieved, digest, status):
    run = run_view("submission", tmp_path / "missing.txt", CAPTURED, retrieved=retrieved, digest=digest)
    assert run.returncode == 0 and not run.stderr
    assert json.loads(run.stdout) == {
        "schema_version": 1, "kind": "sec_form4_as_of", "as_of": CAPTURED,
        "status": status, "evidence": None,
    }


def test_eligible_source_rejects_an_origin_with_a_query():
    source = SOURCES["submission"]
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    run = run_view("submission", source, CAPTURED, digest=digest, origin=f"{ORIGIN}?query")
    assert run.returncode == 2 and run.stdout == b""
    assert b"retrieval URL must be HTTPS" in run.stderr


def test_eligible_but_changed_submission_never_emits_evidence(tmp_path):
    raw = SOURCES["submission"].read_bytes()
    changed = tmp_path / "altered.txt"
    changed.write_bytes(raw + b"\n")
    run = run_view("submission", changed, CAPTURED, digest=hashlib.sha256(raw).hexdigest())
    assert run.returncode == 2 and run.stdout == b""
    assert b"SHA256 mismatch" in run.stderr


@pytest.mark.parametrize(
    ("cutoff", "retrieved", "digest", "error"),
    [
        ("2026-01-07", CAPTURED, "0" * 64, b"research cutoff"),
        (CAPTURED, "2026-01-07T00:45:00-00:00", "0" * 64, b"retrieval time"),
        (CAPTURED, CAPTURED, "unknown", b"SHA256 digest"),
    ],
)
def test_requires_explicit_timestamps_and_valid_digest(cutoff, retrieved, digest, error):
    run = run_view("index", SOURCES["index"], cutoff, retrieved=retrieved, digest=digest)
    assert run.returncode == 2 and run.stdout == b""
    assert error in run.stderr
