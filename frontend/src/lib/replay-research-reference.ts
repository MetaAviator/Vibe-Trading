import { sha256Hex } from "./sha256";

const FILE_LIMIT = 1024 * 1024;
const FORM4_ORIGINAL_LIMIT = 16 * 1024 * 1024;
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

export type Form4Receipt = {
  cik: string;
  accession: string;
  form: "4" | "4/A";
  period: string | null;
  filingDate: string;
  acceptedAt: string | null;
  retrievedAt: string;
  cutoff: string | null;
  retrievedByCutoff: boolean | null;
  sourceUrl: string;
  sourceSha256: string;
  retrievedFrom?: string;
};

export type Form4ReferenceResult =
  | { status: "ready"; receipt: Form4Receipt }
  | { status: ResearchFileError | "missingTickers" | "tickerMismatch" };

type Form4IndexField = "form" | "filingDate" | "period" | "acceptedAt";
type Form4IndexFieldStatus = "match" | "conflict" | "missing";

type Form4Transaction = {
  table: "non_derivative" | "derivative";
  row: number;
  date: string | null;
  code: string;
  security: string | null;
  shares: string | null;
  price: string | null;
  side: "A" | "D" | null;
  ownership: "D" | "I" | null;
  footnotes: string[];
};

export type Form4Submission = {
  sourceUrl: string;
  sourceSha256: string;
  retrievedFrom?: string;
  ticker: string | null;
  period: string;
  acceptedAtLocal: string;
  retrievedAt: string;
  cutoff: string | null;
  retrievedByCutoff: boolean | null;
  transactions: Form4Transaction[];
};

export type Form4SubmissionResult =
  | { status: "ready"; submission: Form4Submission }
  | { status: ResearchFileError | "mismatch" };

type Form4AsOfExclusion = "retrieved_after_cutoff" | "retrieval_time_unknown" | "source_digest_unknown";

export type Form4AsOfSubmissionResult = Form4SubmissionResult
  | { status: "excluded"; reason: Form4AsOfExclusion }
  | { status: "invalidCutoff" | "cutoffMismatch" };

export type Form4OriginalStatus = "matched" | "mismatch" | "tooLarge" | "readError" | "hashUnavailable";

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isDigest(value: unknown): value is string {
  return typeof value === "string" && /^[0-9a-f]{64}$/.test(value);
}

