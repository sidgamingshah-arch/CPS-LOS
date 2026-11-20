/**
 * Shared pieces of the BOOK screens (Portfolio Dashboard, Book MIS) — overview-book unit only.
 *
 *  - Jurisdiction comes from config (contract §9.1), never a literal: useJurisdictions() +
 *    JurisdictionSelect. The book screens pass it as the PageHeader context.
 *  - Book money: the portfolio aggregates come back WITHOUT a currency and the book holds several
 *    (INR / AED / USD exposures). The figures are quoted exactly as returned, with no currency
 *    symbol and never the implicit INR default (§8.4 / §8.6), next to a neutral
 *    "REPORTING CURRENCY NOT STATED" chip. Backend follow-up: a reporting currency (or per-currency
 *    totals) on /portfolio/api/portfolio/summary and /portfolio/api/mis/*.
 *  - Breakdowns render as DataTable minimal (§8.1); shares divide by the API-STATED total (never a
 *    browser re-sum of the map).
 */
import { useEffect } from "react";
import { config, fmt } from "../api";
import {
  type Col, DataTable, Field, Progress, Select, StatusChip, type Tone, useAsync,
} from "../ui";

export function useJurisdictions() {
  const q = useAsync(() => config.jurisdictions(), []);
  const list: any[] = (q.data ?? []).filter((j: any) => j?.active !== false);
  return { ...q, list };
}

/** A labelled jurisdiction picker over config.jurisdictions(); picks the first active one when empty. */
export function JurisdictionSelect({ value, onChange, label = "Jurisdiction (limit pack)" }: {
  value: string; onChange: (code: string) => void; label?: string;
}) {
  const j = useJurisdictions();
  const first = j.list[0]?.code as string | undefined;
  useEffect(() => { if (!value && first) onChange(first); }, [value, first, onChange]);
  return (
    <div className="form-grid">
      <Field label={label} error={j.error ? `Jurisdictions unavailable — ${j.error}` : undefined}>
        <Select value={value} onChange={onChange} placeholder={j.loading ? "Loading…" : "Select a jurisdiction"}
          options={j.list.map((x: any) => ({ code: x.code, label: `${x.code} · ${x.name ?? ""}` }))} />
      </Field>
    </div>
  );
}

/** A book aggregate quoted as returned: compact scale, no currency symbol (none is stated). */
export const bookMoney = (v: number | null | undefined) => (v == null ? "—" : fmt.money(v, ""));
export const bookMoneyFull = (v: number | null | undefined) => (v == null ? "" : fmt.moneyFull(v, ""));

export function BookCurrencyChip() {
  return (
    <StatusChip status="UNKNOWN" label="REPORTING CURRENCY NOT STATED"
      title="The book aggregates are returned without a currency, and the book holds exposures in several currencies. Figures are quoted exactly as returned; per-exposure currencies are on Exposures." />
  );
}

/** Concentration band → StatusChip (BREACH bad, WARNING / WATCH warn, NORMAL ok). */
const BAND_TONE: Record<string, Tone> = { BREACH: "bad", WARNING: "warn", WATCH: "warn", NORMAL: "ok" };
export function BandChip({ band }: { band?: string | null }) {
  const b = String(band ?? "").toUpperCase();
  // tone: concentration bands are not workflow statuses; NORMAL reads ok (contract §5 override)
  return <StatusChip status={b || undefined} tone={BAND_TONE[b]} />;
}

/** Roll-up of a dimension's bands: the worst band present, with its count. */
export function BandSummary({ bands }: { bands?: { breach?: number; warning?: number; watch?: number } | null }) {
  if (!bands) return <StatusChip status="UNKNOWN" label="NOT STATED" />;
  if ((bands.breach ?? 0) > 0) return <StatusChip status="BREACH" label={`${bands.breach} BREACH`} />;
  if ((bands.warning ?? 0) > 0) return <StatusChip status="WARNING" label={`${bands.warning} WARNING`} />;
  if ((bands.watch ?? 0) > 0) return <StatusChip status="WATCH" label={`${bands.watch} WATCH`} />;
  return <StatusChip status="OK" label="WITHIN LIMITS" />;
}

