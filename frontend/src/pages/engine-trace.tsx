/**
 * Engine trace readouts — the CapitalEngine trace and the PricingEngine breakdown, rendered for a
 * human (contract §8A): every key gets a label, ratios read as %, amounts as money in the case /
 * deal currency, the grade as the grade badge, the FTP build-up as one sentence, rule packs as pack
 * chips and the per-facility capital split as a small table. A key this file does not know falls
 * back to ValueView under its humanised key, so a new engine field is still readable — never JSON.
 *
 * Shared by the Deal Workspace capital card and the standalone RAROC case trace (the same engines
 * write both shapes).
 */
import type { ReactNode } from "react";
import { fmt } from "../api";
import { DataTable, GradeBadge, KeyValue, ValueView, formatScalar, humanize, humanizeKey, type Col } from "../ui";

/** A ratio as a percentage: whole percentages without decimals (CCF 100%), otherwise 2 dp (PD 0.30%). */
export function ratioPct(v: unknown): string {
  const n = Number(v);
  if (v == null || v === "" || !Number.isFinite(n)) return "—";
  const p = n * 100;
  return Math.abs(p - Math.round(p)) < 1e-9 ? `${Math.round(p)}%` : fmt.pct(n, 2);
}

/** Money with the exact figure in a title. */
export function Money({ v, ccy }: { v: unknown; ccy?: string }) {
  const n = Number(v);
  if (v == null || v === "" || !Number.isFinite(n)) return <span className="muted">—</span>;
  return <span className="num" title={fmt.moneyFull(n, ccy ?? "").trim()}>{fmt.money(n, ccy)}</span>;
}

/**
 * A labelled rule-pack chip: "ECRA pack · rbi_ecra_2026 v1". The label is the chip; the pack code
 * beside it is plain mono text, so a long code wraps on a phone instead of being cut by the chip's
 * nowrap ellipsis.
 */
export function PackChip({ label, pack }: { label: string; pack: unknown }) {
  const code = String(pack ?? "").trim();
  if (!code) return null;
  return (
    <span title={`${label}: ${code}`}>
      <span className="badge neutral">{label}</span> <span className="mono">· {code}</span>
    </span>
  );
}

const PACK_LABEL: Record<string, string> = {
  ecra: "ECRA pack", capital: "Capital pack", pricing: "Pricing pack", pd: "PD pack", lgd: "LGD pack",
  ftp: "FTP pack", doa: "DoA pack", provisioning: "Provisioning pack",
};
/** `{ecra: "rbi_ecra_2026 v1", capital: "rbi_sa_directions_2026 v1"}` → two labelled pack chips. */
export function RulePackChips({ packs }: { packs: unknown }) {
  if (packs == null || packs === "") return <span className="muted">—</span>;
  if (typeof packs !== "object" || Array.isArray(packs)) return <ValueView value={packs} />;
  const entries = Object.entries(packs as Record<string, unknown>).filter(([, v]) => v != null && v !== "");
  if (!entries.length) return <span className="muted">—</span>;
  return (
    <span className="chip-row">
      {entries.map(([k, v]) => (typeof v === "object"
        ? <span key={k}>{PACK_LABEL[k] ?? `${humanizeKey(k)} pack`} <ValueView value={v} compact /></span>
        : <PackChip key={k} label={PACK_LABEL[k] ?? `${humanizeKey(k)} pack`} pack={v} />))}
    </span>
  );
}

/** An enum-like code ("WORKING_CAPITAL") reads as words; a code with digits ("HXPC150331") stays as written. */
function CodeText({ code }: { code: string }) {
  return /^[A-Z][A-Z_]*$/.test(code) ? <span title={code}>{humanize(code)}</span> : <span className="mono">{code}</span>;
}

type Kind = "pct" | "money" | "grade" | "bool" | "code" | "count" | "months" | "packs" | "pack" | "bps";

