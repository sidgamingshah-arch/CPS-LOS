/**
 * Dashboard Designer (U5 lane e) — dashboards of KPI / TABLE / BAR widgets over the governed report datasets.
 *
 * Every widget is read AS ITS READER: the server resolves the signed-in person's scope and runs the widget's
 * definition through the report engine exactly as Report Builder would for that person. A shared dashboard is a
 * DASHBOARD_DEFINITION master record (maker-checker on Master Data); a personal one is the reader's own. A held
 * shared record (invalid, ambiguous, not global, not approved by people) renders one refusal and no widget.
 *
 * Every value on screen is the ReportResult's own: no browser sum, rounding or currency guess. A null reads
 * "Not stated". A bar is drawn only through Progress, never for a null and never for a negative value (that widget
 * is shown as its table). The page carries no inline style: the grid is the shared .grid / .cols-N classes, one per
 * stored position.row, in position.col order; width and height are validated and stored but not drawn here.
 */
import { useMemo, useState } from "react";
import {
  dashboards, masters, reports, type DashboardDefinition, type DashboardView, type DashboardWidget,
  type ReportResult, type ScopeUnit, type WidgetRun,
} from "../api";
import { useApp } from "../app-context";
import { ccyAmount } from "./BookShared";
import {
  Button, Card, type Col, DataTable, DeterministicBadge, EntityPicker, Field, GateButton, NavLink, Notice,
  PageHeader, Progress, RefusalNotice, Select, Stat, StatGrid, Tabs, useAction, useAsync, useConfirm,
} from "../ui";

type FieldMeta = { name: string; type: string; dimension: boolean; measure: boolean; currencyField?: string };
type DatasetMeta = { key: string; label: string; fields: FieldMeta[]; scoped?: boolean; sources?: string[];
  aggregations: string[]; stringOps: string[]; numberOps: string[] };

const NUM = new Intl.NumberFormat("en-US", { maximumFractionDigits: 4 });
const NUMERIC = (t: string) => t === "NUMBER" || t === "INT";
/** The reader's scope in words; an OWN_UNIT answer that carries its unit names it (the unit's name, else its code). */
const scopeText = (s: string | null | undefined, unit?: ScopeUnit | null) => {
  if (s === "OWN_UNIT") {
    const named = unit?.scopeUnit ? (unit.scopeUnitName || unit.scopeUnit) : null;
    return named ? `your unit (${named})` : "your unit";
  }
  return s === "OWN_BOOK" ? "your own book" : s === "BANKWIDE" ? "bank-wide" : s ? s : "Not stated";
};

/**
 * A widget's money measures, from the dataset's DECLARED fields (never a key name): each non-COUNT measure column
 * (its `as`) whose field declares a currencyField maps to that field, and `head` is the currency an EQ filter on it
 * binds the widget to. With no dataset metadata nothing is stated.
 */
type Money = { byAs: Record<string, string>; head?: string };
function moneyOf(w: DashboardWidget, ds: DatasetMeta | undefined): Money {
  const byAs: Record<string, string> = {};
  for (const m of w.measures ?? []) {
    if (m.agg === "COUNT") continue;
    const cf = ds?.fields.find((x) => x.name === m.field)?.currencyField;
    if (cf) byAs[m.as] = cf;
  }
  const fields = new Set(Object.values(byAs));
  const head = (w.filters ?? []).find((f) => f.op === "EQ" && typeof f.value === "string" && /^[A-Z]{3}$/.test(f.value)
    && fields.has(f.field))?.value as string | undefined;
  return { byAs, head };
}

/** One cell of a result: a measure is printed in its currency when the engine states one; null is Not stated. */
function cellText(v: any, role: string, ccy: string | undefined, row: any[], cols: ReportResult["columns"], ccyCol?: string): string {
  if (v == null) return role === "MEASURE" ? "Not stated" : "";
  if (typeof v !== "number") return String(v);
  if (role !== "MEASURE" || !ccy || ccy === "MIXED" || ccy === "NOT_STATED") return NUM.format(v);
  if (ccy === "PER_ROW") {
    // The row's currency is the DIMENSION column the measure's field declares as its currency, never a guessed one.
    const ci = ccyCol ? cols.findIndex((c) => c.role === "DIMENSION" && c.key === ccyCol) : -1;
    const rc = ci >= 0 ? row[ci] : null;
    return typeof rc === "string" && /^[A-Z]{3}$/.test(rc) ? ccyAmount(v, rc) : NUM.format(v);
  }
  return ccyAmount(v, ccy);
}

