import { useState } from "react";
import { mis, fmt, portfolio } from "../api";
import { useApp } from "../app-context";
import {
  type AsyncResult, AsyncState, Button, Card, CodeSelect, type Col, DataTable, DeterministicBadge, ErrorState, Field, Fold, LoadingState,
  NavLink, Notice, PageHeader, Panel, Stat, StatGrid, StatusChip, SubjectLink, useAction, useAsync,
} from "../ui";
import {
  BandChip, BandSummary, BookAmount, BookBasisChip, BookBasisLine, type BookTruth, BookWarnings, CcyList, CountTable,
  CurrencyBreakdown, DaysOnBookTable, DistTable, ExcludedExposures, JurisdictionSelect, isMixed, limitTruth,
  materialThreshold, NotStatedBreakdown, totalsTruth, truthCcy,
} from "./BookShared";

/*
 * Portfolio MIS — composition, RAROC variance, ECL, days on book, the watchlist and concentration,
 * quoted verbatim from portfolio-service (deterministic aggregations over the figures of record).
 * Every drill opens Exposures with a FILTER (contract §2.5) and never moves the active deal; the
 * jurisdiction for the concentration packs comes from config, never a literal.
 */
export default function Mis() {
  const { nav } = useApp();
  const [jur, setJur] = useState("");
  const dash = useAsync(() => mis.dashboard(), []);
  const ecl = useAsync(() => mis.eclByStage(), []);
  const multi = useAsync(() => (jur ? portfolio.concentrationMulti(jur) : Promise.resolve(null)), [jur]);
  const drill = (filter: string) => nav("exposures", undefined, { filter });

  return (
    <div className="stack">
      <PageHeader lanes={["det"]} status={dash.data?.composition ? <BookBasisChip t={totalsTruth(dash.data.composition)} /> : undefined}
        context={<div className="form-grid"><JurisdictionSelect value={jur} onChange={setJur} /></div>} />

      <AsyncState q={dash} what="the MIS dashboard">
        {(d: any) => <MisBody d={d} drill={drill} />}
      </AsyncState>

      <Card title="ECL by stage × jurisdiction"
        sub="Reported provision per jurisdiction policy, by ECL stage. Click a row to list that jurisdiction's exposures."
        right={<span className="row gap-6"><DeterministicBadge label="OF RECORD" />{ecl.data && <BookBasisChip t={totalsTruth(ecl.data)} />}</span>}>
        <AsyncState q={ecl} what="ECL by stage"
          isEmpty={(e: any) => !e?.byJurisdictionStage || Object.keys(e.byJurisdictionStage).length === 0}
          empty={{ title: "No ECL computed yet", sub: "ECL by stage appears once exposures are booked and their ECL is run." }}>
          {(e: any) => {
            const t = totalsTruth(e);
            return (
              <>
                <EclTable byJs={e.byJurisdictionStage} byJsCcy={e.byJurisdictionStageCurrency} t={t} onPick={(j) => drill(`jurisdiction:${j}`)} />
                <div className="mt-8"><BookBasisLine t={t} what="Provisions" chip={false} /></div>
                <BookWarnings t={t} />
              </>
            );
          }}
        </AsyncState>
      </Card>

      <ConcentrationCard q={multi} jur={jur} />

      {/* The dashboard's own state (loading / error) is stated once, above; these follow it. */}
      {dash.data && <BookActivity d={dash.data} drill={drill} />}

      <ConcentrationStressCard jur={jur} />
    </div>
  );
}

