import { createHash, webcrypto } from "node:crypto";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { loadReplayHistory, saveReplayHistory } from "@/lib/trade-replay-history";
import { decide, finishReplay, newReplay, prepareReplayThesis, REPLAY_CASES, replayDecisionEvidence, replayReviewEvidence } from "@/lib/trade-replay";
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

test("shows a Form 4 receipt for an indexed ticker and checks its cutoff without changing the judgment", async () => {
  const sample = { ...REPLAY_CASES[0], id: "AAA" };
  const thesis = prepareReplayThesis({ reason: "Prior judgment", direction: "up", sessions: "1", invalidationPrice: "45" }, sample);
  if (!thesis || typeof thesis === "string") throw new Error("invalid fixture");
  const state = decide(newReplay(sample), "pass", thesis);
  const decisionFile = replayDecisionEvidence(state, sample, { source: "Local bars", snapshotId: "fixture-a", adjustment: "raw" })!;
  expect(saveReplayHistory({ id: "aaa", savedAt: "2026-12-02T12:00:00Z", decisionFile, reviewFile: null })).toBe(true);
  render(<TradeReplay />, { wrapper: MemoryRouter });
  const historySummary = screen.getByText("Judgment history", { exact: true });
  fireEvent.click(historySummary);
  const history = within(historySummary.closest("details")!);
  const asset = history.getByLabelText("Asset");
  const selected = (history.getByRole("option", { name: "AAA · Local snapshot" }) as HTMLOptionElement).value;
  fireEvent.change(asset, { target: { value: selected } });
  const panel = within(history.getByRole("region", { name: "SEC Form 4 reference · AAA" }));
  const openReceipt = (value: object, label = "Open Form 4 timeline receipt") => {
    const text = JSON.stringify(value);
    const file = Object.assign(new File([text], "form4.json"), { text: async () => text });
    fireEvent.change(panel.getByLabelText(label), { target: { files: [file] } });
  };
  const receipt = {
    schema_version: 1, kind: "sec_form4_filing_index", indexed_cik: "0000000420",
    accession_number: "0000000123-26-000001", form: "4", period_of_report: "2026-01-02",
    filing_date: "2026-01-06", edgar_accepted_at: "2026-01-06T22:30:00Z", first_public_at: null,
    retrieved_at: "2026-01-07T00:45:00.000002Z", retrieval_evidence: "caller_recorded",
    as_of: "2026-01-07T08:45:00.000001+08:00", retrieved_by_cutoff: false,
    source: {
      url: "https://data.sec.gov/submissions/CIK0000000420.json", sha256: "a".repeat(64),
      retrieved_from: "https://index-archive.example/CIK0000000420.json",
    },
  };
  openReceipt(receipt);
  expect(await panel.findByRole("alert")).toHaveTextContent("no SEC index ticker codes");
  openReceipt({ ...receipt, indexed_tickers: ["AAA"] });
  expect(await panel.findByText("Form 4 · 0000000123-26-000001")).toBeInTheDocument();
  expect(panel.getByText("Retrieval was recorded after the receipt cutoff.")).toBeInTheDocument();
  expect(panel.getByText("2026-01-06T22:30:00Z")).toBeInTheDocument();
  expect(panel.getByText("Not recorded")).toBeInTheDocument();
  expect(panel.getByRole("link", { name: "SEC index" })).toHaveAttribute("href", receipt.source.url);
  expect(panel.getByText(receipt.source.retrieved_from)).toBeInTheDocument();
  const derivative = {
    table: "derivative", row: 1, transaction_date: "2026-01-02", transaction_code: "A",
    security_title: "Synthetic restricted stock unit", shares: "40.000", price_per_share: null,
    acquired_disposed: "A", ownership: null, footnote_ids: ["F2"],
  };
  const originalText = "\uFEFF<SEC-DOCUMENT>fixture\r\n";
  const sourceSha256 = createHash("sha256").update(originalText).digest("hex");
  const submission = {
    schema_version: 1, kind: "sec_form4_complete_submission", issuer_cik: receipt.indexed_cik,
    accession_number: receipt.accession_number, form: receipt.form, filing_date: receipt.filing_date,
    period_of_report: receipt.period_of_report, reported_issuer_ticker: "OLD",
    edgar_accepted_at_local: "2026-01-06T17:30:00", edgar_acceptance_offset: null, first_public_at: null,
    retrieved_at: "2026-01-07T02:00:00Z", retrieval_evidence: "caller_recorded",
    as_of: "2026-01-07T03:00:00Z", retrieved_by_cutoff: true,
    source: {
      url: "https://www.sec.gov/Archives/edgar/data/420/000000012326000001/0000000123-26-000001.txt",
      sha256: sourceSha256, retrieved_from: "https://filing-archive.example/complete.txt",
    },
    transactions: [
      { ...derivative, table: "non_derivative", shares: "100.2500", price_per_share: "12.3750", footnote_ids: ["F1"] },
      derivative,
      { ...derivative, row: 2, footnote_ids: ["F3"] },
    ],
  };
  const openSubmission = (value: object) => openReceipt(value, "Open Form 4 transaction receipt");
  openSubmission({ ...submission, issuer_cik: "0000000421" });
  expect(await panel.findByRole("alert")).toHaveTextContent("refers to a different filing");
  expect(panel.queryByRole("table")).not.toBeInTheDocument();
  openSubmission(submission);
  const table = within(await panel.findByRole("table", { name: "Reported transactions" }));
  expect(table.getByRole("row", { name: /Table I · 1/ })).toHaveTextContent("100.250012.3750F1");
  expect(table.getByRole("row", { name: /Table II · 1/ })).toHaveTextContent("40.000Not recordedF2");
  expect(table.getByRole("row", { name: /Table II · 2/ })).toHaveTextContent("40.000Not recordedF3");
  expect(panel.getByRole("link", { name: "SEC complete submission text" })).toHaveAttribute("href", submission.source.url);
  expect(panel.getByText(submission.source.retrieved_from)).toBeInTheDocument();
  expect(panel.getByText(submission.source.sha256)).toBeInTheDocument();
  expect(panel.getByText("OLD")).toBeInTheDocument();
  expect(panel.getByText("EDGAR acceptance in the header (offset unknown)")).toBeInTheDocument();
  expect(panel.getByText("Retrieval was recorded by the receipt cutoff.")).toBeInTheDocument();
  const openOriginal = (content: string) => {
    const bytes = new TextEncoder().encode(content);
    const file = Object.assign(new File([content], "complete.txt"), { arrayBuffer: async () => bytes.buffer });
    fireEvent.change(panel.getByLabelText("Check saved Form 4 text"), { target: { files: [file] } });
  };
  try {
    vi.stubGlobal("crypto", webcrypto);
    openOriginal(originalText.replace("\r\n", "\n"));
    expect(await panel.findByText("The file's SHA256 differs from this receipt.")).toBeInTheDocument();
    openOriginal(originalText);
    expect(await panel.findByText("The file's SHA256 matches this receipt.")).toBeInTheDocument();
    openSubmission({ ...submission, source: { ...submission.source, sha256: "f".repeat(64) } });
    await panel.findByText("f".repeat(64));
    expect(panel.queryByText("The file's SHA256 matches this receipt.")).not.toBeInTheDocument();
    vi.stubGlobal("crypto", {});
    openOriginal(originalText);
    expect(await panel.findByText(/SHA256 is unavailable in this browser/)).toBeInTheDocument();
  } finally {
    vi.unstubAllGlobals();
  }
  openSubmission(submission);
  await panel.findByText(sourceSha256);
  expect(panel.queryByText(/SHA256 is unavailable in this browser/)).not.toBeInTheDocument();
  openSubmission({ ...submission, source: { ...submission.source, url: "https://example.test/other.txt" } });
  expect(await panel.findByRole("alert")).toHaveTextContent("valid Form 4 transaction receipt");
  expect(table.getByText("F3")).toBeInTheDocument();
  openSubmission({ ...submission, source: { ...submission.source, retrieved_from: "https://example.test/file?token=example" } });
  expect(await panel.findByRole("alert")).toHaveTextContent("valid Form 4 transaction receipt");
  openSubmission({ ...submission, transactions: Array.from({ length: 26 }, (_, index) => ({ ...derivative, row: index + 1 })) });
  expect(await panel.findByText("Rows 1–25 of 26")).toBeInTheDocument();
  expect(table.queryByText("Table II · 26")).not.toBeInTheDocument();
  fireEvent.click(panel.getByRole("button", { name: "Next rows" }));
  expect(panel.getByText("Rows 26–26 of 26")).toBeInTheDocument();
  expect(table.getByText("Table II · 26")).toBeInTheDocument();
  openSubmission({ ...submission, transactions: [] });
  expect(await panel.findByText("The receipt contains no transaction rows.")).toBeInTheDocument();

  const compareSummary = panel.getByText("Compare index snapshots");
  fireEvent.click(compareSummary);
  const comparison = within(compareSummary.closest("details")!);
  const comparisonReceipt = {
    ...receipt, indexed_tickers: ["AAA"], edgar_accepted_at: "2026-01-07T02:30:00Z",
    source: { ...receipt.source, sha256: "d".repeat(64), retrieved_from: "https://second.example/index.json" },
  };
  const openComparison = (value: object) => openReceipt(value, "Open comparison timeline receipt");
  openComparison(comparisonReceipt);
  expect(await comparison.findByRole("status")).toHaveTextContent("Acceptance times differ by 4 hours.");
  expect(comparison.getByText(receipt.source.retrieved_from)).toBeInTheDocument();
  expect(comparison.getByText(comparisonReceipt.source.retrieved_from)).toBeInTheDocument();
  const compared = within(comparison.getByRole("table", { name: "Compare index snapshots" }));
  expect(compared.getByRole("row", { name: /Acceptance timestamp/ }))
    .toHaveTextContent("2026-01-06T22:30:00Z2026-01-07T02:30:00ZDifferent");
  expect(compared.getByRole("row", { name: /Period of report/ })).toHaveTextContent("Match");

  openComparison({ ...comparisonReceipt, accession_number: "0000000123-26-000003" });
  expect(await comparison.findByRole("alert")).toHaveTextContent("different issuer or accession");
  expect(comparison.getByRole("status")).toHaveTextContent("4 hours");
  openComparison({ ...comparisonReceipt, edgar_accepted_at: "2026-01-07T06:30:00+08:00" });
  expect(await comparison.findByText("All compared fields agree.")).toBeInTheDocument();
  openComparison({ ...comparisonReceipt, edgar_accepted_at: "2026-01-07T06:30:00.000001+08:00" });
  expect(await comparison.findByText(/times differ by 0\.000001 seconds/)).toBeInTheDocument();
  openComparison({ ...comparisonReceipt, edgar_accepted_at: null });
  expect(await comparison.findByText("Some fields cannot be compared.")).toBeInTheDocument();
  expect(compared.getByRole("row", { name: /Acceptance timestamp/ })).toHaveTextContent("Missing value");
  openComparison({ ...receipt, indexed_tickers: ["AAA"] });
  expect(await comparison.findByText("Both receipts cite the same snapshot SHA256.")).toBeInTheDocument();
  fireEvent.click(comparison.getByRole("button", { name: "Clear comparison" }));
  expect(comparison.queryByRole("table")).not.toBeInTheDocument();
  expect(panel.getByText("The receipt contains no transaction rows.")).toBeInTheDocument();
  openComparison(comparisonReceipt);
  await comparison.findByText(/times differ by 4 hours/);

  const mode = panel.getByLabelText("Transaction view");
  fireEvent.change(mode, { target: { value: "cutoff" } });
  const cutoffInput = panel.getByLabelText("Research cutoff (with UTC offset)");
  const changeCutoff = (value: string) => fireEvent.change(cutoffInput, { target: { value } });
  const openCutoff = (value: object) => openReceipt(value, "Open Form 4 cutoff evidence");
  const exactCutoff = "2026-01-07T10:00:00+08:00";
  const clipped = {
    schema_version: 1, kind: "sec_form4_as_of", as_of: exactCutoff, status: "available_from_capture",
    evidence: { ...submission, as_of: submission.retrieved_at },
  };
  const transactionTable = () => panel.queryByRole("table", { name: "Reported transactions" });
  changeCutoff(exactCutoff);
  openCutoff(clipped);
  expect(await panel.findByText("Only transactions in this cutoff receipt are shown.")).toBeInTheDocument();
  expect(transactionTable()).toHaveTextContent("F1");
  expect(transactionTable()).toHaveTextContent("F3");

  openCutoff({ ...clipped, evidence: { ...clipped.evidence, retrieved_at: "2026-01-07T02:00:00.000001Z" } });
  expect(transactionTable()).not.toBeInTheDocument();
  expect(await panel.findByRole("alert")).toHaveTextContent("valid Form 4 cutoff evidence");
  openCutoff({ ...clipped, evidence: { ...clipped.evidence, as_of: submission.as_of } });
  expect(await panel.findByRole("alert")).toHaveTextContent("valid Form 4 cutoff evidence");
  openCutoff({ ...clipped, evidence: { ...clipped.evidence, issuer_cik: "0000000421" } });
  expect(await panel.findByRole("alert")).toHaveTextContent("different filing");
  openCutoff(submission);
  expect(await panel.findByRole("alert")).toHaveTextContent("valid Form 4 cutoff evidence");

  openCutoff(clipped);
  await panel.findByText("Only transactions in this cutoff receipt are shown.");
  const early = "2026-01-07T09:59:59.999999+08:00";
  changeCutoff(early);
  expect(transactionTable()).not.toBeInTheDocument();
  openCutoff(clipped);
  expect(await panel.findByRole("alert")).toHaveTextContent("different cutoff");
  for (const [status, message] of [
    ["retrieved_after_cutoff", "The source was obtained after the cutoff."],
    ["retrieval_time_unknown", "The source retrieval time was not recorded."],
    ["source_digest_unknown", "The source SHA256 was not recorded in advance."],
  ]) {
    openCutoff({ ...clipped, as_of: early, status, evidence: null });
    expect(await panel.findByText(message)).toBeInTheDocument();
    expect(transactionTable()).not.toBeInTheDocument();
    expect(panel.queryByText(sourceSha256)).not.toBeInTheDocument();
  }
  openCutoff({ ...clipped, as_of: early, status: "retrieved_after_cutoff" });
  expect(await panel.findByRole("alert")).toHaveTextContent("valid Form 4 cutoff evidence");
  fireEvent.change(mode, { target: { value: "archive" } });
  openSubmission(submission);
  expect(await panel.findByRole("table", { name: "Reported transactions" })).toHaveTextContent("F3");

  const otherAccession = "0000000123-26-000002";
  openReceipt({ ...receipt, indexed_tickers: ["AAA"], accession_number: otherAccession });
  expect(await panel.findByText(`Form 4 · ${otherAccession}`)).toBeInTheDocument();
  expect(panel.queryByText(submission.source.sha256)).not.toBeInTheDocument();
  expect(panel.queryByText(/times differ by 4 hours/)).not.toBeInTheDocument();
  openSubmission(submission);
  expect(await panel.findByRole("alert")).toHaveTextContent("refers to a different filing");
  openReceipt({ ...receipt, indexed_tickers: ["AAA"] });
  await panel.findByText("Form 4 · 0000000123-26-000001");
  openReceipt({ ...receipt, indexed_tickers: ["BBB"] });
  expect(await panel.findByRole("alert")).toHaveTextContent("does not include the selected ticker");
  expect(panel.getByText("Form 4 · 0000000123-26-000001")).toBeInTheDocument();
  openReceipt({ ...receipt, indexed_tickers: ["AAA"], retrieved_by_cutoff: true });
  expect(await panel.findByRole("alert")).toHaveTextContent("valid Form 4 timeline receipt");
  fireEvent.change(asset, { target: { value: "" } });
  expect(history.queryByText("Form 4 · 0000000123-26-000001")).not.toBeInTheDocument();
  fireEvent.change(asset, { target: { value: selected } });
  expect(history.queryByText("Form 4 · 0000000123-26-000001")).not.toBeInTheDocument();
  expect(loadReplayHistory()![0].decisionFile).toBe(decisionFile);
});
