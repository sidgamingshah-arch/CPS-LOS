import { useEffect, useMemo, useState } from "react";
import { collections, portfolio, risk, mis, fmt } from "../api";
import { useApp } from "../app-context";
import { useCodes } from "../code-values";
import { CollectionsChip } from "../governed";
import {
  type AsyncResult, AsyncState, Button, Card, type Col, DataTable, DeterministicBadge, Field, Fold, HumanBadge, NavLink, Notice,
  PageHeader, Panel, Progress, ProvenanceBadge, Select, Stat, StatGrid, StatusChip, SubjectLink, type Tone,
  useAction, useAsync, useCanOpen,
} from "../ui";
import {
  BandChip, BandSummary, BookAmount, BookBasisChip, BookBasisLine, type BookTruth, CcyList, CountTable, CurrencyBreakdown,
  DaysOnBookTable, DistTable, ExcludedExposures, FX_UNAVAILABLE, BookWarnings, JurisdictionSelect, NotStatedBreakdown, bookMoney,
  ccyAmount, isMixed, limitTruth, materialThreshold, totalsTruth, truthCcy,
} from "./BookShared";

/*
 * Portfolio Dashboard — book-level figures of record, early warning, concentration and the
 * collections book. Every figure is quoted from the deterministic engines (DeterministicBadge on
 * every figure card); drill-downs open Exposures with a FILTER (contract §2.5) and never change the
 * active deal. The two book-wide writes (EWS scan, monitoring sweep) ask first (§7.2).
 */
