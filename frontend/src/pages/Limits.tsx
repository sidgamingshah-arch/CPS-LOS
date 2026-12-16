import { useMemo, useState } from "react";
import { fmt, limits as L } from "../api";
import { focusTarget, useApp } from "../app-context";
import { useCaseFrame } from "../case-frame-context";
import { useCodes } from "../code-values";
import { isSanctionedDeal, SANCTIONED_LABEL } from "../screens";
import {
  AsyncState, Badge, Button, Card, type Col, DataTable, DeterministicBadge, EntityPicker, Fold, KeyValue,
  NavLink, Notice, PageHeader, Panel, RefusalNotice, RequireCounterparty, StageLink, Stat, StatGrid, StatusChip, SubjectLink,
  TableScroll, Tabs, useAction, useAsync, useCanOpen, useCounterparty, useDeal, useDeals, useFocus,
} from "../ui";
import { CountryLimitsTab, DepartmentLimitsTab, FiTransactionsTab } from "./LimitsCountryFi";
import { ReleaseStatusBlock, useReleaseStatus } from "./LimitReleaseStatus";

/**
 * Limits (contract §12): the counterparty's multi-level limit tree of record, fungibility pools,
 * the product-processor Utilisation actions and the append-only ledger; the book-wide EOD batch;
 * and, beside the tree, country limits, department limits and the FI-transaction maker-checker.
 * The counterparty is the CIF; it defaults to the active deal's counterparty.
 */

type TabKey = "tree" | "country" | "department" | "fi";
const TABS: { key: TabKey; label: string }[] = [
  { key: "tree", label: "Tree" },
  { key: "country", label: "Country limits" },
  { key: "department", label: "Department limits" },
  { key: "fi", label: "FI transactions" },
];
const isTab = (t?: string): t is TabKey => TABS.some((x) => x.key === t);

const money = (v: number | null | undefined, ccy?: string | null) => (v == null ? "—" : fmt.money(v, ccy ?? ""));

export default function Limits() {
  const [tab, setTab] = useState<TabKey>("tree");
  const [country, setCountry] = useState<string | undefined>();
  const [fiFocus, setFiFocus] = useState<string | undefined>();
  const eod = useEodActions();

  // tab:tree|country|department|fi (optionally ":<id>") and country:<code> (CommandPalette).
  useFocus("tab", (v) => {
    const { name, id } = focusTarget(v);
    if (!isTab(name)) return;
    setTab(name);
    if (name === "fi") setFiFocus(id);
  });
  useFocus("country", (c) => { setTab("country"); setCountry(c.toUpperCase()); });

  return (
    <div className="stack">
      <PageHeader lanes={["human", "det"]} context="counterparty"
        actions={<>
          <Button onClick={eod.runEod} busy={eod.busy}>Run EOD</Button>
          <Button kind="ghost" onClick={eod.refreshFx} busy={eod.busy}>Refresh FX…</Button>
        </>} />
      {eod.refusal && <RefusalNotice message={eod.refusal} />}
      <Tabs tabs={TABS} active={tab} onChange={(k) => setTab(k as TabKey)} />
      {tab === "tree" && (
        <>
          <RequireCounterparty title="Pick a counterparty to load its limit tree"
            sub="Choose the counterparty (CIF) above, open a deal to use its counterparty, or build a tree from an approved deal below.">
            {(cpRef, cp) => <TreeSection cif={cpRef} cp={cp} />}
          </RequireCounterparty>
          <BuildFromDeal />
          <EodPanel lastRun={eod.lastRun} onSelect={eod.setLastRun} reloadKey={eod.reloadKey} />
          <RelatedLinks />
        </>
      )}
      {tab === "country" && <CountryLimitsTab country={country} onCountry={setCountry} />}
      {tab === "department" && <DepartmentLimitsTab country={country} onCountry={setCountry} />}
      {tab === "fi" && <FiTransactionsTab focusId={fiFocus} />}
    </div>
  );
}

/** CAD → Disbursement → Limits (contract §13.3), plus the FI renewal by country. */
function RelatedLinks() {
  const disb = useCanOpen("disbursement");
  const icr = useCanOpen("icrcountry");
  if (!disb && !icr) return null;
  return (
    <div className="row small muted">
      {disb && <span>Drawdowns book UTILISE from <NavLink to="disbursement">Disbursement & CPs</NavLink>.</span>}
      {icr && <span>FI renewals by country run in <NavLink to="icrcountry">Country FI Review (ICR)</NavLink>.</span>}
    </div>
  );
}

