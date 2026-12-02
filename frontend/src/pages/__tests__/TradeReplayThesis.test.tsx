import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { advanceReplay, decide, finishReplay, newReplay, prepareReplayThesis, REPLAY_CASES, reviewReplayThesis } from "@/lib/trade-replay";
import { TradeReplay } from "../TradeReplay";

vi.mock("@/components/charts/CandlestickChart", () => ({
  CandlestickChart: () => null,
}));

test("records a thesis before revealing the market and reviews it at the chosen horizon", () => {
  render(<TradeReplay />, { wrapper: MemoryRouter });
  fireEvent.click(screen.getByText("Record a thesis (optional)"));
  fireEvent.change(screen.getByLabelText("Reason for your view"), { target: { value: "The breakout may hold." } });
  fireEvent.click(screen.getByRole("button", { name: "Pass" }));
  expect(screen.getByRole("alert")).toHaveTextContent("invalidation price");
  expect(screen.getByRole("button", { name: "Next session" })).toBeDisabled();

  fireEvent.change(screen.getByLabelText("Observation sessions"), { target: { value: "2" } });
  fireEvent.change(screen.getByLabelText("Invalidation price (USD)"), { target: { value: "45" } });
  fireEvent.click(screen.getByRole("button", { name: "Pass" }));

  const review = within(screen.getByRole("region", { name: "Thesis review" }));
  expect(review.getByText("The breakout may hold.")).toBeInTheDocument();
  expect(screen.queryByLabelText("Reason for your view")).not.toBeInTheDocument();
  expect(review.queryByText("Direction matched")).not.toBeInTheDocument();
  const next = screen.getByRole("button", { name: "Next session" });
  fireEvent.click(next);
  expect(review.queryByText("Direction matched")).not.toBeInTheDocument();
  fireEvent.click(next);
  expect(review.getByText("Direction matched")).toBeInTheDocument();
  expect(review.getByText("Invalidation price was not reached")).toBeInTheDocument();
  expect(screen.getByText("No fills yet.")).toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "Restart" }));
  expect(screen.queryByRole("region", { name: "Thesis review" })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Next session" })).toBeDisabled();
});

test("a correct direction can coexist with an invalidated thesis, using closes within the horizon", () => {
  const original = REPLAY_CASES[0];
  const first = original.decisionIndex + 1;
  const sample = { ...original, bars: original.bars.map((bar, index) =>
    index === first ? { ...bar, close: 45 }
      : index === first + 2 ? { ...bar, close: 44 }
      : bar) };
  const draft = { reason: "The breakout may hold.", direction: "up" as const, sessions: "2", invalidationPrice: "45" };
  expect(prepareReplayThesis({ ...draft, sessions: "0" }, sample)).toBe("invalidHorizon");
  expect(prepareReplayThesis({ ...draft, sessions: "99" }, sample)).toBe("invalidHorizon");
  expect(prepareReplayThesis({ ...draft, direction: "down" }, sample)).toBe("invalidThreshold");
  const thesis = prepareReplayThesis(draft, sample);
  if (!thesis || typeof thesis === "string") throw new Error("expected valid thesis");
  const decision = decide(newReplay(sample), "pass", thesis);
  expect(reviewReplayThesis(advanceReplay(decision, sample), sample)).toBeNull();
  expect(reviewReplayThesis(finishReplay(decision, sample), sample)).toEqual({
    date: sample.bars[first + 1].time,
    priceChangePercent: 100 * 150 / 4580,
    directionMatched: true,
    invalidatedOn: sample.bars[first].time,
  });
  const lateOnly = { ...sample, bars: sample.bars.map((bar, index) => index === first ? original.bars[index] : bar) };
  expect(reviewReplayThesis(finishReplay(decision, lateOnly), lateOnly)?.invalidatedOn).toBeNull();
});

