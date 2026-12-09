/**
 * hub-evidence — the Evidence & appraisal stage summary (docs/CASE-NAV-PLAN.md §6.3; unit U3 case-nav-hubs-pre-sanction),
 * rendered in the case frame's stage summary strip (pages/hub-strip.tsx; the hub pages are retired). Default export, props StageSummaryProps { reference, deal, cs, viewer, inScope }.
 *
 *   Financial verification  documents; spread periods, CONFIRMED / DRAFT, SIMULATED cells; the three grades kept
 *                           apart (model result · current / proposed with its approval state · the grade the
 *                           decision carries, rating-grades.tsx); approval status and authority; the calibration
 *                           pins the rating was computed under; the rating validity; capital (RWA, capital
 *                           required); the pricing of record — RAROC vs hurdle with MEETS_HURDLE / BELOW_HURDLE as
 *                           the pricing row states it; pending concessions; and the routing preconditions exactly
 *                           as DecisionService.initiate refuses them (SPREAD_NOT_CONFIRMED, no rating, unconfirmed
 *                           rating, RATING_STALE checked by routing — never computed here). Pricing is not one.
 *
 * Every value is quoted from the case state (no hub-only read). Out of scope (§4) it is ONE Notice. It never
 * writes (lint nba-no-write).
 */
import type { ReactNode } from "react";
import { fmt } from "../api";
import type { StageSummaryProps } from "../case-state";
import { StageSummaryPlaceholder } from "../case-frame";
import { isRouted, isSanctioned } from "../case-rules";
import { Card, DataTable, NavLink, Panel, StatusChip, type Col } from "../ui";
import { HubLayout, type HubTile } from "./hub-layout";
import { gradeRows, sanctionGrade, sanctionOf } from "./rating-grades";
import {
  Facts, NotStated, Reading, StageLine, failedText, human, okv, str, summaryRowOf, up,
} from "./hub-pre-common";

export default function EvidenceSummary({ deal, cs, inScope, readiness }: StageSummaryProps) {
  if (!inScope) return <StageSummaryPlaceholder stage="evidence" cs={cs} inScope={false} />;
  return <EvidenceBody deal={deal} cs={cs} readiness={readiness} />;
}

const PENDING = new Set(["PENDING_L1", "PENDING_L2"]);

