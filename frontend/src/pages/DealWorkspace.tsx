/**
 * Deal Workspace — the case file for the active deal.
 *
 * The deal comes from the shell (ctx.ref, carried by the DealContextBar in the header); this
 * screen never keeps a deal of its own. Figures of record (grade / PD / LGD / EAD, capital, RAROC
 * pricing, ECL) carry a DeterministicBadge; every human gate is a GateButton with its SoD reason
 * stated in advance; every write goes through useAction (typed dialogs, no canned payloads, the
 * verified actor). Advisory and source-lane outputs say which lane produced them, per object.
 */
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { PolicyField, policyMissing, useFormPolicy } from "../policy-field";
import { collateralRegistry, config, counterparty, decision, origination, portfolio, risk, tracking as covTracking, workflow, fmt, withdrawalNotice, type ExposureNormsPreview, type WorkflowGateView, type WorkflowView } from "../api";
import { canOpen, focusTarget, useApp } from "../app-context";
import { useCaseFrame } from "../case-frame-context";
import { authorityLabel, sameActor } from "../authz";
import { dealModuleRoute, dealScreens } from "../screens";
import { CommitteeGateChip, RatingValidityChip, ReRateBanner } from "../governed";
import {
  AiBadge, AsyncState, Badge, Button, Card, CodeSelect, DataTable, DegradedNotice, DeterministicBadge, DocumentFrame,
  Field, Fold, GateButton, GovFlow, GradeBadge, HumanBadge, InfoDot, KeyValue, Modal, MultiFileInput, NavLink, Notice, Panel,
  ProvenanceBadge, RefusalNotice, Select, SimChip, Stat, StatGrid, StatusChip, TableScroll, Unchanged,
  PageHeader, humanizeKey, provenanceFromActor, useAction, useAiCapability, useAsync, useFocus,
  type AsyncResult, type Col, type MultiFileStatus,
} from "../ui";
import { ExplainCard, type XaiFactor } from "../xai";
import {
  INCREMENTAL_NOT_STATED, caseRating, caseTasks, existingExposure, invalidateCaseHeader, proposedExposure,
  useCaseHeader, useCaseTasks, validityText, type CaseFigure,
} from "../case-header";
import {
  ownerNotTrackedText, stageSlaView, trackedOwner, trackerClosedStatus, trackerFollows, trackerFromWorkflowView, trackerStageLabels, type CaseTracker,
} from "../case-view-facts";
import { useCodes } from "../code-values";
import { lifecycleNeeded } from "../case-rules";
import CopilotPanel from "../CopilotPanel";
import { CalibrationChip } from "./CalibrationPreview";
import InboundMailCard from "./InboundMailCard";
import { ChannelReceivedCard } from "./ChannelReceivedCard";
import { ThirdPartyReportsSummary } from "./ThirdPartyReports";
import CollectionsCard from "./CollectionsCard";
import { ServicingCard } from "./ServicingCard";
import { DecisionOutcome, outcomeLabel } from "./DecisionOutcome";
import { AutoDecisionLog, AutoDecisionProvenance, EligibilityCard } from "./EligibilityCard";
import { AutoDecisionReversalCard } from "./AutoDecisionGates";
import { decideConsequence, ratingConfirmConsequence, routeConsequence, spreadConfirmConsequence } from "./gate-consequence";
import { ExposureNormsTable, normsConsequence } from "./ExposureNorms";
import { ShariaBoardCard } from "./ShariaBoardCard";
import { CommodityMurabahaCard } from "./CommodityMurabahaCard";
import { useDealJurisdiction } from "./deal-jurisdiction";
import { currentGrade, currentGradeStat } from "./rating-grades";
import { PerFacilityTable, capitalTraceItems, ratioPct } from "./engine-trace";
import { ProposalCitations } from "./proposal-citations";
import { RatioFigure, ratioLabel } from "./ratio-format";
import { exactLineFigure, isCanonicalLine, lineFigure } from "./statement-lines";
import { ratingConfirmBlock, ratingRefusalRule } from "./rating-sod";
import { isSimulatedSource, useSpreadConfirmCheck } from "./spread-confirm";
import {
  ChargePostureStrip, HoldingRegistry, MarketDataControls, PriorChargeCell, RegistryIdCell, RegistrySearchCell,
  RevaluationTable, postureIndex, useConnectorMode, type Revaluation,
} from "./ChargeRegistry";
import { GapReportCard, IntegrityCell, useIntegrity } from "./doc-integrity";

/* ------------------------------------------------------------------ constants & helpers */

/** Demo sample financials render ONLY in a demo build, and every line says SIMULATED (§8.5). */
const DEMO_BUILD = (import.meta as any).env?.VITE_HELIX_DEMO === "true";
const simLine = (v: number) => ({ value: v, sourceDocument: "SIMULATED" });
const demoPeriods = (currency: string) => ({
  periods: [
    { label: "FY2024", gaap: "IND_AS", currency, lines: {
      REVENUE: simLine(5e9), COGS: simLine(3.2e9), OPERATING_EXPENSES: simLine(0.9e9), DEPRECIATION: simLine(0.2e9),
      INTEREST_EXPENSE: simLine(0.15e9), TAX: simLine(0.12e9), TOTAL_ASSETS: simLine(6e9), CURRENT_ASSETS: simLine(2.5e9),
      CASH: simLine(0.6e9), CURRENT_LIABILITIES: simLine(1.5e9), SHORT_TERM_DEBT: simLine(0.5e9), LONG_TERM_DEBT: simLine(1.2e9),
      CURRENT_PORTION_LTD: simLine(0.2e9), NET_WORTH: simLine(2.8e9), CFO: simLine(0.7e9) } },
    { label: "FY2023", gaap: "IND_AS", currency, lines: {
      REVENUE: simLine(4.5e9), COGS: simLine(2.95e9), OPERATING_EXPENSES: simLine(0.85e9), DEPRECIATION: simLine(0.18e9),
      INTEREST_EXPENSE: simLine(0.16e9), TAX: simLine(0.1e9), TOTAL_ASSETS: simLine(5.6e9), CURRENT_ASSETS: simLine(2.3e9),
      CASH: simLine(0.5e9), CURRENT_LIABILITIES: simLine(1.45e9), SHORT_TERM_DEBT: simLine(0.55e9), LONG_TERM_DEBT: simLine(1.25e9),
      CURRENT_PORTION_LTD: simLine(0.2e9), NET_WORTH: simLine(2.5e9), CFO: simLine(0.6e9) } },
  ],
});

/**
 * RiskService.explainCapital is a String.formatted template over the engine trace (no LlmClient),
 * so its prose is deterministic on every deployment — a single-branch path, not a guess. The
 * rating factor table beside it is the scorecard's own breakdown.
 */
const CAPITAL_EXPLANATION_IS_MODEL_DRAFTED = false;

const str = (v: unknown) => String(v ?? "").trim();

/** A read where 404 means "none yet" — resolved as null; every other failure still surfaces. */
function useMaybe<T>(fn: () => Promise<T>, deps: any[]): AsyncResult<T | null> {
  return useAsync<T | null>(() => fn().catch((e: any) => {
    if (e?.status === 404) return null;
    throw e;
  }), deps);
}

/* Section anchors: the jump-list, the next-action CTA and useFocus("section"). */
const WS_SECTIONS: { id: string; label: string }[] = [
  { id: "ws-facilities", label: "Facilities" },
  { id: "ws-collateral", label: "Collateral" },
  { id: "ws-documents", label: "Documents" },
  { id: "ws-third-party", label: "Third-party reports" },
  { id: "ws-spreading", label: "Spreading" },
  { id: "ws-rating", label: "Rating" },
  { id: "ws-capital", label: "Capital" },
  { id: "ws-pricing", label: "Pricing" },
  { id: "ws-eligibility", label: "Eligibility" },
  { id: "ws-approval", label: "Approval" },
  { id: "ws-covenants", label: "Covenants" },
  { id: "ws-proposal", label: "Proposal" },
  { id: "ws-booking", label: "Book & monitor" },
  { id: "ws-collections", label: "Collections" },
  { id: "ws-servicing", label: "Servicing" },
];
/**
 * focus `section:<name>[:<id>]` → anchor. `monitor` is the EWS disposition inside Book & monitor; `modules` opens the
 * Lifecycle card's folded module list.
 */
const FOCUS_SECTION: Record<string, string> = {
  modules: "ws-lifecycle", facilities: "ws-facilities", collateral: "ws-collateral", documents: "ws-documents", spreading: "ws-spreading",
  thirdparty: "ws-third-party",
  rating: "ws-rating", capital: "ws-capital", pricing: "ws-pricing", approval: "ws-approval",
  covenants: "ws-covenants", proposal: "ws-proposal", booking: "ws-booking", monitor: "ws-booking",
  collections: "ws-collections",
  servicing: "ws-servicing",
};
const NEXT_ACTION: Record<string, { label: string; anchor: string }> = {
  Intake: { label: "Add facilities", anchor: "ws-facilities" },
  Documents: { label: "Attach documents", anchor: "ws-documents" },
  Spread: { label: "Enter spreading", anchor: "ws-spreading" },
  Confirmed: { label: "Confirm spread", anchor: "ws-spreading" },
  Rated: { label: "Run rating", anchor: "ws-rating" },
  Capital: { label: "Compute capital", anchor: "ws-capital" },
  Priced: { label: "Run pricing", anchor: "ws-pricing" },
  Decided: { label: "Route for decision", anchor: "ws-approval" },
};
const scrollToSection = (id: string) => document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });

/** Any of these from the user ends a focus pin — the user is now steering the scroll. */
const USER_SCROLL_EVENTS = ["wheel", "touchstart", "keydown", "pointerdown"] as const;
/** How long a focused section is held in view while the cards above it finish loading. */
const PIN_MS = 10000;

/**
 * Bring a focused section into view and HOLD it there while the case file settles: every card
 * above it loads on its own, so a single scroll lands on the wrong place once their heights grow.
 * Re-pins on each layout change of the section list until the user scrolls / clicks / types, or
 * PIN_MS passes. Each effect run owns its own timers and listeners (no "already scrolled" ref), so
 * StrictMode's mount → cleanup → mount still scrolls, and a repeated focus (seq) re-pins.
 */
function useSectionPin(anchor: string | undefined, seq: number) {
  useEffect(() => {
    if (!anchor) return;
    let done = false;
    let ro: ResizeObserver | null = null;
    const pin = () => { if (!done) document.getElementById(anchor)?.scrollIntoView({ block: "start" }); };
    const stop = () => {
      if (done) return;
      done = true;
      ro?.disconnect();
      window.clearTimeout(start);
      window.clearTimeout(cap);
      USER_SCROLL_EVENTS.forEach((ev) => window.removeEventListener(ev, stop, true));
    };
    const start = window.setTimeout(() => {
      pin();
      const host = document.getElementById(anchor)?.parentElement;
      if (host && typeof ResizeObserver !== "undefined") { ro = new ResizeObserver(pin); ro.observe(host); }
    }, 60);
    const cap = window.setTimeout(stop, PIN_MS);
    USER_SCROLL_EVENTS.forEach((ev) => window.addEventListener(ev, stop, { capture: true, passive: true }));
    return stop;
  }, [anchor, seq]);
}

// The deal STRUCTURE may only be edited pre-sanction — mirrors OriginationService.STRUCTURE_EDITABLE_STATUSES.
const STRUCTURE_EDITABLE_STATUSES = new Set(["DRAFT", "INTAKE", "SPREADING", "RATING", "CAPITAL", "PRICING"]);
const isStructureEditable = (status?: string) => STRUCTURE_EDITABLE_STATUSES.has((status || "").toUpperCase());

// ui-contract: allow raw-vocab — no CODE_VALUE domain PERFECTION_STATUS (backend follow-up: seed it)
const PERFECTION_STATUSES = ["NOT_PERFECTED", "IN_PROGRESS", "PERFECTED"].map((c) => ({ code: c, label: c.replace(/_/g, " ") }));
// ui-contract: allow raw-vocab — no CODE_VALUE domain SUBLIMIT_CODE; the code → product map is the product catalogue's
const SUBLIMIT_PRODUCTS: Record<string, string> = {
  CC: "CASH_CREDIT", OD: "OVERDRAFT", BD: "BILL_DISCOUNTING", PCFC: "PACKING_CREDIT",
  LC_INLAND: "LETTER_OF_CREDIT", LC_FOREIGN: "LETTER_OF_CREDIT", BG_PERF: "BANK_GUARANTEE", BG_FIN: "BANK_GUARANTEE",
};
// ui-contract: allow raw-vocab — no CODE_VALUE domain COLLATERAL_DOC_KIND (the extractor's own kinds)
const COLLATERAL_DOC_KINDS = ["VALUATION_REPORT", "TITLE_DEED", "INSURANCE_POLICY", "VEHICLE_RC", "BOND_CERT", "PG_DEED"]
  .map((k) => ({ code: k, label: k.replace(/_/g, " ") }));

/* ------------------------------------------------------------------ screen */

export default function DealWorkspace({ reference }: { reference: string }) {
  const app = useAsync(() => origination.get(reference), [reference]);
  // Counts every arriving section focus, so the same section twice still re-pins it.
  const [focusSeq, setFocusSeq] = useState(0);
  const section = useFocus("section", () => setFocusSeq((n) => n + 1));
  return (
    <div className="stack">
      <PageHeader lanes={["ai", "human", "det", "source"]} context="deal"
        actions={<>{app.data && <WithdrawDeal a={app.data} reload={app.reload} />}<NavLink to="deals" kind="button" withoutDeal>Pipeline</NavLink></>} />
      <AsyncState q={app} what={`deal ${reference}`} notFoundIsEmpty
        empty={{ title: `Deal ${reference} not found`, sub: "Pick another deal in the Deal picker above.", action: <NavLink to="deals" kind="button" withoutDeal>Open the pipeline</NavLink> }}>
        {(a) => <WorkspaceBody reference={reference} a={a} reloadApp={app.reload} section={section} focusSeq={focusSeq} />}
      </AsyncState>
    </div>
  );
}

// Statuses a withdrawal can no longer apply to (origination refuses them: WITHDRAWN is terminal, the BINDING
// statuses and DISBURSED carry a decision of record). Mirrors StatusOfRecord.BINDING + DISBURSED + WITHDRAWN.
const NOT_WITHDRAWABLE = new Set(["WITHDRAWN", "APPROVED", "CONDITIONALLY_APPROVED", "DECLINED", "DISBURSED"]);
// The roles origination's application-withdraw action allows (ProtectedAction.APPLICATION_WITHDRAW).
const WITHDRAW_ROLES = new Set(["RM", "RM_HEAD", "CREDIT_OPS"]);

/**
 * Withdraw the deal — the owning RM's act (owner decision 2026-12-02). The owner is the counterparty's RM of record;
 * when that RM is unavailable or has left, an RM head reassigns the counterparty (Counterparties → Reassign) and the
 * new owner withdraws. Shown only to people who hold application-withdraw; origination enforces the rule (403
 * naming the owner) whatever this button shows.
 */
function WithdrawDeal({ a, reload }: { a: any; reload: () => void }) {
  const { actor, roles } = useApp();
  const cp = useMaybe<any>(() => (a.counterpartyId != null ? counterparty.get(Number(a.counterpartyId)) : Promise.resolve(null)),
    [a.counterpartyId]);
  const act = useAction();
  const status = String(a.status ?? "").toUpperCase();
  if (NOT_WITHDRAWABLE.has(status) || !roles.some((r) => WITHDRAW_ROLES.has(r))) return null;
  const owner: string | null = cp.data?.rmId ?? null;
  const reason = cp.loading ? "Reading the owning RM…"
    : cp.error ? `The owning RM cannot be read (${cp.error}), so the withdrawal would be refused`
    : !owner ? "No owning RM is recorded: an RM head assigns one first"
    : !sameActor(actor, owner) ? `Only the owning RM (${owner}) may withdraw this deal`
    : null;
  return (
    <GateButton kind="ghost" allowed={!reason} reason={reason} busy={act.busy}
      title={owner && !sameActor(actor, owner) ? `If ${owner} is unavailable or has left, an RM head reassigns the counterparty on Counterparties` : undefined}
      consequence={<>This records the deal as WITHDRAWN under your name. It is terminal: a withdrawn borrower returns as a new application.</>}
      onClick={() => act.run(() => origination.withdraw(a.reference, actor), {
        confirm: {
          title: `Withdraw deal ${a.reference}?`, tone: "danger", confirmLabel: "Withdraw deal",
          body: "The deal closes for good; any pending credit decision on it is closed too. Nothing already decided can be withdrawn.",
        },
        success: `Deal ${a.reference} withdrawn`,
        reload,
      })}>Withdraw deal…</GateButton>
  );
}

