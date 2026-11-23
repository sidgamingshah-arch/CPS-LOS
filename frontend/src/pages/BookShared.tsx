/**
 * Shared pieces of the BOOK screens (Portfolio Dashboard, Portfolio MIS, Rating Transitions, peers).
 *
 *  - Jurisdiction comes from config (contract §9.1), never a literal: useJurisdictions() +
 *    JurisdictionSelect. The book screens pass it as the PageHeader context.
 *  - Book money (contract §8.4 / §8.6): every portfolio aggregate now STATES the one currency its figures
 *    are in and how it got there (portfolio-service BookMoney / BookConversion):
 *      SINGLE_CURRENCY  "All <CCY>" — every exposure is in that currency, no FX read
 *      FX_CONVERTED     "Converted to <CCY> at governed FX, as of <asOf>" — the rates are in a disclosure
 *      FX_UNAVAILABLE   a book total is NULL ("Not stated — no governed rate for <missing>") and the
 *                       per-currency breakdown is shown instead; a limit view still states its figures over
 *                       the convertible exposures and LISTS the excluded ones
 *    A figure is formatted with fmt.money(v, <that currency>) — never the implicit INR default, never ₹ on an
 *    AED / USD figure — and a null figure reads "Not stated" with its reason, never 0 or a bare dash. A
 *    response from a service that predates the rule names no basis: it still renders, with no currency
 *    symbol, under "Currency basis not stated by the service".
 *  - Breakdowns render as DataTable minimal (§8.1); shares divide by the API-STATED total (never a
 *    browser re-sum of the map, and never across currencies).
 */
import { useEffect, useState, type ReactNode } from "react";
import { type BookFxEvidence, config, fmt } from "../api";
import {
  Button, type Col, DataTable, Field, InfoDot, Notice, Progress, Select, StatusChip, type Tone, useAsync,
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
    <Field label={label} error={j.error ? `Jurisdictions unavailable — ${j.error}` : undefined}>
      <Select value={value} onChange={onChange} placeholder={j.loading ? "Loading…" : "Select a jurisdiction"}
        options={j.list.map((x: any) => ({ code: x.code, label: `${x.code} · ${x.name ?? ""}` }))} />
    </Field>
  );
}

/* ---------------------------------------------------------------- book currency truth */

export const SINGLE_CURRENCY = "SINGLE_CURRENCY";
export const FX_CONVERTED = "FX_CONVERTED";
export const FX_UNAVAILABLE = "FX_UNAVAILABLE";
export const CURRENCY_NOT_CARRIED = "CURRENCY_NOT_CARRIED";
/** portfolio-service's bucket for an exposure that states no currency (never assumed to be one). */
export const UNSTATED = "UNSTATED";

/**
 * What one response says about its money: the basis (null = a legacy service that named none), the ONE
 * currency its figures are in, the FX evidence and the warnings. `scope` says what FX_UNAVAILABLE means:
 * "totals" — the single figures are null (the summary, stress, MIS, Portfolio-360, ECL by stage);
 * "limit" — the figures stand over the convertible exposures and the rest are excluded (concentration,
 * the transition grid, the peer EAD metric).
 */
export type BookTruth = {
  basis: string | null;
  currency: string | null;
  fx: BookFxEvidence | null;
  warnings: string[];
  scope: "totals" | "limit";
  excluded: string[];
  excludedCount: number | null;
  coveredCount: number | null;
};

const strs = (v: unknown): string[] => (Array.isArray(v) ? (v.filter((x) => typeof x === "string") as string[]) : []);
const code = (v: unknown): string | null => (typeof v === "string" && v.trim() ? v.trim() : null);
const count = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);

/** A totals response (summary, stress, composition, Portfolio-360, ECL by stage): totalsCurrency + basis. */
export function totalsTruth(r: any): BookTruth {
  return {
    basis: code(r?.basis), currency: code(r?.totalsCurrency), fx: r?.fxSnapshot ?? null,
    warnings: strs(r?.warnings), scope: "totals", excluded: [], excludedCount: null, coveredCount: null,
  };
}

