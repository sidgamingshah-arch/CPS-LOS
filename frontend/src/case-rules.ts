/**
 * case-rules.ts — the case navigator's ONE derivation of stage status, the case pill, case readiness and
 * the next action (docs/CASE-NAV-PLAN.md §5.4, §5.5, §7.1, §7.2, §8; UI contract §17).
 *
 * Pure. It reads only `CaseFacts` — the records that already exist, narrowed by case-state.ts — and never
 * the workflow-engine stage (P0-1b) nor `application.status` alone (CR-01): the deal's stored status is a
 * fact quoted on the header, never the pill. Sanctioned, documentation complete, release recorded,
 * available to draw and drawn are five separate facts and are never merged (CR-01 / CR-05).
 *
 * The decision of record (CR-01, LIFECYCLE-PLAN §2.2): a stored status that reads sanctioned over a latest decision row
 * that is not a sanction is answered by origination's OWN lifecycle verdict, quoted (`standingSanction`), never
 * re-derived here. When it states derivation DERIVED, inSync true and a sanctioned derivedStatus, the sanction of
 * record is that verdict's derivedBasisDecisionId and the latest row reads as a later round (re-route pending, or
 * referred back) on top of it; the next action stays the later round's, because limit release needs the LATEST
 * decision approving (CadService.limitRelease). With no verdict, inSync false or no approving decision, CR-01 stays.
 *
 * Honest states (§5.6): a 404 is "none yet"; any other failure is NOT STATED naming its source — a failed
 * decision read never reads as "not routed". Every BLOCKED quotes the server's own refusal code.
 *
 * DEPENDENCY-FREE BY CONSTRUCTION (contract §17 h): `import type` only — node's selftest
 * (scripts/case-rules-selftest.mjs) loads this file directly, and an extensionless runtime import fails
 * there. Helpers that live in React modules (releasePosture, addedAfterSanction, SIMULATED_SOURCE,
 * sanctionOf) are turned into plain facts by case-state.ts before they reach these rules; the viewer's
 * authority helpers are INJECTED through `Viewer`. `isRouted` / `isSanctioned` live here and
 * case-header.ts re-exports them, so no import site changed.
 *
 * It never writes: the next action names a screen and an owner rule; the server stays the gate.
 */
import type { StageKey } from "./case-stages";

/* ================================================================== facts */

/**
 * A read's outcome. 404 = none yet; skipped = gated off on purpose (not read).
 *
 * From the server case view (GET /decision/api/case/{ref}): a section's NOT_STATED is `failed` with the
 * server's own reason, its NONE is `none` (with the server's reason), and an OK section's `notStated`
 * entries ("field: why") ride on the ok fact — a field the source did not state is never filled in.
 */
export type Fact<T> =
  | { s: "ok"; v: T; notStated?: string[] }
  | { s: "none"; reason?: string }
  | { s: "failed"; error: string }
  | { s: "loading" }
  | { s: "skipped"; why: "PRE_SANCTION" | "NOT_COMMITTEE" | "NOT_PENDING" | "NOT_CONTESTED" };

export type CaseSource =
  | "deal" | "decision" | "summary" | "validity" | "tasks" | "envelope" | "structure" | "counterparty"
  | "documents" | "analysis" | "proposals" | "commentary" | "pricingExceptions" | "round" | "scoringApproval"
  | "cad" | "release" | "drawdowns" | "perfection" | "cpGates" | "covenants" | "schedules" | "mer"
  | "collections" | "ratingReviews" | "structureLock" | "financialsLock" | "lifecycle";

/** What each source is, as the frame's DegradedNotice and a NOT STATED detail name it. */
export const SOURCE_LABEL: Record<CaseSource, string> = {
  deal: "the deal record (origination)", decision: "the credit decision", summary: "the rating, capital and pricing summary",
  validity: "the rating validity", tasks: "the deal's queue items", envelope: "the deal envelope (facilities)",
  structure: "the deal structure", counterparty: "the counterparty record", documents: "the deal's documents",
  analysis: "the spread (financial analysis)", proposals: "the credit proposal versions", commentary: "the proposal commentary",
  pricingExceptions: "the pricing concessions", round: "the committee round", scoringApproval: "the rating approval routing",
  cad: "the CAD case", release: "the limit release status (limit-service)", drawdowns: "the drawdowns",
  perfection: "the security perfection cases", cpGates: "the conditions-precedent gate", covenants: "the covenants of record",
  schedules: "the covenant test schedules", mer: "the MER items", collections: "the collections cases",
  ratingReviews: "the rating reviews",
  structureLock: "the structure lock verdict (origination)", financialsLock: "the financials lock verdict (origination)",
  lifecycle: "the lifecycle verdict (origination)",
};

export type DealFact = { reference: string; status: string | null; counterpartyRef: string | null; counterpartyName: string | null };
export type DecisionFact = {
  id: number | null; status: string | null; outcome: string | null; requiredAuthority: string | null;
  committeeMode: boolean | null; quorumRequired: number | null; requireCoiAttestation: boolean | null;
  routedBy: string | null; decidedBy: string | null; deciderRole: string | null; decidedAt: string | null; createdAt: string | null;
  finalGrade: string | null; decisionMode: string | null; committeeLabel: string | null; ruleApplied: string | null;
  doaPackCode: string | null; doaPackVersion: number | null; approvalGateStageKey: string | null;
  deviations: number | null; conditions: number | null;
  /** routingBasis present (decision V99.1); a legacy row has none. */
  hasRoutingBasis: boolean;
  /** routingBasis.facilityCount — the main-line facilities as routed. */
  facilityCount: number | null;
};
export type RatingFact = {
  id: number | null; finalGrade: string | null; modelGrade: string | null; confirmed: boolean;
  approvalStatus: string | null; requiredAuthority: string | null; overridden: boolean;
};
export type SummaryFact = {
  rating: RatingFact | null;
  capital: { rwa: number | null; capitalRequired: number | null } | null;
  pricing: { raroc: number | null; hurdleRaroc: number | null; belowHurdle: boolean | null } | null;
  /**
   * Set when the source states no capital at all (the case view carries no capital section): `capital` is
   * then null for "not stated", never for "not projected", and this is the reason.
   */
  capitalNotStated?: string;
};
export type ValidityFact = { confirmed: boolean; configured: boolean; dueDate: string | null; expired: boolean };
export type TaskFact = {
  taskRef: string; taskType: string | null; status: string | null; assignee: string | null; createdBy: string | null;
  subjectType: string | null; queueKey: string | null; payload: Record<string, unknown> | null;
  reworkCycle: number | null; dueAt: string | null; slaBreached: boolean | null;
};
export type EnvelopeFact = {
  /** Main-line facilities (sublimits and interchangeable groups sit inside their parent). */
  mainLine: number; facilityRefs: string[];
  totalProposedBasis: string | null; totalProposedReason: string | null; currency: string | null;
};
/** structureType null = a 404 (no specialised structure: STANDARD). */
export type StructureFact = { structureType: string | null };
export type CounterpartyFact = { reference: string; kycStatus: string | null; groupId: number | string | null; verifiedAt: string | null };
export type DocumentsFact = { count: number };
export type AnalysisFact = { periods: number; simulatedCells: number; spreadConfirmed: boolean };
export type ProposalsFact = { count: number; latestVersion: number | null };
export type CommentaryFact = { total: number; byStatus: Record<string, number> };
export type PricingExceptionFact = { id: number; status: string; requiredAuthority: string | null; proposedBy: string | null; approverL1: string | null };
export type RoundFact = { approvals: number; quorum: number; satisfied: boolean | null };
export type ScoringApprovalFact = { requiredAuthority: string | null };
/**
 * One maker of a CAD case as CadService.requireNotAMaker (CadService.java:549-561) defines it — the server's
 * rule, not the case opener: whoever COMPLIED a checklist item (the item's updatedBy), and whoever RAISED a
 * waiver / deviation that was APPROVED (it waived the item). Either may not complete the case or release its
 * limits (403 maker-checker). `item` is the item's description (complied) or its id (#n, waived).
 */
export type CadMakerFact = { actor: string; act: "COMPLIED" | "RAISED_APPROVED_WAIVER"; item: string };
export type CadFact = {
  /** createdBy is who OPENED the case — quoted as a fact; the server's maker rule does not read it (see `makers`). */
  id: number; status: string; createdBy: string | null;
  /** From the case view; null when the view could not be read (viewError says why). */
  mandatoryTotal: number | null; mandatoryResolved: number | null;
  pendingDeviations: { id: number; status: string }[] | null;
  viewError: string | null;
  /**
   * The pending (PENDING_L1 / PENDING_L2) deviations COUNTED by the source when it does not list them (the
   * case view's cad.latest.pendingDeviations): `pendingDeviations` is then null and no id is invented.
   */
  pendingDeviationCount?: number | null;
  /**
   * The case's makers (CadMakerFact), read from the CAD case view's items (COMPLIED + updatedBy) and deviations
   * (APPROVED + raisedBy). null / absent = the source does not list them (the server case view counts the items
   * but names no complier): no maker SoD hint is then shown and the owner text says so — the server refuses a maker.
   */
  makers?: CadMakerFact[] | null;
};
export type ReleasePostureFact = "UNKNOWN" | "NO_TREE" | "REQUIRED_AWAITING" | "REQUIRED_RELEASED" | "NOT_REQUIRED";
export type ReleaseFact = {
  posture: ReleasePostureFact; totalNodes: number; active: number; awaitingRelease: number; releasedBy: string[];
  /** releaseMeaning() of LimitReleaseStatus.tsx, quoted. */
  meaning: string;
};
export type DrawdownFact = {
  id: number; drawdownNo: number | null; status: string; facilityRef: string | null; amount: number | null; currency: string | null;
  requestedBy: string | null; authorizedBy: string | null; milestoneSequence: number | null;
  /** Fields the source did not state for this drawdown ("authorizedBy: why"): a null there is "not stated", not "nobody". */
  notStated?: string[];
};
export type PerfectionFact = { total: number; byStatus: Record<string, number> };
export type CpGateFact = {
  facilityRef: string; canDrawdown: boolean | null; mandatoryOpen: number | null; mandatoryTotal: number | null; blockers: { code: string; title: string }[];
  /** The blockers COUNTED by the source when it does not list their codes (the case view's cpGates.gates[].blockerCount). */
  blockerCount?: number | null;
};
export type CpGatesFact = { gates: CpGateFact[]; notRead: number; failed: { facilityRef: string; error: string }[] };
export type CovenantsFact = {
  count: number; addedAfterSanction: number; changedAfterSanction: number;
  /** Why added / changed after sanction could not be compared (no approving decision of record, history unread): the two counts are then 0 by absence, not by comparison. */
  afterSanctionNotStated?: string;
  /** The covenant ids the source compared as added / changed after the approving decision of record (the case view). */
  addedIds?: number[]; changedIds?: number[];
};
export type ScheduleFact = { id: number; status: string; dueDate: string | null };
export type MerFact = { id: number; status: string; owner: string | null; itemType: string | null; dueDate: string | null };
export type CollectionsFact = { id: number; status: string; assignedTo: string | null };
export type RatingReviewFact = { id: number; status: string; dueDate: string | null };

/**
 * Origination's OWN verdict of one of the deal's two write locks (GET /origination/api/applications/{ref}/locks,
 * quoted by the case view's deal section as structureLock / financialsLock / lockReasons / lockBasis): whether a
 * structure (facility / collateral / sublimit) or financials (spread, override, doc-intel population) write would
 * be refused NOW, in the write guards' own words. Never re-derived here.
 */
export type LockFact = {
  locked: boolean;
  /** The guards' own refusal texts for THIS lock (a FINANCIALS_LOCKED reason is the financials lock's; every other is the structure lock's). */
  reasons: string[];
  /** OPEN · STATUS · DECISION · STATUS_AND_DECISION (LockVerdict.basis). */
  basis: string | null;
};

/**
 * Origination's OWN lifecycle verdict (GET /origination/api/applications/{ref}/lifecycle, quoted verbatim by the case
 * view's `lifecycle` section): the stored status beside the status the decision of record derives, by origination's
 * `StatusOfRecord.derive` over the WHOLE decision history (a later re-route or REFER never lifts a binding decision).
 * Quoted, never re-derived here: the rules only read whether it STATES a sanction of record (`standingSanction`).
 */
export type LifecycleFact = {
  status: string | null; statusBasis: string | null; derivedStatus: string | null; derivedBasisDecisionId: number | null;
  /** DERIVED · NO_DECISION · or the refusal code the history gave (UNRECOGNISED_DECISION / DECIDER_NOT_HUMAN). */
  derivation: string | null; derivationReason: string | null; inSync: boolean | null;
};

/**
 * A list the source COUNTED by status but did not list row by row (the case view counts covenant schedules,
 * collections cases and rating reviews, and quotes only the latest drawdown). The rules count from it and
 * never invent a row; absent when the list fact holds every row (the per-endpoint reads).
 */
export type TallyFact = { total: number; byStatus: Record<string, number>; listed: string };
export type CountedSource = "schedules" | "collections" | "ratingReviews" | "drawdowns" | "mer";

/** How the facts were read: ONE case-view read, or the per-endpoint reads (the fallback), with why. */
export type CaseReadPath = { kind: "CASE_VIEW" | "FAN_OUT"; text: string };

/**
 * Every fact the case state reads (§5.2). Shaped so a server CaseView (§13) can fill it 1:1 — case-view-facts.ts
 * does, from GET /decision/api/case/{ref}; the optional additions below are what that read carries beyond (locks)
 * or below (counts instead of rows) the per-endpoint reads.
 */