function WorkspaceBody({ reference, a, reloadApp, section, focusSeq }: {
  reference: string; a: any; reloadApp: () => void; section?: string; focusSeq: number;
}) {
  const analysis = useMaybe(() => origination.analysis(reference), [reference]);
  const docs = useAsync<any[]>(() => origination.docs(reference), [reference]);
  const summary = useAsync<any>(() => risk.summary(reference), [reference]);
  const dec = useMaybe(() => decision.latest(reference), [reference]);
  const covs = useAsync<any[]>(() => decision.covenants(reference), [reference]);
  const facs = useAsync<any[]>(() => origination.facilityViews(reference), [reference]);
  const cols = useAsync<any[]>(() => origination.collaterals(reference), [reference]);
  const revals = useAsync<Revaluation[]>(() => origination.colRevaluations(reference), [reference]);
  const wfView = useMaybe<WorkflowView>(() => workflow.view(reference), [reference]);

  const reload = () => {
    reloadApp(); analysis.reload(); docs.reload(); summary.reload(); dec.reload(); covs.reload();
    facs.reload(); cols.reload(); revals.reload();
  };

  const an: any = analysis.data, sum = summary.data, d: any = dec.data;
  const rating = sum?.rating, capital = sum?.capital, pricing = sum?.pricing;
  const editable = isStructureEditable(a.status);
  // Inside the case frame (case navigation only): the frame owns the case facts and the stage progress.
  const framed = useCaseFrame() != null;

  const steps = [
    { k: "Intake", done: true },
    { k: "Documents", done: (docs.data || []).length > 0 },
    { k: "Spread", done: (an?.periods || []).length > 0 },
    { k: "Confirmed", done: !!a.spreadConfirmed },
    { k: "Rated", done: !!rating },
    { k: "Capital", done: !!capital },
    { k: "Priced", done: !!pricing },
    { k: "Decided", done: d?.status === "DECIDED" },
  ];
  const nextStep = steps.find((s) => !s.done);
  const nextAction = nextStep ? NEXT_ACTION[nextStep.k] : undefined;

  // useFocus("section") — `section:<name>[:<record id>]`. The anchor is pinned into view while the
  // cards above it load (their heights change), and the record id preselects its row below.
  const { name: focusName, id: focusId } = focusTarget(section);
  const focusAnchor = focusName ? FOCUS_SECTION[focusName] : undefined;
  useSectionPin(focusAnchor, focusSeq);
  const focusIdFor = (name: string) => (focusName === name ? focusId : undefined);

  // The case header (card + the DealContextBar's facts) re-reads when one of the facts it quotes moves on
  // this screen: the deal's status, the decision, the rating of record or a facility amount. Tracked only
  // once every read has settled, so the first load does not read twice.
  const caseKey = docs.loading || summary.loading || dec.loading || facs.loading ? null : [
    a.status, a.updatedAt, d?.id, d?.status, d?.outcome, rating?.id, rating?.confirmed, rating?.finalGrade,
    (facs.data ?? []).map((f: any) => `${f.id}:${f.amount}:${f.currency}`).join(","),
  ].join("|");

  return (
    <>
      {/* Inside the case frame (case navigation) the frame's case head already carries these facts and the
          stage bar replaces the pill strip, so the case file shows neither; module mode is unchanged. */}
      {framed
        ? <CaseHeaderRefresh reference={reference} refreshKey={caseKey} />
        : <CaseHeaderCard reference={reference} deal={a} refreshKey={caseKey} wf={wfView} />}

      <section id="ws-lifecycle" className="ws-anchor">
        <LifecycleCard reference={reference} counterpartyRef={a.counterpartyRef} wf={wfView} steps={steps} nextStep={nextStep?.k} nextAction={nextAction}
          framed={framed} modulesFocused={focusName === "modules"} />
        <ChannelReceivedCard reference={reference} sourceChannel={a.sourceChannel} sourceExternalRef={a.sourceExternalRef} />
      </section>

      <nav className="ws-jumpbar" aria-label="Deal sections">
        {WS_SECTIONS.map((s) => (
          <Button key={s.id} size="sm" kind="subtle" onClick={() => scrollToSection(s.id)}>{s.label}</Button>
        ))}
      </nav>
      {focusName && !focusAnchor && <Notice kind="warn">Section “{focusName}” not found on the Deal Workspace.</Notice>}

      <section id="ws-facilities" className="ws-anchor">
        <FacilitiesCard reference={reference} deal={a} q={facs} editable={editable} onChange={() => { facs.reload(); reloadApp(); }} />
      </section>

      <section id="ws-collateral" className="ws-anchor">
        <CollateralCard reference={reference} deal={a} q={cols} facilities={facs.data ?? []} revals={revals.data ?? []}
          editable={editable} onChange={() => { cols.reload(); revals.reload(); }} />
      </section>

      <CollateralIntelBlock reference={reference} deal={a} cols={cols.data ?? []} revals={revals}
        onChange={() => { cols.reload(); revals.reload(); }} />

      <section id="ws-documents" className="ws-anchor">
        <div className="stack">
          <DocumentsCard reference={reference} q={docs} />
          <InboundMailCard reference={reference} onAccepted={docs.reload} focusMailId={focusIdFor("documents")} focusSeq={focusSeq} />
        </div>
      </section>

      <section id="ws-third-party" className="ws-anchor">
        <ThirdPartyReportsSummary reference={reference} />
      </section>

      <section id="ws-spreading" className="ws-anchor">
        <SpreadingCard reference={reference} deal={a} q={analysis} onChange={reload} />
      </section>

      <section id="ws-rating" className="ws-anchor">
        <RatingCard reference={reference} deal={a} summary={summary} onChange={reload} capital={capital}
          latestDecision={dec.loading || dec.error ? undefined : dec.data ?? null} />
      </section>

      <section id="ws-capital" className="ws-anchor">
        <CapitalCard reference={reference} deal={a} rating={rating} capital={capital} onChange={reload} />
      </section>

      <section id="ws-pricing" className="ws-anchor">
        <PricingCard reference={reference} deal={a} capital={capital} pricing={pricing} onChange={reload} />
      </section>

      <section id="ws-sharia" className="ws-anchor">
        <ShariaBoardCard reference={reference} onChange={reload}
          refreshKey={`${pricing?.id ?? ""}|${pricing?.acceptedBy ?? ""}|${(facs.data ?? []).map((f: any) => `${f.id}:${f.facilityType}:${f.amount}:${f.tenorMonths}:${(f.sublimits ?? []).length}`).join(",")}`} />
        <CommodityMurabahaCard reference={reference} onChange={reload} refreshKey={`${pricing?.id ?? ""}|${pricing?.acceptedBy ?? ""}`} />
      </section>

      <section id="ws-eligibility" className="ws-anchor">
        <EligibilityCard reference={reference} deal={a} />
      </section>

      <section id="ws-approval" className="ws-anchor">
        <AutoDecisionLog reference={reference} />
        <AutoDecisionReversalCard reference={reference} onChange={reload} />
        <ApprovalCard reference={reference} rating={rating} pricing={pricing} dec={dec} covs={covs} onChange={reload} />
      </section>

      <section id="ws-covenants" className="ws-anchor">
        <div className="stack">
          <CovenantTestingCard reference={reference} hasCovenants={(covs.data || []).length > 0} />
          <CovenantIntelBlock reference={reference} onConfirmed={covs.reload} />
          <CovenantScheduleSummary reference={reference} />
        </div>
      </section>

      <section id="ws-proposal" className="ws-anchor">
        <ProposalCard reference={reference} deal={a} focused={focusName === "proposal"} />
      </section>

      <RarocCard reference={reference} deal={a} />

      <section id="ws-booking" className="ws-anchor">
        <BookCard reference={reference} deal={a} decided={d?.status === "DECIDED"} focusSignalId={focusIdFor("monitor")} />
      </section>

      <section id="ws-collections" className="ws-anchor">
        <CollectionsCard reference={reference} deal={a} facilities={facs.data ?? []} focusCaseId={focusIdFor("collections")} focusSeq={focusSeq} />
      </section>

      <section id="ws-servicing" className="ws-anchor">
        <ServicingCard reference={reference} facilities={facs.data ?? []} />
      </section>

      <Fold label="Show Credit Intel for this deal">
        <Card title="Ask Credit Intel about this deal" sub="Scoped to your role, grounded in this deal's data, non-binding.">
          <CopilotPanel reference={reference} compact />
        </Card>
      </Fold>
    </>
  );
}

/* ------------------------------------------------------------------ case header (4A.5 / 4A.6 / 4A.7) */

function FigureLine({ f }: { f: CaseFigure }) {
  if (f.state === "NOT_STATED") {
    return (
      <div className="stack">
        <span className="muted">Not stated</span>
        <span className="case-basis">{f.reason}{f.perCurrency && f.perCurrency.length > 0
          && <> Per currency: {f.perCurrency.map((m) => fmt.money(m.amount, m.currency)).join(" · ")}.</>}</span>
      </div>
    );
  }
  return (
    <div className="stack">
      <span><b className="num">{fmt.money(f.amount, f.currency)}</b>
        {f.alt && <span className="muted"> · {fmt.money(f.alt.amount, f.alt.currency)} in the deal currency</span>}</span>
      <span className="case-basis">{f.basis}</span>
    </div>
  );
}

/** One labelled fact, the label above its value (the basis is prose, so it is never a right-aligned KeyValue). */
function CaseRow({ k, fig, children }: { k: string; fig: string; children: ReactNode }) {
  return (
    <div className="case-row" data-case-fig={fig}>
      <span className="case-row-k">{k}</span>
      <div className="stack">{children}</div>
    </div>
  );
}

/**
 * The case header cards (REVIEW-ASSESSMENT 4A.5 exposure, 4A.7 rating and validity, 4A.6 owner): every
 * figure quoted from its owner with its basis visible — the same derivations as the DealContextBar's
 * compact facts (case-header.ts). The owner is the workflow tracker's own owner verdict (with its basis)
 * while the tracker follows the deal's evidence (LIFECYCLE-PLAN §6.2); otherwise it is named only by an
 * open queue item for this deal, and the reason is the tracker's own gap.
 */
function useCaseHeaderRefresh(reference: string, refreshKey: string | null) {
  const seen = useRef<string | null>(null);
  useEffect(() => {
    if (refreshKey == null) return;
    if (seen.current != null && seen.current !== refreshKey) invalidateCaseHeader(reference);
    seen.current = refreshKey;
  }, [refreshKey, reference]);
}

/**
 * Inside the case frame the case header card is not rendered (the frame's case head shows the same facts),
 * but a fact this screen moves must still re-read the frame and the case state: the same invalidation,
 * with no DOM.
 */
function CaseHeaderRefresh({ reference, refreshKey }: { reference: string; refreshKey: string | null }) {
  useCaseHeaderRefresh(reference, refreshKey);
  return null;
}

function CaseHeaderCard({ reference, deal, refreshKey, wf }: {
  reference: string; deal: any; refreshKey: string | null; wf: AsyncResult<WorkflowView | null>;
}) {
  const h = useCaseHeader(reference, deal.status);
  // The workflow view the Lifecycle card already reads: its `tracking` is workflow-service's verdict, quoted.
  const tracker: CaseTracker | null = wf.loading ? null : trackerFromWorkflowView(wf.data, wf.error ? String(wf.error) : null, reference);
  const verdict = trackedOwner(tracker);
  const sla = stageSlaView(tracker);
  const tq = useCaseTasks(reference, deal.status);
  useCaseHeaderRefresh(reference, refreshKey);
  const dec = h.decision.data;
  const rating = caseRating(h.summary.data, dec);
  const proposedLoading = h.decision.loading || (!dec?.routingBasis && h.envelope.loading);
  const proposed = proposedLoading ? null : proposedExposure(dec, h.envelope.data, deal, { decision: h.decision.error, envelope: h.envelope.error });
  const existing = h.decision.loading ? null : existingExposure(dec, h.decision.error);
  const validity = h.validity.loading ? null : validityText(h.validity.data, rating.ratingId);
  const t = tq.loading || h.decision.loading ? null : caseTasks(tq.data, dec, rating);
  const loading = <span className="muted">Loading…</span>;
  return (
    <Card title="Case header" sub="Exposure, rating and who holds the deal now — each quoted from the service that owns it, with its basis."
      right={<DeterministicBadge label="QUOTED FROM RECORD" />}>
      <div className="case-header-grid" data-case-header={reference}>
        <Panel title="Exposure">
          <CaseRow k="Proposed" fig="proposed">{proposed ? <FigureLine f={proposed} /> : loading}</CaseRow>
          <CaseRow k="Existing" fig="existing">{existing ? <FigureLine f={existing} /> : loading}</CaseRow>
          <CaseRow k="Incremental" fig="incremental">
            <span className="muted">Not stated</span><span className="case-basis">{INCREMENTAL_NOT_STATED}</span>
          </CaseRow>
        </Panel>
        <Panel title="Rating">
          {h.summary.error && <DegradedNotice source="Risk rating" error={h.summary.error}>the grade of record is not shown</DegradedNotice>}
          <CaseRow k={rating.grade && !rating.confirmed ? "Proposed (pending approval)" : "Grade of record"} fig="grade">
            {h.summary.loading ? loading : rating.grade
              ? <span className="row gap-6"><GradeBadge grade={rating.grade} />{rating.pd != null && <span className="num">PD {fmt.pct(rating.pd, 2)}</span>}
                  <StatusChip status={rating.confirmed ? "CONFIRMED" : "PENDING"} label={rating.confirmed ? "CONFIRMED" : "NOT CONFIRMED"} /></span>
              : <span className="muted">Not rated yet</span>}
            {rating.grade && (rating.confirmedBy || rating.pins.length > 0) && (
              <span className="case-basis">
                {rating.confirmedBy && <>Confirmed by <span className="ref">{rating.confirmedBy}</span>. </>}
                {rating.pins.length > 0 && <>Pinned to {rating.pins.join(" · ")}.</>}
              </span>
            )}
          </CaseRow>
          <CaseRow k="Approved at sanction" fig="sanction-grade">
            {h.decision.loading ? loading : !rating.sanctioned
              ? <span className="muted">{!dec ? "Not sanctioned (not routed yet)"
                // #301: the stored status reads sanctioned over a latest row that is not a sanction — a later round on top of a
                // sanction of record (origination's lifecycle verdict says which), or CR-01. This card reads only the latest
                // row, so it does not claim "not sanctioned": the case navigator quotes the verdict.
                : lifecycleNeeded(dec, deal.status) ? `Not stated here: the latest decision #${dec.id ?? "—"} is ${String(dec.status).toUpperCase() === "PENDING_APPROVAL" ? "pending approval" : `decided ${outcomeLabel(dec.outcome)}`} while the deal reads ${String(deal.status).toUpperCase()} — origination's lifecycle verdict states whether an earlier sanction of record stands`
                : String(dec.status).toUpperCase() === "PENDING_APPROVAL" ? "Not sanctioned yet (the decision is pending approval)"
                : `Not sanctioned (decided ${outcomeLabel(dec.outcome)})`}</span>
              : rating.sanctionGrade == null
                ? <><b>NOT STATED</b><span className="case-basis">The approving decision records no grade.</span></>
                : <><span className="row gap-6"><GradeBadge grade={rating.sanctionGrade} />
                    <span className="small">{rating.sanctionDiffers ? "differs from the grade of record" : "same as the grade of record"}</span></span>
                  <span className="case-basis">The grade pinned when the decision was routed{dec?.decidedAt ? `; decided ${fmt.date(dec.decidedAt)}` : ""}.</span></>}
          </CaseRow>
          <CaseRow k="Validity" fig="validity">
            {validity ? <><StatusChip status={validity.tone === "ok" ? "ACTIVE" : validity.tone === "bad" ? "EXPIRED" : validity.tone === "warn" ? "DUE" : "NOT_CONFIGURED"}
              tone={validity.tone} label={validity.label.toUpperCase()} />
              <span className="case-basis">{validity.title}</span></> : loading}
          </CaseRow>
        </Panel>
        <Panel title="Current owner · task">
          {/* The tracker's verdict decides the owner while it follows the deal, so nothing is stated until that read
              has answered: "not tracked" before it does would be a guess (LIFECYCLE-PLAN §6.2). */}
          <div className="stack" data-owner={wf.loading ? "loading" : verdict ? (verdict.who || verdict.basis === "STAGE_QUEUE" || verdict.basis === "LIVE_GATE" || verdict.basis === "DOMAIN_ROW" || verdict.basis === "STAGE_ROW" ? "tracked" : "none")
            : t ? (t.owners.length > 0 ? "tracked" : "not-tracked") : "loading"} data-owner-basis={wf.loading ? undefined : verdict ? verdict.basis : t ? (t.owners.length > 0 ? "QUEUE_ITEM" : "NOT_TRACKED") : undefined}>
            {wf.loading ? loading : verdict ? (
              <div className="stack" data-owner-verdict={verdict.basis}>
                <span className="row gap-6"><b>{verdict.text}</b><InfoDot title="Where the owner comes from" text={verdict.title} align="right" /></span>
                <span className="case-basis">The workflow tracker follows this deal's evidence; the owner is its own verdict.</span>
              </div>
            ) : tq.error ? (
              <DegradedNotice source="Workflow tasks" error={tq.error}>the owner is unknown — the deal's queue items could not be read</DegradedNotice>
            ) : !t ? loading : t.owners.length === 0 ? (
              <span className="row gap-6"><b>Owner not tracked yet</b><InfoDot title="Why no owner is shown" text={ownerNotTrackedText(tracker)} align="right" /></span>
            ) : (
              t.owners.slice(0, 3).map(({ item }) => (
                <div key={item.taskRef} className="stack" data-task={item.taskRef}>
                  <span className="row gap-6">
                    <b>{item.assignee ? <span className="ref">{item.assignee}</span> : <>Unclaimed · queue <span className="ref">{item.queueKey ?? "—"}</span></>}</b>
                    <StatusChip status={item.status ?? undefined} />
                    {item.slaBreached && <StatusChip status="OVERDUE" label="PAST DUE" title="This queue item is past its own due date (its SLA, not the engine stage)" />}
                  </span>
                  <span className="case-basis">
                    {humanizeKey(String(item.taskType ?? "task"))}{item.createdAt ? ` · open since ${fmt.date(item.createdAt)}` : ""}
                    {item.dueAt ? ` · due ${fmt.date(item.dueAt)}` : ""}{" · "}
                    <NavLink to="casework" opts={{ focus: `task:${item.taskRef}` }}>{item.taskRef}</NavLink>
                  </span>
                </div>
              ))
            )}
            {!verdict && t && t.owners.length > 0 && <span className="case-basis">From an open queue item on this deal.</span>}
            {!verdict && t && t.owners.length > 3 && <span className="case-basis">+{t.owners.length - 3} more open queue items on this deal.</span>}
            {!verdict && t && t.open.some((x) => x.stale) && (
              <span className="case-basis">
                Not used as the owner: {t.open.filter((x) => x.stale).map((x) => `${humanizeKey(String(x.item.taskType ?? "task"))} (${x.item.taskRef}) — ${x.stale}`).join("; ")}.
              </span>
            )}
            {!verdict && t && t.engineStageItems > 0 && (
              <span className="case-basis">{t.engineStageItems} workflow-engine stage item{t.engineStageItems === 1 ? "" : "s"} not used: the tracker does not follow this deal's evidence, so its stage does not follow the deal.</span>
            )}
            <span className="row gap-6" data-fact="stage-sla" data-value={wf.loading ? undefined : sla.value}>
              <span className="small">Stage SLA</span>
              {wf.loading ? <span className="muted" title="Reading the workflow tracker">…</span>
                : sla.tone ? <StatusChip status={sla.tone === "bad" ? "OVERDUE" : sla.value === "GAP_BEHIND_ACT" ? "GAP_BEHIND_ACT" : "ACTIVE"} tone={sla.tone}
                label={sla.dueAt ? `${sla.label.toUpperCase()} ${fmt.dateTime(sla.dueAt)}` : sla.label.toUpperCase()} title={sla.title} />
                : <span className="muted" title={sla.title}>{sla.label}</span>}
            </span>
          </div>
        </Panel>
      </div>
    </Card>
  );
}