/** What the engine says about a result, in words: the scope, each money measure's currency and its warnings. */
function resultNotes(r: ReportResult): string[] {
  const out: string[] = [`Scope: ${scopeText(r.scope)}.`];
  for (const [k, v] of Object.entries(r.currencies ?? {})) {
    const label = r.columns.find((c) => c.key === k)?.label ?? k;
    out.push(v === "PER_ROW" ? `${label}: each row in its own currency (the currency is a dimension).`
      : v === "MIXED" ? `${label}: Not stated where the rows are in more than one currency.`
      : v === "NOT_STATED" ? `${label}: the currency is not stated.` : `${label}: ${v}.`);
  }
  for (const w of r.warnings ?? []) out.push(w);
  return out;
}

type Row = Record<string, any> & { __key: string };

function ResultTable({ id, r, title, money }: { id: string; r: ReportResult; title: string; money: Money }) {
  const cols: Col<Row>[] = r.columns.map((c, j) => ({
    key: c.key,
    header: c.label,
    align: c.role === "MEASURE" ? "right" as const : undefined,
    render: (row: Row) => {
      const t = cellText(row.__raw[j], c.role, r.currencies?.[c.key], row.__raw, r.columns, money.byAs[c.key]);
      return t === "Not stated" ? <span className="muted">Not stated</span> : t;
    },
    value: (row: Row) => (c.role === "MEASURE" && row.__raw[j] == null ? "Not stated" : (row.__raw[j] ?? "")) as string | number,
  }));
  const rows: Row[] = r.rows.map((raw, i) => ({ __key: String(i), __raw: raw }));
  return <DataTable id={`dash-${id}`} columns={cols} rows={rows} rowKey={(x) => x.__key} exportTitle={title}
    exportNotes={resultNotes(r)} empty="No row in your scope." />;
}

function KpiView({ r, title, money }: { r: ReportResult; title: string; money: Money }) {
  const measures = r.columns.filter((c) => c.role === "MEASURE");
  const row = r.rows[0];
  return (
    <StatGrid>
      {measures.map((c) => {
        const j = r.columns.indexOf(c);
        const v = row ? row[j] : null;
        const reason = (r.warnings ?? [])[0] ?? "no row in your scope states an amount";
        return <Stat key={c.key} label={measures.length > 1 ? c.label : title}
          value={v == null ? "Not stated" : cellText(v, "MEASURE", r.currencies?.[c.key], row ?? [], r.columns, money.byAs[c.key])}
          title={v == null ? reason : undefined} />;
      })}
    </StatGrid>
  );
}

function BarView({ id, r, title, money }: { id: string; r: ReportResult; title: string; money: Money }) {
  const mi = r.columns.findIndex((c) => c.role === "MEASURE");
  const di = r.columns.findIndex((c) => c.role === "DIMENSION");
  const values = r.rows.map((row) => row[mi]);
  if (values.some((v) => typeof v === "number" && v < 0)) {
    return (<>
      <Notice kind="warn">A bar cannot draw a negative value; shown as a table.</Notice>
      <ResultTable id={id} r={r} title={title} money={money} />
    </>);
  }
  const stated = values.filter((v): v is number => typeof v === "number");
  const max = stated.length ? Math.max(...stated) : 0;
  const ccy = r.currencies?.[r.columns[mi]?.key];
  return (
    <div className="stack" data-bar-widget={id}>
      {r.rows.length === 0 && <span className="muted">No row in your scope.</span>}
      {r.rows.map((row, i) => {
        const v = row[mi];
        const label = row[di] == null ? "Not stated" : String(row[di]);
        return (
          <div key={i} data-bar-row={label}>
            <div className="row between"><span>{label}</span>
              <span data-bar-value>{v == null ? <span className="muted">Not stated</span> : cellText(v, "MEASURE", ccy, row, r.columns, money.byAs[r.columns[mi]?.key])}</span>
            </div>
            {typeof v === "number" && <Progress value={v} max={max} label={undefined} />}
          </div>
        );
      })}
    </div>
  );
}

function WidgetCard({ w, ds, run }: { w: DashboardWidget; ds: DatasetMeta | undefined; run: () => Promise<WidgetRun> }) {
  const q = useAsync(run, [w.id]);
  return <WidgetBody w={w} ds={ds} res={q.data} loading={q.loading} error={q.error} />;
}

