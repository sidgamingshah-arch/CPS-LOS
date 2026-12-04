/**
 * Collateral Journey — the counterparty's collateral, held against the borrower rather than inside
 * one deal (an OBLIGOR-LEVEL holding can exist before any deal and be allocated across several).
 *
 * The counterparty comes from the shell (ctx.cp, or the active deal's counterparty) through the
 * header's CounterpartyContextBar; a holding is selected from the 360 table or by the
 * `holding:<collateralId>` focus. What is governed here, and how the screen shows it:
 *
 *  1. The ALLOCATION CAP is the server's: the live slices can never exceed the effective value
 *     (market value net of haircut). The headroom figures are quoted verbatim; a negative one
 *     renders in the bad tone. Totals are quoted only when the holdings share one currency.
 *  2. The MARKET VALUE moves only through the revaluation apply-gate, and a different named human
 *     applies a PENDING row than the one who captured or pulled it — both are on this screen.
 *  3. The prior-charge ruling on a registry search is a named-human act (the ingesting actor is
 *     refused); market value and haircut are unchanged by it.
 *  4. Monitoring triggers are DETERMINISTIC and ADVISORY (thresholds from the COLLATERAL_MASTER);
 *     climate bands are advisory until a SECOND human confirms; the lien over cash margin is marked
 *     by someone other than the lodger.
 * Every write runs through useAction with typed dialogs and the verified actor.
 */
import { useEffect, useMemo, useState } from "react";
import { collateralJourney, config, integrity, origination, fmt } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import { useCodes } from "../code-values";
import {
  AsyncState, Badge, Button, Card, CodeSelect, DataTable, DatePicker, DegradedNotice, DeterministicBadge, Field,
  GateButton, HumanBadge, KeyValue, Modal, MultiFileInput, NavLink, Notice, PageHeader, Panel, RefusalNotice, RequireCounterparty,
  Select, Stat, StatGrid, StatusChip, SubjectLink, Unchanged, useAction, useAsync, useCounterparty, useDeals,
  useFocus, type AsyncResult, type Col, type MultiFileStatus, type SelectOption,
} from "../ui";
import { GapReportCard, IntegrityCell, useIntegrity } from "./doc-integrity";
import { HoldingReportsCard } from "./ThirdPartyReports";
import { HoldingRegistry, MarketDataControls, RevaluationTable, type Revaluation } from "./ChargeRegistry";

/* ------------------------------------------------------------------ vocabularies & helpers */

const PERFECTION_STATUSES: SelectOption[] = ["NOT_PERFECTED", "IN_PROGRESS", "PERFECTED"]
  .map((c) => ({ code: c, label: c.replace(/_/g, " ") }));
// ui-contract: allow raw-vocab — no CODE_VALUE domain MARGIN_TYPE (CollateralCashMargin.marginType)
const MARGIN_TYPES: SelectOption[] = ["INITIAL", "VARIATION", "INDEPENDENT_AMOUNT"]
  .map((c) => ({ code: c, label: c.replace(/_/g, " ") }));
// ui-contract: allow raw-vocab — no CODE_VALUE domain DERIVATIVE_PRODUCT (PRODUCT holds credit products)
const DERIVATIVE_PRODUCTS: SelectOption[] = ["IRS", "CCS", "FX_FORWARD", "FX_SWAP", "FX_OPTION", "COMMODITY_SWAP", "CDS"]
  .map((c) => ({ code: c, label: c.replace(/_/g, " ") }));

const str = (v: unknown) => String(v ?? "").trim();
/** Money in the holding's own currency; an unstated currency is shown as such, never as INR. */
const money = (v: number | null | undefined, ccy?: string | null) => (v == null ? "—" : fmt.money(v, ccy || ""));

type Holding = any;

/* ------------------------------------------------------------------ page */

