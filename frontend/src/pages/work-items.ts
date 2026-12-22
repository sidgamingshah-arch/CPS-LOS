/**
 * work-items.ts — My Workspace's queue rules (docs/CASE-NAV-PLAN.md §9; UI contract §17).
 *
 * A WorkItem is a TASK MIRROR over the authoritative domain records (WorkItem.java:20-24): it says
 * "someone must do X for subject Y", never that X is allowed or done. This module reads ONLY the
 * WorkItem's own fields — `taskType`, `subjectType` / `subjectRef`, `payload`, `assignee`, `createdBy`,
 * `reworkCycle`, `dueAt`, `slaBreached`, `createdAt` — plus, for a visible CAD row, the CAD case view the
 * page reads for it, and turns them into: where the item sits (stage, next action, the screen and focus
 * that resolve it, the item's OWN deal), and the viewer's stance (Needs my action · Waiting on others ·
 * Blocked). There is never a full per-row case state: the case's real status is computed by the case frame (its
 * stepper and stage summary strip).
 *
 * Payload keys, verified against the code that writes them:
 *   CREDIT_DECISION_APPROVAL  DecisionQueueMirror.onRouted :120-126 — decisionId, requiredAuthority,
 *                             committeeMode, quorumRequired, routedExposure, counterpartyName; subject
 *                             CreditDecision / <deal ref>; createdBy = the router.
 *   RATING_APPROVAL           RiskService.raiseRatingApprovalTask :701-706 — ratingId, requiredAuthority
 *                             (floored at CREDIT_OFFICER), finalGrade, reason; subject Rating / <deal ref>.
 *   PRICING_EXCEPTION_APPROVAL PricingExceptionService :180-187 — pricingExceptionId, **authority** (not
 *                             requiredAuthority), requiredLevels, concessionBps, belowHurdle; subject
 *                             PricingException / <deal ref>; createdBy = the proposer.
 *   CAD_DOCUMENTATION         DecisionQueueMirror.onCadOpened :148-151 — cadCaseId, checklistKey, items;
 *                             subject CadCase / <deal ref>.
 *   CAD_DEVIATION_APPROVAL    CadService :664-667 — deviationId, cadCaseId, checklistItemId, type; subject
 *                             CadCase / <deal ref>; createdBy = the raiser.
 *   NOTING_APPROVAL           NotingService :150-154 — notingRef, notingType, routing, approverRole,
 *                             cadRequired; subject Noting / <noting ref> (the item names NO deal).
 *   IP_NOTE_APPROVAL          IpNoteService :153-157 — ipNoteRef, counterpartyRef, proposedAmount; subject
 *                             IpNote / <IP note ref> (pre-application: no deal).
 *   STAGE_<KEY> (engine)      WorkflowEngine.fireStageEntryHook :1991-1999 — stageKey, stageLabel, source;
 *                             subject WorkflowInstance / <deal ref>. Folded away: tracker rows close when
 *                             their stage closes (on the domain act); a row still open behind the deal is a
 *                             legacy row the fold keeps as a backstop. Its stage is never a status source.
 *   a rework item             WorkItemService.sendBack :537-553 — reworkCycle + 1, createdBy = the sender,
 *                             payload + rework / originTaskRef / reworkReason. A SENT_BACK row itself is
 *                             terminal and never in the inbox (:60); the return is this fresh open item.
 *
 * Because a rework item's createdBy is the SENDER, a "createdBy is the maker" SoD hint is applied only on
 * cycle 0. Business-day SLA and the escalation owner have no server field: they are NOT STATED, never computed.
 *
 * DEPENDENCY-FREE BY CONSTRUCTION: `import type` only (node's selftest loads this file directly); the
 * viewer's authority helpers are INJECTED through the case-rules `Viewer`. It never writes.
 */
import type { StageKey } from "../case-stages";
import type { Viewer } from "../case-rules";

/* ================================================================== vocabulary */

const up = (s: unknown) => String(s ?? "").trim().toUpperCase();
const human = (s: unknown) => String(s ?? "").replace(/_/g, " ").trim();
const str = (v: unknown): string | null => (typeof v === "string" && v.trim() ? v.trim() : typeof v === "number" ? String(v) : null);
const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : typeof v === "string" && v.trim() && Number.isFinite(Number(v)) ? Number(v) : null);
const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** The five case stages in order (asserted equal to case-stages STAGES by the selftest). */
export const STAGE_SEQUENCE: readonly StageKey[] = ["request", "evidence", "review", "release", "monitoring"];
/** A queue row sits in one of the five stages or in "other" (notings, IP notes, anything unmapped). */
export type TileKey = StageKey | "other";
export const TILE_KEYS: readonly TileKey[] = [...STAGE_SEQUENCE, "other"];
const stageRank = (s: TileKey | null | undefined) => (s && s !== "other" ? STAGE_SEQUENCE.indexOf(s) : STAGE_SEQUENCE.length);

