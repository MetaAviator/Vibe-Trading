"""Check a fixed synthetic Bitcoin Core projection. No network, wallet or signing API."""

import json
import re

from .portfolio_limits import _utc
from .strategy_card import digest, encode

UNIT = 100_000_000
MAX_SATS = 21_000_000 * UNIT
MIN_DEPTH = 2  # Fixture policy, not a finality claim.
SCOPE = {"mode": "synthetic", "chain": "regtest", "asset": "BTC", "account": "demo"}
SCRIPT = "0014" + "11" * 20
METHODS = ["getblockheader", "getrawtransaction", "scantxoutset"]


def require(ok):
    if not ok:
        raise ValueError("invalid simulated BTC evidence")


def sats(text):
    """The normalized fixture records BTC decimals as strings, never binary floats."""
    require(isinstance(text, str) and re.fullmatch(r"(0|[1-9][0-9]{0,7})(\.[0-9]{1,8})?", text))
    whole, _, fraction = text.partition(".")
    return amount(int(whole) * UNIT + int(fraction.ljust(8, "0")))


def amount(n):
    require(type(n) is int and 0 <= n <= MAX_SATS)
    return n


def identifier(text):
    require(isinstance(text, str) and re.fullmatch("[0-9a-f]{64}", text))
    return text


def point(row):
    n = amount(row["vout"])
    require(n < 2**32)
    return f'{identifier(row["txid"])}:{n}'


def _coins(scan, chain, tip, issues):
    coins = {}
    height = chain[tip]
    for row in scan["unspents"]:
        key = point(row)
        require(key not in coins and row["scriptPubKey"] == SCRIPT)
        h = amount(row["height"])
        if (
            chain.get(identifier(row["blockhash"])) != h
            or h > height
            or amount(row["confirmations"]) != height - h + 1
        ):
            issues.append("coin_block")
        coins[key] = sats(row["amount"])
    if (
        scan["success"] is not True
        or scan["bestblock"] != tip
        or amount(scan["height"]) != height
        or sats(scan["total_amount"]) != amount(sum(coins.values()))
    ):
        issues.append("scan")
    return coins


def _transaction(tx, entry, chain, height, spent, coins):
    """Compare the independent transfer row, previous outputs and change by outpoint."""
    issues = []
    txid = identifier(tx["txid"])
    block = tx.get("blockhash")
    depth = height - chain[block] + 1 if block in chain else None
    if txid != entry["txid"]:
        issues.append("identity")
    if block is None and tx.get("confirmations") == 0:
        issues.append("pending")
    elif tx.get("in_active_chain") is not True or depth is None:
        issues.append("inactive")
    elif type(tx.get("confirmations")) is not int or tx["confirmations"] != depth:
        issues.append("depth")
    elif depth < MIN_DEPTH:
        issues.append("shallow")
    inputs, outputs = [], []
    owned_in = owned_out = 0
    require(len(tx["vin"]) == 1 and len(tx["vout"]) == 2)
    for vin in tx["vin"]:
        key = point(vin)
        if key in spent:
            issues.append("double_spend")
        spent.add(key)
        prev = vin.get("prevout")
        if prev is None:
            issues.append("prevout")
            continue
        value = sats(prev["value"])
        inputs.append(value)
        owned = prev["scriptPubKey"]["hex"] == SCRIPT
        if owned != (key in coins) or (owned and coins[key] != value):
            issues.append("outpoint")
        if owned:
            owned_in += value
            coins.pop(key, None)
    for j, output in enumerate(tx["vout"]):
        require(amount(output["n"]) == j)
        value = sats(output["value"])
        outputs.append(value)
        if output["scriptPubKey"]["hex"] == SCRIPT:
            key = f"{txid}:{j}"
            require(key not in coins and key not in spent)
            coins[key] = value
            owned_out += value
    incoming = entry["side"] == "in"
    fee = None if "prevout" in issues else amount(sum(inputs)) - amount(sum(outputs))
    stated = sats(tx["fee"]) if "fee" in tx else None
    if stated is None:
        issues.append("fee_missing")
    elif stated != entry["network_fee_sat"]:
        issues.append("fee_ledger")
    if fee is not None:
        if fee < 0 or (stated is not None and fee != stated):
            issues.append("fee_math")
        if fee != entry["network_fee_sat"]:
            issues.append("fee_ledger")
        # Fixture excludes collaborative inputs. Only the sender bears the network fee.
        if (incoming and owned_in) or (not incoming and owned_in != sum(inputs)):
            issues.append("ownership")
        if (owned_out if incoming else sum(outputs) - owned_out) != entry["amount_sat"]:
            issues.append("transfer")
    delta = None if fee is None else owned_out - owned_in
    if delta is not None and delta != entry["delta_sat"]:
        issues.append("delta")
    return dict(
        txid=txid,
        block=block,
        depth=depth,
        reported_depth=tx.get("confirmations"),
        inputs_sat=inputs,
        outputs_sat=outputs,
        calculated_fee_sat=fee,
        reported_fee_sat=stated,
        account_delta_sat=delta,
        issues=sorted(set(issues)),
    )


