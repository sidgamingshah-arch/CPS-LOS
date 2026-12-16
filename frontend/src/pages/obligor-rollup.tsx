/**
 * The obligor rollup (portfolio-service Customer-360, quoted verbatim by risk-service's Company
 * Rating) rendered for a human (contract §8A): one labelled section per group, each path segment
 * humanised, money in the obligor's currency, ratios with their units, grades as grade badges,
 * stages and statuses as chips, the recent EWS signals as a small table. Nothing is dropped: a group
 * or key this file does not know is shown under its humanised key through ValueView — never a
 * dotted raw camelCase key, never String(number), never JSON.
 *
 * FIGURE POLICY: a unit is shown only when the source declares it. The financials are origination's
 * credit-inputs.latestFinancials, quoted verbatim: a canonical chart-of-accounts line is money, any other
 * (FINANCIAL_TEMPLATE) line carries no unit and shows its plain number (statement-lines.ts) — a capacity
 * utilisation of 82 is never "₹82". Ratios go through the shared ratio table (ratio-format.tsx). Among the
 * rollup's own fields, RAROC / PD / LGD are fractions (shown as %), utilisationPct is ALREADY a percent
 * (the platform computes it × 100), and latestVariance is a difference of two RAROC fractions, so it reads
 * in percentage points ("-13.90 pp"), never as a relative "%".
 */
import type { ReactNode } from "react";
import { fmt } from "../api";
import {
  DataTable, GradeBadge, KeyValue, StatusChip, SubjectLink, ValueView, formatScalar, humanize, humanizeKey, type Col,
} from "../ui";
import { RatioTable } from "./ratio-format";
import { isCanonicalLine, lineFigure } from "./statement-lines";
import { Readout, type ReadoutItem } from "./readout";

const GROUP_LABEL: Record<string, string> = {
  borrowerProfile: "Borrower profile", limitsAndUtilisation: "Limits & utilisation",
  triggersAndBreaches: "Triggers & breaches", financials: "Financials (latest spread)", ratios: "Ratios",
  covenants: "Covenants", raroc: "RAROC · projected vs actual", provisioning: "Provisioning",
  externalOutlook: "External outlook",
};
const KEY_LABEL: Record<string, string> = {
  reference: "Deal", counterpartyRef: "Counterparty", counterpartyName: "Name", internalRating: "Internal rating",
  capitalRequired: "Capital required", rwa: "RWA", ead: "EAD", daysPastDue: "Days past due", status: "Status",
  openSignals: "Open signals", bySeverity: "By severity", recent: "Recent signals", tests: "Tests recorded",
  count: "Covenants", materialMiss: "Material miss", tracked: "Tracked", latestActual: "Latest actual RAROC",
  latestVariance: "Latest variance (actual − projected)", projected: "Projected RAROC (at origination)",
  reportedProvision: "Reported provision", policy: "Provisioning policy", stage: "Stage",
  industryBenchmark: "Industry benchmark",
};
const label = (k: string) => KEY_LABEL[k] ?? humanizeKey(k);

const MONEY = new Set(["capitalRequired", "rwa", "ead", "reportedProvision", "sanctioned", "utilised", "available",
  "outstanding", "exposure", "totalEad", "ecl", "provision"]);
/** Fractions, shown as a percentage. */
const PCT = new Set(["latestActual", "projected", "pd", "lgd"]);
/** Already a percent (×100 upstream): shown with "%", never multiplied again. */
const PCT_POINTS = new Set(["utilisationPct"]);
/** A difference of two fractions: percentage points. */
const PP = new Set(["latestVariance"]);
const GRADES = new Set(["internalRating", "grade", "finalGrade"]);
const CHIPS = new Set(["status", "stage", "severity"]);

/** Financial-statement line labels the canonical chart uses (FiguresPackageService.LABELS + the cash-flow lines).
 *  A line not named here (a FINANCIAL_TEMPLATE line) reads under its humanised key: the rollup carries no template label. */
const FIN_LABEL: Record<string, string> = {
  COGS: "COGS", TAX: "Tax", PAT: "PAT", PBT: "PBT", EBIT: "EBIT", EBITDA: "EBITDA", CFO: "Cash flow from operations",
  CFO_INDIRECT: "CFO (indirect method)", CFI: "Cash flow from investing", CFF: "Cash flow from financing",
  CAPEX: "Capex", WC_CHANGE: "Working-capital change", CF_UNEXPLAINED: "Cash flow unexplained",
  CURRENT_PORTION_LTD: "Current portion of long-term debt", LONG_TERM_DEBT: "Long-term debt",
  SHORT_TERM_DEBT: "Short-term debt", FREE_CASH_FLOW: "Free cash flow", NET_CHANGE_IN_CASH: "Net change in cash",
};