export default function Dashboard() {
  const { actor, nav } = useApp();
  const { run, busy } = useAction();
  const [jur, setJur] = useState("");
  const summary = useAsync(() => portfolio.summary(), []);
  const watch = useAsync(() => portfolio.watchlist(), []);
  const stress = useAsync(() => portfolio.stress(), []);
  const dash = useAsync(() => mis.dashboard(), []);
  const p360 = useAsync(() => mis.portfolio360(), []);
  const book = useAsync(() => collections.list(), []);
  const conc = useAsync(() => (jur ? portfolio.concentration(jur) : Promise.resolve(null)), [jur]);
  const multi = useAsync(() => (jur ? portfolio.concentrationMulti(jur) : Promise.resolve(null)), [jur]);
  const [sweep, setSweep] = useState<any[] | null>(null);

  const reloadAll = () => {
    summary.reload(); watch.reload(); stress.reload(); dash.reload(); p360.reload(); book.reload();
    conc.reload(); multi.reload();
  };
  // Portfolio Dashboard is open to every role, but Exposures / Portfolio MIS are Portfolio-scoped: a drill
  // the identity cannot open renders as a plain figure (never a click the scope guard bounces).
  const canExposures = useCanOpen("exposures");
  const canMis = useCanOpen("mis");
  const drill: Drill = canExposures ? (filter: string) => nav("exposures", undefined, { filter }) : undefined;
  const drillAll = drill ? () => drill("all") : undefined;
  const drillTitle = drill ? "Open the full exposure list" : undefined;
  const scrollTo = (id: string) => document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });

  const scanAll = () => run(() => portfolio.scanAll(actor), {
    confirm: {
      title: "Run the EWS scan across the whole book?",
      body: "Every booked exposure is scanned against the EWS triggers. New signals are raised for a named human to disposition; nothing is reclassified automatically.",
      confirmLabel: "Run EWS scan",
    },
    success: (s) => `EWS scan raised ${s.length} signal(s)`,
    reload: reloadAll,
  });
  const monitorSweep = () => run(() => portfolio.monitorSweepAll(actor), {
    confirm: {
      title: "Run the monitoring sweep across the whole book?",
      body: "Each exposure is scanned; qualifying severe signals are escalated into a collections case on the deal. The escalated deals are listed here afterwards.",
      confirmLabel: "Run monitoring sweep",
    },
    success: (r) => {
      const n = r.filter((x: any) => x.escalated).length;
      return n ? `Monitoring sweep escalated ${n} deal(s) to collections` : `Monitoring sweep: ${r.length} deal(s) scanned, none escalated`;
    },
    onDone: (r) => setSweep(r),
    reload: reloadAll,
  });

  return (
    <div className="stack">
      <PageHeader lanes={["det", "human"]} status={summary.data ? <BookBasisChip t={totalsTruth(summary.data)} /> : undefined}
        context={<div className="form-grid"><JurisdictionSelect value={jur} onChange={setJur} /></div>}
        actions={<>
          <Button busy={busy} onClick={scanAll}>Run EWS scan across book</Button>
          <Button busy={busy} onClick={monitorSweep}>Run monitoring sweep</Button>
          <Button kind="subtle" onClick={reloadAll}>Refresh</Button>
        </>} />

      {sweep && <SweepResult rows={sweep} onClose={() => setSweep(null)} />}

      <Card title="Book of record" sub={drill ? "Booked exposures and their figures of record — click a tile to list the exposures." : "Booked exposures and their figures of record."}
        right={<span className="row gap-6"><DeterministicBadge label="OF RECORD" />{summary.data && <BookBasisChip t={totalsTruth(summary.data)} />}</span>}>
        <AsyncState q={summary} what="the book summary">
          {(s: any) => {
            const t = totalsTruth(s);
            return (
              <>
                <StatGrid>
                  <Stat label="Booked exposures" value={s.exposureCount ?? "—"} onClick={drillAll} title={drillTitle} />
                  <Stat label="Total EAD" value={<BookAmount v={s.totalEad} t={t} />} onClick={drillAll} title={drillTitle} />
                  <Stat label="Total RWA" value={<BookAmount v={s.totalRwa} t={t} />} onClick={drillAll} title={drillTitle} />
                  <Stat label="Reported provision" value={<BookAmount v={s.totalReportedProvision} t={t} />}
                    onClick={() => scrollTo("dash-staging")} title="Jump to ECL staging" />
                </StatGrid>
                <div className="mt-8"><BookBasisLine t={t} chip={false} /></div>
                <CurrencyBreakdown id="dash-book-ccy" t={t} counts={s.exposureCountByCurrency}
                  measures={[
                    { key: "ead", header: "EAD", map: s.eadByCurrency },
                    { key: "rwa", header: "RWA", map: s.rwaByCurrency },
                    { key: "prov", header: "Provision", map: s.provisionByCurrency },
                  ]} />
                <BookWarnings t={t} />
              </>
            );
          }}
        </AsyncState>
      </Card>

      <Card id="dash-staging" title="IFRS 9 / Ind AS 109 staging" sub="Provision by ECL stage (reported = per-jurisdiction policy). Click a stage to list its exposures."
        right={<DeterministicBadge label="OF RECORD" />}>
        <AsyncState q={summary} what="ECL staging"
          isEmpty={(s: any) => Object.keys(s?.byStage || {}).length === 0}
          empty={{ title: "No exposures booked yet", sub: "Staging appears once a sanctioned deal is booked." }}>
          {(s: any) => <StagingTable summary={s} t={totalsTruth(s)} onPick={drill && ((st) => drill(`stage:${st}`))} />}
        </AsyncState>
      </Card>

      {/* What a named human acts on: the signals to disposition and the collections cases. */}
      <WatchlistCard q={watch} dash={dash} />

      <CollectionsBookCard q={book} />

      <ConcentrationCard q={conc} jur={jur} drill={drill} />

      <AsyncState q={dash} what="the book composition">
        {(d: any) => <CompositionCards d={d} drill={drill} />}
      </AsyncState>

      <Card title="Portfolio-360" sub="Book-level roll-up across every booked exposure."
        right={<span className="row gap-6"><DeterministicBadge />{p360.data && <BookBasisChip t={totalsTruth(p360.data)} />}</span>}>
        <AsyncState q={p360} what="Portfolio-360"
          isEmpty={(p: any) => !p?.exposureCount}
          empty={{ title: "No exposures booked yet", sub: "The book-level roll-up populates once deals are booked." }}>
          {(p: any) => {
            const t = totalsTruth(p);
            return (
            <>
              <StatGrid>
                <Stat label="Exposures" value={p.exposureCount ?? "—"} onClick={drillAll} title={drillTitle} />
                <Stat label="Total EAD" value={<BookAmount v={p.totalEad} t={t} />} onClick={drillAll} title={drillTitle} />
                <Stat label="Total RWA" value={<BookAmount v={p.totalRwa} t={t} />} onClick={drillAll} title={drillTitle} />
                <Stat label="Open signals" value={p.openSignals ?? 0} onClick={() => scrollTo("dash-watchlist")} title="Jump to the early-warning watchlist" />
              </StatGrid>
              <div className="mt-8"><BookBasisLine t={t} chip={false} /></div>
              <CurrencyBreakdown id="dash-p360-ccy" t={t} counts={p.exposureCountByCurrency}
                measures={[{ key: "ead", header: "EAD", map: p.eadByCurrency }, { key: "rwa", header: "RWA", map: p.rwaByCurrency }]} />
              <BookWarnings t={t} />
              <Fold label="Show EAD by vintage year and exposures by status">
                <div className="grid cols-2">
                  <div>
                    <h4 className="mb-8">EAD by vintage year</h4>
                    <DistTable id="dash-p360-vintage" keyHeader="Vintage" map={p.byVintageYear} total={p.totalEad} t={t} byCcy={p.byVintageYearCurrency} />
                  </div>
                  <div>
                    <h4 className="mb-8">Exposures by status</h4>
                    <CountTable id="dash-p360-status" keyHeader="Status" asStatus map={p.byStatus} onPick={drill && ((k) => drill(`status:${k}`))} />
                  </div>
                </div>
              </Fold>
            </>
            );
          }}
        </AsyncState>
      </Card>

      <Card title="Stress testing" sub="Baseline / adverse / severe — PD/LGD stress to ECL and RWA impact."
        right={<span className="row gap-6"><DeterministicBadge label="SCENARIO · NOT OF RECORD" />{stress.data && <BookBasisChip t={totalsTruth(stress.data)} />}</span>}>
        <AsyncState q={stress} what="the stress scenarios"
          isEmpty={(s: any) => !(s?.outcomes ?? []).length}
          empty={{ title: "No exposures booked yet" }}>
          {(s: any) => {
            const t = totalsTruth(s);
            return (
              <>
                <StressTable outcomes={s.outcomes} t={t} />
                <div className="mt-8"><BookBasisLine t={t} chip={false} /></div>
                <StressByCurrency t={t} byCcy={s.outcomesByCurrency} />
                <BookWarnings t={t} />
              </>
            );
          }}
        </AsyncState>
        <div className="row mt-12"><NavLink to="mis" kind="chip">Correlation stress on Portfolio MIS</NavLink></div>
      </Card>

      {/* Model fit and the supporting breakdowns: deterministic, but not what a person acts on first. */}
      {/* A material RAROC miss (portfolio-service's own threshold) is named on the fold line itself. */}
      <Fold label={dash.data && materialThreshold(dash.data.rarocVariance || {}) != null && dash.data.rarocVariance?.materialMisses
        ? `Show model fit · ${dash.data.rarocVariance.materialMisses} material RAROC miss(es) · RAROC variance, rating override rate and days on book`
        : "Show model fit · RAROC variance, rating override rate and days on book"}>
        <AsyncState q={dash} what="the model-fit figures">
          {(d: any) => <ModelFitCards d={d} drill={drill} />}
        </AsyncState>
        <OverrideRateCard />
      </Fold>

      <Fold label={multi.data
        ? `Show multi-dimensional concentration · ${multi.data.dimensionCount ?? multi.data.dimensions?.length ?? 0} dimensions · ${multi.data.totalBreaches ?? 0} breach(es)`
        : "Show multi-dimensional concentration"}>
        <Card title="Multi-dimensional concentration"
          sub={multi.data
            ? `${multi.data.dimensionCount ?? multi.data.dimensions?.length ?? 0} dimensions · ${multi.data.totalBreaches ?? 0} breach(es) · thresholds from the ${jur} CONCENTRATION_LIMITS pack. The full drill-down is on Portfolio MIS.`
            : "Thresholds from the selected jurisdiction's CONCENTRATION_LIMITS pack."}
          right={<span className="row gap-6"><DeterministicBadge />{multi.data && <BookBasisChip t={limitTruth(multi.data)} />}</span>}>
          <AsyncState q={multi} what="multi-dimensional concentration"
            isEmpty={(m: any) => !m?.dimensions?.length}
            empty={{ title: jur ? "No exposures booked yet" : "Resolving the jurisdiction…" }}>
            {(m: any) => (
              <>
                <div className="mb-8"><BookBasisLine t={limitTruth(m)} what="Shares and limits" chip={false} /></div>
                <MultiDimTable dims={m.dimensions} onPick={canMis ? () => nav("mis") : undefined} />
                <ExcludedExposures t={limitTruth(m)} />
                <BookWarnings t={limitTruth(m)} />
                <div className="row mt-12"><NavLink to="mis" kind="chip">Full concentration view on Portfolio MIS</NavLink></div>
              </>
            )}
          </AsyncState>
        </Card>
      </Fold>
    </div>
  );
}