test("anchors an imported thesis to its own cutoff and discards it on case change", async () => {
  render(<TradeReplay />, { wrapper: MemoryRouter });
  const sample = REPLAY_CASES[0];
  const snapshot = {
    symbol: "LOCAL-TEST", source: "Synthetic fixture", snapshotId: "thesis-fixture",
    adjustment: "raw", currency: "USD", stop: sample.stop,
    decisionDate: sample.bars[sample.decisionIndex].time, bars: sample.bars.slice(0, sample.decisionIndex + 2),
  };
  fireEvent.change(screen.getByLabelText("Import OHLCV file"), {
    target: { files: [{ arrayBuffer: async () => new TextEncoder().encode(JSON.stringify(snapshot)).buffer }] },
  });
  expect(await screen.findByText("thesis-fixture")).toBeInTheDocument();
  fireEvent.click(screen.getByText("Record a thesis (optional)"));
  fireEvent.change(screen.getByLabelText("Reason for your view"), { target: { value: "The next close may fall." } });
  expect(screen.getByLabelText("Observation sessions")).toHaveValue(1);
  fireEvent.change(screen.getByLabelText("Expected direction"), { target: { value: "down" } });
  fireEvent.change(screen.getByLabelText("Invalidation price (USD)"), { target: { value: "46" } });
  fireEvent.click(screen.getByRole("button", { name: "Pass" }));
  const review = within(screen.getByRole("region", { name: "Thesis review" }));
  expect(review.getByText(`LOCAL-TEST · ${snapshot.decisionDate} · 45.80 USD`)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Next session" }));
  expect(review.getByText("Direction missed")).toBeInTheDocument();
  expect(review.getByText(`Invalidation price reached on ${snapshot.bars.at(-1)!.time}`)).toBeInTheDocument();

  fireEvent.change(screen.getByLabelText("Practice case"), { target: { value: "DEMO-B" } });
  expect(screen.queryByRole("region", { name: "Thesis review" })).not.toBeInTheDocument();
});

test("download buttons preserve locked bytes and the actual simulated fills", async () => {
  const create = vi.fn((_blob: Blob) => "blob:replay-test");
  const revoke = vi.fn();
  vi.stubGlobal("URL", class extends URL {
    static createObjectURL = create;
    static revokeObjectURL = revoke;
  });
  const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  vi.useFakeTimers();
  try {
    render(<TradeReplay />, { wrapper: MemoryRouter });
    fireEvent.click(screen.getByText("Record a thesis (optional)"));
    fireEvent.change(screen.getByLabelText("Reason for your view"), { target: { value: "Two days." } });
    fireEvent.change(screen.getByLabelText("Observation sessions"), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("Invalidation price (USD)"), { target: { value: "45" } });
    fireEvent.click(screen.getByRole("button", { name: "Go long" }));
    fireEvent.click(screen.getByRole("button", { name: "Download locked decision" }));
    fireEvent.click(screen.getByRole("button", { name: "Next session" }));
    fireEvent.click(screen.getByRole("button", { name: "Queue exit" }));
    fireEvent.click(screen.getByRole("button", { name: "Next session" }));
    fireEvent.click(screen.getByRole("button", { name: "Download review evidence" }));
    expect(click.mock.contexts.map((context) => (context as HTMLAnchorElement).download))
      .toEqual(["replay-thesis-decision.json", "replay-thesis-review.json"]);
    expect(create).toHaveBeenCalledTimes(2);

    vi.runOnlyPendingTimers();
    vi.useRealTimers();
    const [decision, review] = await Promise.all(create.mock.calls.map(([blob]) => new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.onerror = () => reject(reader.error);
      reader.readAsText(blob);
    })));
    const exported = JSON.parse(review);
    expect(exported.decision_json).toBe(decision);
    expect(exported.simulation.pnl_cents).toBe("3825");
    expect(exported.simulation.fills.map((fill: { execution_id: string }) => fill.execution_id))
      .toEqual(["BUY@2025-03-13", "SELL@2025-03-14"]);
  } finally {
    vi.useRealTimers();
    click.mockRestore();
    vi.unstubAllGlobals();
  }
});
