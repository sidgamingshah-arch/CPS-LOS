/**
 * hub-review — the Review & sanction stage summary (docs/CASE-NAV-PLAN.md §6.3; unit U3 case-nav-hubs-pre-sanction),
 * rendered in the case frame's stage summary strip (pages/hub-strip.tsx; the hub pages are retired). Default export, props StageSummaryProps { reference, deal, cs, viewer, inScope }.
 *
 * In the one hub layout (pages/hub-layout.tsx): four tiles — the decision of record, the grade it was decided on,
 * its conditions and the covenants of record — one status sentence, and behind the fold the Decision brief
 * (pages/DecisionBrief.tsx): the request as routed, what changed, key risks, deviations, conditions, the routing
 * record and the memo links, each quoted from its record. The decision surface still comes before the memo (plan §0
 * goal 6). Every tile value is a fact of the case state; nothing is computed across records. Out of scope (§4) it is
 * ONE Notice. It never writes (lint nba-no-write).
 */
import { fmt } from "../api";
import type { StageSummaryProps } from "../case-state";
import { StageSummaryPlaceholder } from "../case-frame";
import { isRouted, isSanctioned } from "../case-rules";
import { DecisionBrief } from "./DecisionBrief";
import { HubLayout, type HubTile } from "./hub-layout";
import { human, okv, up } from "./hub-pre-common";

const cap = (s: string) => (s ? s.charAt(0).toUpperCase() + s.slice(1).toLowerCase() : s);

export default function ReviewSummary({ reference, cs, inScope, readiness }: StageSummaryProps) {
  if (!inScope) return <StageSummaryPlaceholder stage="review" cs={cs} inScope={false} />;
  const f = cs.facts;
  const d = okv(f.decision);
  const routed = isRouted(d);
  const sanctioned = isSanctioned(d);
  const declined = !!d && up(d.status) === "DECIDED" && up(d.outcome) === "DECLINE";
  const authority = d?.requiredAuthority ? cap(human(d.requiredAuthority)) : null;
  const when = d?.decidedAt ? fmt.date(d.decidedAt) : null;
  const rating = okv(f.summary)?.rating ?? null;
  const covs = okv(f.covenants);
  const decisionWord = f.decision.s === "loading" ? "…"
    : f.decision.s === "failed" ? "Not stated"
    : !routed ? "Not routed"
    : sanctioned ? "Sanctioned"
    : declined ? "Declined"
    : up(d?.status) === "DECIDED" ? cap(human(d?.outcome ?? "decided"))
    : "With the approver";
  const decisionNote = !routed ? undefined
    : [up(d?.outcome) === "CONDITIONAL_APPROVE" ? "with conditions" : null, authority, when].filter(Boolean).join(" · ") || undefined;
  const grade = d?.finalGrade ?? rating?.finalGrade ?? null;
  const tiles: HubTile[] = [
    { key: "decision", label: "Decision", value: decisionWord, word: true, note: decisionNote,
      tone: sanctioned ? "ok" : declined ? "bad" : routed ? "warn" : undefined, to: "cockpit" },
    { key: "grade", label: "Grade", value: grade ?? "—",
      note: d?.finalGrade ? (rating?.finalGrade && rating.finalGrade !== d.finalGrade ? `at sanction · ${rating.finalGrade} of record now` : "at sanction") : rating?.finalGrade ? "of record" : "not rated yet",
      to: "risklab", opts: { focus: "tab:rating" } },
    { key: "conditions", label: "Conditions", value: routed && d?.conditions != null ? String(d.conditions) : "—",
      note: routed ? "free text on the decision" : "set at sanction" },
    { key: "covenants", label: "Covenants", value: covs ? String(covs.count) : f.covenants.s === "none" ? "0" : "—",
      note: covs ? (covs.afterSanctionNotStated ? "of record" : `${covs.addedAfterSanction} added · ${covs.changedAfterSanction} changed after sanction`) : undefined,
      to: "covenants" },
  ];
  const status = f.decision.s === "failed" ? <>The credit decision could not be read ({f.decision.error}).</>
    : !routed ? <>Not routed yet: the deal goes to its approver once the spread, rating and pricing are confirmed.</>
    : sanctioned ? <>Sanctioned{authority ? ` by ${authority}` : ""}{when ? ` on ${when}` : ""} (credit decision #{d?.id ?? "—"}).</>
    : declined ? <>Declined{when ? ` on ${when}` : ""}: the application is closed; a declined borrower returns as a new application.</>
    : <>Routed{authority ? ` to ${authority}` : ""} (credit decision #{d?.id ?? "—"}); awaiting the decision.</>;
  return (
    <div className="stack" data-stage-summary="review">
      <HubLayout stage="review" tiles={tiles} status={status} readiness={readiness}
        detailsLabel="Show the decision brief — as routed, what changed, risks, conditions and the routing record">
        <DecisionBrief reference={reference} cs={cs} />
      </HubLayout>
    </div>
  );
}