/** Every key the CapitalEngine / PricingEngine / FtpService write, with its label and how to read it. */
const KEYS: Record<string, { label: string; kind: Kind }> = {
  // CapitalEngine (single facility and PER_FACILITY_AGGREGATE)
  method: { label: "Method", kind: "code" },
  facilityCount: { label: "Facilities", kind: "count" },
  nominalExposure: { label: "Nominal exposure", kind: "money" },
  ccf: { label: "CCF", kind: "pct" },
  exposureAfterCcf: { label: "Exposure after CCF (EAD)", kind: "money" },
  exposureClass: { label: "Exposure class", kind: "code" },
  finalGrade: { label: "Grade", kind: "grade" },
  baseRiskWeight: { label: "Base risk weight", kind: "pct" },
  dueDiligenceRequired: { label: "Due diligence required", kind: "bool" },
  dueDiligenceUplift: { label: "Due-diligence uplift", kind: "pct" },
  appliedRiskWeight: { label: "Applied risk weight", kind: "pct" },
  collateralType: { label: "Collateral type", kind: "code" },
  collateralHaircut: { label: "Collateral haircut", kind: "pct" },
  collateralCoverRecognised: { label: "Collateral cover recognised", kind: "money" },
  blendedCollateralHaircut: { label: "Blended collateral haircut", kind: "pct" },
  securedPortion: { label: "Secured portion (CRM)", kind: "money" },
  unsecuredPortion: { label: "Unsecured portion", kind: "money" },
  ead: { label: "EAD", kind: "money" },
  rwa: { label: "RWA", kind: "money" },
  capitalRatio: { label: "Capital ratio", kind: "pct" },
  capitalRequired: { label: "Capital required", kind: "money" },
  rulePacks: { label: "Rule packs", kind: "packs" },
  // PricingEngine
  pd: { label: "PD", kind: "pct" },
  lgd: { label: "LGD", kind: "pct" },
  expectedLoss: { label: "Expected loss", kind: "money" },
  capitalCharge: { label: "Capital charge", kind: "money" },
  costOfFunds: { label: "Cost of funds (rate)", kind: "pct" },
  costOfFundsAmount: { label: "Cost of funds", kind: "money" },
  opexRate: { label: "Opex rate", kind: "pct" },
  opexAmount: { label: "Opex", kind: "money" },
  requiredRate: { label: "Required rate", kind: "pct" },
  recommendedRate: { label: "Recommended rate", kind: "pct" },
  raroc: { label: "RAROC", kind: "pct" },
  hurdleRaroc: { label: "Hurdle RAROC", kind: "pct" },
  pricingPack: { label: "Pricing pack", kind: "pack" },
  // FtpService (inside pricing `ftp`)
  baseCurveRate: { label: "Base curve rate", kind: "pct" },
  liquidityPremium: { label: "Liquidity premium", kind: "pct" },
  liquidityPremiumBpsPerYear: { label: "Liquidity premium per year", kind: "bps" },
  contractualMonths: { label: "Contractual tenor", kind: "months" },
  behaviouralMonths: { label: "Behavioural tenor", kind: "months" },
};

/** The trace label for a key: the engine vocabulary above, else the humanised key. */
export function traceLabel(k: string): string {
  return KEYS[k]?.label ?? humanizeKey(k);
}

/** One trace value, formatted by what its key names (or by an explicit kind). Unknown keys / shapes → ValueView. */
export function traceValue(k: string, v: unknown, ccy?: string, as?: Kind): ReactNode {
  const kind = as ?? KEYS[k]?.kind;
  if (v === null || v === undefined || v === "") return <span className="muted">—</span>;
  if (kind === "packs") return <RulePackChips packs={v} />;
  if (typeof v === "object") return <ValueView value={v} k={k} />;
  switch (kind) {
    case "pct": return <span className="num">{ratioPct(v)}</span>;
    case "money": return <Money v={v} ccy={ccy} />;
    case "grade": return <GradeBadge grade={String(v)} />;
    case "bool": return typeof v === "boolean" ? (v ? "Yes" : "No") : formatScalar(v, k);
    case "code": return <CodeText code={String(v)} />;
    case "count": return <span className="num">{formatScalar(v, k)}</span>;
    case "months": return <span className="num">{formatScalar(Number(v))} months</span>;
    case "bps": return <span className="num">{formatScalar(Number(v))} bps</span>;
    case "pack": return <PackChip label={KEYS[k]?.label ?? humanizeKey(k)} pack={v} />;
    default: return <ValueView value={v} k={k} />;
  }
}

/* ------------------------------------------------------------------ per-facility capital split */

type FacilityTraceRow = Record<string, unknown> & { __i: number };

