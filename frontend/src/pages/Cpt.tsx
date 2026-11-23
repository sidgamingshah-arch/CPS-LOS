/**
 * Client Planning Template (CPT) workspace.
 *
 * Per-counterparty advisory plan: client overview, exposure snapshot, cross-sell
 * whitespace, 3-scenario wallet sizing, industry insights, peer / whitespace,
 * completeness nudges. The engine drafts (a configured model may add one prose narrative);
 * a named human confirms. Deterministic figures (rating, pricing) are quoted verbatim — never
 * mutated.
 */
import { useRef, useState } from "react";
import { cpt as cptApi, fmt } from "../api";
import { useApp } from "../app-context";
import { CAPABILITY_CONTROLS } from "../screens";
import {
  AsyncState,
  Badge,
  Card,
  DataTable,
  DeterministicBadge,
  DocumentFrame,
  Field,
  GateButton,
  GovFlow,
  GradeBadge,
  HumanBadge,
  KeyValue,
  NavLink,
  Notice,
  PageHeader,
  Panel,
  ProvenanceBadge,
  RefusalNotice,
  RequireCounterparty,
  Button,
  Stat,
  StatGrid,
  StatusChip,
  Unchanged,
  printDocumentFrame,
  useAction,
  useAiCapability,
  useAsync,
  useDeal,
  useDeals,
  type Col,
} from "../ui";

/** The governed capability behind CPT generation (AiCapability.CPT — the server enforces it). */
const CAPABILITY = CAPABILITY_CONTROLS["cpt.generate"];

/**
 * The persisted generatedBy → provenance flag, in all three states: "ai:cpt-generator" → a model
 * drafted the narrative; "engine:cpt-generator" → deterministic; anything else — notably
 * "unstated:cpt-generator", which the V99.5 backfill writes on a legacy row whose audit stamp cannot
 * say — → undefined, so the chip renders PROVENANCE NOT STATED rather than guessing a lane.
 */
const cptDrafted = (g?: string | null) => g === "ai:cpt-generator" ? true : g === "engine:cpt-generator" ? false : undefined;

export default function Cpt() {
  return (
    <div className="grid">
      <PageHeader lanes={["ai", "human", "det"]} context="counterparty" />
      <RequireCounterparty sub="Choose the counterparty whose client plan you want to draft or review, or open a deal to use its counterparty.">
        {(cpRef, cp) => <CptBody key={String(cp?.reference ?? cpRef)} cpRef={String(cp?.reference ?? cpRef)} cp={cp} />}
      </RequireCounterparty>
    </div>
  );
}