export type CaseFacts = {
  ref: string;
  deal: Fact<DealFact>;
  decision: Fact<DecisionFact>;
  summary: Fact<SummaryFact>;
  validity: Fact<ValidityFact>;
  tasks: Fact<TaskFact[]>;
  envelope: Fact<EnvelopeFact>;
  structure: Fact<StructureFact>;
  counterparty: Fact<CounterpartyFact>;
  documents: Fact<DocumentsFact>;
  analysis: Fact<AnalysisFact>;
  proposals: Fact<ProposalsFact>;
  commentary: Fact<CommentaryFact>;
  pricingExceptions: Fact<PricingExceptionFact[]>;
  round: Fact<RoundFact>;
  scoringApproval: Fact<ScoringApprovalFact>;
  cad: Fact<CadFact>;
  release: Fact<ReleaseFact>;
  drawdowns: Fact<DrawdownFact[]>;
  perfection: Fact<PerfectionFact>;
  cpGates: Fact<CpGatesFact>;
  covenants: Fact<CovenantsFact>;
  schedules: Fact<ScheduleFact[]>;
  mer: Fact<MerFact[]>;
  collections: Fact<CollectionsFact[]>;
  ratingReviews: Fact<RatingReviewFact[]>;
  /** Origination's structure lock verdict (the case view); absent on the per-endpoint path, which does not read it. */
  structureLock?: Fact<LockFact>;
  /** Origination's financials lock verdict (the case view); absent on the per-endpoint path. */
  financialsLock?: Fact<LockFact>;
  /**
   * Origination's lifecycle verdict (the case view's `lifecycle` section; on the per-endpoint path GET
   * /origination/api/applications/{ref}/lifecycle). Both paths read it only where it can change the case
   * (`lifecycleNeeded`: the stored status reads sanctioned while the latest decision row is not a sanction), and
   * state it skipped NOT_CONTESTED otherwise. Absent = not read (a sanctioned status then stays CR-01).
   */
  lifecycle?: Fact<LifecycleFact>;
  /** Per source: the counts the source stated where its list fact holds fewer rows (the case view). */
  counted?: Partial<Record<CountedSource, TallyFact>>;
  /** Which read path produced these facts (named on the stage summary strip's "Derived from" line). */
  via?: CaseReadPath;
};

const PRE: Fact<never> = { s: "skipped", why: "PRE_SANCTION" };
/** Every fact unread (skipped / loading), for a caller that fills only some — the selftest's base. */
export function emptyFacts(ref: string): CaseFacts {
  return {
    ref, deal: { s: "loading" }, decision: { s: "none" }, summary: { s: "none" }, validity: { s: "none" }, tasks: { s: "ok", v: [] },
    envelope: { s: "none" }, structure: { s: "none" }, counterparty: { s: "none" }, documents: { s: "ok", v: { count: 0 } },
    analysis: { s: "none" }, proposals: { s: "ok", v: { count: 0, latestVersion: null } }, commentary: { s: "ok", v: { total: 0, byStatus: {} } },
    pricingExceptions: { s: "ok", v: [] }, round: { s: "skipped", why: "NOT_COMMITTEE" }, scoringApproval: { s: "skipped", why: "NOT_PENDING" },
    cad: PRE, release: PRE, drawdowns: PRE, perfection: PRE, cpGates: PRE, covenants: PRE, schedules: PRE, mer: PRE,
    collections: PRE, ratingReviews: PRE,
  };
}

/* ================================================================== shared predicates */

const up = (v: unknown) => String(v ?? "").trim().toUpperCase();
const ok = <T,>(f: Fact<T> | undefined): T | null => (f && f.s === "ok" ? f.v : null);
const failed = (f: Fact<unknown> | undefined): f is { s: "failed"; error: string } => !!f && f.s === "failed";
const loading = (f: Fact<unknown> | undefined) => !!f && f.s === "loading";
const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const human = (s: string | null | undefined) => String(s ?? "").replace(/_/g, " ").trim();
const dateOf = (iso: string | null | undefined) => (iso ? String(iso).slice(0, 10) : "date not stated");

/** Deal statuses that count as sanctioned (screens.ts SANCTIONED_STATUSES, duplicated: this file has no runtime import). */
export const SANCTIONED_DEAL_STATUSES: ReadonlySet<string> = new Set(["APPROVED", "CONDITIONALLY_APPROVED", "DISBURSED"]);
/** The stage order (asserted equal to case-stages STAGES by the selftest). */
export const STAGE_ORDER: readonly StageKey[] = ["request", "evidence", "review", "release", "monitoring"];
export const STAGE_LABELS: Record<StageKey, string> = {
  request: "Request & structure", evidence: "Evidence & appraisal", review: "Review & sanction",
  release: "Documentation & release", monitoring: "Monitoring",
};
/** Who works a stage when no next action names a more specific owner (status-only stages, §4). */
export const STAGE_OWNER: Record<StageKey, string> = {
  request: "Relationship manager", evidence: "Credit analyst", review: "the DoA authority",
  release: "CAD operations", monitoring: "Relationship manager / portfolio monitoring",
};

/** A decision that has been routed (PENDING_APPROVAL or DECIDED) — what "routed" means on the header. */
export const isRouted = <T extends { status?: string | null }>(d: T | null | undefined): d is T => !!d && !!d.status;
/** DECIDED with an approving outcome — a sanction (CAD and limit release require exactly this). */
export const isSanctioned = (d: { status?: string | null; outcome?: string | null } | null | undefined): boolean =>
  !!d && up(d.status) === "DECIDED" && (up(d.outcome) === "APPROVE" || up(d.outcome) === "CONDITIONAL_APPROVE");

/** "Post-sanction" (§5.2): an approving DECIDED decision, OR a stored deal status in SANCTIONED (CR-01: still read and shown). */
export function isPostSanction(decision: { status?: string | null; outcome?: string | null } | null | undefined,
                               dealStatus: string | null | undefined): boolean {
  return isSanctioned(decision) || SANCTIONED_DEAL_STATUSES.has(up(dealStatus));
}

/**
 * Whether the lifecycle verdict is needed — CR-01's question: the stored deal status reads sanctioned while the latest
 * decision row is not a sanction. That is a contradiction, unless origination's lifecycle verdict states that the
 * sanction of record is an EARLIER approving decision a later round did not lift. Both read paths gate the read on this.
 */
export function lifecycleNeeded(decision: { status?: string | null; outcome?: string | null } | null | undefined,
                                dealStatus: string | null | undefined): boolean {
  return SANCTIONED_DEAL_STATUSES.has(up(dealStatus)) && !isSanctioned(decision);
}

/** The statuses origination derives from an approving decision of record (StatusOfRecord: APPROVE / CONDITIONAL_APPROVE). */
const SANCTION_STATUSES: ReadonlySet<string> = new Set(["APPROVED", "CONDITIONALLY_APPROVED"]);

/** The sanction of record origination's lifecycle verdict STATES (its decision id and derived status). */
export type StandingSanction = { decisionId: number; status: string };

/**
 * The sanction of record as origination's lifecycle verdict STATES it — derivation DERIVED, inSync true, a sanctioned
 * derivedStatus and the decision it was derived from (derivedBasisDecisionId) — or null. Quoted, never re-derived:
 * the verdict is the server's own rule over the whole decision history (LIFECYCLE-PLAN §2.2).
 */
export function standingSanction(f: Fact<LifecycleFact> | undefined): StandingSanction | null {
  const v = ok(f);
  if (!v || up(v.derivation) !== "DERIVED" || v.inSync !== true || !SANCTION_STATUSES.has(up(v.derivedStatus))) return null;
  return v.derivedBasisDecisionId != null ? { decisionId: v.derivedBasisDecisionId, status: up(v.derivedStatus) } : null;
}

/** Why the lifecycle verdict states no sanction of record (CR-01's reason), in the verdict's own terms. */
function noStandingReason(f: Fact<LifecycleFact> | undefined): string {
  if (!f || f.s === "skipped") return "origination's lifecycle verdict was not read";
  if (f.s === "failed") return `origination's lifecycle verdict could not be read (${f.error})`;
  if (f.s === "none") return `origination states no lifecycle verdict${f.reason ? ` (${f.reason})` : ""}`;
  if (f.s !== "ok") return "origination's lifecycle verdict is still being read";
  const v = f.v;
  if (up(v.derivation) !== "DERIVED") {
    return `origination's lifecycle verdict derives no status from the decision history (${human(v.derivation) || "derivation not stated"}${v.derivationReason ? `: ${v.derivationReason}` : ""})`;
  }
  if (!SANCTION_STATUSES.has(up(v.derivedStatus))) {
    return `origination's lifecycle verdict derives ${human(v.derivedStatus) || "no status"}${v.derivedBasisDecisionId != null ? ` from decision #${v.derivedBasisDecisionId}` : ""} — no approving decision of record`;
  }
  if (v.inSync !== true) return `origination's lifecycle verdict reads the stored status out of sync with the decision of record (inSync ${v.inSync === false ? "false" : "not stated"})`;
  return "origination's lifecycle verdict names no decision of record";
}

/** Resolved checklist item states (ChecklistItem.java:39-42). */
export const CAD_RESOLVED: ReadonlySet<string> = new Set(["COMPLIED", "WAIVED"]);
/** Open CAD statuses (CadCase.java:44). */
export const CAD_OPEN: ReadonlySet<string> = new Set(["CHECKLIST", "IN_PROGRESS", "DEVIATION"]);
const DEV_PENDING: ReadonlySet<string> = new Set(["PENDING_L1", "PENDING_L2"]);
const COLL_OPEN: ReadonlySet<string> = new Set(["OPEN", "RESTRUCTURED", "LEGAL"]);
const SCHED_ATTN: ReadonlySet<string> = new Set(["BREACHED", "OVERDUE"]);
const MER_ATTN: ReadonlySet<string> = new Set(["OVERDUE", "ESCALATED"]);
const MER_OPEN: ReadonlySet<string> = new Set(["OPEN", "SUBMITTED", "OVERDUE", "ESCALATED"]);
const RREV_ATTN: ReadonlySet<string> = new Set(["OVERDUE", "ESCALATED"]);
const RREV_OPEN: ReadonlySet<string> = new Set(["DUE", "OVERDUE", "ESCALATED"]);
const TASK_OPEN: ReadonlySet<string> = new Set(["OPEN", "ASSIGNED"]);
const RELEASED_DD: ReadonlySet<string> = new Set(["RELEASED"]);

/** The source's own "field: why" entry for a field of an ok fact it did not state (the case view's notStated), or null. */
export function gapOf(fact: Fact<unknown> | undefined, field: string): string | null {
  if (!fact || fact.s !== "ok" || !fact.notStated) return null;
  return fact.notStated.find((x) => x === field || x.startsWith(`${field}:`)) ?? null;
}
type StatusRow = { status: string | null };
const rowsOf = (f: CaseFacts, src: CountedSource): StatusRow[] => (ok(f[src] as Fact<StatusRow[]>) ?? []) as StatusRow[];
/** Rows of `src` whose status is in `set` that its list fact actually holds. */
function listedIn(f: CaseFacts, src: CountedSource, set: ReadonlySet<string>): number {
  return rowsOf(f, src).filter((x) => set.has(up(x.status))).length;
}
/**
 * How many rows of `src` have a status in `set`: the source's own counts when it counted rather than listed
 * them (f.counted), else its list's rows. Never more than the source stated.
 */
export function countIn(f: CaseFacts, src: CountedSource, set: ReadonlySet<string>): number {
  const t = f.counted?.[src];
  if (!t) return listedIn(f, src, set);
  return Object.entries(t.byStatus).reduce((a, [k, n]) => a + (set.has(up(k)) && typeof n === "number" ? n : 0), 0);
}
/** How many rows `src` has in all (its counts' total when counted, else its list's length). */
export function totalIn(f: CaseFacts, src: CountedSource): number {
  const t = f.counted?.[src];
  return t ? t.total : rowsOf(f, src).length;
}
/** Pending CAD deviations: the listed ones, else the source's count, else 0 (an unread list states none). */
function pendingDevCount(cad: CadFact): number {
  return cad.pendingDeviations ? cad.pendingDeviations.length : cad.pendingDeviationCount ?? 0;
}
/** The refusal code a guard's text opens with ("STRUCTURE_LOCKED: …" → STRUCTURE_LOCKED), or null. */
function codeOf(reason: string | null | undefined): string | null {
  const m = /^([A-Z][A-Z0-9_]{3,}):/.exec(String(reason ?? ""));
  return m ? m[1] : null;
}
/**
 * The refusal code to lead a quoted reason with — or null when the reason already names it, so a renderer
 * never doubles it ("STRUCTURE_LOCKED: Structure locked after routing — STRUCTURE_LOCKED: …"). Every place
 * that shows a stage `code` beside its `detail`, or a readiness `code` beside its `reason`, goes through this.
 */
export function codeLead(code: string | null | undefined, text: string | null | undefined): string | null {
  const c = String(code ?? "").trim();
  if (!c) return null;
  return String(text ?? "").includes(c) ? null : c;
}
/**
 * The reason a lock quotes. Origination lists each lock's reasons status half first, then decision half
 * (LockVerdict.reasons): a routed deal under a DECISION basis quotes the decision half (the last); otherwise
 * the one opening with the lock's code (`prefer`), else the first.
 */
function lockReason(l: LockFact, prefer: string, routed = false): string {
  if (routed && /DECISION/.test(up(l.basis)) && l.reasons.length) return l.reasons[l.reasons.length - 1];
  return l.reasons.find((r) => codeOf(r) === prefer) ?? l.reasons[0] ?? "origination states no reason";
}

/* ================================================================== stage state (§5.4) */

export type StageStatus = "DONE" | "IN_PROGRESS" | "BLOCKED" | "NOT_STARTED" | "CLOSED" | "NOT_APPLICABLE" | "NOT_STATED" | "LOADING";
/** The data-status vocabulary the sweep (C3) accepts. */
export const STAGE_STATUSES: readonly StageStatus[] = ["DONE", "IN_PROGRESS", "BLOCKED", "NOT_STARTED", "CLOSED", "NOT_APPLICABLE", "NOT_STATED", "LOADING"];
export type Tone = "ok" | "warn" | "bad" | "info" | "neutral";
export const STAGE_TONE: Record<StageStatus, Tone> = {
  DONE: "ok", IN_PROGRESS: "info", BLOCKED: "bad", NOT_STARTED: "neutral", CLOSED: "neutral",
  NOT_APPLICABLE: "neutral", NOT_STATED: "neutral", LOADING: "neutral",
};

