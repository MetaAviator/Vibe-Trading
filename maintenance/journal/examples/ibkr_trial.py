"""Build a synthetic daily pair and two exceptions from the existing five-fill replay."""

import argparse
import csv
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET

from ..ibkr_flex import SECTIONS, PARTS, export, encode, digest


def document(section, case):
    root = ET.Element("FlexQueryResponse", queryName="synthetic", type="AF")
    batch = ET.SubElement(root, "FlexStatements", count="1")
    statement = ET.SubElement(batch, "FlexStatement", accountId="DEMO123", fromDate="20260105", toDate="20260105")
    group = ET.SubElement(statement, section)
    with Path(__file__).with_name("synthetic_review_trades.csv").open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    if section != "Trades":
        rows.reverse()
    for r in rows:
        tid = r["execution_id"]
        clock = r["datetime"][-8:].replace(":", "") if tid != "S004" else "110001"
        common = dict(
            accountId="DEMO123",
            tradeID=tid,
            dateTime="20260105;" + clock,
            assetCategory="STK",
            symbol=r["symbol"],
            currency="USD",
            buySell=r["side"].upper(),
            quantity=("" if r["side"] == "buy" else "-") + r["quantity"],
        )
        commission = -Decimal(r["fee"])
        if section == "Trades":
            ET.SubElement(
                group,
                "Trade",
                **common,
                tradePrice=r["price"],
                multiplier="1",
                taxes="0",
                proceeds=("-" if r["side"] == "buy" else "") + r["amount"],
                levelOfDetail="EXECUTION",
                transactionType="ExchTrade",
                ibCommissionCurrency="USD",
                ibCommission=str(commission),
            )
        else:
            if case == "missing" and tid == "S003":
                continue
            if case == "offset":
                commission += Decimal({"S003": "0.01", "S004": "-0.01"}.get(tid, "0"))
            parts = dict.fromkeys(PARTS, "0")
            parts["thirdPartyRegulatoryCharge"] = "-0.02" if tid == "S003" else "0"
            parts["brokerExecutionCharge"] = str(commission - Decimal(parts["thirdPartyRegulatoryCharge"]))
            ET.SubElement(
                group, SECTIONS[section], **common, price=r["price"], totalCommission=str(commission), **parts
            )
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def trial(dest):
    dest.mkdir(mode=0o700, parents=True, exist_ok=False)
    for case in ("matched", "offset", "missing"):
        folder = dest / case
        folder.mkdir()
        trades, fees = [document(section, case) for section in SECTIONS]
        (folder / "trades.xml").write_bytes(trades)
        (folder / "commission.xml").write_bytes(fees)
        result = export(trades, fees, folder / "review")
        (folder / "summary.json").write_bytes(encode(result))
    files = {p.relative_to(dest).as_posix(): digest(p.read_bytes()) for p in dest.rglob("*") if p.is_file()}
    return dict(files=files, sha256=digest(encode(files)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    print(encode(trial(parser.parse_args().directory)).decode())