function CptBody({ cpRef, cp }: { cpRef: string; cp: any }) {
  const { actor } = useApp();
  const aiOn = useAiCapability(CAPABILITY);
  const { run, busy, refusal, refusalKind } = useAction();
  const [trend, setTrend] = useState<string>("");

  // Raw reads: a 404 is "no CPT yet"; any other failure is an error, never "none exists".
  const latest = useAsync<any>(() => cptApi.latestRaw(cpRef), [cpRef]);
  const versions = useAsync<any[]>(() => cptApi.versionsRaw(cpRef), [cpRef]);
  const reloadAll = () => { latest.reload(); versions.reload(); };

  // This counterparty's deals in the pipeline now — the links for the applications the snapshot counts.
  const { deals } = useDeals();
  const cpDeals = deals.filter((d: any) => d?.counterpartyRef === cpRef);
  // A deal-scoped resolver (Spreading, Risk Lab) opens on a deal OF THIS counterparty only: the
  // active deal when it is one, else the counterparty's single deal; otherwise the Deals list.
  const { deal: activeDeal } = useDeal();
  const linkDeal: string | undefined = activeDeal?.counterpartyRef === cpRef
    ? activeDeal.reference
    : cpDeals.length === 1 ? cpDeals[0].reference : undefined;
  const dealsFilter = { filter: `counterparty:${cpRef}` };

  const t = latest.error ? null : latest.data;

  const trendText = trend.trim();
  const trendNum = trendText === "" ? undefined : Number(trendText);
  const trendError = trendNum !== undefined && !Number.isFinite(trendNum)
    ? `Trend must be a number (got '${trend}') — clear the field for the engine default` : undefined;

  const generate = () => run(
    () => cptApi.generate(cpRef, trendNum === undefined ? {} : { trendFactorOverride: trendNum / 100 }, actor),
    { success: (out: any) => `CPT v${out?.version ?? ""} generated`, reload: reloadAll },
  );

  const confirmCpt = (id: number, version: number) => run(
    (i) => cptApi.review(id, { approve: true, note: String(i?.note ?? "").trim() }, actor),
    {
      confirm: {
        title: `Confirm CPT v${version}`,
        body: "Confirming records you as the named human who accepted this plan. It changes no grade, capital or pricing figure.",
        confirmLabel: "Confirm",
        fields: [{ name: "note", label: "Note (optional)", kind: "textarea" }],
      },
      success: "CPT confirmed", reload: reloadAll,
    },
  );
  const rejectCpt = (id: number, version: number) => run(
    (i) => cptApi.review(id, { approve: false, note: String(i?.reason ?? "").trim() }, actor),
    {
      confirm: {
        title: `Reject CPT v${version}`,
        body: "Rejecting closes this draft; generate a new version to plan again.",
        confirmLabel: "Reject", tone: "danger",
        fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
      },
      success: "CPT rejected", reload: reloadAll,
    },
  );

  const frame = useRef<HTMLIFrameElement | null>(null);
  const capOff = `AI capability ${CAPABILITY} is switched off — see AI Governance`;

  return (
    <>
      {/* ── Generate + the human gate ── */}
      <Card title="Draft & confirm"
        sub="Generate a new version from the counterparty record, its deals and the figures of record; a named human confirms or rejects the draft."
        right={<GovFlow lane="det" ai="ENGINE DRAFTS" human="HUMAN CONFIRMS"
          /* THE MIRROR, CLOSED. lane="det" alone was right on the shipped provider=none default
             and wrong on a configured one — under-claiming hides a real model decision exactly
             as over-claiming invents one. generatedBy now follows the run (ai:/engine:cpt-generator,
             the same llmDrafted the CPT_GENERATED stamp and the artefact's own provenance bullet
             use), so the lane can follow the template on file; with none yet, nothing has been
             drafted and the deterministic default stands. */
          modelDrafted={t ? cptDrafted(t.generatedBy) : undefined}
          aiLabel="AI DRAFTS NARRATIVE"
          note="deterministic rollup + heuristic wallet sizing; a configured model adds only a prose narrative" />}>
        <div className="form-grid">
          <Field label="Trend override (MOST_LIKELY scenario, %)" error={trendError}
            hint="Optional. Drives the MOST_LIKELY wallet scenario; leave blank for the engine default.">
            <input type="number" value={trend} onChange={(e) => setTrend(e.target.value)} placeholder="blank = engine default"
              aria-label="Trend override (MOST_LIKELY scenario, %)" />
          </Field>
        </div>
        <div className="row mt-8">
          <GateButton allowed={aiOn && !trendError} reason={!aiOn ? capOff : null}
            onClick={generate} busy={busy} disabled={latest.loading && latest.data == null}>
            {t ? "Re-generate (new version)" : "Generate CPT"}
          </GateButton>
          {t && <StatusChip status={t.status} label={`v${t.version} · ${String(t.status ?? "").replace(/_/g, " ")}`} />}
        </div>
        {!aiOn && (
          <Notice kind="info" title={`AI capability ${CAPABILITY} is switched off`}>
            Generation is disabled — <NavLink to="governance" opts={{ focus: `capability:${CAPABILITY}` }}>see AI Governance</NavLink>.
            The plan on file below can still be confirmed or rejected.
          </Notice>
        )}
        {t && t.status === "DRAFT" && (
          <Notice kind="gate" lane="human" laneLabel="HUMAN CONFIRMS" title={`CPT v${t.version} awaits a named human`}>
            <div className="stack">
              <span>A permitted reviewer (the relationship owner or the credit officer over them) confirms or rejects this draft. The server checks the role.</span>
              <div className="row">
                <Button onClick={() => confirmCpt(t.id, t.version)} busy={busy}>Confirm</Button>
                <Button kind="danger" onClick={() => rejectCpt(t.id, t.version)} busy={busy}>Reject</Button>
              </div>
            </div>
          </Notice>
        )}
        {t && t.status !== "DRAFT" && t.reviewedBy && (
          <div className="row mt-8">
            <HumanBadge label="HUMAN CONFIRMS" />
            <span className="muted small">
              {String(t.status).toLowerCase()} by {t.reviewedBy}{t.reviewedAt ? ` · ${fmt.dateTime(t.reviewedAt)}` : ""}
              {t.reviewNote ? ` — "${t.reviewNote}"` : ""}
            </span>
          </div>
        )}
        {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} />}
      </Card>

      <AsyncState q={latest} what="client plan" notFoundIsEmpty
        empty={{
          glyph: "◷",
          title: `No CPT for ${cpRef} yet`,
          sub: "Generate CPT above drafts the plan. The engine assembles the snapshot, wallet sizing and nudges deterministically; a named human confirms — rating, capital and pricing are never mutated.",
        }}>
        {(t: any) => (
          <>
            <SnapshotCard t={t} cp={cp} cpRef={cpRef} cpDeals={cpDeals} />
            <CrossSellCard t={t} cpRef={cpRef} />
            <WalletCard t={t} linkDeal={linkDeal} dealsFilter={dealsFilter} />
            <IndustryCard t={t} linkDeal={linkDeal} dealsFilter={dealsFilter} />

            {/* Peer / whitespace */}
            <Card title="Peer & whitespace" right={<DeterministicBadge label="DETERMINISTIC · ADVISORY" />}>
              {(t.peerInsights ?? []).length === 0
                ? <span className="muted">No peer insight in this version.</span>
                : <ul className="mt-4">{(t.peerInsights ?? []).map((p: string, i: number) => <li key={i}>{p}</li>)}</ul>}
              <div className="row mt-8">
                <NavLink kind="chip" to="mis" withoutDeal>Portfolio MIS · concentration</NavLink>
              </div>
            </Card>

            {/* Completeness nudges */}
            <Card title="Completeness nudges (RM action items)" right={<DeterministicBadge label="DETERMINISTIC · ADVISORY" />}>
              {(t.completenessNudges ?? []).length === 0 ? (
                <span className="muted">All standard completeness checks passed.</span>
              ) : (
                <ul className="mt-4">
                  {(t.completenessNudges ?? []).map((n: string, i: number) => (
                    <li key={i}>{n} <NudgeLink text={n} cpRef={cpRef} linkDeal={linkDeal} dealsFilter={dealsFilter} /></li>
                  ))}
                </ul>
              )}
            </Card>

            {/* Rendered HTML — server HTML only inside the sandboxed DocumentFrame (contract §9.5). */}
            {/* t.generatedBy is the PERSISTED provenance and is rendered verbatim here. It read
                "ai:cpt-generator" on every run until the service was corrected to follow its own
                llmDrafted, so this line told an RM a model generated the plan while the artefact's
                own provenance section (rendered inside t.html, below) said no model was called. */}
            <Card title="Full CPT"
              sub={`Generated ${fmt.dateTime(t.generatedAt)} · ${t.generatedBy}`}
              right={<div className="row gap-6">
                <ProvenanceBadge modelDrafted={cptDrafted(t.generatedBy)}
                  aiLabel="AI NARRATIVE · advisory" engineLabel="DETERMINISTIC · advisory" />
                <Button kind="ghost" size="sm" onClick={() => printDocumentFrame(frame.current)}>Print</Button>
              </div>}>
              {t.html
                ? <DocumentFrame ref={frame} html={t.html} title={`CPT v${t.version} · ${cpRef}`} maxHeight={520} />
                : <span className="muted">This version carries no rendered document.</span>}
            </Card>

            {/* Versions */}
            <Card title="Version history">
              <AsyncState q={versions} what="CPT versions" isEmpty={(v) => v.length === 0}
                empty={{ title: "No versions on file", sub: "Generate CPT above to create the first version." }}>
                {(rows) => <VersionTable rows={rows} />}
              </AsyncState>
            </Card>
          </>
        )}
      </AsyncState>
    </>
  );
}