export type StageState = {
  key: StageKey; status: StageStatus;
  /** The word shown (DONE · LOCKED, SANCTIONED, OPENS AFTER SANCTION, ATTENTION · 2 OVERDUE …). */
  label: string;
  /** One sentence: why, quoted from the record (counts and ids here are withheld when out of scope). */
  detail: string;
  /** The server's refusal code a BLOCKED quotes. */
  code?: string;
  /** The role a stage waits on, when the record states one. */
  waitingOn?: string;
  /** The sources this status was derived from (or failed on). */
  sources: CaseSource[];
};

export type PillState =
  | "NOT_STATED" | "WITHDRAWN" | "DECLINED" | "REFERRED_BACK" | "DRAWN" | "RELEASED_NOT_DRAWN" | "RELEASE_AWAITING"
  | "RELEASE_NO_TREE" | "DOCS_COMPLETE" | "SANCTIONED_DOCS_PENDING" | "AWAITING_DECISION" | "REVIEW" | "READY_FOR_REVIEW"
  | "APPRAISAL" | "PREPARATION" | "LOADING";
export type Pill = { state: PillState; label: string; tone: Tone; title: string };

export type ReadinessKey = "request" | "evidence" | "sanction" | "release";
export type ReadinessState = "MET" | "NOT_MET" | "BLOCKED" | "NOT_APPLICABLE" | "NOT_STATED" | "LOADING";
export type ReadinessFact = { k: string; v: string; source: CaseSource | "rule"; note?: string };
export type ReadinessRow = {
  key: ReadinessKey; stage: StageKey; label: string; state: ReadinessState; reason: string; code?: string;
  facts: ReadinessFact[];
};
export const READINESS_LABELS: Record<ReadinessKey, string> = {
  request: "Request definition", evidence: "Financial verification", sanction: "Sanction", release: "Facility release",
};
export const READINESS_STAGE: Record<ReadinessKey, StageKey> = { request: "request", evidence: "evidence", sanction: "review", release: "release" };

export type CaseState = {
  stages: StageState[];
  active: StageKey;
  pill: Pill;
  readiness: ReadinessRow[];
  /**
   * "credit decision #12 PENDING_APPROVAL · rating #7 CONFIRMED · CAD case #3 CHECKLIST" — each entry tagged with the
   * stage whose record it names, so an out-of-scope stage's record ids are never shown (§4).
   */
  derivedFrom: { stage: StageKey; text: string }[];
  /** Sources whose read failed (each named in the frame's DegradedNotice). */
  failed: { source: CaseSource; error: string }[];
  /**
   * CR-01: the stored deal status reads sanctioned, the latest decision row is not a sanction, and origination's
   * lifecycle verdict states no sanction of record (none read, inSync false, or no approving decision derived).
   */
  contradiction: string | null;
  /**
   * The sanction of record origination's lifecycle verdict states, when the latest decision row is a LATER round on
   * top of it (a re-route pending, or a REFER): the review is then sanctioned, quoting this decision id.
   */
  standing: StandingSanction | null;
};

const st = (key: StageKey, status: StageStatus, label: string, detail: string, sources: CaseSource[], extra: Partial<StageState> = {}): StageState =>
  ({ key, status, label, detail, sources, ...extra });
const notStated = (key: StageKey, sources: CaseSource[], f: CaseFacts): StageState => {
  const which = sources.filter((s) => failed(f[s as keyof CaseFacts] as Fact<unknown>));
  return st(key, "NOT_STATED", "NOT STATED",
    `Not stated: ${(which.length ? which : sources).map((s) => SOURCE_LABEL[s]).join(", ")} could not be read.`, which.length ? which : sources);
};

function authorityText(a: string | null | undefined) { return human(a) || "the routed authority"; }

function stage1(f: CaseFacts, d: DecisionFact | null): StageState {
  if (failed(f.decision)) return notStated("request", ["decision"], f);
  if (loading(f.decision)) return st("request", "LOADING", "READING", "Reading the case", ["decision"]);
  // Origination's own structure lock verdict (the case view). Absent on the per-endpoint path, where the lock
  // is the routing rule; failed, the routing rule still stands and the gap is named.
  const lk = ok(f.structureLock);
  const lockGap = failed(f.structureLock) ? ` The structure lock verdict is not stated: ${f.structureLock.error}.` : "";
  const lockSrc: CaseSource[] = f.structureLock ? ["structureLock"] : [];
  const routed = !!d && isRouted(d);
  const n = d?.facilityCount ?? null;
  const asRouted = !routed ? "" : n == null
    ? "; the decision states no facility count (a legacy row)"
    : n === 0 ? "; routed with no proposed facility (the requested amount)" : `; ${plural(n, "main-line facility", "main-line facilities")} as routed`;
  if (routed && (!lk || lk.locked)) {
    const reason = lk ? lockReason(lk, "STRUCTURE_LOCKED", true) : null;
    return st("request", "DONE", "DONE · LOCKED",
      `${reason ? `Structure locked after routing — ${reason}` : "Routed for approval: the structure locked with routing (STRUCTURE_LOCKED after routing)"}${asRouted}.${lockGap}`,
      ["decision", ...lockSrc], { code: codeOf(reason) ?? "STRUCTURE_LOCKED" });
  }
  if (routed && lk && !lk.locked) {
    // Routed, yet origination states the structure open again (a DECIDED REFER does not lock): rework is allowed.
    return st("request", "DONE", "DONE",
      `Structure open again: origination's lock verdict reads ${human(lk.basis) || "OPEN"} after decision #${d!.id ?? "—"} ${human(d!.status)}${d!.outcome ? ` ${human(d!.outcome)}` : ""}${asRouted} — rework, then re-route.`,
      ["decision", "structureLock"]);
  }
  const base = stage1Envelope(f);
  if (!lk?.locked) return lockGap ? { ...base, detail: `${base.detail}${lockGap}` } : base;
  // Not routed, yet a structure write is refused now (the deal's status is past PRICING): quoted, never assumed.
  const reason = lockReason(lk, "STRUCTURE_LOCKED");
  const code = codeOf(reason) ?? "STRUCTURE_LOCKED";
  if (base.status === "DONE") return { ...base, label: "DONE · LOCKED", detail: `${base.detail} Structure locked — ${reason}`, code, sources: [...base.sources, "structureLock"] };
  if (base.status === "IN_PROGRESS") {
    return st("request", "BLOCKED", "BLOCKED", `No proposed facility, and a structure write is refused now — ${reason}`, [...base.sources, "structureLock"], { code });
  }
  return { ...base, detail: `${base.detail} Structure locked — ${reason}`, sources: [...base.sources, "structureLock"] };
}

/** Stage 1 from the deal envelope (not routed, or the per-endpoint path's routed-legacy fall-through). */
function stage1Envelope(f: CaseFacts): StageState {
  if (failed(f.envelope)) return notStated("request", ["envelope"], f);
  const env = ok(f.envelope);
  if (!env) return st("request", "LOADING", "READING", "Reading the case", ["envelope"]);
  if (env.mainLine === 0) {
    return st("request", "IN_PROGRESS", "IN PROGRESS", "No proposed facility yet: routing would count the requested amount.", ["envelope"]);
  }
  const basis = up(env.totalProposedBasis);
  if (basis === "FX_UNAVAILABLE") {
    return st("request", "BLOCKED", "BLOCKED",
      `FX_UNAVAILABLE: a conversion rate is unknown, so routing refuses the deal (409)${env.totalProposedReason ? ` — ${env.totalProposedReason}` : ""}.`,
      ["envelope"], { code: "FX_UNAVAILABLE" });
  }
  if (basis === "SINGLE_CURRENCY" || basis === "FX_CONVERTED") {
    return st("request", "DONE", "DONE", `${plural(env.mainLine, "main-line facility", "main-line facilities")} proposed; the proposed total is stated (${human(basis)}).`, ["envelope"]);
  }
  return st("request", "NOT_STATED", "NOT STATED", "Not stated: the deal envelope states no basis for the proposed total.", ["envelope"]);
}

function stage2(f: CaseFacts, d: DecisionFact | null): StageState {
  if (failed(f.decision)) return notStated("evidence", ["decision"], f);
  if (failed(f.analysis) || failed(f.summary)) return notStated("evidence", ["analysis", "summary"], f);
  if (loading(f.decision) || loading(f.analysis) || loading(f.summary)) return st("evidence", "LOADING", "READING", "Reading the case", ["analysis", "summary"]);
  const sum = ok(f.summary);
  const priced = !!sum?.pricing;
  // Origination's own financials lock verdict (the case view); absent on the per-endpoint path (the routing rule).
  const fl = ok(f.financialsLock);
  const lockGap = failed(f.financialsLock) ? ` The financials lock verdict is not stated: ${f.financialsLock.error}.` : "";
  const routed = !!d && isRouted(d);
  if (routed && (!fl || fl.locked)) {
    const reason = fl ? lockReason(fl, "FINANCIALS_LOCKED", true) : null;
    return st("evidence", "DONE", "DONE · LOCKED",
      `${reason ? `Financials locked — ${reason}` : "The financials of record locked with routing (FINANCIALS_LOCKED once past PRICING or routed)"}${priced ? "" : "; no pricing of record — pricing is not a routing precondition"}.${lockGap}`,
      ["decision", "analysis", "summary", ...(f.financialsLock ? ["financialsLock" as CaseSource] : [])], { code: codeOf(reason) ?? "FINANCIALS_LOCKED" });
  }
  // Not routed — or routed while origination states the financials open again (a DECIDED REFER): the record decides.
  const base = stage2Work(f);
  if (!fl?.locked) return lockGap ? { ...base, detail: `${base.detail}${lockGap}` } : base;
  const reason = lockReason(fl, "FINANCIALS_LOCKED");
  return base.status === "DONE"
    ? { ...base, label: "DONE · LOCKED", detail: `${base.detail} Financials locked — ${reason}`, code: codeOf(reason) ?? "FINANCIALS_LOCKED", sources: [...base.sources, "financialsLock"] }
    : { ...base, detail: `${base.detail} Financials locked — ${reason}`, sources: [...base.sources, "financialsLock"] };
}

/** Stage 2 from the spread, rating, capital and pricing records (an open financials lock). */
function stage2Work(f: CaseFacts): StageState {
  const ana = ok(f.analysis);
  const sum = ok(f.summary);
  const rating = sum?.rating ?? null;
  const priced = !!sum?.pricing;
  const periods = ana?.periods ?? 0;
  const docs = ok(f.documents)?.count ?? 0;
  if (ana && ana.simulatedCells > 0 && !ana.spreadConfirmed) {
    return st("evidence", "BLOCKED", "BLOCKED",
      `SIMULATED_SPREAD: a spread holding a SIMULATED cell can never be confirmed (${plural(ana.simulatedCells, "simulated cell")}).`,
      ["analysis"], { code: "SIMULATED_SPREAD" });
  }
  if (ana?.spreadConfirmed && rating?.confirmed && priced) {
    return st("evidence", "DONE", "DONE", "Spread confirmed, rating confirmed and priced of record.", ["analysis", "summary"]);
  }
  if (docs === 0 && periods === 0 && !rating) {
    return st("evidence", "NOT_STARTED", "NOT STARTED", "No document, no spread period and no rating yet.", ["documents", "analysis", "summary"]);
  }
  let detail: string;
  let waitingOn: string | undefined;
  if (periods === 0) detail = docs === 0 ? "No document attached and no spread period yet." : `${plural(docs, "document")} attached; no spread period yet.`;
  else if (!ana?.spreadConfirmed) detail = `Spread of ${plural(periods, "period")} not confirmed: routing refuses an unconfirmed spread (SPREAD_NOT_CONFIRMED).`;
  else if (!rating) detail = "Spread confirmed; not rated yet.";
  else if (!rating.confirmed) {
    const pending = up(rating.approvalStatus) === "PENDING_APPROVAL";
    detail = pending
      ? `Rating ${rating.finalGrade ?? "—"} pending approval${rating.requiredAuthority ? ` at ${human(rating.requiredAuthority)}` : ""}; routing refuses an unconfirmed rating.`
      : `Rating ${rating.finalGrade ?? "—"} not confirmed: routing refuses an unconfirmed rating.`;
    if (pending && rating.requiredAuthority) waitingOn = human(rating.requiredAuthority);
  } else if (!sum?.capital && sum?.capitalNotStated) detail = `Rating confirmed; not priced yet. Whether capital is projected is not stated (${sum.capitalNotStated}).`;
  else if (!sum?.capital) detail = "Rating confirmed; no capital projection yet.";
  else detail = "Capital projected; not priced yet.";
  return st("evidence", "IN_PROGRESS", waitingOn ? `IN PROGRESS · WAITING ON ${waitingOn.toUpperCase()}` : "IN PROGRESS", detail,
    ["documents", "analysis", "summary"], waitingOn ? { waitingOn } : {});
}

/** A later round on top of the sanction of record (the latest decision row), in one clause. */
function laterRoundText(d: DecisionFact | null): string {
  if (!d || !isRouted(d)) return "the latest decision row is not stated";
  if (up(d.status) === "PENDING_APPROVAL") return `a later round, decision #${d.id ?? "—"}, is pending approval at ${authorityText(d.requiredAuthority)}`;
  if (up(d.status) === "DECIDED" && up(d.outcome) === "REFER") return `a later round, decision #${d.id ?? "—"}, was referred back on ${dateOf(d.decidedAt)}`;
  return `the latest decision, #${d.id ?? "—"}, reads ${human(d.status)} ${human(d.outcome)}`.trim();
}

/** The release stage summary's "Sanctioned" line when a sanction of record stands under a later round (#301). */
export type StandingSanctionLine = { state: "MET"; chipLabel: string; text: string; note: string };

/**
 * The Sanction-to-draw "Sanctioned" line over a standing sanction (#301): origination's lifecycle verdict states the
 * sanction of record (an earlier approving decision) and the latest decision row is a later round on top of it. The
 * condition is MET — the same verdict the review stage reads DONE on — quoting the sanction of record, naming the later
 * round, and stating that limit release still waits for the LATEST decision approving (CadService.limitRelease keys on
 * the latest row: NO_APPROVED_DECISION). Null when no sanction of record stands (the latest row's own line applies).
 */
