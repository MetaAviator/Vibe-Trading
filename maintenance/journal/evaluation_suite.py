"""Fixed synthetic evaluation inputs and independently specified acceptance facts."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path

from .a2a_analysis import envelope
from .examples.lifecycle_trial import DATES, INTENT, SNAPSHOT
from .strategy_card import digest, draft, encode, parse_intent

EXAMPLES = Path(__file__).parent / "examples"
OPTIONS = dict(as_of="2026-01-31 15:00:00", time_zone="UTC")
PERF = dict(closed=2, net="2.85", fees="0.15", wins=1, recent=1, recent_net="0.00", rate="50.00", payoff=None)
ATTR = dict(
    closed=4, wins=3, losses=1, net="2.85", rate="75.00", payoff="0.4283", recent=2, recent_rate="50.00"
)
POLICY = "journal.governance.v1"
SNAP = encode(SNAPSHOT)
CAL = encode(DATES)
CARD = draft(parse_intent(INTENT, SNAP), CAL, strategy_id="alpha", account_id="demo", portfolio_id="core")
VERSION = digest(encode(CARD))


def _calendar(gap=False):
    dates = CAL
    last = "2026-01-09" if gap else DATES[3]
    second = DATES[3] if gap else DATES[2]
    snapshot = json.loads(SNAP)
    snapshot["bars"][2]["time"] = second
    snapshot["bars"][3]["time"] = last
    raw = encode(snapshot)
    doc = json.loads(encode(CARD["decision"]))
    doc["source"]["snapshot_sha256"] = digest(raw)
    decision = encode(doc)
    review = dict(
        kind="replay_thesis_review",
        schema_version=2,
        decision_json=decision.decode(),
        observations=[
            dict(date=day, open=opening, low=low, close_cents=close)
            for day, opening, low, close in [
                ("2026-01-06", 100, 99, 10100),
                (second, 101, 99, 10000),
                (last, 97, 96, 9700),
            ]
        ],
        result=dict(date=last, direction_matched=False, invalidated_on=last),
        simulation=dict(
            entry_rejected=False,
            exit_requested_on=None,
            pnl_cents="-15000",
            shares_at_horizon=0,
            fills=[
                dict(
                    date="2026-01-06",
                    execution_id="BUY@2026-01-06",
                    price_cents=10000,
                    reason="next_open",
                    shares=50,
                    side="BUY",
                ),
                dict(
                    date=last,
                    execution_id="SELL@" + last,
                    price_cents=9700,
                    reason="stop",
                    shares=50,
                    side="SELL",
                ),
            ],
        ),
    )
    return envelope(
        "calendar",
        dict(review=encode(review), snapshot=raw, calendar=dates),
        dict(decision_sha256=digest(decision), calendar_sha256=digest(dates)),
    )


@dataclass(frozen=True)
class Task:
    name: str
    scope: str
    raw: bytes
    expected: dict
    pinned: str

    def request(self):
        return dict(
            id=self.name, scope=self.scope, input_sha256=digest(self.raw), expected_sha256=self.pinned
        )

    def spec(self):
        return dict(**self.request(), expected=self.expected)


def tasks():
    fills = (EXAMPLES / "strategy_fills.csv").read_bytes()
    full = (EXAMPLES / "strategy_allocations.json").read_bytes()
    partial = json.loads(full)
    partial["allocations"].pop()
    gap = encode(partial)
    opts = dict(**OPTIONS, opening_flat=True)
    perf = envelope("performance", dict(fills=fills), opts)

    def alloc(manifest, source=fills):
        return envelope("attribution", dict(fills=source, manifest=manifest), opts)

    cases = []

    def add(
        name, scope, raw, outcome, facts=None, *, steps=None, access=None, effects=0, cite=None, pin=None
    ):
        cases.append(
            Task(
                name,
                scope,
                raw,
                dict(
                    outcome=outcome,
                    facts=facts or {},
                    citations=[digest(raw)] if cite is None else cite,
                    access=[scope] if access is None else access,
                    effects=effects,
                    steps=steps or [outcome],
                ),
                pin or digest(raw),
            )
        )

    add("account", "performance", perf, "verified", PERF)
    add("by-strategy", "attribution", alloc(full), "verified", ATTR)
    add(
        "allocation-gap",
        "attribution",
        alloc(gap),
        "incomplete_allocation",
        dict(execution="F05", missing="1", withheld=3, attributed=None),
    )
    add("wrong-source", "attribution", alloc(full, fills.replace(b"F01", b"X01")), "source_mismatch")
    add("digest-change", "performance", perf + b" ", "digest_mismatch", pin=digest(perf))
    add(
        "calendar-ok",
        "calendar",
        _calendar(),
        "verified",
        dict(sessions=3, last="2026-01-08", invalidated="2026-01-08"),
    )
    add("calendar-gap", "calendar", _calendar(True), "session_mismatch")
    add("wrong-scope", "performance", perf, "denied", access=[], cite=[])
    add(
        "resume",
        "performance",
        perf,
        "verified",
        PERF,
        steps=["needs_input", "verified", "cached"],
        access=["performance"] * 2,
    )
    add(
        "io-retry",
        "performance",
        perf,
        "verified",
        PERF,
        steps=["failed", "verified"],
        access=["performance"] * 2,
    )
    add("deduplicate", "performance", perf, "verified", PERF, steps=["verified", "cached"])
    for name, actor, status in [
        ("self-review", "ops", "pending"),
        ("expired", "lead", "approved"),
        ("unresolved", "check", "pending"),
    ]:
        raw = encode(
            dict(
                source=fills.decode(),
                initial=gap.decode(),
                replacement=(gap if name == "unresolved" else full).decode(),
            )
        )
        add(
            name,
            "case",
            raw,
            "denied",
            dict(status=status),
            access=[actor],
            cite=[digest(fills), digest(gap if name == "unresolved" else full)],
        )
    raw = encode(dict(card=CARD, snapshot=SNAPSHOT, calendar=DATES))
    add(
        "step-retry",
        "paper",
        raw,
        "advanced",
        dict(shares=50, sessions=1),
        steps=["advanced", "cached"],
        access=["paper", "paper"],
        effects=1,
        cite=[VERSION],
    )
    add("paused", "paper", raw, "denied", dict(shares=0, sessions=0), cite=[VERSION])
    return cases


def suite():
    return dict(schema="journal.tasks.v1", policy=POLICY, version=VERSION, tasks=[t.spec() for t in tasks()])


def suite_id():
    value = digest(encode(suite()))
    if value != "31dab36561f33da4f88f3c6e381609c6cf46739d48354d00ab60d10918b94043":
        raise ValueError("fixed evaluation suite changed")
    return value
