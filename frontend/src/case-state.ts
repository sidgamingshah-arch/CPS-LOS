/**
 * case-state.ts — the case navigator's reads (docs/CASE-NAV-PLAN.md §5.2): ONE hook, `useCaseState`, that
 * reads the records that already exist, narrows the `any` rows to typed `CaseFacts`, and hands them to
 * the pure rules (case-rules.ts). One instance lives in App; the sidebar, the case frame and its stage
 * summary strip read it through context. It never writes.
 *
 * ONE READ. The facts come from the server case view, GET /decision/api/case/{ref} (decision CaseViewService:
 * a pure, fail-soft aggregation of exactly the reads below, each section OK / NONE / NOT_STATED), mapped
 * exactly by case-view-facts.ts — so a case page issues one case-view read (plus the case header's own reads,
 * unchanged) instead of ~24. It goes through the same `shared()` de-dup (key `case|<ref>|<deal status>|<bump>`),
 * is re-read by invalidateCaseHeader(ref) and by the throttled focus re-read, exactly as the reads it replaces.
 *
 * FALLBACK. Only when the case-view read itself fails — or answers 404 (a decision-service without the case
 * view) or something that is not a case view of this deal — does the hook fall back to the per-endpoint reads
 * below, unchanged, and the state's `source` (and the stage strip's "Derived from" line) says so and why.
 *
 * The per-endpoint reads (the fallback):
 *  - Every read goes through case-header.ts `shared()` (a 5 s de-dup) under the SAME keys the case header
 *    builds (`dec|<ref>|<deal status>|<bump>`, `sum|…`, `val|…`, `env|…`, `tasks|…`), so the frame cards,
 *    the header and this hook share one read per deal. A 404 is "none yet"; any other failure is a failed
 *    fact, named by the rules as NOT STATED — never inferred.
 *  - Gated: the post-sanction reads (CAD, release, drawdowns, perfection, CP gates, covenants, schedules,
 *    MER, collections, rating reviews) start only once the decision sanctions the deal or the stored deal
 *    status reads sanctioned (CR-01: still read and shown; origination's lifecycle verdict is read then too, when the latest
 *    decision is not a sanction, so the rules can quote a sanction of record a later round did not lift). The committee round is read only for a pending
 *    committee decision; the scoring approval only for a rating pending approval whose queue item states
 *    no authority. Gating is on SANCTION, never on release, so monitoring items of a sanctioned but
 *    unreleased deal are never hidden.
 *  - React-module helpers (releasePosture / releaseMeaning, SIMULATED_SOURCE, addedAfterSanction /
 *    changedAfterSanction, sanctionOf) are applied HERE, so case-rules.ts stays dependency-free.
 *  - Re-reads: invalidateCaseHeader(ref) (every useAction write) re-reads everything; on window focus the
 *    hook invalidates when its last read is at least 15 s old.
 *
 * Inactive (no deal, or module navigation) it reads NOTHING: module-mode traffic is unchanged.
 */
import { useEffect, useMemo, useRef } from "react";
import {
  cad as cadApi, caseView, collections, commentary, cps, decision, disbursement, mer, optimiser, origination, perfection,
  ratingReview, risk, structure as structureApi, tasks as tasksApi, tracking, workflow, limits, type CaseView,
} from "./api";
import {
  caseViewProblem, caseViewRead, factsFromCaseView, fanOutSource, loadingFacts, narrowLifecycle, type CaseStateSource, type CaseTracker,
} from "./case-view-facts";
import { caseKey, invalidateCaseHeader, maybe, shared, useBump, useInboxEpoch, useRead, type CaseRead } from "./case-header";
import {
  deriveCase, isPostSanction, isRouted, lifecycleNeeded, nextSteps,
  type AnalysisFact, type CadFact, type CaseFacts, type CaseSource, type CaseState, type CommentaryFact, type CounterpartyFact,
  type CovenantsFact, type CpGatesFact, type DealFact, type DecisionFact, type DrawdownFact, type EnvelopeFact, type Fact, type LifecycleFact,
  type MerFact, type NbaStep, type PerfectionFact, type PricingExceptionFact, type ProposalsFact, type RatingReviewFact,
  type ReleaseFact, type RoundFact, type ScheduleFact, type ScoringApprovalFact, type StructureFact, type SummaryFact,
  type TaskFact, type ValidityFact, type CollectionsFact, type Viewer,
} from "./case-rules";
import { useCounterparties, useDeals } from "./ui";
import { releaseMeaning, releasePosture } from "./pages/LimitReleaseStatus";
import { SIMULATED_SOURCE } from "./pages/spread-confirm";
import { addedAfterSanction, changedAfterSanction } from "./pages/covenant-sanction";
import { sanctionOf } from "./pages/rating-grades";

