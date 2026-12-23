/**
 * PricingLab — the RAROC pricing of record, the goal-seek scenario optimiser beside it, and the
 * L1 / L2 concession-approval workflow.
 *
 * Governance (contract §3): the price of record is a DETERMINISTIC engine output and nothing on
 * this screen writes to it. The optimiser's scenario arithmetic and its choice of recommended
 * scenario are deterministic goal-seek; only the recommendation NARRATIVE can be model-drafted,
 * and it carries the run's own `llmDrafted` flag. Concessions are proposed by a human, routed to
 * an authority tier by the engine (size + hurdle breach), and decided by one or two OTHER humans
 * (proposer ≠ approver, L1 ≠ L2 — server-enforced; the GateButtons only pre-check it).
 *
 * Accepting the price of record (owner decision D-L2 (d)): a named person — an RM or a credit officer
 * (`pricing-accept`) — accepts the CURRENT pricing row once no concession on the deal is pending. It records who and
 * when on that row and moves no figure; a re-price strikes a new, unaccepted row. The workflow's PRICING stage
 * closes on this act.
 */
import { useEffect, useState, type ReactNode } from "react";
import { risk, optimiser, config, peers, fmt } from "../api";
import { useApp } from "../app-context";
import { authorityLabel, sameActor, sodReason } from "../authz";
import type { AsyncResult } from "../ui";
import {
  Badge, Button, Card, Col, DataTable, DegradedNotice, DeterministicBadge, EmptyState, ErrorState, Field, Fold,
  GateButton, GovFlow, GovSplit, HumanBadge, KeyValue, LoadingState, NavLink, Notice, PageHeader,
  Panel, ProvenanceBadge, RefusalNotice, RequireDeal, Stat, StatGrid, StatusChip, Unchanged, useAction,
  ValueView, formatScalar, humanizeKey, useAiCapability, useAsync, useFocus,
} from "../ui";
import { FtpSentence } from "./engine-trace";
import { PeerBenchmark } from "../PeerBenchmark";
import { IslamicContractPanel } from "./IslamicContractPanel";
import { RepaymentSimulatorFold } from "./RepaymentSimulator";

interface PricingException {
  id: number;
  applicationReference: string;
  recommendedRate: number;
  proposedRate: number;
  concessionBps: number;
  proposedRaroc: number;
  hurdleRaroc: number;
  belowHurdle: boolean;
  ead: number;
  requiredAuthority: "RELATIONSHIP_HEAD" | "CREDIT_OFFICER" | "CREDIT_HEAD" | "CREDIT_COMMITTEE" | "NONE";
  requiredLevels: 0 | 1 | 2;
  status: "PENDING_L1" | "PENDING_L2" | "APPROVED" | "REJECTED";
  reason: string;
  proposedBy: string;
  approverL1?: string | null;
  approverL2?: string | null;
  decisionComment?: string | null;
  breakdown: Record<string, unknown>;
}

interface OptimiserForm {
  targetRaroc: string;
  rateCap: string;
  feeBpsCap: string;
  maxCollateralCover: string;
}

interface Scenario {
  name: string;
  rate: number;
  feeBps: number;
  lgdAfterCollateral: number;
  raroc: number;
  meetsTarget: boolean;
  constraintHit?: string;
  breakdown: Record<string, any>;
}

interface OptimisationResult {
  applicationReference: string;
  baselineRate: number;
  baselineRaroc: number;
  targetRaroc: number;
  hurdleRaroc: number;
  achievable: boolean;
  recommended: Scenario;
  scenarios: Scenario[];
  advisory: boolean;
  /**
   * This run's own observation of whether a model drafted the recommendation NARRATIVE
   * (`recommended.breakdown.recommendationNarrative`) — the same flag the PRICING_OPTIMISED audit
   * stamp follows. Every rate, fee, LGD and RAROC in every scenario, and the choice of recommended
   * scenario, are deterministic goal-seek arithmetic on both branches.
   */
  llmDrafted: boolean;
}

/** Goal-seek constraint presets. These are optimiser SEARCH bounds, not figures of record. */
const PRESET_STRETCH: OptimiserForm = { targetRaroc: "20", rateCap: "15", feeBpsCap: "200", maxCollateralCover: "50" };
const PRESET_CONSERVATIVE: OptimiserForm = { targetRaroc: "17", rateCap: "12", feeBpsCap: "100", maxCollateralCover: "30" };

const OPTIMISER_OFF = "AI capability pricing-optimiser is switched off — see AI Governance";
const EXCEPTION_OFF = "AI capability pricing-exception is switched off — see AI Governance";

/**
 * The optimiser scenario breakdown (PricingOptimiser.compute), key by key: its label and how to read
 * the value. In the optimiser `costOfFunds` and `opex` are AMOUNTS (they are subtracted from income),
 * unlike the pricing engine's cost-of-funds rate.
 */
