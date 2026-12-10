/**
 * What each credit-consequential gate RECORDS and who acts next (UI contract §7.2a), stated by the page
 * that knows the deal — replacing ui.tsx's per-label defaults wherever the page can say more.
 *
 * Every sentence was read off the endpoint the gate posts, not inferred:
 *   - spread confirm   origination confirmSpread: maker ≠ checker; a SIMULATED cell is refused.
 *   - rating confirm   RiskService.confirm: the confirmed grade is what DecisionService.initiate routes on
 *                      (it refuses an unconfirmed rating); a decision already routed keeps its own finalGrade.
 *   - route / re-route DecisionService.initiate: a NEW CreditDecision PENDING_APPROVAL, routed on the deal
 *                      total in the DOA_MATRIX currency (limit-service FX); a committee-class authority is
 *                      convened in committee mode (quorum ≥ 2) with the router excluded from voting. The
 *                      previous decision stays on the record; `latest` (what CAD release reads) is the new one.
 *                      limit-service evaluates the exposure norms (B4) as it routes; a breach lifts the required
 *                      authority (the page passes the preview's sentence, ExposureNorms.normsConsequence).
 *   - decide           single signatory: decide() records the outcome at once. Committee: a vote is routed
 *                      into the engine's approval gate; only an APPROVING vote counts, and the decision is
 *                      recorded (decidedBy COMMITTEE, Approve — or Approve with conditions when any approving
 *                      vote of the round is one) only when the approving votes reach the quorum.
 *                      A dissent (Decline / Refer back) never records a decision; on a round whose quorum is
 *                      already met, a dissent is refused and an approving request finalises from the round.
 *   - CAD complete     CadService.complete: refused unless every mandatory item is complied / waived, and
 *                      refused to a maker of the case; limit release needs a CAD checker under a sanction.
 *   - limit release    CadService.limitRelease → limit-service releaseApplication; whether that is what makes
 *                      the line usable is the deal's release posture (LimitReleaseStatus), never assumed.
 *   - drawdown         authorise: the CP gate (and a PF milestone) is checked, nothing is booked; release: a
 *                      cross-currency draw is re-quoted at live FX, then utilised on the facility's limit node (a
 *                      reversal undoes it); request, authorise and release are three different people.
 *   - conditions       a conditional approval's free-text conditions are recorded on the decision; only
 *                      structured conditions of sanction (not sent by this UI) feed the CP register.
 *
 * The browser decides nothing here: every count and state is quoted from the read the page already holds.
 */
import { type ReactNode } from "react";
import { authorityLabel } from "../authz";
import { type LimitReleaseStatus } from "../api";
import { releasePosture } from "./LimitReleaseStatus";

export type Consequence = { consequence: ReactNode; nextOwner?: ReactNode };

const APPROVING = new Set(["APPROVE", "CONDITIONAL_APPROVE"]);
const OUTCOME_LABEL: Record<string, string> = {
  APPROVE: "Approve", CONDITIONAL_APPROVE: "Approve with conditions", DECLINE: "Decline", REFER: "Refer back",
};
const label = (o: string) => OUTCOME_LABEL[o] ?? o.replace(/_/g, " ");
const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/* ------------------------------------------------------------------ spread */

export function spreadConfirmConsequence(): Consequence {
  return {
    consequence: "the spread as the financials of record, in your name (maker ≠ checker) — rating, capital and pricing are computed on these figures, and they lock once the deal is past pricing or routed",
    nextOwner: "Credit analyst · rate the deal on the confirmed spread (Deal Workspace · rating)",
  };
}

/* ------------------------------------------------------------------ rating */

/** `latest` is the deal's latest credit decision (null when never routed; undefined when not read). */
export function ratingConfirmConsequence(rating: any, latest: any | null | undefined): Consequence {
  const g = rating?.finalGrade ?? "—";
  const consequence = `grade ${g} as the confirmed rating of record, in your name — its validity period starts, and a routing reads this grade`;
  if (latest === undefined) return { consequence, nextOwner: "Routing for approval (DoA) on the confirmed rating — whether the deal is already routed was not read" };
  if (!latest) return { consequence, nextOwner: "Credit analyst · route for approval (DoA) — the routing reads this confirmed grade" };
  const routedOn = latest.finalGrade ? `grade ${latest.finalGrade}` : "a grade the decision read does not state";
  if (latest.status === "DECIDED") {
    return { consequence, nextOwner: `Nothing re-decides decision #${latest.id} (${label(String(latest.outcome ?? "decided"))}, on ${routedOn}); only a re-route makes a new credit decision on this grade` };
  }
  return { consequence, nextOwner: `${authorityLabel(latest.requiredAuthority) || "The routed authority"} · decision #${latest.id}, routed on ${routedOn}, keeps that grade unless the deal is re-routed` };
}