function WidgetBody({ w, ds, res, loading, error }: { w: DashboardWidget; ds: DatasetMeta | undefined; res: WidgetRun | null | undefined; loading?: boolean; error?: string | null }) {
  const r = res?.result;
  const money = moneyOf(w, ds);
  const boundCcy = money.head;
  return (
    <div data-widget={w.id} data-widget-kind={w.kind} data-widget-row={w.position?.row} data-widget-col={w.position?.col}>
      <Card title={w.title} sub={boundCcy ? `${w.dataset} · ${boundCcy}` : w.dataset} right={<DeterministicBadge label="DETERMINISTIC" />}>
        {loading && !res && <span className="muted">Reading…</span>}
        {error && <RefusalNotice message={error} />}
        {res && <p className="small muted" data-read-as>Read as {res.readAs} · scope {scopeText(res.scope, res)}</p>}
        {res && res.state === "NOT_STATED" && <Notice kind="warn" title="Not stated">{res.reason}</Notice>}
        {res && res.state === "STATED" && r && (
          w.kind === "KPI" ? <KpiView r={r} title={w.title} money={money} />
            : w.kind === "BAR" ? <BarView id={w.id} r={r} title={w.title} money={money} />
            : <ResultTable id={w.id} r={r} title={w.title} money={money} />
        )}
        {r && (r.warnings ?? []).length > 0 && w.kind !== "TABLE" && (
          <ul className="small muted">{(r.warnings ?? []).map((x, i) => <li key={i}>{x}</li>)}</ul>
        )}
        {r?.sources && r.sources.length > 0 && <p className="small muted">Sources: {r.sources.join(" · ")}</p>}
      </Card>
    </div>
  );
}

/** Widgets grouped by stored row (ascending), each row one .grid in column order; five or more wrap in fours. */
function DashboardGrid({ widgets, datasets, runner }: { widgets: DashboardWidget[]; datasets: DatasetMeta[]; runner: (w: DashboardWidget) => () => Promise<WidgetRun> }) {
  const rows = useMemo(() => {
    const by = new Map<number, DashboardWidget[]>();
    for (const w of widgets) {
      const k = w.position?.row ?? 0;
      by.set(k, [...(by.get(k) ?? []), w]);
    }
    const out: DashboardWidget[][] = [];
    for (const k of [...by.keys()].sort((a, b) => a - b)) {
      const ws = (by.get(k) ?? []).slice().sort((a, b) => (a.position?.col ?? 0) - (b.position?.col ?? 0));
      for (let i = 0; i < ws.length; i += 4) out.push(ws.slice(i, i + 4));
    }
    return out;
  }, [widgets]);
  return (
    <div className="stack">
      {rows.map((ws, i) => (
        <div key={i} className={`grid${ws.length > 1 ? ` cols-${ws.length}` : ""}`} data-dashboard-row={i}>
          {ws.map((w) => <WidgetCard key={w.id} w={w} ds={datasets.find((d) => d.key === w.dataset)} run={runner(w)} />)}
        </div>
      ))}
    </div>
  );
}

// ------------------------------------------------------------------ the Design tab

type FilterRow = { field: string; op: string; value: string };
type Draft = {
  id: string; kind: "KPI" | "TABLE" | "BAR"; title: string; dataset: string; dimensions: string[];
  measures: { field: string; agg: string; as: string }[]; filters: FilterRow[]; currency: string; perRow: boolean;
  sortBy: string; sortDir: string; limit: string; row: string; col: string; width: string; height: string;
};
const blankDraft = (n: number): Draft => ({
  id: `widget-${n}`, kind: "KPI", title: `Widget ${n}`, dataset: "", dimensions: [], measures: [{ field: "*", agg: "COUNT", as: "n" }],
  filters: [], currency: "", perRow: false, sortBy: "", sortDir: "DESC", limit: "", row: String(n - 1), col: "0", width: "4", height: "1",
});

/** A typed number, or undefined when the text is blank or not a number (never a 0 or a null standing in). */
const numberOf = (raw: string): number | undefined => {
  const t = raw.trim();
  if (!t) return undefined;
  const n = Number(t);
  return Number.isFinite(n) ? n : undefined;
};
const intOf = (raw: string): number | undefined => {
  const n = numberOf(raw);
  return n !== undefined && Number.isInteger(n) ? n : undefined;
};

function parseValue(op: string, raw: string, numeric: boolean): any {
  const parts = raw.split(",").map((s) => s.trim()).filter(Boolean);
  if (op === "IN" || op === "NOT_IN") return parts.map((s) => (numeric ? numberOf(s) : s));
  if (op === "BETWEEN") return parts.map((s) => numberOf(s));
  return numeric ? numberOf(raw) : raw;
}

/** What the editor cannot send as typed: each problem in words, so nothing is guessed on the user's behalf. */
function draftProblems(d: Draft, ds: DatasetMeta | undefined): string[] {
  const out: string[] = [];
  const name = d.title.trim() || d.id;
  d.filters.forEach((f, i) => {
    if (!f.field || !f.op) { out.push(`${name}: filter ${i + 1} needs a field and an operator`); return; }
    const meta = ds?.fields.find((x) => x.name === f.field);
    const numeric = !!meta && NUMERIC(meta.type);
    const parts = f.value.split(",").map((x) => x.trim()).filter(Boolean);
    if (!parts.length) out.push(`${name}: filter ${i + 1} has no value`);
    else if (f.op === "BETWEEN" && parts.length !== 2) out.push(`${name}: filter ${i + 1} (BETWEEN) needs two values, low and high`);
    else if (numeric && parts.some((x) => numberOf(x) === undefined)) out.push(`${name}: filter ${i + 1} on ${f.field} needs a number`);
  });
  for (const [label, v] of [["grid row", d.row], ["grid column", d.col], ["width", d.width], ["height", d.height]] as const) {
    if (intOf(v) === undefined) out.push(`${name}: the ${label} needs a whole number`);
  }
  if (d.kind !== "KPI" && d.limit.trim() && intOf(d.limit) === undefined) out.push(`${name}: the row limit needs a whole number`);
  return out;
}

