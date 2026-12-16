/**
 * case-view-facts.ts — the server case view (GET /decision/api/case/{ref}; decision CaseViewService /
 * CaseViewDtos) mapped into the case navigator's `CaseFacts` (docs/CASE-NAV-PLAN.md §5.2, §13), so ONE read
 * replaces the per-endpoint fan-out.
 *
 * The mapping is exact, never inventive:
 *  - a section the server states NOT_STATED is the fact's `failed` form, carrying the server's own reason;
 *  - a section it states NONE is `none` (absent), with the server's reason;
 *  - an OK section's `notStated` entries ("field: why") ride on the ok fact, and a field the case view does
 *    not carry at all (on an older decision-service without them: the decision's conditions / deviations / COI
 *    flag, the capital section, the CP-gate blocker codes, the latest drawdown's authoriser and PF milestone) is
 *    null with a "field: why" of its own — never 0 / false / a guessed value;
 *  - what the view now carries is mapped exactly as the per-endpoint path (case-state.ts) maps its read: the
 *    capital section as the risk summary's capital row, the decision's conditions / deviations / COI flag as
 *    the decision row's, every CP gate's blockers as the gate read's, the latest drawdown's authoriser as the
 *    drawdown row's (scripts/case-view-equivalence.mjs pins the two paths field for field);
 *  - where the case view COUNTS rows by status instead of listing them (covenant schedules, collections cases,
 *    rating reviews, drawdowns beyond the latest, pending CAD deviations), the counts go into the facts' tally
 *    additions and no row or id is made up.
 *  - the case state's gating (§5.2) is kept: a fact the per-endpoint path would not have read (post-sanction
 *    facts before sanction, the envelope of a routed deal) is `skipped` with the same reason, so both paths hand
 *    the rules the same facts.
 *
 * Pure and node-loadable (the selftest imports it): `import type` for the API shapes; the one runtime import is
 * the dependency-free case-rules.ts (with its extension, so node resolves it); the release-posture helpers live
 * in a React module and are INJECTED.
 */
import type { CaseView, CaseViewSection, CaseViewSectionName } from "./api";
import {
  isPostSanction, lifecycleNeeded,
  type AnalysisFact, type CadFact, type CaseFacts, type CaseReadPath, type CollectionsFact, type CommentaryFact,
  type CounterpartyFact, type CountedSource, type CovenantsFact, type CpGatesFact, type DealFact, type DecisionFact,
  type DocumentsFact, type DrawdownFact, type EnvelopeFact, type Fact, type LifecycleFact, type LockFact, type MerFact, type PerfectionFact,
  type PricingExceptionFact, type ProposalsFact, type RatingFact, type RatingReviewFact, type ReleaseFact,
  type ReleasePostureFact, type RoundFact, type ScheduleFact, type ScoringApprovalFact, type StructureFact,
  type SummaryFact, type TallyFact, type TaskFact, type ValidityFact,
} from "./case-rules.ts";

/** The release-posture helpers of pages/LimitReleaseStatus.tsx (a React module), injected. */
export type CaseViewDeps = {
  releasePosture(rs: any): ReleasePostureFact;
  releaseMeaning(rs: any): string;
};

/** Where the case state's facts came from (CaseStateResult.source). */
export type CaseStateSource =
  | { via: "CASE_VIEW"; read: string; asOf: string | null; notStatedSections: string[]; text: string }
  | { via: "FAN_OUT"; read: string; reason: string; text: string };

export type CaseViewMapped = {
  facts: CaseFacts;
  /** The deal row as the case view quotes it (a subset of the application) — the frame prefers the deal cache's row. */
  deal: any | null;
  /** The latest decision as the case view quotes it (a subset of GET /decision/api/decisions/{ref}). */
  decisionRow: any | null;
  /**
   * Rows shaped like the API reads the gate-consequence sentences take, built from the quoted facts only; and the
   * workflow tracker as the view's `tracker` section quotes it (LIFECYCLE-PLAN §6.1).
   */
  raw: { summary: any | null; release: any | null; round: any | null; structure: any | null; tracker: CaseTracker };
  source: CaseStateSource;
};

/**
 * A section name of the case view: the API type's, plus `capital` (decision CaseViewService appends it last;
 * an older decision-service does not answer it, and the mapping then states the capital row as not carried).
 */
export type CaseViewSectionKey = CaseViewSectionName | "capital";

/** Every section the case view declares (CaseViewDtos.CaseView). */
export const CASE_VIEW_SECTIONS: readonly CaseViewSectionKey[] = [
  "deal", "proposal", "spread", "rating", "pricing", "decision", "cad", "limits", "disbursement", "covenants", "mer",
  "workItems", "documents", "analysis", "proposals", "commentary", "pricingExceptions", "schedules", "collections",
  "ratingReviews", "structure", "validity", "scoringApproval", "perfection", "cpGates", "round", "counterparty", "capital",
  "lifecycle", "tracker",
];

/** The case view's own path for a deal (what the source and the fallback reason name). */
export const caseViewRead = (ref: string) => `GET /decision/api/case/${ref}`;

/* ------------------------------------------------------------------ the read path */

/**
 * Why a case-view answer cannot be used (then the case state falls back to the per-endpoint reads), or null.
 * A 200 that is not a case view of THIS deal is not used: it is never mapped into facts.
 */
export function caseViewProblem(view: unknown, ref: string): string | null {
  if (!view || typeof view !== "object" || Array.isArray(view)) return "it answered something that is not a case view";
  const v = view as Record<string, unknown>;
  if (typeof v.applicationRef !== "string") return "it answered no applicationRef, so it is not a case view";
  if (v.applicationRef !== ref) return `it answered for ${v.applicationRef}, not ${ref}`;
  const d = v.deal as Record<string, unknown> | undefined;
  if (!d || typeof d !== "object" || typeof d.state !== "string") return "it answered no deal section, so it is not a case view";
  return null;
}

/**
 * The fallback's reason, as the state's source states it: the case view read's own failure (a 404 is a
 * decision-service without the case view), and that each source is then read on its own.
 */
export function caseViewFallbackReason(ref: string, error: string): string {
  const e = String(error ?? "").trim() || "read failed";
  const notFound = /^HTTP 404\b/.test(e);
  return `the case view read (${caseViewRead(ref)}) ${notFound ? `answered ${e} — a decision-service without the case view` : `failed — ${e}`}; `
    + "the case state reads each source on its own instead (the per-endpoint reads)";
}

