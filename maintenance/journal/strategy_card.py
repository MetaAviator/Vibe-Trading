"""Editable paper-only cards bound to a v3 replay decision and an independent calendar."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
import json
import re

from .replay_session_calendar import _verify_session_calendar
from .replay_thesis_evidence import (
    _DECISION_FIELDS,
    _SOURCE_FIELDS,
    _MAX_BYTES,
    _cents,
    _decision,
    _price,
    _read_object,
    _verify_snapshot,
    _day,
    _REPLAY_CASH_CENTS,
    _REPLAY_RISK_CENTS,
)
from .review_trades import _US_SYMBOL
from .strategy_attribution import _ids

RULES = dict(
    engine="next-open-stop.v1", cash_cents=_REPLAY_CASH_CENTS, risk_cents=_REPLAY_RISK_CENTS, fee_cents=0
)
_FIELDS = {
    "schema",
    "mode",
    "strategy_id",
    "account_id",
    "portfolio_id",
    "rules",
    "calendar_sha256",
    "decision",
}
_TEMPLATE = (
    "AAA 在 2026-01-05 收盘后看涨，次日开盘做多，观察 3 个交易日，收盘不高于 99.00 美元失效，止损 98.00 美元"
)


def encode(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()


def digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def _snapshot(raw: bytes) -> dict:
    doc = _read_object(raw.removeprefix(b"\xef\xbb\xbf").removeprefix(b"\xef\xbb\xbf"), "snapshot")
    if not isinstance(doc.get("bars"), list) or not all(isinstance(r, dict) for r in doc["bars"]):
        raise ValueError("supply snapshot bars")
    return doc


def parse_intent(text: str, snapshot: bytes) -> dict:
    """Deliberately narrow grammar. Never extract a partial match from an instruction."""
    match = re.fullmatch(
        r"([A-Z]{1,5}) 在 ([0-9]{4}-[0-9]{2}-[0-9]{2}) 收盘后看涨，(次日开盘做多|仅观察)，"
        r"观察 ([1-9][0-9]{0,3}) 个交易日，收盘不高于 ([0-9]{1,9}\.[0-9]{2}) 美元失效，"
        r"止损 ([0-9]{1,9}\.[0-9]{2}) 美元",
        text.strip(),
    )
    if not match:
        raise ValueError(f"请补齐标的、截止日、方向、动作、期限、失效价与止损价。支持完整句式如 {_TEMPLATE}")
    symbol, cutoff, action, sessions, threshold, stop = match.groups()
    doc = _snapshot(snapshot)
    prices = [r.get("close") for r in doc["bars"] if r.get("time") == cutoff]
    if len(prices) != 1 or doc.get("symbol") != symbol or doc.get("decisionDate") != cutoff:
        raise ValueError("intent symbol or cutoff does not match snapshot")
    if _price(doc.get("stop")) != float(stop):
        raise ValueError("intent stop does not match snapshot")
    return dict(
        schema_version=3,
        kind="replay_thesis_decision",
        case_id=symbol,
        currency="USD",
        source=dict(
            kind="local_snapshot",
            label=doc.get("source"),
            snapshot_id=doc.get("snapshotId"),
            adjustment=doc.get("adjustment"),
            snapshot_sha256=digest(snapshot),
        ),
        cutoff=cutoff,
        reference_close_cents=_cents(_price(prices[0])),
        decision="long" if action == "次日开盘做多" else "pass",
        reason="结构化中文草稿",
        direction="up",
        sessions=int(sessions),
        invalidation_cents=int(Decimal(threshold) * 100),
        trade_stop=float(stop),
    )


def draft(decision: dict, calendar: bytes, *, strategy_id: str, account_id: str, portfolio_id: str) -> dict:
    return dict(
        schema="journal.strategy.v1",
        mode="paper",
        rules=RULES.copy(),
        strategy_id=strategy_id,
        account_id=account_id,
        portfolio_id=portfolio_id,
        calendar_sha256=digest(calendar),
        decision=decision,
    )


def _required(obj: object, fields: set, prefix: str = "") -> list[str]:
    if not isinstance(obj, dict):
        return [prefix.rstrip(".")]
    return [prefix + k for k in sorted(fields) if obj.get(k) is None or obj[k] == ""]


@dataclass(frozen=True)
class Version:
    card: dict
    snapshot: bytes
    calendar: bytes
    rows: list[dict]

    @property
    def version(self):
        return digest(encode(self.card))

    @property
    def decision(self):
        return self.card["decision"]


def validate(raw: bytes, snapshot: bytes, calendar: bytes) -> Version:
    card = _read_object(raw, "card")
    decision = card.get("decision")
    missing = _required(card, _FIELDS) + _required(card.get("rules"), set(RULES), "rules.")
    missing += _required(decision, _DECISION_FIELDS | {"trade_stop"}, "decision.")
    if isinstance(decision, dict):
        missing += _required(decision.get("source"), _SOURCE_FIELDS | {"snapshot_sha256"}, "decision.source.")
    if missing:
        raise ValueError("请补充策略卡字段 " + ", ".join(missing))
    if (
        card.keys() != _FIELDS
        or card["schema"] != "journal.strategy.v1"
        or card["mode"] != "paper"
        or encode(card["rules"]) != encode(RULES)
    ):
        raise ValueError("expected paper-only strategy v1 and fixed simulation rules")
    _ids(card, "strategy_id", "account_id", "portfolio_id")
    d = _decision(encode(decision))
    symbol = d["case_id"]
    if (
        d["schema_version"] != 3
        or not _US_SYMBOL.fullmatch(symbol)
        or (len(symbol) > 5 and not symbol.endswith(".US"))
        or d["cutoff"] < "0001-01-30"
    ):
        raise ValueError("expected bound v3 US equity decision")
    if len(snapshot) > _MAX_BYTES:
        raise ValueError("snapshot too large")
    doc = _snapshot(snapshot)
    future = sorted(
        (r for r in doc["bars"] if _day(r.get("time"), "bar") > d["cutoff"]), key=lambda r: r["time"]
    )
    rows = []
    for row in future[: d["sessions"]]:
        opening, low, close = (_price(row.get(k)) for k in ("open", "low", "close"))
        if low > min(opening, close):
            raise ValueError("low exceeds open or close")
        rows.append(dict(date=row["time"], open=opening, low=low, close_cents=_cents(close)))
    _verify_snapshot(snapshot, d, rows)
    _verify_session_calendar(calendar, card["calendar_sha256"], d["cutoff"], rows)
    if len(rows) != d["sessions"]:
        raise ValueError("snapshot does not cover all sessions")
    return Version(card, snapshot, calendar, rows)
