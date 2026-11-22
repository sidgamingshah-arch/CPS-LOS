/**
 * Statement-line figures: THE FIGURE POLICY for spread and financials lines. Financial Spreading, the Deal
 * Workspace spreading card and the Company Rating rollup's Financials all read their lines through this
 * file, so one line never carries two different units on two screens.
 *
 * "Deterministic figures throughout" means a figure shown with an invented unit is a wrong figure. So a
 * unit is shown ONLY when the source declares it:
 *  (a) the canonical chart of accounts — helix-common CanonicalChart INPUT_LINES + DERIVED_LINES +
 *      CASH_FLOW_LINES, the built-in taxonomy every spread starts from — is MONEY: fmt.money in the shown
 *      currency, the exact figure in a title;
 *  (b) every OTHER line — a FINANCIAL_TEMPLATE extraInputLine / extraDerivedLine, which carries only key /
 *      label / formula, or any key this list does not name — declares NO unit: its plain number (en-US
 *      grouping, ≤ 2 dp, a small value to 3 significant digits, the exact figure in a title) under its own
 *      label, which states the unit ("Inventory days", "Capacity utilisation (%)", "Guarded DSCR").
 *      Never money, never "x", never ×100.
 * The unit is NOT read off a key suffix, a label word or a formula: that guess is how the canonical
 * "Revenue / Turnover" line became a "4500000000.00x" multiple, "Stock cover (weeks)" became "26.07x", a
 * covenant flag became "₹0" and a day count "₹91". Ratios follow the same rule through ratio-format.tsx.
 */
import { fmt } from "../api";

/** helix-common CanonicalChart.INPUT_LINES — always spread, all money. */
export const CANONICAL_INPUT_LINES = [
  "REVENUE", "COGS", "OPERATING_EXPENSES", "DEPRECIATION", "INTEREST_EXPENSE", "TAX",
  "TOTAL_ASSETS", "CURRENT_ASSETS", "CASH", "CURRENT_LIABILITIES",
  "SHORT_TERM_DEBT", "LONG_TERM_DEBT", "CURRENT_PORTION_LTD", "NET_WORTH", "CFO",
] as const;
/** helix-common CanonicalChart.DERIVED_LINES — engine-computed, all money. */
export const CANONICAL_DERIVED_LINES = [
  "GROSS_PROFIT", "EBITDA", "EBIT", "PBT", "PAT", "TOTAL_DEBT", "WORKING_CAPITAL", "DEBT_SERVICE",
] as const;
/** helix-common CanonicalChart.CASH_FLOW_LINES — the indirect-method cash-flow statement, all money. */
export const CANONICAL_CASH_FLOW_LINES = [
  "WC_CHANGE", "CFO_INDIRECT", "CAPEX", "CFI", "CFF", "FREE_CASH_FLOW", "NET_CHANGE_IN_CASH", "CF_UNEXPLAINED",
] as const;
const CANONICAL: ReadonlySet<string> = new Set<string>([
  ...CANONICAL_INPUT_LINES, ...CANONICAL_DERIVED_LINES, ...CANONICAL_CASH_FLOW_LINES,
]);

/** True for a canonical chart-of-accounts line (money by declaration). */
export function isCanonicalLine(key: string): boolean {
  return CANONICAL.has(String(key ?? ""));
}

const toNumber = (v: unknown): number =>
  typeof v === "number" ? v : typeof v === "string" && v.trim() !== "" ? Number(v) : NaN;

/**
 * A number whose source declares no unit: en-US grouping, at most 2 dp when |v| ≥ 1, else 3 significant
 * digits (0.833, 0.00045) — never a currency, "%", "x" or ×100. Not a number → "—".
 */
export function plainNumber(v: unknown): string {
  const n = toNumber(v);
  if (!Number.isFinite(n)) return "—";
  if (n === 0) return "0";
  return Math.abs(n) >= 1
    ? n.toLocaleString("en-US", { maximumFractionDigits: 2 })
    : n.toLocaleString("en-US", { maximumSignificantDigits: 3 });
}

/** The exact stored figure ("26.071428571428573"), for a title beside a rounded one. */
export function exactFigure(v: unknown): string {
  const n = toNumber(v);
  return Number.isFinite(n) ? String(n) : String(v ?? "");
}

/** One line's figure under the policy: the text, whether a unit was declared, and the exact-figure title. */
export type LineFigure = { text: string; unit: "money" | "none"; title: string };

/** A statement line's figure: canonical → money in `ccy`; anything else → its plain number. */
export function lineFigure(key: string, v: unknown, ccy?: string | null): LineFigure {
  const n = toNumber(v);
  if (!Number.isFinite(n)) return { text: "—", unit: isCanonicalLine(key) ? "money" : "none", title: "" };
  if (isCanonicalLine(key)) {
    return { text: fmt.money(n, ccy ?? ""), unit: "money", title: fmt.moneyFull(n, ccy ?? "").trim() };
  }
  return { text: plainNumber(n), unit: "none", title: `${exactFigure(n)} · the source declares no unit for this line` };
}

/** A line's EXACT figure (an override dialog): money for a canonical line, else the grouped number, no unit. */
export function exactLineFigure(key: string, v: unknown, ccy?: string | null): string {
  const n = toNumber(v);
  if (!Number.isFinite(n)) return "—";
  return isCanonicalLine(key) ? fmt.moneyFull(n, ccy ?? "").trim() : n.toLocaleString("en-US", { maximumFractionDigits: 6 });
}
