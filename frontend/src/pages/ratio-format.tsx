/**
 * Financial-ratio labels and units — ONE explicit table, shared by Financial Spreading's ratio table, the Deal
 * Workspace spreading card, Commentary sources and the Company Rating rollup, so the same ratio never reads
 * "0.20" on one screen and "20.0%" on another.
 *
 * FIGURE POLICY: a unit is shown only when the source declares it. The table below IS the declaration for
 * the ratios the platform itself computes — helix-common StandardRatios.KEYS (origination's ratio engine,
 * the same units as decision-service FiguresPackageService.ratioUnit) plus origination's cross-period
 * trends (REVENUE_GROWTH / EBITDA_GROWTH / DEBT_GROWTH):
 *   - a FRACTION reads as a percentage ("0.2" → "20.0%"): the margins, return on equity, CFO-to-debt, cash
 *     conversion, FCF-to-debt and the growth trends;
 *   - a MULTIPLE reads with "x" ("2.04" → "2.04x"): leverage, coverage, DSCR / CFO DSCR, current ratio,
 *     gearing.
 * Every other code — a FINANCIAL_TEMPLATE extraRatio (it carries only key / label / formula: "Stock cover
 * (months)", "CRAR (%)", "Asset turnover (x)") or a code this table does not know — declares NO unit and
 * shows its plain number (statement-lines plainNumber) under its own label, which states the unit. A unit
 * is never inferred from a code's suffix or prefix: that guess turned a months figure into "6.08x".
 */
import type { ReactNode } from "react";
import { DataTable, formatScalar, humanizeKey, type Col } from "../ui";
import { exactFigure, plainNumber } from "./statement-lines";

/** How a standard ratio reads: a fraction (shown as %) or a multiple (shown with "x"). */
export type RatioUnit = "fraction" | "multiple";

/** The standard ratio set + trends: code → label and declared unit. */
export const STANDARD_RATIOS: Readonly<Record<string, { label: string; unit: RatioUnit }>> = {
  EBITDA_MARGIN: { label: "EBITDA margin", unit: "fraction" },
  NET_MARGIN: { label: "Net margin", unit: "fraction" },
  GROSS_LEVERAGE: { label: "Gross leverage", unit: "multiple" },
  NET_LEVERAGE: { label: "Net leverage", unit: "multiple" },
  INTEREST_COVERAGE: { label: "Interest coverage", unit: "multiple" },
  DSCR: { label: "DSCR", unit: "multiple" },
  CURRENT_RATIO: { label: "Current ratio", unit: "multiple" },
  GEARING: { label: "Gearing", unit: "multiple" },
  RETURN_ON_EQUITY: { label: "Return on equity", unit: "fraction" },
  CFO_DSCR: { label: "CFO DSCR", unit: "multiple" },
  CFO_TO_DEBT: { label: "CFO to debt", unit: "fraction" },
  CASH_CONVERSION: { label: "Cash conversion", unit: "fraction" },
  FCF_TO_DEBT: { label: "FCF to debt", unit: "fraction" },
  // origination OriginationService.trends — period-on-period growth, a fraction
  REVENUE_GROWTH: { label: "Revenue growth", unit: "fraction" },
  EBITDA_GROWTH: { label: "EBITDA growth", unit: "fraction" },
  DEBT_GROWTH: { label: "Debt growth", unit: "fraction" },
};

const std = (code: string) =>
  Object.prototype.hasOwnProperty.call(STANDARD_RATIOS, String(code)) ? STANDARD_RATIOS[String(code)] : undefined;

/** True for a code the table declares (a standard ratio or trend). */
export function ratioIsStandard(code: string): boolean {
  return std(code) !== undefined;
}

/** The declared unit of a ratio code, or null when the source declares none (a template ratio). */
export function ratioUnit(code: string): RatioUnit | null {
  return std(code)?.unit ?? null;
}

/**
 * The ratio's label: the table's for a standard code (a standard code wins a collision, as the engine's
 * precedence does); else the template's own label when the caller has it; else the humanised code.
 */
export function ratioLabel(code: string, templateLabel?: string | null): string {
  return std(code)?.label ?? (templateLabel ? String(templateLabel) : humanizeKey(code));
}

/** The ratio's value: "20.0%" for a declared fraction, "2.04x" for a declared multiple, else the plain number. */
export function ratioValue(code: string, v: unknown): string {
  const n = typeof v === "number" ? v : typeof v === "string" && v.trim() !== "" ? Number(v) : NaN;
  if (!Number.isFinite(n)) return formatScalar(v);
  const unit = ratioUnit(code);
  if (unit === "fraction") return `${(n * 100).toFixed(1)}%`;
  if (unit === "multiple") return `${n.toFixed(2)}x`;
  return plainNumber(n);
}

/** The value as a cell: the formatted figure, the exact stored value in its title. */
export function RatioFigure({ code, v }: { code: string; v: unknown }) {
  return <span className="num" title={exactFigure(v)}>{ratioValue(code, v)}</span>;
}

type RatioRow = { code: string; value: unknown };

/**
 * A ratios map ({EBITDA_MARGIN: 0.18, GROSS_LEVERAGE: 1.889, …}) as a small two-column table. `labels`
 * carries the template's own label per template ratio key when the caller has the template.
 */
export function RatioTable({ ratios, id, empty, labels }: {
  ratios: unknown; id: string; empty?: ReactNode; labels?: Record<string, string>;
}) {
  const rows: RatioRow[] = ratios && typeof ratios === "object" && !Array.isArray(ratios)
    ? Object.entries(ratios as Record<string, unknown>).filter(([, v]) => v !== undefined).map(([code, value]) => ({ code, value }))
    : [];
  if (rows.length === 0) return <>{empty ?? <span className="muted">No ratios.</span>}</>;
  const cols: Col<RatioRow>[] = [
    { key: "code", header: "Ratio", value: (r) => ratioLabel(r.code, labels?.[r.code]),
      render: (r) => <span title={r.code}>{ratioLabel(r.code, labels?.[r.code])}</span> },
    {
      key: "value", header: "Value", align: "right", nowrap: true,
      value: (r) => (typeof r.value === "number" ? r.value : String(r.value ?? "")),
      render: (r) => <RatioFigure code={r.code} v={r.value} />,
    },
  ];
  return <DataTable minimal id={id} columns={cols} rows={rows} rowKey={(r) => r.code} />;
}
