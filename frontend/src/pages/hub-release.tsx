/**
 * hub-release — the Documentation & release hub's stage summary (docs/CASE-NAV-PLAN.md §6.3).
 *
 * STUB handed over by the foundation (U1) to U4 `case-nav-hubs-post-sanction`, with the final signature:
 * default export, props StageSummaryProps { reference, deal, cs, viewer, inScope }. Until U4 fills it, it
 * renders the stage's status and detail quoted from the case rules — and, out of scope (§4), ONE Notice.
 * U4 owns this file: the SanctionToDrawCard (sanctioned · documentation complete · security perfection ·
 * release recorded · available to draw · CP gate per facility · first drawdown — separate lines, never
 * merged). It never writes (lint nba-no-write).
 */
import type { StageSummaryProps } from "../case-state";
import { StageSummaryPlaceholder } from "../case-frame";

export default function ReleaseSummary({ cs, inScope }: StageSummaryProps) {
  return <StageSummaryPlaceholder stage="release" cs={cs} inScope={inScope} />;
}
