import { Fragment, useEffect, useMemo, useRef, useState, type ChangeEvent } from "react";
import { ArrowRight, ChartCandlestick, ChevronRight, LockKeyhole, RotateCcw } from "lucide-react";
import { Link } from "react-router";
import { CandlestickChart } from "@/components/charts/CandlestickChart";
import type { TradeMarker } from "@/lib/api";
import {
  compareReplayForm4Indexes, readReplayForm4AsOfSubmission, readReplayForm4Receipt, readReplayForm4Submission,
  readReplayResearchIdentity, readReplayResearchReference, verifyReplayForm4Original, type Form4AsOfSubmissionResult,
  type Form4OriginalStatus, type Form4Receipt, type Form4ReferenceResult, type Form4Submission,
  type ResearchIdentityReceipt, type ResearchIdentityResult, type ResearchReferenceResult,
} from "@/lib/replay-research-reference";
import {
  advanceReplay, compareReplayExits, decide, finishReplay, newReplay,
  prepareReplayThesis, queueReplayExit, REPLAY_CASES, REPLAY_RISK, replayAccount, reviewReplayThesis,
  replayDecisionEvidence, replayFillId, replayReviewEvidence,
  type ReplayCase, type ReplayThesisDraft, type ReplayThesisError,
} from "@/lib/trade-replay";
import { useReplayCopy } from "@/lib/trade-replay-copy";
import { readReplaySnapshot, ReplayImportError, type ImportedReplayCase } from "@/lib/trade-replay-import";
import {
  groupReplayHistoryByAsset, isReplayHistoryStorageEvent, loadReplayHistory,
  newReplayHistoryId, removeReplayHistory, saveReplayHistory,
} from "@/lib/trade-replay-history";

const panel = "rounded-2xl border bg-card";
const control = "inline-flex min-h-10 items-center justify-center gap-2 rounded-lg border px-3 text-sm font-medium hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/60 disabled:cursor-not-allowed disabled:opacity-40";
const primary = `${control} border-primary bg-primary text-primary-foreground hover:bg-primary/90`;
const metric = "mt-1 font-mono text-lg font-semibold tabular-nums";
const decimal = new Intl.NumberFormat(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });

const money = (amount: number) => decimal.format(amount);
const signed = (value: number, suffix = "") => `${value > 0 ? "+" : ""}${money(value)}${suffix}`;

