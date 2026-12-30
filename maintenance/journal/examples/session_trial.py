"""Synthetic session boundaries and no-trade statements for the existing five fills."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from . import carry_trial
from ..ibkr_flex import digest, encode
from ..session_review import review

PIN = "28bfb86b66612e14dddfdee35f1bbe1fc62ff7fa5a11768a2758d92622690e67"
DATES = ("20260105", "20260107", "20260109")
CASES = (
    "matched",
    "missing_day",
    "missing_quiet",
    "closed_trade",
    "false_quiet",
    "cash",
    "position",
    "flow",
    "not_empty",
    "count",
    "late",
    "early",
    "carry_gap",
    "fee_gap",
)


def control():
    calendar = []
    for n in range(5, 12):
        calendar.append(
            dict(
                day=f"202601{n:02d}",
                open="093000" if n < 10 else None,
                close=("130000" if n == 7 else "160000") if n < 10 else None,
            )
        )
    return encode(
        dict(
            schema="synthetic-sessions-v1",
            account="DEMO123",
            start="20260105",
            end="20260111",
            calendar=calendar,
            counts=dict(zip([r["day"] for r in calendar[:5]], (2, 0, 1, 0, 2), strict=True)),
        )
    )


def inputs(folder, case):
    folder.mkdir(parents=True)
    (folder / "schedule.json").write_bytes(control())
    (folder / "active").mkdir()
    (folder / "quiet").mkdir()
    with TemporaryDirectory() as tmp:
        base = Path(tmp)
        carry_trial.inputs(base, {"fee_gap": "fee_gap", "carry_gap": "both_wrong"}.get(case, "matched"))
        for old, day in zip(carry_trial.DAYS, DATES, strict=True):
            if case in ("missing_day", "false_quiet") and day == DATES[1]:
                continue
            target = folder / "active" / day
            target.mkdir()
            for file in (base / old).iterdir():
                raw = file.read_bytes().replace(old.encode(), day.encode())
                if day == DATES[1]:
                    time = {"late": b"130000", "early": b"092959"}.get(case, b"110000")
                    raw = raw.replace(b";110000", b";" + time)
                (target / file.name).write_bytes(raw)
                if case == "closed_trade" and day == DATES[2]:
                    extra = folder / "active" / "20260110"
                    extra.mkdir(exist_ok=True)
                    (extra / file.name).write_bytes(raw.replace(day.encode(), b"20260110"))
    for day, i in (("20260106", 1), ("20260108", 2)):
        if day == "20260106" and case == "missing_quiet":
            continue
        doc = dict(
            account="DEMO123",
            day=day,
            currency="USD",
            entries=[],
            other_cash="0",
            opening=carry_trial.snapshot(i),
            closing=carry_trial.snapshot(i),
        )
        if i == 1:
            if case == "cash":
                doc["opening"]["cash"] = doc["closing"]["cash"] = "859.77"
            if case == "position":
                del doc["closing"]["positions"]["BBB"]
            if case == "flow":
                doc["other_cash"] = "1.00"
            if case == "not_empty":
                doc["entries"] = [{"id": "unexplained"}]
            if case == "false_quiet":
                (folder / "quiet" / "20260107.json").write_bytes(encode({**doc, "day": "20260107"}))
        (folder / "quiet" / (day + ".json")).write_bytes(encode(doc))
    if case == "count":
        # Add a cancelling, zero-fee pair. All statements still balance.
        add_pair(folder / "active" / DATES[1])


def add_pair(folder):
    from copy import deepcopy
    import json
    from xml.etree import ElementTree as ET
    from ..ibkr_flex import PARTS

    doc = json.loads((folder / "statement.json").read_bytes())
    for name in ("trades.xml", "fees.xml"):
        root = ET.parse(folder / name).getroot()
        group = root[0][0][0]
        for i in range(2):
            row = deepcopy(group[0])
            tid = "X" + str(i)
            stamp = "20260107;12000" + str(i)
            qty = "-1" if i else "1"
            row.attrib.update(tradeID=tid, dateTime=stamp, quantity=qty, buySell="SELL" if i else "BUY")
            if name == "trades.xml":
                gross = "22.00" if i else "-22.00"
                row.attrib.update(proceeds=gross, ibCommission="0")
                doc["entries"].append(
                    dict(
                        id=tid,
                        symbol="AAA",
                        at=stamp,
                        quantity=qty,
                        gross=gross,
                        fee="0",
                        net=gross,
                        cash="881.66" if i else "859.66",
                        position="1" if i else "2",
                    )
                )
            else:
                row.attrib.update(dict.fromkeys(PARTS, "0"), totalCommission="0")
            group.append(row)
        (folder / name).write_bytes(ET.tostring(root))
    (folder / "statement.json").write_bytes(encode(doc))


def trial(dest):
    dest.mkdir(mode=0o700, parents=True, exist_ok=False)
    pin = PIN
    for case in CASES:
        root = dest / case
        inputs(root / "source", case)
        for verify in (False, True):
            if review(root / "source", pin, root / "review", verify) != (case == "matched"):
                raise ValueError("unexpected outcome")
    files = {p.relative_to(dest).as_posix(): digest(p.read_bytes()) for p in dest.rglob("*") if p.is_file()}
    return dict(pin=pin, files=files, sha256=digest(encode(files)))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    print(encode(trial(p.parse_args().directory)).decode())
