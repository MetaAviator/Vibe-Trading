import { createHash, webcrypto } from "node:crypto";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { loadReplayHistory, saveReplayHistory } from "@/lib/trade-replay-history";
import {
  advanceReplay, decide, finishReplay, newReplay, prepareReplayThesis, queueReplayExit,
  REPLAY_CASES, replayDecisionEvidence, replayReviewEvidence,
} from "@/lib/trade-replay";
import { TradeReplay } from "../TradeReplay";

vi.mock("@/components/charts/CandlestickChart", () => ({
  CandlestickChart: () => null,
}));

function click(label: string) {
  fireEvent.click(screen.getByRole("button", { name: label, exact: true }));
}

function lock(reason: string, decision: "Go long" | "Pass") {
  fireEvent.click(screen.getByText("Record a thesis (optional)"));
  fireEvent.change(screen.getByLabelText("Reason for your view"), { target: { value: reason } });
  fireEvent.change(screen.getByLabelText("Observation sessions"), { target: { value: "2" } });
  fireEvent.change(screen.getByLabelText("Invalidation price (USD)"), { target: { value: "45" } });
  click(decision);
}

beforeEach(() => localStorage.clear());

test("binds the run summary to both saved files and rejects changed results with the same digests", async () => {
  vi.stubGlobal("crypto", webcrypto);
  try {
    const sample = REPLAY_CASES[0];
    const thesis = prepareReplayThesis({ reason: "Run summary comparison", direction: "up", sessions: "2", invalidationPrice: "45" }, sample);
    if (!thesis || typeof thesis === "string") throw new Error("invalid fixture");
    const locked = decide(newReplay(sample), "long", thesis);
    const first = advanceReplay(locked, sample);
    const decisionFile = replayDecisionEvidence(locked, sample)!;
    const reviewFile = replayReviewEvidence(advanceReplay(queueReplayExit(first), sample), sample)!;
    const alternate = replayReviewEvidence(advanceReplay(first, sample), sample)!;
    const sha = (bytes: string) => createHash("sha256").update(bytes).digest("hex");
    const { source, trade_stop: stop } = JSON.parse(decisionFile);
    const { simulation, result, observations } = JSON.parse(reviewFile);
    const last = observations[observations.length - 1];
    const expected = {
      kind: "trade_replay_run_summary", schema_version: 1,
      evidence: {
        decision_sha256: sha(decisionFile), review_sha256: sha(reviewFile), verifier_sha256: "b".repeat(64),
        decision_schema_version: 3, review_schema_version: 2, producer_revision: null, review_hash_checked: true,
      },
      instrument: { case_id: sample.id, currency: "USD", market: null },
      source: { ...source, snapshot_checked: false, available_at_decision: null, session_calendar_verified: false },
      window: {
        granularity: "daily", cutoff: thesis.cutoff, first_observation: observations[0].date,
        last_observation: last.date, snapshot_through_cutoff: null,
      },
      parameters: {
        decision: "long", direction: "up", reason: thesis.reason, sessions: 2, invalidation_cents: 4500,
        trade_stop_usd: stop, exit_requested_on: simulation.exit_requested_on,
      },
      execution: {
        initial_cash_cents: 1_000_000, risk_budget_cents: 10_000, fees_cents: 0, slippage_cents: 0,
        entry_fill: "next_session_open", requested_exit_fill: "next_session_open",
        stop_fill: { stop_touched_intraday: "stop_price", open_at_or_below_stop: "session_open" },
        horizon_mark: "last_observation_close",
      },
      result: {
        reference_close_cents: thesis.closeCents, horizon_close_cents: last.close_cents,
        direction_matched: result.direction_matched, invalidated_on: result.invalidated_on,
        price_change_percent: "3.28", simulation,
      },
    };
    expect(saveReplayHistory({ id: "run-summary", savedAt: "2026-12-08T00:00:00Z", decisionFile, reviewFile })).toBe(true);
    render(<TradeReplay />, { wrapper: MemoryRouter });
    fireEvent.click(screen.getByText("Judgment history", { exact: true }));
    fireEvent.click(screen.getByText("Review saved", { exact: false }));
    const title = screen.getByText("Replay run summary", { exact: true });
    fireEvent.click(title);
    const panel = within(title.closest("details")!);
    const open = (value: object) => {
      const text = JSON.stringify(value);
      const file = Object.assign(new File([text], "summary.json"), { text: async () => text });
      fireEvent.change(panel.getByLabelText("Open run summary JSON"), { target: { files: [file] } });
    };
    open(expected);
    expect(await panel.findByRole("status")).toHaveTextContent("Matches the saved decision and review");
    expect(panel.getByText("38.25 USD")).toBeInTheDocument();
    expect(panel.getByText(/SELL@2025-03-14.*45.*46.55 USD/)).toBeInTheDocument();
    expect(panel.getByRole("button", { name: "Add to comparison" })).toBeDisabled();
    expect(panel.getByText(/generate both summaries/)).toBeInTheDocument();
    const checked = (json: string, digest = sha(json)) => ({
      ...expected, schema_version: 2, source: { ...expected.source, session_calendar_verified: true },
      evidence: { ...expected.evidence, calendar_verifier_sha256: "a".repeat(64) },
      session_calendar: { json, sha256: digest },
    });
    const dates = '["2025-03-12","2025-03-13","2025-03-14"]';
    open(checked(dates));
    expect(await panel.findByText(sha(dates))).toBeInTheDocument();
    expect(panel.getByText(/snapshot bound by SHA256/)).toBeInTheDocument();
    for (const invalid of [
      checked(dates + " ", sha(dates)), checked("[]"), checked("{"),
      checked('["2025-03-12","2025-03-14"]'), checked('["2025-03-12","2025-03-13","2025-03-15"]'),
      checked('["2025-02-30","2025-03-12","2025-03-13","2025-03-14"]'),
      checked('["2025-03-12","2025-03-13","2025-03-14","2025-03-14"]'),
      { ...checked(dates), session_calendar: undefined },
    ]) {
      open(invalid);
      expect(await panel.findByRole("alert")).toHaveTextContent("calendar evidence");
      expect(panel.queryByText("38.25 USD")).not.toBeInTheDocument();
    }

    for (const different of [
      { ...expected, evidence: { ...expected.evidence, review_sha256: sha(alternate) } },
      { ...expected, execution: { ...expected.execution, fees_cents: 1 } },
      { ...expected, result: { ...expected.result, simulation: { ...simulation, pnl_cents: "7200" } } },
    ]) {
      open(different);
      expect(await panel.findByRole("alert")).toHaveTextContent("does not match");
      expect(panel.queryByText("38.25 USD")).not.toBeInTheDocument();
    }
    open(expected);
    await panel.findByRole("status");
    fireEvent.click(panel.getByRole("button", { name: "Clear run summary" }));
    expect(panel.queryByRole("status")).not.toBeInTheDocument();
    expect(loadReplayHistory()![0]).toMatchObject({ decisionFile, reviewFile });
    vi.stubGlobal("crypto", {});
    open(expected);
    expect(await panel.findByRole("alert")).toHaveTextContent("SHA256 is unavailable");
  } finally {
    vi.unstubAllGlobals();
  }
});