/* ------------------------------------------------------------------ EOD (book-wide header actions) */

function useEodActions() {
  const ctx = useApp();
  const act = useAction();
  const fxv = useAsync(() => L.eodFx(), []);
  const codes = useCodes("CURRENCY");
  const [lastRun, setLastRun] = useState<number | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const base = fxv.data?.base as string | undefined;

  const refreshFx = () => act.run(
    (v) => L.eodRefreshFx({ currency: String(v!.currency), rate: Number(v!.rate) }, ctx.actor),
    {
      confirm: {
        title: "Refresh an FX rate",
        body: <>Today&apos;s mid-market rate for one unit of the currency, in the base currency{base ? <> (<b>{base}</b>)</> : null}. The next EOD run marks sanctioned limits to it.
          {fxv.data?.rates && <> Current: {Object.entries(fxv.data.rates).map(([k, r]) => `${k} ${r}`).join(" · ")}.</>}</>,
        confirmLabel: "Refresh rate",
        fields: [
          { name: "currency", label: "Currency", kind: "select", required: true,
            options: codes.filter((c) => c.code !== base).map((c) => ({ code: c.code, label: `${c.code} · ${c.label}` })) },
          { name: "rate", label: `Rate in ${base ?? "base currency"}`, kind: "number", required: true,
            validate: (x) => (Number(x) > 0 ? null : "Must be greater than zero") },
        ],
      },
      success: (r: any) => `${r.currency}: ${r.previous} → ${r.current}`,
      reload: () => { fxv.reload(); setReloadKey((k) => k + 1); },
    });

  const runEod = () => act.run(() => L.eodRun(ctx.actor), {
    confirm: {
      title: "Run the EOD batch",
      body: "Marks every sanctioned limit line to today's FX and reconciles the utilisation ledger against the recorded balances, across the whole book. The run and every revaluation are recorded in the run history.",
      confirmLabel: "Run EOD",
    },
    success: (r: any) => `EOD #${r.id}: ${r.revaluedCount} revalued · Δ ${money(r.revaluationDeltaBase, base)} · ${r.varianceCount} variance(s)`,
    onDone: (r: any) => { setLastRun(r.id); setReloadKey((k) => k + 1); },
  });

  return { refreshFx, runEod, busy: act.busy, refusal: act.refusal, lastRun, setLastRun, reloadKey };
}