/** The source of a fan-out (fallback) state. */
export function fanOutSource(ref: string, error: string): CaseStateSource {
  const reason = caseViewFallbackReason(ref, error);
  return { via: "FAN_OUT", read: caseViewRead(ref), reason, text: `per-endpoint reads (fallback): ${reason}` };
}

/* ------------------------------------------------------------------ narrowing helpers */

const up = (v: unknown) => String(v ?? "").trim().toUpperCase();
const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);
const str = (v: unknown): string | null => (typeof v === "string" && v.trim() ? v : null);
const bool = (v: unknown): boolean | null => (typeof v === "boolean" ? v : null);
const arr = (v: unknown): any[] => (Array.isArray(v) ? v : []);
const obj = (v: unknown): Record<string, any> | null => (v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, any>) : null);
const counts = (v: unknown): Record<string, number> => {
  const out: Record<string, number> = {};
  for (const [k, n] of Object.entries(obj(v) ?? {})) if (typeof n === "number" && Number.isFinite(n)) out[k] = n;
  return out;
};

/** A fact the section cannot state (thrown by a narrower): the fact becomes `failed` with this reason. */
class Gap extends Error {}
const gap = (why: string): never => { throw new Gap(why); };

type Sec = { name: CaseViewSectionKey; state: "OK" | "NONE" | "NOT_STATED"; facts: Record<string, any>; reason: string | null; notStated: string[] };

/** Whether the view answers a section at all (an older decision-service answers no `capital`). */
const carries = (view: CaseView, name: CaseViewSectionKey) => obj((view as any)[name]) != null;

/** One section, normalised: a missing / malformed section, or one in an unknown state, is NOT_STATED saying so. */
function sec(view: CaseView, name: CaseViewSectionKey): Sec {
  const s = obj((view as any)[name]) as CaseViewSection | null;
  const notStated = arr(s?.notStated).map(String);
  if (!s) return { name, state: "NOT_STATED", facts: {}, notStated, reason: `the case view carries no ${name} section` };
  const reason = str(s.reason);
  if (s.state === "NOT_STATED") return { name, state: "NOT_STATED", facts: {}, notStated, reason: reason ?? `the case view states ${name} NOT_STATED without a reason` };
  if (s.state === "NONE") return { name, state: "NONE", facts: obj(s.facts) ?? {}, notStated, reason };
  if (s.state === "OK") {
    const facts = obj(s.facts);
    if (!facts) return { name, state: "NOT_STATED", facts: {}, notStated, reason: `the case view states ${name} OK but quotes no facts` };
    return { name, state: "OK", facts, notStated, reason };
  }
  return { name, state: "NOT_STATED", facts: {}, notStated, reason: `the case view states ${name} as ${String((s as any).state)}` };
}

/** A section → a fact: NOT_STATED → failed (the server's reason), NONE → none, OK → the narrowed value. */
function toFact<T>(s: Sec, narrow: (facts: Record<string, any>, gaps: string[]) => T, extraGaps: string[] = []): Fact<T> {
  if (s.state === "NOT_STATED") return { s: "failed", error: s.reason ?? `${s.name}: not stated` };
  if (s.state === "NONE") return s.reason ? { s: "none", reason: s.reason } : { s: "none" };
  const gaps = [...s.notStated, ...extraGaps];
  try {
    const v = narrow(s.facts, gaps);
    return gaps.length ? { s: "ok", v, notStated: gaps } : { s: "ok", v };
  } catch (e) {
    if (e instanceof Gap) return { s: "failed", error: `${s.name}: ${e.message}` };
    return { s: "failed", error: `${s.name}: unreadable (${String((e as any)?.message ?? e)})` };
  }
}

const PRE = { s: "skipped", why: "PRE_SANCTION" } as const;

/* ------------------------------------------------------------------ the mapping */

/**
 * The case view → CaseFacts (+ the raw-shaped rows and the source). `ref` is the deal the view was read for;
 * `caseViewProblem(view, ref)` must be null.
 */
