/**
 * hub-review — the Review & sanction hub's stage summary (docs/CASE-NAV-PLAN.md §6.3; unit U3
 * case-nav-hubs-pre-sanction). Default export, props StageSummaryProps { reference, deal, cs, viewer, inScope }.
 *
 * The decision surface comes before the memo (plan §0 goal 6): the summary IS the Decision brief
 * (pages/DecisionBrief.tsx) — the request as routed, what changed, key risks, deviations, conditions, the
 * routing record and the memo links — each quoted from its record. Its hub-only reads (the decision history,
 * the committee votes, the covenants) live in the brief. Out of scope (§4) it is ONE Notice. It never writes
 * (lint nba-no-write).
 */
import type { StageSummaryProps } from "../case-state";
import { StageSummaryPlaceholder } from "../case-frame";
import { DecisionBrief } from "./DecisionBrief";

export default function ReviewSummary({ reference, cs, inScope }: StageSummaryProps) {
  if (!inScope) return <StageSummaryPlaceholder stage="review" cs={cs} inScope={false} />;
  return (
    <div className="stack" data-stage-summary="review">
      <DecisionBrief reference={reference} cs={cs} />
    </div>
  );
}