/* ---------------------------------------------------------------- cards */

/** An Exposures drill, or undefined when the identity cannot open Exposures (no click, no bounce). */
type Drill = ((filter: string) => void) | undefined;

/** Composition of the book (segment · grade · jurisdiction), each line a drill into Exposures. */
function CompositionCards({ d, drill }: { d: any; drill: Drill }) {
  const comp = d.composition || {};
  const total = typeof comp.totalEad === "number" ? comp.totalEad : null;
  const ct = totalsTruth(comp);
  const compRight = <span className="row gap-6"><DeterministicBadge /><BookBasisChip t={ct} /></span>;
  return (
    <>
      <div className="grid cols-3" id="dash-composition">
        <Card title="Composition by segment" sub={drill ? "EAD per segment — click to list." : "EAD per segment."} right={compRight}>
          <DistTable id="dash-comp-segment" keyHeader="Segment" map={comp.bySegment} total={total} t={ct} byCcy={comp.bySegmentCurrency} onPick={drill && ((k) => drill(`segment:${k}`))} />
        </Card>
        <Card title="Composition by grade of record" sub={drill ? "EAD per internal grade — click to list." : "EAD per internal grade."} right={compRight}>
          <DistTable id="dash-comp-grade" keyHeader="Grade" map={comp.byGrade} total={total} t={ct} byCcy={comp.byGradeCurrency} onPick={drill && ((k) => drill(`grade:${k}`))} />
        </Card>
        <Card title="Composition by jurisdiction" sub={drill ? "EAD per regime — click to list." : "EAD per regime."} right={compRight}>
          <DistTable id="dash-comp-jurisdiction" keyHeader="Jurisdiction" map={comp.byJurisdiction} total={total} t={ct} byCcy={comp.byJurisdictionCurrency} onPick={drill && ((k) => drill(`jurisdiction:${k}`))} />
        </Card>
      </div>
      {(ct.warnings.length > 0 || ct.basis === FX_UNAVAILABLE) && (
        <div><BookBasisLine t={ct} what="Composition figures" /><BookWarnings t={ct} title="Composition · currency notes from portfolio-service" /></div>
      )}
    </>
  );
}