export function factsFromCaseView(ref: string, view: CaseView, deps: CaseViewDeps): CaseViewMapped {
  const S = (n: CaseViewSectionKey) => sec(view, n);
  const dealS = S("deal"), decS = S("decision"), ratingS = S("rating"), pricingS = S("pricing");

  // ---- deal (+ origination's own lock verdict, quoted by the deal section)
  const deal: Fact<DealFact> = toFact(dealS, (f) => ({
    reference: str(f.reference) ?? view.applicationRef, status: str(f.status),
    counterpartyRef: str(f.counterpartyRef), counterpartyName: str(f.counterpartyName),
  }));
  const lock = (field: "structureLock" | "financialsLock"): Fact<LockFact> => {
    if (dealS.state !== "OK") return { s: "failed", error: `the deal section is not stated, so the lock verdict is unknown — ${dealS.reason ?? "no reason given"}` };
    const locked = bool(dealS.facts[field]);
    if (locked == null) {
      // The server's own "field: why" entry, without the field name (the source label already names the lock).
      const why = dealS.notStated.find((x) => x.startsWith(`${field}:`))?.slice(field.length + 1).trim();
      return { s: "failed", error: why || "the case view's deal section carries no lock verdict" };
    }
    const all = arr(dealS.facts.lockReasons).map(String);
    // The write guards' own texts: a FINANCIALS_LOCKED reason is the financials lock's; every other reason is the
    // structure lock's (OriginationService.locks lists the status half first, then the decision half).
    const fin = all.filter((r) => /^FINANCIALS_LOCKED\b/.test(r));
    return { s: "ok", v: { locked, reasons: field === "financialsLock" ? fin : all.filter((r) => !fin.includes(r)), basis: str(dealS.facts.lockBasis) } };
  };

  // ---- decision (the latest; the approving decision of record is quoted in the raw row). The COI flag and the
  // deviations / conditions lists are the decision row's own (decision CaseViewService quotes them verbatim) and
  // are narrowed exactly as case-state.ts narrows the decision read; a view that does not carry one of them (an
  // older decision-service) leaves it null with a "field: why" — never false / 0.
  const NOT_CARRIED = (f: string) => `${f}: the case view does not carry it (read the decision on its own screen)`;
  const latestQuoted = decS.state === "OK" ? obj(decS.facts.latest) : null;
  const decisionGaps = latestQuoted ? ["requireCoiAttestation", "deviations", "conditions"].filter((k) => !(k in latestQuoted)).map(NOT_CARRIED) : [];
  const decision: Fact<DecisionFact> = toFact(decS, (f) => {
    const l = obj(f.latest) ?? gap("the decision section quotes no latest decision");
    const rb = obj(l.routingBasis);
    return {
      id: num(l.id), status: str(l.status), outcome: str(l.outcome), requiredAuthority: str(l.requiredAuthority),
      committeeMode: bool(l.committeeMode), quorumRequired: num(l.quorumRequired), requireCoiAttestation: bool(l.requireCoiAttestation),
      routedBy: str(l.routedBy), decidedBy: str(l.decidedBy), deciderRole: str(l.deciderRole), decidedAt: str(l.decidedAt), createdAt: str(l.createdAt),
      finalGrade: str(l.finalGrade), decisionMode: str(l.decisionMode), committeeLabel: str(l.committeeLabel), ruleApplied: str(l.ruleApplied),
      doaPackCode: str(l.doaPackCode), doaPackVersion: num(l.doaPackVersion), approvalGateStageKey: str(l.approvalGateStageKey),
      deviations: Array.isArray(l.deviations) ? l.deviations.length : null, conditions: Array.isArray(l.conditions) ? l.conditions.length : null,
      hasRoutingBasis: !!rb, facilityCount: num(rb?.facilityCount),
    };
  }, decisionGaps);
  const d = decision.s === "ok" ? decision.v : null;
  const dealStatus = deal.s === "ok" ? deal.v.status : null;
  // The case state's gating (§5.2): post-sanction facts only once sanctioned (or CR-01's stored status).
  const post = decision.s === "ok" || decision.s === "none" ? isPostSanction(d, dealStatus) : false;
  const decRead = decision.s === "ok" || decision.s === "none";
  const needEnv = decRead && (!d?.hasRoutingBasis || post);
  // ---- origination's lifecycle verdict (the `lifecycle` section, quoted): gated as the per-endpoint path gates its
  // read — only where it can change the case (CR-01's question, lifecycleNeeded); NOT_CONTESTED otherwise.
  const lifecycle: Fact<LifecycleFact> = !decRead || !lifecycleNeeded(d, dealStatus) ? { s: "skipped", why: "NOT_CONTESTED" }
    : !carries(view, "lifecycle") ? { s: "failed", error: "the case view carries no lifecycle section (a decision-service that does not quote origination's lifecycle verdict)" }
    : toFact(S("lifecycle"), (f) => narrowLifecycle(f));

  // ---- rating + pricing + capital (one risk summary read) → the summary fact. The capital section is the risk
  // summary's capital row: OK → { rwa, capitalRequired } as case-state.ts narrows it; NONE → null (not projected).
  // A view without the section (an older decision-service) or one that states it NOT_STATED leaves the capital
  // null for "not stated" (capitalNotStated says why) — never "not projected".
  const capitalCarried = carries(view, "capital");
  const capitalS = S("capital");
  const CAPITAL = capitalCarried
    ? `capital: the case view states the capital row NOT_STATED — ${capitalS.reason ?? "no reason given"}`
    : "capital: the case view carries no capital section (the risk summary's capital is not quoted)";
  const capitalUnstated = !capitalCarried || capitalS.state === "NOT_STATED";
  const ratingOf = (r: Record<string, any>): RatingFact => ({
    id: num(r.id), finalGrade: str(r.finalGrade), modelGrade: str(r.modelGrade), confirmed: r.confirmed === true,
    approvalStatus: str(r.approvalStatus), requiredAuthority: str(r.requiredAuthority), overridden: r.overridden === true,
  });
  const summaryGaps = [...(capitalUnstated ? [CAPITAL] : capitalS.state === "OK" ? capitalS.notStated.map((x) => `capital.${x}`) : []),
    ...ratingS.notStated.map((x) => `rating.${x}`), ...pricingS.notStated.map((x) => `pricing.${x}`)];
  const summary: Fact<SummaryFact> = ratingS.state === "NOT_STATED" ? { s: "failed", error: ratingS.reason ?? "rating: not stated" }
    : pricingS.state === "NOT_STATED" ? { s: "failed", error: pricingS.reason ?? "pricing: not stated" }
    : {
      s: "ok",
      v: {
        rating: ratingS.state === "OK" ? ratingOf(ratingS.facts) : null,
        capital: capitalS.state === "OK" ? { rwa: num(capitalS.facts.rwa), capitalRequired: num(capitalS.facts.capitalRequired) } : null,
        pricing: pricingS.state === "OK" ? { raroc: num(pricingS.facts.raroc), hurdleRaroc: num(pricingS.facts.hurdleRaroc), belowHurdle: bool(pricingS.facts.belowHurdle) } : null,
        ...(capitalUnstated ? { capitalNotStated: CAPITAL } : {}),
      },
      ...(summaryGaps.length ? { notStated: summaryGaps } : {}),
    };

  const validity: Fact<ValidityFact> = toFact(S("validity"), (f) => ({
    confirmed: f.confirmed === true, configured: f.configured === true, dueDate: str(f.dueDate), expired: f.expired === true,
  }));

  // ---- the open work items: the payload key the case view quotes as ownerRole is put back under its own name
  const tasks: Fact<TaskFact[]> = toFact(S("workItems"), (f) => arr(f.openItems).map((t): TaskFact => {
    const key = str(t?.ownerRoleKey);
    const payload = key === "payload.requiredAuthority" ? { requiredAuthority: t.ownerRole }
      : key === "payload.authority" ? { authority: t.ownerRole } : null;
    return {
      taskRef: String(t?.taskRef ?? ""), taskType: str(t?.taskType), status: str(t?.status), assignee: str(t?.assignee),
      createdBy: str(t?.createdBy), subjectType: str(t?.subjectType), queueKey: str(t?.queueKey), payload,
      reworkCycle: num(t?.reworkCycle), dueAt: str(t?.dueAt), slaBreached: bool(t?.slaBreached),
    };
  }));

  // ---- the envelope (the proposal section) — gated as the per-endpoint path gates it
  const proposalS = S("proposal");
  const envelope: Fact<EnvelopeFact> = !decRead ? PRE : !needEnv ? PRE : toFact(proposalS, (f) => {
    const n = num(f.mainLineFacilityCount);
    if (n == null) gap(proposalS.notStated.find((x) => x.startsWith("facilities")) ?? "the envelope states no facility list");
    return {
      mainLine: n!, facilityRefs: arr(f.facilities).map((x) => str(x?.reference)).filter((x): x is string => !!x),
      totalProposedBasis: str(f.totalProposedBasis), totalProposedReason: str(f.totalProposedReason), currency: str(f.currency),
    };
  });

  const structureS = S("structure");
  const structure: Fact<StructureFact> = toFact(structureS, (f) => ({ structureType: str(f.structureType) }));
  const counterparty: Fact<CounterpartyFact> = toFact(S("counterparty"), (f) => ({
    reference: str(f.reference) ?? gap("the counterparty read states no reference"),
    kycStatus: str(f.kycStatus), groupId: typeof f.groupId === "number" || typeof f.groupId === "string" ? f.groupId : null, verifiedAt: str(f.verifiedAt),
  }));
  const documents: Fact<DocumentsFact> = toFact(S("documents"), (f) => ({ count: num(f.total) ?? gap("the document list states no total") }));
  const analysis: Fact<AnalysisFact> = toFact(S("analysis"), (f) => {
    const confirmed = bool(f.spreadConfirmed);
    if (confirmed == null) gap("spreadConfirmed: not returned by the source read, so whether the spread is confirmed is not stated");
    return {
      periods: num(f.periodCount) ?? gap("the analysis states no period count"),
      simulatedCells: num(f.simulatedLineCount) ?? gap("the analysis states no SIMULATED line count"),
      spreadConfirmed: confirmed!,
    };
  });
  const proposals: Fact<ProposalsFact> = toFact(S("proposals"), (f) => ({
    count: num(f.versionCount) ?? gap("the proposal versions state no count"), latestVersion: num(obj(f.latest)?.version),
  }));
  const commentary: Fact<CommentaryFact> = toFact(S("commentary"), (f) => ({
    total: num(f.total) ?? gap("the commentary states no total"), byStatus: Object.fromEntries(Object.entries(counts(f.byStatus)).map(([k, n]) => [up(k), n])),
  }));
  // Only the PENDING_L1 / L2 requests are listed (the rules read only those); the rest are counted by status.
  const pricingExceptions: Fact<PricingExceptionFact[]> = toFact(S("pricingExceptions"), (f) => arr(f.pending)
    .filter((x) => num(x?.id) != null)
    .map((x) => ({ id: x.id, status: up(x.status), requiredAuthority: str(x.requiredAuthority), proposedBy: str(x.proposedBy), approverL1: str(x.approverL1) })),
  ["rows: only the pending (PENDING_L1 / PENDING_L2) requests are listed; the others are counted by status"]);
  const round: Fact<RoundFact> = toFact(S("round"), (f) => ({
    approvals: num(f.approvals) ?? gap("approvals: not stated by the approval-gate read"),
    quorum: num(f.quorum) ?? gap("quorum: not stated by the approval-gate read"),
    satisfied: bool(f.satisfied),
  }));
  const scoringApproval: Fact<ScoringApprovalFact> = toFact(S("scoringApproval"), (f) => ({ requiredAuthority: str(f.requiredAuthority) }));

  // ---- post-sanction (gated on sanction, never on release)
  const counted: Partial<Record<CountedSource, TallyFact>> = {};
  const tally = (src: CountedSource, s: Sec, total: unknown, byStatus: unknown, listed: string) => {
    if (!post || s.state !== "OK") return;
    const t = num(total);
    if (t != null) counted[src] = { total: t, byStatus: counts(byStatus), listed };
  };

  const cadS = S("cad");
  const cad: Fact<CadFact> = !post ? PRE : (() => {
    if (cadS.state !== "OK") return toFact<CadFact>(cadS, () => gap("unreachable"));
    const l = obj(cadS.facts.latest);
    if (!l) return { s: "none", reason: `No CAD case for ${ref} (the case view's cad section lists none)` } as Fact<CadFact>;
    return toFact<CadFact>(cadS, () => ({
      id: num(l.id) ?? gap("the latest CAD case states no id"),
      status: up(l.status) || gap("the latest CAD case states no status"),
      createdBy: str(l.createdBy), mandatoryTotal: num(l.mandatoryTotal), mandatoryResolved: num(l.mandatoryResolved),
      pendingDeviations: null, pendingDeviationCount: num(l.pendingDeviations), viewError: null,
    }), ["pendingDeviations: counted by the case view (latest.pendingDeviations); the deviation ids and levels are not listed"]);
  })();

  const limitsS = S("limits");
  let releaseRaw: any = null;
  const release: Fact<ReleaseFact> = !post ? PRE : toFact(limitsS, (f) => {
    const rs = {
      applicationRef: ref,
      totalNodes: num(f.totalNodes) ?? gap("totalNodes: not stated by the release-status read"),
      releaseRequiredNodes: num(f.releaseRequiredNodes) ?? gap("releaseRequiredNodes: not stated by the release-status read"),
      awaitingRelease: num(f.awaitingRelease) ?? gap("awaitingRelease: not stated by the release-status read"),
      released: f.released === true, byStatus: counts(f.byStatus), releasedBy: arr(f.releasedBy).map(String),
      // limit-service's release time, as the release-status read states it — absent (the release summary then says "not
      // stated") when the read did not return it, never null for "nothing released".
      ...("releasedAt" in f && !limitsS.notStated.some((x) => x.startsWith("releasedAt:")) ? { releasedAt: f.releasedAt } : {}),
    };
    releaseRaw = rs;
    return {
      posture: deps.releasePosture(rs), totalNodes: rs.totalNodes, active: num(rs.byStatus.ACTIVE) ?? 0,
      awaitingRelease: rs.awaitingRelease, releasedBy: rs.releasedBy, meaning: deps.releaseMeaning(rs),
    };
  });

  const ddS = S("disbursement");
  // The latest drawdown's authoriser and PF milestone are the drawdown row's (narrowed as case-state.ts narrows the
  // disbursement read); a view that does not quote them (an older decision-service) states them not stated, so the
  // release step never reads "nobody authorised it".
  const drawdowns: Fact<DrawdownFact[]> = !post ? PRE : toFact(ddS, (f) => {
    const l = obj(f.latest);
    if (!l || num(l.id) == null) return [];
    const unquoted = [
      ...("authorizedBy" in l ? [] : ["authorizedBy: the case view quotes no authoriser for the latest drawdown"]),
      ...("milestoneSequence" in l ? [] : ["milestoneSequence: the case view quotes no PF milestone"]),
    ];
    const row: DrawdownFact = {
      id: l.id, drawdownNo: num(l.drawdownNo), status: up(l.status), facilityRef: str(l.facilityRef), amount: num(l.amount), currency: str(l.currency),
      requestedBy: str(l.requestedBy), authorizedBy: str(l.authorizedBy), milestoneSequence: num(l.milestoneSequence),
      ...(unquoted.length ? { notStated: unquoted } : {}),
    };
    return [row];
  }, ["rows: the case view quotes only the latest drawdown; the others are counted by status"]);
  tally("drawdowns", ddS, ddS.facts.total, ddS.facts.byStatus, "the latest drawdown only");

  const perfection: Fact<PerfectionFact> = !post ? PRE : toFact(S("perfection"), (f) => ({
    total: num(f.total) ?? gap("the perfection cases state no total"), byStatus: Object.fromEntries(Object.entries(counts(f.byStatus)).map(([k, n]) => [up(k), n])),
  }));

  // Each gate's blockers are the gate read's own (CaseViewService quotes them), narrowed exactly as case-state.ts
  // narrows GET /decision/api/cps/gate (the first three, code and title). A view that lists no blockers for a gate
  // (an older decision-service) keeps the count only, and says the codes are not listed — no code is made up.
  const cpS = S("cpGates");
  const blockersUnlisted = cpS.state === "OK" && arr(cpS.facts.gates).some((g) => !Array.isArray(g?.blockers));
  const cpGates: Fact<CpGatesFact> = !post ? PRE : toFact(cpS, (f) => {
    const gates = arr(f.gates).map((g) => ({
      facilityRef: str(g?.facilityRef) ?? "facility not stated", canDrawdown: bool(g?.canDrawdown),
      mandatoryOpen: num(g?.mandatoryOpen), mandatoryTotal: num(g?.mandatoryTotal),
      blockers: arr(g?.blockers).slice(0, 3).map((b) => ({ code: String(b?.code ?? ""), title: String(b?.title ?? "") })),
      blockerCount: num(g?.blockerCount),
    }));
    const facilities = num(f.facilityCount);
    return { gates, notRead: facilities != null ? Math.max(0, facilities - gates.length) : 0, failed: [] };
  }, blockersUnlisted ? ["gates[].blockers: counted by the case view (blockerCount); the blocker codes are not listed"] : []);

  const covenants: Fact<CovenantsFact> = !post ? PRE : toFact(S("covenants"), (f) => {
    const added = Array.isArray(f.addedAfterSanction) ? f.addedAfterSanction.map(Number).filter(Number.isFinite) : null;
    const changed = Array.isArray(f.changedAfterSanction) ? f.changedAfterSanction.map(Number).filter(Number.isFinite) : null;
    const covS = S("covenants");
    const why = added && changed ? undefined
      : covS.notStated.find((x) => x.startsWith("addedAfterSanction")) ?? "addedAfterSanction / changedAfterSanction: not stated by the case view";
    return {
      count: num(f.total) ?? gap("the covenants state no total"),
      addedAfterSanction: added?.length ?? 0, changedAfterSanction: changed?.length ?? 0,
      ...(why ? { afterSanctionNotStated: why } : { addedIds: added!, changedIds: changed! }),
    };
  });

  const schedS = S("schedules");
  const schedules: Fact<ScheduleFact[]> = !post ? PRE : toFact(schedS, () => [], ["rows: the case view counts the covenant test schedules by status; it lists none"]);
  tally("schedules", schedS, schedS.facts.total, schedS.facts.byStatus, "none (counted by status)");

  const merS = S("mer");
  const mer: Fact<MerFact[]> = !post ? PRE : toFact(merS, (f) => arr(f.openItems).filter((x) => num(x?.id) != null)
    .map((x) => ({ id: x.id, status: up(x.status), owner: str(x.owner), itemType: str(x.itemType), dueDate: str(x.dueDate) })),
  ["rows: only the open MER items (OPEN · SUBMITTED · OVERDUE · ESCALATED) are listed; every item is counted in the summary"]);
  tally("mer", merS, obj(merS.facts.summary)?.total, obj(merS.facts.summary)?.byStatus, "the open items only");

  const collS = S("collections");
  const collections: Fact<CollectionsFact[]> = !post ? PRE : toFact(collS, () => [], ["rows: the case view counts the collections cases by status; it lists none"]);
  tally("collections", collS, collS.facts.total, collS.facts.byStatus, "none (counted by status)");

  const rrS = S("ratingReviews");
  const ratingReviews: Fact<RatingReviewFact[]> = !post ? PRE : toFact(rrS, () => [], ["rows: the case view counts the rating reviews by status; it lists none"]);
  tally("ratingReviews", rrS, rrS.facts.total, rrS.facts.byStatus, "none (counted by status)");

  // ---- the read path
  const nsSections = arr(view.notStatedSections).map(String);
  const asOf = str(view.asOf);
  const text = `one case-view read (${caseViewRead(ref)}${asOf ? `, as of ${asOf}` : ""})${nsSections.length ? ` · not stated there: ${nsSections.join(", ")}` : ""}`;
  const via: CaseReadPath = { kind: "CASE_VIEW", text };

  const facts: CaseFacts = {
    ref, deal, decision, summary, validity, tasks, envelope, structure, counterparty, documents, analysis, proposals,
    commentary, pricingExceptions, round, scoringApproval, cad, release, drawdowns, perfection, cpGates, covenants,
    schedules, mer, collections, ratingReviews,
    structureLock: lock("structureLock"), financialsLock: lock("financialsLock"), lifecycle,
    ...(Object.keys(counted).length ? { counted } : {}),
    via,
  };

  // ---- raw-shaped rows from the quoted facts only (the gate-consequence sentences and the stage summaries read them). The
  // summary row takes the risk summary's shape: the rating's calibration pins at the rating's top level (as GET
  // /risk/api/risk/{ref} answers them; the view groups them under `pins`) and the capital row as `capital` — absent
  // (not null) when the view carries no capital section, so "not projected" is never claimed for an unread row.
  const latest = decS.state === "OK" ? obj(decS.facts.latest) : null;
  return {
    facts,
    deal: dealS.state === "OK" ? { ...dealS.facts } : null,
    decisionRow: latest ? { ...latest, applicationReference: ref, approvingOfRecord: decS.facts.approvingOfRecord ?? null } : null,
    raw: {
      summary: ratingS.state === "NOT_STATED" ? null
        : {
          applicationReference: ref,
          rating: ratingS.state === "OK" ? { ...ratingS.facts, ...(obj(ratingS.facts.pins) ?? {}) } : null,
          pricing: pricingS.state === "OK" ? { ...pricingS.facts } : null,
          ...(capitalCarried ? { capital: capitalS.state === "OK" ? { ...capitalS.facts } : null } : {}),
        },
      release: post ? releaseRaw : null,
      round: S("round").state === "OK" ? { ...S("round").facts } : null,
      structure: structureS.state === "OK"
        ? { structure: { structureType: structureS.facts.structureType ?? null, islamic: structureS.facts.islamic ?? null }, valid: structureS.facts.valid ?? null,
            findingCount: structureS.facts.findingCount ?? null, participantCount: structureS.facts.participantCount ?? null }
        : null,
      tracker: trackerFromCaseView(view, ref),
    },
    source: { via: "CASE_VIEW", read: caseViewRead(ref), asOf, notStatedSections: nsSections, text },
  };
}

