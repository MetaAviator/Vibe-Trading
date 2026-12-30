"""Independent synthetic trade-date statement and fault scenarios for the five-fill trial."""

import argparse
from pathlib import Path
from xml.etree import ElementTree as ET

from .ibkr_trial import document
from ..ibkr_flex import digest, encode
from ..statement_review import review

CASES = (
    "matched",
    "omitted_pair",
    "missing_entry",
    "offset",
    "balance",
    "opening",
    "position",
    "coverage",
    "transfer",
    "reordered",
    "running_cash",
    "fee_gap",
    "fee_offset",
)


def sample(case):
    if case not in CASES:
        raise ValueError("unknown scenario")
    trades = document("Trades", "matched")
    fees = document("UnbundledCommissionDetails", {"fee_gap": "missing", "fee_offset": "offset"}.get(case, "matched"))
    # Fixed ledger written independently of the importer and its computed balances.
    fields = "id symbol at quantity gross fee net cash position".split()
    entries = [
        dict(zip(fields, line.split(), strict=True))
        for line in (
            "S001 AAA 20260105;100000 2 -40.00 0.24 -40.24 959.76 2",
            "S002 BBB 20260105;103000 1 -100.00 0 -100.00 859.76 1",
            "S003 AAA 20260105;110000 -1 22.00 0.10 21.90 881.66 1",
            "S004 AAA 20260105;110001 -1 23.00 0.10 22.90 904.56 0",
            "S005 BBB 20260105;150000 -1 97.00 -0.05 97.05 1001.61 0",
        )
    ]
    doc = dict(
        schema="trade-date-v1",
        account="DEMO123",
        day="20260105",
        currency="USD",
        other_cash="0",
        opening=dict(cash="1000.00", positions=dict(AAA="0", BBB="0")),
        closing=dict(cash="1001.61", positions=dict(AAA="0", BBB="0")),
        entries=entries,
    )
    if case == "omitted_pair":

        def drop(raw):
            root = ET.fromstring(raw)
            section = root[0][0][0]
            for row in list(section):
                if row.get("symbol") == "BBB":
                    section.remove(row)
            return ET.tostring(root)

        trades, fees = drop(trades), drop(fees)
    elif case == "missing_entry":
        entries.pop(2)
    elif case == "offset":
        entries[2].update(fee="0.11", net="21.89", cash="881.65")
        entries[3].update(fee="0.09", net="22.91")
    elif case == "balance":
        doc["closing"]["cash"] = "1001.62"
    elif case == "opening":
        doc["opening"]["positions"]["AAA"] = "1"
    elif case == "position":
        doc["closing"]["positions"].update(AAA="1", BBB="-1")
    elif case == "coverage":
        del doc["closing"]["positions"]["BBB"]
    elif case == "transfer":
        doc["other_cash"] = "50"
        doc["closing"]["cash"] = "1051.61"
    elif case == "reordered":
        entries[2], entries[3] = entries[3], entries[2]
    elif case == "running_cash":
        entries[1]["cash"] = "859.75"
    return trades, fees, encode(doc)


def trial(dest):
    dest.mkdir(mode=0o700, parents=True, exist_ok=False)
    for case in CASES:
        folder = dest / case
        folder.mkdir()
        inputs = sample(case)
        for name, data in zip(("trades.xml", "fees.xml", "statement.json"), inputs, strict=True):
            (folder / name).write_bytes(data)
        summary = review(*inputs, folder / "review")
        if summary["matched"] != (case == "matched") or review(*inputs, folder / "review", True) != summary:
            raise ValueError("unexpected statement status")
    files = {p.relative_to(dest).as_posix(): digest(p.read_bytes()) for p in dest.rglob("*") if p.is_file()}
    return dict(files=files, sha256=digest(encode(files)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    print(encode(trial(parser.parse_args().directory)).decode())