/**
 * The workflow engine's stage keys → the case stage they belong to (RulePackSeeder.java:641-655, the seeded
 * WORKFLOW_DEFINITION). A literal until WORKFLOW_DEFINITION states a `caseStage` (plan §13). A key that is
 * not here reads "Not stated" — it is never guessed.
 */
export const ENGINE_STAGE_TO_CASE: Readonly<Record<string, StageKey>> = {
  INTAKE: "request", KYC_CDD: "request",
  SPREADING: "evidence", SPREAD_CONFIRM: "evidence", RATING: "evidence", CAPITAL_PROJECTION: "evidence", PRICING: "evidence",
  CREDIT_PROPOSAL: "review", APPROVAL: "review",
  DOCUMENTATION: "release", LIMIT_SETUP_BOOKING: "release",
  MONITORING: "monitoring", ECL_PROVISIONING: "monitoring", RAROC_TRACKING: "monitoring",
};

/**
 * The deal's RECORDED status (Enums.java ApplicationStatus :51-64; there is no CANCELLED) → the case stage it
 * points at. A LABEL "from the deal's recorded status" for a list row, never the case's status (CR-01: the
 * stored status is a fact, not the pill — the case frame computes the real one). DECLINED points at Review &
 * sanction (a declined case's active stage, plan §5.4); WITHDRAWN points at no stage (closed).
 */
export const DEAL_STATUS_TO_CASE: Readonly<Record<string, StageKey>> = {
  DRAFT: "request", INTAKE: "request",
  SPREADING: "evidence", RATING: "evidence", CAPITAL: "evidence", PRICING: "evidence",
  // LIFECYCLE-PLAN §2 / §6.2: a deal the decision returned for rework is back in the evidence stage.
  RETURNED: "evidence",
  PENDING_APPROVAL: "review", DECLINED: "review",
  APPROVED: "release", CONDITIONALLY_APPROVED: "release",
  DISBURSED: "monitoring",
};
/** The terminal deal statuses (plan P4: WITHDRAWN and DECLINED; no CANCELLED). */
export const DEAL_CLOSED_STATUSES: ReadonlySet<string> = new Set(["WITHDRAWN", "DECLINED"]);

export function dealStageOf(status: string | null | undefined): StageKey | null {
  return DEAL_STATUS_TO_CASE[up(status)] ?? null;
}

/** Mirrored server role sets (the server stays the gate; the selftest asserts them equal to case-rules ROLE_SETS). */
export const WORK_ROLE_SETS = {
  /** ProtectedAction.COMMITTEE_VOTE (ProtectedAction.java:67-69). */
  COMMITTEE_VOTE: ["RM_HEAD", "CREDIT_OFFICER", "CREDIT_HEAD", "CREDIT_COMMITTEE", "CRO", "BOARD_COMMITTEE"],
  /** ProtectedAction.CAD_ITEM_UPDATE — the CAD maker lane, a soft gate (CadService.java:595-606). */
  CAD_ITEM_UPDATE: ["CAD_OPS", "CAD_HEAD", "CREDIT_ADMIN", "CREDIT_OPS"],
  /** CadService.CAD_CHECKER_ROLES (CadService.java:84) — complete and limit release. */
  CAD_CHECKER: ["CAD_OPS", "CAD_HEAD", "CREDIT_ADMIN"],
  /** IpNoteService.APPROVAL_AUTHORITY (IpNoteService.java:47-48). */
  IP_NOTE_APPROVAL: ["CREDIT_OFFICER", "CREDIT_HEAD", "CREDIT_COMMITTEE", "CRO", "BOARD_COMMITTEE"],
} as const;

/** Checklist item states that resolve it (ChecklistItem.java:39-42; CadService.RESOLVED). */
const CAD_RESOLVED: ReadonlySet<string> = new Set(["COMPLIED", "WAIVED"]);
const DEV_PENDING: ReadonlySet<string> = new Set(["PENDING_L1", "PENDING_L2"]);
/** WorkItemService.OPEN_STATES (:57) — the inbox is OPEN / ASSIGNED. */
const OPEN_STATES: ReadonlySet<string> = new Set(["OPEN", "ASSIGNED"]);

/* ================================================================== the row */

/** A WorkItem narrowed to the fields the rules read (WorkItem.java:42-118). */
export type WorkItemRow = {
  taskRef: string; taskType: string | null; subjectType: string | null; subjectRef: string | null;
  status: string | null; assignee: string | null; createdBy: string | null; queueKey: string | null;
  payload: Record<string, unknown>; reworkCycle: number; dueAt: string | null; slaBreached: boolean;
  createdAt: string | null;
  /** Theme J: the server's derived SLA state of an open task (ON_TRACK / ABOUT_TO_BREACH / BREACHED), else null. */
  slaState: string | null;
};

