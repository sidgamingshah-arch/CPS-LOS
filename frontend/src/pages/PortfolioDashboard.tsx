/**
 * Asset Quality Dashboard (Theme M, BDB; screen key `portfoliodashboard`) — read-only and deterministic. DPD buckets by
 * the governed PROVISIONING pack's IRAC / SMA classes, related-party exposure, the EAD-weighted average yield as priced,
 * the top-N ECL and the top defaulters, all from portfolio-service `GET /api/portfolio/dashboard`
 * (report-dataset-bankwide, so the screen opens only for the roles holding it: role-scope.ts FALLBACK). Money is in ONE
 * currency with its basis (SINGLE_CURRENCY / FX_CONVERTED / FX_UNAVAILABLE); a figure the service could not state
 * reads "Not stated", never 0. Excel and Print / PDF take the values exactly as shown here, every label through term()
 * as the screen's own label points do, so a NOMENCLATURE rename reads the same on screen and in the export.
 */
import { useState } from "react";
import { fmt, printing, reportingM, type DashboardBucket, type DashboardEclRow, type PortfolioDashboard as Dash } from "../api";
import { AsyncState, Card, type Col, DataTable, Notice, PageHeader, Select, Stat, StatGrid, StatusChip, useAsync } from "../ui";
import { useApp } from "../app-context";
import { term, useNomenclature } from "../nomenclature";
import { screenMeta } from "../screens";
import { BookAmount, BookBasisLine, BookWarnings, bookMoney, CcyList, type BookTruth } from "./BookShared";
import { dayStamp, type ExportCell, type ExportTable, printHtmlSections, XLSX_MIME, xlsxWorkbook } from "../table-export";

const truthOf = (d: Dash): BookTruth => ({
  basis: d.currencyBasis, currency: d.totalsCurrency, fx: d.fxEvidence ?? null, warnings: d.warnings ?? [],
  scope: "totals", excluded: [], excludedCount: null, coveredCount: null,
});

/** The basis in one sentence, for the export notes (the same words BookBasisLine shows). */
function basisText(d: Dash): string {
  const c = d.totalsCurrency ?? "";
  switch (d.currencyBasis) {
    case "SINGLE_CURRENCY": return `Money: all ${c} — every exposure is in ${c}; no FX conversion (SINGLE_CURRENCY).`;
    case "FX_CONVERTED": return `Money: converted to ${c} at limit-service's governed FX (FX_CONVERTED).`;
    case "FX_UNAVAILABLE": return `Money: Not stated in one currency — a governed rate into ${c} is missing (FX_UNAVAILABLE); per-currency figures are shown.`;
    default: return `Money: currency basis ${d.currencyBasis ?? "not stated"}.`;
  }
}

const BUCKET_LABEL: Record<string, string> = {
  CURRENT: "Current (0 DPD)", OVERDUE_STANDARD: "Overdue, standard", SMA_0: "SMA-0", SMA_1: "SMA-1", SMA_2: "SMA-2",
  SUB_STANDARD: "Sub-standard", DOUBTFUL: "Doubtful", LOSS: "Loss",
};
const ccyText = (m: Record<string, number | null> | undefined | null) =>
  Object.entries(m ?? {}).map(([k, v]) => `${k} ${v == null ? "Not stated" : fmt.money(v, "")}`).join(" · ");
const dpdRange = (b: DashboardBucket) => (b.dpdMin == null ? "—" : b.dpdMin === b.dpdMax ? `${b.dpdMin}` : `${b.dpdMin}–${b.dpdMax}`);
/** The ranked rows; with the ranking Not stated, each currency's own list one after another (never merged into one rank). */
const eclRowsOf = (ecl: Dash["topEcl"]): DashboardEclRow[] =>
  ecl?.rows ?? Object.values(ecl?.byCurrency ?? {}).flat();
const yieldText = (v: number | null | undefined) => (v == null ? "Not stated" : `${v.toFixed(6)} (rate as priced)`);
/** The screen's name as its page header shows it (the registry label through term()), for the export titles. */
const screenTitle = () => term(screenMeta("portfoliodashboard")?.label ?? "Asset Quality Dashboard");
/** Section titles, shared by the cards on screen and the export sheets / print headings. */
const SECTION = { summary: "Summary", dpd: "DPD buckets", topEcl: (n: number) => `Top ${n} ECL`, defaulters: "Top defaulters" } as const;