const BREAKDOWN: Record<string, { label: string; kind: "pct" | "money" | "bps" | "text" }> = {
  pd: { label: "PD", kind: "pct" },
  lgd: { label: "LGD", kind: "pct" },
  lgdAfterCollateral: { label: "LGD after collateral", kind: "pct" },
  ead: { label: "EAD", kind: "money" },
  expectedLoss: { label: "Expected loss", kind: "money" },
  capitalCharge: { label: "Capital charge", kind: "money" },
  costOfFunds: { label: "Cost of funds", kind: "money" },
  ftp: { label: "FTP", kind: "text" },
  opex: { label: "Opex", kind: "money" },
  rate: { label: "Rate", kind: "pct" },
  feeBps: { label: "Fee", kind: "bps" },
  feeIncome: { label: "Fee income", kind: "money" },
  interestIncome: { label: "Interest income", kind: "money" },
  totalIncome: { label: "Total income", kind: "money" },
  raroc: { label: "RAROC", kind: "pct" },
  llmModel: { label: "Narrative drafted by", kind: "text" },
};
const breakdownLabel = (k: string) => BREAKDOWN[k]?.label ?? humanizeKey(k);

/** A scenario-breakdown value, formatted by what the key names; an object never reads 'k: [object Object]'. */
function breakdownValue(k: string, v: unknown, ccy?: string): ReactNode {
  if (v === null || v === undefined || v === "") return <span className="muted">—</span>;
  if (k === "ftp") return <FtpSentence ftp={v} />;
  if (typeof v === "object") return <ValueView value={v} k={k} />;
  const kind = BREAKDOWN[k]?.kind;
  if (typeof v === "number") {
    if (kind === "pct") return <span className="num">{fmt.pct(v)}</span>;
    if (kind === "money") return <span className="num" title={fmt.moneyFull(v, ccy ?? "").trim()}>{fmt.money(v, ccy)}</span>;
    if (kind === "bps") return <span className="num">{formatScalar(v)} bps</span>;
  }
  return <span>{formatScalar(v, k)}</span>;
}

export default function PricingLab() {
  const ctx = useApp();
  // Focus `exception:<id>` (contract §2.6). A pending exception of ANOTHER deal moves the active
  // deal to it first; focus then wins over the default view of the list.
  const focusExc = useFocus("exception");
  const [lookupError, setLookupError] = useState<string | null>(null);
  useEffect(() => {
    if (!focusExc) return;
    let alive = true;
    optimiser.pendingExceptions()
      .then((rows: PricingException[]) => {
        if (!alive) return;
        const hit = rows.find((r) => String(r.id) === focusExc);
        if (hit?.applicationReference && hit.applicationReference !== ctx.ref) ctx.setDeal(hit.applicationReference);
      })
      .catch((e: any) => { if (alive) setLookupError(String(e?.message ?? e)); });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusExc]);

  return (
    <div className="grid">
      <PageHeader context="deal" lanes={["ai", "human", "det"]} aiCapability="pricing-optimiser"
        laneLabels={{ human: "CONCESSIONS · L1 → L2", det: "RAROC ENGINE · OF RECORD" }}
        actions={<NavLink to="creditproposal" kind="chip">Credit Proposal →</NavLink>} />
      {lookupError && focusExc && (
        <DegradedNotice source="Pending concession queue" error={lookupError}>
          exception {focusExc} could not be located on another deal
        </DegradedNotice>
      )}
      <RequireDeal sub="Choose a deal in the Deal picker above to see its pricing of record, run the optimiser and decide concessions.">
        {(ref, deal) => <PricingBody key={ref} dealRef={ref} deal={deal} focusExc={focusExc} />}
      </RequireDeal>
    </div>
  );
}

function PricingBody({ dealRef, deal, focusExc }: { dealRef: string; deal: any; focusExc?: string }) {
  const summaryQ = useAsync(() => risk.summary(dealRef), [dealRef]);
  // One concession list for the page: the acceptance gate (a pending concession blocks it) and the concession card
  // read the same rows, so deciding a concession lifts the gate without a second read.
  const exceptionsQ = useAsync<PricingException[]>(() => optimiser.listExceptions(dealRef), [dealRef]);
  const sum = summaryQ.data;
  const pricing = sum?.pricing ?? null;
  const ccy: string | undefined = deal?.currency || undefined;

  if (summaryQ.loading && !sum) return <LoadingState label="Loading pricing of record" />;
  if (summaryQ.error) {
    return <ErrorState what="the pricing of record" error={summaryQ.error} status={summaryQ.errorStatus} onRetry={summaryQ.reload} />;
  }
  return (
    <>
      {pricing ? (
        <PricingOfRecord pricing={pricing} deal={deal} ccy={ccy} dealRef={dealRef} exceptionsQ={exceptionsQ}
          reload={summaryQ.reload} />
      ) : (
        <Card title="Pricing of record">
          <EmptyState glyph="◎" title={`${dealRef} is not priced yet`}
            sub="The RAROC price of record is struck by the deterministic engine after rating and capital. Price the deal in Risk Lab; it then appears here beside the optimiser."
            action={<NavLink to="risklab" kind="button" opts={{ focus: "tab:capital" }}>Open Risk Lab →</NavLink>} />
          <HurdleConfig deal={deal} />
        </Card>
      )}
      {pricing?.detail?.islamic && <IslamicContractPanel block={pricing.detail.islamic} />}
      {pricing && <TwoApproaches pricing={pricing} dealRef={dealRef} deal={deal} sum={sum} />}
      <OptimiserCard dealRef={dealRef} pricing={pricing} ccy={ccy} />
      <Concessions dealRef={dealRef} focusExc={focusExc} exceptionsQ={exceptionsQ} />
      <RepaymentSimulatorFold dealRef={dealRef} />
    </>
  );
}