export function narrowWorkItem(raw: any): WorkItemRow | null {
  if (!raw || typeof raw !== "object") return null;
  const taskRef = str(raw.taskRef) ?? (raw.id != null ? `#${raw.id}` : null);
  if (!taskRef) return null;
  const payload = raw.payload && typeof raw.payload === "object" && !Array.isArray(raw.payload) ? raw.payload as Record<string, unknown> : {};
  return {
    taskRef, taskType: str(raw.taskType), subjectType: str(raw.subjectType), subjectRef: str(raw.subjectRef),
    status: str(raw.status), assignee: str(raw.assignee), createdBy: str(raw.createdBy), queueKey: str(raw.queueKey),
    payload, reworkCycle: num(raw.reworkCycle) ?? 0, dueAt: str(raw.dueAt), slaBreached: raw.slaBreached === true,
    slaState: str(raw.slaState),
    createdAt: str(raw.createdAt),
  };
}

export const isOpenItem = (t: WorkItemRow) => OPEN_STATES.has(up(t.status));
/** A workflow-engine stage-entry item (STAGE_<KEY> on a WorkflowInstance). */
export const isEngineItem = (t: WorkItemRow) =>
  up(t.taskType).startsWith("STAGE_") && (up(t.subjectType).replace(/_/g, "") === "WORKFLOWINSTANCE" || !!str(t.payload.stageKey));
export const engineStageKey = (t: WorkItemRow): string | null =>
  (str(t.payload.stageKey) ? up(t.payload.stageKey) : up(t.taskType).startsWith("STAGE_") ? up(t.taskType).slice(6) || null : null);
/** A return: the fresh open rework item a send-back opens (reworkCycle ≥ 1). */
export const isReturn = (t: WorkItemRow) => t.reworkCycle >= 1;

/** Subject types whose subjectRef IS the deal reference (per the writers above). */
const DEAL_SUBJECTS: ReadonlySet<string> = new Set(["CREDITDECISION", "RATING", "PRICINGEXCEPTION", "CADCASE", "WORKFLOWINSTANCE", "APPLICATION", "DEAL"]);

/** The item's OWN deal (never the active deal), or null when the item names none (a noting, an IP note …). */
export function dealRefOf(t: WorkItemRow): string | null {
  return DEAL_SUBJECTS.has(up(t.subjectType).replace(/_/g, "")) ? t.subjectRef : null;
}

/* ================================================================== where an item sits */

export type TaskKind = "DECISION" | "RATING" | "PRICING" | "CAD_DOC" | "CAD_DEVIATION" | "NOTING" | "IP_NOTE" | "ENGINE" | "OTHER";
export type TaskPlace = {
  kind: TaskKind;
  stage: TileKey;
  /** What the next act is, in the case navigator's words. */
  headline: string;
  /** The registry key of the screen that resolves it; null → the subject's own route (routeFor). */
  screen: string | null;
  focus?: string;
  /** The row's own deal; null when the item names none. */
  deal: string | null;
  /** STAGE_<KEY>: the engine stage key. */
  engineStage?: string | null;
};

/** taskType → stage, next action and the screen · focus that resolve it (plan §9 item 2). */
export function taskPlace(t: WorkItemRow): TaskPlace {
  const type = up(t.taskType);
  const p = t.payload;
  const deal = dealRefOf(t);
  if (isEngineItem(t)) {
    const key = engineStageKey(t);
    return {
      kind: "ENGINE", stage: (key && ENGINE_STAGE_TO_CASE[key]) || "other", engineStage: key, deal,
      headline: "Workflow-engine stage item", screen: "workflowtracker", focus: key ? `stage:${key}` : undefined,
    };
  }
  switch (type) {
    case "CREDIT_DECISION_APPROVAL": {
      const committee = p.committeeMode === true;
      return committee
        ? { kind: "DECISION", stage: "review", deal, headline: "Vote in the committee", screen: "committee" }
        : { kind: "DECISION", stage: "review", deal, headline: "Record the credit decision", screen: "cockpit" };
    }
    case "RATING_APPROVAL":
      return { kind: "RATING", stage: "evidence", deal, headline: "Approve the score at its required authority", screen: "risklab", focus: "tab:rating" };
    case "PRICING_EXCEPTION_APPROVAL": {
      const id = num(p.pricingExceptionId);
      return { kind: "PRICING", stage: "evidence", deal, headline: "Decide the pricing concession", screen: "pricinglab",
        focus: id != null ? `exception:${id}` : undefined };
    }
    case "CAD_DOCUMENTATION": {
      const id = num(p.cadCaseId);
      return { kind: "CAD_DOC", stage: "release", deal, headline: "Work the CAD checklist", screen: "cad", focus: id != null ? `case:${id}` : undefined };
    }
    case "CAD_DEVIATION_APPROVAL": {
      const id = num(p.cadCaseId);
      return { kind: "CAD_DEVIATION", stage: "release", deal, headline: "Decide the waiver / deviation", screen: "cad", focus: id != null ? `case:${id}` : undefined };
    }
    case "NOTING_APPROVAL": {
      const ref = str(p.notingRef) ?? t.subjectRef;
      return { kind: "NOTING", stage: "other", deal: null, headline: "Approve or reject the noting", screen: "notings", focus: ref ? `noting:${ref}` : undefined };
    }
    case "IP_NOTE_APPROVAL": {
      const ref = str(p.ipNoteRef) ?? t.subjectRef;
      return { kind: "IP_NOTE", stage: "other", deal: null, headline: "Approve or reject the IP note", screen: "ipnotes", focus: ref ? `note:${ref}` : undefined };
    }
    default:
      return { kind: "OTHER", stage: "other", deal, headline: human(t.taskType) || "Work item", screen: null };
  }
}

