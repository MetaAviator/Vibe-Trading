"""Split the five synthetic executions across three explicit activity days."""

import argparse
import json
from pathlib import Path
from xml.etree import ElementTree as ET

from .statement_trial import sample
from ..carry_review import review
from ..ibkr_flex import digest, encode

DAYS = ("20260105", "20260106", "20260107")
CASES = (
    "matched",
    "cash_gap",
    "position_gap",
    "both_wrong",
    "idle_missing",
    "fee_gap",
    "offset",
    "entry_gap",
    "cash_flow",
    "open_end",
    "short",
    "missing_day",
)
EDGES = (("1000.00", "0", "0"), ("859.76", "2", "1"), ("881.66", "1", "1"), ("1001.61", "0", "0"))


def snapshot(i):
    cash, a, b = EDGES[i]
    return dict(cash=cash, positions={"AAA": a, "BBB": b})


def inputs(folder, case):
    trades, fees, raw = sample({"offset": "fee_offset"}.get(case, "matched"))
    for i, (day, ids) in enumerate(zip(DAYS, [["S001", "S002"], ["S003"], ["S004", "S005"]], strict=True)):
        if case == "missing_day" and i == 1:
            continue
        if case == "open_end" and i == 2:
            ids.remove("S004")
        if case == "short":
            ids = [["S003", "S002"], ["S001"], ["S004", "S005"]][i]
        path = folder / day
        path.mkdir(parents=True)
        for name, data in (("trades.xml", trades), ("fees.xml", fees)):
            root = ET.fromstring(data)
            statement = root[0][0]
            statement.attrib.update(fromDate=day, toDate=day)
            for row in list(statement[0]):
                if row.get("tradeID") not in ids or (
                    case == "fee_gap" and name == "fees.xml" and row.get("tradeID") == "S005"
                ):
                    statement[0].remove(row)
                else:
                    row.set("dateTime", day + row.get("dateTime")[8:])
            (path / name).write_bytes(ET.tostring(root))
        doc = json.loads(raw)
        doc.update(day=day, opening=snapshot(i), closing=snapshot(i + 1))
        doc["entries"] = [row for row in doc["entries"] if row["id"] in ids]
        for row in doc["entries"]:
            row["at"] = day + row["at"][8:]
        if case == "cash_gap" and i == 1:
            doc["opening"]["cash"] = "859.75"
        if case == "position_gap" and i == 2:
            doc["opening"]["positions"]["AAA"] = "2"
        if case == "both_wrong" and i < 2:
            doc[("closing", "opening")[i]]["cash"] = "859.77"
        if case == "idle_missing" and i == 1:
            del doc["closing"]["positions"]["BBB"]
        if case == "entry_gap" and i == 2:
            doc["entries"].pop()
        if case == "cash_flow" and i == 1:
            doc["other_cash"] = "50"
        if case == "open_end" and i == 2:
            doc["entries"][0]["cash"] = "978.71"
            doc["closing"]["cash"] = "978.71"
            doc["closing"]["positions"]["AAA"] = "1"
        (path / "statement.json").write_bytes(encode(doc))


def trial(dest):
    dest.mkdir(mode=0o700, parents=True, exist_ok=False)
    for case in CASES:
        path = dest / case
        inputs(path / "source", case)
        if case == "missing_day":
            try:
                review(path / "source", DAYS, path / "review")
            except ValueError:
                if (path / "review").exists():
                    raise
                continue
            raise ValueError("accepted an incomplete window")
        for verify in (False, True):
            if review(path / "source", DAYS, path / "review", verify) != (case == "matched"):
                raise ValueError("unexpected outcome")
    files = {p.relative_to(dest).as_posix(): digest(p.read_bytes()) for p in dest.rglob("*") if p.is_file()}
    return dict(files=files, sha256=digest(encode(files)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    print(encode(trial(parser.parse_args().directory)).decode())