/** Model fit: RAROC variance (with its headline figures) beside the days on book by status. */
function ModelFitCards({ d, drill }: { d: any; drill: Drill }) {
  const variance = d.rarocVariance || {};
  const threshold = materialThreshold(variance);
  return (
    <div className="grid cols-2">
      <RarocVarianceCard variance={variance} threshold={threshold} />
      <Card title="Days on book" sub={drill ? "Average days on book by exposure status — click to list." : "Average days on book by exposure status."} right={<DeterministicBadge />}>
        <DaysOnBookTable id="dash-days-on-book" ageing={d.pipelineAgeing} onPick={drill && ((k) => drill(`status:${k}`))} />
      </Card>
    </div>
  );
}

function RarocVarianceCard({ variance, threshold }: { variance: any; threshold: number | null }) {
  const { nav } = useApp();
  const canC360 = useCanOpen("customer360");
  const rows: any[] = (variance.worstByVariance ?? []).map((r: any, i: number) => ({ ...r, _k: `${r.reference}:${r.period}:${i}` }));
  const cols: Col<any>[] = [
    { key: "reference", header: "Deal", nowrap: true, render: (r) => <SubjectLink type="Application" id={r.reference} />, value: (r) => r.reference ?? "" },
    { key: "period", header: "Period", value: (r) => r.period ?? "" },
    { key: "projectedRaroc", header: "At origination", align: "right", render: (r) => fmt.pct(r.projectedRaroc, 2), value: (r) => r.projectedRaroc ?? 0 },
    { key: "actualRaroc", header: "Actual", align: "right", render: (r) => fmt.pct(r.actualRaroc, 2), value: (r) => r.actualRaroc ?? 0 },
    { key: "variance", header: "Δ", align: "right", render: (r) => fmt.pct(r.variance, 2), value: (r) => r.variance ?? 0 },
  ];
  if (threshold != null) {
    cols.push({
      key: "material", header: "Miss", sortable: false, filterable: false, csv: false,
      render: (r) => (r.absVariancePct > threshold
        ? <StatusChip status="BREACH" label="MATERIAL" title={`|Δ| / at origination above the ${fmt.pct(threshold, 0)} threshold portfolio-service states`} />
        : <StatusChip status="OK" label="WITHIN" title={`Within the ${fmt.pct(threshold, 0)} threshold portfolio-service states`} />),
    });
  }
  return (
    <Card id="dash-raroc" title="RAROC variance — worst by |Δ|"
      sub={threshold != null
        ? `RAROC · at origination vs RAROC · actual. Material = |Δ| / at origination > ${fmt.pct(threshold, 0)} (stated by portfolio-service).${canC360 ? " Click a row for Customer-360." : ""}`
        : "RAROC · at origination vs RAROC · actual. The API states no material-miss threshold, so no miss flag is shown."}
      right={<DeterministicBadge />}>
      <StatGrid>
        <Stat label="RAROC variance (avg)"
          value={variance.averageVariance != null ? fmt.pct(variance.averageVariance, 2) : "—"}
          delta={threshold == null || variance.averageVariance == null ? undefined
            : variance.materialMisses ? `${variance.materialMisses} material miss(es)` : "within tolerance"}
          tone={threshold == null ? undefined : variance.materialMisses ? "bad" : "ok"} />
        <Stat label="RAROC deals tracked" value={variance.trackedDeals ?? "—"} />
      </StatGrid>
      <div className="mt-12">
        <DataTable minimal id="dashboard-raroc-variance" columns={cols} rows={rows} rowKey={(r) => r._k}
          onRowClick={canC360 ? (r) => { if (r.reference) nav("customer360", r.reference); } : undefined}
          empty={<div className="muted">No actual-RAROC observations yet — actual RAROC is computed per deal on its Deal Workspace.</div>} />
      </div>
    </Card>
  );
}