/* ================================================================== the CAD case a visible row reads */

export type CadViewFact = {
  id: number; status: string; createdBy: string | null;
  mandatoryTotal: number; mandatoryResolved: number;
  /** Mandatory items still open that a maker can work (not waiting on a waiver decision). */
  workable: number;
  pendingDeviations: { id: number; status: string; raisedBy: string | null; approverL1: string | null }[];
  /** All deviations, for the deviation row (its own id, status, raiser, level-1 approver). */
  deviations: { id: number; status: string; raisedBy: string | null; approverL1: string | null }[];
  /** CadService.requireNotAMaker: the items each actor complied (COMPLIED + updatedBy) and the waivers they raised that were APPROVED. */
  compliedBy: { actor: string; item: string }[];
  approvedWaiverRaisers: { actor: string; deviationId: number }[];
};
/** The page's read of one CAD case view: undefined = not read (the row is not visible). */
export type CadViewRead = { s: "ok"; v: CadViewFact } | { s: "loading" } | { s: "failed"; error: string };

/** `cad.view(id)` → the facts the rules use (CadCaseView: cadCase, items[], deviations[]). */
export function narrowCadView(raw: any): CadViewFact | null {
  const c = raw?.cadCase ?? raw?.case ?? null;
  const id = num(c?.id);
  if (!c || id == null) return null;
  const items: any[] = Array.isArray(raw?.items) ? raw.items : [];
  const devs: any[] = Array.isArray(raw?.deviations) ? raw.deviations : [];
  const deviations = devs.map((d) => ({ id: num(d?.id) ?? 0, status: up(d?.status), raisedBy: str(d?.raisedBy), approverL1: str(d?.approverL1), item: num(d?.checklistItemId) }));
  const pendingByItem = new Set(deviations.filter((d) => DEV_PENDING.has(d.status)).map((d) => d.item));
  const mandatory = items.filter((i) => i?.mandatory === true);
  const unresolved = mandatory.filter((i) => !CAD_RESOLVED.has(up(i?.status)));
  return {
    id, status: up(c.status), createdBy: str(c.createdBy),
    mandatoryTotal: mandatory.length,
    mandatoryResolved: mandatory.length - unresolved.length,
    workable: unresolved.filter((i) => !(up(i?.status) === "DEVIATION" && pendingByItem.has(num(i?.id)))).length,
    pendingDeviations: deviations.filter((d) => DEV_PENDING.has(d.status)).map(({ item: _i, ...d }) => d),
    deviations: deviations.map(({ item: _i, ...d }) => d),
    compliedBy: items.filter((i) => up(i?.status) === "COMPLIED" && str(i?.updatedBy))
      .map((i) => ({ actor: str(i.updatedBy)!, item: str(i.description) ?? str(i.code) ?? `#${i.id}` })),
    approvedWaiverRaisers: deviations.filter((d) => d.status === "APPROVED" && d.raisedBy).map((d) => ({ actor: d.raisedBy!, deviationId: d.id })),
  };
}

/** A pricing exception as the page's domain read states it (optimiser.pendingExceptions: status, approverL1). */
export type PricingExceptionRead = { status: string | null; approverL1: string | null } | null;

/* ================================================================== the viewer's stance */

export type Bucket = "mine" | "waiting" | "blocked";
export const BUCKETS: readonly Bucket[] = ["mine", "waiting", "blocked"];

export type TaskClass = {
  place: TaskPlace;
  bucket: Bucket;
  /** One sentence: why the row sits where it does (the stance). */
  stance: string;
  /** The SoD rule that moved it to Waiting on others (quoted as the server states it). */
  sod?: string;
  /** The owner is a convention, not a server gate. */
  convention?: boolean;
  /** The owner, as the row names it (a role / authority / person). */
  owner: string;
  /** What holds the case's next step on this item, quoted from the record (null = nothing it states). */
  blockedBy: { text: string; code?: string } | null;
  /** The record says the act is already done while the item is still open. */
  stale?: string;
  /** The viewer holds the rule but their workspace scope does not include the screen. */
  scopeGap?: boolean;
  /** A per-row read (the CAD case) is in flight or failed — said, never guessed. */
  note?: string;
};

const CONVENTION_NOTE = " (by convention; the server does not gate this role)";

