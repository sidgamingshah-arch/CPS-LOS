/**
 * Projection depth — the Projections screen's Scenarios, Rolling TTM, Group consolidated and Monte
 * Carlo tabs (risk-service ProjectionDepthService + ProjectionService.simulate).
 *
 * Every one of these is a DETERMINISTIC engine output that is advisory, not of record: none calls a
 * model, and none reads into or moves the rating, capital or pricing of record. Each tab therefore
 * pairs its output with the rating of record in a GovSplit marked UNCHANGED (contract §3.5), using
 * the response's own `authoritativeGrade` / `gradeUnchanged` where it states them. Refusals are
 * rendered by name — a missing scenario set, a short TTM window, an un-eliminated consolidation —
 * and never replaced by a plausible default.
 */
import { useMemo, useState } from "react";
import { fmt, projections } from "../api";
import { useApp } from "../app-context";
import {
  Badge, Card, Col, DataTable, DeterministicBadge, EmptyState, ErrorState, Field, GateButton, GovSplit, GradeBadge,
  KeyValue, LoadingState, NavLink, Notice, Panel, ProvenanceBadge, RefusalNotice, Stat, StatGrid, StatusChip,
  SubjectLink, TableScroll, humanizeKey, useAction, useAiCapability, useAsync,
} from "../ui";

type Year = { year: number; values: Record<string, number> };
const SCENARIO_ORDER = ["LIKELY", "BEST", "WORST"];

/** A projection grid number. The projection APIs state no currency for the proforma lines, so no money format. */
export const gridNum = (v: unknown, dp = 2) => (typeof v === "number" && Number.isFinite(v) ? fmt.num(v, dp) : "—");

/**
 * The advisory output beside the rating of record (contract §3.5). `gradeUnchanged === false` is
 * never dressed as UNCHANGED — it renders a warn notice instead.
 */
export function RatingOfRecord({ advisoryLabel, advisory, grade, gradeUnchanged }: {
  advisoryLabel: string; advisory: React.ReactNode; grade?: string | null; gradeUnchanged?: boolean | null;
}) {
  if (gradeUnchanged === false) {
    return (
      <Notice kind="warn" title="Rating of record reported as changed">
        The response says the rating of record moved while this output was produced — do not quote it beside this figure.
        {" "}<NavLink to="risklab" opts={{ focus: "tab:rating" }}>Open Risk Lab</NavLink>
      </Notice>
    );
  }
  return (
    <GovSplit advisoryLabel={advisoryLabel} advisoryLane="det" advisory={advisory}
      authLabel="Rating of record" authBadgeLabel="OF RECORD" unchangedLabel="UNCHANGED"
      auth={grade
        ? <div className="row gap-6"><GradeBadge grade={grade} /><span className="small muted">not read into or moved by this output</span></div>
        : <span className="small muted">Not rated yet — <NavLink to="workspace" opts={{ focus: "section:rating" }}>rate it on the Deal Workspace</NavLink>.</span>} />
  );
}

