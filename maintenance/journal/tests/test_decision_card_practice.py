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
TRANSFER_STARTER = JOURNAL / "decision-card-practice-transfer-starter.zip"
TRANSFER_REVEAL = JOURNAL / "decision-card-practice-transfer-reveal.zip"
COMMAND = (sys.executable, "-BS", "-m")


def _receive(tmp_path, starter, folder_name):
    with ZipFile(starter) as archive:
        archive.extractall(tmp_path)
    folder = tmp_path / folder_name
    card_path = folder / "card.json"
    card = json.loads(card_path.read_bytes())
    card["source"].update(reference="合成练习笔记", takeaway="首日收盘判断是否退出")
    card_path.write_bytes(json.dumps(card, ensure_ascii=False).encode("utf-8"))
    pin = subprocess.check_output(
        [*COMMAND, "maintenance.journal.replay_decision_card", "fingerprint", "card.json", "decision.json"],
        cwd=folder,
    )
    return folder, json.loads(pin)["card_sha256"]


@pytest.fixture
def receiver(tmp_path):
    return _receive(tmp_path, STARTER, "decision-card-practice")


@pytest.mark.parametrize(("case", "starter_path", "reveal_path", "folder", "cutoff"), [
    ("first", STARTER, REVEAL, "decision-card-practice/", "2025-04-07"),
    ("transfer", TRANSFER_STARTER, TRANSFER_REVEAL, "decision-card-practice-transfer/", "2025-04-21"),
])
def test_pair_rebuilds_and_starter_contains_no_future_observations(
    tmp_path, case, starter_path, reveal_path, folder, cutoff,
):
    guide = (JOURNAL / "REPLAY_DECISION_CARD.md").read_text(encoding="utf-8")
    for part, checked in (("starter", starter_path), ("reveal", reveal_path)):
        rebuilt = tmp_path / checked.name
        build_practice(part, rebuilt, case_name=case)
        assert rebuilt.read_bytes() == checked.read_bytes()
        assert sha256(rebuilt.read_bytes()).hexdigest() in guide
        with pytest.raises(FileExistsError):
            build_practice(part, rebuilt, case_name=case)
    with ZipFile(starter_path) as starter, ZipFile(reveal_path) as reveal:
        assert set(reveal.namelist()) == {"snapshot.json", "first-session.json", "exit.json", "hold.json"}
        assert {Path(name).name for name in starter.namelist()}.isdisjoint(reveal.namelist())
        assert sorted(Path(name).name for name in starter.namelist()) == sorted([
            "README.md", "LICENSE", "NOTICE", "decision.json", "card.json", "reveal.sha256",
            "session-calendar.json", "session-calendar.sha256", "replay_session_calendar.py",
            "replay_thesis_evidence.py", "replay_decision_card.py", "decision_card_practice.py",
        ])
        calendar = starter.read(folder + "session-calendar.json")
        assert starter.read(folder + "session-calendar.sha256").strip() == sha256(calendar).hexdigest().encode()
        dates = json.loads(calendar)
        assert dates[0] == cutoff
        decision = json.loads(starter.read(folder + "decision.json"))
        assert decision["cutoff"] == cutoff
        assert not {"observations", "simulation", "result"} & decision.keys()
        assert starter.read(folder + "reveal.sha256").strip() == sha256(reveal_path.read_bytes()).hexdigest().encode()
        first = json.loads(reveal.read("first-session.json"))
        for scenario in ("exit.json", "hold.json"):
            review = json.loads(reveal.read(scenario))
            assert dates[1:] == [row["date"] for row in review["observations"]]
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
    assert receipt["session_calendar"]["status"] == "verified"
    assert receipt["process"]["adherence"] == status
    assert receipt["simulated_pnl"]["kind"] == pnl_kind
    assert receipt["simulated_pnl"]["pnl_cents"] == pnl_cents


@pytest.mark.parametrize(("choice", "status", "pnl_kind", "pnl_cents"), [
    ("exit", "deviated", "realized", "2480"),
    ("hold", "followed", "marked", "-4650"),
])
def test_transfer_checks_first_close_instead_of_intraday_low_or_later_close(
    tmp_path, choice, status, pnl_kind, pnl_cents,
):
    folder, digest = _receive(tmp_path, TRANSFER_STARTER, "decision-card-practice-transfer")
    result = subprocess.run(
        [*COMMAND, "maintenance.journal.examples.decision_card_practice", TRANSFER_REVEAL,
         "--expected-card-sha256", digest],
        cwd=folder, input=(choice + "\n").encode(), capture_output=True, check=True,
    )
    receipt = json.loads(result.stdout)
    assert b"76.40 USD" in result.stderr
    assert b"2025-04-23" not in result.stderr
    assert receipt["process"]["trigger_observed"] is False
    assert receipt["process"]["planned_exit_request_on"] is None
    assert receipt["session_calendar"]["status"] == "verified"
    assert receipt["process"]["adherence"] == status
    assert receipt["simulated_pnl"]["kind"] == pnl_kind
    assert receipt["simulated_pnl"]["pnl_cents"] == pnl_cents
    with ZipFile(TRANSFER_REVEAL) as archive:
        evidence = json.loads(archive.read(f"{choice}.json"))
    assert evidence["observations"][0]["low"] == 75.90
    assert evidence["result"]["invalidated_on"] == "2025-04-23"


@pytest.mark.parametrize("damage", ["card", "reveal", "other_case", "choice"])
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
    elif damage == "other_case":
        selected = TRANSFER_REVEAL
    else:
        answer = b"other\n"
    result = subprocess.run(
        [*COMMAND, "maintenance.journal.examples.decision_card_practice", selected, "--expected-card-sha256", digest],
        cwd=folder, input=answer, capture_output=True, check=False,
    )
    assert result.returncode == 2 and result.stdout == b""
    assert b"2025-04-09" not in result.stderr
    assert (b"Session 1" in result.stderr) is (damage == "choice")


def test_practice_withholds_score_if_calendar_changed(receiver):
    folder, digest = receiver
    (folder / "session-calendar.json").write_bytes(b"[]")
    result = subprocess.run(
        [*COMMAND, "maintenance.journal.examples.decision_card_practice", REVEAL, "--expected-card-sha256", digest],
        cwd=folder, input=b"exit\n", capture_output=True, check=True,
    )
    receipt = json.loads(result.stdout)
    assert receipt["process"]["adherence"] == "insufficient_evidence"
    assert receipt["simulated_pnl"]["pnl_cents"] == "-5600"
