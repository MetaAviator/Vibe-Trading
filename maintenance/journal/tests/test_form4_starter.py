"""Check the published starter bytes and its standalone Python command."""

import hashlib
import json
import os
import shlex
import subprocess
import sys
from zipfile import ZipFile

from maintenance.journal.examples import build_form4_starter_zip as starter


def test_public_form4_starter_rebuilds_and_verifies_in_an_empty_directory(tmp_path):
    built = tmp_path / "rebuilt.zip"
    starter.build_starter(built)
    public = starter.ROOT / "maintenance/journal/form4-starter.zip"
    assert public.read_bytes() == built.read_bytes()
    guide = (starter.ROOT / "maintenance/journal/SEC_FORM4_EVIDENCE.md").read_text(
        encoding="utf-8"
    )
    assert hashlib.sha256(built.read_bytes()).hexdigest() in guide

    receiver = tmp_path / "receiver"
    with ZipFile(built) as archive:
        assert set(archive.namelist()) == {"README.md", "evidence.zip", *starter.FILES}
        archive.extractall(receiver)
    readme = (receiver / "README.md").read_text(encoding="utf-8")
    command = next(
        line.strip()
        for line in readme.splitlines()
        if line.startswith("    python3.12")
    )
    _, *args = shlex.split(command)
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    received = subprocess.check_output(
        [sys.executable, *args], cwd=receiver, env=env, text=True
    )
    result = json.loads(received)
    assert result["bundle_sha256"] == starter.EVIDENCE_SHA256
    assert result["comparison"]["status"] == "conflict"
    assert result["comparison"]["acceptance_difference_microseconds"] == "14400000000"
