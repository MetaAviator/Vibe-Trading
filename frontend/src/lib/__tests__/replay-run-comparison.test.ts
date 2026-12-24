import { compareReplayRunSummaries, type ReplayRunSummary } from "@/lib/replay-run-summary";

const buy = { id: "BUY@2025-03-13", date: "2025-03-13", side: "BUY" as const, shares: 45, priceCents: 4570 };
const sold = { id: "SELL@2025-03-14", date: "2025-03-14", side: "SELL" as const, shares: 45, priceCents: 4655 };
const hold: ReplayRunSummary = {
  decisionSha256: "1".repeat(64), reviewSha256: "2".repeat(64), verifierSha256: "3".repeat(64), reviewHashChecked: true,
  calendarSha256: "a".repeat(64), calendarVerifierSha256: "b".repeat(64),
  snapshotSha256: "4".repeat(64), observations: [
    { date: "2025-03-13", open: 45.70, low: 44.00, close_cents: 4500 },
    { date: "2025-03-14", open: 46.55, low: 46.00, close_cents: 4730 },
  ],
  firstObservation: "2025-03-13", lastObservation: "2025-03-14", horizonCloseCents: 4730,
  stop: 43.50, exitRequestedOn: null, sharesAtHorizon: 45, pnlCents: "7200",
  fills: [buy],
  execution: {
    initial_cash_cents: 1_000_000, risk_budget_cents: 10_000, fees_cents: 0, slippage_cents: 0,
    entry_fill: "next_session_open", requested_exit_fill: "next_session_open",
    stop_fill: { open_at_or_below_stop: "session_open", stop_touched_intraday: "stop_price" },
    horizon_mark: "last_observation_close",
  },
};
const manual: ReplayRunSummary = {
  ...hold, reviewSha256: "5".repeat(64), exitRequestedOn: "2025-03-13", sharesAtHorizon: 0, pnlCents: "3825",
  fills: [buy, sold],
};

test("explains the exact price difference between a sale and an open position", () => {
  expect(compareReplayRunSummaries(manual, hold)).toEqual({
    status: "ready", shares: 45, differenceCents: "3375",
    left: { kind: "sale", priceCents: 4655, date: "2025-03-14", executionId: sold.id },
    right: { kind: "mark", priceCents: 4730, date: "2025-03-14", executionId: null },
  });
  expect(compareReplayRunSummaries(hold, manual)).toMatchObject({ status: "ready", differenceCents: "-3375" });
});

test.each([
  [hold, "sameRun"],
  [{ ...manual, calendarSha256: null }, "calendarRequired"],
  [{ ...manual, calendarSha256: "bad" }, "calendarRequired"],
  [{ ...manual, calendarSha256: "8".repeat(64) }, "differentCalendar"],
  [{ ...manual, calendarVerifierSha256: "8".repeat(64) }, "differentInputs"],
  [{ ...manual, snapshotSha256: null }, "unbound"],
  [{ ...manual, snapshotSha256: "6".repeat(64) }, "differentInputs"],
  [{ ...manual, decisionSha256: "6".repeat(64) }, "differentInputs"],
  [{ ...manual, verifierSha256: "6".repeat(64) }, "differentInputs"],
  [{ ...manual, observations: [{ ...hold.observations[0] as object, open: 45.71 }, hold.observations[1]] }, "differentInputs"],
  [{ ...manual, exitRequestedOn: null }, "sameExit"],
  [{ ...manual, fills: [buy, { ...sold, shares: 44 }] }, "inconsistentFills"],
  [{ ...manual, pnlCents: "0" }, "inconsistentFills"],
])("rejects a pair whose evidence does not support attributing its difference to one setting (%#)", (candidate, status) => {
  expect(compareReplayRunSummaries(hold, candidate as ReplayRunSummary)).toEqual({ status });
});