/* ------------------------------------------------------------------ routing */

/**
 * The first route (`existing` null) or a re-route over `existing`. `norms` is the exposure-norm sentence the page
 * built from the read-only preview (ExposureNorms.normsConsequence); without it the generic rule is stated.
 */
export function routeConsequence(rating: any, existing: any | null, norms?: string | null): Consequence {
  const g = rating?.finalGrade ? `grade ${rating.finalGrade}` : "the confirmed grade";
  const normText = norms ?? "limit-service evaluates the exposure norms (sector, unsecured, geography, single-name and group) as it routes, and a breach lifts the required authority to the one the norm names";
  const base = `on the confirmed ${g} and the deal total in the DoA matrix currency (main-line facilities at limit-service FX) — the DoA matrix resolves the required authority; ${normText}; a committee-class authority convenes a committee (quorum of at least 2) in which you, the router, may not vote`;
  if (!existing) {
    return {
      consequence: `a credit decision, pending approval, routed in your name ${base}; the financials of record lock once routed`,
      nextOwner: "The DoA authority the routing resolves · record the decision on the Decision Cockpit (a committee votes in the Committee Room)",
    };
  }
  const was = existing.status === "DECIDED"
    ? `decision #${existing.id} (${label(String(existing.outcome ?? "decided"))}) stays on the record, but the deal's latest decision becomes the new, pending one — CAD limit release reads the latest`
    : `decision #${existing.id} stays on the record, superseded as the latest (a committee round holding votes refuses the re-route)`;
  return {
    consequence: `a NEW credit decision, pending approval, routed in your name ${base}; ${was}`,
    nextOwner: "The DoA authority the re-routing resolves · record the new decision",
  };
}

/* ------------------------------------------------------------------ decision / committee vote */

/** The engine's round as the Committee Room / Deal Workspace read it (WorkflowGateView). */
export type RoundRead = { approvals: number; quorum: number; satisfied?: boolean } | null | undefined;

/**
 * The outcome dialog's consequence. Single signatory: the outcome is recorded at once. Committee: a vote,
 * which records the committee's decision only when the approving votes reach the quorum — said from the
 * engine's own approvals / quorum read, never tallied here.
 */
export function decideConsequence(outcome: string, d: any, round?: RoundRead): Consequence {
  const authority = authorityLabel(d?.requiredAuthority) || "the routed authority";
  const approving = APPROVING.has(outcome);
  if (!d?.committeeMode) {
    if (outcome === "APPROVE" || outcome === "CONDITIONAL_APPROVE") {
      return {
        consequence: `a binding credit decision — ${label(outcome)} — at ${authority}, in your name: the deal is sanctioned${outcome === "CONDITIONAL_APPROVE" ? " on these conditions, recorded on the decision (free-text conditions do not create conditions-precedent register items)" : ""}`,
        nextOwner: "CAD · documentation checklist, then limit release",
      };
    }
    if (outcome === "DECLINE") {
      return { consequence: `a binding credit decision — Decline — at ${authority}, in your name: nothing is sanctioned and this decision is closed`,
        nextOwner: "Relationship manager · only a re-route makes a new credit decision" };
    }
    // REFER is recorded as a DECIDED outcome; nothing server-side moves the deal back a stage.
    return { consequence: `a credit decision — Refer back — at ${authority}, in your name: nothing is sanctioned and this decision is closed (the deal is not moved back automatically)`,
      nextOwner: "Relationship manager / credit analyst · rework, then re-route" };
  }
  // Committee mode: this is ONE member's vote.
  const vote = `your committee vote — ${label(outcome)} — in your name`;
  if (!round || !(round.quorum > 0)) {
    return {
      consequence: `${vote}. The committee's round could not be read: a vote records the decision only when the approving votes reach the quorum (${d?.quorumRequired ?? "not stated"}); a dissent never does`,
      nextOwner: "The committee · the Committee Room shows the round",
    };
  }
  const { approvals, quorum } = round;
  if (round.satisfied) {
    return approving
      ? { consequence: `the finalisation of the committee's decision from its round, which already reads ${approvals} of ${quorum} approving — recorded by the engine as a convergence you requested; your rationale and conditions are not applied`,
          nextOwner: "CAD · documentation checklist, then limit release" }
      : { consequence: `nothing: the round already met its quorum (${approvals} of ${quorum} approving), so a ${label(outcome)} is refused and will not be turned into the committee's approval`,
          nextOwner: "Any committee member · an approving request finalises the round" };
  }
  if (!approving) {
    return {
      consequence: `${vote}, as a dissent on the committee record — a dissent does not count toward the quorum (${approvals} of ${quorum} approving) and records no decision: the decision stays pending approval`,
      nextOwner: `The other committee members · ${plural(quorum - approvals, "more approving vote")} needed in the Committee Room`,
    };
  }
  const after = approvals + 1;
  if (after >= quorum) {
    return {
      consequence: `${vote}. The round reads ${approvals} of ${quorum} approving, so if the engine accepts this vote it meets the quorum and records the committee's credit decision (decided by COMMITTEE: Approve, or Approve with conditions if any approving vote of the round is one) — the deal is sanctioned`,
      nextOwner: "CAD · documentation checklist, then limit release",
    };
  }
  return {
    consequence: `${vote}. The round then reads ${after} of ${quorum} approving — a vote alone records no decision until the approving votes reach the quorum, so the decision stays pending approval`,
    nextOwner: `The other committee members · ${plural(quorum - after, "more approving vote")} needed in the Committee Room`,
  };
}