export function standingSanctionLine(standing: StandingSanction | null | undefined, d: DecisionFact | null): StandingSanctionLine | null {
  if (!standing) return null;
  return {
    state: "MET",
    chipLabel: `SANCTIONED · ${human(standing.status)} · #${standing.decisionId}`,
    text: `Sanction of record: credit decision #${standing.decisionId} · ${human(standing.status)} (origination's lifecycle verdict — derived from the whole decision history, in sync); ${laterRoundText(d)} — it does not lift the sanction of record. Limit release waits for the latest decision approving: CAD limit release refuses NO_APPROVED_DECISION while the latest decision row is not DECIDED APPROVE / CONDITIONAL_APPROVE.`,
    note: "the sanction of record is origination's lifecycle verdict, quoted; the latest decision row is a later round",
  };
}

function stage3(f: CaseFacts, d: DecisionFact | null, contradiction: string | null, standing: StandingSanction | null = null): StageState {
  if (failed(f.decision)) return notStated("review", ["decision"], f);
  if (loading(f.decision)) return st("review", "LOADING", "READING", "Reading the case", ["decision"]);
  if (contradiction) return st("review", "NOT_STATED", "NOT STATED", contradiction, ["deal", "decision", "lifecycle"]);
  if (standing) {
    // The sanction of record is the one origination's lifecycle verdict states (an earlier approving decision); the
    // latest row is a later round on top of it, which does not lift it (StatusOfRecord.derive; the locks' own rule).
    const later = !d || !isRouted(d) ? "" : up(d.status) === "PENDING_APPROVAL" ? " · LATER ROUND PENDING"
      : up(d.outcome) === "REFER" ? " · LATER ROUND REFERRED BACK" : " · LATER ROUND";
    return st("review", "DONE", `SANCTIONED${later}`,
      `Sanction of record: credit decision #${standing.decisionId} (${human(standing.status)}, origination's lifecycle verdict — derived from the whole decision history, in sync); ${laterRoundText(d)} — it does not lift the sanction of record.`,
      ["decision", "lifecycle"]);
  }
  if (!d || !isRouted(d)) {
    const props = ok(f.proposals), comm = ok(f.commentary);
    const shown = (props?.count ?? 0) + (comm?.total ?? 0);
    if (shown === 0 && (failed(f.proposals) || failed(f.commentary))) return notStated("review", ["proposals", "commentary"], f);
    if (shown === 0) return st("review", "NOT_STARTED", "NOT STARTED", "No credit proposal, no commentary and no routed decision yet.", ["decision", "proposals", "commentary"]);
    const parts = [props?.count ? `credit proposal v${props.latestVersion ?? props.count}` : null, comm?.total ? plural(comm.total, "commentary section") : null].filter(Boolean);
    return st("review", "IN_PROGRESS", "IN PROGRESS", `${parts.join(" · ")}; not routed yet.`, ["decision", "proposals", "commentary"]);
  }
  const status = up(d.status), outcome = up(d.outcome);
  if (status === "PENDING_APPROVAL") {
    const who = authorityText(d.requiredAuthority);
    const r = ok(f.round);
    const tally = d.committeeMode && r && r.quorum > 0 ? ` · ${r.approvals} of ${r.quorum} approving` : "";
    return st("review", "IN_PROGRESS", `IN PROGRESS · WAITING ON ${who.toUpperCase()}`,
      `Decision #${d.id ?? "—"} pending approval at ${who}${d.committeeMode ? " (committee)" : ""}${tally}.`, ["decision", ...(r ? ["round" as CaseSource] : [])],
      { waitingOn: who });
  }
  if (status === "DECIDED" && outcome === "REFER") {
    return st("review", "BLOCKED", "BLOCKED · REFERRED BACK",
      `Referred back on ${dateOf(d.decidedAt)} — rework, then re-route (a new credit decision).`, ["decision"], { code: "REFER" });
  }
  if (status === "DECIDED" && outcome === "DECLINE") {
    return st("review", "CLOSED", "DECLINED", `Declined on ${dateOf(d.decidedAt)} at ${authorityText(d.requiredAuthority)}.`, ["decision"]);
  }
  if (isSanctioned(d)) {
    const mode = d.decisionMode ? human(d.decisionMode) : "LEGACY · SINGLE SIGNATORY";
    return st("review", "DONE", "SANCTIONED",
      `${authorityText(d.requiredAuthority)} · ${mode} · ${dateOf(d.decidedAt)} · grade ${d.finalGrade ?? "not stated"}.`, ["decision"]);
  }
  return st("review", "NOT_STATED", "NOT STATED", `Not stated: the decision reads ${human(status)} ${human(outcome)}.`, ["decision"]);
}

function stage4(f: CaseFacts, d: DecisionFact | null, sanctioned: boolean, declined: boolean, contradiction: string | null): StageState {
  if (failed(f.decision)) return notStated("release", ["decision"], f);
  if (loading(f.decision)) return st("release", "LOADING", "READING", "Reading the case", ["decision"]);
  if (declined) return st("release", "NOT_APPLICABLE", "NOT APPLICABLE", "The credit decision declined the deal: nothing is documented or released.", ["decision"]);
  if (contradiction) return st("release", "NOT_STATED", "NOT STATED", contradiction, ["deal", "decision"]);
  if (!sanctioned) return st("release", "NOT_STARTED", "OPENS AFTER SANCTION", "Documentation and release open once the credit decision sanctions the deal.", ["decision"]);
  if (failed(f.cad)) return notStated("release", ["cad"], f);
  if (loading(f.cad)) return st("release", "LOADING", "READING", "Reading the case", ["cad"]);
  const cad = ok(f.cad);
  if (!cad) return st("release", "NOT_STARTED", "NOT STARTED", "Sanctioned; no CAD case opened yet.", ["cad"]);
  const status = up(cad.status);
  if (CAD_OPEN.has(status)) {
    const mand = cad.mandatoryTotal != null ? `${cad.mandatoryResolved ?? 0} of ${cad.mandatoryTotal} mandatory resolved` : "mandatory items not stated (the case view could not be read)";
    const dev = cad.pendingDeviations
      ? cad.pendingDeviations.map((x) => `waiver #${x.id} awaiting level ${up(x.status) === "PENDING_L2" ? 2 : 1}`)
      : cad.pendingDeviationCount
        ? [`${plural(cad.pendingDeviationCount, "waiver / deviation", "waivers / deviations")} awaiting approval (counted by the case view; ids and levels not listed)`]
        : [];
    return st("release", "IN_PROGRESS", "IN PROGRESS", `CAD case #${cad.id} ${human(status)}: ${[mand, ...dev].join("; ")}.`, ["cad"]);
  }
  if (status === "COMPLETED") return st("release", "IN_PROGRESS", "IN PROGRESS", `CAD case #${cad.id} COMPLETED: checklist complete, limit release not yet triggered.`, ["cad"]);
  if (status === "LIMIT_RELEASED") {
    if (failed(f.release)) return notStated("release", ["release"], f);
    if (loading(f.release)) return st("release", "LOADING", "READING", "Reading the case", ["release"]);
    const rel = ok(f.release);
    if (!rel || rel.posture === "UNKNOWN") {
      return st("release", "NOT_STATED", "NOT STATED", `Release recorded on CAD case #${cad.id}; ${rel?.meaning ?? "the release posture is not stated by limit-service."}`, ["cad", "release"]);
    }
    if (rel.posture === "NO_TREE") return st("release", "IN_PROGRESS", "IN PROGRESS", "Release recorded, but no limit tree is built: build it before a drawdown.", ["cad", "release"]);
    if (rel.posture === "REQUIRED_AWAITING") {
      return st("release", "BLOCKED", "BLOCKED",
        `Release recorded, yet ${rel.awaitingRelease} of ${plural(rel.totalNodes, "node")} are still SANCTIONED: utilisation is refused.`, ["cad", "release"], { code: "REQUIRED_AWAITING" });
    }
    if (rel.posture === "NOT_REQUIRED") {
      return st("release", "DONE", "DONE", "Release recorded for the audit trail; utilisation was not gated (nodes built ACTIVE).", ["cad", "release"]);
    }
    return st("release", "DONE", "DONE", `Release recorded; every SANCTIONED node is released (${rel.active} of ${plural(rel.totalNodes, "node")} ACTIVE).`, ["cad", "release"]);
  }
  return st("release", "NOT_STATED", "NOT STATED", `Not stated: CAD case #${cad.id} reads ${human(status)}.`, ["cad"]);
}

export type Attention = { what: string; n: number }[];
/** What needs attention in monitoring (each count from its own record). */
export function monitoringAttention(f: CaseFacts): Attention {
  const out: Attention = [];
  // Each from its own record: the listed rows, or — where the source counted rather than listed (the case view) — its counts.
  const sched = f.schedules.s === "ok" ? countIn(f, "schedules", SCHED_ATTN) : 0;
  const mer = f.mer.s === "ok" ? countIn(f, "mer", MER_ATTN) : 0;
  const coll = f.collections.s === "ok" ? countIn(f, "collections", COLL_OPEN) : 0;
  const rrev = f.ratingReviews.s === "ok" ? countIn(f, "ratingReviews", RREV_ATTN) : 0;
  if (sched) out.push({ what: sched === 1 ? "COVENANT TEST BREACHED / OVERDUE" : "COVENANT TESTS BREACHED / OVERDUE", n: sched });
  if (mer) out.push({ what: mer === 1 ? "MER ITEM OVERDUE / ESCALATED" : "MER ITEMS OVERDUE / ESCALATED", n: mer });
  if (coll) out.push({ what: coll === 1 ? "OPEN COLLECTIONS CASE" : "OPEN COLLECTIONS CASES", n: coll });
  if (rrev) out.push({ what: rrev === 1 ? "RATING REVIEW OVERDUE" : "RATING REVIEWS OVERDUE", n: rrev });
  return out;
}

function stage5(f: CaseFacts, sanctioned: boolean, declined: boolean, released: boolean, contradiction: string | null): StageState {
  if (failed(f.decision)) return notStated("monitoring", ["decision"], f);
  if (loading(f.decision)) return st("monitoring", "LOADING", "READING", "Reading the case", ["decision"]);
  if (declined) return st("monitoring", "NOT_APPLICABLE", "NOT APPLICABLE", "The credit decision declined the deal: there is nothing to monitor.", ["decision"]);
  if (contradiction) return st("monitoring", "NOT_STATED", "NOT STATED", contradiction, ["deal", "decision"]);
  if (!sanctioned) return st("monitoring", "NOT_STARTED", "OPENS AFTER SANCTION", "Monitoring opens once the credit decision sanctions the deal.", ["decision"]);
  const srcs: CaseSource[] = ["schedules", "mer", "collections"];
  if (srcs.some((s) => failed(f[s] as Fact<unknown>))) return notStated("monitoring", srcs, f);
  if (srcs.some((s) => loading(f[s] as Fact<unknown>))) return st("monitoring", "LOADING", "READING", "Reading the case", srcs);
  const attn = monitoringAttention(f);
  if (attn.length) {
    const total = attn.reduce((a, x) => a + x.n, 0);
    return st("monitoring", "BLOCKED", `ATTENTION · ${attn.map((x) => `${x.n} ${x.what}`).join(" · ")}`,
      `${plural(total, "item")} need attention: ${attn.map((x) => `${x.n} ${x.what.toLowerCase()}`).join("; ")}.`, [...srcs, "ratingReviews"], { code: "ATTENTION" });
  }
  const obligations = (f.schedules.s === "ok" ? totalIn(f, "schedules") : 0) + (f.mer.s === "ok" ? totalIn(f, "mer") : 0)
    + (f.collections.s === "ok" ? totalIn(f, "collections") : 0) + (ok(f.covenants)?.count ?? 0);
  if (released || obligations > 0) {
    return st("monitoring", "IN_PROGRESS", "IN PROGRESS", "Monitoring continues while the facility is live; nothing is overdue.", srcs);
  }
  return st("monitoring", "NOT_STARTED", "NOT STARTED", "No covenant schedule, MER item or collections case yet; the facility is not released.", srcs);
}

/* ================================================================== pill (§5.5) */

function pillOf(f: CaseFacts, stages: StageState[], d: DecisionFact | null, contradiction: string | null, failedList: { source: CaseSource }[],
                standing: StandingSanction | null = null): Pill {
  const by = (k: StageKey) => stages.find((s) => s.key === k)!;
  const dealStatus = up(ok(f.deal)?.status);
  const pill = (state: PillState, label: string, tone: Tone, title = label): Pill => ({ state, label, tone, title });
  if (failed(f.decision) || contradiction) {
    const names = contradiction ? [contradiction] : failedList.map((x) => SOURCE_LABEL[x.source]);
    return pill("NOT_STATED", "Case status not stated", "neutral", `Not stated: ${names.join("; ")}`);
  }
  if (loading(f.decision) || loading(f.deal)) return pill("LOADING", "Reading the case", "neutral");
  if (dealStatus === "WITHDRAWN") return pill("WITHDRAWN", "Withdrawn", "neutral");
  if (d && up(d.status) === "DECIDED" && up(d.outcome) === "DECLINE") return pill("DECLINED", "Declined", "bad");
  if (d && up(d.status) === "DECIDED" && up(d.outcome) === "REFER") {
    return standing
      ? pill("REFERRED_BACK", `Later round referred back · sanction #${standing.decisionId} stands`, "warn", `${laterRoundText(d)}; the sanction of record, decision #${standing.decisionId}, stands (origination's lifecycle verdict)`)
      : pill("REFERRED_BACK", "Referred back · rework", "warn");
  }
  if (standing && d && up(d.status) === "PENDING_APPROVAL") {
    return pill("AWAITING_DECISION", `Later round awaiting ${authorityText(d.requiredAuthority)} · sanction #${standing.decisionId} stands`, "warn",
      `${laterRoundText(d)}; the sanction of record, decision #${standing.decisionId}, stands (origination's lifecycle verdict)`);
  }
  if (isSanctioned(d) || standing) {
    const post: CaseSource[] = ["cad", "release", "drawdowns"];
    const postFailed = post.filter((s) => failed(f[s] as Fact<unknown>));
    if (postFailed.length) return pill("NOT_STATED", "Case status not stated", "neutral", `Not stated: ${postFailed.map((s) => SOURCE_LABEL[s]).join("; ")} could not be read`);
    if (f.drawdowns.s === "ok" && countIn(f, "drawdowns", RELEASED_DD) > 0) return pill("DRAWN", "Drawn · monitoring", "ok");
    if (by("release").status === "DONE") return pill("RELEASED_NOT_DRAWN", "Facility released · not drawn", "ok");
    const cad = ok(f.cad), rel = ok(f.release);
    if (cad && up(cad.status) === "LIMIT_RELEASED" && rel?.posture === "REQUIRED_AWAITING") return pill("RELEASE_AWAITING", "Release recorded · nodes awaiting release", "warn");
    if (cad && up(cad.status) === "LIMIT_RELEASED" && rel?.posture === "NO_TREE") return pill("RELEASE_NO_TREE", "Release recorded · no limit tree", "warn");
    if (cad && up(cad.status) === "LIMIT_RELEASED") return pill("NOT_STATED", "Case status not stated", "neutral", rel?.meaning ?? "The release posture is not stated");
    if (cad && up(cad.status) === "COMPLETED") return pill("DOCS_COMPLETE", "Sanctioned · release pending", "info");
    return pill("SANCTIONED_DOCS_PENDING", "Sanctioned · documentation pending", "info");
  }
  if (d && up(d.status) === "PENDING_APPROVAL") return pill("AWAITING_DECISION", `Awaiting decision · ${authorityText(d.requiredAuthority)}`, "warn");
  if (by("review").status === "IN_PROGRESS") return pill("REVIEW", "Credit review in progress", "info");
  if (by("evidence").status !== "DONE" && by("request").status === "DONE") return pill("APPRAISAL", "Financial review in progress", "info");
  if (by("request").status !== "DONE") return pill("PREPARATION", "Request in preparation", "info");
  if (by("evidence").status !== "DONE") return pill("APPRAISAL", "Financial review in progress", "info");
  return pill("READY_FOR_REVIEW", "Appraisal complete · review not started", "info");
}