test("reopens distinct judgments and replaces the pending entry with its actual review", () => {
  const firstPage = render(<TradeReplay />, { wrapper: MemoryRouter });
  lock("First judgment", "Go long");
  expect(loadReplayHistory()).toEqual([]);
  click("Save locked judgment to history");
  const [savedDecision] = loadReplayHistory()!;
  expect(savedDecision.reviewFile).toBeNull();
  click("Next session");
  click("Queue exit");
  click("Next session");
  click("Save review to history");
  const [savedReview] = loadReplayHistory()!;
  expect(savedReview.id).toBe(savedDecision.id);
  expect(savedReview.decisionFile).toBe(savedDecision.decisionFile);
  expect(savedReview.outcome).toMatchObject({ executionIds: ["BUY@2025-03-13", "SELL@2025-03-14"], pnlCents: "3825" });
  expect(saveReplayHistory(savedDecision)).toBe(false);
  expect(loadReplayHistory()![0].reviewFile).toBe(savedReview.reviewFile);

  click("Restart");
  lock("Second judgment", "Pass");
  click("Save locked judgment to history");
  expect(loadReplayHistory()).toHaveLength(2);
  firstPage.unmount();

  render(<TradeReplay />, { wrapper: MemoryRouter });
  const historySummary = screen.getByText("Judgment history", { exact: true });
  fireEvent.click(historySummary);
  const history = within(historySummary.closest("details")!);
  const completed = history.getByText("Review saved", { exact: false });
  const pending = history.getByText("Review not saved", { exact: false });
  fireEvent.click(completed);
  fireEvent.click(pending);
  expect(history.getByText("First judgment")).toBeInTheDocument();
  expect(history.getByText("Second judgment")).toBeInTheDocument();
  expect(history.getByText("P/L at review deadline · +38.25 USD")).toBeInTheDocument();
  expect(history.getByRole("button", { name: "Download review evidence" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Next session" })).toBeDisabled();

  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  try {
    fireEvent.click(within(pending.closest("details")!).getByRole("button", { name: "Remove saved judgment" }));
    expect(loadReplayHistory()).toHaveLength(1);
    expect(history.queryByText("Second judgment")).not.toBeInTheDocument();
  } finally {
    confirm.mockRestore();
  }
});

test("browser write failure preserves replay and evidence download", () => {
  render(<TradeReplay />, { wrapper: MemoryRouter });
  lock("Storage may be blocked", "Pass");
  const store = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("quota"); });
  try {
    click("Save locked judgment to history");
    expect(screen.getByRole("alert")).toHaveTextContent("Could not save");
    expect(screen.getByRole("button", { name: "Download locked decision" })).toBeEnabled();
    expect(loadReplayHistory()).toEqual([]);
  } finally {
    store.mockRestore();
  }
});

test("filters saved views by asset and direction without combining synthetic and imported aliases", () => {
  function saveNote(id: string, sample: typeof REPLAY_CASES[number], direction: "up" | "down", review: boolean,
    provenance?: { source: string; snapshotId: string; adjustment: string }) {
    const reference = sample.bars[sample.decisionIndex].close;
    const thesis = prepareReplayThesis({
      reason: id, direction, sessions: "1",
      invalidationPrice: (reference + (direction === "up" ? -1 : 1)).toFixed(2),
    }, sample);
    if (!thesis || typeof thesis === "string") throw new Error("invalid fixture");
    const state = decide(newReplay(sample), "pass", thesis);
    expect(saveReplayHistory({
      id, savedAt: "2026-12-02T12:00:00.000Z", decisionFile: replayDecisionEvidence(state, sample, provenance)!,
      reviewFile: review ? replayReviewEvidence(finishReplay(state, sample), sample, provenance) : null,
    })).toBe(true);
  }

  saveNote("Synthetic bullish", REPLAY_CASES[0], "up", true);
  saveNote("Synthetic bearish", REPLAY_CASES[0], "down", false);
  saveNote("Imported alias", REPLAY_CASES[0], "down", false, { source: "Fixture source", snapshotId: "alias", adjustment: "raw" });
  saveNote("Second asset", REPLAY_CASES[1], "up", false);

  render(<TradeReplay />, { wrapper: MemoryRouter });
  const summary = screen.getByText("Judgment history", { exact: true });
  fireEvent.click(summary);
  const history = within(summary.closest("details")!);
  const asset = history.getByLabelText("Asset");
  const direction = history.getByLabelText("Expected direction");
  const chooseAsset = (label: string) => fireEvent.change(asset, {
    target: { value: (history.getByRole("option", { name: label }) as HTMLOptionElement).value },
  });

  chooseAsset("DEMO-A · Synthetic data");
  expect(history.getByText("Bullish 1 · Bearish 1 · Reviewed 1")).toBeInTheDocument();
  expect(history.getByText("Synthetic bullish")).toBeInTheDocument();
  expect(history.getByText("Synthetic bearish")).toBeInTheDocument();
  expect(history.queryByText("Imported alias")).not.toBeInTheDocument();
  expect(history.queryByText("Second asset")).not.toBeInTheDocument();
  fireEvent.change(direction, { target: { value: "down" } });
  expect(history.queryByText("Synthetic bullish")).not.toBeInTheDocument();
  expect(history.getByText("Synthetic bearish")).toBeInTheDocument();
  chooseAsset("DEMO-A · Local snapshot");
  expect(history.getByText("Imported alias")).toBeInTheDocument();
  expect(history.getByText("Fixture source")).toBeInTheDocument();
  fireEvent.change(direction, { target: { value: "up" } });
  expect(history.getByText("No judgments match these filters.")).toBeInTheDocument();
  expect(screen.getByLabelText("Practice case")).toHaveValue("DEMO-A");
});

test("opens a research summary only for the selected imported asset without changing saved evidence", async () => {
  const sample = { ...REPLAY_CASES[0], id: "AAA" };
  const thesis = prepareReplayThesis({ reason: "Original judgment", direction: "up", sessions: "1", invalidationPrice: "45" }, sample);
  if (!thesis || typeof thesis === "string") throw new Error("invalid fixture");
  const state = decide(newReplay(sample), "pass", thesis);
  const decisionFile = replayDecisionEvidence(state, sample, { source: "A local snapshot", snapshotId: "snapshot-a", adjustment: "raw" })!;
  expect(saveReplayHistory({ id: "aaa", savedAt: "2026-12-02T12:00:00Z", decisionFile, reviewFile: null })).toBe(true);
  const view = render(<TradeReplay />, { wrapper: MemoryRouter });
  const chooseAsset = () => {
    const summary = screen.getByText("Judgment history", { exact: true });
    fireEvent.click(summary);
    const history = within(summary.closest("details")!);
    fireEvent.change(history.getByLabelText("Asset"), {
      target: { value: (history.getByRole("option", { name: "AAA · Local snapshot" }) as HTMLOptionElement).value },
    });
    return history;
  };
  const history = chooseAsset();
  const base = {
    package_id: "a".repeat(64), archive_sha256: "b".repeat(64), snapshot_sha256: "c".repeat(64),
    price_field: "closeunadj", price_basis: "unadjusted", rows: 4,
  };
  const coverage = { first_date: "2026-01-02", last_date: "2026-01-05", rows: 2 };
  const open = (summary: object, label = "Open research verification summary") => {
    const text = JSON.stringify(summary);
    const file = Object.assign(new File([text], "research.json"), { text: async () => text });
    fireEvent.change(history.getByLabelText(label), { target: { files: [file] } });
  };
  open({ ...base, observed_coverage: { BBB: coverage } });
  expect(await history.findByRole("alert")).toHaveTextContent("no coverage for this ticker");
  open({ ...base, price_basis: "split_adjusted", observed_coverage: { AAA: coverage } });
  expect(await history.findByRole("alert")).toHaveTextContent("valid research verification summary");
  open({ ...base, observed_coverage: { AAA: { ...coverage, last_date: "2026-02-30" } } });
  expect(await history.findByRole("alert")).toHaveTextContent("valid research verification summary");
  open({ ...base, observed_coverage: { AAA: coverage, BBB: coverage } });
  expect(await history.findByText("2026-01-02 – 2026-01-05 · 2")).toBeInTheDocument();
  expect(history.getByText("closeunadj · unadjusted")).toBeInTheDocument();
  expect(history.getByText("Not recorded in the summary")).toBeInTheDocument();
  expect(history.getByText(base.package_id)).toBeInTheDocument();
  expect(history.getByText(base.archive_sha256)).toBeInTheDocument();
  expect(history.getByText(base.snapshot_sha256)).toBeInTheDocument();
  const receiptLabel = "Open security identity receipt";
  expect(history.queryByLabelText(receiptLabel)).not.toBeInTheDocument();
  const provenance = {
    source: "Sharadar", table: "stocks/SEP", manifest_sha256: "d".repeat(64),
    extracted_at: "2026-01-07T10:20:30", extracted_at_timezone: "unknown",
    extracted_at_evidence: "local_manifest_record", point_in_time_verified: false, security_identity_basis: "ticker_only",
  };
  open({ ...base, observed_coverage: { AAA: coverage }, provenance: { ...provenance, point_in_time_verified: true } });
  expect(await history.findByRole("alert")).toHaveTextContent("valid research verification summary");
  open({ ...base, observed_coverage: { AAA: coverage }, provenance });
  expect(await history.findByText("Sharadar · stocks/SEP")).toBeInTheDocument();
  expect(history.getByText("2026-01-07T10:20:30 · Timezone unknown")).toBeInTheDocument();
  expect(history.getByText("Ticker only · permanent ID unverified")).toBeInTheDocument();
  expect(history.getByText("Unverified", { exact: true })).toBeInTheDocument();
  expect(history.getByText(provenance.manifest_sha256)).toBeInTheDocument();
  const match = { status: "matched", permaticker: "fixture-id", first_price_date: "2026-01-01", last_price_date: "2026-01-06" };
  const receipt = {
    package_id: base.package_id, archive_sha256: base.archive_sha256, price_snapshot_sha256: base.snapshot_sha256,
    source_manifest_sha256: provenance.manifest_sha256, price_extracted_at: provenance.extracted_at,
    price_extracted_at_timezone: provenance.extracted_at_timezone, identity_source: "Sharadar TICKERS stocks",
    ticker_snapshot_sha256: "e".repeat(64), ticker_extracted_at: "2026-01-08T08:00:00+00:00",
    ticker_extracted_at_timezone: "recorded_in_timestamp", point_in_time_verified: false, matches: { AAA: match },
  };
  open({ ...receipt, source_manifest_sha256: "f".repeat(64) }, receiptLabel);
  expect(await history.findByRole("alert")).toHaveTextContent("different research package or source manifest");
  open({ ...receipt, matches: { BBB: match } }, receiptLabel);
  expect(await history.findByRole("alert")).toHaveTextContent("does not include this ticker");
  open({ ...receipt, matches: { AAA: { ...match, last_price_date: "2026-01-04" } } }, receiptLabel);
  expect(await history.findByRole("alert")).toHaveTextContent("valid security identity receipt");
  open(receipt, receiptLabel);
  expect(await history.findByText("fixture-id")).toBeInTheDocument();
  expect(history.getByText(receipt.ticker_snapshot_sha256)).toBeInTheDocument();
  expect(history.getByText(receipt.ticker_extracted_at)).toBeInTheDocument();
  expect(history.queryByText("Ticker only · permanent ID unverified")).not.toBeInTheDocument();
  expect(history.getByText("Unverified", { exact: true })).toBeInTheDocument();
  open({ ...receipt, package_id: "f".repeat(64) }, receiptLabel);
  expect(await history.findByRole("alert")).toHaveTextContent("different research package or source manifest");
  expect(history.getByText("fixture-id")).toBeInTheDocument();
  open({ ...receipt, matches: { AAA: { status: "ambiguous", candidates: 2 } } }, receiptLabel);
  expect(await history.findByText("2 possible identities overlap the observed window.")).toBeInTheDocument();
  expect(history.queryByText("fixture-id")).not.toBeInTheDocument();
  open({ ...base, package_id: "f".repeat(64), observed_coverage: { AAA: coverage }, provenance });
  expect(await history.findByText("f".repeat(64))).toBeInTheDocument();
  expect(history.queryByText(receipt.ticker_snapshot_sha256)).not.toBeInTheDocument();
  expect(history.getByText("Original judgment")).toBeInTheDocument();
  fireEvent.change(history.getByLabelText("Asset"), { target: { value: "" } });
  expect(history.queryByText(base.package_id)).not.toBeInTheDocument();
  expect(loadReplayHistory()![0].decisionFile).toBe(decisionFile);
  expect(screen.getByLabelText("Practice case")).toHaveValue("DEMO-A");
  view.unmount();
  render(<TradeReplay />, { wrapper: MemoryRouter });
  expect(chooseAsset().queryByText(base.package_id)).not.toBeInTheDocument();
});