/* ---------------------------------------------------------------- snapshot */

function SnapshotCard({ t, cp, cpRef, cpDeals }: { t: any; cp: any; cpRef: string; cpDeals: any[] }) {
  // Exposure is a per-currency map from the API: one row per currency, never summed (critic 27).
  const exposure = Object.entries<any>(t.exposureByCurrency ?? {});
  const dealCols: Col<any>[] = [
    { key: "reference", header: "Deal", render: (d) => <span className="ref">{d.reference}</span> },
    { key: "status", header: "Status", render: (d) => <StatusChip status={d.status} /> },
    {
      key: "requestedAmount", header: "Requested", align: "right",
      value: (d) => Number(d.requestedAmount ?? 0),
      render: (d) => (d.requestedAmount == null ? "—" : fmt.money(d.requestedAmount, d.currency)),
    },
    {
      key: "links", header: "Open", sortable: false, filterable: false, csv: false,
      render: (d) => (
        <span className="row gap-6">
          <NavLink to="workspace" deal={d.reference}>Deal Workspace</NavLink>
          <NavLink to="customer360" deal={d.reference}>Customer-360</NavLink>
        </span>
      ),
    },
  ];
  return (
    <Card title="Client snapshot"
      right={<div className="row gap-6"><DeterministicBadge label="DETERMINISTIC rollup" /> <Unchanged label="OF RECORD · UNCHANGED" /></div>}>
      <StatGrid>
        <Stat label="Grade of record" value={<GradeBadge grade={t.latestGrade ?? undefined} />} />
        <Stat label="Weighted PD" value={t.weightedAveragePd == null ? "—" : fmt.pct(t.weightedAveragePd, 2)} />
        <Stat label="Weighted RAROC" value={t.weightedAverageRaroc == null ? "—" : fmt.pct(t.weightedAverageRaroc)} />
        <Stat label="Deals" value={t.applicationCount} />
        <Stat label="Facilities" value={t.facilityCount} />
      </StatGrid>
      <div className="grid cols-2 mt-12">
        <Panel title="Exposure by currency">
          {exposure.length === 0
            ? <span className="muted">No exposure in this snapshot.</span>
            : <KeyValue keyPrefix="exp" items={exposure.map(([ccy, v]) => [ccy, <span className="num">{fmt.money(Number(v), ccy)}</span>])} />}
          {exposure.length > 1 && <div className="muted small mt-4">Quoted per currency as the API returned it — never summed across currencies.</div>}
        </Panel>
        <Panel title="Counterparty">
          <KeyValue keyPrefix="cp" items={[
            ["Name", t.counterpartyName ?? cp?.legalName ?? "—"],
            ["Segment", t.segment ?? cp?.segment ?? "—"],
            ["Sector", cp?.sector ?? t.sector ?? "—"],
            ["Country", cp?.country ?? t.country ?? "—"],
            ["RM", t.rmId ?? "—"],
            ["Group", t.groupReference
              ? <NavLink to="groups" withoutDeal opts={{ focus: `group:${t.groupReference}` }}>{t.groupReference}</NavLink>
              : "—"],
          ]} />
        </Panel>
      </div>
      <Panel title={`Deals for this counterparty · ${cpDeals.length} in the pipeline now`}
        right={<NavLink kind="chip" to="deals" withoutDeal opts={{ filter: `counterparty:${cpRef}` }}>All deals →</NavLink>}>
        <div className="muted small">The snapshot counted {t.applicationCount} deal(s) when it was generated; this list is the pipeline now.</div>
        {cpDeals.length === 0
          ? <div className="muted mt-4">No deals for {cpRef} in the pipeline.</div>
          : <DataTable id="cpt-deals" minimal={cpDeals.length <= 12} columns={dealCols} rows={cpDeals} rowKey={(d) => String(d.reference)} />}
      </Panel>
    </Card>
  );
}