function downloadEvidenceFile(kind: "decision" | "review", evidence: string) {
  const url = URL.createObjectURL(new Blob([evidence], { type: "application/json" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `replay-thesis-${kind}.json`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function TradeReplay() {
  const copy = useReplayCopy();
  const [caseId, setCaseId] = useState(REPLAY_CASES[0].id);
  const [imported, setImported] = useState<{ sample: ImportedReplayCase; revision: number }>();
  const [importError, setImportError] = useState<ReplayImportError | "read">();
  const importRevision = useRef(0);
  const [history, setHistory] = useState(loadReplayHistory);
  const activeImport = caseId === "local" ? imported : undefined;
  const sample = activeImport?.sample ?? REPLAY_CASES.find((item) => item.id === caseId) ?? REPLAY_CASES[0];

  function refreshHistory() {
    setHistory(loadReplayHistory());
  }

  useEffect(() => {
    function sync(event: StorageEvent) {
      if (isReplayHistoryStorageEvent(event.key)) setHistory(loadReplayHistory());
    }
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, []);

  async function importSnapshot(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0];
    if (!file) return;
    event.currentTarget.value = "";
    const revision = ++importRevision.current;
    setImportError(undefined);

    try {
      const parsed = await readReplaySnapshot(file);
      if (revision !== importRevision.current) return;
      setImported({ sample: parsed, revision });
      setCaseId("local");
    } catch (error) {
      if (revision === importRevision.current) {
        setImportError(error instanceof ReplayImportError ? error : "read");
      }
    }
  }

  return (
    <div className="mx-auto max-w-[1460px] space-y-5 p-4 sm:p-6 xl:p-8">
      <header className="flex flex-wrap items-end justify-between gap-4 border-b pb-5">
        <div>
          <Link to="/paper-trading" className="inline-flex items-center gap-1.5 text-xs text-muted-foreground hover:text-foreground">
            {copy.accounts} <ChevronRight size={13} aria-hidden="true" />
          </Link>
          <h1 className="mt-1 text-3xl font-semibold tracking-tight sm:text-4xl">{copy.title}</h1>
          <p className="mt-2 text-sm text-muted-foreground">{copy.description}</p>
        </div>
        <label className="flex items-center gap-3 text-sm font-medium">
          {copy.case}
          <select className="h-10 max-w-56 rounded-lg border bg-card px-3 font-mono" value={caseId}
            onChange={(event) => setCaseId(event.target.value)}>
            {REPLAY_CASES.map((item) => <option key={item.id}>{item.id}</option>)}
            {imported && <option value="local">{imported.sample.symbol} ({copy.local})</option>}
          </select>
        </label>
      </header>
      <div className={`${panel} px-4 py-3`}>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <label htmlFor="replay-file" className="text-sm font-medium">{copy.importFile}</label>
            <p id="replay-import-help" className="mt-1 text-xs text-muted-foreground">{copy.importHelp}</p>
          </div>
          <input id="replay-file" type="file" accept=".json,application/json" onChange={importSnapshot}
            aria-describedby={importError ? "replay-import-help replay-import-error" : "replay-import-help"}
            className="max-w-full text-sm text-muted-foreground file:me-3 file:min-h-10 file:rounded-lg file:border file:border-border file:bg-background file:px-3 file:font-medium file:text-foreground hover:file:bg-muted" />
        </div>
        {importError && (
          <p id="replay-import-error" role="alert" className="mt-2 text-sm text-destructive">
            {importError === "read" ? copy.readError : copy.importError(importError)}
          </p>
        )}
        {activeImport && (
          <div className="mt-3 border-t pt-3">
            <h2 className="text-sm font-medium">{copy.snapshotDetails}</h2>
            <dl className="mt-2 grid gap-2 text-xs sm:grid-cols-2 xl:grid-cols-4">
              {([
                [copy.dataSource, activeImport.sample.source],
                [copy.snapshotId, activeImport.sample.snapshotId],
                [copy.snapshotSha256, activeImport.sample.snapshotSha256 ?? copy.snapshotSha256Unavailable],
                [copy.adjustment, activeImport.sample.adjustment],
                [copy.cutoff, activeImport.sample.decisionDate],
              ] as const).map(([label, value]) => (
                <div key={label} className="min-w-0">
                  <dt className="text-muted-foreground">{label}</dt>
                  <dd className="mt-0.5 break-words font-mono">{value}</dd>
                </div>
              ))}
            </dl>
          </div>
        )}
      </div>
      <ReplayHistory history={history} onChange={refreshHistory} />
      <Replay key={activeImport ? `local-${activeImport.revision}` : sample.id}
        sample={sample} imported={activeImport?.sample} onHistoryChange={refreshHistory} />
    </div>
  );
}

function Replay({ sample, imported, onHistoryChange }: {
  sample: ReplayCase;
  imported?: ImportedReplayCase;
  onHistoryChange: () => void;
}) {
  const copy = useReplayCopy();
  const [state, setState] = useState(() => newReplay(sample));
  const maxSessions = sample.bars.length - 1 - sample.decisionIndex;
  const initialDraft: ReplayThesisDraft = { reason: "", direction: "up", sessions: String(Math.min(5, maxSessions)), invalidationPrice: "" };
  const [draft, setDraft] = useState(initialDraft);
  const [thesisError, setThesisError] = useState<ReplayThesisError>();
  const thesisEditor = useRef<HTMLDetailsElement>(null);
  const historyKey = useRef<{ id: string; savedAt: string } | null>(null);
  const [savedHistory, setSavedHistory] = useState<"decision" | "review" | "error">();
  const bars = useMemo(() => sample.bars.slice(0, state.index + 1), [sample, state.index]);
  const bar = bars[bars.length - 1];
  const complete = state.index === sample.bars.length - 1;
  const account = replayAccount(state, bar);
  const thesis = state.thesis;
  const review = reviewReplayThesis(state, sample);
  const markers = useMemo<TradeMarker[]>(() => {
    const fills: TradeMarker[] = [];
    if (state.entry) fills.push({ time: sample.bars[state.entry.index].time, side: "BUY", price: state.entry.price, qty: state.entry.shares });
    if (state.exit) fills.push({ time: sample.bars[state.exit.index].time, side: "SELL", price: state.exit.price, qty: state.exit.shares });
    return fills;
  }, [sample, state.entry, state.exit]);

  const entry = complete && state.decision === "pass"
    ? advanceReplay(decide(newReplay(sample), "long"), sample).entry
    : state.entry;
  const comparisons = complete && entry ? compareReplayExits(sample, entry, state.index) : [];
  const exitLabel = { manual: copy.manual, stop: copy.stopExit, sma: copy.smaExit };
  const canExit = !complete && account.shares > 0 && !state.pending;
  const decisionStatus = state.pending === "buy" ? copy.pendingBuy
    : state.pending === "sell" ? copy.pendingSell
    : state.decision === "pass" ? copy.passed
    : state.rejected ? copy.rejected
    : state.exit ? copy.closed
    : state.entry ? copy.holding : copy.choose;

  function updateDraft(values: Partial<ReplayThesisDraft>) {
    setDraft((current) => ({ ...current, ...values }));
    setThesisError(undefined);
  }

  function recordDecision(decision: "long" | "pass") {
    const prepared = prepareReplayThesis(draft, sample);
    if (typeof prepared === "string") {
      setThesisError(prepared);
      if (thesisEditor.current) thesisEditor.current.open = true;
      return;
    }
    setState((current) => decide(current, decision, prepared ?? undefined));
  }

  function restart() {
    setState(newReplay(sample));
    setDraft(initialDraft);
    setThesisError(undefined);
    historyKey.current = null;
    setSavedHistory(undefined);
  }

  function downloadEvidence(kind: "decision" | "review") {
    const evidence = kind === "decision"
      ? replayDecisionEvidence(state, sample, imported)
      : replayReviewEvidence(state, sample, imported);
    if (evidence) downloadEvidenceFile(kind, evidence);
  }

  function saveToHistory(kind: "decision" | "review") {
    try {
      const reviewFile = kind === "review" ? replayReviewEvidence(state, sample, imported) : null;
      const decisionFile = reviewFile
        ? JSON.parse(reviewFile).decision_json as string
        : replayDecisionEvidence(state, sample, imported);
      if (!decisionFile || (kind === "review" && !reviewFile)) return;
      const identity = historyKey.current ?? { id: newReplayHistoryId(), savedAt: new Date().toISOString() };
      if (!saveReplayHistory({ ...identity, decisionFile, reviewFile })) {
        setSavedHistory("error");
        return;
      }
      historyKey.current = identity;
      setSavedHistory(kind);
      onHistoryChange();
    } catch {
      setSavedHistory("error");
    }
  }

  return (
    <>
      <div className="grid min-w-0 items-start gap-4 xl:grid-cols-[minmax(0,1fr)_300px]">
        <section className={`${panel} min-w-0 overflow-hidden`} aria-labelledby="replay-chart-title">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b px-4 py-3">
            <div className="flex items-center gap-3">
              <span className="rounded-lg bg-primary/10 p-2 text-primary"><ChartCandlestick size={18} aria-hidden="true" /></span>
              <div>
                <h2 id="replay-chart-title" className="font-semibold">{sample.id} <span className="ms-1 text-sm font-normal text-muted-foreground">{copy.chart}</span></h2>
                <p className="mt-0.5 font-mono text-xs text-muted-foreground">{bar.time} · USD</p>
              </div>
            </div>
            <span className="rounded-full border px-2.5 py-1 text-xs text-muted-foreground">{imported ? copy.local : copy.synthetic}</span>
          </div>
          <dl className="grid grid-cols-4 gap-2 px-4 py-3 text-xs sm:max-w-lg">
            {([[copy.open, bar.open], [copy.high, bar.high], [copy.low, bar.low], [copy.close, bar.close]] as const).map(([label, value]) => (
              <div key={label}><dt className="text-muted-foreground">{label}</dt><dd className="mt-0.5 font-mono text-sm">{money(value)}</dd></div>
            ))}
          </dl>
          <div className="px-2 sm:px-4">
            <CandlestickChart data={bars} markers={markers} height={340} initialOverlays={["ma10", "ma20"]} />
          </div>
          <div className="mt-2 space-y-3 border-t px-4 py-3">
            <div className="flex items-center gap-3 text-xs text-muted-foreground">
              <progress className="h-1.5 min-w-0 flex-1 accent-primary" value={state.index - sample.decisionIndex} max={sample.bars.length - 1 - sample.decisionIndex} aria-label={copy.shown} />
              <span className="font-mono tabular-nums">{bars.length}/{sample.bars.length}</span>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <button type="button" className={primary} disabled={!state.decision || complete} onClick={() => setState((current) => advanceReplay(current, sample))}>
                {copy.next} <ArrowRight size={15} aria-hidden="true" />
              </button>
              <button type="button" className={control} disabled={!state.decision || complete} onClick={() => setState((current) => finishReplay(current, sample))}>
                {copy.finish}
              </button>
              <button type="button" className={`${control} ms-auto`} onClick={restart}>
                <RotateCcw size={14} aria-hidden="true" /> {copy.reset}
              </button>
            </div>
            {complete && <p role="status" className="text-sm font-medium">{copy.complete}</p>}
          </div>
        </section>

        <section className={`${panel} min-w-0 divide-y`} aria-labelledby="decision-title">
          <div className="space-y-3 p-4">
            <h2 id="decision-title" className="font-semibold">{copy.decision}</h2>
            {!state.decision && (
              <details ref={thesisEditor} className="rounded-lg border px-3 py-2 text-sm">
                <summary className="cursor-pointer font-medium">{copy.recordThesis}</summary>
                <div className="mt-2 space-y-2">
                  <p className="text-xs text-muted-foreground">{copy.thesisHelp}</p>
                  <label className="block">
                    {copy.thesisReason}
                    <textarea className="mt-1 block w-full rounded-md border bg-background p-2" rows={3} maxLength={600}
                      value={draft.reason} onChange={(event) => updateDraft({ reason: event.target.value })} />
                  </label>
                  {draft.reason.trim() && (
                    <>
                      <label className="block">
                        {copy.thesisDirection}
                        <select className="mt-1 block w-full rounded-md border bg-background p-2" value={draft.direction}
                          onChange={(event) => updateDraft({ direction: event.target.value === "down" ? "down" : "up" })}>
                          <option value="up">{copy.directionUp}</option>
                          <option value="down">{copy.directionDown}</option>
                        </select>
                      </label>
                      <label className="block">
                        {copy.observationSessions}
                        <input className="mt-1 block w-full rounded-md border bg-background p-2" type="number" min={1} max={maxSessions}
                          aria-invalid={thesisError === "invalidHorizon"} value={draft.sessions}
                          onChange={(event) => updateDraft({ sessions: event.target.value })} />
                      </label>
                      <label className="block">
                        {copy.invalidationPrice}
                        <input className="mt-1 block w-full rounded-md border bg-background p-2" type="text" inputMode="decimal"
                          aria-invalid={thesisError === "invalidThreshold"} aria-describedby="thesis-invalidation-rule"
                          value={draft.invalidationPrice} onChange={(event) => updateDraft({ invalidationPrice: event.target.value })} />
                      </label>
                      <p id="thesis-invalidation-rule" className="text-xs text-muted-foreground">
                        {draft.direction === "up" ? copy.invalidationBelow : copy.invalidationAbove}
                      </p>
                    </>
                  )}
                </div>
              </details>
            )}
            {thesisError && <p className="text-sm text-destructive" role="alert">{copy[thesisError]}</p>}
            <div className="grid grid-cols-2 gap-2">
              <button type="button" className={primary} disabled={!!state.decision} onClick={() => recordDecision("long")}>{copy.buy}</button>
              <button type="button" className={control} disabled={!!state.decision} onClick={() => recordDecision("pass")}>{copy.pass}</button>
            </div>
            <p aria-live="polite" className="min-h-10 text-sm text-muted-foreground">{decisionStatus}</p>
            <dl className="grid grid-cols-2 gap-3 text-xs text-muted-foreground">
              <div><dt>{copy.stop}</dt><dd className="mt-1 font-mono text-sm text-foreground">{money(sample.stop)}</dd></div>
              <div><dt>{copy.risk}</dt><dd className="mt-1 font-mono text-sm text-foreground">{money(REPLAY_RISK)} USD</dd></div>
            </dl>
          </div>
          <div className="p-4">
            <dl className="grid grid-cols-2 gap-x-3 gap-y-4 text-xs">
              <div><dt className="text-muted-foreground">{copy.equity} · USD</dt><dd className={metric}>{money(account.equity)}</dd></div>
              <div><dt className="text-muted-foreground">{copy.pnl} · USD</dt><dd className={metric}>{signed(account.pnl)}</dd></div>
              <div><dt className="text-muted-foreground">{copy.cash}</dt><dd className="mt-1 font-mono">{money(account.cash)}</dd></div>
              <div><dt className="text-muted-foreground">{copy.shares}</dt><dd className="mt-1 font-mono">{account.shares}</dd></div>
            </dl>
            <button type="button" className={`${control} mt-4 w-full`} disabled={!canExit} onClick={() => setState(queueReplayExit)}>{copy.sell}</button>
          </div>
          <div className="p-4">
            <h3 className="mb-2 text-sm font-medium">{copy.events}</h3>
            {markers.length === 0 ? <p className="text-sm text-muted-foreground">{copy.noFills}</p> : (
              <ul className="space-y-2 text-xs">
                {markers.map((fill) => (
                  <li className="grid grid-cols-[1fr_auto] gap-x-2 gap-y-0.5" key={fill.side}>
                    <span className="font-medium">{fill.side === "BUY" ? copy.buyFill : exitLabel[state.exit!.reason]}</span>
                    <span className="font-mono">{fill.qty} × {money(fill.price)}</span>
                    <time className="font-mono text-muted-foreground">{fill.time}</time>
                    {thesis && <code className="col-span-2 break-all text-muted-foreground">{replayFillId(fill.side, fill.time)}</code>}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>
      </div>

      {thesis && (
        <section className={`${panel} p-4 sm:p-5`} aria-labelledby="thesis-review-title">
          <h2 id="thesis-review-title" className="text-lg font-semibold">{copy.thesisReview}</h2>
          <p className="mt-2 whitespace-pre-wrap break-words text-sm">{thesis.reason}</p>
          <dl className="mt-3 grid gap-2 text-xs sm:grid-cols-2 xl:grid-cols-4">
            {([
              [copy.referenceClose, `${sample.id} · ${thesis.cutoff} · ${money(thesis.closeCents / 100)} USD`],
              [copy.thesisDirection, thesis.direction === "up" ? copy.directionUp : copy.directionDown],
              [copy.observationSessions, thesis.sessions],
              [copy.invalidationPrice, `${thesis.direction === "up" ? "≤" : "≥"} ${money(thesis.invalidationCents / 100)}`],
            ] as const).map(([label, value]) => (
              <div className="min-w-0" key={label}>
                <dt className="text-muted-foreground">{label}</dt>
                <dd className="mt-1 break-words font-mono">{value}</dd>
              </div>
            ))}
          </dl>
          <div className="mt-3 space-y-1 border-t pt-3 text-sm" aria-live="polite">
            {review ? (
              <>
                <p>{review.directionMatched ? copy.directionMatched : copy.directionMissed}</p>
                <p className="font-mono text-xs text-muted-foreground">{review.date} · {signed(review.priceChangePercent, "%")}</p>
                <p>{review.invalidatedOn ? copy.invalidatedOn(review.invalidatedOn) : copy.notInvalidated}</p>
              </>
            ) : <p className="text-muted-foreground">{copy.thesisPending(thesis.sessions)}</p>}
          </div>
          {state.index === sample.decisionIndex && (
            <div className="mt-3 space-y-2">
              <p className="text-xs text-muted-foreground">{copy.evidenceHelp}</p>
              <div className="flex flex-wrap gap-2">
                <button type="button" className={control} onClick={() => saveToHistory("decision")}>{copy.saveThesis}</button>
                <button type="button" className={control} onClick={() => downloadEvidence("decision")}>{copy.downloadDecision}</button>
              </div>
            </div>
          )}
          {review && (
            <div className="mt-3 flex flex-wrap gap-2">
              <button type="button" className={control} onClick={() => saveToHistory("review")}>{copy.saveReview}</button>
              <button type="button" className={control} onClick={() => downloadEvidence("review")}>{copy.downloadReview}</button>
            </div>
          )}
          {savedHistory === "error"
            ? <p role="alert" className="mt-2 text-sm text-destructive">{copy.historyWriteError}</p>
            : savedHistory && <p role="status" className="mt-2 text-sm text-muted-foreground">
              {savedHistory === "review" ? copy.historyReviewSaved : copy.historyDecisionSaved}
            </p>}
        </section>
      )}

      <section className={`${panel} p-4 sm:p-5`} aria-labelledby="comparison-title">
        <h2 id="comparison-title" className="text-lg font-semibold">{copy.comparison}</h2>
        {!complete ? (
          <p className="mt-2 flex items-center gap-2 text-sm text-muted-foreground"><LockKeyhole size={14} aria-hidden="true" /> {copy.sealed}</p>
        ) : !entry ? (
          <p className="mt-2 text-sm text-muted-foreground">{copy.noEntry}</p>
        ) : (
          <>
            <p className="mt-2 text-sm text-muted-foreground">
              {state.decision === "pass" ? copy.hypothetical : copy.entry} · {sample.bars[entry.index].time} · {money(entry.price)} USD
            </p>
            <div className="mt-4 grid gap-3 sm:grid-cols-2">
              {comparisons.map((result) => (
                <article key={result.period} className="rounded-xl border bg-background p-4">
                  <div className="flex items-center justify-between gap-3">
                    <h3 className="font-medium">SMA {result.period}</h3>
                    <span className="font-mono text-2xl font-semibold">{signed(result.r, "R")}</span>
                  </div>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {result.exit ? `${exitLabel[result.exit.reason]} · ${sample.bars[result.exit.index].time}` : copy.openMark} · {money(result.mark)} USD
                  </p>
                  <dl className="mt-4 grid grid-cols-2 gap-3 border-t pt-3 text-xs sm:grid-cols-4">
                    {([[copy.gain, signed(result.gain * 100, "%")], [copy.duration, result.holding], ["MAE", signed(result.mae * 100, "%")], ["MFE", signed(result.mfe * 100, "%")]] as const).map(([label, value]) => (
                      <div key={label}><dt className="text-muted-foreground">{label}</dt><dd className="mt-1 font-mono text-sm">{value}</dd></div>
                    ))}
                  </dl>
                </article>
              ))}
            </div>
          </>
        )}
      </section>
      <details className="rounded-xl border bg-card px-4 py-3 text-sm">
        <summary className="cursor-pointer font-medium">{copy.rules}</summary>
        <div className="mt-3 max-w-3xl space-y-2 leading-relaxed text-muted-foreground">
          <p>{imported ? copy.importedRules : copy.source}</p><p>{copy.sizing}</p><p>{copy.model}</p><p>{copy.metrics}</p>
        </div>
      </details>
    </>
  );
}

function ReplayResearchReference({ asset }: { asset?: { key: string; caseId: string } }) {
  const copy = useReplayCopy();
  const revision = useRef(0);
  const identityRevision = useRef(0);
  const [loaded, setLoaded] = useState<{
    key: string;
    reference: Extract<ResearchReferenceResult, { status: "ready" }>["reference"];
    identity?: ResearchIdentityReceipt;
  }>();
  const [error, setError] = useState<{ key: string; status: Exclude<ResearchReferenceResult["status"], "ready"> }>();
  const [identityError, setIdentityError] = useState<{
    key: string; status: Exclude<ResearchIdentityResult["status"], "ready">;
  }>();
  if (!asset) return null;
  const { key, caseId } = asset;
  const reference = loaded?.key === key ? loaded.reference : undefined;
  const identity = loaded?.key === key ? loaded.identity : undefined;
  const match = identity?.match;
  const provenance = reference?.provenance;
  const extractionTime = provenance?.extractedAt
    ? provenance.extractedAt + (provenance.extractionTimezone === "unknown" ? ` · ${copy.researchReferenceTimezoneUnknown}` : "")
    : copy.researchReferenceNotRecorded;

  async function openSummary(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0];
    if (!file) return;
    event.currentTarget.value = "";
    const requested = ++revision.current;
    setError(undefined);
    const result = await readReplayResearchReference(file, caseId);
    if (requested !== revision.current) return;
    if (result.status === "ready") {
      identityRevision.current++;
      setIdentityError(undefined);
      setLoaded({ key, reference: result.reference });
    } else setError({ key, status: result.status });
  }

  async function openIdentity(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0];
    if (!file || !reference) return;
    event.currentTarget.value = "";
    const requested = ++identityRevision.current;
    setIdentityError(undefined);
    const result = await readReplayResearchIdentity(file, caseId, reference);
    if (requested !== identityRevision.current) return;
    if (result.status === "ready") {
      setLoaded((current) => current?.reference === reference ? { ...current, identity: result.receipt } : current);
    } else setIdentityError({ key, status: result.status });
  }

  return (
    <section className="mt-3 rounded-lg border p-3" aria-labelledby="replay-research-title">
      <h3 id="replay-research-title" className="text-sm font-medium">{copy.researchReference} · {caseId}</h3>
      <p id="replay-research-help" className="mt-1 text-xs text-muted-foreground">{copy.researchReferenceHelp}</p>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <label className="min-w-0 text-xs font-medium">
          {copy.researchReferenceFile}
          <input type="file" accept=".json,application/json" aria-describedby="replay-research-help" onChange={openSummary}
            className="mt-1 block max-w-full text-xs file:me-2 file:rounded-md file:border file:bg-background file:px-2 file:py-1" />
        </label>
        {reference && (
          <button type="button" className={control} onClick={() => {
            revision.current++;
            identityRevision.current++;
            setLoaded(undefined);
            setError(undefined);
            setIdentityError(undefined);
          }}>{copy.researchReferenceClear}</button>
        )}
      </div>
      {error?.key === key && <p role="alert" className="mt-2 text-sm text-destructive">{copy.researchReferenceError[error.status]}</p>}
      {reference && (
        <>
          <p role="status" className="mt-2 text-xs text-muted-foreground">{copy.researchReferenceScope}</p>
          <dl className="mt-2 grid gap-2 text-xs sm:grid-cols-2">
            {[
              [copy.researchReferenceCoverage, `${reference.firstDate} – ${reference.lastDate} · ${reference.rows}`],
              [copy.researchReferenceBasis, `${reference.priceField} · ${copy.researchPriceBasis[reference.priceField]}`],
              [copy.researchReferenceAvailability, provenance ? copy.researchReferenceUnverified : copy.researchReferenceUnknown],
              ...(provenance ? [
                [copy.researchReferenceSchema, `${provenance.source} · ${provenance.table}`],
                ...(match?.status === "matched" ? [] : [[copy.researchReferenceIdentity, copy.researchReferenceTickerOnly]]),
                [copy.researchReferenceExtraction, extractionTime],
                [copy.researchReferenceManifest, provenance.manifestSha256 ?? copy.researchReferenceNotRecorded],
              ] : []),
              [copy.researchReferencePackage, reference.packageId],
              [copy.researchReferenceArchive, reference.archiveSha256],
              [copy.researchReferenceSource, reference.snapshotSha256],
            ].map(([label, value]) => (
              <div key={label} className="min-w-0">
                <dt className="text-muted-foreground">{label}</dt><dd className="break-words font-mono">{value}</dd>
              </div>
            ))}
          </dl>
          {provenance?.manifestSha256 && (
            <div className="mt-3 border-t pt-3">
              <label className="block min-w-0 text-xs font-medium">
                {copy.researchIdentityFile}
                <input type="file" accept=".json,application/json" aria-describedby="replay-identity-help" onChange={openIdentity}
                  className="mt-1 block max-w-full text-xs file:me-2 file:rounded-md file:border file:bg-background file:px-2 file:py-1" />
              </label>
              <p id="replay-identity-help" className="mt-1 text-xs text-muted-foreground">{copy.researchIdentityHelp}</p>
              {identityError?.key === key && (
                <p role="alert" className="mt-2 text-sm text-destructive">{copy.researchIdentityError[identityError.status]}</p>
              )}
              {identity && (
                <>
                  <p role="status" className="mt-2 text-xs text-muted-foreground">
                    {identity.match.status === "ambiguous"
                      ? copy.researchIdentityStatus.ambiguous(identity.match.candidates)
                      : copy.researchIdentityStatus[identity.match.status]}
                  </p>
                  <dl className="mt-2 grid gap-2 text-xs sm:grid-cols-2">
                    {[
                      [copy.researchIdentitySource, "Sharadar TICKERS stocks"],
                      ...(match?.status === "matched" ? [
                        [copy.researchIdentityId, match.permaticker],
                        [copy.researchIdentityWindow, `${match.firstDate} – ${match.lastDate}`],
                      ] : []),
                      [copy.researchIdentitySnapshot, identity.snapshotSha256],
                      [copy.researchIdentityExtraction, identity.extractedAt
                        ? identity.extractedAt + (identity.extractionTimezone === "unknown" ? ` · ${copy.researchReferenceTimezoneUnknown}` : "")
                        : copy.researchReferenceNotRecorded],
                    ].map(([label, value]) => (
                      <div key={label} className="min-w-0">
                        <dt className="text-muted-foreground">{label}</dt><dd className="break-words font-mono">{value}</dd>
                      </div>
                    ))}
                  </dl>
                </>
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
}

const FORM4_PAGE_SIZE = 25;

function ReplayForm4Original({ expectedSha256 }: { expectedSha256: string }) {
  const labels = useReplayCopy().form4.submission.original;
  const revision = useRef(0);
  const [status, setStatus] = useState<Form4OriginalStatus | "checking">();

  async function checkOriginal(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0];
    if (!file) return;
    event.currentTarget.value = "";
    const request = ++revision.current;
    setStatus("checking");
    const result = await verifyReplayForm4Original(file, expectedSha256);
    if (request === revision.current) setStatus(result);
  }

  const isError = status && status !== "checking" && status !== "matched";
  return (
    <div className="mt-2">
      <label className="block min-w-0 text-xs font-medium">
        {labels.file}
        <input type="file" accept=".txt,text/plain" aria-describedby="replay-form4-original-help"
          onChange={checkOriginal}
          className="mt-1 block max-w-full text-xs file:me-2 file:rounded-md file:border file:bg-background file:px-2 file:py-1" />
      </label>
      <p id="replay-form4-original-help" className="mt-1 text-xs text-muted-foreground">{labels.help}</p>
      <p role="status" className={`text-xs ${isError ? "text-destructive" : "text-muted-foreground"}`}>
        {status && labels[status]}
      </p>
    </div>
  );
}

function ReplayForm4Transactions({ reference }: { reference: Form4Receipt }) {
  const copy = useReplayCopy();
  const labels = copy.form4.submission;
  const unknown = copy.researchReferenceNotRecorded;
  const revision = useRef(0);
  const [mode, setMode] = useState<"archive" | "cutoff">("archive");
  const [cutoff, setCutoff] = useState("");
  const [submission, setSubmission] = useState<Form4Submission>();
  const [error, setError] = useState<Exclude<Form4AsOfSubmissionResult["status"], "ready" | "excluded">>();
  const [excluded, setExcluded] = useState<Extract<Form4AsOfSubmissionResult, { status: "excluded" }>["reason"]>();
  const [page, setPage] = useState(0);
  const atCutoff = mode === "cutoff";
  const start = page * FORM4_PAGE_SIZE;
  const total = submission?.transactions.length ?? 0;

  function clearSubmission() {
    revision.current++;
    setSubmission(undefined);
    setError(undefined);
    setExcluded(undefined);
  }

  async function openSubmission(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0];
    if (!file) return;
    event.currentTarget.value = "";
    const request = ++revision.current;
    setError(undefined);
    if (atCutoff) {
      setSubmission(undefined);
      setExcluded(undefined);
    }
    const result = atCutoff
      ? await readReplayForm4AsOfSubmission(file, reference, cutoff)
      : await readReplayForm4Submission(file, reference);
    if (request !== revision.current) return;
    if (result.status === "ready") {
      setPage(0);
      setSubmission(result.submission);
    } else if (result.status === "excluded") {
      setExcluded(result.reason);
    } else {
      setError(result.status);
    }
  }

  return (
    <section className="mt-3 min-w-0 border-t pt-3">
      <h4 id="replay-form4-transactions-title" className="text-sm font-medium">{labels.title}</h4>
      <div className="mt-2 flex flex-wrap gap-2">
        <label className="min-w-0 text-xs font-medium">
          {labels.view}
          <select value={mode} className={`${control} mt-1 block`} onChange={(event) => {
            clearSubmission();
            setMode(event.currentTarget.value === "cutoff" ? "cutoff" : "archive");
          }}>
            <option value="archive">{labels.archive}</option>
            <option value="cutoff">{labels.asOf.title}</option>
          </select>
        </label>
        {atCutoff && (
          <label className="min-w-0 text-xs font-medium">
            {labels.asOf.cutoff}
            <input value={cutoff} placeholder="2026-01-07T08:45:00+08:00" spellCheck={false}
              className={`${control} mt-1 block max-w-full font-mono`} onChange={(event) => {
                clearSubmission();
                setCutoff(event.currentTarget.value);
              }} />
          </label>
        )}
      </div>
      <p id="replay-form4-transactions-help" className="mt-1 text-xs text-muted-foreground">
        {atCutoff ? labels.asOf.help : labels.help}
      </p>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <label className="min-w-0 text-xs font-medium">
          {atCutoff ? labels.asOf.file : labels.file}
          <input type="file" accept=".json,application/json" aria-describedby="replay-form4-transactions-help"
            onChange={openSubmission}
            className="mt-1 block max-w-full text-xs file:me-2 file:rounded-md file:border file:bg-background file:px-2 file:py-1" />
        </label>
        {(submission || excluded) && (
          <button type="button" className={control} onClick={clearSubmission}>{labels.clear}</button>
        )}
      </div>
      {error && <p role="alert" className="mt-2 text-sm text-destructive">
        {error === "invalidCutoff" || error === "cutoffMismatch" || (atCutoff && error === "invalid")
          ? labels.asOf.error[error] : labels.error[error]}
      </p>}
      {excluded && <p role="status" className="mt-2 text-xs text-muted-foreground">{labels.asOf.excluded[excluded]}</p>}
      {submission && (
        <>
          {atCutoff && <p role="status" className="mt-2 text-xs text-muted-foreground">{labels.asOf.available}</p>}
          <dl className="mt-2 grid gap-2 text-xs sm:grid-cols-2">
            {[
              [labels.ticker, submission.ticker ?? unknown],
              ...(reference.period === null ? [[copy.form4.period, submission.period]] : []),
              [labels.accepted, submission.acceptedAtLocal],
              [copy.form4.retrieved, submission.retrievedAt],
              ...(submission.retrievedFrom ? [[copy.form4.retrievedFrom, submission.retrievedFrom]] : []),
              ...(submission.cutoff ? [[copy.form4.cutoff, submission.cutoff]] : []),
              [labels.sha256, submission.sourceSha256],
            ].map(([label, value]) => (
              <div key={label} className="min-w-0">
                <dt className="text-muted-foreground">{label}</dt><dd className="break-words font-mono">{value}</dd>
              </div>
            ))}
          </dl>
          {submission.retrievedByCutoff !== null && (
            <p className="mt-2 text-xs text-muted-foreground">
              {submission.retrievedByCutoff ? copy.form4.retrievedBy : copy.form4.retrievedAfter}
            </p>
          )}
          <a className="mt-2 inline-flex text-xs underline underline-offset-2" href={submission.sourceUrl} target="_blank" rel="noreferrer">
            {labels.source}
          </a>
          <ReplayForm4Original key={submission.sourceSha256} expectedSha256={submission.sourceSha256} />
          {total === 0 ? <p className="mt-2 text-xs text-muted-foreground">{labels.noRows}</p> : (
            <div className="mt-2 max-w-full overflow-x-auto rounded-md border" tabIndex={0}
              role="region" aria-labelledby="replay-form4-transactions-title">
              <table className="w-full min-w-[48rem] text-left text-xs" aria-labelledby="replay-form4-transactions-title">
                <thead className="bg-muted/40">
                  <tr>
                    {[labels.row, labels.security, labels.date, labels.code, labels.side, labels.ownership,
                      labels.shares, labels.price, labels.footnotes].map((label) => (
                      <th key={label} scope="col" className="px-2 py-2 font-medium">{label}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {submission.transactions.slice(start, start + FORM4_PAGE_SIZE).map((row) => (
                    <tr key={`${row.table}-${row.row}`} className="border-t align-top">
                      <th scope="row" className="whitespace-nowrap px-2 py-2 font-medium">
                        {labels.table[row.table]} · {row.row}
                      </th>
                      {[row.security, row.date, row.code, row.side ? labels.sides[row.side] : null,
                        row.ownership ? labels.owners[row.ownership] : null, row.shares, row.price,
                        row.footnotes.join(", ") || null].map((value, index) => (
                        <td key={index} className="max-w-56 break-words px-2 py-2">{value ?? unknown}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {total > FORM4_PAGE_SIZE && (
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <button type="button" className={control} disabled={start === 0} onClick={() => setPage(page - 1)}>
                {labels.previous}
              </button>
              <p role="status" className="text-xs">{labels.range(start + 1, Math.min(start + FORM4_PAGE_SIZE, total), total)}</p>
              <button type="button" className={control} disabled={start + FORM4_PAGE_SIZE >= total} onClick={() => setPage(page + 1)}>
                {labels.next}
              </button>
            </div>
          )}
        </>
      )}
    </section>
  );
}

function ReplayForm4IndexComparison({ reference, ticker }: { reference: Form4Receipt; ticker: string }) {
  const copy = useReplayCopy();
  const labels = copy.form4.comparison;
  const unknown = copy.researchReferenceNotRecorded;
  const revision = useRef(0);
  const [comparison, setComparison] = useState<{
    receipt: Form4Receipt;
    result: NonNullable<ReturnType<typeof compareReplayForm4Indexes>>;
  }>();
  const [error, setError] = useState<Exclude<Form4ReferenceResult["status"], "ready"> | "mismatch">();

  async function openComparison(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0];
    if (!file) return;
    event.currentTarget.value = "";
    const request = ++revision.current;
    setError(undefined);
    const input = await readReplayForm4Receipt(file, ticker);
    if (request !== revision.current) return;
    if (input.status !== "ready") {
      setError(input.status);
      return;
    }
    const result = compareReplayForm4Indexes(reference, input.receipt);
    if (result) setComparison({ receipt: input.receipt, result });
    else setError("mismatch");
  }

  const fieldLabels = {
    form: labels.form,
    filingDate: copy.form4.filingDate,
    period: copy.form4.period,
    acceptedAt: copy.form4.accepted,
  };
  const difference = comparison?.result.difference;
  let differenceLabel: string | undefined;
  if (difference) {
    const perSecond = 1_000_000n;
    const perHour = 3600n * perSecond;
    const seconds = difference / perSecond;
    const fraction = (difference % perSecond).toString().padStart(6, "0").replace(/0+$/, "");
    differenceLabel = difference % perHour === 0n
      ? labels.hoursApart(difference / perHour)
      : labels.secondsApart(fraction ? `${seconds}.${fraction}` : seconds.toString());
  }

  return (
    <details className="mt-3 min-w-0 border-t pt-3">
      <summary id="replay-form4-compare-title" className="cursor-pointer text-sm font-medium">{labels.title}</summary>
      <p id="replay-form4-compare-help" className="mt-1 text-xs text-muted-foreground">{labels.help}</p>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <label className="min-w-0 text-xs font-medium">
          {labels.file}
          <input type="file" accept=".json,application/json" aria-describedby="replay-form4-compare-help"
            onChange={openComparison}
            className="mt-1 block max-w-full text-xs file:me-2 file:rounded-md file:border file:bg-background file:px-2 file:py-1" />
        </label>
        {comparison && (
          <button type="button" className={control} onClick={() => {
            revision.current++;
            setComparison(undefined);
            setError(undefined);
          }}>{labels.clear}</button>
        )}
      </div>
      {error && (
        <p role="alert" className="mt-2 text-sm text-destructive">
          {error === "mismatch" ? labels.mismatch : copy.form4.error[error]}
        </p>
      )}
      {comparison && (
        <>
          <p role="status" className="mt-2 text-xs font-medium">
            {labels.summaries[comparison.result.status]} {differenceLabel}
          </p>
          {comparison.result.sameSnapshot && <p className="mt-1 text-xs text-muted-foreground">{labels.sameSnapshot}</p>}
          <div className="mt-2 grid gap-2 text-xs sm:grid-cols-2">
            {[
              { label: labels.primary, receipt: reference },
              { label: labels.comparison, receipt: comparison.receipt },
            ].map(({ label, receipt }) => (
              <div key={label} className="min-w-0 rounded-md border p-2">
                <h4 className="font-medium">{label}</h4>
                <dl className="mt-1 space-y-1">
                  <div>
                    <dt className="text-muted-foreground">{copy.form4.retrievedFrom}</dt>
                    <dd className="break-words">{receipt.retrievedFrom ?? unknown}</dd>
                  </div>
                  <div>
                    <dt className="text-muted-foreground">{copy.form4.sha256}</dt>
                    <dd className="break-words font-mono">{receipt.sourceSha256}</dd>
                  </div>
                </dl>
              </div>
            ))}
          </div>
          <div className="mt-2 max-w-full overflow-x-auto rounded-md border" tabIndex={0}
            role="region" aria-labelledby="replay-form4-compare-title">
            <table className="w-full min-w-[42rem] text-left text-xs" aria-labelledby="replay-form4-compare-title">
              <thead className="bg-muted/40">
                <tr>
                  {[labels.field, labels.primary, labels.comparison, labels.result].map((label) => (
                    <th key={label} scope="col" className="px-2 py-2 font-medium">{label}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {comparison.result.rows.map(({ field, left, right, status }) => (
                  <tr key={field} className="border-t">
                    <th scope="row" className="px-2 py-2 font-medium">{fieldLabels[field]}</th>
                    <td className="whitespace-nowrap px-2 py-2 font-mono">{left ?? unknown}</td>
                    <td className="whitespace-nowrap px-2 py-2 font-mono">{right ?? unknown}</td>
                    <td className="px-2 py-2">{labels[status]}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </details>
  );
}

function ReplayForm4Reference({ ticker }: { ticker: string }) {
  const copy = useReplayCopy();
  const revision = useRef(0);
  const [receipt, setReceipt] = useState<Extract<Form4ReferenceResult, { status: "ready" }>["receipt"]>();
  const [error, setError] = useState<Exclude<Form4ReferenceResult["status"], "ready">>();

  async function openReceipt(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0];
    if (!file) return;
    event.currentTarget.value = "";
    const request = ++revision.current;
    setError(undefined);
    const result = await readReplayForm4Receipt(file, ticker);
    if (request !== revision.current) return;
    if (result.status === "ready") setReceipt(result.receipt);
    else setError(result.status);
  }

  return (
    <section className="mt-3 rounded-lg border p-3" aria-labelledby="replay-form4-title">
      <h3 id="replay-form4-title" className="text-sm font-medium">{copy.form4.title} · {ticker}</h3>
      <p id="replay-form4-help" className="mt-1 text-xs text-muted-foreground">{copy.form4.help}</p>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <label className="min-w-0 text-xs font-medium">
          {copy.form4.file}
          <input type="file" accept=".json,application/json" aria-describedby="replay-form4-help" onChange={openReceipt}
            className="mt-1 block max-w-full text-xs file:me-2 file:rounded-md file:border file:bg-background file:px-2 file:py-1" />
        </label>
        {receipt && (
          <button type="button" className={control} onClick={() => {
            revision.current++;
            setReceipt(undefined);
            setError(undefined);
          }}>{copy.form4.clear}</button>
        )}
      </div>
      {error && <p role="alert" className="mt-2 text-sm text-destructive">{copy.form4.error[error]}</p>}
      {receipt && (
        <>
          {receipt.retrievedByCutoff !== null && (
            <p role="status" className="mt-2 text-xs text-muted-foreground">
              {receipt.retrievedByCutoff ? copy.form4.retrievedBy : copy.form4.retrievedAfter}
            </p>
          )}
          <dl className="mt-2 grid gap-2 text-xs sm:grid-cols-2">
            {[
              [copy.form4.accession, `Form ${receipt.form} · ${receipt.accession}`],
              [copy.form4.cik, receipt.cik],
              [copy.form4.period, receipt.period ?? copy.researchReferenceNotRecorded],
              [copy.form4.filingDate, receipt.filingDate],
              [copy.form4.accepted, receipt.acceptedAt ?? copy.researchReferenceNotRecorded],
              [copy.form4.publicAt, copy.researchReferenceNotRecorded],
              [copy.form4.retrieved, receipt.retrievedAt],
              ...(receipt.retrievedFrom ? [[copy.form4.retrievedFrom, receipt.retrievedFrom]] : []),
              ...(receipt.cutoff ? [[copy.form4.cutoff, receipt.cutoff]] : []),
              [copy.form4.sha256, receipt.sourceSha256],
            ].map(([label, value]) => (
              <div key={label} className="min-w-0">
                <dt className="text-muted-foreground">{label}</dt><dd className="break-words font-mono">{value}</dd>
              </div>
            ))}
          </dl>
          <a className="mt-2 inline-flex text-xs underline underline-offset-2" href={receipt.sourceUrl} target="_blank" rel="noreferrer">
            {copy.form4.source}
          </a>
          <Fragment key={JSON.stringify(receipt)}>
            <ReplayForm4IndexComparison reference={receipt} ticker={ticker} />
            <ReplayForm4Transactions reference={receipt} />
          </Fragment>
        </>
      )}
    </section>
  );
}

function ReplayHistory({ history, onChange }: { history: ReturnType<typeof loadReplayHistory>; onChange: () => void }) {
  const copy = useReplayCopy();
  const [removeError, setRemoveError] = useState(false);
  const [assetKey, setAssetKey] = useState("");
  const [direction, setDirection] = useState<"" | "up" | "down">("");
  const assets = groupReplayHistoryByAsset(history ?? []);
  const selected = assets.find((asset) => asset.key === assetKey);
  const entries = selected?.entries ?? history ?? [];
  const visible = direction ? entries.filter((entry) => entry.direction === direction) : entries;
  const bullish = entries.filter((entry) => entry.direction === "up").length;
  const reviewed = entries.filter((entry) => entry.outcome).length;
  const sourceLabel = { synthetic: copy.synthetic, local_snapshot: copy.local, unknown: copy.historyUnknownSource };

  function remove(id: string) {
    if (!window.confirm(copy.confirmRemoveHistory)) return;
    if (!removeReplayHistory(id)) {
      setRemoveError(true);
      return;
    }
    setRemoveError(false);
    onChange();
  }

  return (
    <details className={`${panel} p-4 sm:p-5`}>
      <summary className="cursor-pointer text-lg font-semibold">
        {copy.thesisHistory}{history && <span className="ms-2 text-sm font-normal text-muted-foreground">({history.length})</span>}
      </summary>
      <p className="mt-2 text-sm text-muted-foreground">{copy.historyScope}</p>
      {!!history?.length && (
        <div className="mt-3 space-y-2">
          <div className="grid gap-2 sm:grid-cols-2">
            <label className="min-w-0 text-xs font-medium">
              {copy.historyAsset}
              <select className="mt-1 block w-full min-w-0 rounded-md border bg-card px-2 py-2 text-sm"
                value={selected?.key ?? ""} onChange={(event) => setAssetKey(event.target.value)}>
                <option value="">{copy.historyAllAssets}</option>
                {assets.map((asset) => (
                  <option key={asset.key} value={asset.key}>{asset.caseId} · {sourceLabel[asset.sourceKind]}</option>
                ))}
              </select>
            </label>
            <label className="min-w-0 text-xs font-medium">
              {copy.thesisDirection}
              <select className="mt-1 block w-full min-w-0 rounded-md border bg-card px-2 py-2 text-sm"
                value={direction} onChange={(event) => {
                  const value = event.target.value;
                  setDirection(value === "up" || value === "down" ? value : "");
                }}>
                <option value="">{copy.historyAllDirections}</option>
                <option value="up">{copy.directionUp}</option>
                <option value="down">{copy.directionDown}</option>
              </select>
            </label>
          </div>
          <p className="text-xs text-muted-foreground">{copy.historyAssetSummary(bullish, entries.length - bullish, reviewed)}</p>
        </div>
      )}
      <ReplayResearchReference asset={selected?.sourceKind === "local_snapshot" ? selected : undefined} />
      {selected?.sourceKind === "local_snapshot" && <ReplayForm4Reference key={selected.key} ticker={selected.caseId} />}
      {!history ? <p className="mt-2 text-sm">{copy.historyUnavailable}</p>
        : history.length === 0 ? <p className="mt-2 text-sm">{copy.historyEmpty}</p>
        : visible.length === 0 ? <p className="mt-2 text-sm">{copy.historyNoMatches}</p>
        : (
          <ul className="mt-3 space-y-2">
            {visible.map((entry) => (
              <li key={entry.id} className="rounded-lg border">
                <details className="p-3">
                  <summary className="cursor-pointer break-words text-sm">
                    <span className="font-medium">{entry.caseId}</span> · {entry.cutoff} · {entry.outcome ? copy.historyComplete : copy.historyPending}
                    <time className="ms-2 text-xs text-muted-foreground" dateTime={entry.savedAt}>{new Date(entry.savedAt).toLocaleString()}</time>
                  </summary>
                  <p className="mt-3 whitespace-pre-wrap break-words text-sm">{entry.reason}</p>
                  <dl className="mt-3 grid gap-2 text-xs sm:grid-cols-2">
                    {([
                      [copy.referenceClose, `${money(entry.closeCents / 100)} USD`],
                      [copy.thesisDirection, entry.direction === "up" ? copy.directionUp : copy.directionDown],
                      [copy.observationSessions, entry.sessions],
                      [copy.invalidationPrice, `${entry.direction === "up" ? "≤" : "≥"} ${money(entry.invalidationCents / 100)}`],
                      [copy.dataSource, entry.source],
                      [copy.snapshotId, entry.snapshotId],
                      [copy.snapshotSha256, entry.snapshotSha256],
                      [copy.adjustment, entry.adjustment],
                    ] as const).map(([label, value]) => value === undefined ? null : (
                      <div key={label} className="min-w-0">
                        <dt className="text-muted-foreground">{label}</dt><dd className="break-all font-mono">{value}</dd>
                      </div>
                    ))}
                  </dl>
                  {entry.outcome && (
                    <div className="mt-3 space-y-1 border-t pt-3 text-sm">
                      <p>{entry.outcome.date} · {signed(entry.outcome.priceChangePercent, "%")} · {entry.outcome.directionMatched ? copy.directionMatched : copy.directionMissed}</p>
                      <p>{entry.outcome.invalidatedOn ? copy.invalidatedOn(entry.outcome.invalidatedOn) : copy.notInvalidated}</p>
                      <p>{copy.historyPnl} · {signed(Number(entry.outcome.pnlCents) / 100)} USD</p>
                      {entry.outcome.executionIds.length > 0 && (
                        <p className="break-all font-mono text-xs">{entry.outcome.executionIds.join(" · ")}</p>
                      )}
                    </div>
                  )}
                  <div className="mt-3 flex flex-wrap gap-2">
                    <button type="button" className={control} onClick={() => downloadEvidenceFile("decision", entry.decisionFile)}>{copy.downloadDecision}</button>
                    {entry.reviewFile && (
                      <button type="button" className={control} onClick={() => downloadEvidenceFile("review", entry.reviewFile!)}>{copy.downloadReview}</button>
                    )}
                    <button type="button" className={control} onClick={() => remove(entry.id)}>{copy.removeHistory}</button>
                  </div>
                </details>
              </li>
            ))}
          </ul>
        )}
      {removeError && <p role="alert" className="mt-2 text-sm text-destructive">{copy.historyRemoveError}</p>}
    </details>
  );
}