/* ================================================================== readiness (§8) */

function readinessRows(f: CaseFacts, stages: StageState[], d: DecisionFact | null, sanctioned: boolean, declined: boolean, contradiction: string | null,
                       standing: StandingSanction | null = null): ReadinessRow[] {
  const by = (k: StageKey) => stages.find((s) => s.key === k)!;
  const row = (key: ReadinessKey, state: ReadinessState, reason: string, facts: ReadinessFact[], code?: string): ReadinessRow =>
    ({ key, stage: READINESS_STAGE[key], label: READINESS_LABELS[key], state, reason, facts, code });
  const env = ok(f.envelope), cp = ok(f.counterparty), struct = f.structure;
  const routed = !!d && isRouted(d);

  // ---- 1 Request definition
  const reqFacts: ReadinessFact[] = [
    { k: "Main-line facilities", v: routed ? (d!.facilityCount != null ? `${d!.facilityCount} as routed` : "not stated (legacy decision)") : env ? String(env.mainLine) : failed(f.envelope) ? "NOT STATED" : "—", source: routed ? "decision" : "envelope" },
    { k: "Proposed total basis", v: env?.totalProposedBasis ? human(env.totalProposedBasis) : routed ? "fixed by routing" : "NOT STATED", source: routed ? "decision" : "envelope" },
    { k: "Structure", v: struct.s === "ok" ? human(struct.v.structureType) || "STANDARD" : struct.s === "none" ? "STANDARD" : struct.s === "failed" ? "NOT STATED" : "—", source: "structure" },
    { k: "Counterparty KYC", v: cp?.kycStatus ? human(cp.kycStatus) : "NOT STATED", source: "counterparty", note: "KYC is not a routing precondition in this deployment (audit CR-07)" },
    { k: "Group", v: cp ? (cp.groupId != null && cp.groupId !== "" ? `tagged #${cp.groupId}` : "not tagged") : "NOT STATED", source: "counterparty" },
  ];
  const lk = f.structureLock;
  if (lk?.s === "ok") {
    // Origination's own verdict (the case view), quoted with the guards' reasons.
    reqFacts.push({ k: "Locked", v: lk.v.locked ? `${routed ? `since routing (${dateOf(d!.createdAt)})` : "yes"} · ${human(lk.v.basis) || "basis not stated"}` : `no · ${human(lk.v.basis) || "OPEN"}`,
      source: "structureLock", note: lk.v.reasons.join(" ") || undefined });
  } else if (lk?.s === "failed") {
    reqFacts.push({ k: "Locked", v: "NOT STATED", source: "structureLock", note: lk.error });
  } else if (routed) reqFacts.push({ k: "Locked", v: `since routing (${dateOf(d!.createdAt)})`, source: "decision" });
  const s1 = by("request");
  const req = s1.status === "LOADING" ? row("request", "LOADING", "Reading the case", reqFacts)
    : s1.status === "NOT_STATED" ? row("request", "NOT_STATED", s1.detail, reqFacts)
    : s1.status === "BLOCKED" ? row("request", "BLOCKED", s1.detail, reqFacts, s1.code)
    : s1.status === "DONE" ? row("request", "MET", s1.detail, reqFacts)
    : row("request", "NOT_MET", "No proposed facility; routing counts the requested amount.", reqFacts);

  // ---- 2 Financial verification
  const ana = ok(f.analysis), sum = ok(f.summary), rating = sum?.rating ?? null;
  const pendingConcessions = (ok(f.pricingExceptions) ?? []).filter((x) => DEV_PENDING.has(up(x.status))).length;
  const evFacts: ReadinessFact[] = [
    { k: "Spread", v: ana ? `${plural(ana.periods, "period")} · ${ana.spreadConfirmed ? "CONFIRMED" : "DRAFT"}${ana.simulatedCells ? ` · ${ana.simulatedCells} SIMULATED` : ""}` : failed(f.analysis) ? "NOT STATED" : "no spread", source: "analysis" },
    { k: "Rating", v: rating ? `${rating.finalGrade ?? "—"} · ${rating.confirmed ? "confirmed" : "not confirmed"}${rating.approvalStatus ? ` · ${human(rating.approvalStatus)}` : ""}` : failed(f.summary) ? "NOT STATED" : "not rated", source: "summary" },
    { k: "Capital", v: sum?.capital ? "projected" : failed(f.summary) || sum?.capitalNotStated ? "NOT STATED" : "not projected", source: "summary", note: sum?.capital ? undefined : sum?.capitalNotStated },
    { k: "Pricing of record", v: sum?.pricing ? (sum.pricing.belowHurdle === true ? "BELOW_HURDLE" : sum.pricing.belowHurdle === false ? "MEETS_HURDLE" : "priced · hurdle not stated") : failed(f.summary) ? "NOT STATED" : "not priced", source: "summary" },
    { k: "Pending concessions", v: f.pricingExceptions.s === "ok" ? String(pendingConcessions) : f.pricingExceptions.s === "failed" ? "NOT STATED" : "—", source: "pricingExceptions" },
    { k: "Rating staleness", v: "checked by routing, not here", source: "rule", note: "RATING_STALE is checked by routing, not here" },
  ];
  const fl = f.financialsLock;
  if (fl?.s === "ok") {
    evFacts.push({ k: "Financials lock", v: fl.v.locked ? `locked · ${human(fl.v.basis) || "basis not stated"}` : `open · ${human(fl.v.basis) || "OPEN"}`,
      source: "financialsLock", note: fl.v.reasons.join(" ") || undefined });
  } else if (fl?.s === "failed") evFacts.push({ k: "Financials lock", v: "NOT STATED", source: "financialsLock", note: fl.error });
  const s2 = by("evidence");
  let ev: ReadinessRow;
  if (s2.status === "LOADING") ev = row("evidence", "LOADING", "Reading the case", evFacts);
  else if (s2.status === "NOT_STATED") ev = row("evidence", "NOT_STATED", s2.detail, evFacts);
  // Routed locks the financials — unless origination's own verdict states them open again (a DECIDED REFER).
  else if ((routed && !(fl?.s === "ok" && !fl.v.locked)) || (ana?.spreadConfirmed && rating?.confirmed)) {
    ev = row("evidence", "MET", routed && !(fl?.s === "ok" && !fl.v.locked) ? s2.detail : "Spread and rating confirmed: what routing requires.", evFacts);
  }
  else if (ana && ana.simulatedCells > 0 && !ana.spreadConfirmed) ev = row("evidence", "BLOCKED", s2.detail, evFacts, "SIMULATED_SPREAD");
  else if (!ana?.spreadConfirmed) ev = row("evidence", "NOT_MET", "SPREAD_NOT_CONFIRMED: routing refuses an unconfirmed spread.", evFacts, "SPREAD_NOT_CONFIRMED");
  else ev = row("evidence", "NOT_MET", "Routing refuses an unconfirmed rating.", evFacts);

  // ---- 3 Sanction
  const props = ok(f.proposals), comm = ok(f.commentary);
  const sanFacts: ReadinessFact[] = [
    { k: "Credit decision", v: d && routed ? `#${d.id ?? "—"} ${human(d.status)}${d.outcome ? ` · ${human(d.outcome)}` : ""}` : failed(f.decision) ? "NOT STATED" : "not routed", source: "decision" },
    { k: "Authority", v: d && routed ? `${authorityText(d.requiredAuthority)} · ${d.decisionMode ? human(d.decisionMode) : "LEGACY · SINGLE SIGNATORY"}${d.committeeMode ? ` · quorum ${d.quorumRequired ?? "not stated"}` : ""}` : "—", source: "decision" },
    { k: "Decided", v: d && up(d.status) === "DECIDED" ? `${d.decidedBy ?? "by —"} · ${dateOf(d.decidedAt)}` : "—", source: "decision" },
    { k: "Grade at sanction", v: sanctioned ? (standing ? "NOT STATED" : d?.finalGrade ?? "NOT STATED") : "—", source: standing ? "lifecycle" : "decision",
      note: standing ? `the sanction of record is decision #${standing.decisionId}; the decision row here is a later round` : undefined },
    { k: "Conditions", v: d && routed ? (gapOf(f.decision, "conditions") ? "NOT STATED" : `${d.conditions ?? 0}`) : "—", source: "decision",
      note: (d && routed && gapOf(f.decision, "conditions")) || "free text — not structured conditions precedent" },
    { k: "Credit proposal", v: props ? (props.count ? `latest v${props.latestVersion ?? props.count}` : "none") : failed(f.proposals) ? "NOT STATED" : "—", source: "proposals", note: "the decision records no proposal version" },
    { k: "Commentary", v: comm ? `${comm.byStatus.CONFIRMED ?? 0} confirmed · ${comm.byStatus.DRAFT ?? 0} draft` : failed(f.commentary) ? "NOT STATED" : "—", source: "commentary" },
  ];
  const s3 = by("review");
  let san: ReadinessRow;
  if (s3.status === "LOADING") san = row("sanction", "LOADING", "Reading the case", sanFacts);
  else if (contradiction || s3.status === "NOT_STATED") san = row("sanction", "NOT_STATED", contradiction ?? s3.detail, sanFacts);
  else if (sanctioned) san = row("sanction", "MET", s3.detail, sanFacts);
  else if (!routed) san = row("sanction", "NOT_MET", "Not routed yet.", sanFacts);
  else if (up(d!.status) === "PENDING_APPROVAL") san = row("sanction", "NOT_MET", `Pending approval: waiting on ${authorityText(d!.requiredAuthority)}.`, sanFacts);
  else if (up(d!.outcome) === "REFER") san = row("sanction", "BLOCKED", `Referred back ${dateOf(d!.decidedAt)}.`, sanFacts, "REFER");
  else if (declined) san = row("sanction", "NOT_MET", `Declined ${dateOf(d!.decidedAt)}.`, sanFacts);
  else san = row("sanction", "NOT_STATED", s3.detail, sanFacts);

  // ---- 4 Facility release — separate lines, never merged (CR-01 / CR-05)
  const cad = ok(f.cad), rel = ok(f.release), perf = ok(f.perfection), gates = ok(f.cpGates), dds = ok(f.drawdowns) ?? [];
  const relFacts: ReadinessFact[] = [
    { k: "Sanctioned", v: standing ? `decision #${standing.decisionId} · the sanction of record (origination's lifecycle verdict)`
      : sanctioned ? `decision #${d?.id ?? "—"} · ${dateOf(d?.decidedAt)}` : contradiction ? "NOT STATED" : "no", source: standing ? "lifecycle" : "decision" },
    { k: "Documentation complete", v: cad ? `CAD case #${cad.id} ${human(cad.status)}${cad.mandatoryTotal != null ? ` · ${cad.mandatoryResolved ?? 0} of ${cad.mandatoryTotal} mandatory resolved` : ""}${pendingDevCount(cad) ? ` · ${pendingDevCount(cad)} deviation(s) pending` : ""}` : failed(f.cad) ? "NOT STATED" : f.cad.s === "none" ? "no CAD case" : "—", source: "cad" },
    { k: "Security perfection", v: perf ? (perf.total ? Object.entries(perf.byStatus).map(([k, n]) => `${n} ${human(k)}`).join(" · ") : "no perfection case") : failed(f.perfection) ? "NOT STATED" : "—", source: "perfection", note: "the perfection gate is off unless the DOA_MATRIX pack sets perfectionRequired — no seeded pack does" },
    { k: "Release recorded", v: cad && up(cad.status) === "LIMIT_RELEASED" ? `yes${rel?.releasedBy.length ? ` · by ${rel.releasedBy.join(", ")}` : ""}` : cad ? "no" : "—", source: "cad" },
    { k: "Available to draw", v: rel ? (rel.posture === "NO_TREE" ? "no limit tree" : rel.posture === "UNKNOWN" ? "NOT STATED" : `ACTIVE ${rel.active} of ${rel.totalNodes} nodes${rel.posture === "NOT_REQUIRED" ? " · built ACTIVE — drawable before release" : rel.posture === "REQUIRED_AWAITING" ? ` · ${rel.awaitingRelease} still SANCTIONED: utilisation refused` : ""}`) : failed(f.release) ? "NOT STATED" : "—", source: "release", note: rel?.meaning },
    { k: "CP gate", v: gates ? (gates.gates.length ? gates.gates.map((g) => `${g.facilityRef}: ${g.mandatoryOpen ?? "?"} of ${g.mandatoryTotal ?? "?"} open · ${g.canDrawdown === true ? "can draw" : g.canDrawdown === false ? "gate shut" : "not stated"}`).join("; ") + (gates.notRead ? ` · ${gates.notRead} more not read` : "") : "no facility") : failed(f.cpGates) ? "NOT STATED" : "—", source: "cpGates" },
    { k: "Drawn", v: f.drawdowns.s === "ok" ? (() => {
      const rel2 = dds.filter((x) => up(x.status) === "RELEASED");
      const released = countIn(f, "drawdowns", RELEASED_DD);
      if (!released) return "no released drawdown";
      // Counted, not all listed (the case view quotes only the latest drawdown): a partial sum is never shown as the total.
      if (released > rel2.length) return `${released} released · amounts not stated (the case view quotes only the latest drawdown)`;
      const byCcy = new Map<string, number>();
      for (const x of rel2) if (x.amount != null && x.currency) byCcy.set(x.currency, (byCcy.get(x.currency) ?? 0) + x.amount);
      return `${rel2.length} released${byCcy.size ? ` · ${[...byCcy.entries()].map(([c, a]) => `${c} ${a}`).join(" · ")}` : ""}`;
    })() : failed(f.drawdowns) ? "NOT STATED" : "—", source: "drawdowns", note: "amounts per currency; never summed across currencies" },
  ];
  const s4 = by("release");
  let rl: ReadinessRow;
  if (declined) rl = row("release", "NOT_APPLICABLE", "The deal was declined.", relFacts);
  else if (contradiction) rl = row("release", "NOT_STATED", contradiction, relFacts);
  else if (!sanctioned) rl = row("release", "NOT_APPLICABLE", "Opens after sanction.", relFacts);
  else if (s4.status === "LOADING") rl = row("release", "LOADING", "Reading the case", relFacts);
  else if (s4.status === "NOT_STATED") rl = row("release", "NOT_STATED", s4.detail, relFacts);
  else if (s4.status === "DONE") rl = row("release", "MET", s4.detail, relFacts);
  else if (s4.status === "BLOCKED") rl = row("release", "BLOCKED", `Release recorded but ${rel?.awaitingRelease ?? "some"} node(s) still SANCTIONED: utilisation is refused.`, relFacts, s4.code);
  else if (!cad) rl = row("release", "NOT_MET", "No CAD case opened.", relFacts);
  else if (CAD_OPEN.has(up(cad.status))) {
    const open = cad.mandatoryTotal != null ? cad.mandatoryTotal - (cad.mandatoryResolved ?? 0) : null;
    rl = row("release", "NOT_MET", open == null ? s4.detail
      : open > 0 ? `${plural(open, "mandatory item")} not complied or waived: CAD complete refuses until every one is.` : "Every mandatory item is resolved: the CAD case can be completed.", relFacts);
  } else if (up(cad.status) === "COMPLETED") rl = row("release", "NOT_MET", "Checklist complete: limit release not yet triggered.", relFacts);
  else rl = row("release", "NOT_MET", s4.detail, relFacts);
  return [req, ev, san, rl];
}