/* ---------------------------------------------------------------- cross-sell */

function CrossSellCard({ t, cpRef }: { t: any; cpRef: string }) {
  const current: string[] = t.currentFacilityTypes ?? [];
  const whitespace: string[] = t.potentialCrossSell ?? [];
  return (
    <Card title="Relationship surface · cross-sell whitespace">
      <div className="grid cols-2">
        <Panel title="Currently used products">
          <div className="row gap-6">
            {current.length === 0
              ? <span className="muted">None yet.</span>
              : current.map((p) => <Badge key={p} kind="info">{p}</Badge>)}
          </div>
        </Panel>
        <Panel title="Catalogue whitespace (heuristic)" right={<DeterministicBadge label="HEURISTIC · DETERMINISTIC" />}>
          <div className="row gap-6">
            {whitespace.length === 0
              ? <span className="muted">Every catalogue product is already in use.</span>
              : whitespace.map((p) => <Badge key={p} kind="info">{p}</Badge>)}
          </div>
          <div className="row mt-8">
            <NavLink kind="chip" to="deals" withoutDeal opts={{ filter: `counterparty:${cpRef}`, focus: "create" }}>+ New deal for this counterparty</NavLink>
          </div>
        </Panel>
      </div>
    </Card>
  );
}

/* ---------------------------------------------------------------- wallet sizing */