/** A limit view (concentration, multi-dimensional, correlation stress): currency + basis + excluded exposures. */
export function limitTruth(r: any): BookTruth {
  return {
    basis: code(r?.basis), currency: code(r?.currency), fx: r?.fxSnapshot ?? null,
    warnings: strs(r?.warnings), scope: "limit", excluded: strs(r?.excludedExposures),
    excludedCount: count(r?.excludedExposureCount), coveredCount: count(r?.coveredExposureCount),
  };
}

/** The rating-transition grid: currency + currencyBasis (CURRENCY_NOT_CARRIED on the period basis). */
export function transitionTruth(m: any): BookTruth {
  const basis = code(m?.currencyBasis);
  // The exposures with no governed rate are counted in the NO_GOVERNED_FX_RATE excluded bucket.
  const noFx = Array.isArray(m?.excluded) ? m.excluded.find((b: any) => b?.reason === "NO_GOVERNED_FX_RATE") : null;
  return {
    basis, currency: basis === CURRENCY_NOT_CARRIED ? null : code(m?.currency), fx: m?.fxSnapshot ?? null,
    warnings: strs(m?.warnings), scope: "limit", excluded: [], excludedCount: count(noFx?.count), coveredCount: null,
  };
}

/** The peer benchmark's EAD metric: eadCurrency + eadBasis (the view's own `basis` is the COHORT basis). */
export function peerTruth(v: any): BookTruth {
  return {
    basis: code(v?.eadBasis), currency: code(v?.eadCurrency), fx: v?.fxSnapshot ?? null,
    warnings: strs(v?.warnings), scope: "limit", excluded: [], excludedCount: null, coveredCount: null,
  };
}

/** The legacy reading: the service named no currency basis. */
export const isLegacy = (t: BookTruth) => t.basis == null;
/** The currency to format with: the stated one, else "" (fmt.money then prints no symbol). */
export const truthCcy = (t: BookTruth) => (isLegacy(t) || t.basis === CURRENCY_NOT_CARRIED ? "" : t.currency ?? "");
const missingOf = (t: BookTruth) => strs(t.fx?.missingRates);

/** Why a figure is null, in one sentence. */
export function notStatedReason(t: BookTruth): string {
  if (t.basis === FX_UNAVAILABLE) {
    const m = missingOf(t);
    return m.length
      ? `Not stated — no governed rate for ${m.join(", ")}${t.currency ? ` into ${t.currency}` : ""}. The per-currency figures are shown instead.`
      : "Not stated — limit-service's governed FX could not convert every currency. The per-currency figures are shown instead.";
  }
  return "Not stated — the service returned no figure.";
}

/** One book figure in its stated currency (text); a null figure reads "Not stated". */
export function bookMoney(v: number | null | undefined, t?: BookTruth): string {
  if (v == null || Number.isNaN(v)) return "Not stated";
  return fmt.money(v, t ? truthCcy(t) : "");
}
export const bookMoneyFull = (v: number | null | undefined, t?: BookTruth) =>
  (v == null ? "" : fmt.moneyFull(v, t ? truthCcy(t) : ""));

/**
 * One book figure in its stated currency; a null figure reads "Not stated" with its reason as a title.
 * `nowrap` keeps a table cell's amount on one line; a Stat tile leaves it free to wrap at phone width.
 */
export function BookAmount({ v, t, nowrap }: { v: number | null | undefined; t: BookTruth; nowrap?: boolean }) {
  if (v == null || Number.isNaN(v)) return <span className="muted" title={notStatedReason(t)}>Not stated</span>;
  return <span className={nowrap ? "nowrap" : undefined} title={bookMoneyFull(v, t)}>{bookMoney(v, t)}</span>;
}

/** A figure the service could not state: "Not stated" and the per-currency amounts that stand in for it (wraps). */
export function NotStatedBreakdown({ t, map }: { t: BookTruth; map: Record<string, number | null> | null | undefined }) {
  return <span title={notStatedReason(t)}><span className="muted">Not stated · </span><CcyList map={map} /></span>;
}

/** An amount in a named currency from a per-currency breakdown (UNSTATED keeps no symbol and says so). */
export function ccyAmount(v: number | null | undefined, ccy: string): string {
  if (v == null || Number.isNaN(v)) return "Not stated";
  return ccy === UNSTATED ? `${fmt.money(v, "")} (currency not stated)` : fmt.money(v, ccy);
}

