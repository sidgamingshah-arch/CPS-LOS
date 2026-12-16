/**
 * Decision Cockpit — a read-first, single-screen decision surface for an approver.
 *
 * Everything a named human needs to decide a routed deal, on one page: the DoA authority, the
 * rating (grade / PD / LGD / EAD and the top factors — with the model result, the current grade AND
 * its approval state, and the grade approved at sanction kept apart: an unconfirmed override reads
 * "Proposed (pending approval)", never "of record"; see rating-grades.tsx), the RAROC pricing of record
 * (rate vs hurdle), the covenant posture, the relationship exposure (Customer-360), the
 * precedents, and the advisory credit summary — with the decision action bar.
 *
 * Governance: this screen NEVER computes or mutates a figure. Every figure is quoted verbatim from
 * the deterministic engines (DeterministicBadge OF RECORD). The advisory credit view follows each
 * object's OWN flag (`llmDrafted`): only CONFIRMED commentary is shown as the advisory view, never a
 * draft or a rejected narrative. The decision is a named-human action bound to `decision.decide`
 * (the server resolves the qualifying role from the verified identity). The GovSplit frame shows
 * the advisory view beside the rating and pricing of record, marked UNCHANGED.
 */
import { useMemo, type ReactNode } from "react";
import { risk, decision, commentary, mis, ratingReview, workflow, fmt, type WorkflowGateView } from "../api";
import { useApp } from "../app-context";
import { AUTHORITY_RANK, authorityLabel, meetsAuthority, sameActor, sodReason } from "../authz";
import { ChargePostureChip, CollectionsChip, CommitteeGateChip, ReRateBanner } from "../governed";
import { RatingValidityFor } from "./RatingValidityPanel";
import { CurrentGradeValue, GradeDivergence, GradeTriad, currentGrade, sanctionGrade, sanctionOf, useDecisionHistory } from "./rating-grades";
import { AddedAfterSanctionChip, addedAfterSanction } from "./covenant-sanction";
import {
  Badge, Button, Card, DataTable, DegradedNotice, DeterministicBadge, DocumentFrame, EmptyState, ErrorState, Fold, GovSplit, GradeBadge, HumanBadge,
  KeyValue, LoadingState, NavLink, Notice, PageHeader, ProvenanceBadge, RequireDeal, Stat, StatGrid, StatusChip,
  humanize, useAsync, useDeal, type AsyncResult,
} from "../ui";
import PrecedentsCard from "./PrecedentsCard";
import { DecisionOutcome, outcomeLabel } from "./DecisionOutcome";
import { decideConsequence } from "./gate-consequence";
import { DecisionModeChip, RoutingRecord, committeeRow } from "./Committee";

const ROUTER_RULE = "ROUTER ≠ VOTER";

/** A read that answers 404 for "none yet" (not rated, not routed, nothing booked). */
const none = (q: AsyncResult<any>) => q.errorStatus === 404;

export default function DecisionCockpit() {
  const { ref } = useDeal();
  const at = <T,>(fn: (r: string) => Promise<T>) => () => (ref ? fn(ref) : Promise.resolve(null as T));
  const sumA = useAsync<any>(at(risk.summary), [ref]);
  const decA = useAsync<any>(at(decision.latest), [ref]);
  const covsA = useAsync<any[]>(at(decision.covenants), [ref]);
  const testsA = useAsync<any[]>(at(decision.covenantTests), [ref]);
  const propA = useAsync<any>(at(decision.latestProposal), [ref]);
  const commA = useAsync<any[]>(at((r) => commentary.list(r)), [ref]);
  const c360A = useAsync<any>(at(mis.customer360), [ref]);
  const reloadAll = () => [sumA, decA, covsA, testsA, propA, commA, c360A].forEach((q) => q.reload());
  const d = decA.data;

  return (
    <div className="grid dc-page">
      <PageHeader context="deal" lanes={["ai", "human", "det"]} aiCapability="commentary"
        status={ref ? (
          <>
            {decA.loading && !d ? null
              : d ? <Badge kind="info">DoA · {authorityLabel(d.requiredAuthority)}</Badge>
              // NOT ROUTED is the absence of a decision record, not a workflow status: warn by design.
              : none(decA) ? <StatusChip status="NOT_ROUTED" label="NOT ROUTED" tone="warn" />
              : null}
            {d?.committeeMode && <Badge kind="info">COMMITTEE TIER</Badge>}
            {/* How the decision is taken (decision V99.1); LEGACY · SINGLE SIGNATORY for a committee-tier
                authority routed before the mode was recorded and not in committee mode. */}
            {d && !d.committeeMode && <DecisionModeChip d={d} />}
          </>
        ) : undefined}
        actions={ref ? <Button kind="ghost" onClick={reloadAll}>Refresh</Button> : undefined} />

      <RequireDeal title="Pick a deal to open the cockpit"
        sub="Choose a routed deal in the Deal picker above, or arrive here from “Awaiting my decision” on My Workspace. The cockpit never mutates a figure.">
        {(reference, deal) => (
          <CockpitBody reference={reference} deal={deal} sumA={sumA} decA={decA} covsA={covsA} testsA={testsA}
            propA={propA} commA={commA} c360A={c360A} />
        )}
      </RequireDeal>
    </div>
  );
}

