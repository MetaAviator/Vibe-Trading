"""Verify the advertised starter and progressive reveal in a clean receiver."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

import pytest

from maintenance.journal.examples.build_decision_card_practice import build_practice


JOURNAL = Path(__file__).resolve().parents[1]
STARTER = JOURNAL / "decision-card-practice-starter.zip"
REVEAL = JOURNAL / "decision-card-practice-reveal.zip"
COMMAND = (sys.executable, "-BS", "-m")


@pytest.fixture
def receiver(tmp_path):
    with ZipFile(STARTER) as archive:
        archive.extractall(tmp_path)
    folder = tmp_path / "decision-card-practice"
    card_path = folder / "card.json"
    card = json.loads(card_path.read_bytes())
    card["source"].update(reference="合成练习笔记", takeaway="首日收盘判断是否退出")
    card_path.write_bytes(json.dumps(card, ensure_ascii=False).encode("utf-8"))
    pin = subprocess.check_output(
        [*COMMAND, "maintenance.journal.replay_decision_card", "fingerprint", "card.json", "decision.json"],
        cwd=folder,
    )
    return folder, json.loads(pin)["card_sha256"]


def test_pair_rebuilds_and_starter_contains_no_future_observations(tmp_path):
    for part, checked in (("starter", STARTER), ("reveal", REVEAL)):
        rebuilt = tmp_path / checked.name
        build_practice(part, rebuilt)
        assert rebuilt.read_bytes() == checked.read_bytes()
        with pytest.raises(FileExistsError):
            build_practice(part, rebuilt)
    with ZipFile(STARTER) as starter, ZipFile(REVEAL) as reveal:
        assert set(reveal.namelist()) == {"snapshot.json", "first-session.json", "exit.json", "hold.json"}
        assert {Path(name).name for name in starter.namelist()}.isdisjoint(reveal.namelist())
        assert sorted(Path(name).name for name in starter.namelist()) == sorted([
            "README.md", "LICENSE", "NOTICE", "decision.json", "card.json", "reveal.sha256",
            "replay_thesis_evidence.py", "replay_decision_card.py", "decision_card_practice.py",
        ])
        folder = "decision-card-practice/"
        decision = json.loads(starter.read(folder + "decision.json"))
        assert decision["cutoff"] == "2025-04-07"
        assert not {"observations", "simulation", "result"} & decision.keys()
        assert starter.read(folder + "reveal.sha256").strip() == sha256(REVEAL.read_bytes()).hexdigest().encode()
        first = json.loads(reveal.read("first-session.json"))
        for scenario in ("exit.json", "hold.json"):
            review = json.loads(reveal.read(scenario))
            assert review["observations"][0]["date"] == first["date"]
            assert review["observations"][0]["close_cents"] == first["close_cents"]
            assert review["simulation"]["fills"][0]["shares"] == first["shares"]


@pytest.mark.parametrize(("choice", "status", "pnl_kind", "pnl_cents"), [
    ("exit", "followed", "realized", "-5600"),
    ("hold", "deviated", "marked", "-8400"),
])
def test_choice_recomputes_the_matching_evidence(receiver, choice, status, pnl_kind, pnl_cents):
    folder, digest = receiver
    result = subprocess.run(
        [*COMMAND, "maintenance.journal.examples.decision_card_practice", REVEAL, "--expected-card-sha256", digest],
        cwd=folder, input=(choice + "\n").encode(), capture_output=True, check=True,
    )
    receipt = json.loads(result.stdout)
    assert b"58.40 USD" in result.stderr
    assert b"2025-04-09" not in result.stderr
    assert receipt["practice"]["choice"] == choice
    assert receipt["process"]["trigger_observed"] is True
    assert receipt["process"]["adherence"] == status
    assert receipt["simulated_pnl"]["kind"] == pnl_kind
    assert receipt["simulated_pnl"]["pnl_cents"] == pnl_cents


@pytest.mark.parametrize("damage", ["card", "reveal", "choice"])
def test_refuses_to_reveal_result_without_matching_inputs_and_valid_choice(receiver, tmp_path, damage):
    folder, digest = receiver
    selected = REVEAL
    answer = b"exit\n"
    if damage == "card":
        card = folder / "card.json"
        card.write_bytes(card.read_bytes() + b"\n")
    elif damage == "reveal":
        selected = tmp_path / "wrong.zip"
        selected.write_bytes(REVEAL.read_bytes() + b"\n")
    else:
        answer = b"other\n"
    result = subprocess.run(
        [*COMMAND, "maintenance.journal.examples.decision_card_practice", selected, "--expected-card-sha256", digest],
        cwd=folder, input=answer, capture_output=True, check=False,
    )
    assert result.returncode == 2 and result.stdout == b""
    assert b"2025-04-09" not in result.stderr
    assert (b"Session 1" in result.stderr) is (damage == "choice")