/**
 * The authoritative price — a deterministic engine output; nothing on this screen writes to it. Its supporting
 * detail (the per-facility prices that roll up to it, the PRICING pack the hurdle is read from) sits behind folds.
 */
function PricingOfRecord({ pricing, deal, ccy, dealRef, exceptionsQ, reload }: {
  pricing: any; deal: any; ccy?: string; dealRef: string; exceptionsQ: AsyncResult<PricingException[]>; reload: () => void;
}) {
  return (
    <Card title="Pricing of record"
      right={<span className="gov-chips"><DeterministicBadge label="OF RECORD" /><Unchanged label="PRICING OF RECORD · PRESERVED" /></span>}>
      <StatGrid>
        <Stat label="Recommended rate" value={fmt.pct(pricing.recommendedRate)} />
        <Stat label="RAROC" value={fmt.pct(pricing.raroc)} tone={pricing.belowHurdle ? "bad" : "ok"} />
        <Stat label="Hurdle RAROC" value={fmt.pct(pricing.hurdleRaroc)} />
      </StatGrid>
      <div className="row mt-8">
        <span className="muted small">vs hurdle</span>
        <StatusChip status={pricing.belowHurdle ? "BELOW_HURDLE" : "MEETS_HURDLE"} />
        {pricing.belowHurdle && (
          <span className="small">A rate below the hurdle needs an approved concession (see Pricing exceptions below).</span>
        )}
      </div>
      <PriceAcceptance pricing={pricing} dealRef={dealRef} exceptionsQ={exceptionsQ} reload={reload} />
      <PerFacility pricing={pricing} ccy={ccy} />
      <HurdleConfig deal={deal} />
    </Card>
  );
}

// The roles risk-service's pricing-accept action allows (ProtectedAction.PRICING_ACCEPT). The server decides; this
// only shows the reason before the click.
const PRICING_ACCEPT_ROLES = new Set(["RM", "CREDIT_OFFICER"]);
const PENDING_CONCESSION = new Set(["PENDING_L1", "PENDING_L2"]);

/**
 * Accept the price of record (D-L2 (d)): a named RM or credit officer accepts THIS pricing row once no concession on
 * the deal is pending. It records the acceptance on the row (who, when) and changes no figure; a re-price strikes a
 * new, unaccepted price. Shows who accepted once it is done.
 */