/**
 * Origination's lifecycle verdict (GET /origination/api/applications/{ref}/lifecycle, or the case view's quote of it)
 * → the fact, field for field. The per-endpoint path (case-state.ts) narrows its read with this same function.
 */
export function narrowLifecycle(f: Record<string, any>): LifecycleFact {
  return {
    status: str(f.status), statusBasis: str(f.statusBasis), derivedStatus: str(f.derivedStatus), derivedBasisDecisionId: num(f.derivedBasisDecisionId),
    derivation: str(f.derivation), derivationReason: str(f.derivationReason), inSync: bool(f.inSync),
  };
}

/** Every fact still being read (the case view is in flight). */
export function loadingFacts(ref: string): CaseFacts {
  const L = { s: "loading" } as const;
  return {
    ref, deal: L, decision: L, summary: L, validity: L, tasks: L, envelope: L, structure: L, counterparty: L, documents: L,
    analysis: L, proposals: L, commentary: L, pricingExceptions: L, round: L, scoringApproval: L, cad: L, release: L,
    drawdowns: L, perfection: L, cpGates: L, covenants: L, schedules: L, mer: L, collections: L, ratingReviews: L,
    via: { kind: "CASE_VIEW", text: `reading the case view (${caseViewRead(ref)})` },
  };
}