function CockpitBody({ reference, deal, sumA, decA, covsA, testsA, propA, commA, c360A }: {
  reference: string; deal: any;
  sumA: AsyncResult<any>; decA: AsyncResult<any>; covsA: AsyncResult<any[]>; testsA: AsyncResult<any[]>;
  propA: AsyncResult<any>; commA: AsyncResult<any[]>; c360A: AsyncResult<any>;
}) {
  const ccy: string = deal.currency;
  const rating = sumA.data?.rating ?? null;
  const pricing = sumA.data?.pricing ?? null;
  const proposal = propA.data ?? null;
  const comments: any[] = commA.data ?? [];
  const validity = useAsync<any>(() => ratingReview.validity({ reference }), [reference]);
  // The three grades kept apart (rating-grades.tsx): the model result, the current grade WITH its
  // approval state, and the grade the sanction of record approved (decision history; the latest
  // decision read stands in when the history cannot be read).
  const histA = useDecisionHistory(reference);
  const sanction = useMemo(() => sanctionGrade(sanctionOf(histA.data, decA.data), decA.data ?? null), [histA.data, decA.data]);
  const cur = rating ? currentGrade(rating) : null;

  // Only a CONFIRMED commentary entry is the advisory credit view; drafts wait for a reviewer and a
  // rejected narrative is never presented as advice.
  const lead = useMemo(() => comments.find((c) => c.status === "CONFIRMED") ?? null, [comments]);
  const drafts = comments.filter((c) => c.status === "DRAFT");

  const topFactors = useMemo(() => {
    const f = rating?.scoreBreakdown?.factors;
    if (!f || typeof f !== "object") return [] as { key: string; score: number; contribution: number }[];
    return Object.entries(f)
      .map(([key, v]: [string, any]) => ({ key, score: v?.score ?? 0, contribution: v?.contribution ?? 0 }))
      .sort((x, y) => Math.abs(y.contribution) - Math.abs(x.contribution))
      .slice(0, 5);
  }, [rating]);

  const ratingRead = sumA.loading && !sumA.data ? <LoadingState label="Loading the rating of record" />
    : sumA.error && !none(sumA) ? <ErrorState what="the rating and pricing" error={sumA.error} status={sumA.errorStatus} onRetry={sumA.reload} />
    : null;

  return (
    <>
      <ReRateBanner reference={reference} />
      {validity.data?.expired && (
        <Notice kind="warn" title="The rating of record has expired">
          It expired{validity.data.dueDate ? ` on ${fmt.date(validity.data.dueDate)}` : ""}. Re-rate before deciding —{" "}
          <NavLink to="risklab" deal={reference} opts={{ focus: "tab:rating" }}>Risk Lab →</NavLink>
        </Notice>
      )}

      {/* ── signature governance frame: advisory credit view ↔ figures of record ── */}
      <Card title="Governance view">
        <GovSplit
          modelDrafted={lead ? lead.llmDrafted : proposal ? proposal.llmDrafted : undefined}
          advisoryLabel="Credit view (advisory)"
          advisory={
            lead ? (
              <div className="stack">
                <div className="row">
                  <Badge kind="info">{humanize(lead.section) || "Commentary"}</Badge>
                  <StatusChip status={lead.status} />
                </div>
                <div>{String(lead.narrative || "").slice(0, 320)}{String(lead.narrative || "").length > 320 ? "…" : ""}</div>
                <NavLink to="commentary" kind="chip">Proposal Commentary →</NavLink>
              </div>
            ) : drafts.length > 0 ? (
              <div className="stack">
                <div className="row"><StatusChip status="DRAFT" label={`${drafts.length} DRAFT${drafts.length === 1 ? "" : "S"} · AWAITING REVIEW`} /></div>
                <span className="muted">Commentary is shown here only once a reviewer confirms it.</span>
                <NavLink to="commentary">Review in Proposal Commentary →</NavLink>
              </div>
            ) : proposal ? (
              <span className="muted">Credit proposal v{proposal.version} is below. <NavLink to="creditproposal">Credit Proposal →</NavLink></span>
            ) : (
              <span className="muted">No confirmed commentary or proposal yet. Decide on the figures of record on the right.</span>
            )
          }
          // An unconfirmed grade is never labelled "of record" (an override re-opens the confirmation gate).
          authLabel={cur && !cur.ofRecord ? "Proposed grade (pending approval) · pricing" : "Grade of record · pricing of record"}
          unchangedLabel={cur && !cur.ofRecord ? "UNCHANGED BY THE ADVISORY VIEW" : "OF RECORD · UNCHANGED"}
          authBadgeLabel={cur && !cur.ofRecord ? "DETERMINISTIC · PENDING APPROVAL" : "AUTHORITATIVE"}
          auth={
            <div className="stack">
              <div className="row">
                {rating ? <CurrentGradeValue rating={rating} /> : <GradeBadge grade={undefined} />}
                <span className="muted">PD {rating ? fmt.pct(rating.pd, 2) : "—"}</span>
                <span className="muted">Rate {pricing ? fmt.pct(pricing.recommendedRate, 2) : "—"}</span>
              </div>
              {sanction.sanctioned && (
                <div className="row small" data-grade="sanction-split">
                  <span className="muted">{sanction.label}</span>
                  {/* tone override: NOT_STATED is a missing value on the decision read, not a status */}
                  {sanction.grade ? <GradeBadge grade={sanction.grade} /> : <StatusChip status="NOT_STATED" label="NOT STATED" tone="neutral" />}
                </div>
              )}
            </div>
          }
        />
        {commA.error && <DegradedNotice source="Proposal commentary" error={commA.error}>the advisory view may be incomplete</DegradedNotice>}
      </Card>

      {/* ── rating · pricing · exposure ── */}
      <div className="grid cols-3">
        <Card title="Risk rating" right={<DeterministicBadge label={cur && !cur.ofRecord ? "DETERMINISTIC · PENDING APPROVAL" : "OF RECORD"} />}>
          {ratingRead ?? (!rating ? (
            <EmptyState glyph="◴" title="Not rated yet" sub="The rating of record is produced in Risk Lab."
              action={<NavLink to="risklab" kind="chip">Open Risk Lab →</NavLink>} />
          ) : (
            <div className="stack">
              {/* Model result · current / proposed (with its approval state) · approved at sanction. */}
              <GradeTriad rating={rating} s={sanction} />
              <KeyValue keyPrefix="cockpit-rating" items={[
                ["PD", fmt.pct(rating.pd, 2)],
                ["LGD", fmt.pct(rating.lgd, 2)],
                ["EAD", fmt.money(rating.ead, ccy)],
                ...(rating.overridden ? [["Override", `${fmt.notchMovement(rating)} · ${humanize(rating.reasonCode)}`] as [string, string]] : []),
              ]} />
              {topFactors.length > 0 && (
                <Fold label="Show the top factors" count={topFactors.length}>
                  <DataTable minimal id="cockpit-factors" rows={topFactors} rowKey={(f) => f.key}
                    columns={[
                      { key: "key", header: "Top factor", render: (f) => humanize(f.key) },
                      { key: "score", header: "Score", align: "right", render: (f) => fmt.num(f.score, 0) },
                      { key: "contribution", header: "Contribution", align: "right", render: (f) => fmt.num(f.contribution, 1) },
                    ]} />
                </Fold>
              )}
              <GradeDivergence rating={rating} s={sanction} />
              {histA.error && <DegradedNotice source="Decision history" error={histA.error}>the sanction grade is read from the latest decision only</DegradedNotice>}
              <RatingValidityFor reference={reference}
                onScreen={{ ratingId: rating.id ?? null, grade: rating.finalGrade ?? null, label: cur?.label }} />
            </div>
          ))}
        </Card>

        <Card title="RAROC pricing" right={<DeterministicBadge label="PRICING OF RECORD" />}>
          {ratingRead ?? (!pricing ? (
            <EmptyState glyph="◴" title="Not priced yet" sub="The pricing of record is produced in Pricing Lab."
              action={<NavLink to="pricinglab" kind="chip">Open Pricing Lab →</NavLink>} />
          ) : (
            <div className="stack">
              <StatGrid>
                <Stat label="Recommended rate" value={fmt.pct(pricing.recommendedRate, 2)} />
                <Stat label="RAROC" value={fmt.pct(pricing.raroc, 2)} tone={pricing.belowHurdle ? "bad" : "ok"} />
              </StatGrid>
              <KeyValue items={[
                ["Hurdle RAROC", fmt.pct(pricing.hurdleRaroc, 2)],
                ...(pricing.expectedLoss != null ? [["Expected loss", fmt.money(pricing.expectedLoss, ccy)] as [string, string]] : []),
                ...(pricing.capitalCharge != null ? [["Capital charge", fmt.money(pricing.capitalCharge, ccy)] as [string, string]] : []),
              ]} />
              <div className="row">
                <StatusChip status={pricing.belowHurdle ? "BELOW_HURDLE" : "MEETS_HURDLE"} />
                {pricing.belowHurdle && <NavLink to="pricinglab" kind="chip">Pricing Lab exceptions →</NavLink>}
              </div>
            </div>
          ))}
        </Card>

        <Card title="Relationship exposure" right={<DeterministicBadge label="OF RECORD" />}>
          <ExposureCard q={c360A} reference={reference} ccy={ccy} />
        </Card>
      </div>

      <CovenantsCard covsA={covsA} testsA={testsA} sanctionDecision={sanction.sanctioned ? sanction.decision : null} />

      {/* ── credit summary (advisory) ── */}
      <Card title="Credit summary"
        sub="Assembled from this deal's figures. Advisory and non-binding: every figure it quotes is deterministic; the decision stays a named-human action."
        right={proposal ? <ProvenanceBadge modelDrafted={proposal.llmDrafted} aiLabel="AI · ADVISORY" engineLabel="DETERMINISTIC · ADVISORY" /> : undefined}>
        {propA.loading && !proposal ? <LoadingState label="Loading the credit proposal" />
          : propA.error && !none(propA) ? <ErrorState what="the credit proposal" error={propA.error} status={propA.errorStatus} onRetry={propA.reload} />
          : proposal ? (
            <div className="stack">
              <div className="row">
                <Badge kind="info">Credit proposal v{proposal.version}</Badge>
                {proposal.format && <Badge kind="info">CAM · {proposal.format}</Badge>}
                <DeterministicBadge label="FIGURES · QUOTED · NOT RECOMPUTED" />
                <span className="muted small">Generated {fmt.dateTime(proposal.generatedAt)} by {proposal.generatedBy}</span>
              </div>
              <Fold label={`Show credit proposal v${proposal.version}`}>
                <DocumentFrame html={proposal.html} title={`Credit proposal v${proposal.version}`} maxHeight={520} />
              </Fold>
              <NavLink to="creditproposal" kind="chip">Credit Proposal →</NavLink>
            </div>
          ) : comments.filter((c) => c.status !== "REJECTED" && c.status !== "HELD").length > 0 ? (
            <div className="stack">
              <Fold label="Show the proposal commentary" count={Math.min(6, comments.filter((c) => c.status !== "REJECTED" && c.status !== "HELD").length)}>
                {comments.filter((c) => c.status !== "REJECTED" && c.status !== "HELD").slice(0, 6).map((c) => (
                  <div key={c.id} className="stack">
                    <div className="row">
                      <Badge kind="info">{humanize(c.section) || "Commentary"}</Badge>
                      <StatusChip status={c.status} />
                      <ProvenanceBadge modelDrafted={c.llmDrafted} aiLabel="AI · ADVISORY" engineLabel="DETERMINISTIC · ADVISORY" />
                    </div>
                    <div>{c.narrative}</div>
                  </div>
                ))}
              </Fold>
              <NavLink to="commentary" kind="chip">Proposal Commentary →</NavLink>
            </div>
          ) : (
            <EmptyState glyph="§" title="No credit summary drafted yet"
              sub="It is optional; the decision stands on the figures of record above."
              action={<NavLink to="creditproposal" kind="chip">Open Credit Proposal →</NavLink>} />
          )}
      </Card>

      <PrecedentsCard reference={reference} />

      {decA.data && (
        <Card title="Routing record" right={<DeterministicBadge label="DoA ROUTING · OF RECORD" />}>
          <Fold label="Show how the DoA matrix routed this deal">
            <span className="muted small">As recorded at routing time. Absent fields predate the record.</span>
            <KeyValue keyPrefix="cockpit-routing" items={[committeeRow(decA.data)]} />
            <RoutingRecord d={decA.data} />
          </Fold>
        </Card>
      )}

      <DecisionBar reference={reference} deal={deal} decA={decA} rating={rating} pricing={pricing} />
    </>
  );
}