function isForm4Source(value: unknown, canonicalUrl: string): value is {
  sha256: string;
  retrieved_from?: string;
} {
  if (!isObject(value) || value.url !== canonicalUrl || !isDigest(value.sha256)) return false;
  const acquired = value.retrieved_from;
  return acquired === undefined || (typeof acquired === "string" && acquired.length <= 512
    && /^https:\/\/[A-Za-z0-9.-]+\/[!-~]*$/.test(acquired) && !/[\s?#\\]/.test(acquired));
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

async function readResearchFile(file: File): Promise<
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

function offsetTimestamp(value: unknown): bigint | null {
  if (typeof value !== "string") return null;
  const match = /^(\d{4}-\d{2}-\d{2})T([01]\d|2[0-3]):([0-5]\d):([0-5]\d)(?:\.(\d{1,6}))?(Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$/.exec(value);
  if (!match || !isDate(match[1]) || match[6] === "-00:00") return null;
  const [, date, hours, minutes, seconds, fraction, offset] = match;
  const milliseconds = Date.parse(`${date}T${hours}:${minutes}:${seconds}${offset}`);
  if (!Number.isSafeInteger(milliseconds)) return null;
  return BigInt(milliseconds) * 1000n + BigInt((fraction ?? "").padEnd(6, "0"));
}

export async function readReplayForm4Receipt(file: File, ticker: string): Promise<Form4ReferenceResult> {
  const input = await readResearchFile(file);
  if (input.status !== "ready") return input;
  const {
    schema_version: version, kind, indexed_cik: cik, accession_number: accession, form,
    period_of_report: period, filing_date: filingDate, edgar_accepted_at: acceptedAt,
    first_public_at: firstPublicAt, retrieved_at: retrievedAt, retrieval_evidence: retrievalEvidence,
    as_of: cutoff, retrieved_by_cutoff: retrievedByCutoff, source, indexed_tickers: tickers,
  } = input.data;
  if (version !== 1 || kind !== "sec_form4_filing_index" || (form !== "4" && form !== "4/A")
    || typeof cik !== "string" || !/^\d{10}$/.test(cik) || cik === "0000000000"
    || typeof accession !== "string" || !/^\d{10}-\d{2}-\d{6}$/.test(accession)
    || !isDate(filingDate) || (period !== null && !isDate(period)) || firstPublicAt !== null
    || retrievalEvidence !== "caller_recorded") return { status: "invalid" };
  const sourceUrl = `https://data.sec.gov/submissions/CIK${cik}.json`;
  if (!isForm4Source(source, sourceUrl)) return { status: "invalid" };
  if (typeof retrievedAt !== "string" || (acceptedAt !== null && typeof acceptedAt !== "string")
    || (cutoff !== null && typeof cutoff !== "string")) return { status: "invalid" };
  const retrievalTime = offsetTimestamp(retrievedAt);
  const cutoffTime = offsetTimestamp(cutoff);
  if (retrievalTime === null || (acceptedAt !== null && offsetTimestamp(acceptedAt) === null)
    || (cutoff !== null && cutoffTime === null)) return { status: "invalid" };
  const byCutoff = cutoffTime === null ? null : retrievalTime <= cutoffTime;
  if (retrievedByCutoff !== byCutoff) return { status: "invalid" };

  if (tickers === undefined) return { status: "missingTickers" };
  if (!Array.isArray(tickers) || !tickers.every((item) =>
    typeof item === "string" && /^[A-Z0-9][A-Z0-9./^\-]{0,31}$/.test(item))) return { status: "invalid" };
  if (tickers.length === 0) return { status: "missingTickers" };
  if (!/^[A-Za-z0-9][A-Za-z0-9./^\-]{0,31}$/.test(ticker)
    || !tickers.includes(ticker.toUpperCase())) return { status: "tickerMismatch" };
  return {
    status: "ready",
    receipt: {
      cik, accession, form, period, filingDate, acceptedAt, retrievedAt, cutoff,
      retrievedByCutoff: byCutoff, sourceUrl, sourceSha256: source.sha256,
      retrievedFrom: source.retrieved_from,
    },
  };
}

export function compareReplayForm4Indexes(primary: Form4Receipt, comparison: Form4Receipt) {
  if (primary.cik !== comparison.cik || primary.accession !== comparison.accession) return null;

  const primaryAcceptance = offsetTimestamp(primary.acceptedAt);
  const comparisonAcceptance = offsetTimestamp(comparison.acceptedAt);
  const acceptanceDifference = primaryAcceptance === null || comparisonAcceptance === null
    ? null : comparisonAcceptance - primaryAcceptance;
  const fields: Form4IndexField[] = ["form", "filingDate", "period", "acceptedAt"];
  const rows = fields.map((field) => {
    const left = primary[field];
    const right = comparison[field];
    let status: Form4IndexFieldStatus = "missing";
    if (field === "acceptedAt") {
      if (acceptanceDifference !== null) status = acceptanceDifference === 0n ? "match" : "conflict";
    } else if (left !== null && right !== null) {
      status = left === right ? "match" : "conflict";
    }
    return { field, left, right, status };
  });
  const difference = acceptanceDifference !== null && acceptanceDifference < 0n
    ? -acceptanceDifference : acceptanceDifference;
  const status = rows.some((row) => row.status === "conflict") ? "conflict"
    : rows.some((row) => row.status === "missing") ? "missing" : "match";
  return { rows, difference, status, sameSnapshot: primary.sourceSha256 === comparison.sourceSha256 } as const;
}

function isReportedText(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function isDecimalText(value: unknown): value is string {
  return typeof value === "string" && /^[0-9]+(?:\.[0-9]+)?$/.test(value);
}

function readForm4Transaction(value: unknown): Form4Transaction | null {
  if (!isObject(value)) return null;
  const {
    table, row, transaction_date: date, transaction_code: code, security_title: security,
    shares, price_per_share: price, acquired_disposed: side, ownership, footnote_ids: footnotes,
  } = value;
  if ((table !== "non_derivative" && table !== "derivative") || !isRowCount(row)
    || (date !== null && !isDate(date)) || typeof code !== "string" || !/^[A-Z]$/.test(code)
    || (security !== null && !isReportedText(security))
    || (shares !== null && !isDecimalText(shares)) || (price !== null && !isDecimalText(price))
    || (side !== null && side !== "A" && side !== "D")
    || (ownership !== null && ownership !== "D" && ownership !== "I")
    || !Array.isArray(footnotes) || !footnotes.every(isReportedText)) return null;
  return { table, row, date, code, security, shares, price, side, ownership, footnotes };
}

export async function readReplayForm4Submission(
  file: File, reference: Form4Receipt,
): Promise<Form4SubmissionResult> {
  const input = await readResearchFile(file);
  if (input.status !== "ready") return input;
  return readForm4SubmissionData(input.data, reference);
}

export async function readReplayForm4AsOfSubmission(
  file: File, reference: Form4Receipt, researchCutoff: string,
): Promise<Form4AsOfSubmissionResult> {
  const cutoffTime = offsetTimestamp(researchCutoff.trim());
  if (cutoffTime === null) return { status: "invalidCutoff" };
  const input = await readResearchFile(file);
  if (input.status !== "ready") return input;
  const { schema_version: version, kind, as_of: cutoff, status, evidence } = input.data;
  const receiptTime = offsetTimestamp(cutoff);
  if (version !== 1 || kind !== "sec_form4_as_of" || receiptTime === null) return { status: "invalid" };
  if (receiptTime !== cutoffTime) return { status: "cutoffMismatch" };
  if (status === "retrieved_after_cutoff" || status === "retrieval_time_unknown" || status === "source_digest_unknown") {
    return evidence === null ? { status: "excluded", reason: status } : { status: "invalid" };
  }
  if (status !== "available_from_capture" || !isObject(evidence)
    || offsetTimestamp(evidence.as_of) !== cutoffTime || evidence.retrieved_by_cutoff !== true) {
    return { status: "invalid" };
  }
  return readForm4SubmissionData(evidence, reference);
}

function readForm4SubmissionData(data: Record<string, unknown>, reference: Form4Receipt): Form4SubmissionResult {
  const {
    schema_version: version, kind, issuer_cik: cik, accession_number: accession, form,
    period_of_report: period, filing_date: filingDate, reported_issuer_ticker: ticker,
    edgar_accepted_at_local: acceptedAtLocal, edgar_acceptance_offset: acceptanceOffset,
    first_public_at: firstPublicAt, retrieved_at: retrievedAt, retrieval_evidence: retrievalEvidence,
    as_of: cutoff, retrieved_by_cutoff: retrievedByCutoff, source, transactions,
  } = data;
  if (version !== 1 || kind !== "sec_form4_complete_submission") return { status: "invalid" };
  if (cik !== reference.cik || accession !== reference.accession || form !== reference.form
    || filingDate !== reference.filingDate || (reference.period !== null && period !== reference.period)) {
    return { status: "mismatch" };
  }
  if (!isDate(period) || (ticker !== null && !isReportedText(ticker))
    || typeof acceptedAtLocal !== "string" || acceptedAtLocal.length !== 19
    || offsetTimestamp(`${acceptedAtLocal}Z`) === null || acceptanceOffset !== null || firstPublicAt !== null
    || retrievalEvidence !== "caller_recorded" || typeof retrievedAt !== "string"
    || (cutoff !== null && typeof cutoff !== "string") || !Array.isArray(transactions)) return { status: "invalid" };
  const retrievalTime = offsetTimestamp(retrievedAt);
  const cutoffTime = offsetTimestamp(cutoff);
  if (retrievalTime === null || (cutoff !== null && cutoffTime === null)) return { status: "invalid" };
  const byCutoff = cutoffTime === null ? null : retrievalTime <= cutoffTime;
  if (retrievedByCutoff !== byCutoff) return { status: "invalid" };

  const sourceUrl = `https://www.sec.gov/Archives/edgar/data/${Number(cik)}/${accession.replace(/-/g, "")}/${accession}.txt`;
  if (!isForm4Source(source, sourceUrl)) return { status: "invalid" };
  const rows: Form4Transaction[] = [];
  for (const item of transactions) {
    const row = readForm4Transaction(item);
    const previous = rows[rows.length - 1];
    if (!row || (previous?.table === "derivative" && row.table === "non_derivative")
      || row.row !== (previous?.table === row.table ? previous.row + 1 : 1)) return { status: "invalid" };
    rows.push(row);
  }
  return {
    status: "ready",
    submission: {
      sourceUrl, sourceSha256: source.sha256, ticker, period, acceptedAtLocal, retrievedAt, cutoff,
      retrievedByCutoff: byCutoff, retrievedFrom: source.retrieved_from, transactions: rows,
    },
  };
}

export async function verifyReplayForm4Original(file: File, expectedSha256: string): Promise<Form4OriginalStatus> {
  if (file.size > FORM4_ORIGINAL_LIMIT) return "tooLarge";
  let bytes: ArrayBuffer;
  try {
    bytes = await file.arrayBuffer();
  } catch {
    return "readError";
  }
  try {
    const digest = await sha256Hex(bytes);
    if (digest) return digest === expectedSha256 ? "matched" : "mismatch";
  } catch {
    return "hashUnavailable";
  }
  return "hashUnavailable";
}