/* ------------------------------------------------------------------ the workflow tracker (LIFECYCLE-PLAN §6) */

/**
 * The workflow tracker as the case view's `tracker` section quotes it (GET /workflow/api/workflow/instances/{ref}),
 * or as the workflow view itself answers it. workflow-service computes `tracking` (whether the tracker follows the
 * deal's domain evidence, its gap, the stage SLA and the owner verdict, each with its basis); these helpers only
 * read it. An engine stage is never used as a fact unless `followsEvidence` is true.
 */
export type CaseTracker =
  | {
    state: "OK";
    followsEvidence: boolean;
    gapStageKey: string | null;
    gapReason: string | null;
    owner: Record<string, any> | null;
    stageSla: Record<string, any> | null;
    stages: Record<string, any>[];
    instanceStatus: string | null;
    currentStageKey: string | null;
    source: string;
  }
  | { state: "NONE" | "NOT_STATED"; reason: string; source: string | null };

const trackerSource = (ref: string) => `GET /workflow/api/workflow/instances/${ref}`;

function trackerOf(tracking: Record<string, any> | null, instance: Record<string, any> | null, stages: unknown, source: string): CaseTracker {
  if (!tracking) {
    return { state: "NOT_STATED", source, reason: "the workflow instance read states no tracking verdict (a workflow-service that does not follow domain evidence)" };
  }
  return {
    state: "OK",
    followsEvidence: tracking.followsEvidence === true,
    gapStageKey: str(tracking.gapStageKey),
    gapReason: str(tracking.gapReason),
    owner: obj(tracking.owner),
    stageSla: obj(tracking.stageSla),
    stages: arr(stages).map((x) => obj(x)).filter((x): x is Record<string, any> => x != null),
    instanceStatus: str(instance?.status),
    currentStageKey: str(instance?.currentStageKey),
    source,
  };
}

