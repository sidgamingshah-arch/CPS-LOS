/**
 * hub-request — the Request & structure hub's stage summary (docs/CASE-NAV-PLAN.md §6.3).
 *
 * STUB handed over by the foundation (U1) to U3 `case-nav-hubs-pre-sanction`, with the final signature:
 * default export, props StageSummaryProps { reference, deal, cs, viewer, inScope }. Until U3 fills it, it
 * renders the stage's status and detail quoted from the case rules — and, out of scope (§4), ONE Notice.
 * U3 owns this file: Request definition (facilities, proposed total + basis, structure, security offered)
 * and Counterparty (KYC, verifiedAt, group tag, "KYC is not a routing precondition in this deployment").
 * It never writes (lint nba-no-write).
 */
import type { StageSummaryProps } from "../case-state";
import { StageSummaryPlaceholder } from "../case-frame";

export default function RequestSummary({ cs, inScope }: StageSummaryProps) {
  return <StageSummaryPlaceholder stage="request" cs={cs} inScope={inScope} />;
}
