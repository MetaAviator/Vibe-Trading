import {
  advanceReplay, decide, finishReplay, newReplay, prepareReplayThesis, REPLAY_CASES,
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
    schema_version: 1, kind: "replay_thesis_decision", case_id: "DEMO-A", currency: "USD",
    source: { kind: "local_snapshot", label: "Local test", snapshot_id: "fixture-1", adjustment: "raw" },
    cutoff: "2025-03-12", reference_close_cents: 4580, decision: "pass",
    reason: "记录当时的判断。\nKeep both lines.", direction: "up", sessions: 2, invalidation_cents: 4500,
  });

  const partial = advanceReplay(before, sample);
  expect(replayDecisionEvidence(partial, sample, provenance)).toBeNull();
  expect(replayReviewEvidence(partial, sample, provenance)).toBeNull();
  const review = JSON.parse(replayReviewEvidence(finishReplay(partial, sample), sample, provenance)!);
  expect(review.decision_json).toBe(decision);
  expect(review.observations).toEqual([
    { date: "2025-03-13", close_cents: 4650 },
    { date: "2025-03-14", close_cents: 4730 },
  ]);
  expect(review.result).toEqual({ date: "2025-03-14", direction_matched: true, invalidated_on: null });

  const hashed = { ...provenance, snapshotSha256: "a".repeat(64) };
  const boundDecision = replayDecisionEvidence(before, sample, hashed)!;
  expect(JSON.parse(boundDecision)).toMatchObject({
    schema_version: 2, source: { kind: "local_snapshot", snapshot_sha256: hashed.snapshotSha256 },
  });
  expect(JSON.parse(replayReviewEvidence(finishReplay(partial, sample), sample, hashed)!).decision_json).toBe(boundDecision);
});