/** The case view's `tracker` section → the tracker. An older decision-service carries no section: NOT_STATED, saying so. */
export function trackerFromCaseView(view: CaseView | null | undefined, ref: string): CaseTracker {
  if (!view) return { state: "NOT_STATED", source: null, reason: "the case view could not be read, so the workflow tracker is not quoted" };
  if (!carries(view, "tracker")) {
    return { state: "NOT_STATED", source: caseViewRead(ref), reason: "the case view carries no tracker section (a decision-service that does not quote the workflow tracker)" };
  }
  const s = sec(view, "tracker");
  const src = arr(obj((view as any).tracker)?.sources).map(String)[0] ?? trackerSource(ref);
  if (s.state === "NOT_STATED") return { state: "NOT_STATED", source: src, reason: s.reason ?? "the tracker section is not stated" };
  if (s.state === "NONE") return { state: "NONE", source: src, reason: s.reason ?? `No workflow instance for ${ref}` };
  return trackerOf(obj(s.facts.tracking), obj(s.facts.instance), s.facts.stages, src);
}

/**
 * The workflow view (GET /workflow/api/workflow/instances/{ref}) read directly → the tracker: `view` null with no
 * error is the 404 (no instance); an error is NOT_STATED with it.
 */
export function trackerFromWorkflowView(view: any | null | undefined, error: string | null | undefined, ref: string): CaseTracker {
  const src = trackerSource(ref);
  if (error) return { state: "NOT_STATED", source: src, reason: `the workflow instance read failed — ${error}` };
  if (!view) return { state: "NONE", source: src, reason: `No workflow instance for ${ref}` };
  return trackerOf(obj(view.tracking), obj(view.instance), view.stages, src);
}