/** A per-currency amount list, compact: "₹21,994.2 Cr · AED 11.22 Bn · $1.2 Mn". */
export function CcyList({ map }: { map: Record<string, number | null> | null | undefined }) {
  const e = Object.entries(map || {});
  if (!e.length) return <span className="muted">none</span>;
  return (
    <span>
      {e.map(([c, v], i) => (
        <span key={c} className="nowrap"
          title={`${c === UNSTATED ? "Currency not stated" : c} · ${v == null ? "not stated" : fmt.moneyFull(v, c === UNSTATED ? "" : c)}`}>
          {i > 0 && <span className="muted"> · </span>}{ccyAmount(v, c)}
        </span>
      ))}
    </span>
  );
}

/** True when the per-currency maps hold a currency other than `ccy`, or more than one — a mixed book. */
export function isMixed(maps: Array<Record<string, any> | null | undefined>, ccy: string | null): boolean {
  const seen = new Set<string>();
  for (const m of maps) for (const k of Object.keys(m || {})) seen.add(k);
  return seen.size > 1 || (seen.size === 1 && !!ccy && !seen.has(ccy));
}
/** The inner maps of a {bucket → {ccy → amount}} map. */
export const nestedCcys = (m: Record<string, Record<string, number>> | null | undefined) =>
  Object.values(m || {}).map((x) => x || {});

function fxRates(fx: BookFxEvidence | null): string[] {
  const into = fx?.into ?? "";
  return Object.entries(fx?.ratesUsed || {}).map(([c, r]) => `1 ${c} = ${r} ${into}`.trim());
}
function fxAsOf(fx: BookFxEvidence | null): string | null {
  return fx?.asOf ? fmt.dateTime(fx.asOf) : null;
}

/** The short basis chip (header / card corner). Its full sentence is on BookBasisLine. */
export function BookBasisChip({ t }: { t: BookTruth }) {
  const ccy = t.currency ?? "";
  const rates = fxRates(t.fx);
  const asOf = fxAsOf(t.fx);
  // tone: a currency basis is not a workflow status — info for a stated basis, warn when a figure is not
  // stated or exposures are excluded, neutral when the service names none (contract §5 override).
  if (isLegacy(t)) {
    return <StatusChip status="UNKNOWN" label="CURRENCY BASIS NOT STATED"
      title="Currency basis not stated by the service: the response names no currency, so its figures are quoted as returned, with no currency symbol." />;
  }
  if (t.basis === CURRENCY_NOT_CARRIED) {
    return <StatusChip tone="warn" label="CURRENCY NOT CARRIED"
      title="The source names no currency per record, so these amounts add currencies without conversion. Read the counts and rates; quote no amount as one currency." />;
  }
  if (t.basis === SINGLE_CURRENCY) {
    return <StatusChip tone="info" label={`ALL ${ccy}`} title={`Every exposure in this view is in ${ccy}; no FX conversion was needed.`} />;
  }
  if (t.basis === FX_CONVERTED) {
    return <StatusChip tone="info" label={`CONVERTED TO ${ccy}`}
      title={`Converted to ${ccy} at limit-service's governed FX${asOf ? `, as of ${asOf}` : ""}${rates.length ? ` · ${rates.join(" · ")}` : ""}`} />;
  }
  if (t.basis === FX_UNAVAILABLE) {
    const m = missingOf(t);
    if (t.scope === "limit") {
      const n = t.excludedCount ?? t.excluded.length;
      return <StatusChip tone="warn" label={n ? `${ccy} · ${n} EXCLUDED` : `${ccy} · PARTIAL`}
        title={`In ${ccy}; ${n || "some"} exposure(s) excluded — no governed rate for ${m.join(", ") || "their currency"}.`} />;
    }
    return <StatusChip tone="warn" label="TOTAL NOT STATED" title={notStatedReason(t)} />;
  }
  return <StatusChip status="UNKNOWN" label={`BASIS ${t.basis}`}
    title={`The service names a currency basis this screen does not know (${t.basis}); figures are quoted as returned.`} />;
}

/**
 * The basis in words (wraps): chip + sentence + the rates in a disclosure. `chip={false}` drops the chip where
 * the same card's corner already shows it — one chip per card (at phone width the corner chip wraps to just
 * above the card body, and a second identical chip would only repeat it).
 */
