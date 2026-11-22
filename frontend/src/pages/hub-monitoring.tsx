/**
 * hub-monitoring — the Monitoring hub's stage summary (docs/CASE-NAV-PLAN.md §6.3).
 *
 * STUB handed over by the foundation (U1) to U4 `case-nav-hubs-post-sanction`, with the final signature:
 * default export, props StageSummaryProps { reference, deal, cs, viewer, inScope }. Until U4 fills it, it
 * renders the stage's status and detail quoted from the case rules — and, out of scope (§4), ONE Notice.
 * U4 owns this file: the ObligationsCard (covenants of record with added / changed after sanction,
 * schedules, MER items, conditions of sanction, collections, rating reviews, EWS signals). It never
 * writes (lint nba-no-write).
 */
import type { StageSummaryProps } from "../case-state";
import { StageSummaryPlaceholder } from "../case-frame";

export default function MonitoringSummary({ cs, inScope }: StageSummaryProps) {
  return <StageSummaryPlaceholder stage="monitoring" cs={cs} inScope={inScope} />;
}