/** Whether the tracker follows the deal's evidence (the only condition under which an engine fact is shown). */
export const trackerFollows = (t: CaseTracker | null | undefined): boolean => !!t && t.state === "OK" && t.followsEvidence;

/** The owner verdict as the card shows it: who, and from what (the verdict's own basis). */
export type TrackedOwner = { basis: string; who: string | null; value: string; text: string; title: string };

const OWNER_BASIS_TEXT: Record<string, string> = {
  CLOSED: "the tracker is closed — nobody holds this deal",
  LIVE_GATE: "from the live approval gate",
  DOMAIN_ROW: "from the open queue item",
  STAGE_ROW: "from the open stage item",
  STAGE_QUEUE: "from the stage's queue (no item names a person)",
  NONE: "no open item names one",
};

/**
 * The owner verdict workflow-service states, or null when it must not be used: the tracker does not follow the
 * deal's evidence, the section is NONE / NOT_STATED, or the verdict's basis is NOT_TRACKED. Null means "show the
 * domain-item display" (an open queue item on the deal), unchanged.
 */
export function trackedOwner(t: CaseTracker | null | undefined): TrackedOwner | null {
  if (!t || t.state !== "OK" || !t.followsEvidence || !t.owner) return null;
  const o = t.owner;
  const basis = up(o.basis);
  if (!basis || basis === "NOT_TRACKED") return null;
  const who = str(o.assignee);
  const ref = str(o.dedupeKey) ?? str(o.taskRef);
  const gate = obj(o.gate);
  const from = basis === "LIVE_GATE"
    ? `${OWNER_BASIS_TEXT.LIVE_GATE}${gate ? ` (${[str(gate.mode), gateVotesText(gate)].filter(Boolean).join(", ")})` : ""}`
    : basis === "DOMAIN_ROW" || basis === "STAGE_ROW"
      ? `${OWNER_BASIS_TEXT[basis]}${ref ? ` (${ref})` : ""}`
      : OWNER_BASIS_TEXT[basis] ?? `basis ${basis}`;
  const holder = basis === "CLOSED" || basis === "NONE" ? null
    : who ?? (str(o.queueKey) ? `Unclaimed · ${o.queueKey}` : "Unclaimed");
  const value = basis === "CLOSED" ? "CLOSED" : basis === "NONE" ? "NONE" : who ?? "UNCLAIMED";
  const text = holder ? `${holder} · ${from}` : from.charAt(0).toUpperCase() + from.slice(1);
  const title = `Owner verdict of the workflow tracker (basis ${basis}${str(o.stageKey) ? `, stage ${o.stageKey}` : ""})${str(o.reason) ? `: ${o.reason}` : ""}`;
  return { basis, who, value, text, title };
}

/**
 * The live gate's votes as the server counts them. votesCast counts dissents too, so it is never read as approvals:
 * with approvals stated, "<approvals> of <quorum> approving · <dissents> dissent(s)"; with only votesCast,
 * "<votesCast> vote(s) cast · quorum <quorum>".
 */
export function gateVotesText(gate: Record<string, any>): string | null {
  const q = num(gate.quorum);
  const approvals = num(gate.approvals);
  if (approvals != null) {
    const dissents = num(gate.dissents);
    return `${approvals}${q != null ? ` of ${q}` : ""} approving${dissents != null ? ` · ${dissents} dissent${dissents === 1 ? "" : "s"}` : ""}`;
  }
  const cast = num(gate.votesCast);
  if (cast == null) return q != null ? `quorum ${q}` : null;
  return `${cast} vote${cast === 1 ? "" : "s"} cast${q != null ? ` · quorum ${q}` : ""}`;
}

/** Whether the tracker's instance is closed (DECLINED / WITHDRAWN / COMPLETED): no stage is current, no SLA runs. */
export function trackerClosedStatus(t: CaseTracker | null | undefined): string | null {
  if (!t || t.state !== "OK") return null;
  const st = up(t.instanceStatus);
  return st && CLOSED_INSTANCE.has(st) ? st : null;
}

/** The instance statuses workflow-service closes a lifecycle with (WorkflowEngine: declined / withdrawn / completed). */
const CLOSED_INSTANCE = new Set(["DECLINED", "WITHDRAWN", "COMPLETED"]);

/**
 * Why no owner verdict is used — re-worded from the tracker's own gap reason when it states one. Shown beside the
 * domain-item display (an open queue item on the deal), which is what names the owner meanwhile.
 */
export function ownerNotTrackedText(t: CaseTracker | null | undefined): string {
  const tail = "An owner is shown only when an open queue item for this deal names one; engine stage items are not used while the tracker does not follow the deal.";
  if (!t) return `The workflow tracker is not read here. ${tail}`;
  if (t.state !== "OK") {
    return t.state === "NONE" ? `${t.reason}: no tracker records who holds this deal. ${tail}` : `The workflow tracker is not stated (${t.reason}). ${tail}`;
  }
  if (!t.followsEvidence) {
    const at = t.gapStageKey ? ` at stage ${t.gapStageKey}` : "";
    return `The workflow tracker does not follow this deal's evidence${at}${t.gapReason ? ` — ${t.gapReason}` : ""}. ${tail}`;
  }
  const o = t.owner;
  return `The tracker states no owner${o && str(o.reason) ? ` (${o.reason})` : ""}. ${tail}`;
}

/** The stage SLA as the frame shows it: from tracking.stageSla only when the tracker follows evidence, else NOT STATED. */
export type StageSlaView = { value: string; label: string; dueAt: string | null; tone: "ok" | "warn" | "bad" | null; title: string };