export type CaseStateResult = {
  ref: string;
  facts: CaseFacts;
  state: CaseState;
  steps: NbaStep[];
  /** Some read this case needs is still in flight. */
  loading: boolean;
  failed: CaseSource[];
  /** The deal row (deal cache / origination.get), raw — the frame's title and line 2 read it. */
  deal: any | null;
  /** The raw decision row (the Review hub and the conditional tabs read it). */
  decisionRow: any | null;
  /**
   * Raw rows the gate-consequence sentences quote (they take the API shapes, not the narrowed facts). From the
   * case view they are built from its quoted facts only (a subset of each read: a field it does not quote is
   * absent, never filled in); `view` is the whole case view when it was the source.
   */
  raw: { summary: any | null; release: any | null; round: any | null; structure: any | null; view?: CaseView | null;
    /** The workflow tracker (LIFECYCLE-PLAN §6): the case view's `tracker` section, or NOT_STATED without the view. */
    tracker?: CaseTracker };
  /** Where the facts came from: ONE case-view read, or the per-endpoint reads (the fallback) and why. */
  source: CaseStateSource;
  /** Re-read every fact (invalidateCaseHeader(ref)). */
  reload: () => void;
};

/**
 * The props every stage summary (pages/hub-<stage>.tsx, rendered by the case frame's stage summary strip,
 * pages/hub-strip.tsx) takes (plan §6.3). When `inScope` is false the viewer's workspace scope excludes every
 * screen of the stage: the summary renders ONE Notice and nothing else (status-only stages, §4).
 */
export type StageSummaryProps = {
  reference: string; deal: any; cs: CaseStateResult; viewer: Viewer; inScope: boolean;
  /** The Case readiness ticks (the strip's), which the summary's layout places beside the stage's status. */
  readiness?: import("react").ReactNode;
};

const MAX_CP_GATES = 6;
const FOCUS_REREAD_MS = 15000;
const up = (v: unknown) => String(v ?? "").trim().toUpperCase();
const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);
const str = (v: unknown): string | null => (typeof v === "string" && v.trim() ? v : null);
const bool = (v: unknown): boolean | null => (typeof v === "boolean" ? v : null);
const arr = (v: unknown): any[] => (Array.isArray(v) ? v : []);

/** A read → a fact. `on` false = gated off (skipped, with the reason). */
function fact<R, T>(r: CaseRead<R | null>, on: boolean, skipped: Fact<T>, narrow: (raw: R) => T): Fact<T> {
  if (!on) return skipped;
  if (r.loading) return { s: "loading" };
  if (r.error) return { s: "failed", error: r.error };
  if (r.data == null) return { s: "none" };
  try { return { s: "ok", v: narrow(r.data) }; } catch (e: any) { return { s: "failed", error: `unreadable response (${String(e?.message ?? e)})` }; }
}

/* ------------------------------------------------------------------ narrowing (field names verified against the live reads) */

