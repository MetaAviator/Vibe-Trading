"""Exercise a sender and receiver with the same synthetic comparison evidence."""

import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from maintenance.journal import sec_form4_index_bundle as bundle
from maintenance.journal import sec_form4_index_compare as compare

FIXTURE = Path(__file__).resolve().parents[1] / "examples/sec_form4_submissions.json"


@pytest.fixture
def evidence(tmp_path, capsys):
    right = tmp_path / "right-input.json"
    right.write_bytes(
        FIXTURE.read_bytes().replace(b"2026-01-06T22:30:00Z", b"2026-01-07T02:30:00Z")
    )
    assert (
        compare.main(
            [
                str(FIXTURE),
                str(right),
                "--cik",
                "420",
                "--accession",
                "0000000123-26-000001",
                "--left-sha256",
                hashlib.sha256(FIXTURE.read_bytes()).hexdigest(),
                "--right-sha256",
                hashlib.sha256(right.read_bytes()).hexdigest(),
                "--left-retrieved-at",
                "2026-01-07T00:45:00Z",
                "--right-retrieved-at",
                "2026-01-07T01:45:00Z",
            ]
        )
        == 0
    )
    report = tmp_path / "comparison-input.json"
    report.write_text(capsys.readouterr().out, encoding="utf-8")
    return FIXTURE, right, report


def test_cli_recomputes_and_packs_deterministic_bytes(evidence, tmp_path, capsys):
    left, right, report = evidence
    output = tmp_path / "review.zip"
    args = ["build", *map(str, evidence), "--output", str(output)]
    assert bundle.main(args) == 0
    packed = json.loads(capsys.readouterr().out)
    assert packed["comparison"]["acceptance_difference_microseconds"] == "14400000000"
    digest = packed["bundle_sha256"]
    assert digest == hashlib.sha256(output.read_bytes()).hexdigest()
    with ZipFile(output) as archive:
        assert set(archive.namelist()) == set(bundle.MEMBERS)
        assert archive.read("left.json") == left.read_bytes()
        assert archive.read("right.json") == right.read_bytes()
        assert archive.read("comparison.json") == report.read_bytes()

    # Formatting the sender's JSON does not change the reproducible package.
    report.write_text(json.dumps(packed["comparison"]), encoding="utf-8")
    rebuilt = tmp_path / "rebuilt.zip"
    assert bundle.main([*args[:-1], str(rebuilt)]) == 0
    assert json.loads(capsys.readouterr().out) == packed
    assert rebuilt.read_bytes() == output.read_bytes()
    assert bundle.main(["verify", str(output), "--expected-sha256", digest]) == 0
    assert json.loads(capsys.readouterr().out) == packed
    assert bundle.main(args) == 2
    assert capsys.readouterr().out == ""
    assert rebuilt.read_bytes() == output.read_bytes()


def test_rejects_a_changed_source_before_writing_bundle(evidence, tmp_path):
    _, right, _ = evidence
    right.write_bytes(right.read_bytes() + b"\n")
    output = tmp_path / "review.zip"
    with pytest.raises(ValueError, match=r"right snapshot: .*SHA256 mismatch"):
        bundle.build_bundle(*evidence, output)
    assert not output.exists()


def test_rejects_an_incorrect_report_even_with_valid_source_hashes(evidence, tmp_path):
    _, _, report = evidence
    recorded = json.loads(report.read_bytes())
    recorded["acceptance_difference_microseconds"] = "0"
    report.write_text(json.dumps(recorded), encoding="utf-8")
    output = tmp_path / "review.zip"
    with pytest.raises(ValueError, match="differs from offline recomputation"):
        bundle.build_bundle(*evidence, output)
    assert not output.exists()


def test_receiver_checks_outer_digest_and_recomputes_inside(evidence, tmp_path):
    left, right, report = evidence
    output = tmp_path / "review.zip"
    packed = bundle.build_bundle(*evidence, output)
    with pytest.raises(ValueError, match="ZIP SHA256 does not match"):
        bundle.verify_bundle(output, expected_sha256="0" * 64)

    edited = tmp_path / "edited.zip"
    with ZipFile(edited, "w") as archive:
        archive.writestr("left.json", left.read_bytes() + b"\n")
        archive.writestr("right.json", right.read_bytes())
        archive.writestr("comparison.json", report.read_bytes())
    with pytest.raises(ValueError, match="ZIP SHA256 does not match"):
        bundle.verify_bundle(edited, expected_sha256=packed["bundle_sha256"])
    edited_digest = hashlib.sha256(edited.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match=r"left snapshot: .*SHA256 mismatch"):
        bundle.verify_bundle(edited, expected_sha256=edited_digest)


def test_receiver_requires_exact_evidence_inventory(evidence, tmp_path):
    output = tmp_path / "review.zip"
    bundle.build_bundle(*evidence, output)
    with ZipFile(output, "a") as archive:
        archive.writestr("README.txt", "An unrelated note.")
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="exactly one of each"):
        bundle.verify_bundle(output, expected_sha256=digest)
