/**
 * case-next-action.tsx — a next step (case-rules.ts nextSteps) → what the Next-action strip and card say:
 * headline, owner, the viewer's stance, "This records …", "Then: …", what blocks it, and the one link to
 * the owning screen (docs/CASE-NAV-PLAN.md §7.2–7.3; UI contract §7.2a).
 *
 * It NEVER performs the act: its only control is a NavLink to the screen that owns the gate, where the
 * GateButton and the server decide. Where a gate already states its consequence (pages/gate-consequence.tsx,
 * imported, not edited) that sentence is quoted. Every other step carries a NON_GATE sentence below, each
 * read off the server code it names — no gate is claimed that the server does not hold:
 *   addFacility      OriginationController POST /applications/{ref}/facilities (:200) has no role gate;
 *                    ProtectedAction.ORIGINATE gates only deal creation (:86). Routing counts main-line facilities.
 *   fxUnknown        DecisionService.initiate converts each facility at limit-service FX and refuses (409) when a
 *                    rate is unknown (DealEnvelope totalProposedBasis FX_UNAVAILABLE).
 *   attachDocuments  OriginationController document upload: no role gate; classification is advisory.
 *   spread           the spread grid: no role gate; overrides need a reason; confirm is a maker-checker gate.
 *   simulatedSpread  origination confirmSpread refuses a spread holding a SIMULATED cell (409 SIMULATED_SPREAD).
 *   rate / capital / price   RiskController rate / capital / price: deterministic engines, not role-gated.
 *   pricingException PricingExceptionService: requiredAuthority per level; proposer ≠ approver, L1 ≠ L2.
 *   proposal         CreditProposal generate: versioned, read-only over the record; routing does not require it.
 *   committeeVote    WorkflowEngine.recordApproval (COMMITTEE_VOTE, router excluded); without the round read the
 *                    tally is not stated here.
 *   openCad          CadService.initiate: a named actor only — the sanction is checked at limit release (CadService.limitRelease).
 *   deviationApproval CadService.decideDeviation: raiser ≠ approver, L1 ≠ L2 (no verified role gate yet).
 *   workChecklist    CadService.updateItem: CAD_ITEM_UPDATE soft gate (CadService.java:577-586).
 *   buildLimitTree   limit-service build: the tree is built from the deal's facilities; release_required_for_utilisation
 *                    at BUILD time decides whether nodes start SANCTIONED or ACTIVE.
 *   requestDrawdown  DisbursementService.request: DISBURSEMENT_REQUEST {CREDIT_OPS}; nothing is booked until release.
 *   covenantBreach / merItem / collectionsCase / ratingReview: each remediation is a human-gated act on its own screen.
 */
import { type ReactNode } from "react";
import { canOpen, type AppCtx } from "./app-context";
import { canRole, meetsAuthority, sameActor } from "./authz";
import { personasFor } from "./role-scope";
import { screenMeta } from "./screens";
import { fmt } from "./api";
import { viewerStance, type NbaStep, type Stance, type Viewer } from "./case-rules";
import type { CaseStateResult } from "./case-state";
import {
  cadCompleteConsequence, decideConsequence, drawdownAuthorizeConsequence, drawdownReleaseConsequence,
  limitReleaseConsequence, ratingConfirmConsequence, routeConsequence, spreadConfirmConsequence, type Consequence,
} from "./pages/gate-consequence";

/** The badge every Next-action panel carries: it is a rule's reading of the records, not a record and not AI. */
export const RULE_DERIVED_LABEL = "RULE-DERIVED · NOT A RECORD";

/** The viewer, with the authz helpers injected (case-rules.ts Viewer). See-all is not a role. */
export function buildViewer(ctx: Pick<AppCtx, "actor" | "roles" | "aiEnabled" | "workspace">): Viewer {
  const roles = (ctx.roles ?? []).map((r) => String(r).toUpperCase());
  return {
    actor: ctx.actor ?? "",
    roles,
    lanes: personasFor(ctx.actor ?? "", roles),
    canOpen: (key) => canOpen(key, ctx),
    labelOf: (key) => screenMeta(key)?.label ?? key,
    holdsAny: (set) => roles.some((r) => set.includes(r)),
    meets: (a) => meetsAuthority(roles, a),
    atLeast: (min) => canRole(min, roles),
    same: (a, b) => sameActor(a, b),
  };
}