function StagingTable({ summary, t, onPick }: { summary: any; t: BookTruth; onPick?: (stage: string) => void }) {
  const byCcy: Record<string, Record<string, number>> = summary.provisionByStageCurrency || {};
  const rows = Object.entries(summary.byStage || {}).map(([stage, n]) => ({
    stage, n: n as number, prov: (summary.provisionByStage || {})[stage] as number | null | undefined, byCcy: byCcy[stage],
  }));
  const mixed = isMixed(Object.values(byCcy), t.currency);
  const ccy = truthCcy(t);
  const cols: Col<typeof rows[number]>[] = [
    { key: "stage", header: "Stage", render: (r) => <StatusChip status={r.stage} />, value: (r) => r.stage },
    { key: "n", header: "Exposures", align: "right", value: (r) => r.n },
    {
      key: "prov", header: ccy ? `Provision (${ccy})` : "Provision", align: "right", value: (r) => r.prov ?? -1,
      render: (r) => (r.prov == null && r.byCcy
        ? <NotStatedBreakdown t={t} map={r.byCcy} />
        : <BookAmount v={r.prov} t={t} nowrap />),
    },
  ];
  if (mixed && rows.some((r) => r.prov != null)) {
    cols.push({ key: "byccy", header: "By currency", sortable: false, filterable: false, csv: false, render: (r) => <span className="small"><CcyList map={r.byCcy} /></span> });
  }
  return <DataTable minimal id="dash-staging" columns={cols} rows={rows} rowKey={(r) => r.stage} onRowClick={onPick ? (r) => onPick(r.stage) : undefined} />;
}

/** Override rate per segment (a model-fit signal). The segment list is the SEGMENT code domain. */
function OverrideRateCard() {
  const segments = useCodes("SEGMENT");
  const [segment, setSegment] = useState("");
  useEffect(() => {
    if (segment || segments.length === 0) return;
    setSegment((segments.find((s) => s.isDefault) ?? segments[0]).code);
  }, [segments, segment]);
  const q = useAsync(() => (segment ? risk.overrideStats(segment) : Promise.resolve(null)), [segment]);
  return (
    <Card title="Model fit — rating override rate" sub="The share of a segment's ratings a human overrode; the server flags a rate above its alert threshold."
      right={<DeterministicBadge />}>
      <div className="form-grid">
        <Field label="Segment">
          <Select value={segment} onChange={setSegment} placeholder="Select a segment"
            options={segments.map((s) => ({ code: s.code, label: s.label }))} />
        </Field>
      </div>
      <AsyncState q={q} what="override statistics"
        isEmpty={(o: any) => !o || !o.total}
        empty={{ title: segment ? `No ratings in ${segment} yet` : "Pick a segment" }}>
        {(o: any) => (
          <>
            <StatGrid>
              <Stat label="Override rate" value={fmt.pct(o.overrideRate, 1)} tone={o.exceedsAlertThreshold ? "bad" : "ok"} />
              <Stat label="Overridden" value={`${o.overridden}/${o.total}`} />
            </StatGrid>
            <div className="row mt-12">
              {o.exceedsAlertThreshold
                ? <StatusChip status="BREACH" label="ABOVE ALERT THRESHOLD · CHALLENGE THE MODEL" />
                : <StatusChip status="OK" label="WITHIN TOLERANCE" />}
              <NavLink to="risklab" kind="chip">Risk Lab</NavLink>
            </div>
          </>
        )}
      </AsyncState>
    </Card>
  );
}

function ConcentrationCard({ q, jur, drill }: { q: AsyncResult<any>; jur: string; drill: Drill }) {
  const qt = q.data ? limitTruth(q.data) : null;
  return (
    <Card title="Concentration vs limits"
      sub={q.data && qt ? `Total book ${bookMoney(q.data.totalExposure, qt)} · single-name and segment caps from the ${jur} limit pack${drill ? " · click a line to list its exposures" : ""}.` : "Single-name and segment caps from the selected jurisdiction's limit pack."}
      right={<span className="row gap-6"><DeterministicBadge />{qt && <BookBasisChip t={qt} />}</span>}>
      <AsyncState q={q} what="concentration"
        isEmpty={(c: any) => !c || (!(c.singleName ?? []).length && !(c.segment ?? []).length)}
        empty={{ title: jur ? "No exposures booked yet" : "Resolving the jurisdiction…" }}>
        {(c: any) => {
          const t = limitTruth(c);
          return (
          <>
            <div className="mb-8"><BookBasisLine t={t} what="Exposures and limits" chip={false} /></div>
            <ExcludedExposures t={t} />
            {(c.breaches ?? []).length > 0 && (
              <Notice kind="err" title={`${c.breaches.length} limit breach(es)`}>
                <ul className="mb-0">{c.breaches.slice(0, 5).map((b: string, i: number) => <li key={i}>{b}</li>)}</ul>
                {c.breaches.length > 5 && <div className="small muted">…and {c.breaches.length - 5} more in the single-name list below.</div>}
              </Notice>
            )}
            <h4 className="mt-12 mb-8">Single-name</h4>
            <ConcTable id="dash-conc-single" lines={c.singleName ?? []} t={t} paged onPick={drill && ((l) => drill(`name:${l.label ?? l.key}`))} />
            <h4 className="mt-16 mb-8">By segment</h4>
            <ConcTable id="dash-conc-segment" lines={c.segment ?? []} t={t} onPick={drill && ((l) => drill(`segment:${l.key}`))} />
            <BookWarnings t={t} />
          </>
          );
        }}
      </AsyncState>
    </Card>
  );
}