const narrowDecision = (d: any): DecisionFact => ({
  id: num(d.id), status: str(d.status), outcome: str(d.outcome), requiredAuthority: str(d.requiredAuthority),
  committeeMode: bool(d.committeeMode), quorumRequired: num(d.quorumRequired), requireCoiAttestation: bool(d.requireCoiAttestation),
  routedBy: str(d.routedBy), decidedBy: str(d.decidedBy), deciderRole: str(d.deciderRole), decidedAt: str(d.decidedAt), createdAt: str(d.createdAt),
  finalGrade: str(d.finalGrade), decisionMode: str(d.decisionMode), committeeLabel: str(d.committeeLabel), ruleApplied: str(d.ruleApplied),
  doaPackCode: str(d.doaPackCode), doaPackVersion: num(d.doaPackVersion), approvalGateStageKey: str(d.approvalGateStageKey),
  deviations: Array.isArray(d.deviations) ? d.deviations.length : null, conditions: Array.isArray(d.conditions) ? d.conditions.length : null,
  hasRoutingBasis: !!d.routingBasis, facilityCount: num(d.routingBasis?.facilityCount),
});
const narrowSummary = (s: any): SummaryFact => {
  const r = s?.rating;
  return {
    rating: r ? {
      id: num(r.id), finalGrade: str(r.finalGrade), modelGrade: str(r.modelGrade), confirmed: r.confirmed === true,
      approvalStatus: str(r.approvalStatus), requiredAuthority: str(r.requiredAuthority), overridden: r.overridden === true,
    } : null,
    capital: s?.capital ? { rwa: num(s.capital.rwa), capitalRequired: num(s.capital.capitalRequired) } : null,
    pricing: s?.pricing ? { raroc: num(s.pricing.raroc), hurdleRaroc: num(s.pricing.hurdleRaroc), belowHurdle: bool(s.pricing.belowHurdle) } : null,
  };
};
const narrowValidity = (v: any): ValidityFact => ({ confirmed: v?.confirmed === true, configured: v?.configured === true, dueDate: str(v?.dueDate), expired: v?.expired === true });
const narrowTasks = (rows: any): TaskFact[] => arr(rows).map((t) => ({
  taskRef: String(t.taskRef ?? t.id ?? ""), taskType: str(t.taskType), status: str(t.status), assignee: str(t.assignee), createdBy: str(t.createdBy),
  subjectType: str(t.subjectType), queueKey: str(t.queueKey), payload: t.payload && typeof t.payload === "object" ? t.payload : null,
  reworkCycle: num(t.reworkCycle), dueAt: str(t.dueAt), slaBreached: bool(t.slaBreached),
}));
const narrowEnvelope = (e: any): EnvelopeFact => {
  const f = arr(e?.facilities);
  return { mainLine: f.length, facilityRefs: f.map((x) => str(x?.reference)).filter((x): x is string => !!x),
    totalProposedBasis: str(e?.totalProposedBasis), totalProposedReason: str(e?.totalProposedReason), currency: str(e?.currency) };
};
const narrowStructure = (s: any): StructureFact => ({ structureType: str(s?.structure?.structureType ?? s?.structureType) });
const narrowAnalysis = (a: any): AnalysisFact => {
  const periods = arr(a?.periods);
  let simulated = 0;
  for (const p of periods) for (const c of arr(p?.lines)) if (c?.sourceDocument === SIMULATED_SOURCE) simulated++;
  return { periods: periods.length, simulatedCells: simulated, spreadConfirmed: a?.spreadConfirmed === true };
};
const narrowProposals = (rows: any): ProposalsFact => {
  const v = arr(rows).map((x) => num(x?.version)).filter((x): x is number => x != null);
  return { count: arr(rows).length, latestVersion: v.length ? Math.max(...v) : null };
};
const narrowCommentary = (rows: any): CommentaryFact => {
  const byStatus: Record<string, number> = {};
  for (const x of arr(rows)) { const k = up(x?.status) || "NOT_STATED"; byStatus[k] = (byStatus[k] ?? 0) + 1; }
  return { total: arr(rows).length, byStatus };
};
const narrowPex = (rows: any): PricingExceptionFact[] => arr(rows).filter((x) => num(x?.id) != null).map((x) => ({
  id: x.id, status: up(x.status), requiredAuthority: str(x.requiredAuthority), proposedBy: str(x.proposedBy), approverL1: str(x.approverL1),
}));
const narrowRound = (g: any): RoundFact => ({ approvals: num(g?.approvals) ?? 0, quorum: num(g?.quorum) ?? 0, satisfied: bool(g?.satisfied) });
const narrowScoring = (s: any): ScoringApprovalFact => ({ requiredAuthority: str(s?.requiredAuthority) });
const narrowRelease = (rs: any): ReleaseFact => ({
  posture: releasePosture(rs), totalNodes: num(rs?.totalNodes) ?? 0, active: num(rs?.byStatus?.ACTIVE) ?? 0,
  awaitingRelease: num(rs?.awaitingRelease) ?? 0, releasedBy: arr(rs?.releasedBy).map(String), meaning: releaseMeaning(rs),
});
const narrowDrawdowns = (rows: any): DrawdownFact[] => arr(rows).filter((x) => num(x?.id) != null).map((x) => ({
  id: x.id, drawdownNo: num(x.drawdownNo), status: up(x.status), facilityRef: str(x.facilityRef), amount: num(x.amount), currency: str(x.currency),
  requestedBy: str(x.requestedBy), authorizedBy: str(x.authorizedBy), milestoneSequence: num(x.milestoneSequence),
}));
const narrowPerfection = (rows: any): PerfectionFact => {
  const byStatus: Record<string, number> = {};
  for (const x of arr(rows)) { const k = up(x?.status) || "NOT_STATED"; byStatus[k] = (byStatus[k] ?? 0) + 1; }
  return { total: arr(rows).length, byStatus };
};
const narrowSchedules = (rows: any): ScheduleFact[] => arr(rows).filter((x) => num(x?.id) != null).map((x) => ({ id: x.id, status: up(x.status), dueDate: str(x.currentDueDate ?? x.dueDate) }));
const narrowMer = (rows: any): MerFact[] => arr(rows).filter((x) => num(x?.id) != null).map((x) => ({ id: x.id, status: up(x.status), owner: str(x.owner), itemType: str(x.itemType), dueDate: str(x.dueDate) }));
const narrowCollections = (rows: any): CollectionsFact[] => arr(rows).filter((x) => num(x?.id) != null).map((x) => ({ id: x.id, status: up(x.status), assignedTo: str(x.assignedTo) }));
const narrowReviews = (rows: any): RatingReviewFact[] => arr(rows).filter((x) => num(x?.id) != null).map((x) => ({ id: x.id, status: up(x.status), dueDate: str(x.dueDate) }));