/** What each non-gate step records (or does not), read off the server code in the header comment. */
export const NON_GATE: Record<string, Consequence> = {
  addFacility: { consequence: "a proposed facility on the deal — the facility endpoint has no role gate; routing counts the main-line facilities (sublimits sit inside their parent)",
    nextOwner: "Credit analyst · documents and the spread" },
  fxUnknown: { consequence: "nothing on this deal — routing refuses it (409) while limit-service states no rate for a facility currency",
    nextOwner: "Limits operations · the EOD FX refresh" },
  attachDocuments: { consequence: "the deal's documents — classification and extraction are advisory until a human confirms them",
    nextOwner: "Credit analyst · spread the financials" },
  spread: { consequence: "a draft spread with cell provenance — nothing is of record until a checker confirms it",
    nextOwner: "Credit officer · confirm the spread (maker ≠ checker)" },
  simulatedSpread: { consequence: "nothing yet — a spread holding a SIMULATED cell can never be confirmed (409 SIMULATED_SPREAD); replace the cell from a source",
    nextOwner: "Credit analyst · then the spread's checker" },
  rate: { consequence: "a proposed rating on the confirmed spread — the deterministic scorecard; it is not of record until confirmed",
    nextOwner: "Credit officer · confirm the rating" },
  capital: { consequence: "the capital projection on the confirmed rating — a deterministic figure from the capital pack",
    nextOwner: "Credit analyst · price the deal" },
  price: { consequence: "the RAROC pricing of record — deterministic; the optimiser beside it never moves it",
    nextOwner: "Credit analyst / credit officer · route for approval" },
  pricingException: { consequence: "a decision on the pricing concession at its required authority — the proposer may not approve it and level 2 differs from level 1",
    nextOwner: "The next level, when the concession needs two" },
  proposal: { consequence: "a new, versioned credit proposal over the record — routing does not require it and the decision pins no proposal version",
    nextOwner: "Credit analyst / credit officer · route for approval" },
  committeeVote: { consequence: "one committee member's vote — the committee's round could not be read here, so the tally is not stated; only approving votes reaching the quorum record the decision",
    nextOwner: "The committee · the Committee Room shows the round" },
  openCad: { consequence: "a CAD case with its checklist from the master — the server requires a named actor; the sanction is checked at limit release, not when the case opens",
    nextOwner: "CAD operations · work the checklist" },
  deviationApproval: { consequence: "a decision on the waiver / deviation — the raiser may not approve it and level 2 differs from level 1",
    nextOwner: "CAD operations · the checklist" },
  workChecklist: { consequence: "checklist items as complied, waived or deviated — CAD_ITEM_UPDATE is a soft gate on the CAD maker lane",
    nextOwner: "A CAD checker who is not a maker of the case · complete the checklist" },
  buildLimitTree: { consequence: "the deal's limit tree — whether its nodes start SANCTIONED (release required) or ACTIVE is fixed at build time by the limit pack",
    nextOwner: "CAD checker · limit release" },
  requestDrawdown: { consequence: "a drawdown request (DRAFT) — nothing is booked on the limit ledger until a third person releases it",
    nextOwner: "Credit officer · authorise (not the requester)" },
  covenantBreach: { consequence: "the covenant remediation on the Covenants screen — the deterministic recompute is the arbiter",
    nextOwner: "Credit officer · the action's approval" },
  merItem: { consequence: "the MER item's submission, verification or waiver — verifier ≠ submitter, waiver ≠ owner",
    nextOwner: "A verifier who is not the submitter" },
  collectionsCase: { consequence: "the collections case's next act on the Deal Workspace — COLLECTIONS_UPDATE gates it",
    nextOwner: "Collections head · legal / write-off where it applies" },
  ratingReview: { consequence: "the rating review's completion or an exception — a re-rate makes a new rating, not a changed one",
    nextOwner: "Credit officer · confirm the new rating" },
  approveOverride: { consequence: "the grade and PD as the confirmed rating of record, in your name — DoA routing reads it and its validity period starts",
    nextOwner: "Routing for approval (DoA)" },
};

export type StepText = {
  headline: string;
  owner: string;
  stance: Stance;
  consequence: Consequence;
  /** The owning screen's label, focus and counterparty for the one link (null: no control). */
  link: { to: string; label: string; focus?: string; cp?: string } | null;
  blockedBy?: { code: string; text: string };
};