export function stageSlaView(t: CaseTracker | null | undefined): StageSlaView {
  if (!t || t.state !== "OK") {
    const why = !t ? "the workflow tracker is not read here" : t.reason;
    return { value: "NOT_STATED", label: "NOT STATED", dueAt: null, tone: null, title: `Stage SLA not stated: ${why}.` };
  }
  if (!t.followsEvidence) {
    return { value: "NOT_STATED", label: "NOT STATED", dueAt: null, tone: null,
      title: `Stage SLA not stated: the workflow tracker does not follow this deal's evidence${t.gapStageKey ? ` (gap at ${t.gapStageKey})` : ""}${t.gapReason ? ` — ${t.gapReason}` : ""}.` };
  }
  const s = t.stageSla;
  const closed = trackerClosedStatus(t);
  if (closed || (s && up(s.slaBasis) === "CLOSED")) {
    const st = closed ?? "closed";
    return { value: "CLOSED", label: `Closed · ${st}`, dueAt: null, tone: null,
      title: `No stage SLA runs: ${s && str(s.reason) ? s.reason : `the lifecycle is ${st}`} (workflow-service's instance status).` };
  }
  if (!s) return { value: "NOT_STATED", label: "NOT STATED", dueAt: null, tone: null, title: "Stage SLA not stated: the tracker states no stage SLA." };
  const basis = up(s.slaBasis);
  const stage = str(s.stageKey) ?? t.currentStageKey ?? "the current stage";
  if (basis === "NO_SLA") return { value: "NO_SLA", label: "No SLA declared", dueAt: null, tone: null, title: `The workflow definition declares no SLA for ${stage}.` };
  if (basis === "GAP_BEHIND_ACT") {
    return { value: "GAP_BEHIND_ACT", label: "NOT STATED · behind the act", dueAt: null, tone: "warn",
      title: `Stage SLA not stated: ${stage} is behind the deal's latest act, so its clock does not measure the deal.` };
  }
  const due = str(s.slaDueAt);
  if (basis === "DECLARED" && due) {
    const breached = s.slaBreached === true;
    return { value: due, label: breached ? "BREACHED" : "Due", dueAt: due, tone: breached ? "bad" : "ok",
      title: `${stage}: ${num(s.slaHours) != null ? `${s.slaHours} h SLA declared` : "SLA declared"}, due ${due}${breached ? " — breached" : ""} (workflow-service's stage SLA).` };
  }
  return { value: "NOT_STATED", label: "NOT STATED", dueAt: null, tone: null, title: `Stage SLA not stated: basis ${basis || "not given"}${due ? "" : ", no due date"}.` };
}

/** One stage of the tracker strip: how it was closed, as the server records it. DECLINED is never a tick. */
export type TrackerStageLabel = { stageKey: string; label: string; status: string; tone: "ok" | "warn" | "bad" | "info" | "neutral"; title: string; done: boolean };

/**
 * The instance the strip belongs to: a DECLINED / WITHDRAWN instance labels its cursor stage with that outcome (the
 * server closes APPROVAL EVIDENCED and declines the INSTANCE), and a closed instance shows no stage as CURRENT.
 */
export type TrackerInstance = { instanceStatus: string | null; currentStageKey: string | null };

/** The strip for a tracker: each stage labelled in the light of its instance (see trackerStageLabel). */
export function trackerStageLabels(t: CaseTracker | null | undefined): TrackerStageLabel[] {
  if (!t || t.state !== "OK") return [];
  return t.stages.map((st) => trackerStageLabel(st, t));
}

export function trackerStageLabel(st: Record<string, any>, inst?: TrackerInstance | null): TrackerStageLabel {
  const stageKey = str(st.stageKey) ?? "stage";
  const status = up(st.status);
  const basis = up(st.completionBasis);
  const who = str(st.attributedTo);
  const ev = str(st.evidenceRef);
  const instStatus = up(inst?.instanceStatus);
  const closed = instStatus && CLOSED_INSTANCE.has(instStatus) ? instStatus : null;
  const isCursor = !!inst && str(inst.currentStageKey) === stageKey;
  if (isCursor && (closed === "DECLINED" || closed === "WITHDRAWN")) {
    const declined = closed === "DECLINED";
    return { stageKey, label: closed, status: closed, tone: declined ? "bad" : "neutral", done: false,
      title: `The lifecycle is ${closed} at ${stageKey}${who ? ` — attributed to ${who}` : ""}${ev ? ` (${ev})` : ""} (workflow-service's instance status)` };
  }
  if (basis === "NOT_RECORDED" && (status === "SKIPPED" || status === "COMPLETE" || status === "COMPLETED")) {
    const kind = str(st.evidenceKind);
    const behind = [kind, ev].filter(Boolean).join(" ");
    return { stageKey, label: "NOT RECORDED", status: "NOT_RECORDED", tone: "warn", done: false,
      title: `${stageKey} passed without a recorded act${behind ? ` behind ${behind}` : " (the engine retired it behind a later act)"}` };
  }
  if (status === "DECLINED") {
    return { stageKey, label: "DECLINED", status: "DECLINED", tone: "bad", done: false, title: `${stageKey} closed DECLINED${who ? ` — attributed to ${who}` : ""}${ev ? ` (${ev})` : ""}` };
  }
  if (status === "COMPLETE" || status === "COMPLETED") {
    if (basis === "EVIDENCED") {
      return { stageKey, label: `EVIDENCED${who ? ` · attributed to ${who}` : ""}`, status: "EVIDENCED", tone: "ok", done: true,
        title: `${stageKey} closed on the domain act's evidence${ev ? ` (${ev})` : ""}${str(st.completedBy) ? `, recorded by ${st.completedBy}` : ""}` };
    }
    const b = basis || "MANUAL";
    return { stageKey, label: `${b.replace(/_/g, " ")}${str(st.completedBy) ? ` · ${st.completedBy}` : ""}`, status: "COMPLETED", tone: "ok", done: true,
      title: `${stageKey} completed (${basis ? `basis ${basis}` : "basis not recorded — a legacy row"})` };
  }
  if (status === "SKIPPED") return { stageKey, label: "SKIPPED", status: "SKIPPED", tone: "neutral", done: false, title: `${stageKey} was skipped` };
  if (closed && (status === "IN_PROGRESS" || status === "BLOCKED" || status === "PENDING")) {
    return { stageKey, label: `Closed · ${closed}`, status: "CLOSED", tone: "neutral", done: false,
      title: `${stageKey} is not current: the lifecycle is ${closed}` };
  }
  if (status === "IN_PROGRESS" || status === "BLOCKED") {
    return { stageKey, label: status === "BLOCKED" ? "BLOCKED" : "CURRENT", status, tone: status === "BLOCKED" ? "bad" : "info", done: false,
      title: `${stageKey} is ${status.replace(/_/g, " ").toLowerCase()}` };
  }
  return { stageKey, label: status ? status.replace(/_/g, " ") : "NOT STARTED", status: status || "NOT_STARTED", tone: "neutral", done: false, title: `${stageKey}: ${status || "not started"}` };
}