/* ------------------------------------------------------------------ lifecycle */

function LifecycleCard({ reference, counterpartyRef, wf, steps, nextStep, nextAction, framed, modulesFocused }: {
  reference: string; counterpartyRef?: string | null; wf: AsyncResult<WorkflowView | null>; steps: { k: string; done: boolean }[];
  nextStep?: string; nextAction?: { label: string; anchor: string };
  /** Inside the case frame: the frame's stage bar and Next action replace the pill strip and its "Next" button. */
  framed?: boolean;
  /** `?focus=section:modules` — the folded module list opens. */
  modulesFocused?: boolean;
}) {
  const inst = wf.data?.instance;
  // LIFECYCLE-PLAN §6.2: the engine's stages are shown only while the tracker follows the deal's evidence.
  const tracker = wf.loading ? null : trackerFromWorkflowView(wf.data, wf.error ? String(wf.error) : null, reference);
  const follows = trackerFollows(tracker);
  const trackerStages = follows ? trackerStageLabels(tracker) : [];
  const closedStatus = trackerClosedStatus(tracker);
  // Only the modules this user can open (NavLink renders nothing for the rest), and no group heading
  // left standing over an empty row — a role-scoped user otherwise saw bare LIMITS / REPORT labels.
  const app = useApp();
  const groups = useMemo(() => dealScreens()
    .map((g) => ({ ...g, items: g.items.filter((m) => canOpen(m.key, app)) }))
    .filter((g) => g.items.length > 0), [app.aiEnabled, app.workspace]);
  const moduleCount = groups.reduce((n, g) => n + g.items.length, 0);
  // The case's stage status is the stepper / stage summary strip and its navigation the stage tabs and All screens: the engine's
  // per-stage verdicts and the module list stay on the case file, folded (each still one click away).
  return (
    <Card title="Lifecycle">
      {wf.error && <DegradedNotice source="Workflow engine" error={wf.error}>the engine view link opens without a stage</DegradedNotice>}
      {/* LIFECYCLE-PLAN §6.2: the engine's stages are re-shown only when workflow-service says its tracker
          FOLLOWS the deal's domain evidence (tracking.followsEvidence). Each stage is labelled by how the server
          closed it (EVIDENCED · attributed to X / NOT RECORDED / MANUAL / GATE …); DECLINED is bad, never a tick.
          The instance-level SLA roll-up stays hidden (it is sticky history); the pill steps below are computed
          from the deal's own records. */}
      <div className="ws-workflow-strip" data-tracker={follows ? "follows" : "hidden"}>
        <NavLink to="workflowtracker" deal={reference} kind="chip"
          opts={inst?.currentStageKey ? { focus: `stage:${inst.currentStageKey}` } : undefined}>Workflow Tracker (engine view)</NavLink>
        {follows
          ? <span className="wsw-note" data-instance-status={closedStatus ?? undefined}>The tracker follows this deal's evidence: each stage below is closed by the domain act that evidences it.{closedStatus ? ` The lifecycle is ${closedStatus}: no stage is current.` : ""}</span>
          : <span className="wsw-note">{tracker && tracker.state === "OK"
            ? `The tracker does not follow this deal's evidence${tracker.gapStageKey ? ` (gap at ${tracker.gapStageKey})` : ""}${tracker.gapReason ? ` — ${tracker.gapReason}` : ""}, so its stages are not shown on the case file.`
            : `The tracker's stages are not shown on the case file${tracker ? `: ${tracker.reason}` : ""}.`}</span>}
      </div>
      {!framed && (
        <div className="pill-steps">
          {steps.map((s) => (
            <span key={s.k} className={`step ${s.done ? "done" : ""}${nextStep === s.k ? " active" : ""}`}>{s.done ? "✓ " : ""}{s.k}</span>
          ))}
          {nextAction && (
            <Button size="sm" kind="ghost" onClick={() => scrollToSection(nextAction.anchor)} title="Jump to the section that clears this step">
              Next: {nextAction.label} ↓
            </Button>
          )}
        </div>
      )}
      {follows && trackerStages.length > 0 && (
        <Fold label="Show workflow-engine stages" count={trackerStages.length}>
          <div className="ws-tracker-stages row gap-6" data-tracker-stages={trackerStages.length}>
            {trackerStages.map((st) => (
              <span key={st.stageKey} className="row gap-6" data-stage={st.stageKey} data-stage-status={st.status}>
                <span className="small">{humanizeKey(st.stageKey)}</span>
                <StatusChip status={st.status} tone={st.tone} label={st.label} title={st.title} />
              </span>
            ))}
          </div>
        </Fold>
      )}
      <Fold label="Show modules for this deal" count={moduleCount} forceOpen={!!modulesFocused}>
        <div>
          {groups.map((g) => (
            <div key={g.group} className="ws-links">
              <span className="ws-links-label">{g.group}</span>
              {g.items.map((m) => {
                // §13.3: a counterparty-scoped module (Limits, Collateral Journey) opens on THIS deal's
                // counterparty, never on whichever counterparty was chosen last.
                const r = dealModuleRoute(m, { reference, counterpartyRef });
                return <NavLink key={m.key} to={r.to} deal={r.deal} opts={r.opts} kind="chip">{m.label}</NavLink>;
              })}
            </div>
          ))}
        </div>
      </Fold>
    </Card>
  );
}

/* ------------------------------------------------------------------ facilities */

/**
 * The deal's proposed total exactly as the origination envelope states it (DealEnvelope
 * totalProposedAmount + totalProposedBasis): in the DEAL currency, converted at limit-service FX when
 * the facilities are in more than one currency, and NOT STATED (with the server's reason) when a rate
 * is unknown. The native per-currency totals are always shown, so a reader never sees a raw
 * cross-currency sum. An envelope that states no basis (an older origination-service) renders the
 * per-currency totals only and says the basis is not stated.
 */
function ProposedTotalLine({ env }: { env: AsyncResult<any | null> }) {
  if (env.loading && !env.data) return null;
  if (env.error) return <div className="small muted mt-8">Proposed total unavailable — {env.error}</div>;
  const e = env.data;
  if (!e) return null;
  const by: [string, number][] = Object.entries((e.proposedByCurrency ?? {}) as Record<string, number>);
  const perCcy = by.length > 1
    ? <span className="muted"> · per currency: {by.map(([c, a]) => fmt.money(a, c)).join(" · ")}</span>
    : null;
  const rates = Object.entries((e.totalProposedFxRates ?? {}) as Record<string, number>);
  const basis: string | undefined = e.totalProposedBasis;
  if (basis === "SINGLE_CURRENCY") {
    return <div className="small mt-8" data-total-basis={basis}>Proposed total <b className="num">{fmt.money(e.totalProposedAmount, e.currency)}</b></div>;
  }
  if (basis === "FX_CONVERTED") {
    return (
      <div className="small mt-8" data-total-basis={basis}>
        Proposed total <b className="num">{fmt.money(e.totalProposedAmount, e.currency)}</b>
        <span className="muted"> · converted into {e.currency} at limit-service FX
          {rates.length > 0 && <> ({rates.map(([c, r]) => `${c}→${e.currency} ${r}`).join(", ")})</>}</span>
        {perCcy}
      </div>
    );
  }
  if (basis === "FX_UNAVAILABLE") {
    return (
      <div className="small mt-8" data-total-basis={basis}>
        Proposed total <b>not stated</b><span className="muted"> — {e.totalProposedReason ?? "a conversion rate is unknown"}</span>
        {perCcy}
      </div>
    );
  }
  return <div className="small muted mt-8" data-total-basis="not-stated">Proposed total basis not stated by the API{perCcy}</div>;
}

function FacilitiesCard({ reference, deal, q, editable, onChange }: {
  reference: string; deal: any; q: AsyncResult<any[]>; editable: boolean; onChange: () => void;
}) {
  const [adding, setAdding] = useState(false);
  // Re-read whenever the facility list reloads, so the total follows an add / edit / removal.
  const env = useMaybe<any>(() => origination.envelope(reference), [reference, q.data]);
  return (
    <Card title="Facilities proposed · sublimits · interchangeability"
      sub="Each facility may carry sublimits with optional interchangeability groups; sublimits in one group share a combined cap. The cap is enforced server-side."
      right={editable ? <Button kind="ghost" onClick={() => setAdding(true)}>+ New facility</Button> : <StatusChip status="LOCKED" tone="neutral" label="STRUCTURE LOCKED · AMEND VIA DEAL STRUCTURING" />}>
      <AsyncState q={q} what="facilities" isEmpty={(r) => r.length === 0}
        empty={{ title: "No facilities recorded", sub: editable ? "Add the facilities this deal proposes." : undefined }}>
        {(rows) => <div className="stack">{rows.map((f) => <FacilityPanel key={f.id} f={f} editable={editable} onChange={onChange} />)}</div>}
      </AsyncState>
      <ProposedTotalLine env={env} />
      {!editable && <div className="small muted mt-8">Past sanction the structure changes only through a DoA-routed amendment on <NavLink to="structuring" deal={reference}>Deal Structuring</NavLink>.</div>}
      {adding && <FacilityModal reference={reference} currency={deal.currency} onClose={() => setAdding(false)} onDone={() => { setAdding(false); onChange(); }} />}
    </Card>
  );
}