const FAC_COLS: { key: string; header: string; kind?: Kind }[] = [
  { key: "facilityReference", header: "Facility ref" },
  { key: "facilityType", header: "Type", kind: "code" },
  { key: "nominalAmount", header: "Nominal", kind: "money" },
  { key: "ccf", header: "CCF %", kind: "pct" },
  { key: "exposureAfterCcf", header: "EAD", kind: "money" },
  { key: "collateralCover", header: "Collateral cover", kind: "money" },
  { key: "securedPortion", header: "Secured / Unsecured", kind: "money" },
  { key: "appliedRiskWeight", header: "Applied RW %", kind: "pct" },
  { key: "rwa", header: "RWA", kind: "money" },
  { key: "capitalRequired", header: "Capital", kind: "money" },
];
const FAC_KNOWN = new Set([...FAC_COLS.map((c) => c.key), "unsecuredPortion"]);

/** CapitalEngine `trace.perFacility` as a small table. Columns the engine adds later are appended. */
export function PerFacilityTable({ rows, ccy }: { rows: unknown; ccy?: string }) {
  if (!Array.isArray(rows) || rows.length === 0) return <span className="muted">—</span>;
  if (!rows.every((r) => r != null && typeof r === "object" && !Array.isArray(r))) return <ValueView value={rows} />;
  const data: FacilityTraceRow[] = rows.map((r, i) => ({ ...(r as Record<string, unknown>), __i: i }));
  const extra: string[] = [];
  for (const r of data) for (const k of Object.keys(r)) if (k !== "__i" && !FAC_KNOWN.has(k) && !extra.includes(k)) extra.push(k);
  const money = (v: unknown) => <Money v={v} ccy={ccy} />;
  const columns: Col<FacilityTraceRow>[] = [
    ...FAC_COLS.map((c): Col<FacilityTraceRow> => ({
      key: c.key, header: c.header, title: c.key,
      align: c.kind === "money" || c.kind === "pct" ? "right" : undefined,
      nowrap: true,
      value: (r) => (typeof r[c.key] === "number" ? (r[c.key] as number) : String(r[c.key] ?? "")),
      render: (r) => {
        if (c.key === "facilityReference") return <span className="ref">{String(r.facilityReference ?? "—")}</span>;
        if (c.key === "securedPortion") return <>{money(r.securedPortion)} <span className="muted">/</span> {money(r.unsecuredPortion)}</>;
        return traceValue(c.key, r[c.key], ccy, c.kind);
      },
    })),
    ...extra.map((k): Col<FacilityTraceRow> => ({
      key: k, header: humanizeKey(k), title: k, render: (r) => <ValueView value={r[k]} compact k={k} />,
    })),
  ];
  return <DataTable minimal id="capital-trace-per-facility" columns={columns} rows={data} rowKey={(r) => String(r.facilityReference ?? r.__i)} />;
}

/* ------------------------------------------------------------------ capital trace */

/** The capital trace's scalar rows (everything but `perFacility`) as KeyValue items. */
export function capitalTraceItems(trace: Record<string, unknown> | null | undefined, ccy?: string): Array<[ReactNode, ReactNode]> {
  return Object.entries(trace ?? {})
    .filter(([k, v]) => k !== "perFacility" && v !== undefined)
    .map(([k, v]) => [<span title={k}>{traceLabel(k)}</span>, traceValue(k, v, ccy)]);
}

/** The full capital trace: labelled rows, then the per-facility split as a table when present. */
export function CapitalTraceView({ trace, ccy }: { trace: Record<string, unknown> | null | undefined; ccy?: string }) {
  const t = trace ?? {};
  if (Object.keys(t).length === 0) return <div className="muted">No trace available.</div>;
  const perFacility = (t as Record<string, unknown>).perFacility;
  return (
    <>
      <KeyValue keyPrefix="cap-trace" items={capitalTraceItems(t, ccy)} />
      {Array.isArray(perFacility) && perFacility.length > 0 && (
        <div className="mt-8">
          <h5>Per facility</h5>
          <PerFacilityTable rows={perFacility} ccy={ccy} />
        </div>
      )}
    </>
  );
}

/* ------------------------------------------------------------------ pricing build-up */