/* ================================================================== deriveCase */

/** The whole case state from the facts — one pure call (§5.4–5.5, §8). */
export function deriveCase(f: CaseFacts): CaseState {
  const d = ok(f.decision);
  const dealStatus = up(ok(f.deal)?.status);
  // CR-01's question: a stored status that reads sanctioned while the latest decision row is not a sanction. It is
  // answered by origination's lifecycle verdict, quoted: a sanction of record it STATES (an earlier approving decision
  // a later re-route / REFER did not lift) stands; anything else stays the contradiction, naming the verdict's reason.
  const contested = !failed(f.decision) && !loading(f.decision) && lifecycleNeeded(d, dealStatus);
  const standing = contested ? standingSanction(f.lifecycle) : null;
  // The verdict is still being read: the case reads "Reading the case", never a guessed contradiction.
  if (contested && !standing && loading(f.lifecycle)) return deriveCase({ ...f, decision: { s: "loading" } });
  const sanctioned = isSanctioned(d) || !!standing;
  const declined = !!d && up(d.status) === "DECIDED" && up(d.outcome) === "DECLINE";
  const contradiction = contested && !standing
    ? `The deal's recorded status reads ${dealStatus} but no approving credit decision of record exists (CR-01). The lifecycle verdict states no sanction of record: ${noStandingReason(f.lifecycle)}.`
    : null;
  let stages: StageState[] = [stage1(f, d), stage2(f, d), stage3(f, d, contradiction, standing)];
  const s4 = stage4(f, d, sanctioned, declined, contradiction);
  stages.push(s4, stage5(f, sanctioned, declined, s4.status === "DONE", contradiction));
  const withdrawn = dealStatus === "WITHDRAWN";
  if (withdrawn) {
    stages = stages.map((s) => (s.status === "DONE" ? s : { ...s, status: "CLOSED" as StageStatus, label: "CLOSED · WITHDRAWN", detail: "The deal is withdrawn: nothing further is worked on it.", code: undefined, waitingOn: undefined }));
  }
  let active: StageKey;
  if (withdrawn) active = (stages.find((s) => s.status === "CLOSED")?.key) ?? "monitoring";
  else if (declined) active = "review";
  else active = stages.find((s) => !["DONE", "CLOSED", "NOT_APPLICABLE"].includes(s.status))?.key ?? "monitoring";
  const failedList: { source: CaseSource; error: string }[] = [];
  for (const k of Object.keys(f) as (keyof CaseFacts)[]) {
    if (k === "ref") continue;
    const x = f[k] as Fact<unknown>;
    if (failed(x)) failedList.push({ source: k as CaseSource, error: x.error });
  }
  const derivedFrom: { stage: StageKey; text: string }[] = [];
  const from = (stage: StageKey, text: string) => derivedFrom.push({ stage, text });
  if (standing) from("review", `sanction of record: credit decision #${standing.decisionId} ${standing.status} (origination's lifecycle verdict: DERIVED, in sync)`);
  if (d && isRouted(d)) from("review", `${standing ? "later round: " : ""}credit decision #${d.id ?? "—"} ${up(d.status)}${d.outcome ? ` ${up(d.outcome)}` : ""}`);
  else if (f.decision.s === "none") from("review", "no credit decision yet");
  const r = ok(f.summary)?.rating;
  if (r) from("evidence", `rating #${r.id ?? "—"} ${r.confirmed ? "CONFIRMED" : up(r.approvalStatus) || "UNCONFIRMED"}`);
  const cad = ok(f.cad);
  if (cad) from("release", `CAD case #${cad.id} ${up(cad.status)}`);
  const rel = ok(f.release);
  if (rel) from("release", `release posture ${rel.posture}`);
  const deal = ok(f.deal);
  if (deal?.status) from("request", `deal status ${up(deal.status)} (a fact, not the pill)`);
  const sl = ok(f.structureLock), fl = ok(f.financialsLock);
  if (sl || fl) {
    from("request", `origination lock verdict: structure ${sl ? (sl.locked ? "LOCKED" : "OPEN") : "NOT STATED"} · financials ${fl ? (fl.locked ? "LOCKED" : "OPEN") : "NOT STATED"}${(sl ?? fl)?.basis ? ` (${(sl ?? fl)!.basis})` : ""}`);
  }
  // The read path (one case-view read, or the per-endpoint fallback and why), tagged with the active stage; it names no record.
  if (f.via) from(active, f.via.text);
  return {
    stages, active, pill: pillOf(f, stages, d, contradiction, failedList, standing),
    readiness: readinessRows(f, stages, d, sanctioned, declined, contradiction, standing),
    derivedFrom, failed: failedList, contradiction, standing,
  };
}

/* ================================================================== next action (§7.1) */

export type NbaKey =
  | "withdrawn" | "addFacility" | "fxUnknown" | "attachDocuments" | "spread" | "simulatedSpread" | "confirmSpread" | "rate"
  | "approveOverride" | "confirmRating" | "capital" | "price" | "pricingException" | "proposal" | "route" | "decide"
  | "committeeVote" | "declined" | "openCad" | "deviationApproval" | "workChecklist" | "completeCad" | "buildLimitTree"
  | "limitRelease" | "requestDrawdown" | "authorizeDrawdown" | "releaseDrawdown" | "covenantBreach" | "merItem"
  | "collectionsCase" | "ratingReview" | "none" | "notStated";

export type OwnerKind = "PROTECTED_ACTION" | "CAD_CHECKER" | "DOA_AUTHORITY" | "MIN_RANK" | "NAMED" | "CONVENTION" | "NONE";
export type OwnerRule = {
  kind: OwnerKind;
  /** The roles that hold it (PROTECTED_ACTION / CAD_CHECKER), mirrored from the server set named in `basis`. */
  roles?: readonly string[];
  /** DOA_AUTHORITY: the authority the record states (null → not stated). */
  authority?: string | null;
  /** DOA_AUTHORITY for a committee vote: the vote also needs a COMMITTEE_VOTE role. */
  alsoRoles?: readonly string[];
  minRole?: string;
  named?: string | null;
  lanes?: readonly string[];
  /** The owner as the next-action text names it ("CAD checker", "Credit committee", "cad.maker"). */
  label: string;
  /** The server code the rule is read off (or the convention it follows). */
  basis: string;
  /** SoD exclusions: the viewer may not act when they are `actor`. */
  excludes?: { actor: string | null; why: string }[];
};

export type NbaStep = {
  n: number; key: NbaKey; stage: StageKey;
  headline: string;
  /** The owning screen (a registry key) and its focus / counterparty carry; null = no control. */
  screen: string | null; focus?: string; carryCp?: boolean;
  owner: OwnerRule;
  blockedBy?: { code: string; text: string };
  /** Record ids the UI quotes (decision #, CAD case #, drawdown #). */
  ref?: { decisionId?: number | null; cadCaseId?: number; drawdownId?: number; facilityRef?: string | null; itemId?: number };
  terminal?: boolean;
};

/** ProtectedAction / CadService role sets (mirrored; the server stays the gate). */
export const ROLE_SETS = {
  DISBURSEMENT_REQUEST: ["CREDIT_OPS"],
  DISBURSEMENT_AUTHORIZE: ["CREDIT_OFFICER"],
  DISBURSEMENT_RELEASE: ["TREASURY_OPS"],
  COLLECTIONS_UPDATE: ["COLLECTIONS_OPS", "CREDIT_OPS"],
  COMMITTEE_VOTE: ["RM_HEAD", "CREDIT_OFFICER", "CREDIT_HEAD", "CREDIT_COMMITTEE", "CRO", "BOARD_COMMITTEE"],
  CAD_ITEM_UPDATE: ["CAD_OPS", "CAD_HEAD", "CREDIT_ADMIN", "CREDIT_OPS"],
  CAD_CHECKER: ["CAD_OPS", "CAD_HEAD", "CREDIT_ADMIN"],
} as const;
/** decision-service Authorities.COMMITTEE_CLASS (mirrored): authorities decided by a committee, never one signature. */
export const COMMITTEE_CLASS: ReadonlySet<string> = new Set(["CREDIT_COMMITTEE", "BOARD_COMMITTEE"]);

/**
 * The SoD exclusions of CadService.requireNotAMaker for one act ("complete the case" / "release its limits"):
 * one per maker the source lists — never the case opener (createdBy), whom the server does not check.
 */
export function cadMakerExcludes(cad: CadFact, what: string): { actor: string | null; why: string }[] {
  return (cad.makers ?? []).map((m) => ({
    actor: m.actor,
    why: m.act === "COMPLIED"
      ? `You complied checklist item '${m.item}'; a maker of the case may not ${what} (SoD, maker-checker)`
      : `You raised the approved waiver / deviation on checklist item ${m.item}; a maker of the case may not ${what} (SoD, maker-checker)`,
  }));
}
/** The CAD checker owner label: the server's maker rule, and whether the source names the makers. */
function cadCheckerLabel(cad: CadFact, extra = ""): string {
  const who = `CAD checker, not a maker of the case (complied no item, raised no approved waiver)${extra}`;
  return cad.makers ? who : `${who} — the read names no complier, so the server checks`;
}

const conv = (lanes: string[], label: string, basis: string): OwnerRule => ({ kind: "CONVENTION", lanes, label, basis });

function step(n: number, key: NbaKey, stage: StageKey, headline: string, screen: string | null, owner: OwnerRule, extra: Partial<NbaStep> = {}): NbaStep {
  return { n, key, stage, headline, screen, owner, ...extra };
}

const NONE_OWNER: OwnerRule = { kind: "NONE", label: "No one", basis: "terminal" };

/**
 * The ordered next steps (§7.1): the first applicable step is the primary, followed by at most three
 * concurrent "also open" steps (#12, #19, #27–#30). The viewer's own open WorkItems are added by the UI,
 * which knows the viewer.
 */