function ExposureCard({ q, reference, ccy }: { q: AsyncResult<any>; reference: string; ccy: string }) {
  if (q.loading && !q.data) return <LoadingState label="Loading Customer-360" />;
  if (q.error && !none(q)) return <ErrorState what="Customer-360" error={q.error} status={q.errorStatus} onRetry={q.reload} />;
  const c360 = q.data;
  if (!c360) {
    return <EmptyState glyph="◴" title="No exposure booked yet" sub="Exposure appears once the deal is booked."
      action={<NavLink to="customer360" kind="chip">Customer-360 →</NavLink>} />;
  }
  const lim = c360.limitsAndUtilisation || {};
  const rar = c360.raroc || {};
  const prov = c360.provisioning || {};
  const dpd = Number(lim.daysPastDue ?? 0);
  return (
    <div className="stack">
      <StatGrid>
        <Stat label="EAD" value={fmt.money(lim.ead ?? 0, ccy)} />
        <Stat label="RWA" value={fmt.money(lim.rwa ?? 0, ccy)} />
        <Stat label="Days past due" value={dpd} tone={dpd > 0 ? "bad" : "ok"} />
      </StatGrid>
      <KeyValue items={[
        ...(prov.stage ? [["Provisioning", <StatusChip status={prov.stage} />] as [string, ReactNode]] : []),
        ...(rar.tracked ? [["RAROC · actual", (
          <span className="row">
            {fmt.pct(rar.latestActual ?? 0, 2)}
            {/* materialMiss is the server's flag against its own threshold — never a UI constant. */}
            {rar.materialMiss === true && <StatusChip status="BELOW_HURDLE" label="MATERIAL MISS" tone="bad" />}
          </span>
        )] as [string, ReactNode]] : []),
      ]} />
      <ChargePostureChip reference={reference} />
      <CollectionsChip reference={reference} />
      <NavLink to="customer360" kind="chip">Customer-360 →</NavLink>
    </div>
  );
}