function money(v: unknown, ccy?: string): ReactNode {
  const n = Number(v);
  if (v == null || v === "" || !Number.isFinite(n)) return <span className="muted">—</span>;
  // No stated currency prints no symbol: fmt.money's default is INR, so undefined must never reach it (§8.4).
  return <span className="num" title={fmt.moneyFull(n, ccy ?? "").trim()}>{fmt.money(n, ccy ?? "")}</span>;
}

/** One rollup value, formatted by what its key names. */
function value(k: string, v: unknown, ccy?: string): ReactNode {
  if (v === null || v === undefined || v === "") return <span className="muted">—</span>;
  if (typeof v === "number") {
    if (MONEY.has(k)) return money(v, ccy);
    if (PCT.has(k)) return <span className="num" title={String(v)}>{fmt.pct(v, 2)}</span>;
    if (PCT_POINTS.has(k)) return <span className="num" title={String(v)}>{formatScalar(v)}%</span>;
    if (PP.has(k)) return <span className="num" title={`${v} (difference of two fractions)`}>{v > 0 ? "+" : ""}{(v * 100).toFixed(2)} pp</span>;
    if (k === "daysPastDue") return <span className="num">{v} day{v === 1 ? "" : "s"}</span>;
    return <span className="num">{formatScalar(v, k)}</span>;
  }
  if (typeof v === "string") {
    if (GRADES.has(k)) return <GradeBadge grade={v} />;
    if (CHIPS.has(k)) return <StatusChip status={v} />;
    if (k === "reference") return <SubjectLink type="Application" id={v} deal={v} />;
    if (k === "counterpartyRef") return <span className="ref">{v}</span>;
    if (/^[A-Z][A-Z_]+$/.test(v)) return <span title={v}>{humanize(v)}</span>;
    return formatScalar(v, k);
  }
  if (typeof v === "boolean") return v ? "Yes" : "No";
  if (k === "bySeverity" && typeof v === "object" && !Array.isArray(v)) {
    const e = Object.entries(v as Record<string, unknown>);
    if (!e.length) return <span className="muted">none</span>;
    return <span className="chip-row">{e.map(([sev, n]) => <StatusChip key={sev} status={sev} label={`${humanize(sev)} · ${formatScalar(n)}`} />)}</span>;
  }
  if (k === "recent" && Array.isArray(v)) return <SignalTable rows={v} />;
  return <ValueView value={v} k={k} />;
}

/* ---------------------------------------------------------------- recent EWS signals */

const SIGNAL_COLS: { key: string; header: string }[] = [
  { key: "signalType", header: "Signal" }, { key: "severity", header: "Severity" }, { key: "source", header: "Source" },
  { key: "score", header: "Score" }, { key: "rationale", header: "Rationale" }, { key: "proposedAction", header: "Proposed action" },
  { key: "status", header: "Status" }, { key: "createdAt", header: "Raised" }, { key: "reviewedBy", header: "Reviewed by" },
  { key: "reviewedAt", header: "Reviewed" },
];
/** Fields every row repeats for the same obligor: shown once in a caption when they agree, as columns when they do not. */
const SHARED = ["applicationReference", "counterpartyRef", "counterpartyName"];

function SignalTable({ rows }: { rows: any[] }) {
  if (rows.length === 0) return <span className="muted">none</span>;
  if (!rows.every((r) => r && typeof r === "object" && !Array.isArray(r))) return <ValueView value={rows} />;
  const shared = SHARED.filter((k) => rows.some((r) => r[k] != null));
  const uniform = shared.filter((k) => new Set(rows.map((r) => r[k] ?? "")).size === 1);
  const known = new Set(["id", ...SIGNAL_COLS.map((c) => c.key), ...SHARED]);
  const extra: string[] = [];
  for (const r of rows) for (const k of Object.keys(r)) if (!known.has(k) && !extra.includes(k)) extra.push(k);
  const data = rows.map((r, i) => ({ ...r, __i: i }));
  const cols: Col<any>[] = [
    { key: "id", header: "#", align: "right", render: (r) => (r.id != null ? `#${r.id}` : "—") },
    ...shared.filter((k) => !uniform.includes(k)).map((k): Col<any> => ({ key: k, header: humanizeKey(k), render: (r) => value(k, r[k]) })),
    ...SIGNAL_COLS.map((c): Col<any> => ({
      key: c.key, header: c.header, align: c.key === "score" ? "right" : undefined,
      nowrap: c.key === "createdAt" || c.key === "reviewedAt",
      render: (r) => (c.key === "signalType" ? <span title={r.signalType}>{humanize(String(r.signalType ?? ""))}</span>
        : c.key === "score" ? <span className="num">{r.score == null ? "—" : fmt.num(Number(r.score), 2)}</span>
        : c.key === "createdAt" || c.key === "reviewedAt" ? (r[c.key] ? fmt.dateTime(r[c.key]) : <span className="muted">—</span>)
        : value(c.key, r[c.key])),
    })),
    ...extra.map((k): Col<any> => ({ key: k, header: humanizeKey(k), render: (r) => <ValueView value={r[k]} compact k={k} /> })),
  ];
  return (
    <>
      {uniform.length > 0 && (
        <div className="small muted">
          Every signal is on {uniform.map((k) => `${humanizeKey(k).toLowerCase()} ${rows[0][k]}`).join(" · ")}.
        </div>
      )}
      <DataTable minimal id="companyrating-rollup-signals" columns={cols} rows={data} rowKey={(r) => String(r.id ?? r.__i)} />
    </>
  );
}

