import { useMemo } from "react";
import { portfolio, risk, mis, fmt } from "../api";
import { useApp } from "../app-context";
import { Badge, Button, Card, type Col, DataTable, DeterministicBadge, Stat, useAsync } from "../ui";

export default function Dashboard() {
  const { actor, notify, nav } = useApp();
  const summary = useAsync(() => portfolio.summary(), []);
  const conc = useAsync(() => portfolio.concentration("IN-RBI"), []);
  const watch = useAsync(() => portfolio.watchlist(), []);
  const stress = useAsync(() => portfolio.stress(), []);
  const overrides = useAsync(() => risk.overrideStats("MID_CORPORATE"), []);
  // Richer at-a-glance book analytics (all deterministic MIS aggregations).
  const dash = useAsync(() => mis.dashboard(), []);
  const p360 = useAsync(() => mis.portfolio360(), []);
  const multi = useAsync(() => portfolio.concentrationMulti("IN-RBI"), []);
  // Backs the single-name concentration drill-down (counterparty name -> a deal reference).
  const expo = useAsync(() => portfolio.exposures(), []);

  const reloadAll = () => {
    summary.reload(); conc.reload(); watch.reload(); stress.reload(); overrides.reload();
    dash.reload(); p360.reload(); multi.reload(); expo.reload();
  };

  const scanAll = async () => {
    try { const s = await portfolio.scanAll(actor); notify(`EWS scan raised ${s.length} signal(s)`); reloadAll(); }
    catch (e: any) { notify(e.message, true); }
  };

  const monitorSweep = async () => {
    try {
      const r = await portfolio.monitorSweepAll(actor);
      const escalated = r.filter((x: any) => x.escalated);
      notify(escalated.length
        ? `Monitoring sweep escalated ${escalated.length} deal(s) to collections`
        : `Monitoring sweep: ${r.length} deal(s) scanned, none escalated`);
      reloadAll();
    } catch (e: any) { notify(e.message, true); }
  };

  const s = summary.data;

  // Drill helpers — every KPI tile / composition row / concentration line is now clickable.
  const scrollTo = (id: string) => document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
  const nameToRef = useMemo(() => {
    const m: Record<string, string> = {};
    (expo.data ?? []).forEach((e: any) => {
      if (e.counterpartyName && e.applicationReference && !m[e.counterpartyName]) m[e.counterpartyName] = e.applicationReference;
    });
    return m;
  }, [expo.data]);
  const drillName = (l: any) => {
    const r = nameToRef[l.label] || nameToRef[l.key];
    if (r) nav("customer360", r); else nav("exposures", `name:${l.label}`);
  };

  // ---- derived KPIs from the one-shot MIS dashboard payload (all deterministic) ----
  const comp = dash.data?.composition || {};
  const variance = dash.data?.rarocVariance || {};
  const ageing = dash.data?.pipelineAgeing || {};
  const wl = dash.data?.watchlist || {};

  const counts: Record<string, number> = ageing.countByStatus || {};
  const ages: Record<string, number> = ageing.avgAgeDays || {};
  const pipelineCount = Object.values(counts).reduce((a, b) => a + (b || 0), 0);
  let ageDays = 0, ageN = 0;
  Object.keys(ages).forEach((k) => { const n = counts[k] || 0; ageDays += (ages[k] || 0) * n; ageN += n; });
  const avgAge = ageN ? ageDays / ageN : null;

  const sev: Record<string, number> = wl.bySeverity || {};
  const critical = (sev.SEVERE || 0) + (sev.HIGH || 0);
  const segmentCount = Object.keys(comp.bySegment || {}).length;
  const jurisdictionCount = Object.keys(comp.byJurisdiction || {}).length;

  // RAROC variance ("worst by |Δ|") — model-fit / override-governance stats (PRD §11).
  const varianceRows: any[] = (variance.worstByVariance ?? []).map((r: any, i: number) => ({ ...r, _k: `${r.reference}:${r.period}:${i}` }));
  const varianceCols: Col<any>[] = [
    { key: "reference", header: "Deal", render: (r) => <span className="mono">{r.reference}</span>, value: (r) => r.reference ?? "" },
    { key: "period", header: "Period", value: (r) => r.period ?? "" },
    { key: "projectedRaroc", header: "Proj.", align: "right", render: (r) => fmt.pct(r.projectedRaroc, 2), value: (r) => r.projectedRaroc ?? 0 },
    { key: "actualRaroc", header: "Actual", align: "right", render: (r) => fmt.pct(r.actualRaroc, 2), value: (r) => r.actualRaroc ?? 0 },
    {
      key: "variance", header: "Δ", align: "right",
      render: (r) => <span style={{ color: r.variance < 0 ? "var(--bad)" : "var(--ok)" }}>{fmt.pct(r.variance, 2)}</span>,
      value: (r) => r.variance ?? 0,
    },
    {
      key: "material", header: "", sortable: false, filterable: false, csv: false,
      render: (r) => (r.absVariancePct > 0.25 ? <Badge kind="bad">material</Badge> : <Badge kind="ok">within</Badge>),
    },
  ];

  // Early-warning watchlist — agentic EWS flags; humans classify (never auto-reclassified).
  const watchCols: Col<any>[] = [
    { key: "counterpartyName", header: "Counterparty", value: (s) => s.counterpartyName ?? "" },
    { key: "signalType", header: "Signal", render: (s) => <span className="mono">{s.signalType}</span>, value: (s) => s.signalType ?? "" },
    {
      key: "severity", header: "Severity",
      render: (s) => <Badge kind={s.severity === "SEVERE" ? "bad" : s.severity === "HIGH" ? "warn" : "info"}>{s.severity}</Badge>,
      value: (s) => s.severity ?? "",
    },
    { key: "score", header: "Score", align: "right", render: (s) => fmt.num(s.score, 2), value: (s) => s.score ?? 0 },
  ];

  return (
    <div className="grid">
      <div className="grid cols-4">
        <Stat label="Booked exposures" value={s ? s.exposureCount : "—"} onClick={() => nav("exposures", "all")} title="Open the full exposure list" />
        <Stat label="Total EAD" value={s ? fmt.money(s.totalEad) : "—"} onClick={() => nav("exposures", "all")} title="Open the full exposure list" />
        <Stat label="Total RWA" value={s ? fmt.money(s.totalRwa) : "—"} onClick={() => nav("exposures", "all")} title="Open the full exposure list" />
        <Stat label="Reported provision (ECL/IRAC)" value={s ? fmt.money(s.totalReportedProvision) : "—"} onClick={() => scrollTo("dash-staging")} title="Jump to ECL staging" />
      </div>

      {/* Expanded credit-portfolio KPIs — deterministic MIS aggregations across the book. */}
      <div className="grid cols-4">
        <Stat label="RAROC variance (avg)"
          value={variance.averageVariance != null ? fmt.pct(variance.averageVariance, 2) : "—"}
          delta={variance.averageVariance == null ? undefined
            : variance.materialMisses ? `${variance.materialMisses} material miss(es)` : "within tolerance"}
          tone={variance.materialMisses ? "var(--bad)" : "var(--ok)"}
          onClick={() => scrollTo("dash-raroc")} title="Jump to RAROC variance" />
        <Stat label="Open EWS signals"
          value={wl.openCount ?? 0}
          delta={critical ? `${critical} severe/high` : "none critical"}
          tone={critical ? "var(--bad)" : "var(--ok)"}
          onClick={() => scrollTo("dash-watchlist")} title="Jump to the early-warning watchlist" />
        <Stat label="Exposures on book"
          value={dash.data ? (comp.exposureCount ?? pipelineCount) : "—"}
          delta={avgAge != null ? `${fmt.num(avgAge, 0)} avg days on book` : undefined}
          onClick={() => nav("exposures", "all")} title="Open the full exposure list" />
        <Stat label="Portfolio spread"
          value={segmentCount ? `${segmentCount} segment${segmentCount === 1 ? "" : "s"}` : "—"}
          delta={jurisdictionCount ? `${jurisdictionCount} jurisdiction${jurisdictionCount === 1 ? "" : "s"}` : undefined}
          onClick={() => scrollTo("dash-composition")} title="Jump to book composition" />
      </div>

      <div className="btnrow">
        <Button onClick={scanAll}>Run EWS scan across book</Button>
        <Button kind="primary" onClick={monitorSweep}>Run monitoring sweep</Button>
        <Button kind="subtle" onClick={reloadAll}>Refresh</Button>
        <span className="muted">Acting as {actor}</span>
      </div>

      <div className="grid cols-2">
        <Card id="dash-staging" title="IFRS 9 / Ind AS 109 staging" sub="Provision split by ECL stage (reported = per-jurisdiction policy). Click a stage to list its exposures.">
          {s && Object.keys(s.byStage || {}).length ? (
            <table>
              <thead><tr><th>Stage</th><th className="num">Exposures</th><th className="num">Provision</th></tr></thead>
              <tbody>
                {Object.entries(s.byStage).map(([stage, n]: any) => (
                  <tr key={stage} className="rowlink" onClick={() => nav("exposures", `stage:${stage}`)}>
                    <td><Badge kind={stage === "STAGE_3" ? "bad" : stage === "STAGE_2" ? "warn" : "ok"}>{stage}</Badge></td>
                    <td className="num">{n as number}</td>
                    <td className="num">{fmt.money((s.provisionByStage || {})[stage] || 0)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : <div className="muted">No exposures booked yet. Approve a deal, then book it on the Deals tab.</div>}
        </Card>

        <Card title="Model fit — rating override rate" sub="Override rate is a model-fit signal (PRD §11; alert &gt; 25%)."
          right={<Button kind="subtle" onClick={() => nav("risklab")}>Risk Lab →</Button>}>
          {overrides.data ? (
            <>
              <div className="stat"><div className="value">{fmt.pct(overrides.data.overrideRate, 1)}</div>
                <div className="muted">{overrides.data.overridden}/{overrides.data.total} MID_CORPORATE ratings overridden</div></div>
              <div style={{ marginTop: 10 }}>
                {overrides.data.exceedsAlertThreshold
                  ? <Badge kind="bad">Exceeds 25% — challenge the model</Badge>
                  : <Badge kind="ok">Within tolerance</Badge>}
              </div>
            </>
          ) : <div className="muted">No ratings yet.</div>}
        </Card>
      </div>

      {/* Book composition — EAD share across segment / grade / jurisdiction. Rows drill to the filtered list. */}
      <div className="grid cols-3" id="dash-composition">
        <Card title="Composition by segment" sub="Total EAD per segment — click to list." right={<DeterministicBadge />}>
          <DistTable map={comp.bySegment} onPick={(k) => nav("exposures", `segment:${k}`)} />
        </Card>
        <Card title="Composition by final grade" sub="Total EAD per internal grade — click to list.">
          <DistTable map={comp.byGrade} onPick={(k) => nav("exposures", `grade:${k}`)} />
        </Card>
        <Card title="Composition by jurisdiction" sub="Total EAD per regime — click to list.">
          <DistTable map={comp.byJurisdiction} onPick={(k) => nav("exposures", `jurisdiction:${k}`)} />
        </Card>
      </div>

      <div className="grid cols-2">
        <Card title="Pipeline ageing" sub="Average days on book by status.">
          {Object.keys(ages).length === 0 ? (
            <div className="muted">No exposures booked yet.</div>
          ) : (
            <div style={{ overflowX: "auto" }}>
              <table>
                <thead><tr><th>Status</th><th className="num">Count</th><th className="num">Avg age (days)</th></tr></thead>
                <tbody>
                  {Object.keys(ages).map((k) => (
                    <tr key={k} className="rowlink" onClick={() => nav("exposures", `status:${k}`)}>
                      <td><Badge>{k}</Badge></td>
                      <td className="num">{counts[k] || 0}</td>
                      <td className="num">{fmt.num(ages[k], 1)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        <Card id="dash-raroc" title="RAROC variance — worst by |Δ|"
          sub="Material miss = |actual − projected| / projected &gt; 25% (PRD §11 model governance). Click a row for Customer-360.">
          <DataTable
            id="dashboard-raroc-variance"
            columns={varianceCols}
            rows={varianceRows}
            rowKey={(r) => r._k}
            initialPageSize={10}
            onRowClick={(r) => r.reference && nav("customer360", r.reference)}
            empty={<div className="muted">No actual-RAROC observations yet — compute actuals on the workspace.</div>}
          />
        </Card>
      </div>

      {/* Portfolio-360 — book-level roll-up (surfaces vintage + status views not shown elsewhere). */}
      <Card title="Portfolio-360" sub="Book-level roll-up across every booked exposure." right={<DeterministicBadge />}>
        {!p360.data || !p360.data.exposureCount ? (
          <div className="muted">No exposures booked yet. The book-level roll-up populates once deals are booked.</div>
        ) : (
          <>
            <div className="grid cols-4" style={{ marginBottom: 6 }}>
              <Stat label="Exposures" value={p360.data.exposureCount ?? "—"} onClick={() => nav("exposures", "all")} title="Open the full exposure list" />
              <Stat label="Total EAD" value={p360.data.totalEad != null ? fmt.money(p360.data.totalEad) : "—"} onClick={() => nav("exposures", "all")} title="Open the full exposure list" />
              <Stat label="Total RWA" value={p360.data.totalRwa != null ? fmt.money(p360.data.totalRwa) : "—"} onClick={() => nav("exposures", "all")} title="Open the full exposure list" />
              <Stat label="Open signals" value={p360.data.openSignals ?? 0} onClick={() => scrollTo("dash-watchlist")} title="Jump to the early-warning watchlist" />
            </div>
            <div className="grid cols-2">
              <div>
                <h4>EAD by vintage year</h4>
                <DistTable map={p360.data.byVintageYear} />
              </div>
              <div>
                <h4>Exposures by status</h4>
                <CountTable map={p360.data.byStatus} onPick={(k) => nav("exposures", `status:${k}`)} />
              </div>
            </div>
          </>
        )}
      </Card>

      <Card title="Concentration vs limits" sub={conc.data ? `Total book ${fmt.money(conc.data.totalExposure)} · single-name & sector caps from the active limit pack · click a line to drill` : ""}>
        {conc.data ? (
          <>
            {conc.data.breaches?.length > 0 && (
              <div className="alert err">{conc.data.breaches.length} limit breach(es): {conc.data.breaches[0]}</div>
            )}
            <h4 style={{ marginTop: 6 }}>Single-name</h4>
            <ConcTable lines={conc.data.singleName} onPick={drillName} />
            <h4 style={{ marginTop: 14 }}>By segment</h4>
            <ConcTable lines={conc.data.segment} onPick={(l) => nav("exposures", `segment:${l.key}`)} />
          </>
        ) : <div className="muted">No exposures yet.</div>}
      </Card>

      {/* Multi-dimensional concentration — compact read-only summary; full drill-down lives on MIS. */}
      <Card title="Multi-dimensional concentration"
        sub={multi.data
          ? `${multi.data.dimensionCount ?? multi.data.dimensions?.length ?? 0} dimensions · ${multi.data.totalBreaches ?? 0} breach(es) · thresholds from the CONCENTRATION_LIMITS pack · click a dimension for the full view.`
          : ""}
        right={<DeterministicBadge />}>
        {multi.loading ? <div className="loading">Loading…</div> :
          !multi.data || !multi.data.dimensions?.length ? <div className="muted">No exposures booked yet.</div> : (
            <div className="table-scroll">
              <table>
                <thead>
                  <tr><th>Dimension</th><th>Basis</th><th className="num">Limit %</th><th className="num">Buckets</th>
                      <th className="num">Top share</th><th className="num">HHI</th><th>Status</th></tr>
                </thead>
                <tbody>
                  {multi.data.dimensions.map((d: any) => (
                    <tr key={d.dimension} className="rowlink" onClick={() => nav("mis")}>
                      <td className="mono">{String(d.dimension).replace(/_x_/g, " × ")}</td>
                      <td><Badge kind={d.basis === "CAPITAL" ? "info" : ""}>{d.basis}</Badge></td>
                      <td className="num">{d.limitPct != null ? (d.limitPct * 100).toFixed(0) + "%" : "—"}</td>
                      <td className="num">{d.bucketCount ?? "—"}</td>
                      <td className="num">{fmt.pct(d.topBucketShare, 1)}</td>
                      <td className="num">{d.hhi != null ? d.hhi.toFixed(3) : "—"}</td>
                      <td>{bandSummary(d.bands)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
      </Card>

      <div className="grid cols-2">
        <Card id="dash-watchlist" title="Early-warning watchlist" sub="Agentic EWS flags & ranks; humans classify and remediate (never auto-reclassified). Click a row for Customer-360.">
          <DataTable
            id="dashboard-watchlist"
            columns={watchCols}
            rows={watch.data ?? []}
            rowKey={(s) => String(s.id)}
            initialPageSize={10}
            onRowClick={(sig) => sig.applicationReference && nav("customer360", sig.applicationReference)}
            empty={<div className="muted">No open signals. Run an EWS scan.</div>}
          />
        </Card>

        <Card title="Stress testing" sub="Baseline / adverse / severe — PD/LGD stress to ECL & RWA impact.">
          {stress.data ? (
            <table>
              <thead><tr><th>Scenario</th><th className="num">ECL</th><th className="num">Δ ECL</th><th className="num">RWA</th></tr></thead>
              <tbody>
                {stress.data.outcomes.map((o: any) => (
                  <tr key={o.scenario}>
                    <td><Badge kind={o.scenario === "SEVERE" ? "bad" : o.scenario === "ADVERSE" ? "warn" : "ok"}>{o.scenario}</Badge></td>
                    <td className="num">{fmt.money(o.stressedEcl)}</td>
                    <td className="num">{fmt.money(o.eclIncrease)}</td>
                    <td className="num">{fmt.money(o.stressedRwa)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : <div className="muted">No exposures yet.</div>}
        </Card>
      </div>
    </div>
  );
}

/** EAD share bars for a {key -> amount} distribution (lifted from the MIS screen). */
function DistTable({ map, onPick }: { map: Record<string, number> | undefined; onPick?: (key: string) => void }) {
  if (!map || Object.keys(map).length === 0) return <div className="muted">No exposures booked yet.</div>;
  const total = Object.values(map).reduce((a, b) => a + b, 0);
  const sorted = Object.entries(map).sort((a: any, b: any) => b[1] - a[1]);
  return (
    <div style={{ overflowX: "auto" }}>
      <table>
        <thead><tr><th>Key</th><th className="num">EAD</th><th>Share</th></tr></thead>
        <tbody>
          {sorted.map(([k, v]) => (
            <tr key={k} className={onPick ? "rowlink" : undefined} onClick={onPick ? () => onPick(k) : undefined}>
              <td>{k}</td>
              <td className="num">{fmt.money(v as number)}</td>
              <td style={{ width: 160 }}>
                <div className="bar"><span style={{ width: `${total > 0 ? ((v as number) / total) * 100 : 0}%` }} /></div>
                <small className="prov">{total > 0 ? (((v as number) / total) * 100).toFixed(1) + "%" : ""}</small>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Simple {key -> count} table for count distributions (e.g. exposures by status). */
function CountTable({ map, onPick }: { map: Record<string, number> | undefined; onPick?: (key: string) => void }) {
  if (!map || Object.keys(map).length === 0) return <div className="muted">No exposures booked yet.</div>;
  return (
    <table>
      <tbody>
        {Object.entries(map).sort((a: any, b: any) => b[1] - a[1]).map(([k, v]) => (
          <tr key={k} className={onPick ? "rowlink" : undefined} onClick={onPick ? () => onPick(k) : undefined}>
            <td><Badge>{k}</Badge></td><td className="num">{v as number}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Roll-up band badge for a multi-dimensional concentration dimension. */
function bandSummary(b: any) {
  if (!b) return <Badge kind="ok">within</Badge>;
  if (b.breach > 0) return <Badge kind="bad">{b.breach} breach</Badge>;
  if (b.warning > 0) return <Badge kind="bad">{b.warning} warning</Badge>;
  if (b.watch > 0) return <Badge kind="warn">{b.watch} watch</Badge>;
  return <Badge kind="ok">within</Badge>;
}

function ConcTable({ lines, onPick }: { lines: any[]; onPick?: (line: any) => void }) {
  if (!lines?.length) return <div className="muted">—</div>;
  return (
    <table>
      <thead><tr><th>Name</th><th className="num">Exposure</th><th className="num">Share</th><th>Utilisation</th></tr></thead>
      <tbody>
        {lines.map((l) => (
          <tr key={l.key} className={onPick ? "rowlink" : undefined} onClick={onPick ? () => onPick(l) : undefined}>
            <td>{l.label}</td>
            <td className="num">{fmt.money(l.exposure)}</td>
            <td className="num">{fmt.pct(l.share, 1)}</td>
            <td style={{ width: 160 }}>
              <div className="bar"><span className={l.breach ? "over" : ""} style={{ width: `${Math.min(100, l.utilisation * 100)}%` }} /></div>
              <small className="prov">{fmt.pct(l.utilisation, 0)} of limit {l.breach ? "· BREACH" : ""}</small>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