function CovenantsCard({ covsA, testsA, sanctionDecision }: {
  covsA: AsyncResult<any[]>; testsA: AsyncResult<any[]>;
  /** The sanction of record; a covenant created after its decidedAt is marked ADDED AFTER SANCTION. */
  sanctionDecision: any | null;
}) {
  const covs = covsA.data ?? [];
  const postSanction = covs.filter((c: any) => addedAfterSanction(c, sanctionDecision) != null).length;
  const tests = testsA.data ?? [];
  const breaches = tests.filter((t: any) => t && t.passed === false);
  const loading = (covsA.loading && !covsA.data) || (testsA.loading && !testsA.data);
  const failed = (covsA.error && !none(covsA)) ? covsA : (testsA.error && !none(testsA)) ? testsA : null;
  return (
    <Card title="Covenants"
      right={<DeterministicBadge label="COVENANT TESTS · DETERMINISTIC" />}>
      {loading ? <LoadingState label="Loading covenants" />
        : failed ? <ErrorState what="covenants" error={failed.error} status={failed.errorStatus} onRetry={() => { covsA.reload(); testsA.reload(); }} />
        : (
          <div className="stack">
            <StatGrid>
              <Stat label="Covenants" value={covs.length} />
              <Stat label="Tests run" value={tests.length} />
              <Stat label="Breaches" value={breaches.length} tone={breaches.length > 0 ? "bad" : "ok"} />
            </StatGrid>
            {covs.length === 0 ? (
              <EmptyState glyph="◴" title="No covenants set on this deal" action={<NavLink to="covenants" kind="chip">Covenants →</NavLink>} />
            ) : (
              <Fold label="Show the covenants" count={covs.length} defaultOpen={postSanction > 0}>
              <DataTable minimal={covs.length <= 12} id="cockpit-covenants" rows={covs} rowKey={(c: any) => String(c.id)}
                columns={[
                  {
                    key: "metric", header: "Metric", render: (c: any) => (
                      <div>{c.metric}<AddedAfterSanctionChip a={addedAfterSanction(c, sanctionDecision)} /></div>
                    ),
                  },
                  { key: "test", header: "Test", nowrap: true, value: (c: any) => `${c.operator} ${c.threshold}`, render: (c: any) => <span className="mono">{c.operator} {c.threshold}</span> },
                  { key: "testFrequency", header: "Frequency", render: (c: any) => humanize(c.testFrequency) },
                  { key: "breachSeverity", header: "Severity", render: (c: any) => <StatusChip status={c.breachSeverity} /> },
                ]} />
              </Fold>
            )}
            {postSanction > 0 && (
              <Notice kind="warn" title={`${postSanction} covenant(s) added after the sanction of record`}>
                The approver did not sanction them; they are marked above and in <NavLink to="covenants">Covenants</NavLink>.
              </Notice>
            )}
            {breaches.length > 0 && (
              <>
                <Notice kind="warn" title={`${breaches.length} open breach${breaches.length === 1 ? "" : "es"}`}>
                  Breaches are dispositioned in <NavLink to="covenants">Covenants</NavLink>.
                </Notice>
                <DataTable minimal id="cockpit-breaches" rows={breaches.slice(0, 8)} rowKey={(t: any) => String(t.id)}
                  columns={[
                    { key: "testedAt", header: "When", nowrap: true, render: (t: any) => fmt.dateTime(t.testedAt) },
                    { key: "metric", header: "Metric" },
                    { key: "test", header: "Test", nowrap: true, render: (t: any) => <span className="mono">{t.operator} {t.threshold}</span> },
                    { key: "observed", header: "Observed", align: "right", render: (t: any) => fmt.num(t.observed, 2) },
                    { key: "breachSeverity", header: "Severity", render: (t: any) => <StatusChip status={t.breachSeverity} /> },
                  ]} />
              </>
            )}
          </div>
        )}
    </Card>
  );
}

