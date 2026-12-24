import { isDigest, isObject, readResearchFile } from "@/lib/replay-research-reference";
import { REPLAY_CASH, REPLAY_RISK } from "@/lib/trade-replay";

const executionRules = {
  initial_cash_cents: REPLAY_CASH * 100,
  risk_budget_cents: REPLAY_RISK * 100,
  fees_cents: 0,
  slippage_cents: 0,
  entry_fill: "next_session_open",
  requested_exit_fill: "next_session_open",
  stop_fill: { open_at_or_below_stop: "session_open", stop_touched_intraday: "stop_price" },
  horizon_mark: "last_observation_close",
};

type RunFill = { id: string; date: string; side: "BUY" | "SELL"; priceCents: number; shares: number };

export type ReplayRunSummary = {
  decisionSha256: string;
  reviewSha256: string;
  verifierSha256: string;
  reviewHashChecked: boolean;
  snapshotSha256: string | null;
  calendarSha256: string | null;
  calendarVerifierSha256: string | null;
  observations: unknown[];
  firstObservation: string;
  lastObservation: string;
  horizonCloseCents: number;
  stop: number;
  exitRequestedOn: string | null;
  sharesAtHorizon: number;
  pnlCents: string;
  fills: RunFill[];
  execution: typeof executionRules;
};

export type ReplayRunSummaryResult =
  | { status: "ready"; summary: ReplayRunSummary }
  | { status: "invalid" | "tooLarge" | "readError" | "hashUnavailable" | "mismatch" | "calendarMismatch" };

function sameJson(value: unknown, expected: unknown): boolean {
  if (value === expected) return true;
  if (Array.isArray(value) && Array.isArray(expected)) {
    return value.length === expected.length && expected.every((item, index) => sameJson(value[index], item));
  }
  return isObject(value) && isObject(expected) && Object.keys(value).length === Object.keys(expected).length
    && Object.entries(expected).every(([key, item]) => Object.prototype.hasOwnProperty.call(value, key) && sameJson(value[key], item));
}

function integer(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value);
}

function readFill(value: unknown): RunFill | null {
  if (!isObject(value)) return null;
  const { execution_id: id, date, side, price_cents: priceCents, shares } = value;
  return typeof date === "string" && (side === "BUY" || side === "SELL") && id === `${side}@${date}`
    && integer(priceCents) && priceCents > 0 && integer(shares) && shares > 0
    ? { id, date, side, priceCents, shares } : null;
}

function changePercent(reference: number, close: number): string {
  const delta = BigInt(close) - BigInt(reference);
  const magnitude = delta < 0n ? -delta : delta;
  const cents = (magnitude * 10000n + BigInt(reference) / 2n) / BigInt(reference);
  return `${delta < 0n ? "-" : ""}${cents / 100n}.${(cents % 100n).toString().padStart(2, "0")}`;
}

function coversObservations(json: string, cutoff: unknown, sessions: unknown, observations: unknown[]): boolean {
  let dates: unknown;
  try {
    dates = JSON.parse(json);
  } catch {
    return false;
  }
  if (!Array.isArray(dates) || sessions !== observations.length || !observations.length) return false;
  let previous = "";
  for (const day of dates) {
    if (typeof day !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(day) || day <= previous) return false;
    const date = new Date(day + "T00:00:00Z");
    if (!Number.isFinite(date.getTime()) || date.toISOString().slice(0, 10) !== day) return false;
    previous = day;
  }
  const start = dates.indexOf(cutoff);
  return start >= 0 && observations.every((row, index) =>
    isObject(row) && typeof row.date === "string" && dates[start + 1 + index] === row.date);
}