export function BookBasisLine({ t, what = "Figures", chip = true }: { t: BookTruth; what?: string; chip?: boolean }) {
  const ccy = t.currency ?? "";
  const rates = fxRates(t.fx);
  const asOf = fxAsOf(t.fx);
  const snap = t.fx?.snapshotVersion != null ? ` (snapshot v${t.fx.snapshotVersion})` : "";
  let sentence: ReactNode;
  if (isLegacy(t)) {
    // Lower-case the leading word only, so an acronym (EAD) keeps its case.
    const w = /^[A-Z][a-z]/.test(what) ? what.charAt(0).toLowerCase() + what.slice(1) : what;
    sentence = <>Currency basis not stated by the service — {w} are quoted as returned, with no currency symbol.</>;
  } else if (t.basis === CURRENCY_NOT_CARRIED) {
    sentence = <>Currency not carried — the source names no currency per record, so the amounts add currencies unconverted.</>;
  } else if (t.basis === SINGLE_CURRENCY) {
    sentence = <>All {ccy} — every exposure in this view is in {ccy}; no FX conversion.</>;
  } else if (t.basis === FX_CONVERTED) {
    sentence = <>Converted to {ccy} at governed FX{asOf ? <>, as of {asOf}</> : null}{snap}.</>;
  } else if (t.basis === FX_UNAVAILABLE && t.scope === "limit") {
    const n = t.excludedCount ?? t.excluded.length;
    const m = missingOf(t);
    sentence = <>In {ccy}{rates.length ? <> at governed FX{asOf ? <>, as of {asOf}</> : null}</> : null} — {n || "some"} exposure{n === 1 ? "" : "s"} excluded: no governed rate for {m.join(", ") || "their currency"}{ccy ? ` into ${ccy}` : ""}.</>;
  } else if (t.basis === FX_UNAVAILABLE) {
    sentence = <>{notStatedReason(t)}</>;
  } else {
    sentence = <>Currency basis {t.basis} — quoted as returned.</>;
  }
  return (
    <span className="row gap-6 small book-basis" data-basis={t.basis ?? "LEGACY"}>
      {chip && <BookBasisChip t={t} />}
      <span className="muted">{sentence}</span>
      {rates.length > 0 && (
        <InfoDot title="Governed FX rates used"
          text={<>limit-service governed FX{snap}{asOf ? `, as of ${asOf}` : ""}: {rates.join(" · ")}.</>} />
      )}
    </span>
  );
}