/** The money measure's currency field, when a measure other than COUNT reads a field that states one. */
function moneyCurrencyField(d: Draft, ds: DatasetMeta | undefined): string | undefined {
  for (const m of d.measures) {
    if (m.agg === "COUNT") continue;
    const f = ds?.fields.find((x) => x.name === m.field);
    if (f?.currencyField) return f.currencyField;
  }
  return undefined;
}

function toWidget(d: Draft, ds: DatasetMeta | undefined): DashboardWidget {
  const filters = d.filters.filter((f) => f.field && f.op).map((f) => {
    const meta = ds?.fields.find((x) => x.name === f.field);
    return { field: f.field, op: f.op, value: parseValue(f.op, f.value, !!meta && NUMERIC(meta.type)) };
  });
  const cf = moneyCurrencyField(d, ds);
  let dimensions = d.kind === "KPI" ? [] : d.dimensions.slice();
  if (cf && d.kind === "TABLE" && d.perRow) {
    if (!dimensions.includes(cf)) dimensions = [...dimensions, cf];
  } else if (cf && d.currency.trim()) {
    dimensions = dimensions.filter((x) => x !== cf);
    filters.push({ field: cf, op: "EQ", value: d.currency.trim().toUpperCase() });
  }
  const w: DashboardWidget = {
    id: d.id.trim(), kind: d.kind, title: d.title.trim(), dataset: d.dataset, measures: d.measures,
    filters, position: { row: intOf(d.row) as number, col: intOf(d.col) as number, width: intOf(d.width) as number, height: intOf(d.height) as number },
  };
  if (d.kind !== "KPI") w.dimensions = dimensions;
  if (d.kind !== "KPI" && d.sortBy) w.sort = [{ by: d.sortBy, dir: d.sortDir }];
  if (d.kind !== "KPI" && d.limit.trim()) w.limit = intOf(d.limit);
  return w;
}

function fromWidget(w: DashboardWidget, ds: DatasetMeta | undefined): Draft {
  const cf = (w.measures ?? []).map((m) => (m.agg === "COUNT" ? undefined : ds?.fields.find((x) => x.name === m.field)?.currencyField))
    .find(Boolean);
  const bind = (w.filters ?? []).find((f) => f.field === cf && f.op === "EQ");
  return {
    id: w.id, kind: w.kind, title: w.title, dataset: w.dataset,
    dimensions: (w.dimensions ?? []).slice(),
    measures: w.measures ?? [], currency: bind ? String(bind.value) : "",
    perRow: !!cf && !bind && (w.dimensions ?? []).includes(cf),
    filters: (w.filters ?? []).filter((f) => f !== bind).map((f) => ({ field: f.field, op: f.op,
      value: Array.isArray(f.value) ? f.value.join(", ") : String(f.value) })),
    sortBy: w.sort?.[0]?.by ?? "", sortDir: w.sort?.[0]?.dir ?? "DESC", limit: w.limit != null ? String(w.limit) : "",
    row: String(w.position?.row ?? 0), col: String(w.position?.col ?? 0),
    width: String(w.position?.width ?? 4), height: String(w.position?.height ?? 1),
  };
}