function PriceAcceptance({ pricing, dealRef, exceptionsQ, reload }: {
  pricing: any; dealRef: string; exceptionsQ: AsyncResult<PricingException[]>; reload: () => void;
}) {
  const { actor, roles } = useApp();
  const act = useAction();
  if (pricing.acceptedBy) {
    return (
      <div className="row mt-8" data-acceptance="accepted">
        <HumanBadge label="PRICE ACCEPTED" />
        <StatusChip status="ACCEPTED" />
        <span className="small">
          Pricing <span className="ref">#{pricing.id}</span> accepted by <span className="ref">{pricing.acceptedBy}</span>
          {pricing.acceptedAt ? <> on {fmt.dateTime(pricing.acceptedAt)}</> : null}. A re-price strikes a new price, which is accepted afresh.
        </span>
      </div>
    );
  }
  const pending = (exceptionsQ.data ?? []).filter((e) => PENDING_CONCESSION.has(e.status));
  const heldNone = roles.length > 0 && !roles.some((r) => PRICING_ACCEPT_ROLES.has(String(r).toUpperCase()));
  const reason = heldNone
    ? `Accepting the price of record needs RM or CREDIT OFFICER (pricing-accept); you (${actor}) hold ${roles.join(", ")}`
    : exceptionsQ.loading && !exceptionsQ.data ? "Reading the concessions on this deal…"
    : exceptionsQ.error ? `The concessions on this deal cannot be read (${exceptionsQ.error}), so the acceptance could be refused`
    : pending.length > 0
      ? `Concession ${pending.map((e) => `#${e.id} (${e.status.replace("_", " ")})`).join(", ")} is still pending — it is approved or rejected before the price of record is accepted`
    : null;
  return (
    <div className="stack mt-8" data-acceptance="open">
      <div className="row gap-6">
        <StatusChip status="AWAITING" label="AWAITING ACCEPTANCE" />
        <span className="muted small">
          A named RM or credit officer accepts this price of record. Accepting records who and when; no figure changes.
        </span>
      </div>
      <div className="row">
        <GateButton allowed={!reason} reason={reason} busy={act.busy}
          consequence={<>your acceptance of pricing #{pricing.id} — rate {fmt.pct(pricing.recommendedRate)}, RAROC {fmt.pct(pricing.raroc)} — as the price of record, in your name. No figure changes; a re-price strikes a new price that is accepted afresh</>}
          nextOwner="the credit proposal is generated and signed off, then the deal is routed for its credit decision"
          onClick={() => act.run(() => risk.acceptPricing(dealRef, pricing.id, actor), {
            confirm: {
              title: `Accept pricing #${pricing.id} as the price of record?`,
              body: <>Recommended rate {fmt.pct(pricing.recommendedRate)}, RAROC {fmt.pct(pricing.raroc)} against a hurdle of {fmt.pct(pricing.hurdleRaroc)}{pricing.belowHurdle ? " (below hurdle)" : ""}.</>,
              confirmLabel: "Accept price",
            },
            success: `Pricing #${pricing.id} accepted as the price of record`,
            reload,
          })}>Accept price of record</GateButton>
      </div>
      {act.refusal && <RefusalNotice message={act.refusal} kind={act.refusalKind ?? undefined} />}
    </div>
  );
}

/**
 * The peer / benchmark price beside the deterministic RAROC price of record above — shown, never blended (the
 * RAROC-based rate is the Recommended rate of record, so it is not repeated here). The booked-peer cohort
 * benchmark (PeerBenchmark carries its own "PEER VIEW · DETERMINISTIC · ADVISORY" chip) sits behind a fold.
 */
function TwoApproaches({ pricing, dealRef, deal, sum }: { pricing: any; dealRef: string; deal: any; sum: any }) {
  const peer = pricing?.detail?.peer ?? null;
  return (
    <Card title="Recommended price — two approaches"
      sub="The peer/benchmark price beside the RAROC-based rate of record above. Both are shown; they are never silently blended — a human weighs them."
      right={<DeterministicBadge label="RAROC · DETERMINISTIC" />}>
      <StatGrid>
        <Stat label="Peer / benchmark rate" value={peer?.available ? fmt.pct(peer.peerRate) : "—"} />
        <Stat label="RAROC − peer"
          value={peer?.available ? `${peer.rarocMinusPeerBps >= 0 ? "+" : ""}${peer.rarocMinusPeerBps} bps` : "n/a"}
          tone={peer?.available ? (peer.rarocMinusPeerBps >= 0 ? "ok" : "warn") : undefined} />
      </StatGrid>
      {peer?.available ? (
        <div className="small muted mt-8">
          Peer source: {peer.source || "—"} · matched key <span className="ref">{peer.matchedKey}</span> ·
          basis {peer.basis === "ALL_IN_RATE" ? "all-in rate" : "spread over cost of funds"}.
          {" "}Peer view is advisory; the RAROC price is the deterministic figure of record.
        </div>
      ) : (
        <div className="small muted mt-8">
          No PEER_PRICING benchmark configured for this segment/grade/product — showing the RAROC price only.
        </div>
      )}
      <PeerCard dealRef={dealRef} deal={deal} sum={sum} />
    </Card>
  );
}

/** Peer-cohort benchmark — PeerBenchmark carries its own "PEER VIEW · DETERMINISTIC · ADVISORY" chip. */
function PeerCard({ dealRef, deal, sum }: { dealRef: string; deal: any; sum: any }) {
  const segment: string = deal?.segment ?? "";
  const rating = sum?.rating ?? null;
  const capital = sum?.capital ?? null;
  const pricing = sum?.pricing ?? null;
  const peersKey = [dealRef, segment, rating?.finalGrade ?? "", rating?.pd ?? "", capital?.ead ?? "",
    capital?.rwa ?? "", pricing?.raroc ?? "", pricing?.recommendedRate ?? ""].join(":");
  const loadPeers = () => peers.adhoc({
    segment, sector: deal?.sector, grade: rating?.finalGrade, pd: rating?.pd, lgd: rating?.lgd,
    ead: capital?.ead, rwa: capital?.rwa, raroc: pricing?.raroc, rate: pricing?.recommendedRate, excludeRef: dealRef,
  });
  return (
    <Fold label="Show the peer comparison — RAROC & priced rate">
      <p className="muted small mb-0">
        How this deal's RAROC and priced rate sit against comparable booked exposures. Context, never the pricing of record.
      </p>
      {segment ? (
        <PeerBenchmark key={peersKey} load={loadPeers} only={["raroc", "rate"]} />
      ) : (
        <EmptyState glyph="◴" title="Segment unavailable"
          sub="The peer cohort is keyed on the deal's segment. Once the deal carries a segment, the benchmark appears here." />
      )}
    </Fold>
  );
}

function PerFacility({ pricing, ccy }: { pricing: any; ccy?: string }) {
  const rows: any[] = pricing?.detail?.perFacility ?? [];
  if (rows.length === 0) return null;
  const money = (v: number) => (ccy ? fmt.money(v, ccy) : fmt.num(v, 0));
  const cols: Col<any>[] = [
    { key: "facilityReference", header: "Facility", nowrap: true,
      render: (f) => <><span className="ref">{f.facilityReference}</span>{f.primary && <span className="muted small"> · primary</span>}</> },
    { key: "facilityType", header: "Type" },
    { key: "ead", header: "EAD", align: "right", nowrap: true, render: (f) => money(f.ead) },
    { key: "rwa", header: "RWA", align: "right", nowrap: true, render: (f) => money(f.rwa) },
    { key: "recommendedRate", header: "Recommended rate", align: "right", render: (f) => fmt.pct(f.recommendedRate) },
    { key: "raroc", header: "RAROC", align: "right", render: (f) => fmt.pct(f.raroc) },
    { key: "hurdleRaroc", header: "Hurdle", align: "right", render: (f) => fmt.pct(f.hurdleRaroc) },
    { key: "belowHurdle", header: "vs hurdle", value: (f) => (f.belowHurdle ? 1 : 0),
      render: (f) => <StatusChip status={f.belowHurdle ? "BELOW_HURDLE" : "MEETS_HURDLE"} /> },
  ];
  return (
    <Fold label="Show per-facility pricing" count={rows.length}>
      <div className="row gap-6">
        <DeterministicBadge label="PER-FACILITY · DETERMINISTIC" />
        <span className="muted small">
          Each proposed facility priced on its own deterministic EAD + RWA and term-structured funding. The deal aggregate above is the pricing of record.
        </span>
      </div>
      <DataTable minimal id="pricing-per-facility" columns={cols} rows={rows} rowKey={(f) => String(f.facilityReference)} />
    </Fold>
  );
}

/** The configured hurdle, read live from the PRICING rule pack (edited under dual sign-off in Rule Packs). */
function HurdleConfig({ deal }: { deal: any }) {
  const jurisdiction: string = deal?.jurisdiction ?? "";
  const segment: string = deal?.segment ?? "";
  const packQ = useAsync(() => (jurisdiction ? config.pack(jurisdiction, "PRICING") : Promise.resolve(null)), [jurisdiction]);
  const pack = packQ.data;
  const overrides: Record<string, number> = pack?.payload?.hurdle_raroc_overrides ?? {};
  const flat: number | undefined = pack?.payload?.hurdle_raroc;
  const segOverride = segment && overrides[segment] != null ? overrides[segment] : undefined;
  const resolved = segOverride ?? flat;
  const overrideRows = Object.entries(overrides).map(([seg, v]) => ({ seg, v: Number(v) }));
  return (
    // A PRICING pack that cannot be read opens the fold, so the degraded notice is never hidden behind it.
    <Fold label="Show the hurdle configuration" defaultOpen={!!packQ.error}>
      <div className="row gap-6">
        <HumanBadge label="DUAL SIGN-OFF" />
        <span className="muted small">
          The RAROC hurdle is read from the PRICING rule pack — never hard-coded. It is authored and signed off in Rule Packs; this panel shows the active value where pricing is decided.
        </span>
      </div>
      {!jurisdiction ? (
        <Notice kind="warn">This deal states no jurisdiction, so no PRICING pack can be resolved.</Notice>
      ) : packQ.loading && !pack ? (
        <LoadingState label="Loading the PRICING pack" rows={1} />
      ) : packQ.error ? (
        <DegradedNotice source={`PRICING rule pack (${jurisdiction})`} error={packQ.error}>the configured hurdle is not shown</DegradedNotice>
      ) : !pack ? (
        <Notice kind="warn">No active PRICING pack for {jurisdiction}.</Notice>
      ) : (
        <>
          <StatGrid>
            <Stat label="Flat hurdle RAROC" value={flat != null ? fmt.pct(flat) : "—"} />
            <Stat label={`Applies to ${segment || "this deal"}`} value={resolved != null ? fmt.pct(resolved) : "—"} />
            <Stat label="Per-segment override" value={segOverride != null ? fmt.pct(segOverride) : "none"} />
          </StatGrid>
          {overrideRows.length > 0 && (
            <div className="mt-8">
              <DataTable minimal id="pricing-hurdle-overrides" rows={overrideRows} rowKey={(r) => r.seg}
                columns={[
                  { key: "seg", header: "Segment", render: (r) => <span className="ref">{r.seg}</span> },
                  { key: "v", header: "Hurdle override", align: "right", render: (r) => fmt.pct(r.v) },
                ]} />
            </div>
          )}
          <div className="small muted mt-8">
            Source: rule pack <span className="ref">{pack.code} v{pack.version}</span> · type PRICING · {jurisdiction}.
            {" "}Changes are made under dual sign-off in <NavLink to="rulepacks">Jurisdictions &amp; Rule Packs</NavLink> and flow straight into the RAROC price.
          </div>
        </>
      )}
    </Fold>
  );
}

/** The goal-seek optimiser; its result renders directly under the Optimise action. */
function OptimiserCard({ dealRef, pricing, ccy }: { dealRef: string; pricing: any; ccy?: string }) {
  const { actor } = useApp();
  const enabled = useAiCapability("pricing-optimiser");
  const { run, busy, refusal } = useAction();
  const [form, setForm] = useState<OptimiserForm>(PRESET_STRETCH);
  const [result, setResult] = useState<OptimisationResult | null>(null);
  // Each run renders a fresh result (its breakdown fold starts closed again).
  const [runNo, setRunNo] = useState(0);
  const setField = (key: keyof OptimiserForm) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setForm((f) => ({ ...f, [key]: e.target.value }));

  const optimise = () => run(
    () => optimiser.optimise(dealRef, {
      targetRaroc: Number(form.targetRaroc) / 100,
      rateCap: Number(form.rateCap) / 100,
      feeBpsCap: Number(form.feeBpsCap),
      maxCollateralCover: Number(form.maxCollateralCover) / 100,
    }, actor) as Promise<OptimisationResult>,
    {
      success: (r) => `Optimised — recommended scenario "${r.recommended.name}" at RAROC ${fmt.pct(r.recommended.raroc)}`,
      onDone: (r) => { setResult(r); setRunNo((n) => n + 1); },
    },
  );
  const formInvalid = Object.values(form).some((v) => v.trim() === "" || !Number.isFinite(Number(v)));

  return (
    <Card title="Scenario optimiser"
      sub="Goal-seek rate, fee and collateral mixes toward a target RAROC."
      right={<DeterministicBadge label="GOAL-SEEK · DETERMINISTIC · ADVISORY" />}>
      <div className="btnrow">
        <Button kind="ghost" size="sm" onClick={() => setForm(PRESET_STRETCH)}>Stretch (20%)</Button>
        <Button kind="ghost" size="sm" onClick={() => setForm(PRESET_CONSERVATIVE)}>Conservative (17%)</Button>
      </div>
      <div className="form-grid mt-8">
        <Field label="Target RAROC (%)"><input type="number" value={form.targetRaroc} onChange={setField("targetRaroc")} /></Field>
        <Field label="Rate cap (%)"><input type="number" value={form.rateCap} onChange={setField("rateCap")} /></Field>
        <Field label="Fee cap (bps)"><input type="number" value={form.feeBpsCap} onChange={setField("feeBpsCap")} /></Field>
        <Field label="Max collateral cover (%)"><input type="number" value={form.maxCollateralCover} onChange={setField("maxCollateralCover")} /></Field>
      </div>
      <div className="btnrow mt-8">
        <GateButton allowed={enabled} reason={OPTIMISER_OFF} onClick={optimise} busy={busy} disabled={formInvalid}>Optimise</GateButton>
        {!enabled && <NavLink to="governance" opts={{ focus: "capability:pricing-optimiser" }}>AI Governance →</NavLink>}
      </div>
      {refusal && <div className="mt-8"><RefusalNotice message={refusal} /></div>}
      {result && <OptimiserResult key={runNo} result={result} pricing={pricing} ccy={ccy} />}
    </Card>
  );
}

function OptimiserResult({ result, pricing, ccy }: { result: OptimisationResult; pricing: any; ccy?: string }) {
  const narrative = result.recommended.breakdown?.recommendationNarrative;
  const scenarioCols: Col<Scenario>[] = [
    { key: "name", header: "Scenario", nowrap: true,
      render: (s) => s.name === result.recommended.name
        ? <span className="row gap-6"><span className="ref">{s.name}</span><Badge kind="info">RECOMMENDED</Badge></span>
        : <span className="ref">{s.name}</span> },
    { key: "rate", header: "Rate", align: "right", render: (s) => fmt.pct(s.rate) },
    { key: "feeBps", header: "Fee (bps)", align: "right" },
    { key: "lgdAfterCollateral", header: "LGD after coll.", align: "right", render: (s) => fmt.pct(s.lgdAfterCollateral) },
    { key: "raroc", header: "RAROC", align: "right", render: (s) => fmt.pct(s.raroc) },
    // A goal-seek outcome, not a workflow status: label + tone given explicitly.
    { key: "meetsTarget", header: "Meets target", value: (s) => (s.meetsTarget ? 1 : 0),
      render: (s) => <StatusChip label={s.meetsTarget ? "YES" : "NO"} tone={s.meetsTarget ? "ok" : "warn"} /> },
    { key: "constraintHit", header: "Constraint", render: (s) => s.constraintHit ? <span className="small muted">{s.constraintHit}</span> : "" },
  ];
  const breakdown = Object.entries(result.recommended.breakdown ?? {}).filter(([k]) => k !== "recommendationNarrative");
  return (
    <div className="stack mt-12">
      <GovSplit
        advisoryLabel="Optimiser recommendation"
        advisoryLane="det"
        advisory={
          <div className="stack gap-6">
            <div className="row gap-6">
              <Badge kind="info">{result.recommended.name}</Badge>
              <StatusChip label={result.achievable ? "TARGET ACHIEVABLE" : "TARGET NOT ACHIEVABLE"} tone={result.achievable ? "ok" : "warn"} />
            </div>
            <KeyValue items={[
              ["Recommended RAROC", <span className="num">{fmt.pct(result.recommended.raroc)}</span>],
              ["Rate · fee", <span className="num">{fmt.pct(result.recommended.rate)} · {result.recommended.feeBps} bps</span>],
              ["Target · hurdle", <span className="num">{fmt.pct(result.targetRaroc)} · {fmt.pct(result.hurdleRaroc)}</span>],
              ...(result.recommended.constraintHit ? [["Constraint hit", result.recommended.constraintHit] as [string, string]] : []),
            ]} />
          </div>
        }
        authLabel="Pricing of record"
        auth={pricing ? (
          <KeyValue items={[
            ["Recommended rate", <span className="num">{fmt.pct(pricing.recommendedRate)}</span>],
            ["RAROC", <span className="num">{fmt.pct(pricing.raroc)}</span>],
          ]} />
        ) : <span className="muted">Not priced yet — the optimiser ran against the engine's baseline.</span>}
        authBadgeLabel="OF RECORD"
        unchangedLabel="PRICING OF RECORD · PRESERVED"
      />
      <Panel title="Recommendation narrative"
        right={<ProvenanceBadge modelDrafted={result.llmDrafted}
          aiLabel="AI RATIONALE · ADVISORY" engineLabel="NO NARRATIVE · NO MODEL CALLED" />}>
        {narrative
          ? <p className="mb-0">{String(narrative)}</p>
          : <span className="muted small">No narrative was drafted for this run. The recommendation is the goal-seek result above.</span>}
      </Panel>
      <Panel title="Scenarios" right={<DeterministicBadge label="DETERMINISTIC · ADVISORY" />}>
        <DataTable minimal id="pricing-scenarios" columns={scenarioCols} rows={result.scenarios} rowKey={(s) => s.name}
          rowClassName={(s) => (s.name === result.recommended.name ? "is-selected" : undefined)} />
      </Panel>
      <Fold label="Show the recommended scenario breakdown" count={breakdown.length}>
        {breakdown.length > 0
          ? <KeyValue items={breakdown.map(([k, v]): [ReactNode, ReactNode] => [<span title={k}>{breakdownLabel(k)}</span>, breakdownValue(k, v, ccy)])} />
          : <span className="muted small">The optimiser returned no breakdown for this scenario.</span>}
      </Fold>
    </div>
  );
}

/** Concessions: an RM proposes; the engine routes the authority tier; one or two OTHER humans decide. */
function Concessions({ dealRef, focusExc, exceptionsQ }: {
  dealRef: string; focusExc?: string; exceptionsQ: AsyncResult<PricingException[]>;
}) {
  const { actor } = useApp();
  const canPropose = useAiCapability("pricing-exception");
  const rows = exceptionsQ.data ?? [];
  const { run, busy, refusal } = useAction();
  const [rate, setRate] = useState("");
  const [reason, setReason] = useState("");

  const rateNum = Number(rate);
  const rateErr = rate.trim() === "" ? null : (!Number.isFinite(rateNum) || rateNum <= 0 ? "Enter a positive rate in %." : null);

  const propose = () => run(
    () => optimiser.proposeException(dealRef, { proposedRate: rateNum / 100, reason: reason.trim() }, actor),
    {
      success: "Concession proposed — routed to its authority tier for approval",
      reload: exceptionsQ.reload,
      onDone: () => { setRate(""); setReason(""); },
    },
  );

  const decide = (exc: PricingException, approve: boolean) => run(
    (input) => optimiser.decideException(exc.id, { approve, comment: String(input?.comment ?? "").trim() }, actor),
    {
      confirm: approve ? {
        title: `Approve concession at ${exc.status === "PENDING_L2" ? "L2" : "L1"}?`,
        body: <>Proposed rate {fmt.pct(exc.proposedRate)} ({exc.concessionBps} bps) by <b>{exc.proposedBy}</b>.
          The pricing of record is not changed by this decision.</>,
        confirmLabel: "Approve",
        fields: [{ name: "comment", label: "Approval note (optional)", kind: "textarea" }],
      } : {
        title: "Reject concession?", tone: "danger", confirmLabel: "Reject",
        body: <>Proposed rate {fmt.pct(exc.proposedRate)} by <b>{exc.proposedBy}</b>.</>,
        fields: [{ name: "comment", label: "Reason for rejection", kind: "textarea", required: true }],
      },
      success: approve ? "Concession approved at this level" : "Concession rejected",
      reload: exceptionsQ.reload,
    },
  );

  const gateFor = (exc: PricingException): string | null =>
    exc.status === "PENDING_L2"
      ? sodReason(actor, { maker: exc.proposedBy, checker: exc.approverL1, rule: "PROPOSER ≠ APPROVER · L1 ≠ L2", makerRole: "proposer" })
      : sodReason(actor, { maker: exc.proposedBy, rule: "PROPOSER ≠ APPROVER", makerRole: "proposer" });

  const focusedMissing = !!focusExc && !exceptionsQ.loading && !exceptionsQ.error && !rows.some((r) => String(r.id) === focusExc);
  const anyApproved = rows.some((r) => r.status === "APPROVED");

  const cols: Col<PricingException>[] = [
    { key: "id", header: "#", align: "right", render: (e) => <span className="ref">{e.id}</span> },
    { key: "proposedRate", header: "Proposed rate", align: "right", render: (e) => fmt.pct(e.proposedRate) },
    { key: "concessionBps", header: "Concession", align: "right", nowrap: true, render: (e) => `${e.concessionBps} bps` },
    { key: "proposedRaroc", header: "Proposed RAROC", align: "right", render: (e) => fmt.pct(e.proposedRaroc) },
    { key: "belowHurdle", header: "vs hurdle", value: (e) => (e.belowHurdle ? 1 : 0),
      render: (e) => <StatusChip status={e.belowHurdle ? "BELOW_HURDLE" : "MEETS_HURDLE"} /> },
    { key: "requiredAuthority", header: "Required authority",
      render: (e) => <span className="nowrap">{authorityLabel(e.requiredAuthority)}{e.requiredLevels > 0 ? ` · ${e.requiredLevels} level${e.requiredLevels > 1 ? "s" : ""}` : ""}</span> },
    { key: "status", header: "Status", render: (e) => <StatusChip status={e.status} /> },
    { key: "proposedBy", header: "Proposed by", render: (e) => <span className="ref">{e.proposedBy}</span> },
    { key: "action", header: "Decision", sortable: false, filterable: false, csv: false,
      render: (e) => {
        if (e.status === "PENDING_L1" || e.status === "PENDING_L2") {
          const blocked = gateFor(e);
          return (
            <div className="row gap-6">
              <GateButton size="sm" allowed={!blocked} reason={blocked} busy={busy} onClick={() => decide(e, true)}>Approve</GateButton>
              {!blocked && <Button size="sm" kind="danger" busy={busy} onClick={() => decide(e, false)}>Reject</Button>}
            </div>
          );
        }
        return (
          <span className="small">
            {e.approverL1 && <>L1 <span className="ref">{e.approverL1}</span></>}
            {e.approverL2 && <> · L2 <span className="ref">{e.approverL2}</span></>}
            {e.decisionComment && <span className="muted"> — {e.decisionComment}</span>}
          </span>
        );
      } },
  ];

  return (
    <Card title="Pricing exceptions / concessions"
      sub="An RM proposes a rate below the recommended rate; one or two other humans decide it."
      right={<HumanBadge label="MAKER-CHECKER" />}>
      <GovFlow lane="det" ai="ENGINE ROUTES BY SIZE + HURDLE" human="L1 → L2 APPROVE" note="proposer ≠ approver · L1 ≠ L2" />
      <div className="form-grid mt-12">
        <Field label="Proposed rate (%)" error={rateErr}>
          <input type="number" step="0.01" value={rate} onChange={(e) => setRate(e.target.value)} placeholder="e.g. 7.5" />
        </Field>
        <Field label="Reason" required>
          <input type="text" value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Relationship / competitive pressure…" />
        </Field>
      </div>
      <div className="btnrow">
        <GateButton allowed={canPropose} reason={EXCEPTION_OFF} onClick={propose} busy={busy}
          disabled={!rate.trim() || !!rateErr || !reason.trim()}>Propose concession</GateButton>
        {!canPropose && <NavLink to="governance" opts={{ focus: "capability:pricing-exception" }}>AI Governance →</NavLink>}
      </div>
      {refusal && <div className="mt-8"><RefusalNotice message={refusal} /></div>}
      {focusedMissing && <div className="mt-8"><Notice kind="warn">Record {focusExc} not found on {dealRef}.</Notice></div>}
      <div className="mt-12">
        <DataTable minimal id="pricing-exceptions" columns={cols} rows={rows} rowKey={(e) => String(e.id)}
          loading={exceptionsQ.loading} error={exceptionsQ.error}
          rowClassName={(e) => (focusExc && String(e.id) === focusExc ? "is-selected" : undefined)}
          empty={<EmptyState glyph="◇" title="No concessions on this deal" sub="Propose one above when a rate below the recommended rate is justified." />} />
      </div>
      {anyApproved && (
        <div className="row mt-12">
          <span className="small muted">Approved concession — next:</span>
          <NavLink to="cockpit" kind="chip">Decision Cockpit</NavLink>
          <NavLink to="committee" kind="chip">Committee Room</NavLink>
          <NavLink to="raroccase" kind="chip">RAROC Calculator</NavLink>
        </div>
      )}
      {sameActor(actor, rows.find((r) => r.status.startsWith("PENDING"))?.proposedBy) && (
        <div className="small muted mt-8">You proposed a pending concession — a different person, holding its authority tier, must decide it.</div>
      )}
    </Card>
  );
}