function WalletCard({ t, linkDeal, dealsFilter }: { t: any; linkDeal?: string; dealsFilter: { filter: string } }) {
  const ws = t.walletSizing ?? {};
  const scenarios = (ws.scenarios ?? []) as any[];
  const indic = ws.indicativeWallet;
  // walletSizing.currency is the spread currency the revenue was backed out of, when the API states
  // it. Absent (a service that predates it, or no spread), amounts are quoted as returned,
  // unit-scaled, with no symbol — never an implied INR.
  const wsCcy: string = typeof ws.currency === "string" && ws.currency.trim() ? ws.currency.trim() : "";
  const amt = (v: any) => (v == null ? "—" : fmt.money(Number(v), wsCcy));
  const cols: Col<any>[] = [
    { key: "label", header: "Scenario", render: (s) => <b>{String(s.label ?? "").replace(/_/g, " ")}</b> },
    { key: "deltaPct", header: "Δ%", align: "right", value: (s) => Number(s.deltaPct ?? 0), render: (s) => fmt.pct(s.deltaPct) },
    ...[0, 1, 2].map((i): Col<any> => ({
      key: `y${i + 1}`, header: `Y${i + 1}`, align: "right",
      value: (s) => Number(s.projectedRevenue?.[i] ?? 0),
      render: (s) => amt(s.projectedRevenue?.[i]),
    })),
    { key: "commentary", header: "Commentary", render: (s) => s.commentary ?? "—" },
  ];
  const horizon = ws.horizonYears ?? 3;
  return (
    <Card title="Wallet sizing (3 scenarios, heuristic)"
      sub={`Base revenue ${amt(ws.baseRevenue)} · MOST_LIKELY trend ${ws.trendFactor == null ? "—" : fmt.pct(ws.trendFactor)} · ${horizon}-year horizon · ${wsCcy ? `currency ${wsCcy}` : "currency not stated by the API"}`}
      right={<DeterministicBadge label="DETERMINISTIC · ADVISORY" />}>
      {scenarios.length === 0 || ws.baseRevenue == null ? (
        <Notice kind="warn" title="No spread on file">
          Scenarios need a confirmed EBITDA margin to back out base revenue —{" "}
          {linkDeal
            ? <NavLink to="spreading" deal={linkDeal}>confirm a spread in Financial Spreading</NavLink>
            : <NavLink to="deals" withoutDeal opts={dealsFilter}>pick a deal to spread</NavLink>}.
        </Notice>
      ) : (
        <DataTable id="cpt-wallet" minimal columns={cols} rows={scenarios} rowKey={(s) => String(s.label)} />
      )}
      {indic && (
        <Notice kind="info" title="Indicative wallet">
          <span className="num">{amt(indic.amount)}</span> · {indic.basis}
        </Notice>
      )}
    </Card>
  );
}

/* ---------------------------------------------------------------- industry & region */

