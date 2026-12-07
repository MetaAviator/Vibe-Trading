const FILE_LIMIT = 1024 * 1024;
const priceBases = {
  close: "split_adjusted",
  closeadj: "split_dividend_spinoff_adjusted",
  closeunadj: "unadjusted",
} as const;

type PriceField = keyof typeof priceBases;

type ResearchProvenance = {
  source: string;
  table: string;
  manifestSha256: string | null;
  extractedAt: string | null;
  extractionTimezone: "unknown" | "recorded_in_timestamp";
};

type ResearchReference = {
  packageId: string;
  archiveSha256: string;
  snapshotSha256: string;
  priceField: PriceField;
  firstDate: string;
  lastDate: string;
  rows: number;
  provenance?: ResearchProvenance;
};

type ResearchFileError = "invalid" | "tooLarge" | "readError";
type ResearchIdentityMatch =
  | { status: "matched"; permaticker: string; firstDate: string; lastDate: string }
  | { status: "ambiguous"; candidates: number }
  | { status: "no_match" | "insufficient_coverage" };

export type ResearchIdentityReceipt = {
  snapshotSha256: string;
  extractedAt: string | null;
  extractionTimezone: ResearchProvenance["extractionTimezone"];
  match: ResearchIdentityMatch;
};

export type ResearchReferenceResult =
  | { status: "ready"; reference: ResearchReference }
  | { status: ResearchFileError | "noMatch" };

export type ResearchIdentityResult =
  | { status: "ready"; receipt: ResearchIdentityReceipt }
  | { status: ResearchFileError | "noMatch" | "mismatch" };

export function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function isDigest(value: unknown): value is string {
  return typeof value === "string" && /^[0-9a-f]{64}$/.test(value);
}

function isDate(value: unknown): value is string {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const date = new Date(`${value}T00:00:00Z`);
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value && !value.startsWith("0000");
}

function isPriceField(value: unknown): value is PriceField {
  return value === "close" || value === "closeadj" || value === "closeunadj";
}

function isRowCount(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0;
}

function readProvenance(value: unknown): ResearchProvenance | null {
  if (!isObject(value)) return null;
  const {
    source, table, manifest_sha256: manifestSha256, extracted_at: extractedAt,
    extracted_at_timezone: extractionTimezone, extracted_at_evidence: extractionEvidence,
    point_in_time_verified: pointInTimeVerified, security_identity_basis: identityBasis,
  } = value;
  if (source !== "Sharadar" || table !== "stocks/SEP"
    || (manifestSha256 !== null && !isDigest(manifestSha256))
    || (extractionTimezone !== "unknown" && extractionTimezone !== "recorded_in_timestamp")
    || pointInTimeVerified !== false || identityBasis !== "ticker_only") return null;
  if (extractedAt === null) {
    if (extractionTimezone !== "unknown" || extractionEvidence !== "unknown") return null;
  } else if (typeof extractedAt !== "string" || !extractedAt.trim() || extractedAt.length > 80
    || manifestSha256 === null || extractionEvidence !== "local_manifest_record") return null;
  return { source, table, manifestSha256, extractedAt, extractionTimezone };
}

export async function readResearchFile(file: File): Promise<
  { status: "ready"; data: Record<string, unknown> } | { status: ResearchFileError }
> {
  if (file.size > FILE_LIMIT) return { status: "tooLarge" };
  let text: string;
  try {
    text = await file.text();
  } catch {
    return { status: "readError" };
  }

  try {
    const data: unknown = JSON.parse(text);
    return isObject(data) ? { status: "ready", data } : { status: "invalid" };
  } catch {
    return { status: "invalid" };
  }
}