function ConcTable({ id, lines, t, onPick, paged }: { id: string; lines: any[]; t: BookTruth; onPick?: (line: any) => void; paged?: boolean }) {
  const ccy = truthCcy(t);
  const cols: Col<any>[] = [
    { key: "label", header: "Name", value: (l) => l.label ?? l.key },
    { key: "exposure", header: ccy ? `Exposure (${ccy})` : "Exposure", align: "right", nowrap: true, render: (l) => <BookAmount v={l.exposure} t={t} />, value: (l) => l.exposure ?? 0 },
    { key: "share", header: "Share", align: "right", render: (l) => fmt.pct(l.share, 1), value: (l) => l.share ?? 0 },
    {
      key: "utilisation", header: "Utilisation of limit", filterable: false,
      render: (l) => <Progress value={Math.min(1, l.utilisation ?? 0)} tone={l.breach ? "bad" : undefined} label={fmt.pct(l.utilisation, 0)} />,
      value: (l) => l.utilisation ?? 0,
    },
    { key: "band", header: "Band", render: (l) => <BandChip band={l.band ?? (l.breach ? "BREACH" : undefined)} />, value: (l) => l.band ?? "" },
  ];
  return (
    <DataTable minimal={!paged} id={id} columns={cols} rows={lines} rowKey={(l) => String(l.key)}
      initialPageSize={10} onRowClick={onPick} empty={<div className="muted">No lines.</div>} />
  );
}

function MultiDimTable({ dims, onPick }: { dims: any[]; onPick?: () => void }) {
  const cols: Col<any>[] = [
    { key: "dimension", header: "Dimension", render: (d) => <span className="ref">{String(d.dimension).replace(/_x_/g, " × ")}</span>, value: (d) => d.dimension },
    { key: "basis", header: "Basis", render: (d) => <StatusChip status={d.basis} tone="info" />, value: (d) => d.basis ?? "" },
    { key: "limitPct", header: "Limit %", align: "right", render: (d) => (d.limitPct != null ? fmt.pct(d.limitPct, 0) : "—"), value: (d) => d.limitPct ?? 0 },
    { key: "bucketCount", header: "Buckets", align: "right", value: (d) => d.bucketCount ?? 0 },
    { key: "topBucketShare", header: "Top share", align: "right", render: (d) => fmt.pct(d.topBucketShare, 1), value: (d) => d.topBucketShare ?? 0 },
    { key: "hhi", header: "HHI", align: "right", render: (d) => (d.hhi != null ? fmt.num(d.hhi, 3) : "—"), value: (d) => d.hhi ?? 0 },
    { key: "bands", header: "Status", sortable: false, render: (d) => <BandSummary bands={d.bands} />, value: (d) => d.breachCount ?? 0 },
  ];
  return <DataTable minimal id="dash-multi-dim" columns={cols} rows={dims} rowKey={(d) => d.dimension} onRowClick={onPick} />;
}

/**
 * Early-warning watchlist. Severity and score are deterministic; the rationale prose states no provenance. The open
 * count by severity (the book analytics' watchlist roll-up, once its own tile) heads the card.
 */
function WatchlistCard({ q, dash }: { q: AsyncResult<any[]>; dash: AsyncResult<any> }) {
  const wl = dash.data?.watchlist || {};
  const sev: Record<string, number> = wl.bySeverity || {};
  const openTone = (sev.SEVERE ?? 0) > 0 ? "bad" : (wl.openCount ?? 0) > 0 ? "warn" : "ok";
  const open = dash.data ? (
    <div className="row gap-6 mb-8" data-ews-open={wl.openCount ?? 0}>
      {/* tone: the open count's tone is the old tile's (severe → bad, any open → warn, none → ok) — contract §5 override */}
      <StatusChip label={`${wl.openCount ?? 0} OPEN`} tone={openTone} title="Open EWS signals (the book analytics' watchlist roll-up)" />
      <span className="small muted">{Object.keys(sev).length ? Object.entries(sev).map(([k, v]) => `${v} ${k.toLowerCase()}`).join(" · ") : "none open"}</span>
    </div>
  ) : null;
  const cols: Col<any>[] = [
    { key: "counterpartyName", header: "Counterparty", value: (s) => s.counterpartyName ?? "" },
    { key: "signalType", header: "Signal", render: (s) => <span className="ref">{s.signalType}</span>, value: (s) => s.signalType ?? "" },
    { key: "severity", header: "Severity", render: (s) => <StatusChip status={s.severity} />, value: (s) => s.severity ?? "" },
    { key: "score", header: "Score", align: "right", render: (s) => fmt.num(s.score, 2), value: (s) => s.score ?? 0 },
    { key: "rationale", header: "Rationale", value: (s) => s.rationale ?? "" },
    {
      key: "open", header: "", sortable: false, filterable: false, csv: false,
      render: (s) => (
        <span className="row gap-6 nowrap">
          <SubjectLink type="EWS_SIGNAL" id={s.id} deal={s.applicationReference} label="Disposition →" title="Disposition on the Deal Workspace monitor section" />
          {s.applicationReference && <NavLink to="customer360" deal={s.applicationReference}>Customer-360</NavLink>}
        </span>
      ),
    },
  ];
  return (
    <Card id="dash-watchlist" title="Early-warning watchlist"
      sub="EWS signals ranked by score. A named human dispositions each one — nothing is reclassified automatically."
      right={<span className="row gap-6"><DeterministicBadge label="SEVERITY · SCORE" /><HumanBadge label="NAMED HUMAN DECIDES" /></span>}>
      {open}
      <AsyncState q={q} what="the watchlist">
        {(rows: any[]) => (
          <>
            <DataTable id="dashboard-watchlist" columns={cols} rows={rows} rowKey={(s) => String(s.id)} initialPageSize={10}
              empty={<div className="muted">No open signals. The book-wide EWS scan is in the header.</div>} />
            {rows.length > 0 && <div className="row mt-8 small muted">Rationale text <ProvenanceBadge /></div>}
          </>
        )}
      </AsyncState>
    </Card>
  );
}