/**
 * The viewer's stance on one queue item (plan §9 item 2), authority first, then SoD, then scope — a hint
 * exactly like a GateButton pre-check; the server stays the gate.
 *  - `cadView`: the CAD case view the page read for a VISIBLE CAD row (undefined when not read).
 *  - `pricing`: the pricing exception as the page's own pending-exceptions read states it (L1 ≠ L2).
 */
export function classifyTask(t: WorkItemRow, viewer: Viewer, cadView?: CadViewRead, more?: { pricing?: PricingExceptionRead }): TaskClass {
  const place = taskPlace(t);
  const p = t.payload;
  const firstCycle = t.reworkCycle < 1;
  const maker = firstCycle ? t.createdBy : null;
  const mine = (owner: string, stance: string, extra: Partial<TaskClass> = {}): TaskClass => ({ place, bucket: "mine", owner, stance, blockedBy: null, ...extra });
  const waiting = (owner: string, stance: string, extra: Partial<TaskClass> = {}): TaskClass => ({ place, bucket: "waiting", owner, stance, blockedBy: null, ...extra });
  const scope = (c: TaskClass): TaskClass => {
    if (c.bucket !== "mine" || !place.screen || viewer.canOpen(place.screen)) return c;
    return { ...c, scopeGap: true, stance: `You hold the authority (${c.owner}); your workspace scope does not include ${viewer.labelOf?.(place.screen) ?? place.screen}` };
  };

  // Someone else's row (My team): it waits on its assignee, whatever the rule says.
  if (t.assignee && !viewer.same(t.assignee, viewer.actor)) {
    return waiting(t.assignee, `Assigned to ${t.assignee}`);
  }
  if (!viewer.roles.length) {
    return waiting("the server", "Your roles are not known; the server decides");
  }

  switch (place.kind) {
    case "DECISION": {
      const auth = str(p.requiredAuthority);
      const committee = p.committeeMode === true;
      const owner = auth ? human(auth) : "the routed authority (not stated on the item)";
      const holds = !!auth && viewer.meets(auth) && (!committee || viewer.holdsAny(WORK_ROLE_SETS.COMMITTEE_VOTE));
      if (!auth) return waiting(owner, "The queue item states no required authority; the server decides at the gate");
      if (!holds) return waiting(owner, `Waiting on ${owner}${committee ? " (a committee member holding COMMITTEE_VOTE)" : ""}`);
      // The engine excludes the router from the committee's round (WorkflowEngine.recordApproval; DecisionService
      // :700 for the convergence path). A single-signatory decide has no router exclusion server-side.
      if (committee && maker && viewer.same(maker, viewer.actor)) {
        const sod = "You routed this decision; the router may not vote (SoD)";
        return waiting(owner, sod, { sod });
      }
      return scope(mine(owner, `You hold ${owner}`));
    }
    case "RATING": {
      const auth = str(p.requiredAuthority);
      const owner = auth ? human(auth) : "the confirm authority (not stated on the item)";
      if (!auth) return waiting(owner, "The queue item states no required authority; the server decides at the gate");
      if (!viewer.meets(auth)) return waiting(owner, `Waiting on ${owner}`);
      // RiskService.confirmRating :586-597 refuses the overrider / the person who moved the grade; the item does
      // not say whether the grade was moved by a person, so no SoD is claimed here — the server checks.
      return scope(mine(owner, `You hold ${owner}`));
    }
    case "PRICING": {
      // PricingExceptionService :183-187 names it `authority` (not requiredAuthority).
      const auth = str(p.authority);
      const owner = auth ? human(auth) : "the concession's authority (not stated on the item)";
      if (!auth) return waiting(owner, "The queue item states no required authority; the server decides at the gate");
      if (!viewer.meets(auth)) return waiting(owner, `Waiting on ${owner}`);
      if (maker && viewer.same(maker, viewer.actor)) {
        const sod = "You proposed this concession; the proposer may not approve it (SoD)";
        return waiting(owner, sod, { sod });
      }
      const x = more?.pricing;
      if (x && up(x.status) === "PENDING_L2" && viewer.same(x.approverL1, viewer.actor)) {
        const sod = "You approved level 1; level 2 must be a different person (SoD)";
        return waiting(owner, sod, { sod });
      }
      return scope(mine(owner, `You hold ${owner}`));
    }
    case "CAD_DOC":
      return scope(classifyCadDoc(t, place, viewer, cadView));
    case "CAD_DEVIATION":
      return scope(classifyCadDeviation(t, place, viewer, maker, cadView));
    case "NOTING": {
      const role = str(p.approverRole);
      const owner = role ? human(role) : "the noting's approver (not stated on the item)";
      // NotingService.approve :170-176 — approver ≠ raiser, then the routed authority / role.
      const holds = !!role && (viewer.holdsAny([up(role)]) || viewer.meets(role));
      if (!holds) return waiting(owner, role ? `Waiting on ${owner}` : "The queue item states no approver role; the server decides");
      if (maker && viewer.same(maker, viewer.actor)) {
        const sod = "You raised this noting; the raiser may not approve it (SoD)";
        return waiting(owner, sod, { sod });
      }
      return scope(mine(owner, `You hold ${owner}`));
    }
    case "IP_NOTE": {
      const owner = "a credit approval authority (credit officer or above)";
      if (!viewer.holdsAny(WORK_ROLE_SETS.IP_NOTE_APPROVAL)) return waiting(owner, `Waiting on ${owner}`);
      if (maker && viewer.same(maker, viewer.actor)) {
        const sod = "You raised this IP note; the raiser may not approve it (SoD)";
        return waiting(owner, sod, { sod });
      }
      return scope(mine(owner, "You hold a credit approval authority"));
    }
    case "ENGINE":
      // Folded away by the page; never a status source. Classified for completeness only.
      return waiting(t.assignee ?? "the engine's queue", "A workflow-engine stage item: tracker rows close when their stage closes, on the domain act");
    default:
      // No rule is known for this type: an item assigned to the viewer is theirs; the screen that resolves it decides.
      return t.assignee
        ? mine(t.assignee, "Assigned to you; the screen that resolves it decides who may act")
        : waiting(t.queueKey ? `the ${t.queueKey} queue` : "its queue", `Unclaimed in ${t.queueKey ?? "its queue"}`);
  }
}

