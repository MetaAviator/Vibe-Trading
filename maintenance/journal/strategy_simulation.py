"""One historical session per step. No broker, scheduler or market-data connection."""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction

from .replay_session_calendar import verify_review_calendar
from .replay_thesis_evidence import _cents, _fill, _verify_simulation
from .strategy_attribution import attribution
from .strategy_card import Version, digest, encode
from .trade_performance import _fixed


def execution_stamp(fill, index):
    """UTC seconds preserve order only. They are not market timestamps."""
    return f"{fill['date']} 00:00:0{index}"


@dataclass
class Run:
    run_id: str
    spec: Version
    status: str = "running"
    cursor: int = 0
    outcome: str | None = None
    invalidated_on: str | None = None
    shares: int = 0
    rejected: bool = False
    fills: list[dict] = field(default_factory=list)

    def transition(self, action: str) -> None:
        if action == "step" and self.status == "running":
            self._advance()
        elif action == "pause" and self.status == "running":
            self.status = "paused"
        elif action == "resume" and self.status == "paused":
            self.status = "running"
        elif action == "terminate" and self.status in ("running", "paused"):
            self.status = self.outcome = "terminated"
        elif action == "fail" and self.status in ("running", "paused"):
            self.status = self.outcome = "failed"
        elif action == "archive" and self.status in ("completed", "terminated", "failed"):
            self.status = "archived"
        else:
            raise ValueError(f"cannot {action} while {self.status}")

    def _advance(self):
        row = self.spec.rows[self.cursor]
        d = self.spec.decision
        rules = self.spec.card["rules"]
        day = row["date"]
        opening = row["open"]
        stop = d["trade_stop"]
        if self.cursor == 0 and d["decision"] == "long":
            price = _cents(opening)
            risk = price - _cents(stop)
            if risk > 0:
                self.shares = min(rules["cash_cents"] // price, rules["risk_cents"] // risk)
            self.rejected = not self.shares
            if self.shares:
                self.fills.append(_fill("BUY", day, opening, self.shares, "next_open"))
        if self.shares and row["low"] <= stop:
            self.fills.append(_fill("SELL", day, min(opening, stop), self.shares, "stop"))
            self.shares = 0
        diff = row["close_cents"] - d["invalidation_cents"]
        if not self.invalidated_on and (diff <= 0 if d["direction"] == "up" else diff >= 0):
            self.invalidated_on = day
        self.cursor += 1
        if self.cursor == len(self.spec.rows):
            self.status = self.outcome = "completed"
            self.review()

    def simulation(self):
        net = sum((1 if f["side"] == "SELL" else -1) * f["price_cents"] * f["shares"] for f in self.fills)
        if self.shares:
            net += self.shares * self.spec.rows[self.cursor - 1]["close_cents"]
        return dict(
            exit_requested_on=None,
            entry_rejected=self.rejected,
            fills=self.fills.copy(),
            shares_at_horizon=self.shares,
            pnl_cents=str(net),
        )

    def summary(self):
        d = self.spec.decision
        active = self.status in ("running", "paused")
        checks = []
        if active:
            if not self.cursor and d["decision"] == "long":
                checks.append("next_open_entry")
            if self.shares or "next_open_entry" in checks:
                checks.append("trade_stop")
            if self.invalidated_on is None:
                checks.append("close_invalidation")
            checks.append("mark_close")
        return dict(
            next_checks=checks,
            last_close_cents=self.spec.rows[self.cursor - 1]["close_cents"] if self.cursor else None,
            run_id=self.run_id,
            version=self.spec.version,
            status=self.status,
            outcome=self.outcome,
            sessions_seen=self.cursor,
            sessions_total=len(self.spec.rows),
            last_session=self.spec.rows[self.cursor - 1]["date"] if self.cursor else None,
            next_session=self.spec.rows[self.cursor]["date"] if active else None,
            symbol=d["case_id"],
            invalidated_on=self.invalidated_on,
            simulation=self.simulation(),
        )

    def review(self):
        if self.outcome != "completed":
            if self.cursor:
                _verify_simulation(self.simulation(), self.spec.decision, self.spec.rows[: self.cursor])
            return None
        d = self.spec.decision
        last = self.spec.rows[-1]
        change = last["close_cents"] - d["reference_close_cents"]
        decision = encode(d)
        result = dict(
            date=last["date"],
            direction_matched=change > 0 if d["direction"] == "up" else change < 0,
            invalidated_on=self.invalidated_on,
        )
        review = encode(
            dict(
                schema_version=2,
                kind="replay_thesis_review",
                decision_json=decision.decode(),
                observations=self.spec.rows,
                result=result,
                simulation=self.simulation(),
            )
        )
        verify_review_calendar(
            review,
            expected_decision_sha256=digest(decision),
            session_calendar=self.spec.calendar,
            expected_calendar_sha256=self.spec.card["calendar_sha256"],
            snapshot=self.spec.snapshot,
        )
        return review

    def artifacts(self) -> dict[str, bytes]:
        files = {
            "card.json": encode(self.spec.card),
            "decision.json": encode(self.spec.decision),
            "calendar.json": self.spec.calendar,
        }
        review = self.review()
        if review:
            files.update({"review.json": review, "snapshot.json": self.spec.snapshot})
        if not self.fills:
            return files
        csv = ["execution_id,datetime,symbol,side,quantity,price,amount,fee,currency"]
        card = self.spec.card
        allocations = []
        for line, allocation in self.execution_rows():
            csv.append(line)
            allocations.append(allocation)
        source = ("\n".join(csv) + "\n").encode()
        manifest = encode(
            dict(
                schema="journal.allocations.v1",
                account_id=card["account_id"],
                portfolio_id=card["portfolio_id"],
                mode="paper",
                map_sha256=None,
                source_sha256=digest(source),
                runs=[dict(strategy_id=card["strategy_id"], version=self.spec.version, run_id=self.run_id)],
                allocations=allocations,
            )
        )
        report = attribution(
            source,
            manifest,
            as_of=self.spec.rows[self.cursor - 1]["date"] + " 23:59:59",
            time_zone="UTC",
            opening_flat=True,
        )
        files.update({"fills.csv": source, "allocations.json": manifest, "attribution.json": encode(report)})
        return files

    def execution_rows(self):
        """Canonical paper rows. UTC seconds only preserve same-day execution order."""
        decision_id = digest(encode(self.spec.decision))
        for i, f in enumerate(self.fills, 1):
            execution = f"{self.run_id}.{i}"
            stamp = execution_stamp(f, i)
            price = Fraction(f["price_cents"], 100)
            qty = f["shares"]
            line = (
                f"{execution},{stamp},{self.spec.decision['case_id']},{f['side'].lower()},"
                f"{qty},{_fixed(price)},{_fixed(price*qty)},0,USD"
            )
            yield line, dict(
                execution_id=execution,
                quantity=str(qty),
                run_id=self.run_id,
                decision_id=decision_id,
                order_id=execution,
            )