function FacilityPanel({ f, editable, onChange }: { f: any; editable: boolean; onChange: () => void }) {
  const { actor } = useApp();
  const act = useAction();
  const [editing, setEditing] = useState(false);
  const [sublimit, setSublimit] = useState<any | "new" | null>(null);
  const sublimits: any[] = f.sublimits || [];
  const subCols: Col<any>[] = [
    { key: "code", header: "Code", render: (s) => <b>{s.code}</b> },
    { key: "productType", header: "Product", render: (s) => <span className="mono">{s.productType}</span> },
    { key: "amount", header: "Amount", align: "right", nowrap: true, render: (s) => fmt.money(s.amount, s.currency ?? f.currency), value: (s) => s.amount },
    { key: "tenorMonths", header: "Tenor", render: (s) => (s.tenorMonths ? `${s.tenorMonths}m` : "—") },
    { key: "group", header: "Interchangeable group", render: (s) => (s.fungible ? <Badge kind="info">{s.interchangeableGroup}</Badge> : <Badge kind="neutral">fixed (hard cap)</Badge>) },
    { key: "purpose", header: "Purpose", render: (s) => s.purpose || "—" },
    { key: "act", header: "", sortable: false, filterable: false, csv: false, render: (s) => editable ? (
      <span className="row gap-6">
        <Button size="sm" kind="subtle" onClick={() => setSublimit(s)}>Edit</Button>
        <Button size="sm" kind="danger" busy={act.busy} onClick={() => act.run(() => origination.removeSublimit(s.id, actor), {
          confirm: { title: `Remove sublimit ${s.code}?`, body: `${s.productType} · ${fmt.money(s.amount, s.currency ?? f.currency)}`, tone: "danger", confirmLabel: "Remove" },
          success: "Sublimit removed", reload: onChange,
        })}>Remove</Button>
      </span>) : null },
  ];
  return (
    <Panel title={<span>#{f.ordinal}{f.primary ? " ★" : ""} · {f.facilityType} <span className="ref small muted">{f.reference}</span></span>}
      right={
        <span className="row gap-6">
          <span className="num nowrap">{fmt.money(f.amount, f.currency)}</span>
          <Badge kind="neutral">{f.tenorMonths}m</Badge>
          {f.indicativeRate != null && <Badge kind="neutral">{fmt.pct(f.indicativeRate, 2)}</Badge>}
          {editable && <Button size="sm" kind="subtle" onClick={() => setSublimit("new")}>+ Sublimit</Button>}
          {editable && !f.primary && <Button size="sm" kind="subtle" onClick={() => setEditing(true)}>Edit</Button>}
          {editable && !f.primary && (
            <Button size="sm" kind="danger" busy={act.busy} onClick={() => act.run(() => origination.removeFacility(f.id, actor), {
              confirm: { title: `Remove facility #${f.ordinal}?`, body: `${f.facilityType} (${f.reference}) and its sublimits leave the proposal.`, tone: "danger", confirmLabel: "Remove" },
              success: "Facility removed", reload: onChange,
            })}>Remove</Button>
          )}
        </span>}>
      {f.purpose && <div className="small muted">{f.purpose}</div>}
      {sublimits.length > 0 && (
        <>
          <div className="small muted mt-8">Sublimits · allocated {fmt.money(f.sublimitTotal, f.currency)} · headroom {fmt.money(f.sublimitHeadroom, f.currency)}</div>
          <DataTable id={`ws-sublimits-${f.id}`} minimal columns={subCols} rows={sublimits} rowKey={(s) => String(s.id)} />
        </>
      )}
      {(f.interchangeabilityGroups || []).length > 0 && (
        <div className="mt-8">
          <div className="small muted">Fungibility pools — utilisation may move freely within each:</div>
          {f.interchangeabilityGroups.map((g: any) => (
            <div key={g.groupKey} className="row mt-4 small">
              <Badge kind="info">{g.groupKey}</Badge>
              <span>combined cap <b>{fmt.money(g.combinedCap, g.currency ?? f.currency)}</b> · members: {(g.memberCodes || []).join(", ")}</span>
            </div>
          ))}
        </div>
      )}
      {act.refusal && <RefusalNotice message={act.refusal} />}
      {editing && <FacilityModal existing={f} currency={f.currency} onClose={() => setEditing(false)} onDone={() => { setEditing(false); onChange(); }} />}
      {sublimit && <SublimitModal facility={f} existing={sublimit === "new" ? undefined : sublimit} onClose={() => setSublimit(null)}
        onDone={() => { setSublimit(null); onChange(); }} />}
    </Panel>
  );
}

/** The facility form's own labels (FIELD_POLICY FACILITY), for the policy's "still required" list. */
const FACILITY_LABELS: Record<string, string> = {
  facilityType: "Facility type", amount: "Amount", currency: "Currency", tenorMonths: "Tenor (months)", purpose: "Purpose",
};

/** The collateral form's own labels (FIELD_POLICY COLLATERAL), for the policy's "still required" list. */
const COLLATERAL_LABELS: Record<string, string> = {
  collateralType: "Type", description: "Description", marketValue: "Market value", currency: "Currency",
  haircut: "Haircut (0–1)", perfectionStatus: "Perfection", facilityId: "Facility", owner: "Owner", location: "Location",
};

function FacilityModal({ reference, existing, currency, onClose, onDone }: {
  reference?: string; existing?: any; currency?: string; onClose: () => void; onDone: () => void;
}) {
  const { actor } = useApp();
  const act = useAction();
  const [v, setV] = useState<any>(() => existing ? {
    facilityType: existing.facilityType, amount: String(existing.amount ?? ""), tenorMonths: String(existing.tenorMonths ?? ""),
    purpose: existing.purpose || "", currency: existing.currency ?? currency ?? "",
  } : { facilityType: "", amount: "", tenorMonths: "", purpose: "", currency: currency ?? "" });
  // FIELD_POLICY form FACILITY (Master Data → Field rules): labels, help, show / hide and required per field.
  const pol = useFormPolicy("FACILITY", v);
  const policyGaps = policyMissing(pol, v, FACILITY_LABELS);
  const valid = !!v.facilityType && Number(v.amount) > 0 && Number(v.tenorMonths) > 0 && !!v.currency && policyGaps.length === 0;
  const save = () => act.run(() => {
    const body = { facilityType: v.facilityType, amount: Number(v.amount), tenorMonths: Number(v.tenorMonths), purpose: v.purpose || undefined, currency: v.currency };
    return existing ? origination.updateFacility(existing.id, body, actor) : origination.addFacility(reference!, body, actor);
  }, { success: existing ? "Facility updated" : "Facility added", onDone });
  return (
    <Modal title={existing ? `Edit facility #${existing.ordinal}` : "New facility"} onClose={onClose}
      sub={existing ? "The amount cannot fall below what its sublimits allocate (server-enforced)." : undefined}
      footer={<><Button kind="ghost" onClick={onClose}>Cancel</Button><GateButton allowed={valid} reason={valid ? null : policyGaps.length ? `Required: ${policyGaps.join(", ")}` : "Type, amount, currency and tenor are required"} busy={act.busy} onClick={save}>{existing ? "Save facility" : "Add facility"}</GateButton></>}>
      <div className="form-grid">
        <PolicyField policy={pol} name="facilityType" label="Facility type" required><CodeSelect domain="FACILITY_TYPE" value={v.facilityType} onChange={(x) => setV({ ...v, facilityType: x })} placeholder="Select" autoSingle={false} jurisdiction={useDealJurisdiction(reference)} /></PolicyField>
        <PolicyField policy={pol} name="amount" label="Amount" required><input type="number" min={0} value={v.amount} onChange={(e) => setV({ ...v, amount: e.target.value })} /></PolicyField>
        <PolicyField policy={pol} name="currency" label="Currency" required><CodeSelect domain="CURRENCY" value={v.currency} onChange={(x) => setV({ ...v, currency: x })} applyMasterDefault={false} autoSingle={false} disabled={!!existing} /></PolicyField>
        <PolicyField policy={pol} name="tenorMonths" label="Tenor (months)" required><input type="number" min={1} value={v.tenorMonths} onChange={(e) => setV({ ...v, tenorMonths: e.target.value })} /></PolicyField>
        <PolicyField policy={pol} name="purpose" label="Purpose"><CodeSelect domain="PURPOSE" value={v.purpose} onChange={(x) => setV({ ...v, purpose: x })} placeholder="—" autoSingle={false} applyMasterDefault={false} /></PolicyField>
      </div>
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Modal>
  );
}

function SublimitModal({ facility, existing, onClose, onDone }: { facility: any; existing?: any; onClose: () => void; onDone: () => void }) {
  const { actor } = useApp();
  const act = useAction();
  const [s, setS] = useState<any>(() => existing ? {
    code: existing.code, productType: existing.productType, amount: String(existing.amount ?? ""), tenorMonths: String(existing.tenorMonths ?? ""),
    purpose: existing.purpose || "", interchangeableGroup: existing.interchangeableGroup || "",
  } : { code: "", productType: "", amount: "", tenorMonths: String(facility.tenorMonths ?? ""), purpose: "", interchangeableGroup: "" });
  const valid = !!s.code && !!s.productType && Number(s.amount) > 0;
  const save = () => act.run(() => {
    const body = {
      code: s.code, productType: s.productType, amount: Number(s.amount), currency: facility.currency,
      tenorMonths: str(s.tenorMonths) ? Number(s.tenorMonths) : undefined, purpose: s.purpose || undefined,
      interchangeableGroup: str(s.interchangeableGroup) || undefined,
    };
    return existing ? origination.updateSublimit(existing.id, body, actor) : origination.addSublimit(facility.id, body, actor);
  }, { success: existing ? "Sublimit updated" : "Sublimit added", onDone });
  return (
    <Modal title={existing ? `Edit sublimit ${existing.code}` : `New sublimit on facility #${facility.ordinal}`} onClose={onClose}
      sub={`Currency ${facility.currency}. The facility cap is enforced server-side; an interchangeable group counts once at its shared cap.`}
      footer={<><Button kind="ghost" onClick={onClose}>Cancel</Button><GateButton allowed={valid} reason={valid ? null : "Code, product and amount are required"} busy={act.busy} onClick={save}>{existing ? "Save sublimit" : "Add sublimit"}</GateButton></>}>
      <div className="form-grid">
        <Field label="Code" required>
          <Select value={s.code} placeholder="Select" autoSingle={false}
            onChange={(c) => setS({ ...s, code: c, productType: SUBLIMIT_PRODUCTS[c] || s.productType })}
            options={Object.keys(SUBLIMIT_PRODUCTS).map((c) => ({ code: c, label: c }))} />
        </Field>
        <Field label="Product" required><CodeSelect domain="PRODUCT" value={s.productType} onChange={(x) => setS({ ...s, productType: x })} placeholder="Select" autoSingle={false} /></Field>
        <Field label={`Amount (${facility.currency})`} required><input type="number" min={0} value={s.amount} onChange={(e) => setS({ ...s, amount: e.target.value })} /></Field>
        <Field label="Tenor (months)"><input type="number" min={1} value={s.tenorMonths} onChange={(e) => setS({ ...s, tenorMonths: e.target.value })} /></Field>
        <Field label="Interchangeable group" hint="Blank = hard cap"><input value={s.interchangeableGroup} onChange={(e) => setS({ ...s, interchangeableGroup: e.target.value })} /></Field>
        <Field label="Purpose"><input value={s.purpose} onChange={(e) => setS({ ...s, purpose: e.target.value })} /></Field>
      </div>
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Modal>
  );
}

/* ------------------------------------------------------------------ collateral */

function CollateralCard({ reference, deal, q, facilities, revals, editable, onChange }: {
  reference: string; deal: any; q: AsyncResult<any[]>; facilities: any[]; revals: Revaluation[]; editable: boolean; onChange: () => void;
}) {
  const { actor } = useApp();
  const act = useAction();
  const posture = useAsync(() => collateralRegistry.chargePosture(reference), [reference]);
  const mode = useConnectorMode(collateralRegistry.mode);
  const [modal, setModal] = useState<any | "new" | null>(null);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const idx = postureIndex(posture.data);
  const pendingFor = new Set(revals.filter((r) => r.confirmStatus === "PENDING").map((r) => r.collateralId));
  const refresh = () => { onChange(); posture.reload(); };
  const ccyOf = (c: any) => c.currency ?? deal.currency;
  const selected = (q.data ?? []).find((c) => c.id === selectedId);

  const columns: Col<any>[] = [
    { key: "id", header: "#", render: (c) => <span className="ref">#{c.id}</span>, value: (c) => c.id },
    { key: "collateralType", header: "Type", render: (c) => <span className="mono">{c.collateralType}</span> },
    { key: "description", header: "Description", render: (c) => c.description || "—" },
    { key: "marketValue", header: "Market value", align: "right", nowrap: true, value: (c) => c.marketValue, render: (c) => (
      <span className="row gap-6">
        <span className="num">{fmt.money(c.marketValue, ccyOf(c))}</span>
        {pendingFor.has(c.id) && <Unchanged label="UNCHANGED" />}
      </span>) },
    { key: "haircut", header: "Haircut", align: "right", render: (c) => fmt.pct(c.haircut, 0), value: (c) => c.haircut },
    { key: "perfectionStatus", header: "Perfection", render: (c) => <StatusChip status={c.perfectionStatus} /> },
    { key: "facilityId", header: "Facility", render: (c) => (c.facilityId ? <span className="ref">F#{c.facilityId}</span> : <span className="muted">pooled</span>) },
    { key: "registry", header: "Registry ID", sortable: false, render: (c) => <RegistryIdCell hp={idx.get(c.id)} registryAssetId={c.registryAssetId} collateralId={c.id} onChange={refresh} /> },
    { key: "search", header: "Registry search", sortable: false, render: (c) => <RegistrySearchCell hp={idx.get(c.id)} /> },
    { key: "prior", header: "Prior charge", sortable: false, render: (c) => <PriorChargeCell hp={idx.get(c.id)} /> },
    { key: "act", header: "", sortable: false, filterable: false, csv: false, render: (c) => (
      <span className="row gap-6">
        <Button size="sm" kind={selectedId === c.id ? "" : "subtle"} onClick={() => setSelectedId(selectedId === c.id ? null : c.id)}>Registry</Button>
        {c.perfectionStatus !== "PERFECTED" && (
          <Button size="sm" kind="subtle" busy={act.busy} onClick={() => act.run(() => origination.perfectCollateral(c.id, actor), {
            confirm: { title: `Mark the charge on #${c.id} perfected?`, body: "Records the charge as perfected on the collateral of record.", confirmLabel: "Mark perfected" },
            success: "Charge perfected", reload: refresh,
          })}>Perfect</Button>
        )}
        {editable && <Button size="sm" kind="subtle" onClick={() => setModal(c)}>Edit</Button>}
        {editable && (
          <Button size="sm" kind="danger" busy={act.busy} onClick={() => act.run(() => origination.removeCollateral(c.id, actor), {
            confirm: { title: `Delete collateral #${c.id}?`, body: `${c.collateralType} · ${c.description || "—"}`, tone: "danger", confirmLabel: "Delete" },
            success: "Collateral deleted", reload: () => { setSelectedId(null); refresh(); },
          })}>Delete</Button>
        )}
      </span>) },
  ];

  return (
    <Card title="Collateral and security"
      sub="Collateral items with market value, supervisory haircut and perfection. The market value moves only through the revaluation apply-gate."
      right={editable ? <Button kind="ghost" onClick={() => setModal("new")}>+ New collateral</Button> : undefined}>
      <ChargePostureStrip q={posture} mode={mode} onSearched={refresh} />
      <div className="mt-12">
        <DataTable id="ws-collaterals" columns={columns} rows={q.data ?? []} rowKey={(c) => String(c.id)}
          loading={q.loading} error={q.error} rowClassName={(c) => (c.id === selectedId ? "is-selected" : undefined)}
          empty={<span className="muted">No collateral recorded.</span>} />
      </div>
      {act.refusal && <RefusalNotice message={act.refusal} />}
      {selected && (
        <Panel title={`Charge registry · holding #${selected.id}`}
          right={<NavLink to="collateraljourney" opts={{ focus: `holding:${selected.id}`, cp: deal.counterpartyRef }} kind="chip">Collateral Journey</NavLink>}>
          <HoldingRegistry collateralId={selected.id} registryAssetId={selected.registryAssetId} currency={ccyOf(selected)}
            marketValue={selected.marketValue} haircut={selected.haircut} onChange={refresh} />
        </Panel>
      )}
      {modal && <CollateralModal reference={reference} deal={deal} facilities={facilities} existing={modal === "new" ? undefined : modal}
        onClose={() => setModal(null)} onDone={() => { setModal(null); refresh(); }} />}
    </Card>
  );
}

function CollateralModal({ reference, deal, facilities, existing, onClose, onDone }: {
  reference: string; deal: any; facilities: any[]; existing?: any; onClose: () => void; onDone: () => void;
}) {
  const { actor } = useApp();
  const act = useAction();
  const [v, setV] = useState<any>(() => existing ? {
    collateralType: existing.collateralType, description: existing.description || "", haircut: String(existing.haircut ?? ""),
    owner: existing.owner || "", location: existing.location || "", perfectionStatus: existing.perfectionStatus || "",
    facilityId: existing.facilityId ? String(existing.facilityId) : "",
  } : { collateralType: "", description: "", marketValue: "", currency: deal.currency ?? "", haircut: "", perfectionStatus: "", facilityId: "", owner: "", location: "" });
  const h = Number(v.haircut);
  // FIELD_POLICY form COLLATERAL (Master Data → Field rules): labels, help, show / hide and required per field.
  const pol = useFormPolicy("COLLATERAL", v);
  const policyGaps = policyMissing(pol, v, COLLATERAL_LABELS).filter((l) => !existing || !/market value|currency/i.test(l));
  const valid = !!v.collateralType && str(v.haircut) !== "" && h >= 0 && h <= 1 && (existing || (Number(v.marketValue) > 0 && !!v.currency))
    && policyGaps.length === 0;
  const save = () => act.run(() => {
    const common = {
      collateralType: v.collateralType, description: v.description, haircut: h, owner: v.owner || undefined,
      location: v.location || undefined, perfectionStatus: v.perfectionStatus || undefined,
      facilityId: v.facilityId ? Number(v.facilityId) : null,
    };
    return existing ? origination.updateCollateral(existing.id, common, actor)
      : origination.addCollateral(reference, { ...common, marketValue: Number(v.marketValue), currency: v.currency }, actor);
  }, { success: existing ? "Collateral updated" : "Collateral added", onDone });
  return (
    <Modal title={existing ? `Edit collateral #${existing.id}` : "New collateral"} onClose={onClose}
      sub={existing ? "Descriptive fields only — the market value moves through the revaluation apply-gate." : "The opening market value is the captured valuation; later movements route through the revaluation apply-gate."}
      footer={<><Button kind="ghost" onClick={onClose}>Cancel</Button><GateButton allowed={!!valid} reason={valid ? null : policyGaps.length ? `Required: ${policyGaps.join(", ")}` : "Type, haircut (0–1)" + (existing ? "" : ", market value and currency") + " are required"} busy={act.busy} onClick={save}>{existing ? "Save collateral" : "Add collateral"}</GateButton></>}>
      <div className="form-grid">
        <PolicyField policy={pol} name="collateralType" label="Type" required><CodeSelect domain="COLLATERAL_TYPE" value={v.collateralType} onChange={(x) => setV({ ...v, collateralType: x })} placeholder="Select" autoSingle={false} /></PolicyField>
        <PolicyField policy={pol} name="description" label="Description"><input value={v.description} onChange={(e) => setV({ ...v, description: e.target.value })} /></PolicyField>
        {!existing && <PolicyField policy={pol} name="marketValue" label="Market value" required><input type="number" min={0} value={v.marketValue} onChange={(e) => setV({ ...v, marketValue: e.target.value })} /></PolicyField>}
        {!existing && <PolicyField policy={pol} name="currency" label="Currency" required><CodeSelect domain="CURRENCY" value={v.currency} onChange={(x) => setV({ ...v, currency: x })} applyMasterDefault={false} autoSingle={false} /></PolicyField>}
        <PolicyField policy={pol} name="haircut" label="Haircut (0–1)" required><input type="number" min={0} max={1} step="0.01" value={v.haircut} onChange={(e) => setV({ ...v, haircut: e.target.value })} /></PolicyField>
        <PolicyField policy={pol} name="perfectionStatus" label="Perfection"><Select value={v.perfectionStatus} onChange={(x) => setV({ ...v, perfectionStatus: x })} placeholder="—" autoSingle={false} options={PERFECTION_STATUSES} /></PolicyField>
        <PolicyField policy={pol} name="facilityId" label="Facility"><Select value={v.facilityId} onChange={(x) => setV({ ...v, facilityId: x })} placeholder="(pooled to deal)" autoSingle={false}
          options={facilities.map((f) => ({ code: String(f.id), label: `#${f.ordinal} ${f.facilityType}` }))} /></PolicyField>
        <PolicyField policy={pol} name="owner" label="Owner"><input value={v.owner} onChange={(e) => setV({ ...v, owner: e.target.value })} /></PolicyField>
        <PolicyField policy={pol} name="location" label="Location"><input value={v.location} onChange={(e) => setV({ ...v, location: e.target.value })} /></PolicyField>
      </div>
      {existing && <div className="row small"><span>Market value {fmt.money(existing.marketValue, existing.currency ?? deal.currency)}</span><Unchanged label="UNCHANGED" /></div>}
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Modal>
  );
}

/* ------------------------------------------------------------------ collateral intelligence */

function CollateralIntelBlock({ reference, deal, cols, revals, onChange }: {
  reference: string; deal: any; cols: any[]; revals: AsyncResult<Revaluation[]>; onChange: () => void;
}) {
  const { actor } = useApp();
  const act = useAction();
  const aiOn = useAiCapability("collateral-intel");
  const extractions = useAsync<any[]>(() => origination.colExtractions(reference), [reference]);
  const [docKind, setDocKind] = useState("");
  const [docText, setDocText] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [fileStatus, setFileStatus] = useState<Record<string, MultiFileStatus>>({});
  const [revalId, setRevalId] = useState("");
  const [mdId, setMdId] = useState("");
  const colById = new Map<number, any>(cols.map((c) => [Number(c.id), c]));
  const ccy = (id: number) => colById.get(id)?.currency ?? deal.currency;
  const mdHolding = mdId ? colById.get(Number(mdId)) : undefined;
  const capOff = !aiOn ? "AI capability collateral-intel is switched off — see AI Governance" : null;
  const revalPending = (revals.data ?? []).some((r) => r.confirmStatus === "PENDING");

  const extractCols: Col<any>[] = [
    { key: "collateralType", header: "Type · kind", render: (e) => (
      <span className="stack gap-6">
        <span>{e.collateralType} <span className="small muted">{e.documentKind}</span></span>
        {/* extractedBy is written per row by CollateralIntelligenceService from its own llmDrafted
            observation, so this chip cannot disagree with the audit stamp. */}
        {e.extractedBy === "ai:collateral-extraction"
          // ui-contract: allow ai-badge — the row's persisted extractedBy says a model extracted it
          ? <AiBadge label="AI-EXTRACTED" />
          : <ProvenanceBadge modelDrafted={provenanceFromActor(e.extractedBy)} engineLabel="PARSED · DETERMINISTIC" />}
      </span>) },
    { key: "fields", header: "Fields", align: "right", value: (e) => Object.keys(e.fields || {}).length,
      // An absent confidence is "—", never a 0 % that reads as a measured result; a synthetic
      // placeholder (no source text) says so.
      render: (e) => (
        <span>{Object.keys(e.fields || {}).length}{" "}
          <span className="small muted">conf {e.overallConfidence == null ? "—" : fmt.pct(e.overallConfidence, 0)}</span>
          {(e.model === "doc-intel-synthetic" || e.sourceStatus === "NO_SOURCE_TEXT") && (
            <> <SimChip label="SYNTHETIC" title="SYNTHETIC: not read from any document" /></>
          )}
        </span>) },
    { key: "missing", header: "Missing", render: (e) => ((e.missingMandatory || []).length === 0
      ? <StatusChip status="COMPLETED" label="COMPLETE" />
      : <StatusChip status="WARN" label={`${(e.missingMandatory || []).length} MISSING`} />) },
    { key: "status", header: "Status", render: (e) => <StatusChip status={e.status} /> },
    { key: "act", header: "", sortable: false, filterable: false, csv: false, render: (e) => e.status === "SUGGESTED" ? (
      <span className="row gap-6">
        <Button size="sm" busy={act.busy} onClick={() => act.run((v) => origination.colConfirm(e.id, { note: str(v?.note) || undefined }, actor), {
          confirm: { title: `Confirm extraction #${e.id}`, body: "Creates a collateral item of record from the extracted fields.", confirmLabel: "Confirm",
            fields: [{ name: "note", label: "Note", kind: "textarea" }] },
          success: "Collateral created from the extraction", reload: () => { extractions.reload(); onChange(); },
        })}>Confirm</Button>
        <Button size="sm" kind="ghost" busy={act.busy} onClick={() => act.run((v) => origination.colReject(e.id, { note: str(v?.reason) }, actor), {
          confirm: { title: `Reject extraction #${e.id}`, tone: "danger", confirmLabel: "Reject", fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }] },
          success: "Extraction rejected", reload: extractions.reload,
        })}>Reject</Button>
      </span>) : null },
  ];

  const upload = () => act.run(async () => {
    const file = files[0];
    setFileStatus({ [file.name]: "pending" });
    try {
      const r = await origination.colUploadAndExtract(reference, file, docKind, actor);
      setFileStatus({ [file.name]: "done" });
      return r;
    } catch (e) { setFileStatus({ [file.name]: "error" }); throw e; }
  }, { success: "Document stored and extracted — review the extracted candidate", reload: () => { extractions.reload(); setFiles([]); } });

  return (
    <Card title="Collateral intelligence"
      sub="Type-aware extraction from a collateral document, LTV-driven revaluation alerts and the charge-Excel export. Live collateral values move only on a human apply."
      right={<GovFlow modelDrafted={provenanceFromActor([...(extractions.data ?? [])].sort((x, y) => y.id - x.id)[0]?.extractedBy)}
        ai="EXTRACTOR READS / FLAGS" aiLabel="MODEL EXTRACTS / FLAGS" engineLabel="PARSER READS / FLAGS" human="HUMAN CONFIRMS"
        note="capital projection untouched" />}>
      {capOff && <Notice kind="info">{capOff}. <NavLink to="governance" opts={{ focus: "capability:collateral-intel" }}>AI Governance</NavLink></Notice>}
      <div>
        <div className="small muted">Extracted candidates</div>
        <DataTable id="ws-col-extractions" minimal columns={extractCols} rows={extractions.data ?? []} rowKey={(e) => String(e.id)}
          loading={extractions.loading} error={extractions.error} initialSort={{ key: "id", dir: "desc" }}
          empty={<span className="muted">No extraction yet.</span>} />
      </div>
      {/* The extractor's inputs, the revaluation capture and the market-data binding are tools: folded, each one click
          away; the revaluations fold opens by itself while a captured revaluation awaits a second human's apply. */}
      <Fold label="Show extract from a collateral document">
        <div>
          <Field label="Document kind" required>
            <Select value={docKind} onChange={setDocKind} placeholder="Select" autoSingle={false} options={COLLATERAL_DOC_KINDS} />
          </Field>
          <Field label="Upload a collateral document" hint="Stored in the DMS; its real text (PDF / OCR / UTF-8) is fed to the extractor. It also appears in the deal's documents.">
            <MultiFileInput multiple={false} files={files} status={fileStatus} onChange={(f) => { setFiles(f); setFileStatus({}); }}
              ariaLabel="Choose a collateral document" disabled={act.busy} />
          </Field>
          <GateButton allowed={!capOff && !!docKind && files.length > 0} reason={capOff ?? (!docKind ? "Pick the document kind" : null)}
            busy={act.busy} onClick={upload}>Upload &amp; extract</GateButton>
          <div className="small muted mt-8">— or paste the document text —</div>
          <Field label="Document text">
            <textarea rows={5} value={docText} onChange={(e) => setDocText(e.target.value)} placeholder="Paste the valuation report, title deed, policy… text" />
          </Field>
          <GateButton allowed={!capOff && !!docKind && !!docText.trim()} reason={capOff ?? (!docKind ? "Pick the document kind" : null)} busy={act.busy}
            onClick={() => act.run(() => origination.colExtract(reference, { documentKind: docKind, text: docText }, actor), {
              success: "Collateral extracted — review the extracted candidate", reload: extractions.reload,
            })}>Extract from text</GateButton>
        </div>
      </Fold>

      <Fold label="Show revaluations" count={revals.data?.length ?? null} forceOpen={revalPending}>
        <div className="row"><HumanBadge label="SoD · APPLIER ≠ CAPTURER" /></div>
        <div className="form-grid">
          <Field label="Collateral">
            <Select value={revalId} onChange={setRevalId} placeholder="Select" autoSingle={false}
              options={cols.map((c) => ({ code: String(c.id), label: `#${c.id} · ${c.collateralType} · ${fmt.money(c.marketValue, c.currency ?? deal.currency)}` }))} />
          </Field>
        </div>
        <Button kind="ghost" busy={act.busy} disabled={!revalId} onClick={() => act.run((v) => origination.colRevalue(Number(revalId), {
          newMarketValue: Number(v?.newMarketValue), drawnExposure: Number(v?.drawnExposure), trigger: "VALUATION_UPDATE",
          note: str(v?.note) || undefined,
        }, actor), {
          confirm: {
            title: `Capture a revaluation of #${revalId}`,
            body: "Lands PENDING: the market value of record stays unchanged until a different named human applies it. The LTV threshold comes from the COLLATERAL_MASTER.",
            confirmLabel: "Capture",
            fields: [
              { name: "newMarketValue", label: `New market value (${ccy(Number(revalId)) ?? "holding currency"})`, kind: "number", required: true, min: 0 },
              { name: "drawnExposure", label: `Drawn exposure (${ccy(Number(revalId)) ?? "holding currency"})`, kind: "number", required: true, min: 0 },
              { name: "note", label: "Note", kind: "textarea" },
            ],
          },
          success: "Revaluation captured — it awaits a second human", reload: revals.reload,
        })}>Capture revaluation</Button>
        <RevaluationTable id="ws-revaluations" rows={revals.data ?? []} currencyOf={(r) => ccy(r.collateralId)}
          loading={revals.loading} error={revals.error} onChange={onChange} />
      </Fold>

      <Fold label="Show market data">
        <div className="form-grid">
          <Field label="Holding">
            <Select value={mdId} onChange={setMdId} placeholder="Select" autoSingle={false}
              options={cols.map((c) => ({ code: String(c.id), label: `#${c.id} · ${c.collateralType}${c.instrumentRef ? ` · ${c.instrumentRef}` : ""}` }))} />
          </Field>
        </div>
        {mdHolding
          ? <MarketDataControls collateralId={mdHolding.id} instrumentRef={mdHolding.instrumentRef} quantity={mdHolding.instrumentQuantity} onChange={onChange} />
          : <div className="small muted">Pick a holding to bind it to an instrument or pull its latest quote. A pulled quote lands as a PENDING MARKET_DATA revaluation under Show revaluations.</div>}
      </Fold>

      <Panel className="mt-12" title="Charge-Excel" right={<a className="btn ghost" href={origination.chargeExcelUrl(reference)} target="_blank" rel="noreferrer">Download CSV</a>}>
        <div className="small muted">Every collateral with registration, valuation and perfection — the pre-release file for the limit-release checklist.</div>
      </Panel>
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Card>
  );
}

/* ------------------------------------------------------------------ documents */

function DocumentsCard({ reference, q }: { reference: string; q: AsyncResult<any[]> }) {
  const { actor } = useApp();
  const act = useAction();
  // E1: each stored file's integrity report (malware scan, tamper indicators, UDIN, validity), from origination's DMS.
  const checks = useIntegrity("origination", reference, "Application");
  const [files, setFiles] = useState<File[]>([]);
  const [status, setStatus] = useState<Record<string, MultiFileStatus>>({});
  const [declared, setDeclared] = useState("");
  const upload = () => act.run(async () => {
    const batch = files;
    setStatus(Object.fromEntries(batch.map((f): [string, MultiFileStatus] => [f.name, "pending"])));
    const res = await Promise.allSettled(batch.map(async (f) => {
      try { const d = await origination.uploadDocumentFile(reference, f, declared || undefined, actor); setStatus((p) => ({ ...p, [f.name]: "done" })); return d; }
      catch (e) { setStatus((p) => ({ ...p, [f.name]: "error" })); throw e; }
    }));
    const failed = res.filter((r) => r.status === "rejected");
    if (failed.length === res.length) throw (failed[0] as PromiseRejectedResult).reason;
    return { ok: res.length - failed.length, total: res.length };
  }, { success: (r) => `Uploaded ${r.ok} of ${r.total}`, reload: () => { q.reload(); checks.reload(); setFiles([]); } });
  const cols: Col<any>[] = [
    { key: "fileName", header: "File" },
    { key: "classifiedType", header: "Classified", render: (d) => <span className="mono">{d.classifiedType}</span> },
    { key: "classificationConfidence", header: "Confidence", align: "right", render: (d) => fmt.pct(d.classificationConfidence, 0), value: (d) => d.classificationConfidence },
    { key: "needsReview", header: "Routing", render: (d) => (d.needsReview ? <StatusChip status="IN_REVIEW" label="REVIEW QUEUE" /> : <StatusChip status="CLEARED" label="AUTO-ROUTED" />) },
    { key: "integrity", header: "Integrity", sortable: false, csv: false,
      render: (d) => <IntegrityCell svc="origination" storedId={d.storedDocId} report={checks.data?.[Number(d.storedDocId)]}
        onChanged={() => { checks.reload(); q.reload(); }} /> },
    { key: "open", header: "", sortable: false, filterable: false, csv: false, render: (d) => <NavLink to="docintel" deal={reference} opts={{ focus: `doc:${d.id}` }}>Open</NavLink> },
  ];
  return (
    <Card title="Documents" sub="Classified from the file name and content; low confidence is routed to human review."
      right={<span className="row gap-6"><DeterministicBadge label="CLASSIFIED · RULES" /><SimChip label="SIMULATED CONFIDENCE" title="The classifier is a deterministic keyword matcher; its confidence is a simulated score" /></span>}>
      <div className="row">
        <MultiFileInput files={files} status={status} onChange={(f) => { setFiles(f); setStatus({}); }} disabled={act.busy}
          ariaLabel="Choose documents to upload" />
        <CodeSelect domain="DOC_KIND" value={declared} onChange={setDeclared} applyMasterDefault={false} autoSingle={false}
          placeholder="Classify from content" ariaLabel="Declared document type (optional)" />
        <Button busy={act.busy} disabled={files.length === 0} onClick={upload}>Upload</Button>
        <NavLink to="docintel" deal={reference} kind="chip">Document Intelligence</NavLink>
      </div>
      <div className="mt-8">
        <DataTable id="ws-documents" columns={cols} rows={q.data ?? []} rowKey={(d) => String(d.id)} loading={q.loading} error={q.error}
          initialPageSize={10} empty={<span className="muted">No documents on this deal yet.</span>} />
      </div>
      {act.refusal && <RefusalNotice message={act.refusal} />}
      {(q.data ?? []).some((d) => d.storedDocId != null) && (
        <div className="mt-8"><GapReportCard svc="origination" subjectRef={reference} subjectType="Application" /></div>
      )}
    </Card>
  );
}

/* ------------------------------------------------------------------ spreading */

function SpreadCell({ cell, onCommit }: { cell: any; onCommit: (cell: any, value: number) => Promise<void> }) {
  const [draft, setDraft] = useState(String(cell.value ?? ""));
  useEffect(() => { setDraft(String(cell.value ?? "")); }, [cell.value]);
  return (
    <input type="number" className="num" aria-label={`${cell.label} value`} value={draft}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={async () => {
        const v = Number(draft);
        if (draft.trim() === "" || !Number.isFinite(v) || v === cell.value) { setDraft(String(cell.value ?? "")); return; }
        await onCommit(cell, v);
        setDraft(String(cell.value ?? ""));
      }} />
  );
}

function SpreadingCard({ reference, deal, q, onChange }: { reference: string; deal: any; q: AsyncResult<any>; onChange: () => void }) {
  const { actor } = useApp();
  const act = useAction();
  const an = q.data;
  const latest = an?.periods?.[0];
  const ccy = latest?.currency ?? deal.currency;
  const lines: any[] = latest?.lines ?? [];
  // The governed FINANCIAL_TEMPLATE Financial Spreading resolves for this deal: its extra lines and ratios
  // read under the template's OWN labels here too (they state the unit). Unreachable → the cell labels.
  const template = useAsync(async () => {
    const rec = await config.resolveFinancialTemplate(deal?.jurisdiction, deal?.sector, deal?.segment);
    return rec?.payload ?? null;
  }, [reference, deal?.jurisdiction, deal?.sector, deal?.segment]);
  const tmplLabel: Record<string, string> = {};
  for (const l of [...(template.data?.extraInputLines || []), ...(template.data?.extraDerivedLines || []),
    ...(template.data?.extraRatios || [])] as any[]) {
    if (l?.key && l?.label) tmplLabel[String(l.key)] = String(l.label);
  }
  /** The line policy (statement-lines.ts): a canonical line keeps its chart label; a template line its template label. */
  const lineLabel = (c: any): string => {
    const key = String(c.taxonomyKey ?? "");
    const cellLabel = c.label && c.label !== key ? String(c.label) : "";
    return (isCanonicalLine(key) ? cellLabel || tmplLabel[key] : tmplLabel[key] || cellLabel) || humanizeKey(key);
  };
  // The same maker ≠ checker pre-check as Financial Spreading: the latest version's maker, the
  // FinExtract adopter behind it, and anyone who overrode a cell on ANY period.
  const check = useSpreadConfirmCheck(reference, actor, an?.periods);
  const simulated = check.simulated;
  const confirmReason = !an?.periods?.length ? "No spread yet"
    : deal.spreadConfirmed ? "Already confirmed"
    : check.block;
  const changed = () => { check.trail.reload(); onChange(); };

  const overrideCell = async (c: any, v: number) => {
    let reasonNeeded: string | null = null;
    const first = await act.run((inp) => origination.override(c.id, { value: v, reason: str(inp?.reason) || undefined }, actor), {
      confirm: {
        title: `Override ${c.label}`, confirmLabel: "Apply override",
        body: `${exactLineFigure(c.taxonomyKey, c.value, ccy)} → ${exactLineFigure(c.taxonomyKey, v, ccy)}. The source value is kept beside the override.`,
        fields: [{ name: "reason", label: "Reason", kind: "textarea", hint: "Optional here — the server decides whether the override is material and needs one" }],
      },
      success: "Override applied", reload: changed,
      onError: (e) => { if (e?.status === 400 && /requires a reason/i.test(String(e?.message))) reasonNeeded = String(e.message); },
    });
    if (first === undefined && reasonNeeded) {
      await act.run((inp) => origination.override(c.id, { value: v, reason: str(inp?.reason) }, actor), {
        confirm: {
          title: `Material override · ${c.label}`, confirmLabel: "Apply override", body: reasonNeeded,
          fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
        },
        success: "Material override applied — the spread must be re-confirmed", reload: changed,
      });
    }
  };

  const spreadConsequence = spreadConfirmConsequence();
  return (
    <Card title="Financial spreading" sub="Canonical chart with figure-level provenance; derived lines computed; analyst overrides retained."
      right={<span className="row gap-6">
        {DEMO_BUILD && (
          <>
            <Button kind="ghost" busy={act.busy} onClick={() => act.run(() => origination.spread(reference, demoPeriods(deal.currency), actor), {
              confirm: { title: "Load demo financials?", body: "Writes SIMULATED sample periods onto this deal. A spread holding demo data can never be confirmed.", confirmLabel: "Load demo data" },
              success: "Demo spread loaded", reload: changed,
            })}>Load demo financials</Button>
            <SimChip label="DEMO DATA" />
          </>
        )}
        <GateButton allowed={!confirmReason} reason={an?.periods?.length && !deal.spreadConfirmed ? confirmReason : null} busy={act.busy}
          consequence={spreadConsequence.consequence} nextOwner={spreadConsequence.nextOwner}
          onClick={() => act.run(() => origination.confirmSpread(reference, actor), {
            confirm: { title: "Confirm the spread?", body: "The confirmed spread feeds rating, capital and pricing. Whoever entered the latest version, adopted the FinExtract batch behind it, or overrode a cell on it is refused (maker ≠ checker).", confirmLabel: "Confirm spread" },
            success: "Spread confirmed", reload: changed,
          })}>Confirm spread</GateButton>
      </span>}>
      <AsyncState q={q} what="the spread" isEmpty={(x) => !x?.periods?.length}
        empty={{ title: "No spread yet", sub: "Spread the financials on Financial Spreading (FinExtract extraction, or the built-in parser as the offline fallback).",
          action: <NavLink to="spreading" deal={reference} kind="button">Financial Spreading</NavLink> }}>
        {() => (
          <>
            <div className="row">
              {deal.spreadConfirmed ? <StatusChip status="CONFIRMED" label="CONFIRMED · FEEDS RATING / CAPITAL / PRICING" />
                : <HumanBadge label="SoD · MAKER ≠ CHECKER" />}
              <DeterministicBadge label="RATIOS · DETERMINISTIC" />
              {simulated && <SimChip label="DEMO DATA" title="This spread holds SIMULATED sample lines" />}
              <NavLink to="spreading" deal={reference} kind="chip">Financial Spreading</NavLink>
            </div>
            {check.trail.error && !deal.spreadConfirmed && (
              <DegradedNotice source="Audit trail" error={check.trail.error}>who entered the latest spread version cannot be read, so the maker pre-check on Confirm is incomplete — the server still enforces maker ≠ checker</DegradedNotice>
            )}
            {!deal.spreadConfirmed && (
              <Notice kind="gate">A second human must confirm the spread before it feeds rating — the analyst who entered it, or overrode a cell on it, is refused. A material override re-opens this gate.</Notice>
            )}
            {(an.benchmarkFlags ?? []).length > 0 && <Notice kind="warn" title="Benchmark flags">{an.benchmarkFlags.join(" · ")}</Notice>}
            <div className="stack mt-12">
              <div>
                <h4>{latest.label} canonical spread · {ccy}</h4>
                <TableScroll>
                  {/* ui-contract: allow raw-table — the spread override grid is a cell editor */}
                  <table>
                    <thead><tr><th>Line</th><th className="num">Value</th><th>Source</th></tr></thead>
                    <tbody>{lines.map((c: any) => {
                      // Money for a canonical chart line; a template line declares no unit → its plain number.
                      const fig = lineFigure(c.taxonomyKey, c.value, ccy);
                      return (
                      <tr key={c.id}>
                        <td title={c.taxonomyKey}>{lineLabel(c)}{c.derived && <small className="prov"> · derived</small>}
                          {!isCanonicalLine(c.taxonomyKey) && <small className="prov"> · template line</small>}</td>
                        <td className="num">{c.derived ? <span title={fig.title}>{fig.text}</span> : <SpreadCell cell={c} onCommit={overrideCell} />}</td>
                        <td>{c.overridden ? <StatusChip status={c.materialOverride ? "MAJOR" : "CHANGED"} label={c.materialOverride ? "MATERIAL OVERRIDE" : "OVERRIDE"} />
                          : c.derived ? <span className="muted">—</span>
                          : isSimulatedSource(c.sourceDocument) ? <SimChip label="SIMULATED" />
                          : <small className="prov">{c.sourceDocument} {c.sourcePage}</small>}</td>
                      </tr>
                      );
                    })}</tbody>
                  </table>
                </TableScroll>
              </div>
              <Fold label="Show ratios and trends" count={Object.keys(latest.ratios || {}).length + Object.keys(an.trends || {}).length}>
                <div className="grid cols-2">
                  <div>
                    <h4>Ratios</h4>
                    <KeyValue keyPrefix="ratio" items={Object.entries(latest.ratios || {}).map(([k, v]: any) => [
                      <span title={k}>{ratioLabel(k, tmplLabel[k])}</span>, <RatioFigure code={k} v={v} />])} />
                  </div>
                  {an.trends && Object.keys(an.trends).length > 0 && (
                    <div>
                      <h4>YoY</h4>
                      <KeyValue keyPrefix="yoy" items={Object.entries(an.trends).map(([k, v]: any) => [<span title={k}>{ratioLabel(k)}</span>, <RatioFigure code={k} v={v} />])} />
                    </div>
                  )}
                </div>
              </Fold>
            </div>
            {act.refusal && <RefusalNotice message={act.refusal} rule={/adopted the FinExtract/i.test(act.refusal) ? "ADOPTER ≠ CONFIRMER" : check.rule} />}
          </>
        )}
      </AsyncState>
    </Card>
  );
}

/* ------------------------------------------------------------------ rating */

function RatingCard({ reference, deal, summary, capital, latestDecision, onChange }: {
  reference: string; deal: any; summary: AsyncResult<any>; capital: any;
  /** The deal's latest credit decision: null when never routed, undefined while unread. */
  latestDecision: any | null | undefined; onChange: () => void;
}) {
  const { actor } = useApp();
  const act = useAction();
  const grades = useCodes("GRADE_SCALE");
  const reasons = useCodes("OVERRIDE_REASON");
  const rating = summary.data?.rating;
  const ccy = deal.currency;
  // One pre-check with Risk Lab's Approve score (pages/rating-sod.ts) — overrider, then grade mover.
  const confirmSod = ratingConfirmBlock(actor, rating)?.reason ?? null;
  const ratingConsequence = rating ? ratingConfirmConsequence(rating, latestDecision) : null;
  const rate = () => act.run(() => risk.rate(reference, actor), {
    confirm: rating ? {
      title: "Re-rate the deal?", tone: "danger", confirmLabel: "Re-rate",
      body: "A re-score sets the grade of record from the model again and withdraws every CONFIRMED rating modifier on the deal.",
    } : undefined,
    success: (r: any) => { const w = withdrawalNotice(r?.scoreBreakdown?.supersededModifiers); return w ? `Rating produced — ${w}` : "Rating produced"; },
    reload: onChange,
  });
  const factorCount = Object.keys(rating?.scoreBreakdown?.factors ?? {}).length;
  return (
    <Card title="Risk rating" sub="Scorecard PD / LGD / EAD with per-factor contributions; overrides are notch-limited and logged."
      right={<span className="row gap-6">
        <DeterministicBadge label={rating && !currentGrade(rating).ofRecord ? "PROPOSED · PENDING APPROVAL" : "GRADE OF RECORD"} />
        <GateButton allowed={!!deal.spreadConfirmed} reason={deal.spreadConfirmed ? null : "Confirm the spread first"} busy={act.busy} onClick={rate}>{rating ? "Re-rate" : "Rate"}</GateButton>
      </span>}>
      <AsyncState q={summary} what="the rating" isEmpty={(s) => !s?.rating}
        empty={{ title: "Not rated yet", sub: deal.spreadConfirmed ? "Rate the deal." : "Confirm the spread, then rate the deal." }}>
        {() => (
          <div className="stack">
            <ReRateBanner reference={reference} />
            <div className="row"><RatingValidityChip reference={reference} /></div>
            <div className="stack">
              <div>
                <StatGrid>
                  <Stat label="Model grade" value={<GradeBadge grade={rating.modelGrade} />} />
                  {(() => { const g = currentGradeStat(rating); return <Stat label={g.label} value={g.value} />; })()}
                  <Stat label="Score" value={fmt.num(rating.modelScore, 1)} />
                </StatGrid>
                <KeyValue keyPrefix="rating" items={[
                  ["PD", fmt.pct(rating.pd, 2)],
                  ["LGD", fmt.pct(rating.lgd, 0)],
                  ["EAD", fmt.money(rating.ead, ccy)],
                  ["Calibration", <CalibrationChip rating={rating} />],
                  ["Status", rating.confirmed ? <span className="row gap-6"><StatusChip status="CONFIRMED" />{rating.confirmedBy && <span className="ref small">{rating.confirmedBy}</span>}</span> : <StatusChip status="PENDING_CONFIRMATION" />],
                  ...(rating.overridden ? [["Override", `${fmt.notchMovement(rating)} · ${rating.reasonCode ?? ""}`] as [string, string]] : []),
                ]} />
                <div className="row mt-8">
                  <HumanBadge label="MAKER-CHECKER" />
                  {!rating.confirmed && (
                    <GateButton allowed={!confirmSod} reason={confirmSod} busy={act.busy}
                      consequence={ratingConsequence?.consequence} nextOwner={ratingConsequence?.nextOwner}
                      onClick={() => act.run(() => risk.confirmRating(reference, actor), {
                        // The grade being confirmed is proposed until this confirm — never "of record" yet.
                        confirm: { title: "Confirm the rating?", body: `Proposed grade ${rating.finalGrade} · PD ${fmt.pct(rating.pd, 2)} (pending approval). Confirming makes it the grade of record and unlocks DoA routing.`, confirmLabel: "Confirm rating" },
                        success: "Rating confirmed", reload: onChange,
                      })}>Confirm rating</GateButton>
                  )}
                  <Button kind="ghost" busy={act.busy} onClick={() => act.run((v) => risk.overrideRating(reference, {
                    proposedGrade: str(v?.proposedGrade), reasonCode: str(v?.reasonCode), note: str(v?.note),
                  }, actor), {
                    confirm: {
                      title: "Override the grade", confirmLabel: "Apply override", tone: "danger",
                      body: "Your notch authority is resolved server-side from your role (OVERRIDE_ROLE master); an over-limit override is refused and must be escalated.",
                      fields: [
                        { name: "proposedGrade", label: "Proposed grade", kind: "select", required: true, options: grades.map((g) => ({ code: g.code, label: g.label })) },
                        { name: "reasonCode", label: "Reason code", kind: "select", required: true, options: reasons.map((r) => ({ code: r.code, label: r.label })) },
                        { name: "note", label: "Justification", kind: "textarea", required: true },
                      ],
                    },
                    success: (r: any) => { const w = withdrawalNotice(r?.scoreBreakdown?.supersededModifiers); return w ? `Override applied — ${w}` : "Override applied"; },
                    reload: onChange,
                  })}>Override…</Button>
                  <NavLink to="risklab" deal={reference} opts={{ focus: "tab:rating" }} kind="chip">Risk Lab</NavLink>
                </div>
                {act.refusal && <RefusalNotice message={act.refusal} rule={ratingRefusalRule(act.refusal)} />}
              </div>
              {/* The scorecard's own factor breakdown, once (it used to sit here AND in a second "Why this rating" card). */}
              {factorCount === 0
                ? <span className="muted">The rating carries no factor breakdown.</span>
                : (
                  <Fold label="Show why this rating · factor contributions" count={factorCount}>
                    <WhyThisRating rating={rating} capital={capital} />
                  </Fold>
                )}
            </div>
          </div>
        )}
      </AsyncState>
    </Card>
  );
}

/* ------------------------------------------------------------------ capital */

/**
 * risk-service's capital explanation quotes its amounts as bare integers ("exposure of 800000000", "RWA is
 * 88000000"). The template (RiskService.explainCapital) puts money at exactly four places — the exposure, the
 * secured portion, the RWA and the capital requirement — so those four, and only those, read as money in the
 * deal currency with the quoted figure in a title. Percentages and pack versions are left as written.
 */
const EXPLAIN_MONEY = /(exposure of |secured portion |RWA is |capital requirement at \d+(?:\.\d+)?% is )(-?\d+(?:\.\d+)?)(?![\d%])/g;
function explanationWithMoney(text: string, ccy?: string): ReactNode {
  const out: ReactNode[] = [];
  let last = 0;
  for (const m of text.matchAll(EXPLAIN_MONEY)) {
    const at = m.index ?? 0;
    out.push(text.slice(last, at), m[1]);
    out.push(<span key={at} className="num" title={`${m[2]} as quoted`}>{fmt.money(Number(m[2]), ccy)}</span>);
    last = at + m[0].length;
  }
  out.push(text.slice(last));
  return <>{out}</>;
}

/** The computation trace in two columns, in its own order (top to bottom, then the second column). */
function TraceColumns({ items }: { items: Array<[ReactNode, ReactNode]> }) {
  const half = Math.ceil(items.length / 2);
  return (
    <div className="grid cols-2">
      <KeyValue keyPrefix="trace" items={items.slice(0, half)} />
      <KeyValue keyPrefix="trace-2" items={items.slice(half)} />
    </div>
  );
}

function CapitalCard({ reference, deal, rating, capital, onChange }: { reference: string; deal: any; rating: any; capital: any; onChange: () => void }) {
  const { actor } = useApp();
  const act = useAction();
  const expl = useAsync<any>(() => (capital ? risk.explainCapital(reference) : Promise.resolve(null)), [reference, capital?.id]);
  const ccy = deal.currency;
  return (
    <Card title="Capital projection (for RAROC)" sub="Internal projection that drives RAROC pricing; the bank's capital engine remains the system of record. Every figure traces to inputs and the rule-pack version."
      right={<span className="row gap-6">
        <DeterministicBadge label="CAPITAL · DETERMINISTIC" />
        <GateButton allowed={!!rating} reason={rating ? null : "Rate the deal first"} busy={act.busy} onClick={() => act.run(() => risk.capital(reference, actor), {
          confirm: capital ? { title: "Recompute capital?", body: "Replaces the capital projection the pricing reads.", confirmLabel: "Recompute" } : undefined,
          success: "Capital computed", reload: onChange,
        })}>{capital ? "Recompute" : "Compute capital"}</GateButton>
      </span>}>
      {!capital ? <div className="muted">{rating ? "Compute capital." : "Rate the deal, then compute capital."}</div> : (
        <div className="grid cols-2">
          <div>
            <StatGrid>
              <Stat label="RWA" value={fmt.money(capital.rwa, ccy)} />
              <Stat label="Capital required" value={fmt.money(capital.capitalRequired, ccy)} />
            </StatGrid>
            <KeyValue keyPrefix="capital" items={[
              ["Exposure class", capital.exposureClass ? <span className="mono" title={String(capital.exposureClass)}>{String(capital.exposureClass)}</span> : <span className="muted">—</span>],
              ["Applied risk weight", <span className="num" title={String(capital.appliedRiskWeight ?? "")}>{ratioPct(capital.appliedRiskWeight)}</span>],
              ["CRM secured portion", fmt.money(capital.securedPortion, ccy)],
              ["DD uplift applied", capital.dueDiligenceUpliftApplied == null ? <span className="muted">—</span> : capital.dueDiligenceUpliftApplied ? "Yes" : "No"],
              ["Rule pack", <span className="mono">{capital.capitalPackCode} v{capital.capitalPackVersion}</span>],
            ]} />
          </div>
          <div>
            {expl.error && <DegradedNotice source="Capital explanation" error={expl.error}>the explanation is not shown</DegradedNotice>}
            {expl.data?.explanation && (
              <Notice kind="info" lane="det" laneLabel="TEMPLATE · DETERMINISTIC">{explanationWithMoney(String(expl.data.explanation), ccy)}</Notice>
            )}
          </div>
        </div>
      )}
      {act.refusal && <RefusalNotice message={act.refusal} />}
      {capital && (
        <Fold label="Show computation trace">
          {Object.keys(capital.trace || {}).length === 0 ? <div className="muted">No trace available.</div>
            : <TraceColumns items={capitalTraceItems(capital.trace, ccy)} />}
          {Array.isArray(capital.trace?.perFacility) && capital.trace.perFacility.length > 0 && (
            <div>
              <h4>Per facility</h4>
              <PerFacilityTable rows={capital.trace.perFacility} ccy={ccy} />
            </div>
          )}
        </Fold>
      )}
    </Card>
  );
}

/**
 * "Why this rating" — the scorecard's own factor breakdown, inside the Risk rating card's fold. The capital template
 * prose it used to repeat is stated once, on the Capital projection card (with its amounts as money).
 */
function WhyThisRating({ rating, capital }: { rating: any; capital: any }) {
  const factors: Record<string, any> = rating?.scoreBreakdown?.factors ?? {};
  const ratingFactors: XaiFactor[] = Object.entries(factors).map(([k, f]: [string, any]) => ({
    label: k, value: fmt.num(f.value, 2), subScore: fmt.num(f.score, 0), contribution: fmt.num(f.contribution, 1),
  }));
  const methodBits = ["Deterministic scorecard PD/LGD/EAD"];
  if (capital?.capitalPackCode) methodBits.push(`capital pack ${capital.capitalPackCode} v${capital.capitalPackVersion}`);
  return (
    <ExplainCard title="Why this rating" compact modelDrafted={CAPITAL_EXPLANATION_IS_MODEL_DRAFTED}
      subtitle={`Model ${rating.modelGrade ?? "—"} → grade of record ${rating.finalGrade ?? "—"} · PD ${fmt.pct(rating.pd, 2)}`}
      right={<GradeBadge grade={rating.finalGrade} />}
      explanation={{
        factors: ratingFactors,
        factorHeaders: { factor: "Factor", value: "Value", subScore: "Score", contribution: "Contribution" },
        method: methodBits.join(" · "),
      }} />
  );
}

/* ------------------------------------------------------------------ pricing */

function PricingCard({ reference, deal, capital, pricing, onChange }: { reference: string; deal: any; capital: any; pricing: any; onChange: () => void }) {
  const { actor } = useApp();
  const act = useAction();
  const ccy = deal.currency;
  return (
    <Card title="RAROC pricing of record" sub="Risk-adjusted price from the RAROC pack; a below-hurdle price routes to a concession on Pricing Lab."
      right={<span className="row gap-6">
        <DeterministicBadge label="PRICING OF RECORD" />
        <GateButton allowed={!!capital} reason={capital ? null : "Compute capital first"} busy={act.busy} onClick={() => act.run(() => risk.pricing(reference, actor), {
          confirm: pricing ? { title: "Reprice?", body: "Recomputes the RAROC price of record from the current capital and pack.", confirmLabel: "Reprice" } : undefined,
          success: "Pricing computed", reload: onChange,
        })}>{pricing ? "Reprice" : "Compute price"}</GateButton>
      </span>}>
      {!pricing ? <div className="muted">{capital ? "Compute the price." : "Compute capital first."}</div> : (
        <>
          <StatGrid>
            <Stat label="Recommended rate" value={fmt.pct(pricing.recommendedRate, 2)} />
            <Stat label="RAROC" value={fmt.pct(pricing.raroc, 1)} tone={pricing.belowHurdle ? "bad" : "ok"} />
            <Stat label="Hurdle" value={fmt.pct(pricing.hurdleRaroc, 1)} />
          </StatGrid>
          <div className="row mt-8">
            {pricing.belowHurdle ? <StatusChip status="BELOW_HURDLE" /> : <StatusChip status="MEETS_HURDLE" />}
            <span className="small muted">EL {fmt.money(pricing.expectedLoss, ccy)} · capital charge {fmt.money(pricing.capitalCharge, ccy)}</span>
            {pricing.belowHurdle && <NavLink to="pricinglab" deal={reference} kind="chip">Pricing Lab exceptions</NavLink>}
          </div>
        </>
      )}
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Card>
  );
}

/* ------------------------------------------------------------------ approval */

function ApprovalCard({ reference, rating, pricing, dec, covs, onChange }: {
  reference: string; rating: any; pricing: any; dec: AsyncResult<any>; covs: AsyncResult<any[]>; onChange: () => void;
}) {
  const { actor } = useApp();
  const act = useAction();
  const d = dec.data;
  const routeReason = !pricing ? "Price the deal first" : !rating?.confirmed ? "Confirm the rating first" : null;
  // The exposure norms (B4) a route would evaluate NOW — read-only, read only once the deal is routable; the route
  // re-evaluates them when it routes. A breach lifts the required authority, which the consequence states first.
  const normsA = useAsync<ExposureNormsPreview | null>(
    () => (routeReason ? Promise.resolve(null) : decision.exposureNorms(reference)), [reference, routeReason, d?.id]);
  // DecisionService.initiate creates a NEW decision either way; the first route used to open no confirm.
  const routing = routeConsequence(rating, d ?? null,
    routeReason || normsA.loading ? null : normsConsequence(normsA.data, normsA.error));
  return (
    <Card title="Approval workflow" sub="DoA routing on amount × rating × deviations; the decision is a named human act — AI never approves."
      right={<span className="row gap-6">
        <GateButton allowed={!routeReason} reason={routeReason} busy={act.busy}
          consequence={routing.consequence} nextOwner={routing.nextOwner}
          onClick={() => act.run(() => decision.route(reference, actor), {
          confirm: d
            ? { title: "Re-route for approval?", body: "Re-resolves the DoA authority from the current figures.", confirmLabel: "Re-route" }
            : { title: "Route for approval?", body: "Resolves the DoA authority from the deal total and the confirmed rating, and opens the credit decision.", confirmLabel: "Route for approval" },
          success: "Routed for approval", reload: onChange,
        })}>{d ? "Re-route" : "Route for approval"}</GateButton>
      </span>}>
      {/* An automated policy decision (H.3) had no human gate: the committee chip would misstate who decided. */}
      {d?.decisionMode !== "AUTOMATED" && <div className="row"><CommitteeGateChip reference={reference} /></div>}
      {!routeReason && (
        normsA.error ? <DegradedNotice source="Exposure norms" error={normsA.error}>the route refuses while limit-service cannot evaluate them</DegradedNotice>
          : normsA.data ? (
            <Fold label="Show the exposure norms a route would evaluate now" count={(normsA.data.exposureNorms?.escalation?.breached ?? []).length || null}
              defaultOpen={(normsA.data.exposureNorms?.escalation?.breached ?? []).length > 0}>
              <ExposureNormsTable section={normsA.data.exposureNorms} id="ws-exposure-norms" preview />
            </Fold>
          ) : null
      )}
      {dec.error && <Notice kind="err" title="Couldn't load the decision">{dec.error}</Notice>}
      {d && (
        <div className="stack mt-12">
          <KeyValue keyPrefix="decision" items={[
            ["Required authority", <span className="row gap-6"><span>{authorityLabel(d.requiredAuthority)}</span><DeterministicBadge label="DoA · DETERMINISTIC" /></span>],
            ["Status", <StatusChip status={d.status} />],
            ["Routed by", <span className="ref">{d.routedBy ?? "—"}</span>],
            ...(d.status === "DECIDED" ? [
              ["Outcome", <StatusChip status={d.outcome} label={outcomeLabel(d.outcome).toUpperCase()} />] as [string, ReactNode],
              ["Decided by", <span className="ref">{d.decidedBy}</span>] as [string, ReactNode],
            ] : []),
          ]} />
          <AutoDecisionProvenance d={d} />
          {(d.deviations ?? []).length > 0 && <Notice kind="warn" title="Deviations">{d.deviations.join(" · ")}</Notice>}
          <CommitteeNote reference={reference} />
          {d.status !== "DECIDED" && <DecideForm reference={reference} d={d} rating={rating} pricing={pricing} onDone={onChange} />}
          {d.status === "DECIDED" && (d.conditions ?? []).length > 0 && (
            <div><b>Conditions:</b><ul>{d.conditions.map((c: string, i: number) => <li key={i}>{c}</li>)}</ul></div>
          )}
        </div>
      )}
      {act.refusal && <RefusalNotice message={act.refusal} />}
      <Fold label="Show covenants" count={covs.data?.length ?? null}>
        <CovenantsBlock reference={reference} grade={rating?.finalGrade} q={covs} />
      </Fold>
    </Card>
  );
}

function CovenantsBlock({ reference, grade, q }: { reference: string; grade?: string; q: AsyncResult<any[]> }) {
  const { actor } = useApp();
  const act = useAction();
  const cols: Col<any>[] = [
    { key: "metric", header: "Metric" },
    { key: "test", header: "Test", render: (c) => <span className="mono">{c.operator} {c.threshold}</span> },
    { key: "testFrequency", header: "Frequency" },
    { key: "breachSeverity", header: "Severity", render: (c) => <StatusChip status={c.breachSeverity} /> },
  ];
  return (
    <>
      <div className="btnrow">
        <GateButton size="sm" kind="subtle" allowed={!!grade} reason={grade ? null : "Rate the deal first — the library suggests by grade"} busy={act.busy}
          onClick={() => act.run(async () => {
            const sugg = await decision.suggest(grade!);
            for (const s of sugg) await decision.addCovenant(reference, s, actor);
            return sugg.length;
          }, { success: (n) => `Added ${n} library-suggested covenants`, reload: q.reload })}>+ Add library-suggested covenants</GateButton>
      </div>
      <DataTable id="ws-covenants" minimal columns={cols} rows={q.data ?? []} rowKey={(c) => String(c.id)} loading={q.loading} error={q.error}
        empty={<span className="muted">No covenants yet.</span>} />
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </>
  );
}

function CommitteeNote({ reference }: { reference: string }) {
  const [state, setState] = useState<{ loading: boolean; error?: string; draft?: string }>({ loading: false });
  const draft = () => {
    setState({ loading: true });
    decision.committeeNote(reference).then((r) => setState({ loading: false, draft: r.draft }))
      .catch((e) => setState({ loading: false, error: e?.message ?? String(e) }));
  };
  return (
    <div>
      {/* DecisionService injects no LlmClient: the note is a String.formatted template. */}
      <div className="row">
        <Button size="sm" kind="subtle" busy={state.loading} onClick={draft}>Draft committee note</Button>
        {state.draft && <DeterministicBadge label="TEMPLATE · DETERMINISTIC" />}
      </div>
      {state.error && <Notice kind="err" title="Couldn't draft the committee note">{state.error}</Notice>}
      {state.draft && <pre className="trace mt-8">{state.draft}</pre>}
    </div>
  );
}

/**
 * The DoA decision — the SAME outcome control the Decision Cockpit and Committee Room use
 * (DecisionOutcome: Approve · Approve with conditions · Decline · Refer back; rationale typed in
 * the outcome dialog). The SoD pre-check matches the Cockpit: the router is excluded only on a
 * committee-tier deal, where an outcome is a named vote and a member votes once per round (the
 * server enforces no router exclusion on the single-approver path).
 */
const ROUTER_RULE = "ROUTER ≠ VOTER";

function DecideForm({ reference, d, rating, pricing, onDone }: { reference: string; d: any; rating: any; pricing: any; onDone: () => void }) {
  const { actor } = useApp();
  const committee = !!d.committeeMode;
  const stageKey: string = d.approvalGateStageKey || "APPROVAL";
  const gateA = useAsync<WorkflowGateView | null>(() => (committee ? workflow.gate(reference, stageKey) : Promise.resolve(null)), [reference, stageKey, committee]);
  let block: string | null = null;
  if (committee) {
    const excluded = gateA.data?.excludedActor || d.routedBy || null;
    if (sameActor(actor, excluded)) block = `You (${actor}) routed this deal — a different person must vote (SoD · ${ROUTER_RULE})`;
    else if (gateA.error) block = "Committee state unknown — the workflow engine could not be read";
    else if ((gateA.data?.recordedApprovals ?? []).some((v) => !v.superseded && sameActor(v.approver, actor))) {
      block = `You (${actor}) have already voted in this round — a member votes once (SoD · NO DOUBLE VOTE)`;
    }
  }
  const reload = () => { gateA.reload(); onDone(); };
  return (
    <Panel title={committee ? "Cast your committee vote" : "Record the decision"} right={<span className="row gap-6"><HumanBadge label="DoA-ROUTED" /></span>}>
      <div className="small">Required authority: <b>{authorityLabel(d.requiredAuthority)}</b>{committee ? " · committee tier" : ""} <span className="muted">— resolved from your verified roles server-side; AI cannot approve.</span></div>
      {committee && (
        <Notice kind="info">
          Quorum is tallied in the <NavLink to="committee" deal={reference}>Committee Room</NavLink>. An outcome recorded here is your named vote.
        </Notice>
      )}
      <DecisionOutcome
        verb={committee ? "vote" : "decision"}
        allowed={!block} reason={block} rule={committee ? ROUTER_RULE : undefined}
        reload={reload}
        // The pre-vote conflict-of-interest prompt, from the decision's own flag (the server stays the gate).
        coiGate={{ required: !!d.requireCoiAttestation, reference }}
        // Single signatory: the outcome is the decision. Committee: one vote, which records the decision
        // only when the engine's approving votes reach the quorum (DecisionService.castCommitteeVote).
        consequenceFor={(o) => decideConsequence(o, d, committee && !gateA.error ? gateA.data : null)}
        summary={
          <KeyValue items={[
            ["Deal", <span className="ref">{reference}</span>],
            ["Required authority", authorityLabel(d.requiredAuthority)],
            [rating ? currentGrade(rating).label : "Current grade", rating?.finalGrade ? <GradeBadge grade={rating.finalGrade} /> : "—"],
            ["Recommended rate", pricing ? fmt.pct(pricing.recommendedRate, 2) : "—"],
            ["RAROC vs hurdle", pricing ? `${fmt.pct(pricing.raroc, 2)} vs ${fmt.pct(pricing.hurdleRaroc, 2)}` : "—"],
            ["Recorded as", <span className="ref">{actor}</span>],
          ]} />
        }
        onDecide={(o) => decision.decide(reference,
          { outcome: o.outcome, role: d.requiredAuthority, rationale: o.rationale, conditions: o.conditions }, actor)}
      />
      <div className="small muted">
        The full decision view is on the <NavLink to="cockpit" deal={reference}>Decision Cockpit</NavLink>.
      </div>
    </Panel>
  );
}

/* ------------------------------------------------------------------ covenants */

function CovenantTestingCard({ reference, hasCovenants }: { reference: string; hasCovenants: boolean }) {
  const { actor } = useApp();
  const act = useAction();
  const tests = useAsync<any[]>(() => decision.covenantTests(reference), [reference]);
  const cols: Col<any>[] = [
    { key: "testedAt", header: "When", render: (t) => fmt.dateTime(t.testedAt), nowrap: true },
    { key: "metric", header: "Metric" },
    { key: "test", header: "Test", render: (t) => <span className="mono">{t.operator} {t.threshold}</span> },
    { key: "observed", header: "Observed", align: "right", render: (t) => fmt.num(t.observed, 2), value: (t) => t.observed },
    { key: "passed", header: "Result", render: (t) => <StatusChip status={t.passed ? "PASS" : "BREACH"} /> },
    { key: "breachSeverity", header: "Severity", render: (t) => <StatusChip status={t.breachSeverity} /> },
  ];
  return (
    <Card title="Covenant testing" sub="Tests every active covenant against the latest spread ratios; observations persist to the history."
      right={<span className="row gap-6">
        <DeterministicBadge label="COVENANT TESTS · DETERMINISTIC" />
        <GateButton kind="subtle" allowed={hasCovenants} reason={hasCovenants ? null : "Add covenants first"} busy={act.busy}
          onClick={() => act.run(() => decision.testCovenants(reference, actor), { success: "Covenants tested", reload: tests.reload })}>Run covenant tests</GateButton>
      </span>}>
      <DataTable id="ws-cov-tests" minimal columns={cols} rows={(tests.data ?? []).slice(0, 12)} rowKey={(t) => String(t.id)}
        loading={tests.loading} error={tests.error} empty={<span className="muted">No tests yet.</span>} />
      {(tests.data ?? []).some((t) => !t.passed) && (
        <Notice kind="warn">A covenant breached. Waivers and extensions are decided on <NavLink to="covenants" deal={reference}>Covenants</NavLink>.</Notice>
      )}
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Card>
  );
}

/** Covenant intelligence: extraction from CP free text + certificate assessment, per-row provenance. */
function CovenantIntelBlock({ reference, onConfirmed }: { reference: string; onConfirmed: () => void }) {
  const { actor } = useApp();
  const act = useAction();
  const aiOn = useAiCapability("covenant-intel");
  const extractions = useAsync<any[]>(() => decision.covExtractions(reference), [reference]);
  const assessments = useAsync<any[]>(() => decision.certAssessments(reference), [reference]);
  const [clauseText, setClauseText] = useState("");
  const [certText, setCertText] = useState("");
  const latest = [...(extractions.data ?? [])].sort((x, y) => y.id - x.id)[0];
  const capOff = !aiOn ? "AI capability covenant-intel is switched off — see AI Governance" : null;

  const extCols: Col<any>[] = [
    { key: "metric", header: "Metric", render: (e) => <span>{e.metric}<div className="small muted">“{e.reportedLabel}”</div></span> },
    { key: "test", header: "Test", render: (e) => <span className="mono">{e.operator} {e.threshold ?? "—"}</span> },
    { key: "confidence", header: "Conf.", align: "right", render: (e) => fmt.pct(e.confidence || 0, 0), value: (e) => e.confidence || 0 },
    { key: "by", header: "Produced by", render: (e) => <ProvenanceBadge modelDrafted={provenanceFromActor(e.extractedBy)} aiLabel="AI-EXTRACTED" engineLabel="PARSED" /> },
    { key: "status", header: "Status", render: (e) => <StatusChip status={e.status} /> },
    { key: "act", header: "", sortable: false, filterable: false, csv: false, render: (e) => e.status === "DRAFT" ? (
      <span className="row gap-6">
        <Button size="sm" busy={act.busy} onClick={() => act.run((v) => decision.covConfirmExtraction(e.id, { note: str(v?.note) || undefined }, actor), {
          confirm: { title: `Confirm covenant ${e.metric}?`, body: "Creates a real covenant on the deal from this extraction.", confirmLabel: "Confirm", fields: [{ name: "note", label: "Note", kind: "textarea" }] },
          success: "Covenant created", reload: () => { extractions.reload(); onConfirmed(); },
        })}>Confirm</Button>
        <Button size="sm" kind="ghost" busy={act.busy} onClick={() => act.run((v) => decision.covRejectExtraction(e.id, { note: str(v?.reason) }, actor), {
          confirm: { title: `Reject extraction ${e.metric}?`, tone: "danger", confirmLabel: "Reject", fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }] },
          success: "Extraction rejected", reload: extractions.reload,
        })}>Reject</Button>
      </span>) : null },
  ];
  const assessCols: Col<any>[] = [
    { key: "systemMetric", header: "Metric", render: (a) => (
      <span>{a.systemMetric}{a.taxonomyMismatch && <div><StatusChip status="WARN" label="TAXONOMY MISMATCH" /></div>}<div className="small muted">“{a.reportedLabel}”</div></span>) },
    { key: "reportedStatus", header: "Reported", render: (a) => <StatusChip status={a.reportedStatus} /> },
    { key: "recompute", header: "Recompute", render: (a) => (a.recomputedObserved == null ? "—" : (
      <span className="row gap-6"><span className="mono">{fmt.num(a.recomputedObserved, 2)} {a.operator} {a.threshold}</span>
        {a.recomputedPassed != null && <StatusChip status={a.recomputedPassed ? "PASS" : "BREACH"} />}</span>)) },
    { key: "agreement", header: "Verdict", render: (a) => (a.agreement == null ? <span className="muted">—</span> : <StatusChip status={a.agreement ? "AGREES" : "DISAGREES"} />) },
    { key: "by", header: "Read by", render: (a) => <ProvenanceBadge modelDrafted={provenanceFromActor(a.assessedBy)} aiLabel="AI-READ" engineLabel="PARSED" /> },
    { key: "open", header: "", sortable: false, filterable: false, csv: false, render: (a) => <NavLink to="covenants" deal={reference} opts={{ focus: `assessment:${a.id}` }}>Covenants</NavLink> },
  ];
  return (
    <Card title="Covenant intelligence"
      sub="Reads covenant definitions and thresholds from CP free text, and reads compliance certificates against the deterministic recompute. Each row states what produced it; a human confirms each."
      right={<GovFlow modelDrafted={provenanceFromActor(latest?.extractedBy)} ai="EXTRACTS / READS" aiLabel="MODEL EXTRACTS / READS"
        engineLabel="PARSER EXTRACTS / READS" human="HUMAN CONFIRMS" note="never auto-applied to figures" />}>
      {capOff && <Notice kind="info">{capOff}. <NavLink to="governance" opts={{ focus: "capability:covenant-intel" }}>AI Governance</NavLink></Notice>}
      {/* Each output table leads; the free-text input that feeds it is one click away. */}
      <div className="stack">
        <div>
          <div className="small muted">Extracted candidates</div>
          <DataTable id="ws-cov-extractions" minimal columns={extCols} rows={extractions.data ?? []} rowKey={(e) => String(e.id)}
            loading={extractions.loading} error={extractions.error} empty={<span className="muted">None yet.</span>} />
        </div>
        <Fold label="Show extract covenants from CP text">
          <div>
            <Field label="Covenant clauses (free text from the CP)">
              <textarea rows={4} value={clauseText} onChange={(e) => setClauseText(e.target.value)} placeholder="Paste the covenant clauses as they appear in the CP" />
            </Field>
            <GateButton allowed={!capOff && !!clauseText.trim()} reason={capOff} busy={act.busy}
              onClick={() => act.run(() => decision.covExtract(reference, clauseText, actor), { success: "Covenants extracted — review the extracted candidates", reload: extractions.reload })}>
              Extract covenants
            </GateButton>
          </div>
        </Fold>
      </div>
      <div className="stack mt-16">
        <div>
          <div className="small muted">Assessment vs deterministic recompute</div>
          <DataTable id="ws-cert-assessments" minimal columns={assessCols} rows={assessments.data ?? []} rowKey={(a) => String(a.id)}
            loading={assessments.loading} error={assessments.error} empty={<span className="muted">None yet.</span>} />
          {(assessments.data ?? []).some((a) => a.agreement === false) && (
            <Notice kind="warn" lane="det" laneLabel="DETERMINISTIC · ADVISORY">
              A borrower-reported status disagrees with the deterministic recompute — review it on <NavLink to="covenants" deal={reference}>Covenants</NavLink>.
            </Notice>
          )}
        </div>
        <Fold label="Show assess a compliance certificate">
          <div>
            <Field label="Compliance certificate (borrower-submitted)">
              <textarea rows={4} value={certText} onChange={(e) => setCertText(e.target.value)} placeholder="Paste the borrower's compliance certificate" />
            </Field>
            <GateButton allowed={!capOff && !!certText.trim()} reason={capOff} busy={act.busy}
              onClick={() => act.run(() => decision.certAssess(reference, certText, actor), { success: "Certificate assessed — review the assessment", reload: assessments.reload })}>
              Assess certificate
            </GateButton>
          </div>
        </Fold>
      </div>
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Card>
  );
}