/* ------------------------------------------------------------------ CAD */

export function cadCompleteConsequence(): Consequence {
  return {
    consequence: "the CAD case as COMPLETED, in your name — the server refuses it unless every mandatory item is complied or waived, and refuses a maker of this case",
    nextOwner: "A CAD checker who is not a maker of this case · limit release, only under an approved sanction",
  };
}

/** The limit release's consequence follows the deal's real release posture (limit-service release-status). */
export function limitReleaseConsequence(rs: LimitReleaseStatus | null | undefined, failed?: boolean): Consequence {
  const base = "the CAD limit release with your attestations, in your name";
  switch (releasePosture(rs, failed)) {
    case "REQUIRED_AWAITING":
      return { consequence: `${base} — limit-service releases this deal's SANCTIONED nodes (${rs!.awaitingRelease} of ${plural(rs!.totalNodes, "node")} await release); release is required here, so this is what makes them utilisable`,
        nextOwner: "Credit operations · drawdown requests against the released limits" };
    case "REQUIRED_RELEASED":
      return { consequence: `${base} — release was required for this deal and every SANCTIONED node is already released, so utilisation does not change`,
        nextOwner: "Credit operations · drawdown requests" };
    case "NOT_REQUIRED":
      return { consequence: `${base}, for the audit trail — release is NOT required for this deal: its ${plural(rs!.totalNodes, "node")} were built ACTIVE and already pass utilisation validation`,
        nextOwner: "Credit operations · drawdown requests (not gated by this release)" };
    case "NO_TREE":
      return { consequence: `${base} — no limit tree is built for this deal yet, so no limit node changes`,
        nextOwner: "Limits · build the limit tree; whether a release then gates it is fixed at build time" };
    default:
      return { consequence: `${base} — whether release is required for this deal is not known (the release-status read did not answer)`,
        nextOwner: "Credit operations · check the release status in Limits before drawdown" };
  }
}

/* ------------------------------------------------------------------ drawdown */

export function drawdownAuthorizeConsequence(d: any, amount: string, facilityRef: string, isPf: boolean): Consequence {
  return {
    consequence: `your authorisation of drawdown #${d?.drawdownNo} (${amount}) on ${facilityRef}, in your name — the server checks the CP gate${isPf ? " and the PF milestone" : ""}; nothing is booked on the limit ledger yet`,
    nextOwner: "Treasury operations · release (a third person: neither the requester nor you, SoD)",
  };
}

export function drawdownReleaseConsequence(d: any, amount: string, facilityRef: string, rs?: LimitReleaseStatus | null, failed?: boolean): Consequence {
  const p = releasePosture(rs, failed);
  const gate = p === "REQUIRED_AWAITING"
    ? ` — limit-service refuses it if ${facilityRef}'s node is still SANCTIONED (${rs!.awaitingRelease} of ${plural(rs!.totalNodes, "node")} on this deal await their release)`
    : p === "UNKNOWN" ? " — whether a limit release gates it is not known (the release-status read did not answer)" : "";
  return {
    consequence: `the release of drawdown #${d?.drawdownNo} (${amount}), in your name — a cross-currency draw is re-quoted at live FX first — booked as utilisation on ${facilityRef}'s limit node; only a reversal undoes it${gate}`,
    nextOwner: "Loan operations · repayments against the schedule",
  };
}
