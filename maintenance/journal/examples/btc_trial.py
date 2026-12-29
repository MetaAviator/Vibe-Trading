"""Independent, deliberately fictitious book and normalized regtest RPC observations."""

from copy import deepcopy

from ..btc_reconcile import METHODS, SCOPE, SCRIPT, sats, require
from ..strategy_card import digest

CASES = dict(
    index="双节点一致",
    early="少一次确认",
    pending="未入块",
    reorg="区块移出主链",
    lag="节点高度不同",
    absent="节点缺回执",
    identity="交易编号不符",
    no_fee="手续费未返回",
    no_prevout="缺前序输出",
    offset="两笔费用差额相抵",
    balance="余额差一聪",
    swapped="等额输出被替换",
    late="节点取证晚到",
)
OTHER = "0014" + "22" * 20


def tag(name):
    return digest(("synthetic-regtest-" + name).encode())


def block(height):
    return tag("block-" + str(height))


def _book(fills):
    entries = []
    # Independent book values in satoshis. Never treat an exchange fee as a miner fee.
    expected = [
        ("T1", "buy", 25_000_000, 1000, 25_000_000),
        ("T2", "sell", 20_000_000, 2000, -20_002_000),
        ("T3", "sell", 1_000_000, 1500, -1_001_500),
    ]
    for key, side, value, fee, delta in expected:
        row = fills["orbit-" + key]
        t = row["trade"]
        require(
            row["asset"]["key"] == "spot/TOKEN-91/USD"
            and t["symbol"] == "XCO/USD"
            and row["settlement"]["state"] == "settled"
            and t["side"] == side
            and sats(t["quantity"]) == value
            and t["execution_id"] == key
        )
        entries.append(
            dict(
                id=key,
                txid=tag(key),
                at=row["executed_at"],
                amount_sat=value,
                side="in" if side == "buy" else "out",
                network_fee_sat=fee,
                delta_sat=delta,
            )
        )
    return dict(
        scope=SCOPE,
        script=SCRIPT,
        opening_block=block(100),
        closing_block=block(104),
        opening_sat=1_000_000,
        closing_sat=4_996_500,
        entries=entries,
    )


def _output(value, script, n):
    return dict(n=n, value=value, scriptPubKey=dict(hex=script))


def _receipt(key, height, tip, source, n, value, script, outputs, fee):
    prevout = dict(value=value, scriptPubKey=dict(hex=script))
    return dict(
        txid=tag(key),
        in_active_chain=True,
        blockhash=block(height),
        confirmations=tip - height + 1,
        vin=[dict(txid=tag(source), vout=n, prevout=prevout)],
        vout=outputs,
        fee=fee,
    )


def _scan(height):
    def coin(name, n, h, amount):
        return dict(
            txid=tag(name),
            vout=n,
            scriptPubKey=SCRIPT,
            height=h,
            blockhash=block(h),
            confirmations=height - h + 1,
            amount=amount,
        )

    coins = [coin("open", 0, 100, "0.01000000")]
    if height > 100:
        coins.append(coin("T3", 1, 103, "0.03996500"))
    return dict(
        success=True,
        height=height,
        bestblock=block(height),
        unspents=coins,
        total_amount="0.04996500" if height > 100 else "0.01000000",
    )


def _node(tip):
    headers = [
        dict(height=h, hash=block(h), previousblockhash=block(h - 1), confirmations=tip - h + 1)
        for h in range(100, tip + 1)
    ]
    receipts = [
        _receipt(
            "T1",
            101,
            tip,
            "external",
            0,
            "0.30001000",
            OTHER,
            [_output("0.25000000", SCRIPT, 0), _output("0.05000000", OTHER, 1)],
            "0.00001000",
        ),
        _receipt(
            "T2",
            102,
            tip,
            "T1",
            0,
            "0.25000000",
            SCRIPT,
            [_output("0.20000000", OTHER, 0), _output("0.04998000", SCRIPT, 1)],
            "0.00002000",
        ),
        _receipt(
            "T3",
            103,
            tip,
            "T2",
            1,
            "0.04998000",
            SCRIPT,
            [_output("0.01000000", OTHER, 0), _output("0.03996500", SCRIPT, 1)],
            "0.00001500",
        ),
    ]
    return dict(
        scope=SCOPE,
        script=SCRIPT,
        methods=METHODS,
        headers=headers,
        receipts=receipts,
        opening=_scan(100),
        closing=_scan(tip),
        obtained_at="2026-01-07T16:20:00Z" if tip == 103 else "2026-01-07T16:30:00Z",
    )


def sample(case, fills, cutoff):
    require(case in CASES)
    book = _book(fills)
    tip = 103 if case == "early" else 104
    a, b = _node(tip), _node(tip)
    if case == "early":
        book["closing_block"] = block(103)
        cutoff = "2026-01-07T16:20:00Z"
    if case == "pending":
        for node in (a, b):
            tx = node["receipts"][2]
            del tx["in_active_chain"], tx["blockhash"]
            tx["confirmations"] = 0
            node["closing"]["unspents"][1].update(
                txid=tag("T2"), amount="0.04998000", height=102, blockhash=block(102), confirmations=3
            )
            node["closing"]["total_amount"] = "0.05998000"
    if case == "reorg":
        b["receipts"][2].update(in_active_chain=False, confirmations=-1)
        b["headers"][3]["hash"] = tag("replacement")
        b["headers"][4].update(previousblockhash=tag("replacement"), hash=tag("fork"))
        b["closing"]["bestblock"] = tag("fork")
    if case == "lag":
        b = _node(103)
    if case == "absent":
        b["receipts"][2] = None
    if case == "identity":
        b["receipts"][2]["txid"] = tag("unrelated")
    if case == "no_fee":
        del b["receipts"][1]["fee"]
    if case == "no_prevout":
        del b["receipts"][2]["vin"][0]["prevout"]
    if case == "offset":
        for node in (a, b):
            node["receipts"][1]["fee"] = "0.00002001"
            node["receipts"][2]["fee"] = "0.00001499"
    if case == "balance":
        b["closing"]["unspents"][1]["amount"] = "0.03996501"
        b["closing"]["total_amount"] = "0.04996501"
    if case == "swapped":
        b["closing"]["unspents"][1]["txid"] = tag("other-coin")
    if case == "late":
        b["obtained_at"] = "2026-02-01T00:00:01Z"
    return deepcopy(dict(schema="journal.btc.v1", as_of=cutoff, book=book, nodes=dict(A=a, B=b)))