/* ---------------------------------------------------------------- the sections */

function FinancialsTable({ lines, ccy }: { lines: Record<string, unknown>; ccy?: string }) {
  const rows = Object.entries(lines).filter(([, v]) => v !== undefined).map(([code, v]) => ({ code, v }));
  if (!rows.length) return <span className="muted">—</span>;
  const lineLabel = (code: string) => FIN_LABEL[code] ?? humanizeKey(code);
  const cols: Col<{ code: string; v: unknown }>[] = [
    { key: "code", header: "Line", value: (r) => lineLabel(r.code),
      render: (r) => (
        <span title={r.code}>{lineLabel(r.code)}
          {!isCanonicalLine(r.code) && <small className="muted" title="A template line declares no unit: the plain number, under the label that states it"> · template line</small>}
        </span>
      ) },
    { key: "v", header: "Value", align: "right", nowrap: true,
      value: (r) => (typeof r.v === "number" ? r.v : String(r.v ?? "")),
      render: (r) => {
        if (typeof r.v !== "number") return <ValueView value={r.v} />;
        const fig = lineFigure(r.code, r.v, ccy);
        return <span className="num" title={fig.title}>{fig.text}</span>;
      } },
  ];
  return <DataTable minimal={rows.length <= 12} id="companyrating-rollup-financials" columns={cols} rows={rows}
    rowKey={(r) => r.code} initialPageSize={50} />;
}

function Group({ k, v, ccy }: { k: string; v: unknown; ccy?: string }) {
  if (k === "ratios" && v && typeof v === "object" && !Array.isArray(v)) {
    return <RatioTable id="companyrating-rollup-ratios" ratios={v} />;
  }
  if (k === "financials" && v && typeof v === "object" && !Array.isArray(v)) {
    return <FinancialsTable lines={v as Record<string, unknown>} ccy={ccy} />;
  }
  if (v && typeof v === "object" && !Array.isArray(v)) {
    const e = Object.entries(v as Record<string, unknown>).filter(([, x]) => x !== undefined);
    if (!e.length) return <span className="muted">Nothing reported.</span>;
    // A list of records (the recent EWS signals) is a full-width table under the scalars, never
    // squeezed into the key/value list's value column.
    const isTable = (x: unknown) => Array.isArray(x) && x.length > 0 && x.some((r) => r != null && typeof r === "object");
    const scalars = e.filter(([, x]) => !isTable(x));
    const tables = e.filter(([, x]) => isTable(x));
    return (
      <Readout keyPrefix={`rollup-${k}`} items={[...scalars, ...tables].map(([kk, x]): ReadoutItem => [
        <span title={`${k}.${kk}`}>{label(kk)}</span>, value(kk, x, ccy), isTable(x) ? "table" : false])} />
    );
  }
  return <>{value(k, v, ccy)}</>;
}

/** The rollup: top-level scalars first, then one labelled section per group. */
export function ObligorRollup({ rollup, ccy: dealCcy }: { rollup: Record<string, unknown>; ccy?: string }) {
  // portfolio-service names the exposure's OWN currency beside its figures (limitsAndUtilisation.currency);
  // it wins over the deal currency the host passes.
  const own = (rollup?.limitsAndUtilisation as Record<string, unknown> | undefined)?.currency;
  const ccy = (typeof own === "string" && own.trim()) || dealCcy;
  const entries = Object.entries(rollup).filter(([, v]) => v !== undefined);
  const isGroup = (v: unknown) => v != null && typeof v === "object";
  const head = entries.filter(([, v]) => !isGroup(v));
  const groups = entries.filter(([, v]) => isGroup(v));
  if (!entries.length) return <span className="muted">Nothing in the rollup.</span>;
  return (
    <div className="stack">
      {head.length > 0 && (
        <KeyValue keyPrefix="rollup-head" items={head.map(([k, v]): [ReactNode, ReactNode] => [<span title={k}>{label(k)}</span>, value(k, v, ccy)])} />
      )}
      {groups.map(([k, v]) => (
        <div key={k}>
          <h5 title={k}>{GROUP_LABEL[k] ?? humanizeKey(k)}</h5>
          <Group k={k} v={v} ccy={ccy} />
        </div>
      ))}
    </div>
  );
}
