/**
 * Financial-ratio labels and units, the same rule the figures package uses server-side
 * (decision-service FiguresPackageService.ratioUnit / LABELS): a margin, a return, CFO-to-debt, cash
 * conversion and FCF-to-debt are FRACTIONS (read as %); every other standard ratio is a MULTIPLE
 * (read as "1.89x"). A growth / YoY trend is a fraction. A code this table does not name reads
 * through humanizeKey, so a new ratio is still labelled — never the raw SCREAMING_SNAKE key alone.
 */
import type { ReactNode } from "react";
import { DataTable, formatScalar, humanizeKey, type Col } from "../ui";

const LABELS: Record<string, string> = {
  NET_LEVERAGE: "Net leverage", GROSS_LEVERAGE: "Gross leverage", INTEREST_COVERAGE: "Interest coverage",
  DSCR: "DSCR", CFO_DSCR: "CFO DSCR", CURRENT_RATIO: "Current ratio", GEARING: "Gearing",
  ASSET_TURNOVER: "Asset turnover", EBITDA_MARGIN: "EBITDA margin", NET_MARGIN: "Net margin",
  RETURN_ON_EQUITY: "Return on equity", CFO_TO_DEBT: "CFO to debt", CASH_CONVERSION: "Cash conversion",
  FCF_TO_DEBT: "FCF to debt", REVENUE_GROWTH: "Revenue growth", EBITDA_GROWTH: "EBITDA growth",
  DEBT_GROWTH: "Debt growth",
};

/** The ratio's label ("EBITDA_MARGIN" → "EBITDA margin"). */
export function ratioLabel(code: string): string {
  return LABELS[code] ?? LABELS[String(code).toUpperCase()] ?? humanizeKey(code);
}

/** True when the ratio is a fraction read as a percentage. */
export function ratioIsFraction(code: string): boolean {
  const k = String(code).toUpperCase();
  return k.endsWith("_MARGIN") || k.startsWith("RETURN_ON_") || k === "CFO_TO_DEBT" || k === "CASH_CONVERSION"
    || k === "FCF_TO_DEBT" || k.endsWith("_GROWTH") || k.endsWith("_YOY") || k === "ROE" || k === "ROA";
}

/** The ratio's value: "18.0%" for a fraction, "1.89x" for a multiple; a non-number as written. */
export function ratioValue(code: string, v: unknown): string {
  const n = typeof v === "number" ? v : typeof v === "string" && v.trim() !== "" ? Number(v) : NaN;
  if (!Number.isFinite(n)) return formatScalar(v);
  return ratioIsFraction(code) ? `${(n * 100).toFixed(1)}%` : `${n.toFixed(2)}x`;
}

type RatioRow = { code: string; value: unknown };

/** A ratios map ({EBITDA_MARGIN: 0.18, GROSS_LEVERAGE: 1.889, …}) as a small two-column table. */
export function RatioTable({ ratios, id, empty }: { ratios: unknown; id: string; empty?: ReactNode }) {
  const rows: RatioRow[] = ratios && typeof ratios === "object" && !Array.isArray(ratios)
    ? Object.entries(ratios as Record<string, unknown>).filter(([, v]) => v !== undefined).map(([code, value]) => ({ code, value }))
    : [];
  if (rows.length === 0) return <>{empty ?? <span className="muted">No ratios.</span>}</>;
  const cols: Col<RatioRow>[] = [
    { key: "code", header: "Ratio", value: (r) => ratioLabel(r.code), render: (r) => <span title={r.code}>{ratioLabel(r.code)}</span> },
    {
      key: "value", header: "Value", align: "right", nowrap: true,
      value: (r) => (typeof r.value === "number" ? r.value : String(r.value ?? "")),
      render: (r) => <span className="num" title={String(r.value ?? "")}>{ratioValue(r.code, r.value)}</span>,
    },
  ];
  return <DataTable minimal id={id} columns={cols} rows={rows} rowKey={(r) => r.code} />;
}
