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