def _node(node, book, cutoff):
    require(node["scope"] == SCOPE and node["methods"] == METHODS and node["script"] == SCRIPT)
    acquired = _utc(node["obtained_at"])
    if acquired > cutoff:
        return dict(issues=["late"], rows={})
    require(acquired >= _utc(book["entries"][-1]["at"]))
    issues, rows = [], {}
    headers = node["headers"]
    require(2 <= len(headers) <= 32)
    tip = identifier(headers[-1]["hash"])
    height = amount(headers[-1]["height"])
    chain = {}
    for j, header in enumerate(headers):
        key = identifier(header["hash"])
        h = amount(header["height"])
        require(key not in chain)
        if j and (header["previousblockhash"] != headers[j - 1]["hash"] or h != headers[j - 1]["height"] + 1):
            issues.append("chain")
        if type(header["confirmations"]) is not int or header["confirmations"] != height - h + 1:
            issues.append("chain")
        chain[key] = h
    coins = _coins(node["opening"], chain, headers[0]["hash"], issues)
    opening = sum(coins.values())
    if opening != book["opening_sat"] or headers[0]["hash"] != book["opening_block"]:
        issues.append("opening")
    spent = set()
    receipts = node["receipts"]
    require(len(receipts) == len(book["entries"]))
    last_height = headers[0]["height"]
    for entry, tx in zip(book["entries"], receipts, strict=True):
        if tx is None:
            row = dict(issues=["absent"])
        else:
            row = _transaction(tx, entry, chain, height, spent, coins)
            if row["depth"] is not None:
                h = chain[row["block"]]
                if h <= last_height:
                    row["issues"].append("order")
                last_height = h
        rows[entry["id"]] = row
    closing = _coins(node["closing"], chain, tip, issues)
    complete = all(
        not set(r["issues"]) & {"prevout", "absent", "pending", "inactive", "identity", "outpoint", "double_spend"}
        for r in rows.values()
    )
    if (complete and coins != closing) or sum(closing.values()) != book["closing_sat"]:
        issues.append("balance")
    return dict(
        tip=tip,
        height=height,
        opening_sat=opening,
        projected_sat=sum(coins.values()) if complete else None,
        observed_sat=sum(closing.values()),
        issues=sorted(set(issues)),
        rows=rows,
    )


def reconcile(raw, expected):
    """Accept canonical bytes and an independently supplied digest of the simulation."""
    require(len(raw) <= 256_000 and digest(raw) == expected)
    try:
        doc = json.loads(raw)
        require(
            isinstance(doc, dict)
            and encode(doc) == raw
            and set(doc) == {"schema", "as_of", "book", "nodes"}
            and doc["schema"] == "journal.btc.v1"
        )
        cutoff = _utc(doc["as_of"])
        book = doc["book"]
        require(
            isinstance(doc["nodes"], dict)
            and book["scope"] == SCOPE
            and book["script"] == SCRIPT
            and set(doc["nodes"]) == {"A", "B"}
        )
        entries = book["entries"]
        require([e["id"] for e in entries] == ["T1", "T2", "T3"])
        require(len({identifier(e["txid"]) for e in entries}) == 3)
        balance = amount(book["opening_sat"])
        fees = 0
        for i, e in enumerate(entries):
            require(_utc(e["at"]) <= cutoff and (not i or e["at"] > entries[i - 1]["at"]))
            require(e["side"] in ("in", "out") and type(e["delta_sat"]) is int)
            value, fee = amount(e["amount_sat"]), amount(e["network_fee_sat"])
            require(value > 0 and e["delta_sat"] == (value if e["side"] == "in" else -value - fee))
            fees += fee if e["side"] == "out" else 0
            balance = amount(balance + e["delta_sat"])
        issues = []
        if balance != amount(book["closing_sat"]):
            issues.append("ledger")
        nodes = {name: _node(node, book, cutoff) for name, node in doc["nodes"].items()}
        for node in nodes.values():
            issues.extend(node["issues"])
            for row in node["rows"].values():
                issues.extend(row["issues"])
        if all("tip" in n for n in nodes.values()):
            if nodes["A"]["tip"] != nodes["B"]["tip"]:
                issues.append("tip")
            elif any(
                encode(doc["nodes"]["A"][field]) != encode(doc["nodes"]["B"][field])
                for field in ("headers", "receipts", "opening", "closing")
            ):
                issues.append("disagree")
            if any(n["tip"] != book["closing_block"] for n in nodes.values()):
                issues.append("anchor")
        return dict(
            valid=not issues,
            issues=sorted(set(issues)),
            as_of=doc["as_of"],
            nodes=nodes,
            min_depth=MIN_DEPTH,
            ledger_sat=balance,
            account_fees_sat=fees,
            verified_sat=None if issues else balance,
            sha256=expected,
        )
    except (KeyError, TypeError, IndexError, RecursionError, OverflowError, AttributeError) as exc:
        raise ValueError("invalid BTC projection") from exc