/** The service's own currency warnings, as one Notice. */
export function BookWarnings({ t, title = "Currency notes from portfolio-service" }: { t: BookTruth; title?: string }) {
  if (!t.warnings.length) return null;
  return (
    <div className="mt-12">
      <Notice kind="warn" title={title}>
        {t.warnings.length === 1 ? t.warnings[0] : <ul className="mb-0">{t.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul>}
      </Notice>
    </div>
  );
}

/** A limit view's excluded exposures (no governed FX rate), listed — never silently dropped. */
export function ExcludedExposures({ t }: { t: BookTruth }) {
  const [all, setAll] = useState(false);
  const n = t.excludedCount ?? t.excluded.length;
  if (!n && !t.excluded.length) return null;
  const shown = all ? t.excluded : t.excluded.slice(0, 8);
  return (
    <div className="mt-12">
      <Notice kind="warn" title={`${n} exposure${n === 1 ? "" : "s"} excluded — no governed FX rate into ${t.currency ?? "the view's currency"}`}>
        {t.coveredCount != null && <div className="small">The figures cover the other {t.coveredCount} exposure{t.coveredCount === 1 ? "" : "s"}.</div>}
        {shown.length > 0 && <ul className="mb-0">{shown.map((x, i) => <li key={i}>{x}</li>)}</ul>}
        {t.excluded.length > 8 && (
          <Button kind="ghost" size="sm" onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${t.excluded.length}`}</Button>
        )}
      </Notice>
    </div>
  );
}

type CcyRow = { ccy: string; count?: number; amounts: Record<string, number | undefined> };
/**
 * The per-currency truth of a totals response, compact (one row per currency). Shown when it adds
 * information: a mixed book, or any FX_UNAVAILABLE response (the breakdown then IS the figure).
 */
export function CurrencyBreakdown({ id, t, counts, measures }: {
  id: string; t: BookTruth; counts?: Record<string, number> | null;
  measures: Array<{ key: string; header: string; map: Record<string, number> | null | undefined }>;
}) {
  const ccys = new Set<string>();
  for (const m of measures) for (const k of Object.keys(m.map || {})) ccys.add(k);
  for (const k of Object.keys(counts || {})) ccys.add(k);
  if (!ccys.size) return null;
  if (!isMixed([...measures.map((m) => m.map), counts], t.currency) && t.basis !== FX_UNAVAILABLE) return null;
  const rows: CcyRow[] = [...ccys].sort().map((c) => ({
    ccy: c, count: counts?.[c], amounts: Object.fromEntries(measures.map((m) => [m.key, m.map?.[c]])),
  }));
  const cols: Col<CcyRow>[] = [
    {
      key: "ccy", header: "Currency", value: (r) => r.ccy,
      render: (r) => (r.ccy === UNSTATED ? <span className="muted">not stated</span> : <span className="ref">{r.ccy}</span>),
    },
  ];
  if (counts) cols.push({ key: "count", header: "Exposures", align: "right", value: (r) => r.count ?? 0 });
  for (const m of measures) {
    cols.push({
      key: m.key, header: `${m.header} · own currency`, align: "right", nowrap: true,
      render: (r) => ccyAmount(r.amounts[m.key], r.ccy), value: (r) => r.amounts[m.key] ?? -1,
    });
  }
  return (
    <div className="mt-12">
      <h4 className="mb-8">By currency · unconverted</h4>
      <DataTable minimal id={id} columns={cols} rows={rows} rowKey={(r) => r.ccy} />
    </div>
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

type DistRow = { key: string; ead: number | null; byCcy?: Record<string, number> };
/**
 * EAD per key (segment / grade / jurisdiction / status / vintage), in the response's stated currency (`t`).
 * Share is the row over the API-stated `total` — when the API states none, or a row's figure is not stated,
 * no share is shown. `byCcy` ({key → {ccy → EAD}}, unconverted) adds a "By currency" column on a mixed
 * book, and stands in for a figure that is not stated.
 */
export function DistTable({ id, map, total, t, byCcy, onPick, keyHeader = "Key", empty = "No exposures booked yet." }: {
  id: string; map: Record<string, number | null> | undefined; total?: number | null; t?: BookTruth;
  byCcy?: Record<string, Record<string, number>> | null;
  onPick?: (key: string) => void; keyHeader?: string; empty?: string;
}) {
  const truth = t ?? totalsTruth(null);
  const keys = new Set<string>([...Object.keys(map || {}), ...Object.keys(byCcy || {})]);
  const rows: DistRow[] = [...keys].map((k) => ({ key: k, ead: (map || {})[k] ?? null, byCcy: byCcy?.[k] }))
    .sort((a, b) => (b.ead ?? -1) - (a.ead ?? -1) || a.key.localeCompare(b.key));
  const share = (r: DistRow) => (total && total > 0 && r.ead != null ? r.ead / total : null);
  const mixed = !!byCcy && isMixed(nestedCcys(byCcy), truth.currency);
  const ccy = truthCcy(truth);
  const cols: Col<DistRow>[] = [
    { key: "key", header: keyHeader, value: (r) => r.key },
    {
      key: "ead", header: ccy ? `EAD (${ccy})` : "EAD", align: "right",
      render: (r) => (r.ead == null && r.byCcy
        ? <NotStatedBreakdown t={truth} map={r.byCcy} />
        : <BookAmount v={r.ead} t={truth} nowrap />),
      value: (r) => r.ead ?? -1,
    },
  ];
  if (mixed && rows.some((r) => r.ead != null)) {
    cols.push({
      key: "byccy", header: "By currency", sortable: false, filterable: false, csv: false,
      render: (r) => <span className="small"><CcyList map={r.byCcy} /></span>,
    });
  }
  if (total && total > 0) {
    cols.push({
      key: "share", header: "Share of book", filterable: false, sortable: false, csv: false,
      render: (r) => (share(r) == null ? <span className="muted">—</span> : <Progress value={share(r) ?? 0} label={fmt.pct(share(r) ?? 0, 1)} />),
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