/** A read-only summary of the deal's covenant schedules — the Covenants page owns the decisions. */
function CovenantScheduleSummary({ reference }: { reference: string }) {
  const list = useAsync<any[]>(() => covTracking.list(reference), [reference]);
  const cols: Col<any>[] = [
    { key: "metric", header: "Metric", render: (s) => <b>{s.metric}</b> },
    { key: "testFrequency", header: "Frequency" },
    { key: "currentDueDate", header: "Next due", render: (s) => fmt.date(s.currentDueDate), nowrap: true },
    { key: "status", header: "Status", render: (s) => <StatusChip status={s.status} /> },
    { key: "lastTestedAt", header: "Last tested", render: (s) => (s.lastTestedAt ? fmt.dateTime(s.lastTestedAt) : "—"), nowrap: true },
    { key: "open", header: "", sortable: false, filterable: false, csv: false, render: (s) => <NavLink to="covenants" deal={reference} opts={{ focus: `schedule:${s.id}` }}>Open</NavLink> },
  ];
  return (
    <Card title="Covenant schedules" sub="Testing schedules and their state. Waivers, extensions and their maker-checker decisions live on Covenants."
      right={<NavLink to="covenants" deal={reference} kind="chip">Covenants</NavLink>}>
      <DataTable id="ws-cov-schedules" minimal columns={cols} rows={list.data ?? []} rowKey={(s) => String(s.id)}
        loading={list.loading} error={list.error} empty={<span className="muted">No schedules yet — initialise them on Covenants.</span>} />
    </Card>
  );
}