export function nextSteps(f: CaseFacts, cs: CaseState): NbaStep[] {
  const d = ok(f.decision);
  const dealStatus = up(ok(f.deal)?.status);
  const primary: NbaStep[] = [];
  const also: NbaStep[] = [];
  const add = (s: NbaStep) => { primary.push(s); };
  const routed = !!d && isRouted(d);
  const status = up(d?.status), outcome = up(d?.outcome);
  const sanctioned = isSanctioned(d);

  if (dealStatus === "WITHDRAWN") return [step(0, "withdrawn", cs.active, "The deal is withdrawn: nothing further is worked on it", null, NONE_OWNER, { terminal: true })];
  /** The phase's own reads: a loading one says "Reading the case"; a failed one names its source — never a guessed step. */
  const guard = (srcs: CaseSource[]): NbaStep[] | null => {
    if (srcs.some((s) => loading(f[s] as Fact<unknown>))) return [step(-1, "notStated", cs.active, "Reading the case", null, NONE_OWNER, { terminal: true })];
    const bad = srcs.filter((s) => failed(f[s] as Fact<unknown>));
    if (bad.length) return [step(-1, "notStated", cs.active, `The next action is not stated: ${bad.map((s) => SOURCE_LABEL[s]).join(", ")} could not be read`, null, NONE_OWNER, { terminal: true })];
    return null;
  };
  const g0 = guard(["deal", "decision"]);
  if (g0) return g0;
  if (cs.contradiction) return [step(-1, "notStated", cs.active, `The next action is not stated: ${cs.contradiction}`, null, NONE_OWNER, { terminal: true })];
  if (!isRouted(d) || (up(d?.status) === "DECIDED" && up(d?.outcome) === "REFER")) {
    const g1 = guard([...(!isRouted(d) ? ["envelope" as CaseSource] : []), "documents", "analysis", "summary"]);
    if (g1) return g1;
  }
  if (isSanctioned(d)) {
    const g2 = guard(["cad", "release", "drawdowns"]);
    if (g2) return g2;
  }

  // ---- pre-routing (stages 1–2, then routing)
  const env = ok(f.envelope), ana = ok(f.analysis), sum = ok(f.summary), rating = sum?.rating ?? null;
  const tasks = (ok(f.tasks) ?? []).filter((t) => TASK_OPEN.has(up(t.status)));
  const ratingTask = tasks.find((t) => up(t.taskType) === "RATING_APPROVAL" && t.payload && typeof t.payload.requiredAuthority === "string");
  if (!routed || (status === "DECIDED" && outcome === "REFER")) {
    if (!routed && env && env.mainLine === 0) {
      add(step(1, "addFacility", "request", "Add the proposed facilities", "workspace",
        conv(["RELATIONSHIP", "RISK"], "Relationship manager or credit analyst", "POST /facilities has no role gate (OriginationController.java:200); ORIGINATE gates only deal create (:86)"),
        { focus: "section:facilities" }));
    }
    if (!routed && env && up(env.totalProposedBasis) === "FX_UNAVAILABLE") {
      add(step(2, "fxUnknown", "request", "A conversion rate is unknown: routing refuses the deal until limit-service FX states it", "limits",
        conv(["CAD", "PORTFOLIO"], "Limits operations (EOD FX)", "verify the EOD FX gate"),
        { carryCp: true, blockedBy: { code: "FX_UNAVAILABLE", text: env.totalProposedReason ?? "a conversion rate is unknown" } }));
    }
    const docs = ok(f.documents)?.count ?? 0;
    const periods = ana?.periods ?? 0;
    if (docs === 0 && periods === 0) {
      add(step(3, "attachDocuments", "evidence", "Attach the financial documents", "docintel", conv(["RELATIONSHIP", "RISK"], "Relationship manager or credit analyst", "document upload has no role gate")));
    }
    if (periods === 0) add(step(4, "spread", "evidence", "Spread the financials", "spreading", conv(["RISK"], "Credit analyst", "spreading is not role-gated server-side")));
    if (ana && ana.simulatedCells > 0 && !ana.spreadConfirmed) {
      add(step(5, "simulatedSpread", "evidence", "Replace the SIMULATED cells with figures from a source", "spreading",
        conv(["RISK"], "Credit analyst", "origination confirmSpread refuses a SIMULATED cell"),
        { blockedBy: { code: "SIMULATED_SPREAD", text: "a spread holding a SIMULATED cell can never be confirmed" } }));
    }
    if (ana && periods > 0 && !ana.spreadConfirmed) {
      add(step(6, "confirmSpread", "evidence", "Confirm the spread as the financials of record", "spreading",
        conv(["CREDIT"], "Credit officer (a checker: maker ≠ checker, adopter ≠ confirmer)", "origination confirmSpread SoD")));
    }
    if (ana?.spreadConfirmed && !rating) {
      add(step(7, "rate", "evidence", "Rate the deal on the confirmed spread", "workspace", conv(["RISK"], "Credit analyst", "rating is computed by the analyst lane"), { focus: "section:rating" }));
    }
    if (rating && up(rating.approvalStatus) === "PENDING_APPROVAL") {
      const auth = (ratingTask?.payload?.requiredAuthority as string | undefined) ?? ok(f.scoringApproval)?.requiredAuthority ?? null;
      add(step(8, "approveOverride", "evidence", "Approve or reject the rating override", "risklab",
        { kind: "DOA_AUTHORITY", authority: auth, label: auth ? human(auth) : "the routed authority", basis: "RATING_APPROVAL payload.requiredAuthority (RiskService.java:701-706)" },
        { focus: "tab:rating" }));
    }
    if (rating && !rating.confirmed && up(rating.approvalStatus) !== "PENDING_APPROVAL") {
      add(step(9, "confirmRating", "evidence", "Confirm the rating of record", "risklab",
        { kind: "MIN_RANK", minRole: "CREDIT_OFFICER", label: "Credit officer or above", basis: "ACTION_MIN_ROLE rating.confirm" },
        { focus: "tab:rating" }));
    }
    if (rating?.confirmed && !sum?.capital) {
      // A source that states no capital (the case view) leaves this step to the record: pricing of record implies a
      // capital projection (risk-service prices only on one), and without pricing the step says what is not stated.
      if (!(sum?.capitalNotStated && sum?.pricing)) {
        add(step(10, "capital", "evidence", sum?.capitalNotStated
          ? "Project capital on the confirmed rating if it is not projected yet, then price — the case view does not state the capital projection"
          : "Project capital on the confirmed rating", "workspace", conv(["RISK"], "Credit analyst", "capital projection is not role-gated server-side"), { focus: "section:capital" }));
      }
    }
    if (sum?.capital && !sum?.pricing) {
      add(step(11, "price", "evidence", "Price the deal (RAROC pricing of record)", "pricinglab", conv(["RISK"], "Credit analyst", "pricing is not role-gated server-side")));
    }
  }
  // #12 pricing concession (also)
  for (const x of (ok(f.pricingExceptions) ?? []).filter((p) => DEV_PENDING.has(up(p.status)))) {
    also.push(step(12, "pricingException", "evidence", `Decide pricing concession #${x.id} (${human(x.status)})`, "pricinglab",
      { kind: "DOA_AUTHORITY", authority: x.requiredAuthority, label: x.requiredAuthority ? human(x.requiredAuthority) : "the routed authority",
        basis: "PricingException requiredAuthority; proposer ≠ approver, L1 ≠ L2",
        excludes: [{ actor: x.proposedBy, why: "You proposed this concession; the proposer may not approve it (SoD)" },
          ...(up(x.status) === "PENDING_L2" ? [{ actor: x.approverL1, why: "You approved level 1; level 2 must be a different person (SoD)" }] : [])] },
      { focus: `exception:${x.id}` }));
  }
  if (!routed || (status === "DECIDED" && outcome === "REFER")) {
    const props = ok(f.proposals);
    if (!routed && props && props.count === 0) {
      add(step(13, "proposal", "review", "Generate the credit proposal", "creditproposal",
        conv(["RISK", "CREDIT"], "Credit analyst or credit officer", "routing does not require a proposal")));
    }
    if (ana?.spreadConfirmed && rating?.confirmed) {
      add(step(14, "route", "review", outcome === "REFER" ? "Re-route for approval (a new credit decision)" : "Route for approval (DoA)", "workspace",
        conv(["RISK", "CREDIT"], "Credit analyst or credit officer (in a committee round the router cannot vote)", "DecisionService.initiate"),
        { focus: "section:approval", ref: { decisionId: d?.id ?? null } }));
    }
  }
  if (status === "PENDING_APPROVAL") {
    const auth = d!.requiredAuthority;
    if (d!.committeeMode) {
      // The router is excluded ONLY from a committee round: the engine's gate carries the router as its
      // excludedActor (WorkflowEngine.recordApproval), and the convergence path re-applies it (DecisionService
      // castCommitteeVote, :700). A single-signatory decide() has no router exclusion (below).
      const routerX = { actor: d!.routedBy, why: "You routed this decision; the router may not vote in its committee round (SoD)" };
      add(step(16, "committeeVote", "review", "Vote in the committee", "committee",
        { kind: "DOA_AUTHORITY", authority: auth, alsoRoles: ROLE_SETS.COMMITTEE_VOTE, label: `${human(auth) || "The committee"} (committee)`,
          basis: "DoA authority + PROTECTED_ACTION COMMITTEE_VOTE (ProtectedAction.java:67-69); the router is excluded from the round (the engine gate's excludedActor; DecisionService :700)", excludes: [routerX] },
        { ref: { decisionId: d!.id } }));
    } else {
      // DecisionService.decide (:501-544), single signatory: the authority is the actor's ACTOR_ROLE rank against
      // requiredAuthority (requireAuthorityRank), plus the COI attestation when the decision requires one — and NO
      // router exclusion, so a router who holds the authority may record it. A committee-class authority routed
      // as a single signatory (a pre-invariant legacy row) is refused outright (LEGACY_SINGLE_SIGNATORY_COMMITTEE, 409).
      const legacyCommittee = d!.committeeMode === false && COMMITTEE_CLASS.has(up(auth));
      add(step(15, "decide", "review", "Record the credit decision", "cockpit",
        { kind: "DOA_AUTHORITY", authority: auth, label: human(auth) || "the routed authority",
          basis: `DoA authority: the actor's ACTOR_ROLE rank against the required authority (DecisionService.decide requireAuthorityRank)${d!.requireCoiAttestation ? ", with a cleared COI attestation" : ""}; a single-signatory decision has no router exclusion — the router is excluded only from a committee round` },
        { ref: { decisionId: d!.id },
          ...(legacyCommittee ? { blockedBy: { code: "LEGACY_SINGLE_SIGNATORY_COMMITTEE",
            text: `${human(auth)} is a committee authority routed as a single signatory before the committee-class invariant — decide() records no single signature on it; re-route the deal to convene the committee` } } : {}) }));
    }
  }
  if (status === "DECIDED" && outcome === "DECLINE") {
    add(step(17, "declined", "review", "The credit decision declined the deal; only a re-route makes a new decision", "cockpit", NONE_OWNER, { terminal: true, ref: { decisionId: d!.id } }));
  }

  // ---- post-sanction (stage 4, then drawdown)
  if (sanctioned) {
    const cad = ok(f.cad);
    const rel = ok(f.release);
    if (f.cad.s === "none") {
      add(step(18, "openCad", "release", "Open the CAD case", "cad", conv(["CAD"], "CAD operations", "CadService.initiate requires a named actor (the sanction is checked at limit release)")));
    }
    if (cad) {
      const cs4 = up(cad.status);
      for (const x of cad.pendingDeviations ?? []) {
        also.push(step(19, "deviationApproval", "release", `Decide waiver / deviation #${x.id} (${human(x.status)})`, "cad",
          conv(["CREDIT", "CAD"], "Credit / CAD approver (raiser ≠ approver, L1 ≠ L2)", "verify a role gate"), { focus: `case:${cad.id}`, ref: { cadCaseId: cad.id } }));
      }
      if (!cad.pendingDeviations && cad.pendingDeviationCount) {
        // Counted, not listed (the case view): one step for the CAD case, no invented deviation id.
        also.push(step(19, "deviationApproval", "release", `Decide the ${plural(cad.pendingDeviationCount, "pending waiver / deviation", "pending waivers / deviations")} on CAD case #${cad.id}`, "cad",
          conv(["CREDIT", "CAD"], "Credit / CAD approver (raiser ≠ approver, L1 ≠ L2)", "verify a role gate"), { focus: `case:${cad.id}`, ref: { cadCaseId: cad.id } }));
      }
      if (CAD_OPEN.has(cs4)) {
        const unresolved = cad.mandatoryTotal != null ? cad.mandatoryTotal - (cad.mandatoryResolved ?? 0) : null;
        if (unresolved == null || unresolved > 0) {
          add(step(20, "workChecklist", "release", "Work the CAD checklist", "cad",
            { kind: "PROTECTED_ACTION", roles: ROLE_SETS.CAD_ITEM_UPDATE, label: "CAD operations", basis: "PROTECTED_ACTION CAD_ITEM_UPDATE, a soft gate (CadService.java:577-586)" },
            { focus: `case:${cad.id}`, ref: { cadCaseId: cad.id } }));
        } else if (!pendingDevCount(cad)) {
          add(step(21, "completeCad", "release", "Complete the CAD checklist", "cad",
            { kind: "CAD_CHECKER", roles: ROLE_SETS.CAD_CHECKER, label: cadCheckerLabel(cad),
              basis: "CAD_CHECKER_ROLES (CadService.java:84) + requireNotAMaker (:549-561): whoever complied an item or raised an approved waiver may not complete the case",
              excludes: cadMakerExcludes(cad, "complete it") },
            { focus: `case:${cad.id}`, ref: { cadCaseId: cad.id } }));
        }
      }
      if ((cs4 === "COMPLETED" || cs4 === "LIMIT_RELEASED") && rel?.posture === "NO_TREE") {
        add(step(22, "buildLimitTree", "release", "Build the limit tree from the deal", "limits", conv(["CAD"], "CAD / limits operations", "verify the limit-service gate"), { carryCp: true }));
      }
      if (cs4 === "COMPLETED") {
        add(step(23, "limitRelease", "release", "Trigger the limit release", "cad",
          { kind: "CAD_CHECKER", roles: ROLE_SETS.CAD_CHECKER, label: cadCheckerLabel(cad, ", under an approved sanction"),
            basis: "CadService.limitRelease (:803-823): CAD_CHECKER_ROLES, COMPLETED, requireNotAMaker (whoever complied an item or raised an approved waiver), then NO_APPROVED_DECISION unless the decision of record is DECIDED APPROVE / CONDITIONAL_APPROVE",
            excludes: cadMakerExcludes(cad, "release its limits") },
          { focus: `case:${cad.id}`, ref: { cadCaseId: cad.id } }));
      }
      if (cs4 === "LIMIT_RELEASED" && f.drawdowns.s === "ok" && totalIn(f, "drawdowns") === 0) {
        add(step(24, "requestDrawdown", "release", "Request the first drawdown", "disbursement",
          { kind: "PROTECTED_ACTION", roles: ROLE_SETS.DISBURSEMENT_REQUEST, label: "Credit operations", basis: "PROTECTED_ACTION DISBURSEMENT_REQUEST (ProtectedAction.java:18)" },
          rel?.posture === "REQUIRED_AWAITING" ? { blockedBy: { code: "REQUIRED_AWAITING", text: `${rel.awaitingRelease} of ${rel.totalNodes} nodes are still SANCTIONED: utilisation is refused` } } : {}));
      }
    }
    for (const x of (ok(f.drawdowns) ?? []).filter((y) => up(y.status) === "DRAFT")) {
      const gate = (ok(f.cpGates)?.gates ?? []).find((g) => g.facilityRef === x.facilityRef);
      add(step(25, "authorizeDrawdown", "release", `Authorise drawdown #${x.drawdownNo ?? x.id}`, "disbursement",
        { kind: "PROTECTED_ACTION", roles: ROLE_SETS.DISBURSEMENT_AUTHORIZE, label: "Credit officer", basis: "PROTECTED_ACTION DISBURSEMENT_AUTHORIZE (ProtectedAction.java:21)",
          excludes: [{ actor: x.requestedBy, why: "You requested this drawdown; the requester may not authorise it (SoD)" }] },
        { focus: x.facilityRef ? `facility:${x.facilityRef}` : undefined, ref: { drawdownId: x.id, facilityRef: x.facilityRef },
          ...(gate && gate.canDrawdown === false ? { blockedBy: { code: "CP_GATE", text: `the server's CP gate for ${gate.facilityRef} reads shut (${gate.mandatoryOpen ?? "?"} of ${gate.mandatoryTotal ?? "?"} mandatory open${gate.blockers[0] ? `; ${gate.blockers[0].code}` : gate.blockerCount ? `; ${plural(gate.blockerCount, "blocker")}, codes not listed by the case view` : ""})` } } : {}) }));
    }
    for (const x of (ok(f.drawdowns) ?? []).filter((y) => up(y.status) === "AUTHORIZED")) {
      // A source that does not name the authoriser (the case view) cannot rule them out: the label says so; the server refuses them.
      const authoriserUnknown = !x.authorizedBy && !!x.notStated?.some((g) => g.startsWith("authorizedBy"));
      add(step(26, "releaseDrawdown", "release", `Release drawdown #${x.drawdownNo ?? x.id}`, "disbursement",
        { kind: "PROTECTED_ACTION", roles: ROLE_SETS.DISBURSEMENT_RELEASE,
          label: authoriserUnknown ? "Treasury operations (neither the requester nor the authoriser — the case view does not name the authoriser)" : "Treasury operations",
          basis: "PROTECTED_ACTION DISBURSEMENT_RELEASE (ProtectedAction.java:22)",
          excludes: [{ actor: x.requestedBy, why: "You requested this drawdown; the requester may not release it (SoD)" },
            { actor: x.authorizedBy, why: "You authorised this drawdown; the authoriser may not release it (SoD)" }] },
        { focus: x.facilityRef ? `facility:${x.facilityRef}` : undefined, ref: { drawdownId: x.id, facilityRef: x.facilityRef } }));
    }
    // Counted, not listed (the case view quotes only the latest drawdown): one step for the rest, no invented drawdown.
    const moreDraft = f.counted?.drawdowns ? countIn(f, "drawdowns", new Set(["DRAFT"])) - listedIn(f, "drawdowns", new Set(["DRAFT"])) : 0;
    if (moreDraft > 0) {
      add(step(25, "authorizeDrawdown", "release", `Authorise the ${plural(moreDraft, "other DRAFT drawdown", "other DRAFT drawdowns")} (counted by the case view)`, "disbursement",
        { kind: "PROTECTED_ACTION", roles: ROLE_SETS.DISBURSEMENT_AUTHORIZE, label: "Credit officer (not the requester of each)", basis: "PROTECTED_ACTION DISBURSEMENT_AUTHORIZE (ProtectedAction.java:21)" }));
    }
    const moreAuth = f.counted?.drawdowns ? countIn(f, "drawdowns", new Set(["AUTHORIZED"])) - listedIn(f, "drawdowns", new Set(["AUTHORIZED"])) : 0;
    if (moreAuth > 0) {
      add(step(26, "releaseDrawdown", "release", `Release the ${plural(moreAuth, "other AUTHORIZED drawdown", "other AUTHORIZED drawdowns")} (counted by the case view)`, "disbursement",
        { kind: "PROTECTED_ACTION", roles: ROLE_SETS.DISBURSEMENT_RELEASE, label: "Treasury operations (neither the requester nor the authoriser of each)", basis: "PROTECTED_ACTION DISBURSEMENT_RELEASE (ProtectedAction.java:22)" }));
    }
  }

  // ---- monitoring (#27–#30): read post-sanction; primary only when nothing earlier is open
  const post: NbaStep[] = [];
  for (const x of (ok(f.schedules) ?? []).filter((y) => SCHED_ATTN.has(up(y.status)))) {
    post.push(step(27, "covenantBreach", "monitoring", `Covenant test #${x.id} is ${human(x.status)}`, "covenants",
      conv(["RELATIONSHIP", "CREDIT"], "Relationship manager / credit officer", "covenant remediation is human-gated"), { focus: `schedule:${x.id}`, ref: { itemId: x.id } }));
  }
  const mers = ok(f.mer) ?? [];
  for (const x of mers.filter((y) => MER_ATTN.has(up(y.status)))) {
    post.push(step(28, "merItem", "monitoring", `MER item #${x.id}${x.itemType ? ` (${human(x.itemType)})` : ""} is ${human(x.status)}`, "monitoring",
      { kind: "NAMED", named: x.owner, label: x.owner ?? "the item owner (not stated)", basis: "MER owner; verifier ≠ submitter, waiver ≠ owner" }, { focus: `item:${x.id}`, ref: { itemId: x.id } }));
  }
  for (const x of (ok(f.collections) ?? []).filter((y) => COLL_OPEN.has(up(y.status)))) {
    post.push(step(29, "collectionsCase", "monitoring", `Work collections case #${x.id} (${human(x.status)})`, "workspace",
      x.assignedTo
        ? { kind: "NAMED", named: x.assignedTo, label: x.assignedTo, basis: "the case's assignedTo; COLLECTIONS_UPDATE {COLLECTIONS_OPS, CREDIT_OPS} (ProtectedAction.java:36)" }
        : { kind: "PROTECTED_ACTION", roles: ROLE_SETS.COLLECTIONS_UPDATE, label: "Collections operations", basis: "PROTECTED_ACTION COLLECTIONS_UPDATE (ProtectedAction.java:36)" },
      { focus: `section:collections:${x.id}`, ref: { itemId: x.id } }));
  }
  for (const x of (ok(f.ratingReviews) ?? []).filter((y) => RREV_OPEN.has(up(y.status)))) {
    post.push(step(30, "ratingReview", "monitoring", `Rating review #${x.id} is ${human(x.status)}`, "risklab",
      conv(["RISK", "CREDIT"], "Credit analyst / credit officer", "rating review completion"), { focus: "tab:rating", ref: { itemId: x.id } }));
  }
  // Counted, not listed (the case view counts schedules, collections cases and rating reviews by status): one step
  // per source for the rows it counted, on the owning screen without a record focus — never an invented id.
  const more = (src: CountedSource, set: ReadonlySet<string>) => (f.counted?.[src] && (f[src] as Fact<unknown>).s === "ok" ? countIn(f, src, set) - listedIn(f, src, set) : 0);
  const nSched = more("schedules", SCHED_ATTN);
  if (nSched > 0) {
    post.push(step(27, "covenantBreach", "monitoring", `${plural(nSched, "covenant test is", "covenant tests are")} BREACHED / OVERDUE (counted by the case view)`, "covenants",
      conv(["RELATIONSHIP", "CREDIT"], "Relationship manager / credit officer", "covenant remediation is human-gated")));
  }
  const nColl = more("collections", COLL_OPEN);
  if (nColl > 0) {
    post.push(step(29, "collectionsCase", "monitoring", `Work the ${plural(nColl, "open collections case", "open collections cases")} (counted by the case view)`, "workspace",
      { kind: "PROTECTED_ACTION", roles: ROLE_SETS.COLLECTIONS_UPDATE, label: "Collections operations (the case view does not name an assignee)", basis: "PROTECTED_ACTION COLLECTIONS_UPDATE (ProtectedAction.java:36)" },
      { focus: "section:collections" }));
  }
  const nRrev = more("ratingReviews", RREV_OPEN);
  if (nRrev > 0) {
    post.push(step(30, "ratingReview", "monitoring", `${plural(nRrev, "rating review is", "rating reviews are")} DUE / OVERDUE / ESCALATED (counted by the case view)`, "risklab",
      conv(["RISK", "CREDIT"], "Credit analyst / credit officer", "rating review completion"), { focus: "tab:rating" }));
  }
  // OPEN MER items (not yet overdue) go to "also" only.
  const merOpen: NbaStep[] = mers.filter((y) => MER_OPEN.has(up(y.status)) && !MER_ATTN.has(up(y.status)))
    .map((x) => step(28, "merItem", "monitoring", `MER item #${x.id}${x.itemType ? ` (${human(x.itemType)})` : ""} is ${human(x.status)}`, "monitoring",
      { kind: "NAMED", named: x.owner, label: x.owner ?? "the item owner (not stated)", basis: "MER owner; verifier ≠ submitter, waiver ≠ owner" },
      { focus: `item:${x.id}`, ref: { itemId: x.id } }));

  primary.sort((a, b) => a.n - b.n);
  // Attention items first (#27 covenant, #28 MER overdue, #29 collections, #30 rating review), then the
  // concurrent approvals (#12, #19), then MER items that are merely open.
  const pool = [...post, ...also, ...merOpen];
  const first = primary[0] ?? pool[0]
    ?? step(31, "none", cs.active, "No action is open on this deal; monitoring continues", null, NONE_OWNER, { terminal: true });
  const seen = new Set<string>();
  const alsoList = [...also, ...post, ...merOpen].filter((x) => x !== first)
    .filter((x) => { const k = `${x.key}|${x.focus ?? ""}`; if (seen.has(k)) return false; seen.add(k); return true; })
    .slice(0, 3);
  return [first, ...alsoList];
}