/** The deal's latest CAD case in the book-wide inbox (there is no CAD-by-application read yet, §13). */
function latestCadCase(rows: any, ref: string): any | null {
  const mine = arr(rows).filter((c) => String(c?.applicationRef ?? c?.applicationReference ?? "") === ref);
  mine.sort((a, b) => (num(b.id) ?? 0) - (num(a.id) ?? 0));
  return mine[0] ?? null;
}

/* ------------------------------------------------------------------ the hook */

/** The injected React-module helpers the pure case-view mapping needs. */
const VIEW_DEPS = { releasePosture: (rs: any) => releasePosture(rs), releaseMeaning: (rs: any) => releaseMeaning(rs) };

/** The case view read; its failure message names the HTTP status ("HTTP 404 — …"), which the fallback reason quotes. */
const readCaseView = (ref: string) => caseView(ref).catch((e: any) => {
  throw new Error(`HTTP ${e?.status ?? "error"} — ${String(e?.message ?? e ?? "read failed")}`);
});

/**
 * The case state of `ref`. Returns null while inactive (no reads at all). `active` is App's
 * `ref && navMode === "case"`.
 *
 * ONE case-view read; the per-endpoint reads run only when that read fails (see the header comment).
 */
export function useCaseState(ref: string | undefined, o: { active: boolean }): CaseStateResult | null {
  const on = !!ref && o.active;
  const bump = useBump(on ? ref : undefined);
  // The deal cache (session-wide, shared with the frame's own deal reads): its row and its status are the
  // read key's version, exactly as the per-endpoint keys use it, so a status change re-reads.
  const { deals, loading: dealsLoading } = useDeals({ passive: !on });
  const cached = on ? deals.find((d) => d?.reference === ref) ?? null : null;
  const listSettled = on && (!!cached || !dealsLoading);
  const version: string | undefined = cached?.status ?? undefined;
  const viewKey = listSettled ? caseKey("case", ref!, version, bump) : null;
  const viewR = useRead<CaseView>(viewKey, listSettled ? `case|${ref}` : null, () => readCaseView(ref!));
  const problem = viewR.loading ? null : viewR.error ?? (viewR.data ? caseViewProblem(viewR.data, ref!) : null);
  // A 200 that is not a case view of this deal is a failure of the read, stated as such.
  const fallbackError = !problem ? null : viewR.error ? problem : `HTTP 200 — ${problem}`;
  const fallback = on && listSettled && !!fallbackError;
  const fan = useFanOut(ref, fallback, fallbackError);

  // ---- the throttled focus re-read (graft): the header and this hook re-read together through shared keys
  const lastRead = useRef(Date.now());
  useEffect(() => { lastRead.current = Date.now(); }, [bump, ref]);
  useEffect(() => {
    if (!on) return;
    const onFocus = () => {
      if (document.visibilityState === "hidden" || Date.now() - lastRead.current < FOCUS_REREAD_MS) return;
      lastRead.current = Date.now();
      invalidateCaseHeader(ref!);
    };
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onFocus);
    return () => { window.removeEventListener("focus", onFocus); document.removeEventListener("visibilitychange", onFocus); };
  }, [on, ref]);

  return useMemo<CaseStateResult | null>(() => {
    if (!on) return null;
    if (fallback) return fan;
    const reload = () => invalidateCaseHeader(ref!);
    const view = viewR.data && !problem ? viewR.data : null;
    if (!view) {
      // The case view is in flight: every fact reads "Reading the case" (never a guessed state).
      const facts = loadingFacts(ref!);
      const state = deriveCase(facts);
      return {
        ref: ref!, facts, state, steps: nextSteps(facts, state), loading: true, failed: [], deal: cached, decisionRow: null, reload,
        raw: { summary: null, release: null, round: null, structure: null, view: null,
          tracker: { state: "NOT_STATED", source: null, reason: "the case view is still being read" } },
        source: { via: "CASE_VIEW", read: caseViewRead(ref!), asOf: null, notStatedSections: [], text: facts.via!.text },
      };
    }
    const m = factsFromCaseView(ref!, view, VIEW_DEPS);
    const state = deriveCase(m.facts);
    return {
      ref: ref!, facts: m.facts, state, steps: nextSteps(m.facts, state), loading: false, failed: state.failed.map((x) => x.source),
      // The deal cache's full row when it holds the deal; else the application as the case view quotes it.
      deal: cached ?? m.deal, decisionRow: m.decisionRow && isRouted(m.decisionRow) ? m.decisionRow : null, reload,
      raw: { ...m.raw, view }, source: m.source,
    };
    // useRead returns a fresh wrapper each render; its data / error / loading are the stable parts.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [on, ref, fallback, fan, cached, problem, viewR.data, viewR.error, viewR.loading]);
}

/**
 * The per-endpoint reads — the FALLBACK, active only when the case-view read failed (`fallbackError` says how).
 * Inactive it reads nothing. Unchanged from the reads the case view replaced, except that its state's source
 * names the fallback and why.
 */
function useFanOut(ref: string | undefined, active: boolean, fallbackError: string | null): CaseStateResult | null {
  const on = !!ref && active;
  const bump = useBump(on ? ref : undefined);
  const epoch = useInboxEpoch();
  const { deals, loading: dealsLoading, error: dealsError } = useDeals({ passive: !on });
  const { counterparties, loading: cpsLoading, error: cpsError } = useCounterparties({ passive: !on });

  // ---- 1 deal: the shared deal cache, else one fetch of the row
  const cached = on ? deals.find((d) => d?.reference === ref) ?? null : null;
  const needSingle = on && !cached && !dealsLoading;
  const single = useRead<any>(needSingle ? `deal|${ref}|${bump}` : null, needSingle ? `deal|${ref}` : null, () => maybe(origination.get(ref!)));
  const dealRow = cached ?? (needSingle && single.data && single.data.reference === ref ? single.data : null);
  const dealFact: Fact<DealFact> = !on ? { s: "loading" }
    : dealRow ? { s: "ok", v: { reference: dealRow.reference, status: str(dealRow.status), counterpartyRef: str(dealRow.counterpartyRef), counterpartyName: str(dealRow.counterpartyName) } }
    : dealsLoading || single.loading ? { s: "loading" }
    : single.error ? { s: "failed", error: single.error }
    : needSingle && !single.data ? { s: "none" } : dealsError ? { s: "failed", error: dealsError } : { s: "loading" };
  const settled = on && (dealFact.s === "ok" || dealFact.s === "none" || dealFact.s === "failed");
  const version: string | undefined = dealRow?.status ?? undefined;
  const k = (kind: string) => (settled ? caseKey(kind, ref!, version, bump) : null);
  const sub = (kind: string) => (settled ? `${kind}|${ref}` : null);

  // ---- 2–13: always (pre-sanction)
  const decR = useRead<any>(k("dec"), sub("dec"), () => maybe(decision.latest(ref!)));
  const sumR = useRead<any>(k("sum"), sub("sum"), () => maybe(risk.summary(ref!)));
  const valR = useRead<any>(k("val"), sub("val"), () => ratingReview.validity({ reference: ref! }));
  const tasksR = useRead<any>(k("tasks"), sub("tasks"), () => tasksApi.subject(ref!));
  const structR = useRead<any>(k("struct"), sub("struct"), () => maybe(structureApi.get(ref!)));
  const docsR = useRead<any>(k("docs"), sub("docs"), () => maybe(origination.docs(ref!)));
  const anaR = useRead<any>(k("ana"), sub("ana"), () => maybe(origination.analysis(ref!)));
  const propR = useRead<any>(k("prop"), sub("prop"), () => maybe(decision.proposalVersions(ref!)));
  const commR = useRead<any>(k("comm"), sub("comm"), () => maybe(commentary.list(ref!)));
  const pexR = useRead<any>(k("pex"), sub("pex"), () => maybe(optimiser.listExceptions(ref!)));

  const decSettled = settled && !decR.loading;
  const decRow = decSettled && !decR.error ? decR.data : null;
  const post = decSettled && !decR.error && isPostSanction(decRow, version);
  // ---- origination's lifecycle verdict: only where it can change the case — the stored status reads sanctioned while
  // the latest decision is not a sanction (CR-01's question). A sanction of record it states is quoted by the rules.
  const needLife = decSettled && !decR.error && lifecycleNeeded(decRow, version);
  const lifeR = useRead<any>(needLife ? k("life") : null, needLife ? sub("life") : null, () => maybe(origination.lifecycle(ref!)));
  // ---- 6 envelope: unrouted / legacy (shared with the header's needEnv) and post-sanction (CP-gate facility refs)
  const needEnv = decSettled && !decR.error && (!decRow?.routingBasis || post);
  const envR = useRead<any>(needEnv ? k("env") : null, needEnv ? sub("env") : null, () => maybe(origination.envelope(ref!)));
  // ---- 14 round: only a pending committee decision
  const needRound = !!decRow && up(decRow.status) === "PENDING_APPROVAL" && decRow.committeeMode === true;
  const gateKey = decRow?.approvalGateStageKey ?? "APPROVAL";
  const roundR = useRead<any>(needRound ? k(`gate:${gateKey}`) : null, needRound ? sub("gate") : null, () => workflow.gate(ref!, gateKey));
  // ---- 15 scoring approval: a rating pending approval whose queue item states no authority
  const openTasks = arr(tasksR.data).filter((t) => ["OPEN", "ASSIGNED"].includes(up(t?.status)));
  const ratingItemStates = openTasks.some((t) => up(t?.taskType) === "RATING_APPROVAL" && typeof t?.payload?.requiredAuthority === "string");
  const needScoring = !sumR.loading && !tasksR.loading && up(sumR.data?.rating?.approvalStatus) === "PENDING_APPROVAL" && !ratingItemStates;
  const scoringR = useRead<any>(needScoring ? k("sap") : null, needScoring ? sub("sap") : null, () => maybe(risk.scoringApproval(ref!)));

  // ---- 16–26: post-sanction
  const pk = (kind: string) => (post ? k(kind) : null);
  const ps = (kind: string) => (post ? sub(kind) : null);
  const inboxR = useRead<any>(post ? `cad-inbox|${epoch}` : null, post ? "cad-inbox" : null, () => cadApi.inbox());
  const cadRow = post && !inboxR.loading && !inboxR.error ? latestCadCase(inboxR.data, ref!) : null;
  const cadId = num(cadRow?.id);
  const cadvR = useRead<any>(post && cadId != null ? k(`cadv:${cadId}`) : null, post && cadId != null ? sub(`cadv:${cadId}`) : null, () => cadApi.view(cadId!));
  const relR = useRead<any>(pk("rel"), ps("rel"), () => maybe(limits.releaseStatus(ref!)));
  const ddR = useRead<any>(pk("dd"), ps("dd"), () => maybe(disbursement.history(ref!)));
  const perfR = useRead<any>(pk("perf"), ps("perf"), () => maybe(perfection.list(ref!)));
  const facRefs = post && !envR.loading && !envR.error ? narrowEnvelope(envR.data ?? {}).facilityRefs : [];
  const gateRefs = facRefs.slice(0, MAX_CP_GATES);
  const cpgKey = post && !envR.loading && !envR.error ? (gateRefs.length ? k(`cpg:${gateRefs.join(",")}`) : k("cpg:none")) : null;
  const cpgR = useRead<CpGatesFact>(cpgKey, ps("cpg"), async () => {
    const res = await Promise.allSettled(gateRefs.map((fr) => shared(caseKey(`cpg|${fr}`, ref!, version, bump), () => cps.gate(ref!, fr))));
    const out: CpGatesFact = { gates: [], notRead: Math.max(0, facRefs.length - gateRefs.length), failed: [] };
    res.forEach((r, i) => {
      if (r.status === "fulfilled") {
        const g: any = r.value;
        out.gates.push({ facilityRef: str(g?.facilityRef) ?? gateRefs[i], canDrawdown: bool(g?.canDrawdown), mandatoryOpen: num(g?.mandatoryOpen),
          mandatoryTotal: num(g?.mandatoryTotal), blockers: arr(g?.blockers).slice(0, 3).map((b) => ({ code: String(b?.code ?? ""), title: String(b?.title ?? "") })) });
      } else out.failed.push({ facilityRef: gateRefs[i], error: String((r.reason as any)?.message ?? r.reason) });
    });
    if (out.failed.length && !out.gates.length) throw new Error(out.failed.map((x) => `${x.facilityRef}: ${x.error}`).join("; "));
    return out;
  });
  const covR = useRead<any>(pk("cov"), ps("cov"), () => maybe(decision.covenants(ref!)));
  const schedR = useRead<any>(pk("sched"), ps("sched"), () => maybe(tracking.list(ref!)));
  const merR = useRead<any>(pk("mer"), ps("mer"), () => maybe(mer.forApp(ref!)));
  const collR = useRead<any>(pk("coll"), ps("coll"), () => maybe(collections.list(ref!)));
  const rrevR = useRead<any>(pk("rrev"), ps("rrev"), () => maybe(ratingReview.list({ reference: ref! })));
  // (The throttled focus re-read lives in useCaseState: one listener for either path.)

  const cpRef = dealRow?.counterpartyRef ? String(dealRow.counterpartyRef) : null;
  const cpRow = cpRef ? counterparties.find((c) => c?.reference === cpRef) ?? null : null;

  return useMemo<CaseStateResult | null>(() => {
    if (!on) return null;
    const PRE: Fact<never> = { s: "skipped", why: "PRE_SANCTION" };
    const decision: Fact<DecisionFact> = !settled ? { s: "loading" } : fact(decR, true, PRE, narrowDecision);
    const cadFact: Fact<CadFact> = !post ? PRE
      : inboxR.loading ? { s: "loading" }
      : inboxR.error ? { s: "failed", error: inboxR.error }
      : !cadRow ? { s: "none" }
      : cadvR.loading ? { s: "loading" }
      : (() => {
        const items = arr(cadvR.data?.items);
        const mand = items.filter((i) => i?.mandatory === true);
        return { s: "ok", v: {
          id: cadRow.id, status: up(cadvR.data?.cadCase?.status ?? cadRow.status), createdBy: str(cadvR.data?.cadCase?.createdBy ?? cadRow.createdBy),
          mandatoryTotal: cadvR.error ? null : mand.length,
          mandatoryResolved: cadvR.error ? null : mand.filter((i) => ["COMPLIED", "WAIVED"].includes(up(i?.status))).length,
          pendingDeviations: cadvR.error ? null : arr(cadvR.data?.deviations).filter((x) => ["PENDING_L1", "PENDING_L2"].includes(up(x?.status))).map((x) => ({ id: x.id, status: up(x.status) })),
          viewError: cadvR.error,
          // CadService.requireNotAMaker (:549-561): whoever COMPLIED an item (updatedBy) or RAISED an APPROVED waiver.
          makers: cadvR.error ? null : [
            ...items.filter((i) => up(i?.status) === "COMPLIED" && str(i?.updatedBy))
              .map((i) => ({ actor: str(i.updatedBy)!, act: "COMPLIED" as const, item: str(i.description) ?? str(i.code) ?? `#${i.id}` })),
            ...arr(cadvR.data?.deviations).filter((x) => up(x?.status) === "APPROVED" && str(x?.raisedBy))
              .map((x) => ({ actor: str(x.raisedBy)!, act: "RAISED_APPROVED_WAIVER" as const, item: `#${x.checklistItemId ?? "—"}` })),
          ],
        } } as Fact<CadFact>;
      })();
    const sanction = sanctionOf(null, decR.data);
    const covenants: Fact<CovenantsFact> = fact(covR, post, PRE, (rows: any) => ({
      count: arr(rows).length,
      addedAfterSanction: arr(rows).filter((c) => !!addedAfterSanction(c, sanction)).length,
      changedAfterSanction: arr(rows).filter((c) => !!changedAfterSanction(c, sanction)).length,
    }));
    const counterparty: Fact<CounterpartyFact> = !cpRef ? { s: "none" }
      : cpRow ? { s: "ok", v: { reference: cpRef, kycStatus: str(cpRow.kycStatus), groupId: cpRow.groupId ?? null, verifiedAt: str(cpRow.verifiedAt) } }
      : cpsLoading ? { s: "loading" } : cpsError ? { s: "failed", error: cpsError } : { s: "none" };
    const facts: CaseFacts = {
      ref: ref!,
      deal: dealFact,
      decision,
      summary: !settled ? { s: "loading" } : fact(sumR, true, PRE, narrowSummary),
      validity: !settled ? { s: "loading" } : fact(valR, true, PRE, narrowValidity),
      tasks: !settled ? { s: "loading" } : fact(tasksR, true, PRE, narrowTasks),
      envelope: !decSettled ? { s: "loading" } : fact(envR, needEnv, PRE, narrowEnvelope),
      structure: !settled ? { s: "loading" } : fact(structR, true, PRE, narrowStructure),
      counterparty,
      documents: !settled ? { s: "loading" } : fact(docsR, true, PRE, (rows: any) => ({ count: arr(rows).length })),
      analysis: !settled ? { s: "loading" } : fact(anaR, true, PRE, narrowAnalysis),
      proposals: !settled ? { s: "loading" } : fact(propR, true, PRE, narrowProposals),
      commentary: !settled ? { s: "loading" } : fact(commR, true, PRE, narrowCommentary),
      pricingExceptions: !settled ? { s: "loading" } : fact(pexR, true, PRE, narrowPex),
      round: fact(roundR, needRound, { s: "skipped", why: "NOT_COMMITTEE" }, narrowRound),
      scoringApproval: fact(scoringR, needScoring, { s: "skipped", why: "NOT_PENDING" }, narrowScoring),
      cad: cadFact,
      release: fact(relR, post, PRE, narrowRelease),
      drawdowns: fact(ddR, post, PRE, narrowDrawdowns),
      perfection: fact(perfR, post, PRE, narrowPerfection),
      // The facility refs come from the envelope: a failed envelope read leaves the CP gate NOT STATED, never "no facility".
      cpGates: post && envR.error ? { s: "failed", error: `the deal envelope could not be read (${envR.error})` }
        : post && (envR.loading || !cpgKey) ? { s: "loading" } : fact(cpgR, post, PRE, (x: CpGatesFact) => x),
      covenants,
      schedules: fact(schedR, post, PRE, narrowSchedules),
      mer: fact(merR, post, PRE, narrowMer),
      collections: fact(collR, post, PRE, narrowCollections),
      ratingReviews: fact(rrevR, post, PRE, narrowReviews),
      lifecycle: fact<any, LifecycleFact>(lifeR, needLife, { s: "skipped", why: "NOT_CONTESTED" }, narrowLifecycle),
    };
    const source = fanOutSource(ref!, fallbackError ?? "read failed");
    facts.via = { kind: "FAN_OUT", text: source.text };
    const state = deriveCase(facts);
    const steps = nextSteps(facts, state);
    const loadingAny = Object.values(facts).some((x) => typeof x === "object" && (x as Fact<unknown>).s === "loading");
    return {
      ref: ref!, facts, state, steps, loading: loadingAny, failed: state.failed.map((x) => x.source),
      deal: dealRow, decisionRow: decRow && isRouted(decRow) ? decRow : null, reload: () => invalidateCaseHeader(ref!),
      raw: { summary: sumR.data ?? null, release: relR.data ?? null, round: roundR.data ?? null, structure: structR.data ?? null, view: null,
        // The per-endpoint path reads no workflow view: the tracker is not stated (the owner falls back to the queue item).
        tracker: { state: "NOT_STATED", source: null, reason: "the case view could not be read, so the workflow tracker is not quoted" } },
      source,
    };
    // useRead returns a fresh wrapper each render; its data / error / loading are the stable parts.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [on, ref, fallbackError, settled, post, needEnv, needRound, needScoring, needLife, dealFact.s, dealRow, single.error, cpRow, cpsLoading, cpsError, cadRow,
      ...[decR, sumR, valR, tasksR, structR, docsR, anaR, propR, commR, pexR, envR, roundR, scoringR, inboxR, cadvR, relR, ddR, perfR, cpgR, covR, schedR, merR, collR, rrevR, lifeR]
        .flatMap((r) => [r.data, r.error, r.loading])]);
}