export async function readReplayResearchReference(file: File, ticker: string): Promise<ResearchReferenceResult> {
  const input = await readResearchFile(file);
  if (input.status !== "ready") return input;
  const {
    package_id: packageId, archive_sha256: archiveSha256, snapshot_sha256: snapshotSha256,
    price_field: priceField, price_basis: priceBasis, rows: totalRows, observed_coverage: coverage, provenance: rawProvenance,
  } = input.data;
  if (!isDigest(packageId) || !isDigest(archiveSha256) || !isDigest(snapshotSha256)
    || !isPriceField(priceField) || priceBases[priceField] !== priceBasis
    || !isRowCount(totalRows) || !isObject(coverage)) return { status: "invalid" };

  const symbol = ticker.toUpperCase();
  if (!Object.prototype.hasOwnProperty.call(coverage, symbol)) return { status: "noMatch" };
  const row = coverage[symbol];
  if (!isObject(row)) return { status: "invalid" };
  const { first_date: firstDate, last_date: lastDate, rows } = row;
  if (!isDate(firstDate) || !isDate(lastDate) || firstDate > lastDate || !isRowCount(rows) || rows > totalRows) {
    return { status: "invalid" };
  }
  const provenance = rawProvenance === undefined ? undefined : readProvenance(rawProvenance);
  if (provenance === null) return { status: "invalid" };
  return {
    status: "ready",
    reference: { packageId, archiveSha256, snapshotSha256, priceField, firstDate, lastDate, rows, provenance },
  };
}

function readIdentityMatch(value: unknown, reference: ResearchReference): ResearchIdentityMatch | null {
  if (!isObject(value)) return null;
  const { status, permaticker, candidates, first_price_date: firstDate, last_price_date: lastDate } = value;
  if (status === "no_match" || status === "insufficient_coverage") return { status };
  if (status === "ambiguous" && isRowCount(candidates) && candidates >= 2) return { status, candidates };
  if (status !== "matched" || typeof permaticker !== "string" || !permaticker.trim()
    || permaticker.length > 128 || !isDate(firstDate) || !isDate(lastDate)
    || firstDate > reference.firstDate || lastDate < reference.lastDate) return null;
  return { status, permaticker, firstDate, lastDate };
}

export async function readReplayResearchIdentity(
  file: File, ticker: string, reference: ResearchReference,
): Promise<ResearchIdentityResult> {
  const input = await readResearchFile(file);
  if (input.status !== "ready") return input;
  const {
    package_id: packageId, archive_sha256: archiveSha256, price_snapshot_sha256: priceSha256,
    price_extracted_at: priceExtractedAt, price_extracted_at_timezone: priceTimezone,
    source_manifest_sha256: manifestSha256, identity_source: source,
    ticker_snapshot_sha256: snapshotSha256, ticker_extracted_at: extractedAt,
    ticker_extracted_at_timezone: extractionTimezone, point_in_time_verified: pointInTimeVerified, matches,
  } = input.data;
  if (!isDigest(packageId) || !isDigest(archiveSha256) || !isDigest(priceSha256)
    || !isDigest(manifestSha256) || !isDigest(snapshotSha256) || source !== "Sharadar TICKERS stocks"
    || pointInTimeVerified !== false || !isObject(matches)
    || (extractionTimezone !== "unknown" && extractionTimezone !== "recorded_in_timestamp")) return { status: "invalid" };
  if (extractedAt === null) {
    if (extractionTimezone !== "unknown") return { status: "invalid" };
  } else if (typeof extractedAt !== "string" || !extractedAt.trim() || extractedAt.length > 80) return { status: "invalid" };

  const provenance = reference.provenance;
  if (packageId !== reference.packageId || archiveSha256 !== reference.archiveSha256
    || priceSha256 !== reference.snapshotSha256 || manifestSha256 !== provenance?.manifestSha256
    || priceExtractedAt !== provenance.extractedAt || priceTimezone !== provenance.extractionTimezone) return { status: "mismatch" };

  const symbol = ticker.toUpperCase();
  if (!Object.prototype.hasOwnProperty.call(matches, symbol)) return { status: "noMatch" };
  const match = readIdentityMatch(matches[symbol], reference);
  if (!match) return { status: "invalid" };
  return { status: "ready", receipt: { snapshotSha256, extractedAt, extractionTimezone, match } };
}
