"""Keep both trial readers, their embedded code and the guide in sync."""

from hashlib import sha256
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

import pytest


JOURNAL = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("name", ["replay-starter.zip", "review-starter.zip"])
def test_trial_reader_rebuilds_and_matches_guide(tmp_path, name):
    published = JOURNAL / name
    output = tmp_path / name
    args = [sys.executable, "-BS", "-m", "maintenance.journal.examples.build_starter_zip", output]
    if name == "review-starter.zip":
        # Keep the evidence fixed while checking the reader against the current source.
        bundle = tmp_path / "review.zip"
        with ZipFile(published) as archive:
            bundle.write_bytes(archive.read("review.zip"))
        args.extend(["--review-bundle", bundle])
    subprocess.run(args, cwd=JOURNAL.parents[1], check=True)
    assert output.read_bytes() == published.read_bytes()
    digest = sha256(published.read_bytes()).hexdigest()
    guide = (JOURNAL / "TRY_JOURNAL_LAB.md").read_text(encoding="utf-8")
    assert f"| `{name}` | `{digest}` |" in guide
