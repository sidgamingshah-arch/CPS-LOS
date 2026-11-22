/**
 * hub-evidence — the Evidence & appraisal hub's stage summary (docs/CASE-NAV-PLAN.md §6.3).
 *
 * STUB handed over by the foundation (U1) to U3 `case-nav-hubs-pre-sanction`, with the final signature:
 * default export, props StageSummaryProps { reference, deal, cs, viewer, inScope }. Until U3 fills it, it
 * renders the stage's status and detail quoted from the case rules — and, out of scope (§4), ONE Notice.
 * U3 owns this file: Financial verification (spread periods, confirmed / draft, SIMULATED cells; grade of
 * record vs model vs sanction; capital; pricing of record vs hurdle; pending concessions; the routing
 * preconditions as the server states them). It never writes (lint nba-no-write).
 */
import type { StageSummaryProps } from "../case-state";
import { StageSummaryPlaceholder } from "../case-frame";

export default function EvidenceSummary({ cs, inScope }: StageSummaryProps) {
  return <StageSummaryPlaceholder stage="evidence" cs={cs} inScope={inScope} />;
}