/* ------------------------------------------------------------------ proposal */

function ProposalCard({ reference, deal, focused }: { reference: string; deal: any; focused?: boolean }) {
  const { actor } = useApp();
  const act = useAction();
  const latest = useMaybe<any>(() => decision.latestProposal(reference), [reference]);
  const formats = useAsync<any[]>(() => decision.proposalFormats(), []);
  const [picked, setPicked] = useState("");
  const list = formats.data ?? [];
  const segDefault = list.find((f) => f.segment && deal.segment && String(f.segment).toUpperCase() === String(deal.segment).toUpperCase())?.code || "STANDARD";
  const chosen = picked || segDefault;
  const options = list.length > 0 ? list.map((f) => ({ code: f.code, label: `${f.label || f.code}${f.code === segDefault ? " · default" : ""}` }))
    : [{ code: "STANDARD", label: "Standard universal CAM" }];
  const p = latest.data;
  return (
    <Card title="Credit proposal" sub="A committee memo grounded in this deal's data — every figure quoted from the engines, with section-to-source citations. A CAM format reshapes the layout, never the figures."
      right={<span className="row gap-6">
        <Select value={chosen} onChange={setPicked} options={options} ariaLabel="CAM format" />
        <Button busy={act.busy} onClick={() => act.run(() => decision.generateProposal(reference, actor, chosen), { success: "Proposal generated", reload: latest.reload })}>
          {p ? "Re-generate" : "Generate proposal"}
        </Button>
      </span>}>
      {formats.error && <DegradedNotice source="CAM formats" error={formats.error}>only the standard format is offered</DegradedNotice>}
      <AsyncState q={latest} what="the credit proposal" isEmpty={(x) => !x} empty={{ title: "No proposal yet", sub: "Generate one from this deal's figures of record." }}>
        {(x: any) => (
          <div className="stack">
            <div className="row">
              <Badge kind="neutral">v{x.version}</Badge>
              {x.format && <Badge kind="neutral">CAM · {x.format}</Badge>}
              <span className="small muted">Generated {fmt.dateTime(x.generatedAt)} by <span className="ref">{x.generatedBy}</span></span>
              <NavLink to="creditproposal" deal={reference} kind="chip">Credit Proposal</NavLink>
            </div>
            {/* The memo itself (and its badge) folded together; the Credit Proposal screen is its full view. */}
            <Fold label={`Show proposal v${x.version}`} forceOpen={!!focused}>
              <div className="row"><DeterministicBadge label="FIGURES QUOTED · DETERMINISTIC" /></div>
              <DocumentFrame html={x.html ?? ""} title={`Credit proposal ${reference} v${x.version}`} maxHeight={460} />
              {Object.keys(x.citations || {}).length > 0 && (
                <div>
                  <div className="small muted">Citations</div>
                  <ProposalCitations citations={x.citations} />
                </div>
              )}
            </Fold>
          </div>
        )}
      </AsyncState>
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Card>
  );
}