export default function PortfolioDashboard() {
  const { actor, notify } = useApp();
  const [topN, setTopN] = useState(10);
  const q = useAsync(() => reportingM.dashboard(actor, topN), [actor, topN]);
  return (
    <div className="stack">
      <PageHeader lanes={["det"]} actions={<>
        <Select value={String(topN)} onChange={(v) => setTopN(Number(v))} ariaLabel="How many rows in the top lists"
          options={[5, 10, 20, 50].map((n) => ({ code: String(n), label: `Top ${n}` }))} autoSingle={false} />
        <button className="btn subtle" data-export="xlsx" disabled={!q.data || q.loading} onClick={() => q.data && !q.loading && exportXlsx(q.data, topN)}>Export Excel</button>
        <button className="btn subtle" data-export="print" disabled={!q.data || q.loading}
          onClick={() => q.data && !q.loading && exportPrint(q.data, topN, notify)}>Print / PDF</button>
      </>} />
      <AsyncState q={q} what="the asset quality dashboard">
        {(d) => <div aria-busy={q.loading || undefined} className={q.loading ? "muted" : undefined}><Body d={d} topN={topN} /></div>}
      </AsyncState>
    </div>
  );
}

function columns(d: Dash) {
  const t = truthOf(d);
  const money = (v: number | null | undefined) => bookMoney(v, t);

  const bucketCols: Col<DashboardBucket>[] = [
    { key: "bucket", header: "Bucket", render: (b) => BUCKET_LABEL[b.bucket] ?? b.bucket, value: (b) => BUCKET_LABEL[b.bucket] ?? b.bucket },
    { key: "dpd", header: "Days past due (seen)", value: dpdRange },
    { key: "exposures", header: "Exposures", align: "right" },
    { key: "ead", header: d.totalsCurrency ? `EAD (${d.totalsCurrency})` : "EAD", align: "right",
      render: (b) => <BookAmount v={b.ead} t={t} nowrap />, value: (b) => money(b.ead) },
    { key: "byCcy", header: "EAD by currency", render: (b) => <CcyList map={b.eadByCurrency} />, value: (b) => ccyText(b.eadByCurrency) },
  ];
  const eclCols: Col<DashboardEclRow>[] = [
    { key: "applicationReference", header: "Deal", nowrap: true },
    { key: "counterpartyName", header: "Counterparty" },
    { key: "stage", header: "ECL stage", render: (r) => <StatusChip status={r.stage ?? "NOT_STATED"} />, value: (r) => r.stage ?? "Not stated" },
    { key: "iracClass", header: "IRAC class", value: (r) => r.iracClass ?? "Not stated" },
    { key: "daysPastDue", header: "DPD", align: "right", value: (r) => (r.daysPastDue == null ? "Not stated" : r.daysPastDue) },
    { key: "currency", header: "Currency", value: (r) => r.currency ?? "Not stated" },
    { key: "ead", header: "EAD", align: "right", value: (r) => (r.ead == null ? "Not stated" : fmt.money(r.ead, r.currency ?? "")) },
    { key: "reportedProvision", header: "Provision (ECL)", align: "right",
      value: (r) => (r.reportedProvision == null ? "Not stated" : fmt.money(r.reportedProvision, r.currency ?? "")) },
  ];
  return { bucketCols, eclCols };
}

/** The dashboard as export tables: the values exactly as the screen shows them, headers through term(). */
function sections(d: Dash, topN: number): ExportTable[] {
  const t = truthOf(d);
  const money = (v: number | null | undefined) => bookMoney(v, t);
  const { bucketCols, eclCols } = columns(d);
  const asAt = new Date(d.asOf).toLocaleString("en-GB");
  const rp = d.relatedParty ?? { status: "NOT_STATED", ead: null };
  const ay = d.averageYield ?? { averageYield: null };
  const ecl = d.topEcl ?? {};
  const eclRows = eclRowsOf(ecl);

  const plainTable = <R,>(title: string, cols: Col<R>[], rows: R[], notes: string[] = []): ExportTable => ({
    title: term(title), notes,
    headers: cols.map((c) => term(c.header)),
    rows: rows.map((r) => cols.map((c): ExportCell => {
      const v = c.value ? c.value(r) : (r as any)[c.key];
      return typeof v === "number" && Number.isFinite(v) ? v : v == null ? "Not stated" : String(v);
    })),
  });
  // Every label passes through term(), as on screen (Stat / DataTable headers): the same words under a rename.
  const summary: ExportTable = {
    title: term(SECTION.summary), headers: [term("Measure"), term("Value")], notes: [basisText(d), ...(d.warnings ?? [])],
    rows: ([
      ["Exposures", d.exposures],
      ["Currency basis", d.currencyBasis ?? "Not stated"],
      ["Totals currency", d.totalsCurrency ?? "Not stated"],
      ["Related-party EAD", rp.status === "READ" ? money(rp.ead) : `Not stated — ${rp.reason ?? "not read"}`],
      ["Average yield (EAD-weighted, as priced)", yieldText(ay.averageYield)],
      ["Deals with / without a priced rate", `${ay.dealsWithRate ?? 0} / ${ay.dealsWithoutRate ?? 0}`],
      ["Defaulters (ECL stage 3)", d.defaulters == null ? "Not stated" : d.defaulters],
      ["As at", asAt],
    ] as [string, ExportCell][]).map(([label, v]) => [term(label), v]),
  };
  return [summary, plainTable(SECTION.dpd, bucketCols, d.dpdBuckets ?? []),
    plainTable(SECTION.topEcl(topN), eclCols, eclRows, [ecl.ranking === "NOT_STATED" ? `Ranking Not stated: ${ecl.reason ?? "more than one currency and no governed rate"}.` : `Ranked by provision in ${ecl.rankingCurrency ?? d.totalsCurrency ?? ""}.`]),
    plainTable(SECTION.defaulters, eclCols, d.topDefaulters ?? [], ["ECL stage 3, by days past due."])];
}