function IndustryCard({ t, linkDeal, dealsFilter }: { t: any; linkDeal?: string; dealsFilter: { filter: string } }) {
  const ind = t.industryInsights ?? {};
  const list = (xs: string[] | undefined, none: string) => ((xs ?? []).length === 0
    ? <span className="muted">{none}</span>
    : <ul className="mt-4">{(xs ?? []).map((h, i) => <li key={i}>{h}</li>)}</ul>);
  return (
    <Card title={`Industry & region · ${ind.sector ?? "—"} · ${ind.country ?? "—"}`}
      right={<DeterministicBadge label="HEURISTIC · DETERMINISTIC" />}>
      <div className="grid cols-2">
        <Panel title="Headwinds">{list(ind.headwinds, "None tagged.")}</Panel>
        <Panel title="Tailwinds">{list(ind.tailwinds, "None tagged.")}</Panel>
      </div>
      {ind.note && <div className="muted small mt-8">{ind.note}</div>}
      <div className="row mt-8">
        {linkDeal
          ? <NavLink kind="chip" to="risklab" deal={linkDeal} opts={{ focus: "tab:macro" }}>Risk Lab · macro-impact for {linkDeal}</NavLink>
          : <NavLink kind="chip" to="deals" withoutDeal opts={dealsFilter}>Pick a deal for its Risk Lab macro-impact</NavLink>}
      </div>
    </Card>
  );
}

/* ---------------------------------------------------------------- nudges → resolvers */

/** The screen that resolves a completeness nudge (contract §13.1); null when none does. */
function NudgeLink({ text, cpRef, linkDeal, dealsFilter }: { text: string; cpRef: string; linkDeal?: string; dealsFilter: { filter: string } }) {
  const s = text.toLowerCase();
  if (s.startsWith("rm ownership")) {
    return <NavLink to="counterparties" withoutDeal opts={{ cp: cpRef }}>Counterparty profile →</NavLink>;
  }
  if (s.startsWith("industry not captured")) {
    return <NavLink to="counterparties" withoutDeal opts={{ cp: cpRef, focus: "tab:profile" }}>Edit the profile →</NavLink>;
  }
  if (s.startsWith("no external rating")) {
    return <NavLink to="counterparties" withoutDeal opts={{ cp: cpRef, focus: "tab:external-ratings" }}>External ratings →</NavLink>;
  }
  if (s.startsWith("no live applications")) {
    return <NavLink to="deals" withoutDeal opts={{ ...dealsFilter, focus: "create" }}>+ New deal for this counterparty</NavLink>;
  }
  if (s.startsWith("applications exist but no envelope")) {
    return linkDeal
      ? <NavLink to="spreading" deal={linkDeal}>Financial Spreading →</NavLink>
      : <NavLink to="deals" withoutDeal opts={dealsFilter}>Pick a deal to spread →</NavLink>;
  }
  return null;
}

/* ---------------------------------------------------------------- versions */

function VersionTable({ rows }: { rows: any[] }) {
  const cols: Col<any>[] = [
    { key: "version", header: "v", align: "right", value: (v) => Number(v.version ?? 0), render: (v) => v.version },
    { key: "status", header: "Status", render: (v) => <StatusChip status={v.status} /> },
    { key: "generatedAt", header: "Generated", value: (v) => String(v.generatedAt ?? ""), render: (v) => <span className="nowrap">{fmt.dateTime(v.generatedAt)}</span> },
    // Rendered verbatim, not as a chip: rows written before the service followed its own
    // llmDrafted carry "ai:cpt-generator" even when no model was called.
    { key: "generatedBy", header: "Generated by", render: (v) => <span className="ref">{v.generatedBy ?? "—"}</span> },
    { key: "reviewedBy", header: "Reviewed by", render: (v) => v.reviewedBy ?? <span className="muted">—</span> },
    { key: "reviewNote", header: "Note", render: (v) => v.reviewNote || <span className="muted">—</span> },
  ];
  return <DataTable id="cpt-versions" minimal={rows.length <= 12} columns={cols} rows={rows} rowKey={(v) => String(v.id)} />;
}