const FTP_SENTENCE_KEYS = new Set([
  "source", "curveKey", "curveJurisdiction", "currency", "facilityType", "contractualMonths", "behaviouralMonths",
  "behaviourType", "baseCurveRate", "liquidityPremiumBpsPerYear", "liquidityPremium", "ftp", "reason",
]);

/** FtpService's `source` → words ("FTP_CURVE" → "the FTP curve master"). */
const FTP_SOURCE: Record<string, string> = { FTP_CURVE: "the FTP curve master", FLAT_FALLBACK: "the flat fallback rate" };
const ftpSource = (src: string) => FTP_SOURCE[src] ?? humanizeKey(src);

/**
 * The FtpService breakdown as one sentence:
 * "7.70% = 7.60% base rate on the INR curve (INR) + 0.10% liquidity premium (2 bps a year over 60
 * behavioural months; contractual 60 months, contractual behaviour; facility type X) · source FTP curve".
 * Keys the sentence does not cover are listed after it (ValueView), so nothing is dropped.
 */
export function FtpSentence({ ftp }: { ftp: unknown }) {
  if (ftp == null || ftp === "") return <span className="muted">—</span>;
  if (typeof ftp !== "object" || Array.isArray(ftp)) {
    return typeof ftp === "number" ? <span className="num">{ratioPct(ftp)}</span> : <ValueView value={ftp} />;
  }
  const f = ftp as Record<string, unknown>;
  const s = (k: string) => (f[k] == null || f[k] === "" ? "" : String(f[k]));
  const source = s("source");
  const rest = Object.fromEntries(Object.entries(f).filter(([k, v]) => !FTP_SENTENCE_KEYS.has(k) && v != null && v !== ""));
  let sentence: string;
  if (source === "FLAT_FALLBACK" || f.baseCurveRate == null) {
    sentence = `${ratioPct(f.ftp)} flat transfer price${s("reason") ? ` — ${s("reason")}` : ""}`
      + `${source ? ` · source ${ftpSource(source)}` : ""}.`;
  } else {
    const curve = [s("curveKey") && `the ${s("curveKey")} curve`, s("curveJurisdiction") && `(${s("curveJurisdiction")})`]
      .filter(Boolean).join(" ");
    const tenor = [
      f.liquidityPremiumBpsPerYear != null ? `${formatScalar(Number(f.liquidityPremiumBpsPerYear))} bps a year` : "",
      f.behaviouralMonths != null ? `over ${formatScalar(Number(f.behaviouralMonths))} behavioural months` : "",
    ].filter(Boolean).join(" ");
    const context = [
      f.contractualMonths != null ? `contractual ${formatScalar(Number(f.contractualMonths))} months` : "",
      s("behaviourType") ? `${humanize(s("behaviourType")).toLowerCase()} behaviour` : "",
      s("currency") ? `currency ${s("currency")}` : "",
      s("facilityType") ? `facility type ${s("facilityType")}` : "",
      s("reason"),
    ].filter(Boolean).join("; ");
    sentence = `${ratioPct(f.ftp)} = ${ratioPct(f.baseCurveRate)} base rate${curve ? ` on ${curve}` : ""}`
      + ` + ${ratioPct(f.liquidityPremium)} liquidity premium${tenor || context ? ` (${[tenor, context].filter(Boolean).join("; ")})` : ""}`
      + `${source ? ` · source ${ftpSource(source)}` : ""}.`;
  }
  return (
    <span>
      {sentence}
      {Object.keys(rest).length > 0 && <div className="mt-4"><ValueView value={rest} /></div>}
    </span>
  );
}

/** The PricingEngine breakdown as labelled rows (FTP as one sentence, the pricing pack as a chip). */
export function PricingBreakdownView({ breakdown, ccy }: { breakdown: Record<string, unknown> | null | undefined; ccy?: string }) {
  const entries = Object.entries(breakdown ?? {}).filter(([, v]) => v !== undefined);
  if (entries.length === 0) return <div className="muted">No pricing build-up recorded.</div>;
  return (
    <KeyValue keyPrefix="pricing-trace" items={entries.map(([k, v]): [ReactNode, ReactNode] => [
      <span title={k}>{k === "ftp" ? "FTP" : traceLabel(k)}</span>,
      k === "ftp" ? <FtpSentence ftp={v} /> : traceValue(k, v, ccy),
    ])} />
  );
}
