import {
  advanceReplay, decide, finishReplay, newReplay, prepareReplayThesis, queueReplayExit, REPLAY_CASES,
  replayDecisionEvidence, replayReviewEvidence,
} from "../trade-replay";

test("exports only the locked decision before reveal and binds the review to its exact bytes", () => {
  const sample = REPLAY_CASES[0];
  const provenance = { source: "Local test", snapshotId: "fixture-1", adjustment: "raw" };
  const thesis = prepareReplayThesis({
    reason: "记录当时的判断。\nKeep both lines.", direction: "up", sessions: "2", invalidationPrice: "45",
  }, sample);
  if (!thesis || typeof thesis === "string") throw new Error("expected a valid thesis");
  const before = decide(newReplay(sample), "pass", thesis);
  const decision = replayDecisionEvidence(before, sample, provenance);
  expect(decision).not.toBeNull();
  expect(JSON.parse(decision!)).toEqual({
    schema_version: 3, kind: "replay_thesis_decision", case_id: "DEMO-A", currency: "USD",
    source: { kind: "local_snapshot", label: "Local test", snapshot_id: "fixture-1", adjustment: "raw" },
    cutoff: "2025-03-12", reference_close_cents: 4580, decision: "pass",
    reason: "记录当时的判断。\nKeep both lines.", direction: "up", sessions: 2, invalidation_cents: 4500, trade_stop: 43.5,
  });

  const partial = advanceReplay(before, sample);
  expect(replayDecisionEvidence(partial, sample, provenance)).toBeNull();
  expect(replayReviewEvidence(partial, sample, provenance)).toBeNull();
  const review = JSON.parse(replayReviewEvidence(finishReplay(partial, sample), sample, provenance)!);
  expect(review.decision_json).toBe(decision);
  expect(review.observations).toEqual([
    { date: "2025-03-13", open: sample.bars[28].open, low: sample.bars[28].low, close_cents: 4650 },
    { date: "2025-03-14", open: sample.bars[29].open, low: sample.bars[29].low, close_cents: 4730 },
  ]);
  expect(review.result).toEqual({ date: "2025-03-14", direction_matched: true, invalidated_on: null });
  expect(review.simulation).toEqual({ exit_requested_on: null, entry_rejected: false, fills: [], shares_at_horizon: 0, pnl_cents: "0" });

  const hashed = { ...provenance, snapshotSha256: "a".repeat(64) };
  const boundDecision = replayDecisionEvidence(before, sample, hashed)!;
  expect(JSON.parse(boundDecision)).toMatchObject({
    schema_version: 3, source: { kind: "local_snapshot", snapshot_sha256: hashed.snapshotSha256 },
  });
  expect(JSON.parse(replayReviewEvidence(finishReplay(partial, sample), sample, hashed)!).decision_json).toBe(boundDecision);
});

test("exports stable execution IDs and freezes P/L at the observation deadline", () => {
  const sample = REPLAY_CASES[0];
  const thesis = prepareReplayThesis({
    reason: "Two sessions.", direction: "up", sessions: "2", invalidationPrice: "45",
  }, sample);
  if (!thesis || typeof thesis === "string") throw new Error("expected a valid thesis");
  const opened = advanceReplay(decide(newReplay(sample), "long", thesis), sample);
  const closed = advanceReplay(queueReplayExit(opened), sample);
  expect(JSON.parse(replayReviewEvidence(closed, sample)!).simulation).toEqual({
    exit_requested_on: "2025-03-13", entry_rejected: false,
    fills: [
      { execution_id: "BUY@2025-03-13", date: "2025-03-13", side: "BUY", price_cents: 4570, shares: 45, reason: "next_open" },
      { execution_id: "SELL@2025-03-14", date: "2025-03-14", side: "SELL", price_cents: 4655, shares: 45, reason: "manual" },
    ],
    shares_at_horizon: 0, pnl_cents: "3825",
  });

  const held = advanceReplay(opened, sample);
  const later = finishReplay(queueReplayExit(held), sample);
  expect(later.exit).not.toBeNull();
  expect(replayReviewEvidence(later, sample)).toBe(replayReviewEvidence(held, sample));
  expect(JSON.parse(replayReviewEvidence(held, sample)!).simulation).toMatchObject({
    exit_requested_on: null, shares_at_horizon: 45, pnl_cents: "7200",
  });
});