export default function CollateralJourney() {
  const { actor, setCounterparty } = useApp();
  const { cpRef } = useCounterparty();
  const act = useAction();
  const [holdingId, setHoldingId] = useState<number | null>(null);
  const [fromFocus, setFromFocus] = useState(false);
  const [missing, setMissing] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [scan, setScan] = useState<any | null>(null);

  useFocus("holding", (v) => {
    const n = Number(v);
    setMissing(null);
    if (Number.isFinite(n) && n > 0) { setHoldingId(n); setFromFocus(true); } else setMissing(v);
  });

  const view = useAsync(() => (cpRef ? collateralJourney.obligor360(cpRef) : Promise.resolve(null)), [cpRef]);
  const triggers = useAsync<any[]>(() => (cpRef ? collateralJourney.obligorTriggers(cpRef) : Promise.resolve([])), [cpRef]);
  const holding = useAsync<Holding | null>(() => (holdingId ? collateralJourney.holding(holdingId) : Promise.resolve(null)), [holdingId]);
  const revals = useAsync<Revaluation[]>(() => (holdingId ? collateralJourney.holdingRevaluations(holdingId) : Promise.resolve([])), [holdingId]);

  // A focused holding that belongs to another counterparty switches the counterparty first (focus
  // wins); a holding left over from a counterparty the human switched away from is dropped.
  const h = holding.data;
  useEffect(() => {
    if (!h || !h.counterpartyRef || h.counterpartyRef === cpRef) return;
    if (fromFocus) { setFromFocus(false); setCounterparty(h.counterpartyRef); } else setHoldingId(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [h?.id, h?.counterpartyRef, cpRef]);
  useEffect(() => {
    if (fromFocus && holding.errorStatus === 404) { setMissing(String(holdingId)); setHoldingId(null); setFromFocus(false); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [holding.errorStatus]);

  const reloadAll = () => { view.reload(); triggers.reload(); if (holdingId) { holding.reload(); revals.reload(); } };
  const runScan = () => cpRef && act.run(() => collateralJourney.scanObligor(cpRef, actor), {
    confirm: {
      title: `Run the collateral monitoring scan for ${cpRef}`,
      body: "Checks every holding of this counterparty against the COLLATERAL_MASTER thresholds. It raises, refreshes or resolves advisory items only — no figure moves. An unconfigured check does not run.",
      confirmLabel: "Run scan",
    },
    success: (r: any) => `Scan: ${r?.raised ?? 0} raised · ${r?.refreshed ?? 0} refreshed · ${r?.resolved ?? 0} resolved`
      + (r?.checksSkipped?.length ? ` · ${r.checksSkipped.length} unconfigured check(s) skipped` : ""),
    onDone: (r: any) => setScan(r),
    reload: reloadAll,
  });

  return (
    <div className="stack">
      <PageHeader lanes={["human", "det", "source"]} context="counterparty"
        actions={<>
          <Button disabled={!cpRef} onClick={() => setCreating(true)}>+ New holding</Button>
          <Button kind="subtle" disabled={!cpRef} busy={act.busy} onClick={runScan}>Run monitoring scan</Button>
        </>} />
      {act.refusal && <RefusalNotice message={act.refusal} />}
      {missing && <Notice kind="warn">Record {missing} not found.</Notice>}
      <RequireCounterparty title="Pick a counterparty"
        sub="Choose a counterparty in the picker above, or open a deal to use its counterparty. An obligor-level holding needs no deal.">
        {(ref, cp) => (
          <>
            <AsyncState q={view} what={`collateral 360 for ${ref}`} notFoundIsEmpty>
              {(d: any) => (
                <Collateral360Card d={d} selectedId={holdingId} onSelect={(id) => { setFromFocus(false); setHoldingId(id); }} />
              )}
            </AsyncState>
            {holdingId != null && (
              <AsyncState q={holding} what={`holding #${holdingId}`}>
                {(x: Holding) => x && x.counterpartyRef === ref ? (
                  <HoldingSections h={x} revals={revals} onChange={reloadAll} />
                ) : null}
              </AsyncState>
            )}
            <CashMarginCard cpRef={ref} cp={cp} onDone={(id) => { reloadAll(); if (id) setHoldingId(id); }} />
            <TriggersCard q={triggers} scan={scan} onSelect={(id) => { setFromFocus(false); setHoldingId(id); }}
              onChange={() => { setScan(null); reloadAll(); }} />
            {creating && <NewHoldingModal cpRef={ref} cp={cp} onClose={() => setCreating(false)}
              onDone={(id) => { setCreating(false); reloadAll(); if (id) setHoldingId(id); }} />}
          </>
        )}
      </RequireCounterparty>
    </div>
  );
}

/* ------------------------------------------------------------------ 360 */

/** The deal currency for a deal-scoped holding whose own currency the record does not state. */
function useHoldingCurrency(): (x: Holding) => string | null {
  const { deals } = useDeals();
  const byRef = useMemo(() => new Map(deals.map((d: any) => [String(d.reference), d.currency as string | undefined])), [deals]);
  return (x) => x?.currency || (x?.applicationReference ? byRef.get(String(x.applicationReference)) ?? null : null);
}

function Collateral360Card({ d, selectedId, onSelect }: { d: any; selectedId: number | null; onSelect: (id: number) => void }) {
  const ccyOf = useHoldingCurrency();
  const rows: Holding[] = d?.holdingsDetail ?? [];
  // Server totals are quoted verbatim, and only in a currency every holding shares. A mixed set is
  // not re-summed in the browser — each holding is shown in its own currency below.
  const ccys = new Set(rows.map((x) => ccyOf(x) ?? "?"));
  const mixed = ccys.size > 1;
  const single = ccys.size === 1 ? [...ccys][0] : undefined;
  const totalCcy = single && single !== "?" ? single : "";
  const quote = (v: number) => (mixed ? "—" : money(v, totalCcy));
  const cmRows = rows.filter((x) => x.cashMargin);
  const cmCcys = new Set(cmRows.map((x) => x.cashMargin.currency ?? "?"));
  const cmCcy = cmCcys.size === 1 ? [...cmCcys][0] : undefined;

  const cols: Col<Holding>[] = [
    { key: "id", header: "#", render: (x) => <span className="ref">#{x.id}</span>, value: (x) => x.id },
    { key: "shape", header: "Shape", render: (x) => <Badge kind="info">{x.obligorLevel ? "obligor-level" : "deal-scoped"}</Badge>,
      value: (x) => (x.obligorLevel ? "obligor-level" : "deal-scoped") },
    { key: "applicationReference", header: "Deal", render: (x) => (x.applicationReference
      ? <SubjectLink type="Application" id={x.applicationReference} /> : <span className="muted">—</span>) },
    { key: "collateralType", header: "Type" },
    { key: "description", header: "Description" },
    { key: "marketValue", header: "Market value", align: "right", nowrap: true, render: (x) => money(x.marketValue, ccyOf(x)) },
    { key: "haircut", header: "Haircut", align: "right", render: (x) => fmt.pct(x.haircut, 0) },
    { key: "effectiveValue", header: "Effective", align: "right", nowrap: true, render: (x) => money(x.effectiveValue, ccyOf(x)) },
    { key: "allocatedTotal", header: "Allocated", align: "right", nowrap: true, render: (x) => money(x.allocatedTotal, ccyOf(x)) },
    { key: "allocationHeadroom", header: "Headroom", align: "right", nowrap: true, render: (x) => (
      <span className="row gap-6">{money(x.allocationHeadroom, ccyOf(x))}{x.allocationHeadroom < 0 && <StatusChip status="SHORTFALL" />}</span>) },
    { key: "perfectionStatus", header: "Perfection", render: (x) => (
      // PERFECTED is the good end state of perfection; the shared tone map does not list it.
      <StatusChip status={x.perfectionStatus} tone={x.perfectionStatus === "PERFECTED" ? "ok" : undefined} />) },
    { key: "climate", header: "Climate", value: (x) => x.climate?.physicalBand ?? "", render: (x) => (x.climate
      ? <StatusChip status={x.climate.advisory ? "PENDING_CONFIRMATION" : "CONFIRMED"}
          label={`${x.climate.physicalBand ?? x.climate.transitionBand ?? "—"} · ${x.climate.advisory ? "ADVISORY" : "CONFIRMED"}`} />
      : <span className="muted">—</span>) },
    { key: "openTriggers", header: "Triggers", value: (x) => x.openTriggers, render: (x) => (
      <span className="row gap-6">
        {x.openTriggers > 0 ? <StatusChip status="OPEN" label={`${x.openTriggers} OPEN`} /> : <span className="muted small">0 open</span>}
        {(x.acknowledgedTriggers ?? 0) > 0 && <StatusChip status="ACKNOWLEDGED" label={`${x.acknowledgedTriggers} ACKNOWLEDGED`} />}
      </span>) },
  ];

  return (
    <Card title="Collateral 360"
      sub={`${d.holdings} holding(s) — ${d.obligorLevelHoldings} obligor-level, ${d.dealScopedHoldings} deal-scoped`}
      right={<DeterministicBadge label="DETERMINISTIC · COVER" />}>
      {mixed && <Notice kind="warn">Mixed-currency total — not quoted; see holdings below.</Notice>}
      {!mixed && single === "?" && rows.length > 0 && (
        <Notice kind="info">The holdings do not state a currency — totals are quoted without one.</Notice>
      )}
      <StatGrid>
        <Stat label={`Market value${totalCcy ? ` · ${totalCcy}` : ""}`} value={quote(d.totalMarketValue)} />
        <Stat label="Effective value (net of haircut)" value={quote(d.totalEffectiveValue)} />
        <Stat label="Allocated" value={quote(d.totalAllocated)} />
        <Stat label="Free cover (headroom)" value={quote(d.allocationHeadroom)}
          tone={!mixed && d.allocationHeadroom < 0 ? "bad" : undefined} />
        <Stat label="Open triggers" value={String(d.openTriggers)} tone={d.openTriggers > 0 ? "warn" : undefined} />
        <Stat label="Acknowledged" value={String(d.acknowledgedTriggers ?? 0)} />
        <Stat label="Climate assessed / confirmed" value={`${d.climateAssessed} / ${d.climateConfirmed}`} />
        <Stat label="Cash-margin holdings" value={String(d.cashMarginHoldings)} />
        <Stat label="Margin shortfall" value={cmCcy === undefined && cmRows.length > 1 ? "—" : money(d.cashMarginShortfall, cmCcy && cmCcy !== "?" ? cmCcy : "")}
          tone={d.cashMarginShortfall > 0 ? "bad" : undefined} />
      </StatGrid>
      <div className="mt-12">
        <DataTable id="cj-holdings" columns={cols} rows={rows} rowKey={(x) => String(x.id)}
          onRowClick={(x) => onSelect(Number(x.id))}
          rowClassName={(x) => (Number(x.id) === selectedId ? "is-selected" : undefined)}
          empty={<span className="muted">No collateral on file for this counterparty — use “+ New holding” above; it needs no deal.</span>} />
      </div>
      {rows.length > 0 && (
        <div className="mt-12">
          <Field label="Holding" hint="Pick a holding, or click its row, to allocate, revalue, search or monitor it.">
            <Select value={selectedId ? String(selectedId) : ""} onChange={(v) => v && onSelect(Number(v))} placeholder="— select holding —"
              autoSingle={false} options={rows.map((x) => ({
                code: String(x.id),
                label: `#${x.id} · ${x.collateralType} · ${money(x.marketValue, ccyOf(x))} · ${x.obligorLevel ? "obligor-level" : "deal-scoped"}`,
              }))} />
          </Field>
        </div>
      )}
    </Card>
  );
}

/* ------------------------------------------------------------------ holding focus */

function HoldingSections({ h, revals, onChange }: { h: Holding; revals: AsyncResult<Revaluation[]>; onChange: () => void }) {
  const ccyOf = useHoldingCurrency();
  const ccy = ccyOf(h);
  // A deal-scoped holding's registry id and instrument binding live on the deal's collateral row;
  // the holding read does not carry them (an obligor-level holding's are NOT STATED here).
  const deal = h.obligorLevel ? null : h.applicationReference as string | null;
  const enrich = useAsync<any[] | null>(() => (deal ? origination.collaterals(deal) : Promise.resolve(null)), [deal, h.id]);
  const row = (enrich.data ?? []).find((c: any) => Number(c.id) === Number(h.id));
  const stated = !!row;
  const reload = () => { onChange(); enrich.reload(); };
  return (
    <>
      <HoldingCard h={h} ccy={ccy} revals={revals.data ?? []} onChange={reload} />
      <AllocationsCard h={h} ccy={ccy} onChange={reload} />
      <RevaluationsCard h={h} ccy={ccy} revals={revals} row={row} stated={stated}
        enrichError={deal ? enrich.error : null} onChange={reload} />
      <Card title={`Charge registry · holding #${h.id}`}
        sub="Registry searches are append-only; a named human rules on a reported prior charge — the actor who ingested the search cannot."
        right={<HumanBadge label="SoD · SOLE WRITER OF PRIOR-CHARGE STATUS" />}>
        <HoldingRegistry collateralId={Number(h.id)} registryAssetId={row?.registryAssetId ?? null} registryIdStated={stated}
          currency={ccy} marketValue={h.marketValue} haircut={h.haircut} onChange={reload} />
      </Card>
      <HoldingDocumentsCard h={h} />
      <HoldingReportsCard holdingId={Number(h.id)} dealRef={deal ?? (h.allocations ?? [])[0]?.applicationReference ?? null} />
      <ClimateCard h={h} onChange={reload} />
      {h.cashMargin && <MarginDetailCard h={h} onChange={reload} />}
    </>
  );
}

/**
 * The holding's own documents (E1): valuation reports, insurance policies, title papers — stored on origination's
 * DMS against the holding (subject Collateral / COLLATERAL-<id>). Every stored file is scanned and checked; the chip
 * is its integrity status and the gap report reads the valuation age and insurance expiry under the governed rules.
 */
function HoldingDocumentsCard({ h }: { h: Holding }) {
  const { actor } = useApp();
  const act = useAction();
  const subjectRef = `COLLATERAL-${h.id}`;
  const docs = useAsync<any[]>(() => integrity.list("origination", "Collateral", subjectRef), [subjectRef]);
  const checks = useIntegrity("origination", subjectRef, "Collateral");
  const [files, setFiles] = useState<File[]>([]);
  const [status, setStatus] = useState<Record<string, MultiFileStatus>>({});
  const reload = () => { docs.reload(); checks.reload(); };
  const upload = () => act.run(async () => {
    const batch = files;
    setStatus(Object.fromEntries(batch.map((f): [string, MultiFileStatus] => [f.name, "pending"])));
    const res = await Promise.allSettled(batch.map(async (f) => {
      try { const d = await integrity.store("origination", "Collateral", subjectRef, f, actor); setStatus((p) => ({ ...p, [f.name]: "done" })); return d; }
      catch (e) { setStatus((p) => ({ ...p, [f.name]: "error" })); throw e; }
    }));
    const failed = res.filter((r) => r.status === "rejected");
    if (failed.length === res.length) throw (failed[0] as PromiseRejectedResult).reason;
    return { ok: res.length - failed.length, total: res.length };
  }, { success: (r) => `Stored ${r.ok} of ${r.total}`, reload: () => { reload(); setFiles([]); } });
  const cols: Col<any>[] = [
    { key: "filename", header: "Document" },
    { key: "uploadedBy", header: "Uploaded by", render: (d) => d.uploadedBy || "—" },
    { key: "createdAt", header: "Stored", nowrap: true, value: (d) => d.createdAt ?? "", render: (d) => fmt.dateTime(d.createdAt) },
    { key: "integrity", header: "Integrity", sortable: false, csv: false,
      render: (d) => <IntegrityCell svc="origination" storedId={d.id} report={checks.data?.[Number(d.id)]} onChanged={reload} /> },
  ];
  const rows = docs.data ?? [];
  return (
    <Card title={`Documents · holding #${h.id}`}
      sub="Valuation reports, insurance policies and title papers for this holding. Each file is scanned and checked when stored; a finding is dispositioned by someone other than the uploader."
      right={<HumanBadge label="SoD · DISPOSER ≠ UPLOADER" />}>
      <div className="row">
        <MultiFileInput files={files} status={status} onChange={(f) => { setFiles(f); setStatus({}); }} disabled={act.busy}
          ariaLabel="Choose holding documents to store" />
        <Button busy={act.busy} disabled={files.length === 0} onClick={upload}>Store</Button>
      </div>
      <div className="mt-8">
        <DataTable id={`cj-documents-${h.id}`} columns={cols} rows={rows} rowKey={(d) => String(d.id)} loading={docs.loading}
          error={docs.error} minimal={rows.length <= 10}
          empty={<span className="muted">No documents stored against this holding yet.</span>} />
      </div>
      {act.refusal && <RefusalNotice message={act.refusal} />}
      {rows.length > 0 && <div className="mt-8"><GapReportCard svc="origination" subjectRef={subjectRef} subjectType="Collateral"
        title="Valuation age and insurance expiry" /></div>}
    </Card>
  );
}

function HoldingCard({ h, ccy, revals, onChange }: { h: Holding; ccy: string | null; revals: Revaluation[]; onChange: () => void }) {
  const { actor } = useApp();
  const act = useAction();
  const pending = revals.filter((r) => r.confirmStatus === "PENDING").length;
  const insurance = () => act.run((v) => collateralJourney.captureInsurance(Number(h.id), {
    policyRef: str(v?.policyRef), insurerName: str(v?.insurerName) || undefined, expiry: str(v?.expiry),
  }, actor), {
    confirm: {
      title: `Insurance cover · holding #${h.id}`,
      body: "Feeds the INSURANCE_EXPIRY monitoring check.",
      confirmLabel: "Save cover",
      fields: [
        { name: "policyRef", label: "Policy reference", required: true },
        { name: "insurerName", label: "Insurer" },
        { name: "expiry", label: "Expiry", kind: "date", required: true },
      ],
    },
    success: "Insurance cover captured", reload: onChange,
  });
  const deals = [...new Set([h.applicationReference, ...(h.allocations ?? []).filter((a: any) => a.status === "ACTIVE").map((a: any) => a.applicationReference)]
    .filter(Boolean) as string[])];
  return (
    <Card title={`Holding #${h.id} · ${h.collateralType}`} sub={h.description}
      right={<Button size="sm" kind="subtle" busy={act.busy} onClick={insurance}>Insurance cover…</Button>}>
      <KeyValue keyPrefix={`holding-${h.id}`} items={[
        ["Shape", <Badge kind="info">{h.obligorLevel ? "obligor-level" : "deal-scoped"}</Badge>],
        ["Deal", h.applicationReference ? <SubjectLink type="Application" id={h.applicationReference} /> : "— (held against the counterparty)"],
        ["Counterparty", <span className="ref">{h.counterpartyRef}</span>],
        ["Currency", ccy ?? <span className="muted">not stated</span>],
        ["Jurisdiction", h.jurisdiction ?? "—"],
        ["Market value", <span className="row gap-6"><span className="num">{money(h.marketValue, ccy)}</span>
          {pending > 0 ? <Unchanged label="OF RECORD · UNCHANGED" /> : <DeterministicBadge label="OF RECORD" />}
          {pending > 0 && <span className="small muted">{pending} PENDING revaluation(s) move it only once a different human applies one</span>}</span>],
        ["Haircut", fmt.pct(h.haircut, 0)],
        ["Effective value", money(h.effectiveValue, ccy)],
        ["Valuation", [h.valuationDate ? fmt.date(h.valuationDate) : null, h.valuationSource].filter(Boolean).join(" · ") || "—"],
        ["Owner · location", [h.owner, h.location].filter(Boolean).join(" · ") || "—"],
        ["Perfection", <StatusChip status={h.perfectionStatus} tone={h.perfectionStatus === "PERFECTED" ? "ok" : undefined} />],
        ["Insurance", h.insurancePolicyRef
          ? `${h.insurancePolicyRef}${h.insurerName ? ` · ${h.insurerName}` : ""}${h.insuranceExpiry ? ` · expires ${fmt.date(h.insuranceExpiry)}` : ""}`
          : "—"],
      ]} />
      {deals.length > 0 && (
        <div className="row mt-8 small">
          <span className="muted">Inbound mail for</span>
          {deals.map((r) => <NavLink key={r} to="workspace" deal={r} opts={{ focus: "section:documents" }}>{r} →</NavLink>)}
          {!h.obligorLevel && h.applicationReference && (
            <NavLink to="workspace" deal={h.applicationReference} opts={{ focus: "section:collateral" }}>Collateral on the Deal Workspace →</NavLink>
          )}
        </div>
      )}
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Card>
  );
}

function RevaluationsCard({ h, ccy, revals, row, stated, enrichError, onChange }: {
  h: Holding; ccy: string | null; revals: AsyncResult<Revaluation[]>; row?: any; stated: boolean;
  enrichError?: string | null; onChange: () => void;
}) {
  const { actor } = useApp();
  const act = useAction();
  const capture = () => act.run((v) => origination.colRevalue(Number(h.id), {
    newMarketValue: Number(v?.newMarketValue), drawnExposure: Number(v?.drawnExposure), trigger: "VALUATION_UPDATE",
    note: str(v?.note) || undefined,
  }, actor), {
    confirm: {
      title: `Capture a revaluation of holding #${h.id}`,
      body: "Lands PENDING: the market value of record stays unchanged until a different named human applies it. The LTV threshold comes from the COLLATERAL_MASTER.",
      confirmLabel: "Capture",
      fields: [
        { name: "newMarketValue", label: `New market value (${ccy || "holding currency"})`, kind: "number", required: true, min: 0 },
        { name: "drawnExposure", label: `Drawn exposure against it (${ccy || "holding currency"})`, kind: "number", required: true, min: 0 },
        { name: "note", label: "Basis (valuer, report reference)", kind: "textarea" },
      ],
    },
    success: "Revaluation captured — it awaits a second human", reload: onChange,
  });
  return (
    <Card title={`Revaluations · holding #${h.id}`}
      sub="The only path that moves a market value: a revaluation lands PENDING and a different named human applies it."
      right={<HumanBadge label="SoD · APPLIER ≠ CAPTURER" />}>
      {enrichError && <DegradedNotice source="Deal collateral read" error={enrichError}>Instrument binding not shown.</DegradedNotice>}
      <div className="row">
        <span className="small muted">Market value of record</span>
        <span className="num">{money(h.marketValue, ccy)}</span>
        <Unchanged label="UNCHANGED" />
        <span className="small muted">until a PENDING row is applied</span>
        <Button size="sm" kind="subtle" busy={act.busy} onClick={capture}>Capture revaluation…</Button>
      </div>
      <Panel title="Market data">
        <MarketDataControls collateralId={Number(h.id)} instrumentRef={row?.instrumentRef ?? null}
          quantity={row?.instrumentQuantity ?? null} instrumentStated={stated} onChange={onChange} />
      </Panel>
      <div className="mt-8">
        <RevaluationTable id={`cj-revaluations-${h.id}`} rows={revals.data ?? []} currencyOf={() => ccy}
          loading={revals.loading} error={revals.error} onChange={onChange} />
      </div>
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Card>
  );
}

function AllocationsCard({ h, ccy, onChange }: { h: Holding; ccy: string | null; onChange: () => void }) {
  const { actor } = useApp();
  const act = useAction();
  const { deals } = useDeals();
  const dealOptions: SelectOption[] = deals.map((d: any) => ({
    code: String(d.reference), label: `${d.reference} · ${d.counterpartyName ?? d.counterpartyRef ?? "—"} · ${String(d.status ?? "").replace(/_/g, " ")}`,
  }));
  const allocate = () => act.run((v) => collateralJourney.allocate(Number(h.id), {
    applicationReference: str(v?.deal), allocatedAmount: Number(v?.allocatedAmount),
    currency: ccy || undefined, note: str(v?.note) || undefined,
  }, actor), {
    confirm: {
      title: `Allocate holding #${h.id} to a deal`,
      body: `Effective value ${money(h.effectiveValue, ccy)}, already allocated ${money(h.allocatedTotal, ccy)}. The server refuses any slice that takes the live allocations past the effective value.`,
      confirmLabel: "Allocate",
      fields: [
        { name: "deal", label: "Deal", kind: "select", required: true, options: dealOptions },
        { name: "allocatedAmount", label: `Amount (${ccy || "holding currency"})`, kind: "number", required: true, min: 0,
          validate: (x) => (Number(x) > 0 ? null : "Must be positive") },
        { name: "note", label: "Note", kind: "textarea" },
      ],
    },
    success: "Allocated", reload: onChange,
  });
  const haircut = () => act.run((v) => collateralJourney.changeHaircut(Number(h.id), {
    haircut: Number(v?.haircut), note: str(v?.note),
  }, actor), {
    confirm: {
      title: `Change the haircut on holding #${h.id}`,
      body: `Current haircut ${fmt.pct(h.haircut, 0)}. The haircut sets the allocation cap — a change that leaves the live allocations over the new effective value is refused.`,
      confirmLabel: "Change haircut",
      fields: [
        { name: "haircut", label: "New haircut (fraction, 0 to below 1)", kind: "number", required: true, min: 0, max: 0.9999 },
        { name: "note", label: "Reason", kind: "textarea", required: true },
      ],
    },
    success: "Haircut changed", reload: onChange,
  });
  const release = (a: any) => act.run((v) => collateralJourney.releaseAllocation(a.id, { note: str(v?.note) }, actor), {
    confirm: {
      title: `Release allocation #${a.id}`,
      body: `Frees ${money(a.allocatedAmount, a.currency || ccy)} of cover from ${a.applicationReference}.`,
      tone: "danger", confirmLabel: "Release",
      fields: [{ name: "note", label: "Reason", kind: "textarea", required: true }],
    },
    success: "Allocation released", reload: onChange,
  });
  const cols: Col<any>[] = [
    { key: "id", header: "#", render: (a) => <span className="ref">#{a.id}</span>, value: (a) => a.id },
    { key: "applicationReference", header: "Deal", render: (a) => <SubjectLink type="Application" id={a.applicationReference} /> },
    { key: "facilityReference", header: "Facility", render: (a) => <span className="ref">{a.facilityReference ?? "pooled"}</span> },
    { key: "counterpartyRef", header: "Counterparty", render: (a) => <span className="ref">{a.counterpartyRef ?? "—"}</span> },
    { key: "allocatedAmount", header: "Amount", align: "right", nowrap: true, render: (a) => money(a.allocatedAmount, a.currency || ccy) },
    { key: "status", header: "Status", render: (a) => <StatusChip status={a.status} /> },
    { key: "revisions", header: "Rev", align: "right" },
    { key: "allocatedBy", header: "By", render: (a) => <span className="ref">{a.allocatedBy}</span> },
    { key: "act", header: "", sortable: false, filterable: false, csv: false, render: (a) => (a.status === "ACTIVE"
      ? <Button size="sm" kind="ghost" busy={act.busy} onClick={() => release(a)}>Release</Button> : null) },
  ];
  return (
    <Card title={`Allocations · holding #${h.id}`}
      sub="One asset, several borrowers or deals. The cap is the server's: the live slices never exceed the effective value."
      right={<DeterministicBadge label="CAP ENFORCED SERVER-SIDE" />}>
      <StatGrid>
        <Stat label="Effective value" value={money(h.effectiveValue, ccy)} />
        <Stat label="Allocated" value={money(h.allocatedTotal, ccy)} />
        <Stat label="Headroom" value={money(h.allocationHeadroom, ccy)} tone={h.allocationHeadroom < 0 ? "bad" : undefined} />
      </StatGrid>
      {h.obligorLevel ? (
        <div className="row mt-12">
          <Button size="sm" busy={act.busy} onClick={allocate}>Allocate…</Button>
          <Button size="sm" kind="subtle" busy={act.busy} onClick={haircut}>Change haircut…</Button>
        </div>
      ) : (
        <Notice kind="info">This holding is deal-scoped — it belongs wholly to its deal and is not allocatable. Only an obligor-level holding is spread across deals.</Notice>
      )}
      <div className="mt-12">
        <DataTable id={`cj-allocations-${h.id}`} minimal columns={cols} rows={h.allocations ?? []} rowKey={(a) => String(a.id)}
          empty={<span className="muted">Not allocated yet.</span>} />
      </div>
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Card>
  );
}

function ClimateCard({ h, onChange }: { h: Holding; onChange: () => void }) {
  const { actor } = useApp();
  const act = useAction();
  const c = h.climate;
  const own = !!c && sameActor(actor, c.capturedBy);
  const capture = () => act.run((v) => collateralJourney.captureClimate(Number(h.id), {
    physicalBand: str(v?.physicalBand) || undefined, transitionBand: str(v?.transitionBand) || undefined,
    hazard: str(v?.hazard) || undefined, source: str(v?.source), asOf: str(v?.asOf) || undefined,
  }, actor), {
    confirm: {
      title: `Capture a climate assessment · holding #${h.id}`,
      body: "Lands ADVISORY. Bands are validated against the governed CODE_VALUE band sets where the bank has authored them; a second named human confirms.",
      confirmLabel: "Capture",
      fields: [
        { name: "physicalBand", label: "Physical band", placeholder: "e.g. HIGH",
          validate: (x, all) => (str(x) || str(all.transitionBand) ? null : "Give a physical and/or a transition band") },
        { name: "transitionBand", label: "Transition band", placeholder: "e.g. ELEVATED" },
        { name: "hazard", label: "Hazard", placeholder: "e.g. FLOOD" },
        { name: "source", label: "Source", required: true, placeholder: "vendor report / model / surveyor" },
        { name: "asOf", label: "As of", kind: "date" },
      ],
    },
    success: "Climate assessment captured (advisory)", reload: onChange,
  });
  const confirm = () => act.run((v) => collateralJourney.confirmClimate(Number(h.id), { note: str(v?.note) || undefined }, actor), {
    confirm: {
      title: `Confirm the climate assessment · holding #${h.id}`,
      body: `Captured by ${c?.capturedBy ?? "—"}. Confirming makes the bands the holding's assessment of record.`,
      confirmLabel: "Confirm",
      fields: [{ name: "note", label: "Note", kind: "textarea" }],
    },
    success: "Climate assessment confirmed", reload: onChange,
  });
  return (
    <Card title={`Climate risk · holding #${h.id}`}
      sub="Physical and transition bands with their declared source. Advisory until a second named human confirms — the capturer cannot confirm their own."
      right={<HumanBadge label="SECOND HUMAN CONFIRMS" />}>
      {c ? (
        <KeyValue keyPrefix={`climate-${h.id}`} items={[
          ["Physical band", c.physicalBand ?? "—"],
          ["Transition band", c.transitionBand ?? "—"],
          ["Hazard", c.hazard ?? "—"],
          ["Source (declared)", c.source ?? "—"],
          ["Band set", c.bandDomain ?? "not validated — no governed band set authored"],
          ["As of", c.asOf ? fmt.date(c.asOf) : "—"],
          ["Captured", <span><span className="ref">{c.capturedBy ?? "—"}</span>{c.capturedAt ? ` · ${fmt.dateTime(c.capturedAt)}` : ""}</span>],
          ["State", c.advisory
            ? <StatusChip status="PENDING_CONFIRMATION" label="ADVISORY · AWAITING SECOND HUMAN" />
            : <span className="row gap-6"><StatusChip status="CONFIRMED" /><span className="small">by <span className="ref">{c.confirmedBy}</span></span></span>],
        ]} />
      ) : <span className="muted">No climate assessment captured on this holding.</span>}
      <div className="row mt-12">
        <Button size="sm" kind="subtle" busy={act.busy} onClick={capture}>{c ? "Re-capture…" : "Capture assessment…"}</Button>
        {c?.advisory && (
          <GateButton size="sm" allowed={!own} busy={act.busy} onClick={confirm}
            reason={own ? `You (${actor}) captured this assessment — a different person must confirm it (SoD)` : null}>Confirm as a second human</GateButton>
        )}
      </div>
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Card>
  );
}

/* ------------------------------------------------------------------ cash margin */

function MarginDetailCard({ h, onChange }: { h: Holding; onChange: () => void }) {
  const { actor } = useApp();
  const act = useAction();
  const m = h.cashMargin;
  const marked = m.lienStatus === "LIEN_MARKED";
  const lodger = sameActor(actor, m.lodgedBy);
  const marker = sameActor(actor, m.lienMarkedBy);
  const mark = () => act.run((v) => collateralJourney.markLien(m.id, { lienReference: str(v?.lienReference), note: str(v?.note) || undefined }, actor), {
    confirm: {
      title: `Mark the lien over cash margin #${m.id}`,
      body: `Lodged by ${m.lodgedBy ?? "—"} against ${m.derivativeRef}.`,
      confirmLabel: "Mark lien",
      fields: [
        { name: "lienReference", label: "Lien reference (as recorded on the account)", required: true },
        { name: "note", label: "Note", kind: "textarea" },
      ],
    },
    success: "Lien marked", reload: onChange,
  });
  const release = () => act.run((v) => collateralJourney.releaseLien(m.id, { note: str(v?.note) }, actor), {
    confirm: {
      title: `Release the lien over cash margin #${m.id}`,
      body: "Releasing withdraws enforceable cover over the derivative exposure.",
      tone: "danger", confirmLabel: "Release lien",
      fields: [{ name: "note", label: "Reason", kind: "textarea", required: true }],
    },
    success: "Lien released", reload: onChange,
  });
  const remark = () => act.run((v) => collateralJourney.markMargin(m.id, {
    markToMarketExposure: Number(v?.mark), asOf: str(v?.asOf) || undefined, note: str(v?.note) || undefined,
  }, actor), {
    confirm: {
      title: `Update the mark · cash margin #${m.id}`,
      body: `Current mark ${money(m.markToMarketExposure, m.currency)}. The cover test is lodged cash against the mark.`,
      confirmLabel: "Update mark",
      fields: [
        { name: "mark", label: `Mark-to-market exposure (${m.currency})`, kind: "number", required: true, min: 0 },
        { name: "asOf", label: "As of", kind: "date" },
        { name: "note", label: "Basis", kind: "textarea" },
      ],
    },
    success: "Mark updated", reload: onChange,
  });
  return (
    <Card title={`Cash margin · holding #${h.id}`}
      sub="Cash lodged against a named derivative under a CSA. Its cover test is the mark, not an LTV; the lien is marked by someone other than the lodger."
      right={<HumanBadge label="SoD · LIEN MARKER ≠ LODGER" />}>
      <StatGrid>
        <Stat label="Lodged cash" value={money(m.lodgedAmount, m.currency)} />
        <Stat label="Mark" value={money(m.markToMarketExposure, m.currency)} />
        <Stat label="Coverage" value={money(m.coverage, m.currency)} tone={m.covered ? undefined : "bad"} />
        <Stat label="Shortfall" value={money(m.shortfall, m.currency)} tone={m.shortfall > 0 ? "bad" : undefined} />
      </StatGrid>
      <KeyValue keyPrefix={`margin-${m.id}`} items={[
        ["Derivative", <span className="ref">{m.derivativeRef}</span>],
        ["Product · margin type", [m.derivativeProduct, m.marginType].filter(Boolean).join(" · ") || "—"],
        ["CSA", m.csaReference ?? "—"],
        ["Lodged by", <span className="ref">{m.lodgedBy ?? "—"}</span>],
        // LIEN_MARKED is the margin's good end state; the shared tone map does not list it.
        ["Lien", <span className="row gap-6"><StatusChip status={m.lienStatus} tone={marked ? "ok" : "warn"} />
          {m.lienReference && <span className="ref">{m.lienReference}</span>}
          {m.lienMarkedBy && <span className="small">by <span className="ref">{m.lienMarkedBy}</span></span>}</span>],
      ]} />
      <div className="row mt-12">
        {!marked && <GateButton size="sm" allowed={!lodger} busy={act.busy} onClick={mark}
          reason={lodger ? `You (${actor}) lodged this margin — a different person must mark the lien (SoD)` : null}>Mark lien…</GateButton>}
        {marked && <GateButton size="sm" kind="danger" allowed={!marker} busy={act.busy} onClick={release}
          reason={marker ? `You (${actor}) marked this lien — a different person must release it (SoD)` : null}>Release lien…</GateButton>}
        <Button size="sm" kind="subtle" busy={act.busy} onClick={remark}>Update mark…</Button>
      </div>
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Card>
  );
}

function CashMarginCard({ cpRef, cp, onDone }: { cpRef: string; cp: any; onDone: (id?: number) => void }) {
  const { actor } = useApp();
  const act = useAction();
  const currencies = useCodes("CURRENCY").map((c) => ({ code: c.code, label: c.label ? `${c.code} · ${c.label}` : c.code }));
  const lodge = () => act.run((v) => collateralJourney.lodgeCashMargin({
    counterpartyRef: cpRef, counterpartyName: cp?.legalName ?? undefined, jurisdiction: cp?.jurisdiction ?? undefined,
    derivativeRef: str(v?.derivativeRef), derivativeProduct: str(v?.derivativeProduct) || undefined,
    marginType: str(v?.marginType), lodgedAmount: Number(v?.lodgedAmount), currency: str(v?.currency),
    markToMarketExposure: str(v?.mark) ? Number(v?.mark) : undefined, csaReference: str(v?.csaReference) || undefined,
    note: str(v?.note) || undefined,
  }, actor), {
    confirm: {
      title: `Lodge cash margin for ${cpRef}`,
      body: "Creates a CASH_MARGIN holding and its margin detail. The lien over it is then marked by a different named human.",
      confirmLabel: "Lodge margin", wide: true,
      fields: [
        { name: "derivativeRef", label: "Derivative reference", required: true },
        { name: "derivativeProduct", label: "Derivative product", kind: "select", options: DERIVATIVE_PRODUCTS },
        { name: "marginType", label: "Margin type", kind: "select", required: true, options: MARGIN_TYPES },
        { name: "lodgedAmount", label: "Cash lodged", kind: "number", required: true, min: 0,
          validate: (x) => (Number(x) > 0 ? null : "Must be positive") },
        { name: "currency", label: "Currency", kind: "select", required: true, options: currencies },
        { name: "mark", label: "Mark-to-market exposure", kind: "number", min: 0, hint: "Optional — blank until the first mark is known" },
        { name: "csaReference", label: "CSA reference" },
        { name: "note", label: "Note", kind: "textarea" },
      ],
    },
    success: "Cash margin lodged",
    onDone: (r: any) => onDone(r?.collateralId ?? r?.holding?.id ?? undefined),
  });
  return (
    <Card title="Cash margin for derivatives"
      sub="Cash lodged against a named derivative under a CSA — its own collateral shape, with its own lien marking and a mark (not an LTV) as its cover test.">
      <div className="row">
        <Button size="sm" kind="subtle" busy={act.busy} onClick={lodge}>Lodge cash margin…</Button>
        <span className="small muted">Select a CASH_MARGIN holding above to see its cover test and lien.</span>
      </div>
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Card>
  );
}

/* ------------------------------------------------------------------ monitoring */

function TriggersCard({ q, scan, onSelect, onChange }: {
  q: AsyncResult<any[]>; scan: any | null; onSelect: (id: number) => void; onChange: () => void;
}) {
  const { actor } = useApp();
  const act = useAction();
  const ack = (i: any) => act.run((v) => collateralJourney.acknowledgeTrigger(i.id, { note: str(v?.note) || undefined }, actor), {
    confirm: {
      title: `Acknowledge trigger #${i.id}`, body: i.summary, confirmLabel: "Acknowledge",
      fields: [{ name: "note", label: "Note", kind: "textarea" }],
    },
    success: "Trigger acknowledged", reload: onChange,
  });
  const close = (i: any) => act.run((v) => collateralJourney.closeTrigger(i.id, { note: str(v?.note) }, actor), {
    confirm: {
      title: `Close trigger #${i.id}`, body: i.summary, tone: "danger", confirmLabel: "Close",
      fields: [{ name: "note", label: "Reason for closing", kind: "textarea", required: true }],
    },
    success: "Trigger closed", reload: onChange,
  });
  const cols: Col<any>[] = [
    { key: "id", header: "#", render: (i) => <span className="ref">#{i.id}</span>, value: (i) => i.id },
    { key: "collateralId", header: "Holding", render: (i) => (
      <Button size="sm" kind="ghost" onClick={() => onSelect(Number(i.collateralId))}>#{i.collateralId}</Button>), value: (i) => i.collateralId },
    { key: "triggerType", header: "Trigger" },
    { key: "phase", header: "Phase", render: (i) => <Badge kind="info">{i.phase}</Badge> },
    // Collateral monitoring severity: BREACH is bad (shared map); WARN is warn.
    { key: "severity", header: "Severity", render: (i) => <StatusChip status={i.severity} /> },
    { key: "status", header: "Status", render: (i) => <StatusChip status={i.status} /> },
    { key: "observedValue", header: "Observed", align: "right", render: (i) => (i.observedValue == null ? "—" : fmt.num(i.observedValue)) },
    { key: "thresholdValue", header: "Threshold", align: "right", render: (i) => (i.thresholdValue == null ? "—" : fmt.num(i.thresholdValue)) },
    { key: "thresholdSource", header: "From", render: (i) => <span className="ref">{i.thresholdSource ?? "—"}</span> },
    { key: "summary", header: "Summary" },
    { key: "raisedAt", header: "Raised", nowrap: true, render: (i) => (i.raisedAt ? fmt.dateTime(i.raisedAt) : "—") },
    { key: "act", header: "", sortable: false, filterable: false, csv: false, render: (i) => (i.status === "CLOSED" ? null : (
      <span className="row gap-6">
        {i.status === "OPEN" && <Button size="sm" kind="subtle" busy={act.busy} onClick={() => ack(i)}>Acknowledge</Button>}
        <Button size="sm" kind="ghost" busy={act.busy} onClick={() => close(i)}>Close</Button>
      </span>)) },
  ];
  const skipped: any[] = scan?.checksSkipped ?? [];
  return (
    <Card title="Monitoring triggers"
      sub="Raised by a deterministic scan from COLLATERAL_MASTER thresholds — advisory items that never move a figure. An unconfigured check does not run."
      right={<DeterministicBadge label="DETERMINISTIC · ADVISORY" />}>
      {scan && (
        <Panel title="Last scan">
          <StatGrid>
            <Stat label="Holdings scanned" value={String(scan.holdingsScanned)} />
            <Stat label="Raised" value={String(scan.raised)} tone={scan.raised > 0 ? "warn" : undefined} />
            <Stat label="Refreshed" value={String(scan.refreshed)} />
            <Stat label="Resolved" value={String(scan.resolved)} />
          </StatGrid>
          <div className="small muted mt-8">Checks run: {(scan.checksRun ?? []).join(", ") || "—"}</div>
          {skipped.length > 0 && (
            <div className="mt-8">
              <DataTable id="cj-skipped-checks" minimal rows={skipped} rowKey={(s) => String(s.triggerType)} columns={[
                { key: "triggerType", header: "Skipped check" },
                { key: "configKey", header: "Config key that enables it", render: (s) => <span className="ref">{s.configKey}</span> },
                { key: "reason", header: "Why" },
              ]} />
            </div>
          )}
        </Panel>
      )}
      <div className="mt-8">
        <DataTable id="cj-triggers" columns={cols} rows={q.data ?? []} rowKey={(i) => String(i.id)} loading={q.loading} error={q.error}
          initialSort={{ key: "id", dir: "desc" }}
          empty={<span className="muted">No monitoring items on this counterparty’s collateral. Run the scan from the header to check.</span>} />
      </div>
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Card>
  );
}

/* ------------------------------------------------------------------ new holding */

function NewHoldingModal({ cpRef, cp, onClose, onDone }: { cpRef: string; cp: any; onClose: () => void; onDone: (id?: number) => void }) {
  const { actor } = useApp();
  const act = useAction();
  const jur = useAsync<any[]>(() => config.jurisdictions(), []);
  const [v, setV] = useState<Record<string, string>>({
    collateralType: "", description: "", marketValue: "", haircut: "", currency: "",
    jurisdiction: cp?.jurisdiction ?? "", valuationDate: "", valuationSource: "", owner: "", location: "", perfectionStatus: "",
  });
  const set = (k: string) => (x: string) => setV((p) => ({ ...p, [k]: x }));
  const hc = Number(v.haircut);
  const problems = [
    !v.collateralType && "type", !v.description.trim() && "description",
    !(Number(v.marketValue) > 0) && "a positive market value",
    (v.haircut === "" || !(hc >= 0 && hc < 1)) && "a haircut in [0, 1)", !v.currency && "currency",
  ].filter(Boolean) as string[];
  const save = () => act.run(() => collateralJourney.createHolding({
    counterpartyRef: cpRef, counterpartyName: cp?.legalName ?? undefined, collateralType: v.collateralType,
    description: v.description.trim(), marketValue: Number(v.marketValue), haircut: hc, currency: v.currency,
    jurisdiction: v.jurisdiction || undefined, valuationDate: v.valuationDate || undefined,
    valuationSource: v.valuationSource.trim() || undefined, owner: v.owner.trim() || undefined,
    location: v.location.trim() || undefined, perfectionStatus: v.perfectionStatus || undefined,
  }, actor), { success: "Obligor-level holding created", onDone: (r: any) => onDone(r?.id) });
  return (
    <Modal title={`New holding · ${cpRef}`} onClose={onClose} wide
      sub="No deal required. The market value captured here is the opening valuation; every later movement routes through the revaluation apply-gate."
      footer={<>
        <Button kind="ghost" onClick={onClose}>Cancel</Button>
        <GateButton allowed={problems.length === 0} reason={problems.length ? `Needs ${problems.join(", ")}` : null} busy={act.busy} onClick={save}>Create holding</GateButton>
      </>}>
      <div className="form-grid">
        <Field label="Type" required><CodeSelect domain="COLLATERAL_TYPE" value={v.collateralType} onChange={set("collateralType")} placeholder="Select" autoSingle={false} /></Field>
        <Field label="Description" required><input value={v.description} onChange={(e) => set("description")(e.target.value)} placeholder="e.g. Warehouse, Plot 14" /></Field>
        <Field label="Market value" required><input type="number" min={0} value={v.marketValue} onChange={(e) => set("marketValue")(e.target.value)} /></Field>
        <Field label="Currency" required><CodeSelect domain="CURRENCY" value={v.currency} onChange={set("currency")} placeholder="Select" applyMasterDefault={false} autoSingle={false} /></Field>
        <Field label="Haircut (fraction)" required hint="The supervisory haircut is stated explicitly — it sets the allocation cap.">
          <input type="number" min={0} max={0.9999} step="0.01" value={v.haircut} onChange={(e) => set("haircut")(e.target.value)} /></Field>
        <Field label="Jurisdiction" error={jur.error ? `Couldn't load jurisdictions: ${jur.error}` : undefined}>
          <Select value={v.jurisdiction} onChange={set("jurisdiction")} placeholder="—" autoSingle={false}
            options={(jur.data ?? []).map((j: any) => ({ code: j.code, label: `${j.code} · ${j.name}` }))} /></Field>
        <Field label="Valuation date"><DatePicker value={v.valuationDate} onChange={set("valuationDate")} /></Field>
        <Field label="Valuation source"><input value={v.valuationSource} onChange={(e) => set("valuationSource")(e.target.value)} placeholder="valuer / report reference" /></Field>
        <Field label="Owner"><input value={v.owner} onChange={(e) => set("owner")(e.target.value)} /></Field>
        <Field label="Location"><input value={v.location} onChange={(e) => set("location")(e.target.value)} /></Field>
        <Field label="Perfection"><Select value={v.perfectionStatus} onChange={set("perfectionStatus")} placeholder="—" autoSingle={false} options={PERFECTION_STATUSES} /></Field>
      </div>
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Modal>
  );
}
