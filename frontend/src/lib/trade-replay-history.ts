import { safeGet, safeRemove, safeSet, safeStorageKeys } from "@/lib/storage";

const PREFIX = "vibe-trading:replay-thesis:v1:";

type ReplayHistorySourceKind = "synthetic" | "local_snapshot" | "unknown";

export type ReplayHistoryFiles = {
  id: string;
  savedAt: string;
  decisionFile: string;
  reviewFile: string | null;
};

type ReplayHistoryEntry = ReplayHistoryFiles & {
  caseId: string;
  reason: string;
  cutoff: string;
  closeCents: number;
  direction: "up" | "down";
  sessions: number;
  invalidationCents: number;
  source: string;
  sourceKind: ReplayHistorySourceKind;
  snapshotId?: string;
  snapshotSha256?: string;
  adjustment?: string;
  outcome: {
    date: string;
    directionMatched: boolean;
    invalidatedOn: string | null;
    priceChangePercent: number;
    pnlCents: string;
    executionIds: string[];
  } | null;
};

function object(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {};
}

function positiveInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0;
}

function parseEntry(id: string, text: string): ReplayHistoryEntry | null {
  try {
    const { savedAt, decisionFile, reviewFile } = object(JSON.parse(text));
    if (typeof savedAt !== "string" || !Number.isFinite(Date.parse(savedAt)) || typeof decisionFile !== "string"
      || (reviewFile !== null && typeof reviewFile !== "string")) return null;
    const decision = object(JSON.parse(decisionFile));
    const source = object(decision.source);
    if (decision.kind !== "replay_thesis_decision" || typeof decision.case_id !== "string"
      || typeof decision.reason !== "string" || typeof decision.cutoff !== "string"
      || (decision.direction !== "up" && decision.direction !== "down") || typeof source.label !== "string"
      || !positiveInteger(decision.reference_close_cents) || !positiveInteger(decision.sessions)
      || !positiveInteger(decision.invalidation_cents)) return null;

    let outcome: ReplayHistoryEntry["outcome"] = null;
    if (reviewFile !== null) {
      const review = object(JSON.parse(reviewFile));
      const result = object(review.result);
      const simulation = object(review.simulation);
      const rows = review.observations;
      const close = Array.isArray(rows) ? object(rows[rows.length - 1]).close_cents : null;
      if (review.kind !== "replay_thesis_review" || review.decision_json !== decisionFile
        || typeof result.date !== "string" || typeof result.direction_matched !== "boolean"
        || (result.invalidated_on !== null && typeof result.invalidated_on !== "string")
        || typeof simulation.pnl_cents !== "string" || !/^-?\d+$/.test(simulation.pnl_cents)
        || !Number.isFinite(Number(simulation.pnl_cents)) || !positiveInteger(close)
        || !Array.isArray(simulation.fills)) return null;
      const executionIds = simulation.fills.map((fill) => object(fill).execution_id);
      if (!executionIds.every((value): value is string => typeof value === "string")) return null;
      outcome = {
        date: result.date, directionMatched: result.direction_matched, invalidatedOn: result.invalidated_on,
        priceChangePercent: 100 * (close - decision.reference_close_cents) / decision.reference_close_cents,
        pnlCents: simulation.pnl_cents, executionIds,
      };
    }
    return {
      id, savedAt, decisionFile, reviewFile, caseId: decision.case_id, reason: decision.reason, cutoff: decision.cutoff,
      closeCents: decision.reference_close_cents, direction: decision.direction, sessions: decision.sessions,
      invalidationCents: decision.invalidation_cents, source: source.label,
      sourceKind: source.kind === "synthetic" || source.kind === "local_snapshot" ? source.kind : "unknown",
      snapshotId: typeof source.snapshot_id === "string" ? source.snapshot_id : undefined,
      snapshotSha256: typeof source.snapshot_sha256 === "string" ? source.snapshot_sha256 : undefined,
      adjustment: typeof source.adjustment === "string" ? source.adjustment : undefined,
      outcome,
    };
  } catch {
    return null;
  }
}

export function loadReplayHistory(): ReplayHistoryEntry[] | null {
  const keys = safeStorageKeys(PREFIX);
  if (!keys) return null;
  return keys.flatMap((key) => {
    const raw = safeGet(key);
    const entry = raw && parseEntry(key.slice(PREFIX.length), raw);
    return entry ? [entry] : [];
  }).sort((left, right) => right.savedAt.localeCompare(left.savedAt) || right.id.localeCompare(left.id));
}

export function groupReplayHistoryByAsset(history: readonly ReplayHistoryEntry[]) {
  const groups = new Map<string, {
    key: string;
    caseId: string;
    sourceKind: ReplayHistorySourceKind;
    entries: ReplayHistoryEntry[];
  }>();
  for (const entry of history) {
    const { caseId, sourceKind } = entry;
    const key = `${sourceKind}:${caseId}`;
    const group = groups.get(key);
    if (group) group.entries.push(entry);
    else groups.set(key, { key, caseId, sourceKind, entries: [entry] });
  }
  return Array.from(groups.values()).sort((left, right) =>
    left.caseId.localeCompare(right.caseId) || left.sourceKind.localeCompare(right.sourceKind));
}

export function isReplayHistoryStorageEvent(key: string | null): boolean {
  return key === null || key.startsWith(PREFIX);
}

export function newReplayHistoryId(): string {
  // getRandomValues also works for self-hosted HTTP deployments.
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

export function saveReplayHistory({ id, savedAt, decisionFile, reviewFile }: ReplayHistoryFiles): boolean {
  const key = PREFIX + id;
  const stored = JSON.stringify({ savedAt, decisionFile, reviewFile });
  if (!parseEntry(id, stored)) return false;
  const raw = safeGet(key);
  const existing = raw ? parseEntry(id, raw) : null;
  if (raw !== null && (!existing || existing.savedAt !== savedAt || existing.decisionFile !== decisionFile
    || (existing.reviewFile !== null && existing.reviewFile !== reviewFile))) return false;
  // Each record occupies one key so different tabs never rewrite each other's list.
  return safeSet(key, stored);
}

export function removeReplayHistory(id: string): boolean {
  return safeRemove(PREFIX + id);
}
