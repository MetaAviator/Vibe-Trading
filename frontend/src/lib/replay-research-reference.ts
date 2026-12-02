const FILE_LIMIT = 1024 * 1024;
const priceBases = {
  close: "split_adjusted",
  closeadj: "split_dividend_spinoff_adjusted",
  closeunadj: "unadjusted",
} as const;

type PriceField = keyof typeof priceBases;

type ResearchReference = {
  packageId: string;
  archiveSha256: string;
  snapshotSha256: string;
  priceField: PriceField;
  firstDate: string;
  lastDate: string;
  rows: number;
};

export type ResearchReferenceResult =
  | { status: "ready"; reference: ResearchReference }
  | { status: "invalid" | "tooLarge" | "readError" | "noMatch" };

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isDigest(value: unknown): value is string {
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

export async function readReplayResearchReference(file: File, ticker: string): Promise<ResearchReferenceResult> {
  if (file.size > FILE_LIMIT) return { status: "tooLarge" };
  let text: string;
  try {
    text = await file.text();
  } catch {
    return { status: "readError" };
  }

  let summary: unknown;
  try {
    summary = JSON.parse(text);
  } catch {
    return { status: "invalid" };
  }
  if (!isObject(summary)) return { status: "invalid" };
  const {
    package_id: packageId, archive_sha256: archiveSha256, snapshot_sha256: snapshotSha256,
    price_field: priceField, price_basis: priceBasis, rows: totalRows, observed_coverage: coverage,
  } = summary;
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
  return { status: "ready", reference: { packageId, archiveSha256, snapshotSha256, priceField, firstDate, lastDate, rows } };
}