/** A step → its text, quoting gate-consequence.tsx where the gate states its own consequence. */
export function describeStep(step: NbaStep, cs: CaseStateResult, viewer: Viewer): StepText {
  const rating = cs.raw.summary?.rating ?? null;
  const d = cs.decisionRow;
  const fail = (s: string) => cs.failed.includes(s as any);
  let c: Consequence;
  switch (step.key) {
    case "confirmSpread": c = spreadConfirmConsequence(); break;
    case "confirmRating": c = ratingConfirmConsequence(rating, cs.facts.decision.s === "ok" ? d : cs.facts.decision.s === "none" ? null : undefined); break;
    case "route": c = routeConsequence(rating, d); break;
    case "decide": {
      const a = decideConsequence("APPROVE", d);
      c = { consequence: <>{a.consequence}. Decline / Refer back close the decision</>, nextOwner: a.nextOwner };
      break;
    }
    case "committeeVote": {
      const r = cs.raw.round;
      c = cs.facts.round.s === "ok" && r ? decideConsequence("APPROVE", d, { approvals: r.approvals ?? 0, quorum: r.quorum ?? 0, satisfied: r.satisfied }) : NON_GATE.committeeVote;
      break;
    }
    case "declined": c = { consequence: "nothing: the decision is closed", nextOwner: decideConsequence("DECLINE", d).nextOwner }; break;
    case "completeCad": c = cadCompleteConsequence(); break;
    case "limitRelease": c = limitReleaseConsequence(cs.raw.release, fail("release")); break;
    case "authorizeDrawdown": {
      const x = (cs.facts.drawdowns.s === "ok" ? cs.facts.drawdowns.v : []).find((y) => y.id === step.ref?.drawdownId);
      c = x ? drawdownAuthorizeConsequence(x, x.amount != null && x.currency ? fmt.money(x.amount, x.currency) : "amount not stated", x.facilityRef ?? "the facility", x.milestoneSequence != null)
        : { consequence: "your authorisation of this drawdown" };
      break;
    }
    case "releaseDrawdown": {
      const x = (cs.facts.drawdowns.s === "ok" ? cs.facts.drawdowns.v : []).find((y) => y.id === step.ref?.drawdownId);
      c = x ? drawdownReleaseConsequence(x, x.amount != null && x.currency ? fmt.money(x.amount, x.currency) : "amount not stated", x.facilityRef ?? "the facility", cs.raw.release, fail("release"))
        : { consequence: "the release of this drawdown" };
      break;
    }
    default: c = NON_GATE[step.key] ?? { consequence: step.terminal ? step.headline : "the act on its own screen, where the server decides" };
  }
  const stance = viewerStance(step, viewer);
  const link = step.screen && stance.control !== "none"
    ? { to: step.screen, label: screenMeta(step.screen)?.label ?? step.screen, focus: step.focus,
        cp: step.carryCp ? (cs.deal?.counterpartyRef ?? undefined) : undefined }
    : null;
  return { headline: step.headline, owner: step.owner.label, stance, consequence: c, link, blockedBy: step.blockedBy };
}

/** The first clause of a consequence (the strip shows it; the full text sits behind an InfoDot). */
export function firstClause(node: ReactNode): ReactNode {
  if (typeof node !== "string") return node;
  const i = node.search(/ — |; |\. /);
  return i > 0 ? node.slice(0, i) : node;
}

/** "Your open item: <type> · <taskRef>" rows: the viewer's own open WorkItems on the deal (excluding engine stage items). */
export function viewerOpenItems(cs: CaseStateResult, viewer: Viewer): { taskRef: string; taskType: string }[] {
  if (cs.facts.tasks.s !== "ok") return [];
  return cs.facts.tasks.v
    .filter((t) => ["OPEN", "ASSIGNED"].includes(String(t.status ?? "").toUpperCase()) && String(t.subjectType ?? "").toUpperCase() !== "WORKFLOWINSTANCE")
    .filter((t) => viewer.same(t.assignee, viewer.actor))
    .map((t) => ({ taskRef: t.taskRef, taskType: String(t.taskType ?? "item").replace(/_/g, " ") }))
    .slice(0, 3);
}