async function sha256(text: string): Promise<string> {
  const digest = await globalThis.crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

export async function readReplayRunSummary(file: File, decisionFile: string, reviewFile: string): Promise<ReplayRunSummaryResult> {
  const input = await readResearchFile(file);
  if (input.status !== "ready") return input;
  const { kind, schema_version: version, evidence, instrument, source, window, parameters, execution, result } = input.data;
  if (kind !== "trade_replay_run_summary" || (version !== 1 && version !== 2) || !isObject(evidence) || !isObject(window)
    || !isDigest(evidence.decision_sha256) || !isDigest(evidence.review_sha256) || !isDigest(evidence.verifier_sha256)
    || typeof evidence.review_hash_checked !== "boolean" || evidence.producer_revision !== null) return { status: "invalid" };

  const calendar = input.data.session_calendar;
  let calendarSha256: string | null = null;
  let calendarVerifierSha256: string | null = null;
  let calendarJson = "";
  try {
    const hashes = await Promise.all([decisionFile, reviewFile].map(sha256));
    if (hashes[0] !== evidence.decision_sha256 || hashes[1] !== evidence.review_sha256) return { status: "mismatch" };
    if (version === 2) {
      if (!isObject(calendar) || typeof calendar.json !== "string" || !isDigest(calendar.sha256)
        || !isDigest(evidence.calendar_verifier_sha256) || await sha256(calendar.json) !== calendar.sha256) {
        return { status: "calendarMismatch" };
      }
      calendarSha256 = calendar.sha256;
      calendarVerifierSha256 = evidence.calendar_verifier_sha256;
      calendarJson = calendar.json;
    } else if (calendar !== undefined || evidence.calendar_verifier_sha256 !== undefined) {
      return { status: "invalid" };
    }
  } catch {
    return { status: "hashUnavailable" };
  }

  try {
    const decision: unknown = JSON.parse(decisionFile);
    const review: unknown = JSON.parse(reviewFile);
    if (!isObject(decision) || decision.schema_version !== 3 || decision.kind !== "replay_thesis_decision"
      || !isObject(decision.source) || decision.currency !== "USD" || typeof decision.trade_stop !== "number"
      || !Number.isFinite(decision.trade_stop) || decision.trade_stop <= 0
      || !isObject(review) || review.schema_version !== 2 || review.kind !== "replay_thesis_review"
      || review.decision_json !== decisionFile || !isObject(review.result) || !isObject(review.simulation)
      || !Array.isArray(review.observations)) return { status: "invalid" };
    if (version === 2 && !coversObservations(calendarJson, decision.cutoff, decision.sessions, review.observations)) {
      return { status: "calendarMismatch" };
    }
    const first = review.observations[0];
    const last = review.observations[review.observations.length - 1];
    const simulation = review.simulation;
    const { exit_requested_on: exitRequestedOn, shares_at_horizon: sharesAtHorizon, pnl_cents: pnlCents } = simulation;
    if (!isObject(first) || typeof first.date !== "string" || !isObject(last) || typeof last.date !== "string"
      || !integer(last.close_cents) || last.close_cents <= 0
      || !integer(decision.reference_close_cents) || decision.reference_close_cents <= 0
      || (exitRequestedOn !== null && typeof exitRequestedOn !== "string") || !integer(sharesAtHorizon) || sharesAtHorizon < 0
      || typeof pnlCents !== "string" || !/^-?\d+$/.test(pnlCents) || !Array.isArray(simulation.fills)) return { status: "invalid" };
    const fills = simulation.fills.map(readFill);
    if (!fills.every((fill): fill is RunFill => fill !== null)) return { status: "invalid" };

    const snapshotSha256 = isDigest(decision.source.snapshot_sha256) ? decision.source.snapshot_sha256 : null;
    const checkedSnapshot = snapshotSha256 !== null;
    const covered = window.snapshot_through_cutoff;
    if (checkedSnapshot
      ? !isObject(covered) || covered.last_date !== decision.cutoff || typeof covered.first_date !== "string"
        || typeof decision.cutoff !== "string" || covered.first_date > decision.cutoff || !integer(covered.rows) || covered.rows < 1
      : covered !== null) return { status: "invalid" };
    if (evidence.decision_schema_version !== 3 || evidence.review_schema_version !== 2
      || !sameJson(instrument, { case_id: decision.case_id, currency: "USD", market: null })
      || !sameJson(source, {
        ...decision.source, snapshot_checked: checkedSnapshot, available_at_decision: null, session_calendar_verified: version === 2,
      })
      || window.granularity !== "daily" || window.cutoff !== decision.cutoff
      || window.first_observation !== first.date || window.last_observation !== last.date
      || !sameJson(parameters, {
        decision: decision.decision, direction: decision.direction, reason: decision.reason, sessions: decision.sessions,
        invalidation_cents: decision.invalidation_cents, trade_stop_usd: decision.trade_stop, exit_requested_on: exitRequestedOn,
      })
      || !sameJson(execution, executionRules)
      || !sameJson(result, {
        reference_close_cents: decision.reference_close_cents, horizon_close_cents: last.close_cents,
        direction_matched: review.result.direction_matched, invalidated_on: review.result.invalidated_on,
        price_change_percent: changePercent(decision.reference_close_cents, last.close_cents), simulation,
      })) return { status: "mismatch" };
    return {
      status: "ready",
      summary: {
        decisionSha256: evidence.decision_sha256, reviewSha256: evidence.review_sha256,
        verifierSha256: evidence.verifier_sha256, reviewHashChecked: evidence.review_hash_checked,
        snapshotSha256, calendarSha256, calendarVerifierSha256, observations: review.observations,
        firstObservation: first.date, lastObservation: last.date, horizonCloseCents: last.close_cents, stop: decision.trade_stop,
        exitRequestedOn, sharesAtHorizon, pnlCents, fills, execution: executionRules,
      },
    };
  } catch {
    return { status: "invalid" };
  }
}

type RunSettlement = { kind: "sale" | "mark"; priceCents: number; date: string; executionId: string | null };

function settle(run: ReplayRunSummary, entry: RunFill): RunSettlement | null {
  const sale = run.fills[1];
  if (sale) {
    if (run.fills.length !== 2 || sale.side !== "SELL" || sale.shares !== entry.shares || run.sharesAtHorizon !== 0) return null;
    return { kind: "sale", priceCents: sale.priceCents, date: sale.date, executionId: sale.id };
  }
  return run.sharesAtHorizon === entry.shares
    ? { kind: "mark", priceCents: run.horizonCloseCents, date: run.lastObservation, executionId: null }
    : null;
}

type ReplayRunComparison =
  | { status: "ready"; shares: number; differenceCents: string; left: RunSettlement; right: RunSettlement }
  | { status: "sameRun" | "unbound" | "calendarRequired" | "differentCalendar" | "differentInputs" | "sameExit" | "inconsistentFills" };

export function compareReplayRunSummaries(left: ReplayRunSummary, right: ReplayRunSummary): ReplayRunComparison {
  if (left.reviewSha256 === right.reviewSha256) return { status: "sameRun" };
  if (left.snapshotSha256 === null || right.snapshotSha256 === null) return { status: "unbound" };
  if (!isDigest(left.calendarSha256) || !isDigest(right.calendarSha256)
    || !isDigest(left.calendarVerifierSha256) || !isDigest(right.calendarVerifierSha256)) return { status: "calendarRequired" };
  if (left.calendarSha256 !== right.calendarSha256) return { status: "differentCalendar" };
  if (left.calendarVerifierSha256 !== right.calendarVerifierSha256 || left.snapshotSha256 !== right.snapshotSha256 || left.decisionSha256 !== right.decisionSha256
    || left.verifierSha256 !== right.verifierSha256 || !sameJson(left.observations, right.observations)
    || !sameJson(left.execution, executionRules) || !sameJson(right.execution, executionRules)) return { status: "differentInputs" };
  if (left.exitRequestedOn === right.exitRequestedOn) return { status: "sameExit" };

  const entry = left.fills[0];
  if (!entry || entry.side !== "BUY" || !sameJson(entry, right.fills[0])) return { status: "inconsistentFills" };
  const leftSettlement = settle(left, entry);
  const rightSettlement = settle(right, entry);
  if (!leftSettlement || !rightSettlement) return { status: "inconsistentFills" };
  const leftPnl = BigInt(entry.shares) * (BigInt(leftSettlement.priceCents) - BigInt(entry.priceCents));
  const rightPnl = BigInt(entry.shares) * (BigInt(rightSettlement.priceCents) - BigInt(entry.priceCents));
  if (leftPnl.toString() !== left.pnlCents || rightPnl.toString() !== right.pnlCents) return { status: "inconsistentFills" };
  return {
    status: "ready", shares: entry.shares, differenceCents: (rightPnl - leftPnl).toString(), left: leftSettlement, right: rightSettlement,
  };
}