function classifyCadDoc(t: WorkItemRow, place: TaskPlace, viewer: Viewer, cadView?: CadViewRead): TaskClass {
  const makerLane = "the CAD maker lane (CAD_ITEM_UPDATE)";
  const checker = "a CAD checker (CAD_OPS, CAD_HEAD or CREDIT_ADMIN) who is not a maker of the case";
  const base = (holds: boolean): TaskClass => holds
    ? { place, bucket: "mine", owner: makerLane, stance: "You hold the CAD maker lane", blockedBy: null }
    : { place, bucket: "waiting", owner: "CAD operations", stance: "Waiting on CAD operations", blockedBy: null };
  const holdsMaker = viewer.holdsAny(WORK_ROLE_SETS.CAD_ITEM_UPDATE);
  if (!cadView) return base(holdsMaker);
  if (cadView.s === "loading") return { ...base(holdsMaker), note: "Reading the CAD case…" };
  if (cadView.s === "failed") return { ...base(holdsMaker), note: `The CAD case could not be read — ${cadView.error}` };
  const v = cadView.v;
  const of = `${v.mandatoryResolved} of ${v.mandatoryTotal} mandatory resolved`;
  if (v.status === "COMPLETED" || v.status === "LIMIT_RELEASED") {
    return { place, bucket: "waiting", owner: "nobody", stance: `Nothing to act on here: CAD case #${v.id} reads ${v.status}`,
      blockedBy: null, stale: `CAD case #${v.id} reads ${v.status}; this queue item was not closed with it` };
  }
  const unresolved = v.mandatoryTotal - v.mandatoryResolved;
  if (unresolved === 0) {
    // CadService.complete :745-757 — CAD_CHECKER_ROLES, and not a maker: whoever complied an item, or raised a waiver that was approved.
    const p2 = { ...place, headline: "Complete the CAD checklist" };
    if (!viewer.holdsAny(WORK_ROLE_SETS.CAD_CHECKER)) return { place: p2, bucket: "waiting", owner: checker, stance: `Waiting on ${checker}`, blockedBy: null };
    const complied = v.compliedBy.find((x) => viewer.same(x.actor, viewer.actor));
    const waived = v.approvedWaiverRaisers.find((x) => viewer.same(x.actor, viewer.actor));
    if (complied || waived) {
      const sod = complied
        ? `You complied checklist item '${complied.item}'; a maker may not complete the case (SoD)`
        : `You raised waiver #${waived!.deviationId}; a maker may not complete the case (SoD)`;
      return { place: p2, bucket: "waiting", owner: checker, stance: sod, sod, blockedBy: null };
    }
    return { place: p2, bucket: "mine", owner: "a CAD checker", stance: "You hold a CAD checker role", blockedBy: { text: `${of} — ready to complete` } };
  }
  if (v.workable === 0 && v.pendingDeviations.length) {
    const d = v.pendingDeviations[0];
    const level = d.status === "PENDING_L2" ? 2 : 1;
    return { place, bucket: "blocked", owner: `the waiver's level-${level} approver`,
      stance: `Blocked: waiver #${d.id} awaits its level-${level} decision`,
      blockedBy: { code: "409", text: `Waiver #${d.id} awaiting level ${level}${v.pendingDeviations.length > 1 ? ` (+${v.pendingDeviations.length - 1} more)` : ""} — CAD complete refuses (409 "mandatory item(s) not complied/waived") until it is decided` } };
  }
  const waiver = v.pendingDeviations.length
    ? `; waiver #${v.pendingDeviations[0].id} awaits its level-${v.pendingDeviations[0].status === "PENDING_L2" ? 2 : 1} decision${v.pendingDeviations.length > 1 ? ` (+${v.pendingDeviations.length - 1} more)` : ""}`
    : "";
  return { ...base(holdsMaker), blockedBy: { text: `${plural(unresolved, "mandatory item")} unresolved (${of})${waiver} — CAD complete refuses until every one is complied or waived` } };
}

