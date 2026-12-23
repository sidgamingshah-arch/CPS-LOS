/**
 * Theme T2 — the profit-rate workings of an Islamic deal, read from the price of record's `detail.islamic`.
 *
 * The profit rate IS the recommended rate of record: this panel quotes it once, under its governed label, and never
 * draws a second rate. The schedule figures are the engine's own, in the facility's currency at the currency's minor
 * units; a figure the engine could not work (a Musharaka's profit-sharing ratio, a tenor that is not a whole number of
 * periods) reads "Not stated", never 0.
 */
import { term } from "../nomenclature";
import { Card, DataTable, DeterministicBadge, KeyValue, Notice, type Col } from "../ui";

type IslamicFacility = {
  reference?: string | null; facilityType?: string | null; contract?: string; method?: string; currency?: string | null;
  minorUnits?: number | null; status?: string; reason?: string | null; notStated?: string[];
  profitSharingRatioSource?: { termId?: number; sourceDocumentId?: number; enteredBy?: string; confirmedBy?: string } | null;
  inputs?: Record<string, unknown>; figures?: Record<string, unknown>; workings?: string | null;
};
export type IslamicBlock = {
  contract?: string; nature?: string; rateLabel?: string; packCode?: string; packVersion?: number;
  profitRate?: number | null; profitRateBasis?: string; facilities?: IslamicFacility[]; deterministic?: boolean;
};

const FIGURE_LABELS: Record<string, string> = {
  installment: "Installment (each period)",
  totalProfit: "Total profit",
  deferredSalePrice: "Deferred sale price",
  rental: "Rental (each period)",
  residualValue: "Residual value (balloon)",
  totalRentals: "Total rentals",
  profitSharingRatio: "Profit-sharing ratio",
};

const METHOD_LABELS: Record<string, string> = {
  DEFERRED_SALE_ANNUITY: "Deferred sale, level installments",
  LEASE_RENTAL_ANNUITY: "Lease, level rentals with a residual balloon",
  EXPECTED_PROFIT_RATE: "Partnership, expected profit rate",
};

/** A stated amount in its own currency at the currency's minor units; anything else is Not stated. */
export function statedAmount(v: unknown, ccy?: string | null, minor?: number | null): string {
  if (v === null || v === undefined || v === "") return "Not stated";
  const n = Number(v);
  if (!Number.isFinite(n)) return "Not stated";
  const dp = typeof minor === "number" && minor >= 0 ? minor : 2;
  const s = n.toLocaleString("en-US", { minimumFractionDigits: dp, maximumFractionDigits: dp });
  return ccy ? `${s} ${ccy}` : s;
}

function percent(v: unknown): string {
  const n = Number(v);
  return v === null || v === undefined || !Number.isFinite(n) ? "Not stated" : `${(n * 100).toFixed(2)}%`;
}

/** T6: a Musharaka's confirmed profit-sharing ratio ({bank, customer}) as text; anything else is Not stated. */
export function ratioText(v: unknown): string {
  if (!v || typeof v !== "object") return "Not stated";
  const r = v as { bank?: unknown; customer?: unknown };
  const b = percent(r.bank), c = percent(r.customer);
  return b === "Not stated" || c === "Not stated" ? "Not stated" : `Bank ${b} · Customer ${c}`;
}

type FigureRow = { key: string; facility: string; label: string; value: string };

export function IslamicContractPanel({ block }: { block: IslamicBlock | null | undefined }) {
  if (!block) return null;
  const facilities = block.facilities ?? [];
  const rows: FigureRow[] = [];
  facilities.forEach((f, i) => {
    const name = f.reference || f.facilityType || `Facility ${i + 1}`;
    Object.entries(f.figures ?? {}).forEach(([k, v]) => {
      rows.push({
        key: `${i}-${k}`, facility: name, label: FIGURE_LABELS[k] ?? k,
        value: k === "profitSharingRatio" ? ratioText(v) : statedAmount(v, f.currency, f.minorUnits),
      });
    });
  });
  const cols: Col<FigureRow>[] = [
    { key: "facility", header: "Facility", render: (r) => <span className="ref">{r.facility}</span> },
    { key: "label", header: "Figure" },
    { key: "value", header: "Amount", render: (r) => (r.value === "Not stated" ? <span className="muted">Not stated</span> : r.value) },
  ];
  return (
    <Card title={`Islamic contract · ${block.contract ?? "Not stated"}`}
      sub="The profit-rate workings of the price of record. The profit rate is the recommended rate itself; no second rate is computed."
      right={<DeterministicBadge />}>
      <div data-islamic-panel="">
        <KeyValue keyPrefix="islamic" items={[
          [term("Recommended profit rate"), percent(block.profitRate)],
          ["Contract", `${block.contract ?? "Not stated"}${block.nature ? ` (${block.nature.toLowerCase()})` : ""}`],
          ["Pricing pack", block.packCode ? `${block.packCode} v${block.packVersion ?? "?"}` : "Not stated"],
        ]} />
        {facilities.map((f, i) => (
          <div key={`m-${i}`} className="muted small">
            {(f.reference || f.facilityType || `Facility ${i + 1}`)}: {METHOD_LABELS[f.method ?? ""] ?? f.method ?? "Not stated"}
            {f.workings ? ` — ${f.workings}` : ""}
          </div>
        ))}
        {facilities.filter((f) => f.profitSharingRatioSource).map((f, i) => (
          <div key={`src-${i}`} className="muted small" data-ratio-source="">
            {`${f.reference || f.facilityType || `Facility ${i + 1}`}: profit-sharing ratio from document #${
              f.profitSharingRatioSource?.sourceDocumentId ?? "?"}, entered by ${f.profitSharingRatioSource?.enteredBy ?? "Not stated"
            }, confirmed by ${f.profitSharingRatioSource?.confirmedBy ?? "Not stated"}`}
          </div>
        ))}
        {facilities.filter((f) => f.status === "NOT_STATED" && f.reason).map((f, i) => (
          <Notice key={`ns-${i}`} kind="info" title="Not stated">{f.reason}</Notice>
        ))}
        {rows.length > 0 && <DataTable id="islamic-schedule" minimal rows={rows} columns={cols} rowKey={(r) => r.key} />}
      </div>
    </Card>
  );
}