/** Scenario names are not statuses; their tone is the scenario's severity (§5 override). */
const SCENARIO_TONE: Record<string, Tone> = { BASELINE: "info", ADVERSE: "warn", SEVERE: "bad" };
function StressTable({ outcomes, t }: { outcomes: any[]; t: BookTruth }) {
  const ccy = truthCcy(t);
  const h = (x: string) => (ccy ? `${x} (${ccy})` : x);
  const cols: Col<any>[] = [
    { key: "scenario", header: "Scenario", render: (o) => <StatusChip status={o.scenario} tone={SCENARIO_TONE[String(o.scenario).toUpperCase()] ?? "neutral"} />, value: (o) => o.scenario },
    { key: "stressedEcl", header: h("ECL"), align: "right", nowrap: true, render: (o) => <BookAmount v={o.stressedEcl} t={t} />, value: (o) => o.stressedEcl ?? -1 },
    { key: "eclIncrease", header: h("Δ ECL"), align: "right", nowrap: true, render: (o) => <BookAmount v={o.eclIncrease} t={t} />, value: (o) => o.eclIncrease ?? -1 },
    { key: "stressedRwa", header: h("RWA"), align: "right", nowrap: true, render: (o) => <BookAmount v={o.stressedRwa} t={t} />, value: (o) => o.stressedRwa ?? -1 },
  ];
  return <DataTable minimal id="dash-stress" columns={cols} rows={outcomes} rowKey={(o) => o.scenario} />;
}

/** The stress scenarios over each currency's exposures alone, unconverted — the truth when the book mixes. */
function StressByCurrency({ t, byCcy }: { t: BookTruth; byCcy?: Record<string, any[]> | null }) {
  const m = byCcy || {};
  if (!isMixed([m], t.currency) && t.basis !== FX_UNAVAILABLE) return null;
  const rows = Object.entries(m).flatMap(([c, outs]) => (outs || []).map((o: any) => ({ ...o, ccy: c, _k: `${c}:${o.scenario}` })));
  if (!rows.length) return null;
  const cols: Col<any>[] = [
    { key: "ccy", header: "Currency", render: (o) => <span className="ref">{o.ccy}</span>, value: (o) => o.ccy },
    { key: "scenario", header: "Scenario", render: (o) => <StatusChip status={o.scenario} tone={SCENARIO_TONE[String(o.scenario).toUpperCase()] ?? "neutral"} />, value: (o) => o.scenario },
    { key: "stressedEcl", header: "ECL · own currency", align: "right", nowrap: true, render: (o) => ccyAmount(o.stressedEcl, o.ccy), value: (o) => o.stressedEcl ?? 0 },
    { key: "eclIncrease", header: "Δ ECL", align: "right", nowrap: true, render: (o) => ccyAmount(o.eclIncrease, o.ccy), value: (o) => o.eclIncrease ?? 0 },
    { key: "stressedRwa", header: "RWA", align: "right", nowrap: true, render: (o) => ccyAmount(o.stressedRwa, o.ccy), value: (o) => o.stressedRwa ?? 0 },
  ];
  return (
    <div className="mt-12">
      <h4 className="mb-8">By currency · unconverted</h4>
      <DataTable minimal id="dash-stress-ccy" columns={cols} rows={rows} rowKey={(o) => o._k} />
    </div>
  );
}

/* ---------------------------------------------------------------- collections book */

const writeOffAwaiting = (c: any) => !!c.writeOffProposedBy && !c.writeOffDecidedBy && String(c.status).toUpperCase() === "OPEN";
const NPA_ORDER = ["LOSS", "DOUBTFUL", "SUBSTANDARD", "NPA", "STAGE_3", "SMA_2", "SMA_1", "SMA_0", "STAGE_2", "STAGE_1"];