function classifyCadDeviation(t: WorkItemRow, place: TaskPlace, viewer: Viewer, maker: string | null, cadView?: CadViewRead): TaskClass {
  // CadService.decideDeviation :676-715 — raiser ≠ approver, L1 ≠ L2; no role gate was verified (CONVENTION).
  const owner = "Credit / CAD (the waiver's approver)";
  const lanes = ["CREDIT", "CAD"];
  const holds = lanes.some((l) => viewer.lanes.includes(l));
  const id = num(t.payload.deviationId);
  const dv = cadView?.s === "ok" && id != null ? cadView.v.deviations.find((d) => d.id === id) : undefined;
  const raiser = dv?.raisedBy ?? maker;
  const note = cadView?.s === "loading" ? "Reading the CAD case…" : cadView?.s === "failed" ? `The CAD case could not be read — ${cadView.error}` : undefined;
  if (dv && !DEV_PENDING.has(dv.status)) {
    return { place, bucket: "waiting", owner: "nobody", stance: `Nothing to act on here: waiver #${dv.id} reads ${dv.status}`, blockedBy: null,
      stale: `Waiver #${dv.id} reads ${dv.status}; this queue item was not closed with it` };
  }
  const level = dv?.status === "PENDING_L2" ? 2 : dv ? 1 : null;
  const p2 = level ? { ...place, headline: `Decide the waiver / deviation (level ${level})` } : place;
  if (!holds) return { place: p2, bucket: "waiting", owner, stance: `Waiting on ${owner}${CONVENTION_NOTE}`, convention: true, blockedBy: null, note };
  if (raiser && viewer.same(raiser, viewer.actor)) {
    const sod = "You raised this waiver; the raiser may not approve it (SoD)";
    return { place: p2, bucket: "waiting", owner, stance: sod, sod, convention: true, blockedBy: null, note };
  }
  if (level === 2 && dv && viewer.same(dv.approverL1, viewer.actor)) {
    const sod = "You approved level 1; level 2 must be a different person (SoD)";
    return { place: p2, bucket: "waiting", owner, stance: sod, sod, convention: true, blockedBy: null, note };
  }
  return { place: p2, bucket: "mine", owner, stance: `Your lane decides it${CONVENTION_NOTE}`, convention: true, blockedBy: null, note };
}

/* ================================================================== engine items: stale against the deal */

export type EngineStale = { engineStage: StageKey; dealStage: StageKey | null; dealStatus: string };

/**
 * STALE when the engine item's stage sorts BEFORE the stage the deal's recorded status points at, or the deal
 * is WITHDRAWN (plan §9 item 3). Unknown engine key or unknown deal status → null (not judged, never guessed).
 */
export function engineStale(t: WorkItemRow, dealStatus: string | null | undefined): EngineStale | null {
  const key = engineStageKey(t);
  const engineStage = key ? ENGINE_STAGE_TO_CASE[key] : undefined;
  const status = up(dealStatus);
  if (!engineStage || !status) return null;
  if (status === "WITHDRAWN") return { engineStage, dealStage: null, dealStatus: status };
  const dealStage = DEAL_STATUS_TO_CASE[status];
  if (!dealStage) return null;
  return STAGE_SEQUENCE.indexOf(engineStage) < STAGE_SEQUENCE.indexOf(dealStage) ? { engineStage, dealStage, dealStatus: status } : null;
}

/* ================================================================== ageing (checked in the browser) */

const DAY_MS = 86_400_000;
/** Calendar days since createdAt (floor), checked in the browser. null when createdAt is not stated. */
export function ageDays(createdAt: string | null | undefined, nowMs: number): number | null {
  const t = createdAt ? Date.parse(createdAt) : NaN;
  return Number.isFinite(t) ? Math.max(0, Math.floor((nowMs - t) / DAY_MS)) : null;
}
/** dueAt is before now — checked in the browser, never the server's SLA flag (slaBreached). */
export function pastDueInBrowser(t: WorkItemRow, nowMs: number): boolean {
  const d = t.dueAt ? Date.parse(t.dueAt) : NaN;
  return Number.isFinite(d) && d < nowMs;
}

export type QueueRow = { item: WorkItemRow; cls: TaskClass };

/** Default sort (plan §9 item 1): server SLA breached first, then stage order (Other last), then due date (none last), then oldest. */
export function sortQueue<R extends QueueRow>(rows: R[]): R[] {
  const due = (r: R) => { const d = r.item.dueAt ? Date.parse(r.item.dueAt) : NaN; return Number.isFinite(d) ? d : Infinity; };
  const made = (r: R) => { const d = r.item.createdAt ? Date.parse(r.item.createdAt) : NaN; return Number.isFinite(d) ? d : Infinity; };
  return [...rows].sort((a, b) =>
    (Number(b.item.slaBreached) - Number(a.item.slaBreached))
    || (stageRank(a.cls.place.stage) - stageRank(b.cls.place.stage))
    || (due(a) - due(b))
    || (made(a) - made(b))
    || a.item.taskRef.localeCompare(b.item.taskRef));
}