/** Line × year matrix (proforma years — an allowed raw table, contract §8.1 (a)). */
export function YearGrid({ lines, labels, base, years, fmtLine }: {
  lines: string[]; labels?: string[]; base?: Record<string, number> | null; years: Year[];
  fmtLine?: (line: string, v: unknown) => string;
}) {
  const f = fmtLine ?? ((_l: string, v: unknown) => gridNum(v));
  return (
    <TableScroll>
      {/* ui-contract: allow raw-table — proforma line × year matrix */}
      <table>
        <thead>
          <tr>
            <th>Line</th>
            {base && <th className="num">Base</th>}
            {years.map((y) => <th key={y.year} className="num">Y{y.year}</th>)}
          </tr>
        </thead>
        <tbody>
          {lines.map((k, i) => (
            <tr key={k}>
              <td>{labels?.[i] ?? k} <span className="ref small muted">{k}</span></td>
              {base && <td className="num">{f(k, base[k])}</td>}
              {years.map((y) => (
                <td key={y.year} className="num">{k === "DSCR" ? <b>{f(k, y.values?.[k])}</b> : f(k, y.values?.[k])}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </TableScroll>
  );
}

function MethodNotes({ notes }: { notes?: string[] | null }) {
  if (!notes || notes.length === 0) return null;
  return (
    <Panel title="Method">
      <ul className="small muted mb-0">{notes.map((n, i) => <li key={i}>{n}</li>)}</ul>
    </Panel>
  );
}

const signed = (v: number) => `${v > 0 ? "+" : ""}${fmt.num(v, 3)}`;
/** A scenario delta on a rate driver (growth, margin, rate, % of revenue) as signed percentage points: +0.05 → "+5.0 pp". */
const signedPp = (v: number) => (Number.isFinite(v) ? `${v > 0 ? "+" : ""}${fmt.num(v * 100, 1)} pp` : "—");

/** Canonical chart line labels (origination CanonicalChart + the cash-flow lines); the TTM window states codes only. */
const CANONICAL_LINE_LABEL: Record<string, string> = {
  REVENUE: "Revenue", COGS: "COGS", OPERATING_EXPENSES: "Operating expenses", DEPRECIATION: "Depreciation",
  INTEREST_EXPENSE: "Interest expense", TAX: "Tax", CFO: "Cash flow from operations", GROSS_PROFIT: "Gross profit",
  EBITDA: "EBITDA", EBIT: "EBIT", PBT: "Profit before tax", PAT: "Profit after tax", TOTAL_ASSETS: "Total assets",
  CURRENT_ASSETS: "Current assets", CASH: "Cash", CURRENT_LIABILITIES: "Current liabilities",
  SHORT_TERM_DEBT: "Short-term debt", LONG_TERM_DEBT: "Long-term debt", CURRENT_PORTION_LTD: "Current portion of long-term debt",
  NET_WORTH: "Net worth", TOTAL_DEBT: "Total debt", WORKING_CAPITAL: "Working capital", DEBT_SERVICE: "Debt service",
  CFO_INDIRECT: "CFO (indirect method)", CFI: "Cash flow from investing", CFF: "Cash flow from financing", CAPEX: "Capex",
  WC_CHANGE: "Working-capital change", CF_UNEXPLAINED: "Cash flow unexplained", FREE_CASH_FLOW: "Free cash flow",
  NET_CHANGE_IN_CASH: "Net change in cash", DSCR: "DSCR",
};

type Labels = { drivers: Map<string, string>; lines: Map<string, string> };

/**
 * The deal's projection template labels (driver key → label, proforma line key → label), read from the same
 * projection view the Projections page already loaded. The depth endpoints state keys only; a failed read
 * just leaves the humanised key.
 */
function useTemplateLabels(dealRef: string): Labels {
  const q = useAsync<any>(() => projections.view(dealRef), [dealRef]);
  return useMemo(() => {
    const drivers = new Map<string, string>();
    for (const d of q.data?.drivers ?? []) if (d?.key && d?.label) drivers.set(String(d.key), String(d.label));
    const lines = new Map<string, string>();
    (q.data?.lineKeys ?? []).forEach((k: string, i: number) => { const l = q.data?.lineLabels?.[i]; if (k && l) lines.set(String(k), String(l)); });
    return { drivers, lines };
  }, [q.data]);
}

/** A driver's label: the template's, else the humanised key. */
const driverLabel = (k: string, labels?: Labels) => labels?.drivers.get(k) ?? humanizeKey(k);
/** A line item's label: the template's, else the canonical chart's, else the humanised key. */
const lineLabel = (k: string, labels?: Labels) => labels?.lines.get(k) ?? CANONICAL_LINE_LABEL[k] ?? humanizeKey(k);
/** Label first, the code verbatim beside it (as the proforma grid does). */
function LineName({ k, labels }: { k: string; labels?: Labels }) {
  return <span title={k}>{lineLabel(k, labels)} <span className="ref small muted">{k}</span></span>;
}

/* ------------------------------------------------------------------ scenarios */

type GradeProps = { grade?: string | null; gradeUnchanged?: boolean | null };

export function ScenariosTab({ dealRef, grade, gradeUnchanged }: { dealRef: string } & GradeProps) {
  const q = useAsync<any>(() => projections.scenarios(dealRef), [dealRef]);
  const labels = useTemplateLabels(dealRef);
  if (q.loading && !q.data) return <LoadingState label="Loading the three-scenario proforma" />;
  if (q.error) {
    if (q.errorStatus === 409) {
      return (
        <div className="stack">
          <Card title="Scenarios">
            <EmptyState glyph="◇" title="No scenario set configured"
              sub={`${q.error} No downside is defaulted in its place.`}
              action={<NavLink to="masters" kind="button" opts={{ focus: "type:PROJECTION_SCENARIO_SET" }}>Open PROJECTION_SCENARIO_SET in Master Data →</NavLink>} />
          </Card>
          <RatingOfRecord advisoryLabel="Three-scenario proforma" grade={grade} gradeUnchanged={gradeUnchanged}
            advisory={<span className="small muted">Nothing computed — no scenario set is configured.</span>} />
        </div>
      );
    }
    return <ErrorState what="the scenario proforma" error={q.error} status={q.errorStatus} onRetry={q.reload} />;
  }
  const d = q.data;
  const scenarios: any[] = [...(d.scenarios ?? [])].sort((a, b) => SCENARIO_ORDER.indexOf(a.code) - SCENARIO_ORDER.indexOf(b.code));
  const years: number[] = (scenarios[0]?.years ?? []).map((y: Year) => y.year);
  const dscrRows = scenarios.map((s) => ({ code: s.code, label: s.label, byYear: new Map<number, number>((s.years ?? []).map((y: Year) => [y.year, y.values?.DSCR])) }));
  const dscrCols: Col<(typeof dscrRows)[number]>[] = [
    { key: "code", header: "Scenario", render: (r) => <span className="ref">{r.code}</span> },
    ...years.map((y) => ({ key: `y${y}`, header: `Y${y} DSCR`, align: "right" as const, sortable: false, render: (r: (typeof dscrRows)[number]) => gridNum(r.byYear.get(y)) })),
  ];
  return (
    <div className="stack">
      <Card title="Three-scenario proforma"
        sub={`${d.templateKey} v${d.templateVersion} · ${d.horizonYears}-year horizon. Deltas are added to the analyst's effective drivers.`}
        right={<span className="gov-chips"><DeterministicBadge label="DETERMINISTIC · ADVISORY" /><Badge kind="info">DELTAS · {d.scenarioSource}</Badge></span>}>
        <div className="grid cols-3">
          {scenarios.map((s) => (
            <Panel key={s.code} title={<span className="row gap-6"><span className="ref">{s.code}</span><span className="small muted">{s.label}</span></span>}>
              <StatGrid><Stat label="Final-year DSCR" value={gridNum(s.finalDscr)} /></StatGrid>
              <div className="mt-8">
                <KeyValue keyPrefix={s.code} items={Object.entries(s.deltas ?? {}).map(([k, v]) => [
                  <span key={k} title={k}>{driverLabel(k, labels)}</span>,
                  <span className="num" title={`delta ${signed(Number(v))} added to the driver`}>{signedPp(Number(v))}</span>,
                ])} />
              </div>
            </Panel>
          ))}
        </div>
        {(d.nonFlexedDrivers ?? []).length > 0 && (
          <div className="small muted mt-8">
            Not flexed by any scenario: {(d.nonFlexedDrivers as string[]).map((k, i) => (
              <span key={k} title={k}>{i > 0 ? ", " : ""}{driverLabel(k, labels)}</span>
            ))} — so the debt path is identical across scenarios.
          </div>
        )}
        <div className="row mt-8">
          <span className="small muted">Scenario deltas are governed config:</span>
          <NavLink to="masters" kind="chip" opts={{ focus: `type:${d.scenarioSource === "PROJECTION_TEMPLATE" ? "PROJECTION_TEMPLATE" : "PROJECTION_SCENARIO_SET"}` }}>
            {d.scenarioSource === "PROJECTION_TEMPLATE" ? "PROJECTION_TEMPLATE" : "PROJECTION_SCENARIO_SET"} →
          </NavLink>
        </div>
      </Card>
      <Card title="Projected DSCR by scenario">
        <DataTable minimal id="projection-scenario-dscr" columns={dscrCols} rows={dscrRows} rowKey={(r) => r.code} />
      </Card>
      <RatingOfRecord advisoryLabel="Three-scenario final-year DSCR" grade={d.authoritativeGrade} gradeUnchanged={d.gradeUnchanged}
        advisory={<KeyValue keyPrefix="sc" items={scenarios.map((s) => [s.code, <span className="num">{gridNum(s.finalDscr)}</span>])} />} />
      <MethodNotes notes={d.methodologyNotes} />
    </div>
  );
}

/* ------------------------------------------------------------------ rolling TTM */

const TTM_REFUSALS = new Set(["INCOMPLETE_WINDOW", "MIXED_CURRENCY", "NO_FULL_COVERAGE_LINES"]);

export function TtmTab({ dealRef, grade, gradeUnchanged }: { dealRef: string; grade?: string | null; gradeUnchanged?: boolean | null }) {
  const q = useAsync<any>(() => projections.ttm(dealRef), [dealRef]);
  if (q.loading && !q.data) return <LoadingState label="Loading the rolling TTM window" />;
  if (q.error) return <ErrorState what="the rolling TTM window" error={q.error} status={q.errorStatus} onRetry={q.reload} />;
  const d = q.data;
  const ccy: string | undefined = d.currency || undefined;
  const money = (v: number) => (ccy ? fmt.money(v, ccy) : gridNum(v));
  const refused = TTM_REFUSALS.has(d.status) || !d.computable;
  const flows = d.flowLines ? Object.entries(d.flowLines as Record<string, number>) : null;
  const stocks = d.stockLines ? Object.entries(d.stockLines as Record<string, number>) : null;
  const periodCols: Col<any>[] = [
    { key: "label", header: "Period", render: (p) => <span className="ref">{p.label}</span> },
    { key: "currency", header: "Currency" },
    { key: "periodMonths", header: "Months in period", align: "right" },
    { key: "monthsUsed", header: "Months used", align: "right" },
    { key: "annualisationFactor", header: "Annualisation factor", align: "right", render: (p) => fmt.num(p.annualisationFactor, 3) },
    { key: "contributionBasis", header: "Basis", render: (p) => <span className="small">{String(p.contributionBasis ?? "").replace(/_/g, " ")}</span> },
  ];
  const refusalCols: Col<any>[] = [
    { key: "line", header: "Line", render: (r) => <LineName k={String(r.line ?? "")} /> },
    // A named refusal bucket, not a workflow status: always warn.
    { key: "reason", header: "Refused as", render: (r) => <StatusChip label={String(r.reason ?? "").replace(/_/g, " ")} tone="warn" /> },
    { key: "detail", header: "Detail", render: (r) => <span className="small">{r.detail}</span> },
  ];
  return (
    <div className="stack">
      <Card title="Rolling trailing-twelve-month window"
        sub="Assembled from the spread's own annualised period values; flows scaled by months used, stocks quoted as at the latest period."
        right={<span className="gov-chips">
          <DeterministicBadge label="DETERMINISTIC · ADVISORY" />
          {/* The window's outcome bucket — not in the workflow vocabulary, so the tone is explicit. */}
          <StatusChip status={d.status} tone={refused ? "warn" : "ok"} />
        </span>}>
        {refused && (
          <Notice kind="warn" title={`${String(d.status).replace(/_/g, " ")} — no TTM is stated`}>
            The window cannot state a trailing-twelve-month figure, so none is shown (not a zero).
          </Notice>
        )}
        {!d.spreadConfirmed && (
          <div className="mt-8">
            <Notice kind="warn">The spread behind this window is not confirmed — these are working figures. <NavLink to="spreading">Review it in Financial Spreading</NavLink></Notice>
          </div>
        )}
        <div className="mt-8">
          <StatGrid>
            <Stat label="Months covered" value={String(d.monthsCovered ?? 0)} />
            <Stat label="Currency" value={d.currency ?? "—"} />
            <Stat label="Periods" value={String((d.periods ?? []).length)} />
          </StatGrid>
        </div>
        {(d.periods ?? []).length > 0 && (
          <div className="mt-12"><DataTable minimal id="projection-ttm-periods" columns={periodCols} rows={d.periods} rowKey={(p) => p.label} /></div>
        )}
      </Card>
      {(d.refusedLines ?? []).length > 0 && (
        <Card title="Refused lines" sub="Each line the window cannot state, named with its bucket — none is dropped silently.">
          <DataTable minimal id="projection-ttm-refusals" columns={refusalCols} rows={d.refusedLines} rowKey={(r) => `${r.line}:${r.reason}`} />
        </Card>
      )}
      {(flows || stocks) && (
        <div className="grid cols-2">
          {flows && (
            <Card title="TTM flows">
              <KeyValue keyPrefix="flow" items={flows.map(([k, v]) => [<LineName key={k} k={k} />, money(v)])} />
            </Card>
          )}
          {stocks && (
            <Card title={`Stocks as at ${d.stockAsOf ?? "—"}`}>
              <KeyValue keyPrefix="stock" items={stocks.map(([k, v]) => [<LineName key={k} k={k} />, money(v)])} />
            </Card>
          )}
        </div>
      )}
      <RatingOfRecord advisoryLabel="Rolling TTM window" grade={grade} gradeUnchanged={gradeUnchanged}
        advisory={<span className="row gap-6"><StatusChip status={d.status} tone={refused ? "warn" : "ok"} /><span className="small muted">{d.monthsCovered ?? 0} month(s) covered</span></span>} />
      <MethodNotes notes={d.methodologyNotes} />
    </div>
  );
}

/* ------------------------------------------------------------------ group consolidated */

export function ConsolidatedTab({ dealRef, grade, gradeUnchanged }: { dealRef: string } & GradeProps) {
  const q = useAsync<any>(() => projections.consolidated(dealRef), [dealRef]);
  const labels = useTemplateLabels(dealRef);
  if (q.loading && !q.data) return <LoadingState label="Loading the group consolidation" />;
  if (q.error) {
    if (q.errorStatus === 409) {
      return (
        <div className="stack">
          <Card title="Group consolidated">
            <EmptyState glyph="◇" title="No financials to consolidate" sub={q.error}
              action={<NavLink to="spreading" kind="button">Open Financial Spreading →</NavLink>} />
          </Card>
          <RatingOfRecord advisoryLabel="Group-consolidated proforma" grade={grade} gradeUnchanged={gradeUnchanged}
            advisory={<span className="small muted">Nothing consolidated — refused rather than shown as an empty grid.</span>} />
        </div>
      );
    }
    if (q.errorStatus === 502) return <ErrorState what="the group consolidation (upstream unreadable)" error={q.error} status={502} onRetry={q.reload} />;
    return <ErrorState what="the group consolidation" error={q.error} status={q.errorStatus} onRetry={q.reload} />;
  }
  const d = q.data;
  const summed: string[] = d.summedLines ?? [];
  const rederived: string[] = d.rederivedLines ?? [];
  const lines = Object.keys(d.baseYear ?? (d.years?.[0]?.values ?? {}));
  const unEliminated = d.consolidationBasis === "UN_ELIMINATED_AGGREGATION" || d.intercompanyEliminated === false;
  const solo = d.status === "SOLO";
  const includedCols: Col<any>[] = [
    { key: "counterpartyName", header: "Member", render: (m) => <SubjectLink type="Counterparty" id={m.counterpartyRef} cp={m.counterpartyRef} label={m.counterpartyName || m.counterpartyRef} /> },
    { key: "applicationReference", header: "Deal", render: (m) => m.applicationReference ? <SubjectLink type="Application" id={m.applicationReference} deal={m.applicationReference} /> : "—" },
    { key: "currency", header: "Currency" },
    { key: "driverOverridesNotApplied", header: "Own drivers not applied",
      render: (m) => (m.driverOverridesNotApplied ?? []).length
        ? <span className="small" title={(m.driverOverridesNotApplied as string[]).join(", ")}>{(m.driverOverridesNotApplied as string[]).map((k) => driverLabel(k, labels)).join(", ")}</span>
        : <span className="muted small">none</span> },
  ];
  const excludedCols: Col<any>[] = [
    { key: "counterpartyName", header: "Member", render: (m) => <SubjectLink type="Counterparty" id={m.counterpartyRef} cp={m.counterpartyRef} label={m.counterpartyName || m.counterpartyRef} /> },
    // A named exclusion bucket, not a workflow status: always warn.
    { key: "reason", header: "Excluded as", render: (m) => <StatusChip label={String(m.reason ?? "").replace(/_/g, " ")} tone="warn" /> },
    { key: "detail", header: "Detail", render: (m) => <span className="small">{m.detail}</span> },
  ];
  return (
    <div className="stack">
      <Card title="Group-consolidated proforma"
        sub={`${d.templateKey} v${d.templateVersion} · ${d.horizonYears}-year horizon · driver basis ${String(d.driverBasis ?? "—").replace(/_/g, " ")}`}
        right={<span className="gov-chips">
          <DeterministicBadge label="DETERMINISTIC · ADVISORY" />
          {/* SOLO is in the vocabulary (info); CONSOLIDATED is a basis fact stated by the API. */}
          <StatusChip status={d.status} tone={solo ? "info" : "ok"} />
        </span>}>
        {unEliminated && (
          <div className="row">
            <StatusChip label="UN-ELIMINATED AGGREGATION · intercompany NOT eliminated" tone="warn"
              title="Intercompany balances and trading are NOT eliminated — this is an aggregation, not a true consolidation" />
          </div>
        )}
        {solo ? (
          <div className="mt-8">
            <Notice kind="info" title="SOLO — the obligor is tagged to no group">
              A fact, not a failure: the figures below are the obligor's own. <NavLink to="groups">Borrower Groups</NavLink>
            </Notice>
          </div>
        ) : (
          <div className="mt-8">
            <StatGrid>
              <Stat label="Included members" value={String(d.includedCount ?? 0)} />
              <Stat label="Excluded members" value={String(d.excludedCount ?? 0)} tone={(d.excludedCount ?? 0) > 0 ? "warn" : undefined} />
              <Stat label="Currency" value={d.currency ?? "—"} />
            </StatGrid>
            <div className="row mt-8">
              {d.groupName && <span className="small">Group <b>{d.groupName}</b></span>}
              {d.groupReference && <NavLink to="groups" kind="chip" opts={{ focus: `group:${d.groupReference}` }}>Borrower Groups →</NavLink>}
              <NavLink to="globalcashflow" kind="chip" opts={d.groupReference ? { focus: `group:${d.groupReference}` } : undefined}>Global Cash-flow →</NavLink>
            </div>
          </div>
        )}
      </Card>
      {(d.included ?? []).length > 0 && (
        <Card title="Included members">
          <DataTable minimal id="projection-consolidated-included" columns={includedCols} rows={d.included} rowKey={(m) => String(m.counterpartyRef)} />
        </Card>
      )}
      {(d.excluded ?? []).length > 0 && (
        <Card title="Excluded members" sub="Each member left out, with the named reason.">
          <DataTable minimal id="projection-consolidated-excluded" columns={excludedCols} rows={d.excluded} rowKey={(m) => `${m.counterpartyRef}:${m.reason}`} />
        </Card>
      )}
      {(d.years ?? []).length > 0 && (
        <Card title="Consolidated grid"
          sub={`Unscaled, in ${d.currency ?? "the stated currency"}. Summed across members: ${summed.map((k) => lineLabel(k, labels)).join(", ") || "none"}. Re-derived from the summed grid (a ratio is never summed): ${rederived.map((k) => lineLabel(k, labels)).join(", ") || "none"}.`}>
          <YearGrid lines={lines} labels={lines.map((k) => lineLabel(k, labels))} base={d.baseYear} years={d.years} />
        </Card>
      )}
      <RatingOfRecord advisoryLabel="Group-consolidated proforma" grade={d.authoritativeGrade} gradeUnchanged={d.gradeUnchanged}
        advisory={<span className="row gap-6"><StatusChip status={d.status} tone={solo ? "info" : "ok"} />{unEliminated && <span className="small muted">intercompany not eliminated</span>}</span>} />
      <MethodNotes notes={d.methodologyNotes} />
    </div>
  );
}

/* ------------------------------------------------------------------ Monte Carlo */

export function MonteCarloTab({ dealRef }: { dealRef: string }) {
  const { actor } = useApp();
  const enabled = useAiCapability("monte-carlo-projection");
  const { run, busy, refusal } = useAction();
  const [iterations, setIterations] = useState("");
  const [result, setResult] = useState<any>(null);
  const itErr = iterations.trim() === "" ? null : (!/^\d+$/.test(iterations.trim()) || Number(iterations) <= 0 ? "A positive whole number, or blank for the server default." : null);
  const simulate = () => run(
    () => projections.simulate(dealRef, iterations.trim() ? Number(iterations) : undefined, actor),
    { success: (r: any) => `Simulated ${r.iterations} runs`, onDone: setResult },
  );
  const lineCols: Col<any>[] = useMemo(() => [
    { key: "label", header: "Line", render: (l) => <>{l.label} <span className="ref small muted">{l.line}</span></> },
    { key: "p10", header: "P10", align: "right", render: (l) => gridNum(l.p10) },
    { key: "p50", header: "P50", align: "right", render: (l) => gridNum(l.p50) },
    { key: "p90", header: "P90", align: "right", render: (l) => gridNum(l.p90) },
    { key: "mean", header: "Mean", align: "right", render: (l) => gridNum(l.mean) },
  ], []);
  const driverCols: Col<any>[] = useMemo(() => [
    { key: "label", header: "Driver", render: (d) => <>{d.label} <span className="ref small muted">{d.key}</span></> },
    { key: "mean", header: "Mean", align: "right", render: (d) => fmt.num(d.mean, 4) },
    { key: "volatility", header: "σ (fraction)", align: "right", render: (d) => fmt.num(d.volatility, 4) },
    { key: "sources", header: "Calibration sources", render: (d) => <span className="small">{(d.sources ?? []).join(", ")}</span> },
  ], []);
  if (!enabled) {
    return (
      <Notice kind="warn" title="Monte Carlo is switched off">
        AI capability monte-carlo-projection is switched off — see <NavLink to="governance" opts={{ focus: "capability:monte-carlo-projection" }}>AI Governance</NavLink>.
      </Notice>
    );
  }
  // The response carries no model flag today; if it ever does, the chip follows it (contract §3.2).
  const chip = result && typeof result.llmDrafted === "boolean"
    ? <ProvenanceBadge modelDrafted={result.llmDrafted} />
    : <DeterministicBadge label={result && Number.isSafeInteger(result.seed) ? `DETERMINISTIC · SIMULATION (seed ${result.seed})` : "DETERMINISTIC · SIMULATION (SEEDED)"} />;
  // The seed arrives as a JSON number; past 2^53 the browser cannot hold it exactly, so it is never
  // quoted as if it were (backend follow-up: send it as a string).
  const seedText = result ? (Number.isSafeInteger(result.seed) ? `seed ${result.seed}` : `seed ≈ ${result.seed} (rounded by the browser — beyond exact integer precision)`) : "";
  return (
    <div className="stack">
      <Card title="Monte Carlo DSCR distribution"
        sub="Stochastic runs of the deterministic proforma with drivers sampled from their calibrated distributions. Seeded, so a run is reproducible."
        right={chip}>
        <div className="form-grid">
          <Field label="Iterations (optional)" error={itErr} hint="Blank uses the server default.">
            <input inputMode="numeric" value={iterations} onChange={(e) => setIterations(e.target.value)} placeholder="server default" />
          </Field>
        </div>
        <div className="btnrow">
          <GateButton allowed={!itErr} reason={itErr} busy={busy} onClick={simulate}>Run simulation</GateButton>
        </div>
        {refusal && <div className="mt-8"><RefusalNotice message={refusal} /></div>}
        {!result && <div className="mt-12"><EmptyState glyph="◌" title="No simulation run yet" sub="Run one to see the final-year DSCR band and the covenant-breach probability." /></div>}
        {result && (
          <div className="mt-12">
            <StatGrid>
              <Stat label="DSCR P10" value={gridNum(result.dscrP10)} />
              <Stat label="DSCR P50" value={gridNum(result.dscrP50)} />
              <Stat label="DSCR P90" value={gridNum(result.dscrP90)} />
              <Stat label="DSCR mean" value={gridNum(result.dscrMean)} />
              <Stat label="Breach probability" value={fmt.pct(result.dscrBreachProbability, 1)} tone={result.dscrBreachProbability > 0 ? "warn" : "ok"} />
            </StatGrid>
            <div className="small muted mt-8">{result.iterations} iterations · {seedText} · {result.templateKey} v{result.templateVersion}</div>
          </div>
        )}
      </Card>
      {result && (
        <>
          <Card title="Final-year lines"><DataTable minimal id="projection-mc-lines" columns={lineCols} rows={result.finalYearLines ?? []} rowKey={(l) => l.line} /></Card>
          <Card title="Sampled drivers"><DataTable minimal id="projection-mc-drivers" columns={driverCols} rows={result.drivers ?? []} rowKey={(d) => d.key} /></Card>
          <RatingOfRecord advisoryLabel="Monte Carlo final-year DSCR" grade={result.authoritativeGrade} gradeUnchanged={result.gradeUnchanged}
            advisory={<KeyValue keyPrefix="mc" items={[["P10 · P50 · P90", <span className="num">{gridNum(result.dscrP10)} · {gridNum(result.dscrP50)} · {gridNum(result.dscrP90)}</span>], ["Breach probability", <span className="num">{fmt.pct(result.dscrBreachProbability, 1)}</span>]]} />} />
          <MethodNotes notes={result.methodologyNotes} />
        </>
      )}
    </div>
  );
}