/** Collections / NPA book (GET /decision/api/collections), grouped by NPA stage. */
function CollectionsBookCard({ q }: { q: AsyncResult<any[]> }) {
  const groups = useMemo(() => {
    const m = new Map<string, any[]>();
    for (const c of q.data ?? []) {
      const k = String(c.npaStage ?? "NOT STATED");
      m.set(k, [...(m.get(k) ?? []), c]);
    }
    const rank = (k: string) => { const i = NPA_ORDER.indexOf(k.toUpperCase()); return i < 0 ? NPA_ORDER.length : i; };
    return Array.from(m.entries()).sort((a, b) => rank(a[0]) - rank(b[0]) || a[0].localeCompare(b[0]));
  }, [q.data]);
  const cols: Col<any>[] = [
    {
      key: "case", header: "Case", nowrap: true,
      render: (c) => <SubjectLink type="CollectionsCase" id={c.id} deal={c.applicationReference} label={`#${c.id}`} title="Open the collections section of the Deal Workspace" />,
      value: (c) => c.id,
    },
    { key: "applicationReference", header: "Deal", nowrap: true, render: (c) => <span className="ref">{c.applicationReference}</span>, value: (c) => c.applicationReference ?? "" },
    { key: "counterpartyName", header: "Counterparty", value: (c) => c.counterpartyName ?? "" },
    { key: "status", header: "Status", render: (c) => <span className="row gap-6"><StatusChip status={c.status} />{writeOffAwaiting(c) && <StatusChip status="PROPOSED" label="WRITE-OFF PROPOSED" />}</span>, value: (c) => c.status ?? "" },
    { key: "daysPastDue", header: "DPD", align: "right", value: (c) => c.daysPastDue ?? 0 },
    { key: "overdueAmount", header: "Overdue", align: "right", nowrap: true, render: (c) => (c.currency ? fmt.money(c.overdueAmount, c.currency) : bookMoney(c.overdueAmount)), value: (c) => c.overdueAmount ?? 0 },
    { key: "assignedTo", header: "Assignee", render: (c) => (c.assignedTo ? <span className="ref">{c.assignedTo}</span> : <span className="muted">unassigned</span>), value: (c) => c.assignedTo ?? "" },
  ];
  return (
    <Card id="dash-collections" title="Collections book" sub="Collections and NPA cases across the book, grouped by NPA stage. A case opens the deal's collections section."
      right={<span className="row gap-6"><DeterministicBadge label="DPD · STAGE" /><HumanBadge label="NAMED HUMAN DECIDES" /></span>}>
      <AsyncState q={q} what="the collections book" isEmpty={(rows: any[]) => rows.length === 0}
        empty={{ title: "No collections cases", sub: "A case opens when the monitoring sweep escalates a severe signal, or an officer opens one on the Deal Workspace." }}>
        {() => (
          <div className="stack">
            {groups.map(([stage, rows]) => (
              <Panel key={stage} title={<span className="row gap-6"><StatusChip status={stage} /> <span className="small muted">{rows.length} case(s)</span></span>}>
                <DataTable minimal={rows.length <= 12} id={`dash-collections-${stage}`} columns={cols} rows={rows}
                  rowKey={(c) => String(c.id)} initialPageSize={12} />
              </Panel>
            ))}
          </div>
        )}
      </AsyncState>
    </Card>
  );
}

/** The last monitoring sweep: each escalated deal links to its collections case. */
function SweepResult({ rows, onClose }: { rows: any[]; onClose: () => void }) {
  const escalated = rows.filter((r) => r.escalated);
  const cols: Col<any>[] = [
    { key: "applicationReference", header: "Deal", nowrap: true, render: (r) => <span className="ref">{r.applicationReference}</span>, value: (r) => r.applicationReference ?? "" },
    { key: "counterpartyName", header: "Counterparty", value: (r) => r.counterpartyName ?? "" },
    { key: "signalsRaised", header: "Signals raised", align: "right", value: (r) => r.signalsRaised ?? 0 },
    { key: "escalationSignals", header: "Escalated on", render: (r) => (r.escalationSignals ?? []).join(", ") || "—", value: (r) => (r.escalationSignals ?? []).join(",") },
    {
      key: "case", header: "Collections", sortable: false, filterable: false, csv: false,
      render: (r) => (
        <span className="row gap-6">
          {r.collectionsCaseId != null && <SubjectLink type="CollectionsCase" id={r.collectionsCaseId} deal={r.applicationReference} label={`Case #${r.collectionsCaseId} →`} />}
          <CollectionsChip reference={r.applicationReference} />
        </span>
      ),
    },
  ];
  return (
    <Card title="Monitoring sweep result" sub={`${rows.length} deal(s) scanned · ${escalated.length} escalated to collections.`}
      right={<Button kind="ghost" size="sm" onClick={onClose}>Dismiss</Button>}>
      {escalated.length === 0
        ? <div className="muted">No deal met the escalation rule on this sweep.</div>
        : <DataTable minimal={escalated.length <= 12} id="dash-sweep-result" columns={cols} rows={escalated} rowKey={(r) => r.applicationReference} />}
    </Card>
  );
}