/**
 * The decision action bar. Read-first everywhere else on the page; this is the one place a named
 * human acts. It posts `decision.decide` as the signed-in identity; the server resolves the
 * qualifying role and enforces authority and SoD (a 403 renders as a governance refusal). On a
 * committee-tier deal the outcome records a named vote, and the Committee Room shows the quorum.
 */
function DecisionBar({ reference, deal, decA, rating, pricing }: {
  reference: string; deal: any; decA: AsyncResult<any>; rating: any; pricing: any;
}) {
  const { actor, roles } = useApp();
  const d = decA.data;
  const committee = !!d?.committeeMode;
  const decided = d?.status === "DECIDED";
  const ranked = !!d?.requiredAuthority && AUTHORITY_RANK[String(d.requiredAuthority).toUpperCase()] != null;
  const belowAuthority = ranked && roles.length > 0 && !meetsAuthority(roles, d.requiredAuthority);
  const routerSod = committee ? sodReason(actor, { maker: d?.routedBy, rule: ROUTER_RULE, makerRole: "router" }) : null;
  // The committee round (engine approval gate) — read only for a pending committee decision, so the
  // vote's dialog can say whether this vote meets the quorum (it is never tallied here).
  const stageKey: string = d?.approvalGateStageKey || "APPROVAL";
  const roundA = useAsync<WorkflowGateView | null>(
    () => (committee && !decided ? workflow.gate(reference, stageKey) : Promise.resolve(null)),
    [reference, stageKey, committee, decided, d?.id]);
  const reloadDecision = () => { decA.reload(); roundA.reload(); };

  const authorityLine = d ? (
    <div className="row">
      <span className="muted">Required authority <b>{authorityLabel(d.requiredAuthority)}</b>{committee ? " · committee tier" : ""}</span>
      {committee && <CommitteeGateChip reference={reference} stageKey={d.approvalGateStageKey || "APPROVAL"} />}
    </div>
  ) : null;

  // Nothing to act on (loading, unreadable, not routed, decided): an ordinary card, never a sticky
  // bar that covers content (contract §14). Only a pending decision gets the sticky action bar.
  if (!d || decided) {
    return (
      <Card title="Decision" right={<HumanBadge label="NAMED HUMAN DECIDES" />}>
        {decA.loading && !d ? <LoadingState label="Loading the decision" rows={2} />
          : decA.error && !none(decA) ? <ErrorState what="the decision" error={decA.error} status={decA.errorStatus} onRetry={decA.reload} />
          : !d ? (
            <Notice kind="info" title="Not routed for approval yet">
              Route the deal from the <NavLink to="workspace" opts={{ focus: "section:approval" }}>Deal Workspace</NavLink>; the decision controls then appear here.
            </Notice>
          ) : (
            <div className="stack">
              {authorityLine}
              <div className="row">
                <StatusChip status={d.outcome} label={outcomeLabel(d.outcome).toUpperCase()} />
                <span className="muted small">decided by {d.decidedBy || "—"}{d.deciderRole ? ` (${authorityLabel(d.deciderRole)})` : ""}{d.decidedAt ? ` · ${fmt.dateTime(d.decidedAt)}` : ""}</span>
              </div>
              {d.rationale && <div><span className="muted small">Rationale:</span> {d.rationale}</div>}
              {(d.conditions || []).length > 0 && (
                <div>
                  <span className="muted small">Conditions</span>
                  <ul className="mb-0">{d.conditions.map((c: string, i: number) => <li key={i}>{c}</li>)}</ul>
                </div>
              )}
              <span className="muted small">
                Decision of record captured.{" "}
                {committee
                  ? <>The votes and quorum behind it are in the <NavLink to="committee">Committee Room</NavLink>.</>
                  : <>Committee packs and minutes: <NavLink to="committee">Committee Room</NavLink>.</>}
              </span>
            </div>
          )}
      </Card>
    );
  }

  return (
    <div className="dc-actionbar" role="region" aria-label="Decision action bar">
      <div className="dc-actionbar-inner stack">
        {authorityLine}
        {committee && (
          <Notice kind="info">
            Quorum is tallied in the <NavLink to="committee">Committee Room</NavLink>. An outcome recorded here is your named vote.
          </Notice>
        )}
        {belowAuthority && (
          <Notice kind="warn">
            Your roles ({roles.join(", ")}) are below {authorityLabel(d.requiredAuthority)} — the server will refuse this decision.
          </Notice>
        )}
        <DecisionOutcome
          verb={committee ? "vote" : "decision"}
          allowed={!routerSod} reason={routerSod} rule={ROUTER_RULE}
          reload={reloadDecision}
          // The pre-vote conflict-of-interest prompt, from the decision's own flag (the server stays the gate).
          coiGate={{ required: !!d.requireCoiAttestation, reference }}
          // Single signatory: the outcome is the decision. Committee: one vote, which records the
          // decision only when the engine's approving votes reach the quorum.
          consequenceFor={(o) => decideConsequence(o, d, roundA.error ? null : roundA.data)}
          summary={
            <KeyValue items={[
              ["Deal", <span className="ref">{reference}</span>],
              ["Counterparty", deal.counterpartyName ?? "—"],
              ["Required authority", authorityLabel(d.requiredAuthority)],
              // The grade the decision was ROUTED on (the decision record's own grade) — then the
              // rating's current grade with its approval state, never "of record" while unconfirmed.
              ["Routed on grade", d.finalGrade ? <GradeBadge grade={d.finalGrade} />
                // tone override: NOT_STATED is a missing value on the decision read, not a status
                : <StatusChip status="NOT_STATED" label="NOT STATED" tone="neutral" />],
              [rating ? currentGrade(rating).label : "Grade of record", rating ? <CurrentGradeValue rating={rating} /> : <GradeBadge grade={undefined} />],
              ["Recommended rate", pricing ? fmt.pct(pricing.recommendedRate, 2) : "—"],
              ["RAROC vs hurdle", pricing ? `${fmt.pct(pricing.raroc, 2)} vs ${fmt.pct(pricing.hurdleRaroc, 2)}` : "—"],
              ["Recorded as", <span className="ref">{actor}</span>],
            ]} />
          }
          onDecide={(o) => decision.decide(reference,
            { outcome: o.outcome, role: d.requiredAuthority, rationale: o.rationale, conditions: o.conditions }, actor)}
        />
        {committee && sameActor(actor, d.routedBy) && (
          <span className="muted small">Committee members other than the router vote in the <NavLink to="committee">Committee Room</NavLink>.</span>
        )}
      </div>
    </div>
  );
}