/* ================================================================== viewer stance (§7.2) */

/** The viewer, with the authz helpers INJECTED (authz.ts / role-scope.ts / app-context canOpen). */
export type Viewer = {
  actor: string; roles: string[]; lanes: string[];
  canOpen(key: string): boolean;
  /** The registry label of a screen key (for "your workspace scope does not include <label>"). */
  labelOf?(key: string): string;
  holdsAny(roles: readonly string[]): boolean;
  /** meetsAuthority(roles, authority) */
  meets(authority?: string | null): boolean;
  /** canRole(minRole, roles) — WITHOUT the see-all actor exemption: see-all is not a role. */
  atLeast(minRole: string): boolean;
  /** sameActor(a, b) */
  same(a?: string | null, b?: string | null): boolean;
};

export type StanceKind = "YOU" | "YOU_SCOPE" | "WAITING" | "UNKNOWN" | "CLOSED" | "NONE";
export type Stance = { stance: StanceKind; text: string; sod?: string; convention: boolean; control: "action" | "view" | "none" };

/** Does the viewer hold the step's rule? Authority is evaluated FIRST, then scope (judge correction). */
export function holdsRule(owner: OwnerRule, v: Viewer): boolean {
  switch (owner.kind) {
    case "PROTECTED_ACTION":
    case "CAD_CHECKER": return v.holdsAny(owner.roles ?? []);
    case "DOA_AUTHORITY": return v.meets(owner.authority) && (!owner.alsoRoles || v.holdsAny(owner.alsoRoles));
    case "MIN_RANK": return !!owner.minRole && v.roles.length > 0 && v.atLeast(owner.minRole);
    case "NAMED": return v.same(owner.named, v.actor);
    case "CONVENTION": return (owner.lanes ?? []).some((l) => v.lanes.includes(l));
    default: return false;
  }
}

export function viewerStance(s: NbaStep, v: Viewer): Stance {
  if (s.terminal) {
    return s.key === "none" || s.key === "notStated"
      ? { stance: "NONE", text: s.headline, convention: false, control: "none" }
      : { stance: "CLOSED", text: s.headline, convention: false, control: "none" };
  }
  const convention = s.owner.kind === "CONVENTION";
  const conventionNote = convention ? " (by convention; the server does not gate this role)" : "";
  const canView = !!s.screen && v.canOpen(s.screen);
  if (!v.roles.length) {
    return { stance: "UNKNOWN", text: "Your roles are not known; the server decides", convention, control: canView ? "view" : "none" };
  }
  const holds = holdsRule(s.owner, v);
  const sod = holds ? (s.owner.excludes ?? []).find((x) => v.same(x.actor, v.actor)) : undefined;
  if (holds && sod) return { stance: "WAITING", text: sod.why, sod: sod.why, convention, control: canView ? "view" : "none" };
  if (holds && s.screen && !v.canOpen(s.screen)) {
    return { stance: "YOU_SCOPE", text: `You hold the authority (${s.owner.label}); your workspace scope does not include ${v.labelOf?.(s.screen) ?? s.screen}`, convention, control: "none" };
  }
  if (holds) return { stance: "YOU", text: `You · ${s.headline}`, convention, control: s.screen ? "action" : "none" };
  return { stance: "WAITING", text: `Waiting on ${s.owner.label}${conventionNote}`, convention, control: canView ? "view" : "none" };
}

/* ================================================================== scope (§4) */

/** A stage is in scope when at least one of its tabs (not Deal Workspace) passes canOpen. */
export function stageInScope(tabKeys: readonly string[], canOpen: (key: string) => boolean): boolean {
  return tabKeys.filter((k) => k !== "workspace").some((k) => canOpen(k));
}

/** The role a status-only stage waits on: the next action's owner when it is in that stage, else the stage's worker. */
export function waitingOnFor(stage: StageKey, cs: CaseState, steps: NbaStep[]): string {
  const s = cs.stages.find((x) => x.key === stage);
  if (s?.waitingOn) return s.waitingOn;
  const st0 = steps.find((x) => x.stage === stage && !x.terminal);
  return st0 ? st0.owner.label : STAGE_OWNER[stage];
}