export type BucketCounts = Record<Bucket | "all", number>;
/** The four tab counts; mine + waiting + blocked === all by construction. */
export function bucketCounts(rows: QueueRow[]): BucketCounts {
  const c: BucketCounts = { mine: 0, waiting: 0, blocked: 0, all: rows.length };
  for (const r of rows) c[r.cls.bucket]++;
  return c;
}
export function tileCounts(rows: QueueRow[]): Record<TileKey, number> {
  const c = Object.fromEntries(TILE_KEYS.map((k) => [k, 0])) as Record<TileKey, number>;
  for (const r of rows) c[r.cls.place.stage]++;
  return c;
}

/** Ageing & blockers (plan §9 item 6) over the domain rows — no new reads; escalation owner is NOT STATED. */
export function ageing(rows: QueueRow[], nowMs: number): { slaBreached: number; pastDueBrowser: number; blocked: number; oldestDays: number | null } {
  let oldest: number | null = null;
  for (const r of rows) { const a = ageDays(r.item.createdAt, nowMs); if (a != null && (oldest == null || a > oldest)) oldest = a; }
  return {
    slaBreached: rows.filter((r) => r.item.slaBreached).length,
    pastDueBrowser: rows.filter((r) => pastDueInBrowser(r.item, nowMs)).length,
    blocked: rows.filter((r) => r.cls.bucket === "blocked").length,
    oldestDays: oldest,
  };
}

/* ================================================================== Cases I am working */

export type DealLite = { reference: string; counterpartyRef: string | null; counterpartyName: string | null; status: string | null; updatedAt: string | null };
export type CaseWorked = { ref: string; counterpartyName: string | null; status: string | null; stage: StageKey | null; items: number; rm: boolean };

/**
 * The distinct deals among my open DOMAIN items (engine stage items excluded: their stage does not follow the
 * deal), then the live deals of counterparties I own as RM — at most `limit` (plan §9 item 4). With
 * `dealsKnown` (the deal list was read), an item whose subject is not on the deal list is not a case and is
 * left out; without it, every named deal is kept (nothing is dropped on a failed read).
 */
export function casesIWork(items: WorkItemRow[], deals: DealLite[], myCounterpartyRefs: ReadonlySet<string>, limit = 12, dealsKnown = true): CaseWorked[] {
  const byRef = new Map(deals.map((d) => [d.reference, d]));
  const out = new Map<string, CaseWorked>();
  for (const t of items) {
    if (!isOpenItem(t) || isEngineItem(t)) continue;
    const ref = dealRefOf(t);
    if (!ref) continue;
    const d = byRef.get(ref);
    if (!d && dealsKnown) continue;
    const cur = out.get(ref);
    if (cur) { cur.items++; continue; }
    out.set(ref, { ref, counterpartyName: d?.counterpartyName ?? str(t.payload.counterpartyName), status: d?.status ?? null,
      stage: dealStageOf(d?.status), items: 1, rm: !!d?.counterpartyRef && myCounterpartyRefs.has(d.counterpartyRef) });
  }
  const fromItems = [...out.values()].sort((a, b) => b.items - a.items || a.ref.localeCompare(b.ref));
  const rmDeals = deals
    .filter((d) => d.counterpartyRef && myCounterpartyRefs.has(d.counterpartyRef) && !out.has(d.reference) && !DEAL_CLOSED_STATUSES.has(up(d.status)))
    .sort((a, b) => String(b.updatedAt ?? "").localeCompare(String(a.updatedAt ?? "")) || a.reference.localeCompare(b.reference))
    .map((d): CaseWorked => ({ ref: d.reference, counterpartyName: d.counterpartyName, status: d.status, stage: dealStageOf(d.status), items: 0, rm: true }));
  return [...fromItems, ...rmDeals].slice(0, limit);
}

/* ================================================================== domain vs queue */

export type QueueMismatch = { what: string; queueRows: number; domainLabel: string; domain: number };

/**
 * The queue mirror is best-effort (plan §9 item 7): where a domain card and the queue rows of the same type
 * disagree, say so — never reconcile them in the browser. Only pairs whose two reads both succeeded are passed.
 */
export function queueMismatches(pairs: { what: string; taskType: string; domainLabel: string; domain: number | null }[], items: WorkItemRow[]): QueueMismatch[] {
  const open = items.filter(isOpenItem);
  const out: QueueMismatch[] = [];
  for (const p of pairs) {
    if (p.domain == null) continue;
    const n = open.filter((t) => up(t.taskType) === up(p.taskType)).length;
    if (n !== p.domain) out.push({ what: p.what, queueRows: n, domainLabel: p.domainLabel, domain: p.domain });
  }
  return out;
}