function exportXlsx(d: Dash, topN: number) {
  const asAt = new Date(d.asOf).toLocaleString("en-GB");
  const blob = new Blob([xlsxWorkbook(sections(d, topN), [`${screenTitle()} as at ${asAt}`, "Deterministic: read from the figures of record; nothing recomputed."]) as BlobPart], { type: XLSX_MIME });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `asset-quality-dashboard-${dayStamp()}.xlsx`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

function exportPrint(d: Dash, topN: number, notify: (m: string, k?: any) => void) {
  printing.openHtmlWindow(
    printHtmlSections(screenTitle(), sections(d, topN), new Date().toISOString(), undefined,
      [basisText(d), `As at ${new Date(d.asOf).toLocaleString("en-GB")}`]),
    (m, err) => notify(m, err ? "err" : "ok"));
}

function Body({ d, topN }: { d: Dash; topN: number }) {
  useNomenclature(); // the section titles below go through term(), like the export's
  const t = truthOf(d);
  const { bucketCols, eclCols } = columns(d);
  const asAt = new Date(d.asOf).toLocaleString("en-GB");
  const rp = d.relatedParty ?? { status: "NOT_STATED", ead: null };
  const ay = d.averageYield ?? { averageYield: null };
  const ecl = d.topEcl ?? {};
  const eclRows = eclRowsOf(ecl);
  return (
    <>
      <div data-dashboard="portfolio" data-basis={d.currencyBasis ?? "LEGACY"}>
        <BookBasisLine t={t} what="EAD" />
        <BookWarnings t={t} />
        <StatGrid>
          <Stat label="Exposures" value={d.exposures.toLocaleString("en-US")} />
          <Stat label="Related-party EAD" value={rp.status === "READ" ? <BookAmount v={rp.ead} t={t} />
            : <span className="muted" title={rp.reason}>Not stated</span>} />
          <Stat label="Average yield (as priced)" value={yieldText(ay.averageYield)}
            title={`${ay.source ?? ""} · ${ay.dealsWithRate ?? 0} deals with a rate, ${ay.dealsWithoutRate ?? 0} without`} />
          <Stat label="Defaulters (ECL stage 3)" value={d.defaulters == null ? <span className="muted">Not stated</span>
            : d.defaulters.toLocaleString("en-US")} />
        </StatGrid>
        {rp.status !== "READ" && <Notice kind="warn" title="Related-party exposure not stated">{rp.reason ?? "counterparty-service could not be read."}</Notice>}
        <Card title={term(SECTION.dpd)} sub="IRAC / SMA class from the governed PROVISIONING pack; each exposure counted once">
          <DataTable id="asset-quality-dpd" rows={d.dpdBuckets ?? []} columns={bucketCols} rowKey={(b) => b.bucket}
            exportTitle={term(SECTION.dpd)} exportNotes={[basisText(d)]} />
        </Card>
        <Card title={term(SECTION.topEcl(topN))} sub={ecl.ranking === "NOT_STATED"
          ? `Ranking Not stated: ${ecl.reason ?? "more than one currency and no governed rate"}`
          : `Ranked by provision in ${ecl.rankingCurrency ?? d.totalsCurrency ?? ""}`}>
          <DataTable id="asset-quality-ecl" rows={eclRows} columns={eclCols} rowKey={(r) => r.applicationReference}
            exportTitle={term(SECTION.topEcl(topN))} exportNotes={[basisText(d)]} empty="No exposure carries an ECL provision." />
        </Card>
        <Card title={term(SECTION.defaulters)} sub="ECL stage 3, by days past due">
          <DataTable id="asset-quality-defaulters" rows={d.topDefaulters ?? []} columns={eclCols} rowKey={(r) => r.applicationReference}
            exportTitle={term(SECTION.defaulters)} empty="No exposure is in ECL stage 3." />
        </Card>
        <p className="muted small">As at {asAt}. Deterministic: read from the figures of record; nothing recomputed.</p>
      </div>
    </>
  );
}