function WidgetEditor({ d, set, datasets }: { d: Draft; set: (d: Draft) => void; datasets: DatasetMeta[] }) {
  const ds = datasets.find((x) => x.key === d.dataset);
  const fields = ds?.fields ?? [];
  const cf = moneyCurrencyField(d, ds);
  const dimOpts = fields.filter((f) => f.dimension && !d.dimensions.includes(f.name)).map((f) => f.name);
  const measureOpts = ["*", ...fields.filter((f) => f.measure).map((f) => f.name)];
  const opsFor = (name: string) => {
    const f = fields.find((x) => x.name === name);
    return f && NUMERIC(f.type) ? (ds?.numberOps ?? []) : (ds?.stringOps ?? []);
  };
  const up = (patch: Partial<Draft>) => set({ ...d, ...patch });
  return (
    <div className="stack">
      <div className="grid cols-4">
        <Field label="Widget id" required><input value={d.id} onChange={(e) => up({ id: e.target.value })} aria-label="Widget id" /></Field>
        <Field label="Widget title" required><input value={d.title} onChange={(e) => up({ title: e.target.value })} aria-label="Widget title" /></Field>
        <Field label="Kind"><Select value={d.kind} onChange={(v) => up({ kind: v as Draft["kind"] })} options={["KPI", "TABLE", "BAR"]} ariaLabel="Widget kind" /></Field>
        <Field label="Dataset" required>
          <Select value={d.dataset} onChange={(v) => up({ dataset: v, dimensions: [], filters: [], measures: [{ field: "*", agg: "COUNT", as: "n" }], sortBy: "" })}
            options={datasets.map((x) => ({ code: x.key, label: x.label || x.key }))} placeholder="Choose a dataset" ariaLabel="Dataset" />
        </Field>
      </div>
      {ds && ds.scoped === false && <Notice kind="info">{ds.key} is read bank-wide only: a reader without bank-wide report access sees this widget as Not stated.</Notice>}
      {d.kind !== "KPI" && (
        <Field label="Dimensions" hint={d.kind === "BAR" ? "A bar has exactly one dimension" : "Up to four"}>
          <div className="row wrap">
            {d.dimensions.map((x, i) => (
              <Button key={x} size="sm" onClick={() => up({ dimensions: d.dimensions.filter((_, j) => j !== i) })} ariaLabel={`Remove dimension ${x}`}>{x} ×</Button>
            ))}
            {dimOpts.length > 0 && <Select value="" onChange={(v) => v && up({ dimensions: [...d.dimensions, v] })} options={dimOpts} placeholder="Add a dimension" autoSingle={false} ariaLabel="Add a dimension" />}
          </div>
        </Field>
      )}
      {d.measures.map((m, i) => (
        <div key={i} className="grid cols-4">
          <Field label={`Measure ${i + 1} field`}><Select value={m.field} onChange={(v) => up({ measures: d.measures.map((x, j) => (j === i ? { ...x, field: v } : x)) })} options={measureOpts} ariaLabel={`Measure ${i + 1} field`} /></Field>
          <Field label={`Measure ${i + 1} aggregation`}><Select value={m.agg} onChange={(v) => up({ measures: d.measures.map((x, j) => (j === i ? { ...x, agg: v } : x)) })} options={ds?.aggregations ?? ["COUNT"]} ariaLabel={`Measure ${i + 1} aggregation`} /></Field>
          <Field label={`Measure ${i + 1} column name`}><input value={m.as} onChange={(e) => up({ measures: d.measures.map((x, j) => (j === i ? { ...x, as: e.target.value } : x)) })} aria-label={`Measure ${i + 1} column name`} /></Field>
          <div className="row">
            {d.kind === "TABLE" && d.measures.length < 6 && i === d.measures.length - 1 && <Button size="sm" kind="ghost" onClick={() => up({ measures: [...d.measures, { field: "*", agg: "COUNT", as: `m${d.measures.length + 1}` }] })}>Add measure</Button>}
            {d.measures.length > 1 && <Button size="sm" kind="ghost" onClick={() => up({ measures: d.measures.filter((_, j) => j !== i) })}>Remove</Button>}
          </div>
        </div>
      ))}
      {cf && (
        <div className="grid cols-2">
          <Field label="Currency" required={!(d.kind === "TABLE" && d.perRow)} hint={`A money measure is shown in one currency: the rows are filtered on ${cf}.`}>
            <input value={d.currency} disabled={d.kind === "TABLE" && d.perRow} onChange={(e) => up({ currency: e.target.value })} aria-label="Currency" placeholder="e.g. INR" />
          </Field>
          {d.kind === "TABLE" && (
            <Field label="Per currency">
              <label className="row"><input type="checkbox" checked={d.perRow} onChange={(e) => up({ perRow: e.target.checked, currency: "", dimensions: e.target.checked ? d.dimensions : d.dimensions.filter((x) => x !== cf) })} aria-label="One row per currency" /> One row per currency instead</label>
            </Field>
          )}
        </div>
      )}
      {d.filters.map((f, i) => (
        <div key={i} className="grid cols-4">
          <Field label={`Filter ${i + 1} field`}><Select value={f.field} onChange={(v) => up({ filters: d.filters.map((x, j) => (j === i ? { ...x, field: v, op: "" } : x)) })} options={fields.filter((x) => x.dimension || x.measure).map((x) => x.name)} ariaLabel={`Filter ${i + 1} field`} /></Field>
          <Field label={`Filter ${i + 1} operator`}><Select value={f.op} onChange={(v) => up({ filters: d.filters.map((x, j) => (j === i ? { ...x, op: v } : x)) })} options={opsFor(f.field)} ariaLabel={`Filter ${i + 1} operator`} /></Field>
          <Field label={`Filter ${i + 1} value`} hint="Comma-separated for IN / NOT IN / BETWEEN"><input value={f.value} onChange={(e) => up({ filters: d.filters.map((x, j) => (j === i ? { ...x, value: e.target.value } : x)) })} aria-label={`Filter ${i + 1} value`} /></Field>
          <div className="row"><Button size="sm" kind="ghost" onClick={() => up({ filters: d.filters.filter((_, j) => j !== i) })}>Remove filter</Button></div>
        </div>
      ))}
      <div className="row"><Button size="sm" kind="ghost" disabled={!ds} onClick={() => up({ filters: [...d.filters, { field: "", op: "", value: "" }] })}>Add filter</Button></div>
      {d.kind !== "KPI" && (
        <div className="grid cols-3">
          <Field label="Sort by"><Select value={d.sortBy} onChange={(v) => up({ sortBy: v })} options={[...d.dimensions, ...d.measures.map((m) => m.as)].filter(Boolean)} placeholder="Engine order" autoSingle={false} ariaLabel="Sort by" /></Field>
          <Field label="Sort direction"><Select value={d.sortDir} onChange={(v) => up({ sortDir: v })} options={["DESC", "ASC"]} ariaLabel="Sort direction" /></Field>
          <Field label="Row limit" hint={d.kind === "BAR" ? "1 to 30 (default 30)" : "1 to 200 (default 50)"}><input value={d.limit} onChange={(e) => up({ limit: e.target.value })} aria-label="Row limit" inputMode="numeric" /></Field>
        </div>
      )}
      <div className="grid cols-4">
        <Field label="Grid row"><input value={d.row} onChange={(e) => up({ row: e.target.value })} aria-label="Grid row" inputMode="numeric" /></Field>
        <Field label="Grid column" hint="0 to 11"><input value={d.col} onChange={(e) => up({ col: e.target.value })} aria-label="Grid column" inputMode="numeric" /></Field>
        <Field label="Width" hint="Columns; stored, not drawn yet"><input value={d.width} onChange={(e) => up({ width: e.target.value })} aria-label="Width" inputMode="numeric" /></Field>
        <Field label="Height" hint="Rows; stored, not drawn yet"><input value={d.height} onChange={(e) => up({ height: e.target.value })} aria-label="Height" inputMode="numeric" /></Field>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ the page

export default function DashboardDesigner() {
  const { actor } = useApp();
  const [tab, setTab] = useState("dashboards");
  const list = useAsync(() => dashboards.list(actor), [actor]);
  const datasetsQ = useAsync(() => reports.datasets() as Promise<DatasetMeta[]>, []);
  const datasets = datasetsQ.data ?? [];
  const [pick, setPick] = useState<string | null>(null);

  const items = useMemo(() => {
    const out: { id: string; label: string; sublabel?: string }[] = [];
    for (const s of list.data?.shared.items ?? []) out.push({ id: `shared:${s.key}`, label: `${s.title} · shared · v${s.version}`, sublabel: s.state === "HELD" ? "held" : undefined });
    for (const p of list.data?.personal ?? []) out.push({ id: `personal:${p.key}`, label: `${p.title} · mine · v${p.version}` });
    return out;
  }, [list.data]);

  const [source, key] = pick ? [pick.slice(0, pick.indexOf(":")), pick.slice(pick.indexOf(":") + 1)] : ["", ""];
  const view = useAsync<DashboardView | null>(
    () => (!pick ? Promise.resolve(null) : source === "shared" ? dashboards.shared(key, actor) : dashboards.personalOne(key, actor)),
    [pick, actor]);

  // ---- design state
  const [dashKey, setDashKey] = useState("");
  const [dashTitle, setDashTitle] = useState("");
  const [dashDesc, setDashDesc] = useState("");
  const [drafts, setDrafts] = useState<Draft[]>([blankDraft(1)]);
  const [sel, setSel] = useState(0);
  // The version of YOUR dashboard being edited, and the key it belongs to: a different key is a new dashboard, so the
  // version is never sent against it (a save there is a create, refused PERSONAL_DASHBOARD_EXISTS if you hold it).
  const [loaded, setLoaded] = useState<{ key: string; version: number; sha?: string } | null>(null);
  const base = loaded && loaded.key === dashKey.trim() ? { version: loaded.version, sha: loaded.sha } : undefined;
  const baseVersion = base?.version;
  const [preview, setPreview] = useState<WidgetRun | null>(null);
  const [linted, setLinted] = useState<{ key: string; def: DashboardDefinition } | null>(null);
  const [submitted, setSubmitted] = useState<{ id?: number; key: string } | null>(null);
  const save = useAction();
  const del = useAction();
  const lint = useAction();
  const prev = useAction();
  const submit = useAction();
  const confirm = useConfirm();

  const dsOf = (d: Draft) => datasets.find((x) => x.key === d.dataset);
  const definition: DashboardDefinition = useMemo(
    () => ({ title: dashTitle.trim(), ...(dashDesc.trim() ? { description: dashDesc.trim() } : {}),
      widgets: drafts.map((d) => toWidget(d, dsOf(d))) }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [dashTitle, dashDesc, drafts, datasets]);
  const problems = useMemo(() => drafts.flatMap((d) => draftProblems(d, dsOf(d))),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [drafts, datasets]);
  const curProblems = (d: Draft | undefined) => (d ? draftProblems(d, dsOf(d)) : []);
  // The lint answer holds only for the exact definition and key it was given; any edit asks for it again.
  const lintHolds = !!linted && linted.def === definition && linted.key === dashKey.trim();

  function loadIntoDesign(v: DashboardView, asPersonal: boolean) {
    setDashKey(v.key);
    setDashTitle(v.title);
    setDashDesc(v.description ?? "");
    setDrafts(v.widgets.map((w) => fromWidget(w, datasets.find((x) => x.key === w.dataset))));
    setSel(0);
    setLoaded(asPersonal ? { key: v.key, version: v.version, sha: v.definitionSha256 } : null);
    setPreview(null);
    setTab("design");
  }

  const cur = drafts[Math.min(sel, drafts.length - 1)];
  const keyMissing = !dashKey.trim();
  // useAsync keeps its last answer through a failed or changed read: draw a dashboard only when it is the one picked
  // and its latest read succeeded, so a held dashboard never shows the previous one's widgets under its refusal.
  const shown = view.data && !view.error && !view.loading
    && pick === `${view.data.source === "SHARED" ? "shared" : "personal"}:${view.data.key}` ? view.data : null;
  const runner = (w: DashboardWidget) => () => {
    const v = shown;
    if (!v) return Promise.reject(new Error("No dashboard"));
    return v.source === "SHARED" ? dashboards.sharedWidget(v.key, w.id, v.version, actor) : dashboards.personalWidget(v.key, w.id, v.version, v.definitionSha256, actor);
  };

  const dashboardsTab = (
    <div className="stack">
      {list.error && <RefusalNotice message={list.error} />}
      {list.data?.shared.state === "NOT_STATED" && <Notice kind="warn" title="Shared dashboards not stated">{list.data.shared.reason}</Notice>}
      {list.data && <p className="small muted" data-list-read-as>Read as {list.data.readAs} · scope {scopeText(list.data.scope, list.data)}</p>}
      <EntityPicker label="Dashboard" items={items} value={pick} onChange={setPick}
        placeholder={items.length ? "Choose a dashboard" : "No dashboard yet"} loading={list.loading && !list.data} />
      {view.error && <RefusalNotice message={view.error} />}
      {shown && shown.state === "HELD" && <RefusalNotice message={shown.reason ?? "This dashboard is held; nothing on it is read."} />}
      {shown && shown.state !== "HELD" && (
        <>
          {shown.description && <p className="muted">{shown.description}</p>}
          <div className="row">
            {shown.source === "PERSONAL"
              ? <Button size="sm" kind="ghost" onClick={() => loadIntoDesign(shown, true)}>Edit in Design</Button>
              : <Button size="sm" kind="ghost" onClick={() => loadIntoDesign({ ...shown, key: `${shown.key}-copy` }, false)}>Make a personal copy</Button>}
          </div>
          {/* The currencies come from the datasets' declared fields: draw once that read answered (or failed, when no
              currency is stated), never with a guessed one in between. */}
          {datasetsQ.data || datasetsQ.error
            ? <DashboardGrid key={`${shown.source}:${shown.key}:${shown.version}`} widgets={shown.widgets} datasets={datasets} runner={runner} />
            : <span className="muted">Reading the datasets…</span>}
        </>
      )}
    </div>
  );

  const designTab = (
    <div className="stack">
      <Card title="Dashboard">
        <div className="grid cols-2">
          <Field label="Dashboard key" required hint="Lower case letters, digits and hyphens"><input value={dashKey} onChange={(e) => setDashKey(e.target.value)} aria-label="Dashboard key" /></Field>
          <Field label="Dashboard title" required><input value={dashTitle} onChange={(e) => setDashTitle(e.target.value)} aria-label="Dashboard title" /></Field>
        </div>
        <Field label="Description" hint="Optional, up to 500 characters"><input value={dashDesc} onChange={(e) => setDashDesc(e.target.value)} aria-label="Dashboard description" /></Field>
        {baseVersion !== undefined && <p className="small muted">Editing your dashboard at version {baseVersion}.</p>}
      </Card>
      <Card title="Widgets" sub={`${drafts.length} of 12`}>
        <div className="row wrap">
          {drafts.map((d, i) => (
            <Button key={i} size="sm" kind={i === sel ? "" : "ghost"} ariaPressed={i === sel} onClick={() => { setSel(i); setPreview(null); }}>{d.title || d.id}</Button>
          ))}
          {drafts.length < 12 && <Button size="sm" kind="ghost" onClick={() => { setDrafts([...drafts, blankDraft(drafts.length + 1)]); setSel(drafts.length); setPreview(null); }}>Add widget</Button>}
          {drafts.length > 1 && <Button size="sm" kind="ghost" onClick={() => { setDrafts(drafts.filter((_, j) => j !== sel)); setSel(0); setPreview(null); }}>Remove this widget</Button>}
        </div>
        {cur && <WidgetEditor d={cur} set={(d) => setDrafts(drafts.map((x, j) => (j === sel ? d : x)))} datasets={datasets} />}
        <div className="row">
          <Button busy={prev.busy} disabled={!cur?.dataset || curProblems(cur).length > 0} onClick={() => void prev.run(() => dashboards.preview(toWidget(cur, dsOf(cur)), actor), { onDone: setPreview })}>Preview</Button>
        </div>
        {curProblems(cur).length > 0 && <Notice kind="warn" title="Not ready to preview"><ul>{curProblems(cur).map((x, i) => <li key={i}>{x}</li>)}</ul></Notice>}
        {prev.refusal && <RefusalNotice message={prev.refusal} kind={prev.refusalKind ?? undefined} />}
        {preview && cur && <WidgetBody w={toWidget(cur, dsOf(cur))} ds={dsOf(cur)} res={preview} />}
      </Card>
      <Card title="Save">
        <div className="row wrap">
          <Button busy={save.busy} disabled={keyMissing || problems.length > 0}
            onClick={() => void save.run(() => dashboards.savePersonal(dashKey.trim(), definition, base, actor), {
              success: (r) => `Saved ${r.key} to your dashboards (v${r.version})`,
              onDone: (r) => {
                setLoaded({ key: r.key, version: r.version, sha: r.definitionSha256 });
                list.reload();
                // The Dashboards tab shows what was saved: the saved dashboard is picked and re-read at its new version.
                if (pick === `personal:${r.key}`) view.reload(); else setPick(`personal:${r.key}`);
              },
            })}>Save to my dashboards</Button>
          {baseVersion !== undefined && (
            <Button kind="danger" busy={del.busy} onClick={async () => {
              const ok = await confirm({ title: `Delete ${dashKey}?`, tone: "danger", confirmLabel: "Delete",
                body: "This deletes your personal dashboard. Shared dashboards are not affected." });
              if (!ok || !base) return;
              void del.run(() => dashboards.deletePersonal(dashKey.trim(), base.version, base.sha, actor), {
                success: `Deleted ${dashKey}`, onDone: () => { setLoaded(null); setPick(null); list.reload(); },
              });
            }}>Delete</Button>
          )}
          <Button busy={lint.busy} disabled={keyMissing || problems.length > 0}
            onClick={() => void lint.run(() => dashboards.validate(dashKey.trim(), definition, actor), {
              success: (r) => `The definition is valid (${r.widgets} widgets)`, onDone: () => setLinted({ key: dashKey.trim(), def: definition }),
            })}>Check for sharing</Button>
          <GateButton allowed={!keyMissing && lintHolds}
            reason={keyMissing ? "A dashboard key is required" : "Run Check for sharing on this definition first"}
            consequence="This submits the dashboard for approval; nothing is shared until it is approved"
            nextOwner="A different person approves it on Master Data" busy={submit.busy}
            onClick={() => void submit.run(() => masters.submit("DASHBOARD_DEFINITION", { recordKey: dashKey.trim(), payload: definition }, actor), {
              success: (m: any) => `Submitted DASHBOARD_DEFINITION/${dashKey.trim()} for approval (id ${m?.id ?? "—"})`,
              onDone: (m: any) => setSubmitted({ id: m?.id, key: dashKey.trim() }),
            })}>Propose as shared</GateButton>
          <NavLink to="masters" opts={{ focus: "type:DASHBOARD_DEFINITION" }}>Shared dashboards on Master Data</NavLink>
        </div>
        {problems.length > 0 && <Notice kind="warn" title="Not ready to save"><ul>{problems.map((x, i) => <li key={i}>{x}</li>)}</ul></Notice>}
        {save.refusal && <RefusalNotice message={save.refusal} kind={save.refusalKind ?? undefined} />}
        {del.refusal && <RefusalNotice message={del.refusal} kind={del.refusalKind ?? undefined} />}
        {lint.refusal && <RefusalNotice message={lint.refusal} kind={lint.refusalKind ?? undefined} />}
        {submit.refusal && <RefusalNotice message={submit.refusal} kind={submit.refusalKind ?? undefined} />}
        {submitted && <Notice kind="ok">Submitted {submitted.key} for approval. A different person approves it on Master Data.</Notice>}
      </Card>
    </div>
  );

  return (
    <div className="grid">
      <PageHeader lanes={["human", "det"]} />
      <Tabs tabs={[{ key: "dashboards", label: "Dashboards" }, { key: "design", label: "Design" }]} active={tab} onChange={setTab} />
      {tab === "dashboards" ? dashboardsTab : designTab}
    </div>
  );
}