/* ------------------------------------------------------------------ RAROC tracking */

function RarocCard({ reference, deal }: { reference: string; deal: any }) {
  const { actor } = useApp();
  const act = useAction();
  const hist = useAsync<any[]>(() => portfolio.rarocHistory(reference), [reference]);
  const origin = (hist.data ?? []).find((h) => h.origination);
  const actuals = (hist.data ?? []).filter((h) => !h.origination);
  const cols: Col<any>[] = [
    { key: "periodLabel", header: "Period" },
    { key: "projectedRaroc", header: "RAROC · at origination", align: "right", render: (h) => fmt.pct(h.projectedRaroc, 2), value: (h) => h.projectedRaroc },
    { key: "actualRaroc", header: "RAROC · actual", align: "right", render: (h) => fmt.pct(h.actualRaroc, 2), value: (h) => h.actualRaroc },
    { key: "variance", header: "Δ", align: "right", render: (h) => fmt.pct(h.variance, 2), value: (h) => h.variance },
    { key: "absVariancePct", header: "|Δ| / at origination", align: "right", render: (h) => fmt.pct(h.absVariancePct, 1), value: (h) => h.absVariancePct },
  ];
  return (
    <Card title="RAROC · at origination vs actual" sub="Projected at booking, actual recomputed from realised conduct; the variance feeds model-fit governance."
      right={<span className="row gap-6">
        <DeterministicBadge label="RAROC · DETERMINISTIC" />
        <Button kind="subtle" busy={act.busy} onClick={() => act.run(() => portfolio.rarocSnapshot(reference, actor), { success: "RAROC at origination snapshotted", reload: hist.reload })}>Snapshot at origination</Button>
        <Button kind="ghost" busy={act.busy} onClick={() => act.run((v) => portfolio.rarocCompute(reference, str(v?.period), Number(v?.delta), actor), {
          confirm: {
            title: "Compute actual RAROC", confirmLabel: "Compute",
            fields: [
              { name: "period", label: "Period label", required: true, placeholder: "e.g. 2026Q3" },
              { name: "delta", label: `Realised provision Δ (${deal.currency})`, kind: "number", required: true },
            ],
          },
          success: "Actual RAROC computed", reload: hist.reload,
        })}>Compute actual…</Button>
      </span>}>
      {hist.error ? <Notice kind="err" title="Couldn't load the RAROC history">{hist.error}</Notice> : (
        <div className="stack">
          <div>
            {origin ? (
              <KeyValue keyPrefix="raroc-origin" items={[
                ["RAROC · at origination", <b>{fmt.pct(origin.projectedRaroc, 2)}</b>],
                ["Recommended rate", fmt.pct(origin.projectedRecommendedRate, 2)],
                ["Capital charge", fmt.money(origin.projectedCapitalCharge, deal.currency)],
              ]} />
            ) : <div className="muted">{hist.loading ? "Loading…" : "No snapshot at origination yet."}</div>}
          </div>
          <div>
            <DataTable id="ws-raroc-variance" minimal columns={cols} rows={actuals} rowKey={(h) => String(h.id)} loading={hist.loading}
              empty={<span className="muted">No actual observations yet.</span>} />
            <div className="small muted mt-4">The API publishes no materiality threshold, so no miss flag is shown.</div>
          </div>
        </div>
      )}
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Card>
  );
}