type DistRow = { key: string; ead: number };
/**
 * EAD per key (segment / grade / jurisdiction / status / vintage). Share is the row over the
 * API-stated `total` — when the API states none, no share is shown.
 */
export function DistTable({ id, map, total, onPick, keyHeader = "Key", empty = "No exposures booked yet." }: {
  id: string; map: Record<string, number> | undefined; total?: number | null;
  onPick?: (key: string) => void; keyHeader?: string; empty?: string;
}) {
  const rows: DistRow[] = Object.entries(map || {}).sort((a, b) => b[1] - a[1]).map(([k, v]) => ({ key: k, ead: v }));
  const share = (r: DistRow) => (total && total > 0 ? r.ead / total : null);
  const cols: Col<DistRow>[] = [
    { key: "key", header: keyHeader, value: (r) => r.key },
    { key: "ead", header: "EAD", align: "right", nowrap: true, render: (r) => <span title={bookMoneyFull(r.ead)}>{bookMoney(r.ead)}</span>, value: (r) => r.ead },
  ];
  if (total && total > 0) {
    cols.push({
      key: "share", header: "Share of book", filterable: false, sortable: false, csv: false,
      render: (r) => <Progress value={share(r) ?? 0} label={fmt.pct(share(r) ?? 0, 1)} />,
    });
  }
  return (
    <DataTable minimal id={id} columns={cols} rows={rows} rowKey={(r) => r.key}
      onRowClick={onPick ? (r) => onPick(r.key) : undefined}
      empty={<div className="muted">{empty}</div>} />
  );
}

type CountRow = { key: string; count: number };
/** {key → count} breakdown (exposures by status, signals by severity / type). */
export function CountTable({ id, map, onPick, keyHeader = "Key", asStatus = false, empty = "None." }: {
  id: string; map: Record<string, number> | undefined; onPick?: (key: string) => void;
  keyHeader?: string; asStatus?: boolean; empty?: string;
}) {
  const rows: CountRow[] = Object.entries(map || {}).sort((a, b) => b[1] - a[1]).map(([k, v]) => ({ key: k, count: v }));
  const cols: Col<CountRow>[] = [
    { key: "key", header: keyHeader, render: (r) => (asStatus ? <StatusChip status={r.key} /> : <span className="ref">{r.key}</span>), value: (r) => r.key },
    { key: "count", header: "Count", align: "right", value: (r) => r.count },
  ];
  return (
    <DataTable minimal id={id} columns={cols} rows={rows} rowKey={(r) => r.key}
      onRowClick={onPick ? (r) => onPick(r.key) : undefined}
      empty={<div className="muted">{empty}</div>} />
  );
}

type AgeRow = { status: string; count: number; avg: number };
/** Days on book by exposure status (count + average), from pipelineAgeing. */
export function DaysOnBookTable({ id, ageing, onPick }: {
  id: string; ageing: { avgAgeDays?: Record<string, number>; countByStatus?: Record<string, number> } | undefined;
  onPick?: (status: string) => void;
}) {
  const ages = ageing?.avgAgeDays || {};
  const counts = ageing?.countByStatus || {};
  const rows: AgeRow[] = Object.keys(ages).map((k) => ({ status: k, count: counts[k] ?? 0, avg: ages[k] }));
  const cols: Col<AgeRow>[] = [
    { key: "status", header: "Status", render: (r) => <StatusChip status={r.status} />, value: (r) => r.status },
    { key: "count", header: "Exposures", align: "right", value: (r) => r.count },
    { key: "avg", header: "Avg days on book", align: "right", render: (r) => fmt.num(r.avg, 1), value: (r) => r.avg ?? 0 },
  ];
  return (
    <DataTable minimal id={id} columns={cols} rows={rows} rowKey={(r) => r.status}
      onRowClick={onPick ? (r) => onPick(r.status) : undefined}
      empty={<div className="muted">No exposures booked yet.</div>} />
  );
}

/** Material-miss threshold: ONLY the API-stated policy value; absent → no miss flag at all. */
export function materialThreshold(variance: any): number | null {
  const t = variance?.materialAlertThreshold;
  return typeof t === "number" && Number.isFinite(t) ? t : null;
}