function EodPanel({ lastRun, onSelect, reloadKey }: { lastRun: number | null; onSelect: (id: number) => void; reloadKey: number }) {
  const fxv = useAsync(() => L.eodFx(), [reloadKey]);
  const runs = useAsync(() => L.eodRuns(), [reloadKey]);
  const selected = lastRun;
  const detail = useAsync(() => (selected ? L.eodRunDetail(selected) : Promise.resolve(null)), [selected, reloadKey]);
  const base = fxv.data?.base as string | undefined;
  const latest = runs.data?.[0];

  const runCols: Col<any>[] = [
    { key: "id", header: "Run", nowrap: true, render: (r) => <span className="ref">#{r.id}</span>, value: (r) => r.id },
    { key: "runDate", header: "Date", nowrap: true, render: (r) => fmt.date(r.runDate), value: (r) => r.runDate ?? "" },
    { key: "runBy", header: "By", nowrap: true },
    { key: "revaluedCount", header: "Revalued", align: "right" },
    { key: "revaluationDeltaBase", header: `Δ ${base ?? "base"}`, align: "right", nowrap: true,
      render: (r) => money(r.revaluationDeltaBase, base), value: (r) => r.revaluationDeltaBase ?? 0 },
    { key: "varianceCount", header: "Variances", align: "right",
      render: (r) => (r.varianceCount > 0 ? <StatusChip status="DOES_NOT_RECONCILE" label={`${r.varianceCount} VARIANCE(S)`} /> : "0"),
      value: (r) => r.varianceCount ?? 0 },
    { key: "completedAt", header: "Completed", nowrap: true, render: (r) => fmt.dateTime(r.completedAt), value: (r) => r.completedAt ?? "" },
  ];
  const revalCols: Col<any>[] = [
    { key: "code", header: "Line", nowrap: true, render: (r) => <b>{r.code}</b> },
    { key: "currency", header: "Ccy", nowrap: true },
    { key: "sanctionedAmount", header: "Sanctioned", align: "right", nowrap: true, render: (r) => money(r.sanctionedAmount, r.currency), value: (r) => r.sanctionedAmount ?? 0 },
    { key: "oldBase", header: `Old ${base ?? "base"}`, align: "right", nowrap: true, render: (r) => money(r.oldBase, base), value: (r) => r.oldBase ?? 0 },
    { key: "newBase", header: `New ${base ?? "base"}`, align: "right", nowrap: true, render: (r) => money(r.newBase, base), value: (r) => r.newBase ?? 0 },
    { key: "delta", header: "Δ", align: "right", nowrap: true, render: (r) => money(r.delta, base), value: (r) => r.delta ?? 0 },
    { key: "fxRate", header: "Rate", align: "right" },
  ];
  const varCols: Col<any>[] = [
    { key: "code", header: "Line", nowrap: true, render: (v) => <b>{v.code}</b> },
    { key: "scope", header: "Scope", render: (v) => <Badge kind="info">{v.scope}</Badge> },
    { key: "field", header: "Field", nowrap: true },
    { key: "recorded", header: "Recorded", align: "right", nowrap: true, render: (v) => money(v.recorded, base), value: (v) => v.recorded ?? 0 },
    { key: "computed", header: "Computed", align: "right", nowrap: true, render: (v) => money(v.computed, base), value: (v) => v.computed ?? 0 },
    { key: "variance", header: "Δ", align: "right", nowrap: true, render: (v) => money(v.variance, base), value: (v) => v.variance ?? 0 },
    { key: "finding", header: "Finding", render: (v) => <StatusChip status={Math.abs(v.variance ?? 0) > 0 ? "DOES_NOT_RECONCILE" : "RECONCILES"} /> },
  ];

  return (
    <Card title="EOD batch · FX revaluation and ledger reconciliation"
      sub="Run from the page header. Marks sanctioned limits to today's FX and reconciles the utilisation ledger; variances surface for the ops desk."
      right={<DeterministicBadge label="OF RECORD" />}>
      <div className="stack">
        {fxv.error && <Notice kind="err" title="Couldn't load the FX rates">{fxv.error}</Notice>}
        <KeyValue items={[
          [`Rates (base ${base ?? "—"})`, fxv.data
            ? <span className="mono small">{Object.entries(fxv.data.rates ?? {}).map(([k, v]) => `${k} ${v}`).join(" · ")}</span>
            : (fxv.loading ? "Loading…" : "—")],
          ["Rates refreshed", fxv.data?.lastRefreshedAt ? `${fmt.dateTime(fxv.data.lastRefreshedAt)} · ${fxv.data.lastRefreshedBy ?? "—"}` : "—"],
          ["Last EOD", latest ? `#${latest.id} · ${fmt.date(latest.runDate)} · ${latest.revaluedCount} revalued · ${latest.varianceCount} variance(s)` : "—"],
          ["Net revaluation Δ", latest ? money(latest.revaluationDeltaBase, base) : "—"],
        ]} />
        <AsyncState q={runs} what="EOD runs" isEmpty={(d) => d.length === 0}
          empty={{ title: "No EOD run yet", sub: "Run EOD from the page header." }}>
          {(rows) => (
            <Fold label="Show the EOD run history" count={rows.length} forceOpen={selected != null}>
              <DataTable id="limits-eod-runs" columns={runCols} rows={rows} rowKey={(r) => String(r.id)} initialPageSize={8}
                initialSort={{ key: "id", dir: "desc" }} onRowClick={(r) => onSelect(r.id)}
                rowClassName={(r) => (r.id === selected ? "is-selected" : undefined)} />
              {selected && (
                <AsyncState q={detail} what={`EOD run #${selected}`}>
                  {(d: any) => (
                    <div className="grid cols-2">
                      <Panel title={`Revaluations · run #${selected}`}>
                        {(d.revaluations ?? []).length === 0
                          ? <div className="muted">No revaluations in this run.</div>
                          : <DataTable id="limits-eod-revals" columns={revalCols} rows={d.revaluations} rowKey={(r) => String(r.id)} />}
                      </Panel>
                      <Panel title={`Reconciliation variances · run #${selected}`}>
                        {(d.variances ?? []).length === 0
                          ? <div className="muted">No variances — the ledger reconciles for this run.</div>
                          : <DataTable minimal id="limits-eod-vars" columns={varCols} rows={d.variances} rowKey={(v) => String(v.id)} />}
                      </Panel>
                    </div>
                  )}
                </AsyncState>
              )}
            </Fold>
          )}
        </AsyncState>
      </div>
    </Card>
  );
}

/* ------------------------------------------------------------------ build from deal */

function BuildFromDeal() {
  const ctx = useApp();
  const act = useAction();
  const { cpRef } = useCounterparty();
  const { deals, loading } = useDeals();
  // Inside the case frame the deal is the case (case navigation, docs/CASE-NAV-PLAN.md §6.1, unit U4): no Deal
  // picker, the case's own deal read-only, with the same eligibility check the picker applied.
  const frame = useCaseFrame();
  const { deal: caseDeal } = useDeal();
  const [picked, setPicked] = useState<string | null>(null);
  const eligible = useMemo(() => deals.filter((d) => isSanctionedDeal(d) && (!cpRef || d.counterpartyRef === cpRef)), [deals, cpRef]);
  const items = eligible.map((d) => ({ id: d.reference, label: d.reference, sublabel: d.counterpartyName ?? undefined, meta: String(d.status ?? "").replace(/_/g, " ") }));
  // The active deal is the default when it is eligible here; the human may pick another.
  const activeEligible = ctx.ref && eligible.some((d) => d.reference === ctx.ref) ? ctx.ref : null;
  const ref = frame ? activeEligible : picked ?? activeEligible;

  const build = () => {
    if (!ref) return;
    act.run(() => L.build(ref, ctx.actor), {
      confirm: {
        title: `Build the limit tree from ${ref}`,
        body: "Builds the counterparty's limit tree of record from the deal's proposed facilities and sublimits. A deal's tree is built once.",
        confirmLabel: "Build tree",
      },
      success: (t: any) => `Built the limit tree for ${t.cif} with ${t.nodes?.length ?? 0} node(s)`,
      conflict: (m) => `${m} — open it on the Tree tab.`,
      onDone: (t: any) => { if (t?.cif) ctx.setCounterparty(t.cif); },
    });
  };

  if (frame) {
    const caseRef = frame.ref;
    const row = deals.find((d) => d.reference === caseRef) ?? (caseDeal?.reference === caseRef ? caseDeal : null);
    const status = row?.status ? String(row.status).replace(/_/g, " ") : null;
    const rel = frame.state?.ref === caseRef ? frame.state.facts.release : null;
    // Once limit-service holds the case's tree a second build is refused: that fact stays in view, the build folds.
    const built = rel?.s === "ok" && rel.v.totalNodes > 0 ? (
      <div className="small muted">
        limit-service already holds a tree of {rel.v.totalNodes} node{rel.v.totalNodes === 1 ? "" : "s"} for {caseRef}; a deal&apos;s tree is built once (a second build is refused).
      </div>
    ) : null;
    const body = (
      <div className="stack" data-build-from-case={caseRef}>
        <div className="small">
          Builds the limit tree from <span className="ref">{caseRef}</span> (this case)
          {row?.counterpartyName ? <> · {row.counterpartyName}</> : null}
          {status ? <> · deal status (origination) {status}</> : null}.
        </div>
        {!ref && (loading && !row
          ? <div className="small muted">Reading the deal&apos;s status…</div>
          : <Notice kind="info">
            {caseRef} {status ? <>reads {status}</> : <>states no status</>}: a limit tree is built only from an approved deal.{" "}
            <StageLink stage="review">Review &amp; sanction</StageLink> shows where its decision stands.
          </Notice>)}
        <div className="row">
          <Button kind="ghost" onClick={build} disabled={!ref} busy={act.busy}>Build tree</Button>
        </div>
      </div>
    );
    return (
      <Card title="Build a limit tree from this case" sub={`Builds only from ${SANCTIONED_LABEL}.`}>
        {act.refusal && <RefusalNotice message={act.refusal} />}
        {built}
        {built ? <Fold label="Show the tree build">{body}</Fold> : body}
      </Card>
    );
  }

  return (
    <Card title="Build a limit tree from a deal" sub={`Lists ${SANCTIONED_LABEL}${cpRef ? ` of ${cpRef}` : ""}.`}>
      <div className="stack">
        {act.refusal && <RefusalNotice message={act.refusal} />}
        <div className="form-grid">
          <EntityPicker label="Deal" items={items} value={ref} onChange={(id) => setPicked(id)} loading={loading && deals.length === 0}
            recentIds={ctx.recentDeals} placeholder={eligible.length ? "Select an approved deal" : "No approved deal"} />
        </div>
        <div className="row">
          <Button kind="ghost" onClick={build} disabled={!ref} busy={act.busy}>Build tree</Button>
        </div>
      </div>
    </Card>
  );
}

/* ------------------------------------------------------------------ the tree */

function TreeSection({ cif, cp }: { cif: string; cp: any }) {
  const tree = useAsync(() => L.view(cif), [cif]);
  const ledger = useAsync(() => L.ledger(cif), [cif]);
  const reload = () => { tree.reload(); ledger.reload(); };
  // Limit nodes carry no deal reference, so the way back to a deal is the counterparty's Deals
  // (§13.3) — plus the active deal's workspace when that deal belongs to this CIF.
  const { deal: active } = useDeal();
  const activeHere: string | undefined = active?.reference
    && (active.counterpartyRef === cif || String(active.counterpartyId ?? "") === cif) ? active.reference : undefined;
  return (
    <>
      <Card title="Limit tree" sub={`${cp?.legalName ?? cif} · CIF ${cif}`} right={<DeterministicBadge label="OF RECORD" />}>
        <div className="row small mb-8">
          <NavLink to="deals" withoutDeal opts={{ filter: `counterparty:${cif}` }} kind="chip">Deals for this counterparty</NavLink>
          {activeHere && <NavLink to="workspace" deal={activeHere} kind="chip">Deal Workspace · {activeHere}</NavLink>}
        </div>
        <AsyncState q={tree} what={`the limit tree for ${cif}`} isEmpty={(t: any) => (t.nodes ?? []).length === 0}
          empty={{ title: `No limit tree for ${cif} yet`, sub: "Build it from an approved deal below." }}>
          {(t: any) => <TreeView tree={t} reload={reload} />}
        </AsyncState>
        {/* The release posture is per DEAL (limit nodes carry no deal reference in this view), so it
            is shown for the active deal when that deal belongs to this CIF. */}
        {activeHere && <DealReleaseStatus reference={activeHere} reloadKey={tree.data} />}
      </Card>
      <Card title="Utilisation ledger" sub="Append-only — every UTILISE / RELEASE / RESERVE / REVERSAL recorded." right={<DeterministicBadge label="OF RECORD" />}>
        <AsyncState q={ledger} what="the utilisation ledger" isEmpty={(d) => d.length === 0}
          empty={{ title: "No utilisation recorded yet", sub: "Drawdowns and product-processor actions post here." }}>
          {(rows) => (
            <Fold label="Show the ledger entries" count={rows.length}>
              <LedgerTable rows={rows} nodes={tree.data?.nodes ?? []} base={tree.data?.baseCurrency} />
            </Fold>
          )}
        </AsyncState>
      </Card>
    </>
  );
}

/** limit-service's release-status for one deal: SANCTIONED / ACTIVE node counts and who released them. */
function DealReleaseStatus({ reference, reloadKey }: { reference: string; reloadKey: unknown }) {
  const q = useReleaseStatus(reference, [reloadKey]);
  return (
    <div className="mt-12">
      <Panel title={`Release status · ${reference}`}>
        <ReleaseStatusBlock reference={reference} q={q} />
      </Panel>
    </div>
  );
}

function LedgerTable({ rows, nodes, base }: { rows: any[]; nodes: any[]; base?: string }) {
  const byId = useMemo(() => new Map(nodes.map((n: any) => [n.id, n])), [nodes]);
  const cols: Col<any>[] = [
    { key: "createdAt", header: "When", nowrap: true, render: (u) => fmt.dateTime(u.createdAt), value: (u) => u.createdAt ?? "" },
    { key: "line", header: "Line", nowrap: true, render: (u) => {
      const n = byId.get(u.limitNodeId);
      return n ? <><b>{n.code}</b> · <span className="ref">{n.reference}</span></> : <span className="ref">node {u.limitNodeId}</span>;
    }, value: (u) => byId.get(u.limitNodeId)?.reference ?? String(u.limitNodeId) },
    { key: "action", header: "Action", render: (u) => <Badge kind="info">{u.action}</Badge>, value: (u) => u.action ?? "" },
    { key: "amount", header: "Amount", align: "right", nowrap: true, render: (u) => money(u.amount, u.currency), value: (u) => u.amount ?? 0 },
    { key: "baseAmount", header: `Amount (${base ?? "base"})`, align: "right", nowrap: true, render: (u) => money(u.baseAmount, base), value: (u) => u.baseAmount ?? 0 },
    { key: "status", header: "Status", render: (u) => <>
      <StatusChip status={u.status} />{u.overrideApplied && <> <Badge kind="warn">OVERRIDE</Badge></>}
    </>, value: (u) => u.status ?? "" },
    { key: "transactionRef", header: "Transaction", nowrap: true, render: (u) => (u.transactionRef ? <span className="ref">{u.transactionRef}</span> : "—") },
    { key: "productProcessor", header: "Processor", render: (u) => u.productProcessor ?? "—" },
    { key: "message", header: "Note", render: (u) => <span className="small muted">{u.message || ""}</span>, value: (u) => u.message ?? "" },
  ];
  return <DataTable id="limits-ledger" initialSort={{ key: "createdAt", dir: "desc" }} columns={cols} rows={rows} rowKey={(u) => String(u.id)} />;
}

function TreeView({ tree, reload }: { tree: any; reload: () => void }) {
  const base: string = tree.baseCurrency;
  const nodes: any[] = tree.nodes ?? [];
  return (
    <div className="stack">
      <StatGrid>
        <Stat label={`Sanctioned (${base})`} value={money(tree.totalSanctionedBase, base)} />
        <Stat label={`Outstanding (${base})`} value={money(tree.totalOutstandingBase, base)} />
        <Stat label={`Available (${base})`} value={money(tree.totalAvailableBase, base)} />
      </StatGrid>
      <KeyValue items={[["Counterparty", <SubjectLink type="Counterparty" id={tree.cif} />]]} />
      {(tree.interchangeabilityGroups ?? []).length > 0 && (
        <Panel title="Fungibility pools">
          <KeyValue keyPrefix="pool" items={tree.interchangeabilityGroups.map((g: any) => [
            <Badge key="k" kind="info">{g.groupKey}</Badge>,
            <span key="v">combined cap <b>{money(g.combinedCap, base)}</b>
              {g.combinedOutstanding != null && <> · outstanding {money(g.combinedOutstanding, base)}</>} · members {(g.members ?? []).join(", ")}</span>,
          ])} />
        </Panel>
      )}
      <TableScroll>
        {/* ui-contract: allow raw-table — a tree table: rows keep their parent/child order and indentation */}
        <table>
          <thead><tr>
            <th>Line</th><th>Reference</th><th>Ccy</th><th className="num">Sanctioned</th><th className="num">Sanctioned ({base})</th>
            <th className="num">Outstanding ({base})</th><th className="num">Available ({base})</th><th>Type</th><th>Status</th><th>Action</th>
          </tr></thead>
          <tbody>
            {nodes.map((n: any) => (
              <tr key={n.id}>
                {/* data-driven geometry: indentation by tree level */}
                <td className="nowrap" style={{ paddingLeft: 8 + n.level * 16 }}>
                  <b>{n.code}</b>{n.fungible && <span title="fungible"> ↔</span>}
                </td>
                <td><span className="ref">{n.reference}</span></td>
                <td className="mono">{n.currency}</td>
                <td className="num nowrap">{money(n.sanctioned, n.currency)}</td>
                <td className="num nowrap">{money(n.baseAmount, base)}</td>
                <td className="num nowrap">{money(n.outstanding, base)}</td>
                <td className="num nowrap">{money(n.available, base)}</td>
                {/* REV / TERM states the flag the ledger applies. A separate "?" chip marks a flag that
                    is a DEFAULT rather than a determination (nothing could resolve the product type):
                    the same `false` means "does not revolve" and "unresolved", which lead to opposite
                    utilisation measures. The explicit `=== false` keeps an older backend unchanged. */}
                <td className="nowrap">
                  <Badge kind={n.revolvingDetermined === false ? "warn" : "info"}>{n.revolving ? "REV" : "TERM"}</Badge>
                  {n.revolvingDetermined === false && (
                    <> <span className="badge warn" title={`revolvingSource=${n.revolvingSource} — this flag is a DEFAULT, not a determination. The line is measured on ${n.revolving ? "its current balance (outstanding)" : "cumulativeDrawn, which a RELEASE never reduces"}.`}>?</span></>
                  )}
                  {n.interchangeableGroup && <> <Badge kind="info">{n.interchangeableGroup}</Badge></>}
                </td>
                <td>
                  {/* tone override: a SANCTIONED node is refused for utilisation until a named human
                      releases it (release_required_for_utilisation) — not in the shared vocabulary */}
                  {n.status === "SANCTIONED"
                    ? <StatusChip status="SANCTIONED" tone="warn" label="SANCTIONED · AWAITING RELEASE" />
                    : <StatusChip status={n.status} />}
                </td>
                <td>
                  {n.level > 0 && <NodeActions cif={tree.cif} node={n} base={base} reload={reload} />}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </TableScroll>
    </div>
  );
}

function NodeActions({ cif, node, base, reload }: { cif: string; node: any; base: string; reload: () => void }) {
  const ctx = useApp();
  const act = useAction();
  const codes = useCodes("CURRENCY");
  const currencies = codes.map((c) => ({ code: c.code, label: `${c.code} · ${c.label}` }));
  if (node.currency && !currencies.some((c) => c.code === node.currency)) currencies.unshift({ code: node.currency, label: node.currency });
  const frozen = node.status === "FROZEN";

  const utilise = (action: "UTILISE" | "RELEASE") => act.run(async (v) => {
    const r = await L.utilise({
      cif, productProcessor: "UI",
      actions: [{ lineId: node.reference, action, amount: Number(v!.amount), currency: String(v!.currency) }],
    }, ctx.actor);
    const res = r?.results?.[0];
    if (!res?.success) throw Object.assign(new Error(`${action} rejected: ${res?.message ?? "limit-service refused the action"}`), { status: 422 });
    return res;
  }, {
    confirm: {
      title: `${action} on ${node.code} · ${node.reference}`,
      body: <>Available on this line: <b>{money(node.available, base)}</b>. The amount posts to the append-only ledger of record in the currency you choose (default: the line currency{node.currency ? <> <b>{node.currency}</b></> : null}).</>,
      confirmLabel: action === "UTILISE" ? "Utilise" : "Release",
      fields: [
        { name: "amount", label: "Amount", kind: "number", required: true,
          validate: (x) => (Number(x) > 0 ? null : "Must be greater than zero") },
        { name: "currency", label: "Currency", kind: "select", required: true, options: currencies, initial: node.currency ?? undefined },
      ],
    },
    success: (res: any) => `${action} OK · new available ${money(res.newAvailable, base)}`,
    reload,
  });

  const freeze = () => act.run(
    (v) => (frozen ? L.unfreeze(node.id, ctx.actor) : L.freeze(node.id, { reason: String(v!.reason).trim() }, ctx.actor)),
    {
      confirm: frozen ? {
        title: `Unfreeze ${node.code} · ${node.reference}`,
        body: "The line accepts utilisations again.",
        confirmLabel: "Unfreeze",
      } : {
        title: `Freeze ${node.code} · ${node.reference}`, tone: "danger",
        body: "A frozen line refuses every new utilisation until it is unfrozen.",
        confirmLabel: "Freeze",
        fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
      },
      success: frozen ? "Line unfrozen" : "Line frozen",
      reload,
    });

  return (
    <div className="row gap-6 nowrap">
      <Button kind="subtle" size="sm" onClick={() => utilise("UTILISE")} disabled={frozen} busy={act.busy}>UTILISE</Button>
      <Button kind="subtle" size="sm" onClick={() => utilise("RELEASE")} busy={act.busy}>RELEASE</Button>
      <Button kind={frozen ? "subtle" : "danger"} size="sm" onClick={freeze} busy={act.busy}>{frozen ? "Unfreeze" : "Freeze"}</Button>
    </div>
  );
}