/* ------------------------------------------------------------------ book & monitor */

function BookCard({ reference, deal, decided, focusSignalId }: { reference: string; deal: any; decided: boolean; focusSignalId?: string }) {
  const { actor } = useApp();
  const act = useAction();
  const [ecl, setEcl] = useState<any>(null);
  const signals = useAsync<any[]>(() => portfolio.signals(reference), [reference]);
  // section:monitor:<signal id> — the linked EWS signal is the selected row.
  const focusMissing = !!focusSignalId && !signals.loading && !!signals.data && !signals.data.some((s) => String(s.id) === focusSignalId);
  const ccy = deal.currency;
  const sigCols: Col<any>[] = [
    { key: "signalType", header: "Signal", render: (s) => <span className="mono">{s.signalType}</span> },
    { key: "severity", header: "Severity", render: (s) => <StatusChip status={s.severity} /> },
    { key: "score", header: "Score", align: "right", render: (s) => fmt.num(s.score, 2), value: (s) => s.score },
    { key: "status", header: "State", render: (s) => <StatusChip status={s.status} /> },
    { key: "prose", header: "Rationale · proposed action", sortable: false, render: (s) => (
      <span className="stack gap-6"><ProvenanceBadge modelDrafted={undefined} /><span className="small">{s.rationale}</span>{s.proposedAction && <span className="small muted">{s.proposedAction}</span>}</span>) },
  ];
  return (
    <Card title="Book, provision & monitor" sub="ECL / IRAC provisioning and early-warning signals; staging and remediation are human-gated."
      right={<DeterministicBadge label="ECL · OF RECORD" />}>
      <div className="row">
        <GateButton allowed={decided} reason={decided ? null : "Record a decision before booking"} busy={act.busy}
          onClick={() => act.run((v) => portfolio.register(reference, Number(v?.dpd), actor), {
            confirm: {
              title: `Book the exposure for ${reference}?`, confirmLabel: "Book exposure",
              fields: [{ name: "dpd", label: "Days past due (conduct)", kind: "number", required: true, min: 0 }],
            },
            success: "Exposure booked",
          })}>Book exposure</GateButton>
        <Button kind="ghost" busy={act.busy} disabled={!decided} onClick={() => act.run(() => portfolio.ecl(reference, actor), {
          success: (r: any) => `ECL ${fmt.money(r?.reportedProvision, ccy)}`, onDone: setEcl,
        })}>Compute ECL</Button>
      </div>
      {ecl && (
        <KeyValue keyPrefix="ecl" items={[
          ["Stage", <StatusChip status={ecl.stage} />],
          ["ECL (IFRS 9)", fmt.money(ecl.ecl, ccy)],
          [`IRAC (${ecl.iracClass})`, fmt.money(ecl.iracProvision, ccy)],
          [`Reported (${ecl.reportedProvisionPolicy})`, <b>{fmt.money(ecl.reportedProvision, ccy)}</b>],
        ]} />
      )}
      <Panel title="Early-warning signals" right={<span className="row gap-6">
        <DeterministicBadge label="SEVERITY · SCORE · DETERMINISTIC" />
        <Button size="sm" kind="subtle" busy={act.busy} onClick={() => act.run(() => portfolio.scan(reference, actor), { success: (r: any) => `EWS scan ran — ${Array.isArray(r) ? r.length : 0} signal(s)`, reload: signals.reload })}>Run EWS scan</Button>
        <NavLink to="exceptions" deal={reference} kind="chip">Exceptions & Reminders</NavLink>
      </span>}>
        {focusMissing && <Notice kind="warn">Early-warning signal #{focusSignalId} not found on this deal.</Notice>}
        <DataTable id="ws-ews" minimal columns={sigCols} rows={signals.data ?? []} rowKey={(s) => String(s.id)} loading={signals.loading} error={signals.error}
          rowClassName={(s) => (focusSignalId && String(s.id) === focusSignalId ? "is-selected" : undefined)}
          empty={<span className="muted">No early-warning signal is recorded for this deal. A scan runs only when you ask for one.</span>} />
      </Panel>
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Card>
  );
}