type Pex = { id: number; status: string; requiredAuthority: string | null; proposedBy: string | null; approverL1: string | null };
const PEX_COLS: Col<Pex>[] = [
  { key: "id", header: "Concession", nowrap: true, render: (x) => <NavLink to="pricinglab" opts={{ focus: `exception:${x.id}` }}>#{x.id}</NavLink>, value: (x) => x.id },
  { key: "status", header: "Status", render: (x) => <StatusChip status={x.status} /> },
  { key: "requiredAuthority", header: "Required authority", render: (x) => (x.requiredAuthority ? human(x.requiredAuthority) : <span className="muted">not stated</span>), value: (x) => x.requiredAuthority ?? "" },
  { key: "proposedBy", header: "Proposed by", render: (x) => (x.proposedBy ? <span className="ref">{x.proposedBy}</span> : <span className="muted">not stated</span>), value: (x) => x.proposedBy ?? "" },
];

/** A precondition as the router states it, with whether the record meets it now. */
function Check({ met, code, children }: { met: boolean | null; code?: string; children: ReactNode }) {
  const status = met == null ? "NOT_CHECKED_HERE" : met ? "MET" : "NOT_MET";
  return (
    <li className="hub-check" data-precondition={code ?? ""} data-state={status}>
      {/* tone override: MET / NOT MET is the readiness vocabulary; NOT CHECKED HERE is neutral by design */}
      <StatusChip status={status} label={met == null ? "NOT CHECKED HERE" : met ? "MET" : "NOT MET"} tone={met == null ? "neutral" : met ? "ok" : "warn"} />
      <span>{code ? <span className="mono">{code}</span> : null}{code ? " — " : ""}{children}</span>
    </li>
  );
}

function EvidenceBody({ deal, cs, readiness }: { deal: any; cs: StageSummaryProps["cs"]; readiness?: ReactNode }) {
  const f = cs.facts;
  const ana = okv(f.analysis);
  const docs = okv(f.documents);
  const sum = okv(f.summary);
  const rating = sum?.rating ?? null;
  const rawSummary = summaryRowOf(cs);
  const rawRating = rawSummary?.rating ?? null;
  const d = okv(f.decision);
  const routed = isRouted(d);
  const sanctioned = isSanctioned(d);
  // The decision's grade, labelled by what the decision is (rating-grades.tsx): built from the decision fact.
  const decLike = d && routed ? { id: d.id, status: d.status, outcome: d.outcome, finalGrade: d.finalGrade, decidedBy: d.decidedBy, decidedAt: d.decidedAt, routedBy: d.routedBy } : null;
  const sg = sanctionGrade(sanctionOf(null, decLike), decLike);
  const gradeOf = rawRating ?? rating;
  const validity = okv(f.validity);
  const pex = (okv(f.pricingExceptions) ?? []).filter((x) => PENDING.has(up(x.status)));
  const ccy = str(deal?.currency);
  const sumErr = failedText(f.summary);
  const pins = rawRating ? [
    rawRating.pdPackCode ? `PD map ${rawRating.pdPackCode}${rawRating.pdPackVersion != null ? ` v${rawRating.pdPackVersion}` : ""}` : null,
    rawRating.lgdPackCode ? `LGD ${rawRating.lgdPackCode}${rawRating.lgdPackVersion != null ? ` v${rawRating.lgdPackVersion}` : ""}` : null,
    rawRating.scorecardPackCode ? `scorecard ${rawRating.scorecardPackCode}${rawRating.scorecardPackVersion != null ? ` v${rawRating.scorecardPackVersion}` : ""}` : null,
    rawRating.modelKey ? `model ${rawRating.modelKey}${rawRating.modelVersion != null ? ` v${rawRating.modelVersion}` : ""}` : null,
  ].filter((x): x is string => !!x) : [];
  const rawCapital = rawSummary?.capital ?? null;
  const pricing = sum?.pricing ?? null;

  const spreadValue = ana ? (
    <span className="row gap-6" data-fact-value="spread">
      <span>{ana.periods} period{ana.periods === 1 ? "" : "s"}</span>
      {ana.periods > 0 && <StatusChip status={ana.spreadConfirmed ? "CONFIRMED" : "DRAFT"} />}
      {ana.simulatedCells > 0 && <StatusChip status="SIMULATED" label={`${ana.simulatedCells} SIMULATED`} tone="bad" title="SIMULATED_SPREAD: a spread holding a SIMULATED cell can never be confirmed" />}
    </span>
  ) : f.analysis.s === "none" ? <span className="muted">no spread yet</span>
    : f.analysis.s === "failed" ? <NotStated why={`the spread could not be read (${f.analysis.error})`} /> : <Reading />;

  // The four figures the stage is about, as tiles; each opens the screen that owns it.
  const spreadWord = !ana ? (f.analysis.s === "none" ? "None" : f.analysis.s === "failed" ? "Not stated" : "…")
    : ana.periods === 0 ? "None" : ana.simulatedCells > 0 ? "Simulated" : ana.spreadConfirmed ? "Confirmed" : "Draft";
  const spreadTone = !ana || ana.periods === 0 ? undefined : ana.simulatedCells > 0 ? "bad" : ana.spreadConfirmed ? "ok" : "warn";
  const grade = rating?.finalGrade || rating?.modelGrade || null;
  const validTo = validity?.confirmed && validity?.configured && validity?.dueDate ? validity.dueDate : null;
  const ratingNote = !rating ? (f.summary.s === "loading" ? "" : "not rated yet")
    : !rating.confirmed ? "awaiting confirmation"
    : validity?.expired ? `expired ${fmt.date(validity.dueDate)}`
    : validTo ? `Confirmed · valid to ${fmt.date(validTo)}` : "Confirmed";
  const pricingValue = pricing?.raroc != null ? fmt.pct(pricing.raroc, 1) : pricing ? "—" : "Not priced";
  const pricingNote = !pricing ? "" : pricing.hurdleRaroc == null ? "RAROC"
    : `RAROC · ${pricing.belowHurdle ? "below" : "meets"} ${fmt.pct(pricing.hurdleRaroc, 1)} hurdle`;
  const tiles: HubTile[] = [
    { key: "documents", label: "Documents", value: docs ? String(docs.count) : f.documents.s === "none" ? "0" : "—", note: "on file", to: "docintel" },
    { key: "spread", label: "Spread", value: spreadWord, word: true, tone: spreadTone,
      note: ana && ana.periods > 0 ? `${ana.periods} period${ana.periods === 1 ? "" : "s"}` : undefined, to: "spreading" },
    { key: "rating", label: "Rating", value: grade ?? "—", note: ratingNote || undefined,
      tone: !rating ? undefined : rating.confirmed && !validity?.expired ? "ok" : "warn", to: "risklab", opts: { focus: "tab:rating" } },
    { key: "pricing", label: "Pricing", value: pricingValue, word: pricing?.raroc == null, note: pricingNote || undefined,
      tone: !pricing ? undefined : pricing.belowHurdle ? "warn" : "ok", to: "pricinglab" },
  ];
  // The lock is origination's own verdict (the case view quotes GET /locks), never re-derived here.
  const fl = okv(f.financialsLock);
  const status = fl?.locked
    ? <>Locked for the credit decision: the spread, rating and pricing of record can no longer change.</>
    : !ana?.spreadConfirmed ? <>Next: a second person confirms the spread, then the deal is rated.</>
    : !rating ? <>Next: rate the deal.</>
    : !rating.confirmed ? <>Next: a second person confirms the rating.</>
    : routed ? <>Routed for the credit decision.</>
    : <>Ready for pricing and routing.</>;
  return (
    <div data-stage-summary="evidence">
      <HubLayout stage="evidence" tiles={tiles} status={status} readiness={readiness}
        detailsLabel="Show the full appraisal record — grades, calibration, capital and routing checks">
        <EvidenceDetails deal={deal} cs={cs} />
      </HubLayout>
    </div>
  );
}

/** The full record behind the tiles — every grade, pin, capital figure and routing precondition, quoted. */
function EvidenceDetails({ deal, cs }: { deal: any; cs: StageSummaryProps["cs"] }) {
  const f = cs.facts;
  const ana = okv(f.analysis);
  const docs = okv(f.documents);
  const sum = okv(f.summary);
  const rating = sum?.rating ?? null;
  const rawSummary = summaryRowOf(cs);
  const rawRating = rawSummary?.rating ?? null;
  const d = okv(f.decision);
  const routed = isRouted(d);
  const sanctioned = isSanctioned(d);
  const decLike = d && routed ? { id: d.id, status: d.status, outcome: d.outcome, finalGrade: d.finalGrade, decidedBy: d.decidedBy, decidedAt: d.decidedAt, routedBy: d.routedBy } : null;
  const sg = sanctionGrade(sanctionOf(null, decLike), decLike);
  const gradeOf = rawRating ?? rating;
  const validity = okv(f.validity);
  const pex = (okv(f.pricingExceptions) ?? []).filter((x) => PENDING.has(up(x.status)));
  const ccy = str(deal?.currency);
  const sumErr = failedText(f.summary);
  const pins = rawRating ? [
    rawRating.pdPackCode ? `PD map ${rawRating.pdPackCode}${rawRating.pdPackVersion != null ? ` v${rawRating.pdPackVersion}` : ""}` : null,
    rawRating.lgdPackCode ? `LGD ${rawRating.lgdPackCode}${rawRating.lgdPackVersion != null ? ` v${rawRating.lgdPackVersion}` : ""}` : null,
    rawRating.scorecardPackCode ? `scorecard ${rawRating.scorecardPackCode}${rawRating.scorecardPackVersion != null ? ` v${rawRating.scorecardPackVersion}` : ""}` : null,
    rawRating.modelKey ? `model ${rawRating.modelKey}${rawRating.modelVersion != null ? ` v${rawRating.modelVersion}` : ""}` : null,
  ].filter((x): x is string => !!x) : [];
  const rawCapital = rawSummary?.capital ?? null;
  const pricing = sum?.pricing ?? null;
  const spreadValue = ana ? (
    <span className="row gap-6" data-fact-value="spread">
      <span>{ana.periods} period{ana.periods === 1 ? "" : "s"}</span>
      {ana.periods > 0 && <StatusChip status={ana.spreadConfirmed ? "CONFIRMED" : "DRAFT"} />}
      {ana.simulatedCells > 0 && <StatusChip status="SIMULATED" label={`${ana.simulatedCells} SIMULATED`} tone="bad" title="SIMULATED_SPREAD: a spread holding a SIMULATED cell can never be confirmed" />}
    </span>
  ) : f.analysis.s === "none" ? <span className="muted">no spread yet</span>
    : f.analysis.s === "failed" ? <NotStated why={`the spread could not be read (${f.analysis.error})`} /> : <Reading />;
  return (
      <div className="stack">
        <StageLine stage="evidence" cs={cs} />
        <div className="hub-sections hub-two">
          <Panel title="Documents and spread" className="hub-wide">
            <Facts id="evidence-spread" items={[
              ["Documents", docs ? String(docs.count) : f.documents.s === "failed" ? <NotStated why={`the deal's documents could not be read (${f.documents.error})`} /> : f.documents.s === "none" ? "0" : <Reading />],
              ["Spread", spreadValue],
              ...(ana && ana.simulatedCells > 0 && !ana.spreadConfirmed
                ? [["Refusal", <span key="r"><span className="mono">SIMULATED_SPREAD</span>: a spread holding a SIMULATED cell can never be confirmed</span>] as [string, JSX.Element]] : []),
            ]} />
            <div className="hub-links">
              <NavLink to="spreading" kind="chip">Spreading</NavLink>
              <NavLink to="docintel" kind="chip">Doc Intelligence</NavLink>
            </div>
          </Panel>
          <Panel title="Rating" className="hub-wide">
            {sumErr ? <NotStated why={`the rating, capital and pricing summary could not be read (${sumErr})`} />
              : f.summary.s === "loading" ? <Reading />
              : !rating ? <span className="muted" data-fact-value="not-rated">Not rated yet.</span> : (
                <div className="stack" data-hub-rating={rating.id ?? ""}>
                  <Facts id="evidence-grades" items={[
                    ...gradeRows(gradeOf, sg),
                    ["Approval status", rating.approvalStatus
                      ? <span>{human(rating.approvalStatus)}{rating.requiredAuthority ? ` · at ${human(rating.requiredAuthority)}` : ""}{rating.overridden ? " · overridden" : ""}{str(rawRating?.overriddenBy) ? ` by ${rawRating.overriddenBy}` : ""}</span>
                      : <NotStated why="the rating row states no approval status" />],
                    ["Calibration pins", pins.length ? <span>{pins.join(" · ")}{str(rawRating?.calibrationSource) ? ` · source ${human(rawRating.calibrationSource)}` : ""}</span>
                      : rawRating ? <NotStated why="the rating row states no calibration pack" /> : <NotStated why="the rating row's pins were not read" />],
                    ["Validity", !validity ? (f.validity.s === "failed" ? <NotStated why={`the rating validity could not be read (${f.validity.error})`} /> : f.validity.s === "loading" ? <Reading /> : <NotStated why="no validity read" />)
                      : !validity.confirmed ? "no confirmed rating — a validity period starts only once a rating is confirmed"
                      : !validity.configured ? "not configured (no RATING_VALIDITY_POLICY applies)"
                      : validity.dueDate ? <span>{validity.expired ? <StatusChip status="EXPIRED" label={`EXPIRED ${fmt.date(validity.dueDate)}`} /> : `valid to ${fmt.date(validity.dueDate)}`}</span>
                      : <NotStated why="no validity rule matches this rating" />],
                  ]} />
                  <div className="hub-links">
                    <NavLink to="risklab" opts={{ focus: "tab:rating" }} kind="chip">Risk Lab · rating</NavLink>
                    <NavLink to="companyrating" kind="chip">Company Rating report</NavLink>
                  </div>
                </div>
              )}
          </Panel>
          <Panel title="Capital and pricing of record">
            {sumErr ? <NotStated why={`the rating, capital and pricing summary could not be read (${sumErr})`} />
              : f.summary.s === "loading" ? <Reading /> : (
                <div className="stack">
                  <Facts id="evidence-pricing" items={[
                    ["RWA", sum?.capital ? (sum.capital.rwa != null && ccy ? <span className="num">{fmt.money(sum.capital.rwa, ccy)}</span> : <NotStated why="the capital row states no RWA" />) : sum?.capitalNotStated ? <NotStated why={sum.capitalNotStated} /> : <span className="muted">no capital projection yet</span>],
                    ["Capital required", sum?.capital ? (sum.capital.capitalRequired != null && ccy ? <span className="num">{fmt.money(sum.capital.capitalRequired, ccy)}</span> : <NotStated why="the capital row states no capital required" />) : <span className="muted">—</span>],
                    ...(rawCapital?.capitalPackCode ? [["Capital pack", <span key="cp" className="mono">{rawCapital.capitalPackCode} v{rawCapital.capitalPackVersion ?? "?"}</span>] as [string, JSX.Element]] : []),
                    ...(typeof rawSummary?.pricing?.capitalCharge === "number" && ccy ? [["Capital charge (pricing)", <span key="cc" className="num">{fmt.money(rawSummary.pricing.capitalCharge, ccy)}</span>] as [string, JSX.Element]] : []),
                    ["RAROC vs hurdle", pricing ? (
                      <span className="row gap-6" data-fact-value="hurdle">
                        <span className="num">{pricing.raroc != null ? fmt.pct(pricing.raroc, 2) : "—"} vs {pricing.hurdleRaroc != null ? fmt.pct(pricing.hurdleRaroc, 2) : "—"}</span>
                        {pricing.belowHurdle === true ? <StatusChip status="BELOW_HURDLE" label="BELOW_HURDLE" tone="warn" />
                          : pricing.belowHurdle === false ? <StatusChip status="MEETS_HURDLE" label="MEETS_HURDLE" tone="ok" />
                          : <NotStated why="the pricing row states no hurdle comparison" />}
                      </span>
                    ) : <span className="muted">not priced yet</span>],
                    ["Pending concessions", f.pricingExceptions.s === "ok" ? String(pex.length)
                      : f.pricingExceptions.s === "failed" ? <NotStated why={`the pricing concessions could not be read (${f.pricingExceptions.error})`} /> : <Reading />],
                  ]} />
                  <span className="hub-note">Capital is shown in the deal currency{ccy ? ` (${ccy})` : ""}: the capital read states no currency of its own. Pricing of record is the deterministic RAROC row — an optimiser or concession never moves it.</span>
                  {pex.length > 0 && <DataTable minimal id="hub-evidence-concessions" rows={pex} rowKey={(x) => String(x.id)} columns={PEX_COLS} />}
                  <div className="hub-links"><NavLink to="pricinglab" kind="chip">Pricing Lab</NavLink></div>
                </div>
              )}
          </Panel>
          <Panel title="What routing requires">
            <div className="stack" data-hub-preconditions={routed ? "routed" : "not-routed"}>
              {routed
                ? <span className="small">Routed{sanctioned ? " and sanctioned" : ""}: the preconditions held when the deal was routed, and the financials of record locked with it (<span className="mono">FINANCIALS_LOCKED</span> once past PRICING or routed).</span>
                : <span className="small">The router refuses (409) until each of these holds — as DecisionService.initiate states them:</span>}
              <ul className="hub-quote-list">
                <Check met={ana ? ana.spreadConfirmed : null} code="SPREAD_NOT_CONFIRMED">routing refuses an unconfirmed spread: the latest spread must be maker-checker confirmed</Check>
                <Check met={sumErr ? null : !!rating}>a rating must exist (&quot;no rating exists yet&quot;)</Check>
                <Check met={sumErr || !rating ? null : rating.confirmed}>the rating must be approver-confirmed (&quot;rating is not yet approver-confirmed&quot;)</Check>
                <Check met={null} code="RATING_STALE">checked by routing, not here: a spread version created after the rating refuses the route until it is re-rated</Check>
              </ul>
              <span className="hub-note">Pricing is not a routing precondition: a RAROC below hurdle, an override and an escalation are recorded as deviations at routing. KYC is not a routing precondition in this deployment (audit CR-07).</span>
            </div>
          </Panel>
        </div>
      </div>
  );
}