function MisBody({ d, drill }: { d: any; drill: (f: string) => void }) {
  const comp = d.composition || {};
  const variance = d.rarocVariance || {};
  const watch = d.watchlist || {};
  const threshold = materialThreshold(variance);
  const total = typeof comp.totalEad === "number" ? comp.totalEad : null;
  const scrollTo = (id: string) => {
    const el = document.getElementById(id);
    const fold = el?.closest("details");
    if (fold && !fold.open) fold.open = true;
    el?.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  const ct = totalsTruth(comp);
  const compRight = <span className="row gap-6"><DeterministicBadge /><BookBasisChip t={ct} /></span>;

  return (
    <>
      <StatGrid>
        <Stat label="Booked exposures" value={comp.exposureCount ?? "—"} onClick={() => drill("all")} title="Open the full exposure list" />
        <Stat label="Total EAD" value={<BookAmount v={comp.totalEad} t={ct} />} onClick={() => drill("all")} title="Open the full exposure list" />
        <Stat label="RAROC variance (avg)"
          value={variance.averageVariance != null ? fmt.pct(variance.averageVariance, 2) : "—"}
          delta={threshold == null ? undefined : variance.materialMisses ? `${variance.materialMisses} material miss(es)` : "within tolerance"}
          tone={threshold == null ? undefined : variance.materialMisses ? "bad" : "ok"}
          onClick={() => scrollTo("mis-raroc")} title="Jump to RAROC variance" />
        <Stat label="Open EWS signals" value={watch.openCount ?? 0}
          tone={(watch.openCount ?? 0) > 0 ? "warn" : undefined}
          onClick={() => scrollTo("mis-watch")} title="Jump to the watchlist summary" />
      </StatGrid>
      <div><BookBasisLine t={ct} what="Composition figures" chip={false} /></div>
      <CurrencyBreakdown id="mis-comp-ccy" t={ct} counts={comp.exposureCountByCurrency}
        measures={[{ key: "ead", header: "EAD", map: comp.eadByCurrency }]} />
      <BookWarnings t={ct} />

      <div className="grid cols-2">
        <Card title="Composition by segment" sub="EAD per segment — click to list." right={compRight}>
          <DistTable id="mis-comp-segment" keyHeader="Segment" map={comp.bySegment} total={total} t={ct} byCcy={comp.bySegmentCurrency} onPick={(k) => drill(`segment:${k}`)} />
        </Card>
        <Card title="Composition by grade of record" sub="EAD per internal grade — click to list." right={compRight}>
          <DistTable id="mis-comp-grade" keyHeader="Grade" map={comp.byGrade} total={total} t={ct} byCcy={comp.byGradeCurrency} onPick={(k) => drill(`grade:${k}`)} />
        </Card>
        <Card title="Composition by jurisdiction" sub="EAD per regime — click to list." right={compRight}>
          <DistTable id="mis-comp-jurisdiction" keyHeader="Jurisdiction" map={comp.byJurisdiction} total={total} t={ct} byCcy={comp.byJurisdictionCurrency} onPick={(k) => drill(`jurisdiction:${k}`)} />
        </Card>
        <Card title="Composition by status" sub="EAD per exposure status — click to list." right={compRight}>
          <DistTable id="mis-comp-status" keyHeader="Status" map={comp.byStatus} total={total} t={ct} byCcy={comp.byStatusCurrency} onPick={(k) => drill(`status:${k}`)} />
        </Card>
      </div>

      <RarocVarianceCard variance={variance} threshold={threshold} />
    </>
  );
}

/** Days on book and the watchlist summary — the open EWS signals the tile counts — behind one fold. */
function BookActivity({ d, drill }: { d: any; drill: (f: string) => void }) {
  const ageing = d.pipelineAgeing || {};
  const watch = d.watchlist || {};
  return (
    <Fold label="Show days on book and the watchlist summary">
      <div className="grid cols-2">
        <Card title="Days on book" sub="Average days on book by exposure status — click to list." right={<DeterministicBadge />}>
          <DaysOnBookTable id="mis-days-on-book" ageing={ageing} onPick={(k) => drill(`status:${k}`)} />
        </Card>
        <Card id="mis-watch" title="Watchlist summary" sub="Open early-warning signals; a named human dispositions each one." right={<DeterministicBadge />}>
          <h4 className="mb-8">By severity</h4>
          <CountTable id="mis-watch-severity" keyHeader="Severity" asStatus map={watch.bySeverity} empty="No open signals." />
          <h4 className="mt-12 mb-8">By signal type</h4>
          <CountTable id="mis-watch-signaltype" keyHeader="Signal" map={watch.bySignalType} empty="No open signals." />
          <div className="row mt-12">
            <NavLink to="dashboard" kind="chip">Watchlist on Portfolio Dashboard</NavLink>
            <NavLink to="monitoring" kind="chip">Deferrals & Conditions (MER)</NavLink>
            <NavLink to="exceptions" kind="chip">Exceptions & Reminders</NavLink>
          </div>
        </Card>
      </div>
    </Fold>
  );
}

function RarocVarianceCard({ variance, threshold }: { variance: any; threshold: number | null }) {
  const { nav } = useApp();
  const rows: any[] = (variance.worstByVariance ?? []).map((r: any, i: number) => ({ ...r, _k: `${r.reference}:${r.period}:${i}` }));
  const cols: Col<any>[] = [
    { key: "reference", header: "Deal", nowrap: true, render: (r) => <SubjectLink type="Application" id={r.reference} />, value: (r) => r.reference ?? "" },
    { key: "period", header: "Period", value: (r) => r.period ?? "" },
    { key: "projectedRaroc", header: "RAROC · at origination", align: "right", render: (r) => fmt.pct(r.projectedRaroc, 2), value: (r) => r.projectedRaroc ?? 0 },
    { key: "actualRaroc", header: "RAROC · actual", align: "right", render: (r) => fmt.pct(r.actualRaroc, 2), value: (r) => r.actualRaroc ?? 0 },
    { key: "variance", header: "Δ", align: "right", render: (r) => fmt.pct(r.variance, 2), value: (r) => r.variance ?? 0 },
    { key: "absVariancePct", header: "|Δ| / at origination", align: "right", render: (r) => fmt.pct(r.absVariancePct, 1), value: (r) => r.absVariancePct ?? 0 },
  ];
  if (threshold != null) {
    cols.push({
      key: "material", header: "Miss", sortable: false, filterable: false, csv: false,
      render: (r) => (r.absVariancePct > threshold
        ? <StatusChip status="BREACH" label="MATERIAL MISS" title={`|Δ| / at origination above the ${fmt.pct(threshold, 0)} threshold portfolio-service states`} />
        : <StatusChip status="OK" label="WITHIN" title={`Within the ${fmt.pct(threshold, 0)} threshold portfolio-service states`} />),
    });
  }
  return (
    <Card id="mis-raroc" title="RAROC variance (model fit)"
      sub={threshold != null
        ? `Worst deals by |Δ|. Material miss = |actual − at origination| / at origination > ${fmt.pct(threshold, 0)} (threshold stated by portfolio-service). Click a row for Customer-360.`
        : "Worst deals by |Δ|. No material-miss threshold is stated by the API, so no miss flag is shown. Click a row for Customer-360."}
      right={<DeterministicBadge />}>
      <DataTable minimal id="mis-raroc-variance" columns={cols} rows={rows} rowKey={(r) => r._k}
        onRowClick={(r) => r.reference && nav("customer360", r.reference)}
        empty={<div className="muted">No actual-RAROC observations yet — actual RAROC is computed per deal on its Deal Workspace.</div>} />
    </Card>
  );
}

function ConcentrationCard({ q, jur }: { q: AsyncResult<any>; jur: string }) {
  const [openDim, setOpenDim] = useState<string | null>(null);
  const dims: any[] = q.data?.dimensions ?? [];
  const open = dims.find((d) => d.dimension === openDim) ?? null;
  const t = limitTruth(q.data);
  const ccy = truthCcy(t);
  const dimCols: Col<any>[] = [
    { key: "dimension", header: "Dimension", render: (d) => <span className="ref">{String(d.dimension).replace(/_x_/g, " × ")}</span>, value: (d) => d.dimension },
    { key: "basis", header: "Basis", render: (d) => <StatusChip status={d.basis} tone="info" />, value: (d) => d.basis ?? "" },
    { key: "limitPct", header: "Limit %", align: "right", render: (d) => (d.limitPct != null ? fmt.pct(d.limitPct, 0) : "—"), value: (d) => d.limitPct ?? 0 },
    { key: "bucketCount", header: "Buckets", align: "right", value: (d) => d.bucketCount ?? 0 },
    { key: "topBucketShare", header: "Top share", align: "right", render: (d) => fmt.pct(d.topBucketShare, 1), value: (d) => d.topBucketShare ?? 0 },
    { key: "hhi", header: "HHI", align: "right", render: (d) => (d.hhi != null ? fmt.num(d.hhi, 3) : "—"), value: (d) => d.hhi ?? 0 },
    { key: "bands", header: "Status", sortable: false, render: (d) => <BandSummary bands={d.bands} />, value: (d) => d.breachCount ?? 0 },
  ];
  const lineCols: Col<any>[] = [
    { key: "key", header: "Bucket", value: (l) => l.label ?? l.key },
    { key: "exposure", header: ccy ? `EAD (${ccy})` : "EAD", align: "right", nowrap: true, render: (l) => <BookAmount v={l.exposure} t={t} />, value: (l) => l.exposure ?? 0 },
    { key: "share", header: "Share", align: "right", render: (l) => fmt.pct(l.share, 1), value: (l) => l.share ?? 0 },
    { key: "limitAmount", header: ccy ? `Limit (${ccy})` : "Limit", align: "right", nowrap: true, render: (l) => <BookAmount v={l.limitAmount} t={t} />, value: (l) => l.limitAmount ?? 0 },
    { key: "utilisation", header: "Utilisation", align: "right", render: (l) => fmt.pct(l.utilisation, 0), value: (l) => l.utilisation ?? 0 },
    { key: "band", header: "Band", render: (l) => <BandChip band={l.band} />, value: (l) => l.band ?? "" },
  ];
  return (
    <Card title="Multi-dimensional concentration"
      sub={q.data
        ? `${q.data.dimensionCount ?? dims.length} dimensions · ${q.data.totalBreaches ?? 0} breach(es) · thresholds from the ${jur} CONCENTRATION_LIMITS pack. Click a row for its buckets.`
        : "Thresholds from the selected jurisdiction's CONCENTRATION_LIMITS pack."}
      right={<span className="row gap-6"><DeterministicBadge />{q.data && <BookBasisChip t={t} />}</span>}>
      {!jur ? <LoadingState label="Resolving the jurisdiction" rows={2} /> : (
        <AsyncState q={q} what="concentration"
          isEmpty={(d: any) => !d?.dimensions?.length}
          empty={{ title: "No concentration yet", sub: "Concentration lines appear once exposures are booked." }}>
          {() => (
            <>
              <div className="mb-8"><BookBasisLine t={t} what="Shares and limits" chip={false} /></div>
              <ExcludedExposures t={t} />
              <Fold label="Show the dimensions" count={dims.length}>
                <DataTable minimal id="mis-conc-dimensions" columns={dimCols} rows={dims} rowKey={(d) => d.dimension}
                  onRowClick={(d) => setOpenDim(openDim === d.dimension ? null : d.dimension)}
                  rowClassName={(d) => (d.dimension === openDim ? "is-selected" : undefined)} />
                {open && (
                  <Panel title={`Buckets · ${String(open.dimension).replace(/_x_/g, " × ")}`}
                    right={<Button kind="ghost" size="sm" onClick={() => setOpenDim(null)}>Close</Button>}>
                    <DataTable id="mis-conc-buckets" columns={lineCols} rows={open.lines ?? []} rowKey={(l) => String(l.key)}
                      initialPageSize={12} initialSort={{ key: "exposure", dir: "desc" }} />
                  </Panel>
                )}
              </Fold>
              <BookWarnings t={t} />
            </>
          )}
        </AsyncState>
      )}
    </Card>
  );
}

type EclRow = { jurisdiction: string; cells: Record<string, number | null | undefined>; ccy: Record<string, Record<string, number>> };
const ECL_STAGES = ["STAGE_1", "STAGE_2", "STAGE_3"] as const;
/**
 * Reported provision per jurisdiction × stage, each cell in the response's stated currency. A cell the
 * service could not state (no governed rate) shows its per-currency amounts instead; a mixed book adds
 * each jurisdiction's per-currency amounts beneath its stated figure.
 */
function EclTable({ byJs, byJsCcy, t, onPick }: {
  byJs: Record<string, Record<string, number | null>>; byJsCcy?: Record<string, Record<string, Record<string, number>>> | null;
  t: BookTruth; onPick: (j: string) => void;
}) {
  const rows: EclRow[] = Object.entries(byJs).map(([j, s]) => ({ jurisdiction: j, cells: s || {}, ccy: byJsCcy?.[j] || {} }));
  const mixed = isMixed(rows.flatMap((r) => Object.values(r.ccy)), t.currency);
  const ccy = truthCcy(t);
  const cell = (r: EclRow, st: string) => {
    const v = r.cells[st];
    const raw = r.ccy[st];
    if (v == null && raw) return <NotStatedBreakdown t={t} map={raw} />;
    if (v == null) return <span className="muted" title="No exposure at this stage in this jurisdiction">—</span>;
    return (
      <>
        <BookAmount v={v} t={t} nowrap />
        {mixed && raw && isMixed([raw], t.currency) && <div className="small muted"><CcyList map={raw} /></div>}
      </>
    );
  };
  const cols: Col<EclRow>[] = [
    { key: "jurisdiction", header: "Jurisdiction", render: (r) => <span className="ref">{r.jurisdiction}</span>, value: (r) => r.jurisdiction },
    ...ECL_STAGES.map((st, i): Col<EclRow> => ({
      key: `s${i + 1}`, header: `Stage ${i + 1}${ccy ? ` (${ccy})` : ""}`, align: "right",
      render: (r) => cell(r, st), value: (r) => r.cells[st] ?? -1,
    })),
  ];
  return <DataTable minimal id="mis-ecl-stage" columns={cols} rows={rows} rowKey={(r) => r.jurisdiction} onRowClick={(r) => onPick(r.jurisdiction)} />;
}

/**
 * Correlation-stressed concentration. Shock a sector's PD and watch it propagate through the
 * correlation matrix into every co-moving sector. A SCENARIO — never a figure of record; nothing it
 * computes is booked or moves a provision.
 */
function ConcentrationStressCard({ jur }: { jur: string }) {
  const { actor } = useApp();
  const { run, busy } = useAction();
  const [sector, setSector] = useState("");
  const [mult, setMult] = useState("");
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const multN = Number(mult);
  const multValid = mult.trim() !== "" && Number.isFinite(multN) && multN > 0;

  const go = () => run(() => portfolio.concentrationStress(jur, { shockedSector: sector, pdMultiplier: multN }, actor), {
    onDone: (r) => { setRes(r); setErr(null); },
    onError: (e) => setErr(String(e?.message ?? e)),
  });

  const rt = limitTruth(res);
  const rccy = truthCcy(rt);
  const m = (v: any) => <BookAmount v={v} t={rt} />;
  const sectorCols: Col<any>[] = [
    { key: "sector", header: "Sector", render: (s) => <span className="row gap-6"><span className="ref">{s.sector}</span>{s.correlationToShock === 1 && <StatusChip status="SHOCKED" tone="warn" label="SHOCKED" />}</span>, value: (s) => s.sector },
    { key: "exposure", header: rccy ? `EAD (${rccy})` : "EAD", align: "right", nowrap: true, render: (s) => m(s.exposure), value: (s) => s.exposure ?? 0 },
    { key: "correlationToShock", header: "ρ to shock", align: "right", render: (s) => fmt.pct(s.correlationToShock, 0), value: (s) => s.correlationToShock ?? 0 },
    { key: "avgBasePd", header: "Base PD", align: "right", render: (s) => fmt.pct(s.avgBasePd, 2), value: (s) => s.avgBasePd ?? 0 },
    { key: "avgStressedPd", header: "Stressed PD", align: "right", render: (s) => fmt.pct(s.avgStressedPd, 2), value: (s) => s.avgStressedPd ?? 0 },
    { key: "baseExpectedLoss", header: "Base EL", align: "right", nowrap: true, render: (s) => m(s.baseExpectedLoss), value: (s) => s.baseExpectedLoss ?? 0 },
    { key: "stressedExpectedLoss", header: "Stressed EL", align: "right", nowrap: true, render: (s) => m(s.stressedExpectedLoss), value: (s) => s.stressedExpectedLoss ?? 0 },
    { key: "incrementalLoss", header: "Δ Loss", align: "right", nowrap: true, render: (s) => m(s.incrementalLoss), value: (s) => s.incrementalLoss ?? 0 },
  ];

  return (
    <Card title="Correlation-stressed concentration"
      sub="Shock one sector's PD; the correlation matrix propagates it to co-moving sectors — the concentration that name diversification hides."
      right={<DeterministicBadge label="SCENARIO · NOT OF RECORD" />}>
      <Fold label="Show the scenario">
        <div className="form-grid">
          <Field label="Shocked sector" required>
            <CodeSelect domain="SECTOR" value={sector} onChange={setSector} placeholder="Select a sector" applyMasterDefault={false} />
          </Field>
          <Field label="PD multiplier" required hint="e.g. 3 = the sector's PD × 3"
            error={mult.trim() !== "" && !multValid ? "Enter a positive number" : undefined}>
            <input type="number" min={0} step="0.5" value={mult} onChange={(e) => setMult(e.target.value)} placeholder="e.g. 3" />
          </Field>
        </div>
        <div className="row mt-8">
          <Button busy={busy} disabled={!jur || !sector || !multValid} onClick={go}>Run stress</Button>
          {jur && <span className="muted small">Against the {jur} capital buffer.</span>}
        </div>
        {err && !res && <div className="mt-12"><ErrorState what="the stress scenario" error={err} /></div>}
        {res && (
          <div className="mt-12">
            <StatGrid>
              <Stat label="Base expected loss" value={m(res.baseExpectedLoss)} />
              <Stat label="Stressed expected loss" value={m(res.stressedExpectedLoss)} tone={res.capitalBreach ? "bad" : "ok"} />
              <Stat label="Incremental loss" value={m(res.incrementalLoss)} />
              <Stat label="% of capital" value={fmt.pct(res.stressedLossPctOfCapital, 3)}
                delta={res.capitalBreach ? "buffer breached" : "within buffer"} tone={res.capitalBreach ? "bad" : "ok"} />
            </StatGrid>
            <div className="mt-8"><BookBasisLine t={rt} what="Scenario figures" /></div>
            <ExcludedExposures t={rt} />
            <BookWarnings t={rt} />
            {(res.alerts ?? []).length > 0 && (
              <div className="mt-12">
                <Notice kind="warn" title="Scenario alerts">
                  <ul className="mb-0">{res.alerts.map((a: string, i: number) => <li key={i}>{a}</li>)}</ul>
                </Notice>
              </div>
            )}
            <div className="mt-12">
              <DataTable minimal id="mis-conc-stress" columns={sectorCols} rows={res.sectors ?? []} rowKey={(s) => s.sector} />
            </div>
          </div>
        )}
      </Fold>
    </Card>
  );
}
