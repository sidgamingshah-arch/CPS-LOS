/**
 * RepaymentSimulator — a what-if repayment schedule (Theme Q A1). Not a routed screen: it is mounted in Pricing Lab
 * and inside the Deal Workspace's Servicing card.
 *
 * The figures are the decision-service schedule engine's own (`GET /decision/api/servicing/simulate`), computed on
 * the server; this screen does no arithmetic. Every input states where it came from (entered, the facility of record,
 * the benchmark, the price of record …) as the server reports it. A simulation records nothing and is never a schedule
 * of record; the print page is the server's standalone page.
 */
import { useState } from "react";
import { printing, servicing } from "../api";
import { useApp } from "../app-context";
import {
  Button, Card, type Col, DataTable, DatePicker, DeterministicBadge, Field, Fold, KeyValue, Notice, RefusalNotice, Select, useAction,
  useAsync,
} from "../ui";

const METHODS = [
  { code: "EMI", label: "Equal instalment (EMI)" },
  { code: "EQUAL_PRINCIPAL", label: "Equal principal" },
  { code: "BULLET", label: "Bullet (principal at maturity)" },
];
const FREQUENCIES = [
  { code: "MONTHLY", label: "Monthly" },
  { code: "QUARTERLY", label: "Quarterly" },
];

/** Where each input came from, in words (the server's source codes). */
export const SOURCE_TEXT: Record<string, string> = {
  ENTERED: "Entered",
  FACILITY: "Facility of record",
  BENCHMARK: "Benchmark + spread",
  PRICING_OF_RECORD: "Price of record",
  FACILITY_INDICATIVE: "Facility's indicative rate",
  DEFAULT_NONE: "Default",
  DEFAULT_ONE_PERIOD: "Default",
};

const INPUT_LABEL: Record<string, string> = {
  principal: "Principal", currency: "Currency", annualRate: "Annual rate", tenorMonths: "Tenor (months)",
  method: "Method", frequency: "Frequency", moratoriumMonths: "Moratorium (months)", firstDueDate: "First due date",
};

type Form = {
  principal: string; currency: string; annualRate: string; tenorMonths: string; method: string; frequency: string;
  moratoriumMonths: string; firstDueDate: string;
};
const EMPTY: Form = {
  principal: "", currency: "", annualRate: "", tenorMonths: "", method: "EMI", frequency: "MONTHLY",
  moratoriumMonths: "", firstDueDate: "",
};

/** A schedule figure exactly as the engine rounded it (to the currency's minor units), never re-scaled. */
export const amt = (v: any, ccy: string) =>
  v == null || v === "" || Number.isNaN(Number(v)) ? "Not stated"
    : `${ccy ? ccy + " " : ""}${Number(v).toLocaleString("en-US", { minimumFractionDigits: 0, maximumFractionDigits: 8 })}`;

/** The schedule rows table, shared with the Servicing card. */
export function scheduleColumns(ccy: string): Col<any>[] {
  return [
    { key: "n", header: "#" },
    { key: "dueDate", header: "Due date" },
    { key: "opening", header: "Opening balance", render: (r) => amt((r.opening), ccy) },
    { key: "principal", header: "Principal", render: (r) => amt((r.principal), ccy) },
    { key: "interest", header: "Interest", render: (r) => amt((r.interest), ccy) },
    { key: "payment", header: "Payment", render: (r) => amt((r.payment), ccy) },
    { key: "closing", header: "Closing balance", render: (r) => amt((r.closing), ccy) },
  ];
}

export function RepaymentSimulator({ dealRef, facilities }: {
  /** When given, blank inputs are filled from this deal's facility of record (the server says which). */
  dealRef?: string | null; facilities?: any[];
}) {
  const { actor, notify } = useApp();
  const act = useAction();
  const [form, setForm] = useState<Form>(EMPTY);
  const [facilityRef, setFacilityRef] = useState("");
  const [result, setResult] = useState<any | null>(null);
  const set = (k: keyof Form, v: string) => setForm((f) => ({ ...f, [k]: v }));

  const params = (): Record<string, string | undefined> => {
    const p: Record<string, string | undefined> = {};
    for (const [k, v] of Object.entries(form)) if (v.trim()) p[k] = v.trim();
    if (dealRef && facilityRef) { p.applicationReference = dealRef; p.facilityRef = facilityRef; }
    return p;
  };
  const facs = (facilities ?? []).filter((f) => f?.reference);
  const block = !dealRef || !facilityRef
    ? (!form.principal.trim() || !form.currency.trim() || !form.tenorMonths.trim() || !form.annualRate.trim()
        ? "Enter principal, currency, tenor and annual rate — or choose a facility to fill them from its record"
        : null)
    : null;

  // The print page is the simulation ON SCREEN: it reuses the parameters that produced it, not the form as edited since.
  const [shown, setShown] = useState<Record<string, string | undefined> | null>(null);
  const run = () => {
    const p = params();
    return act.run(() => servicing.simulate(p), { onDone: (r: any) => { setResult(r); setShown(p); } });
  };
  const print = async () => {
    if (!shown) return;
    try {
      printing.openHtmlWindow(await servicing.simulatePrintHtml(shown, actor), notify);
    } catch (e: any) {
      notify(e?.message ?? String(e), true);
    }
  };

  // The simulator answers flat: the schedule's rows and totals sit beside its label and inputs.
  const s = result && Array.isArray(result.rows) ? result : null;
  const ccy = String(s?.currency ?? "");
  const inputs = Object.entries((result?.inputs ?? {}) as Record<string, any>);

  return (
    <div className="stack" data-servicing-simulator>
      <Notice kind="info">
        A simulation only — it records nothing and is not a schedule of record. The figures are the schedule engine's
        own; a blank input is filled from the facility of record where one is chosen, and the source of each is shown.
      </Notice>
      {act.refusal && <RefusalNotice message={act.refusal} kind={act.refusalKind ?? undefined} />}
      <div className="grid-3">
        {facs.length > 0 && (
          <Field label="Facility" hint="Optional: fills blank inputs from this facility of record">
            <Select value={facilityRef} onChange={setFacilityRef} placeholder="None — enter every input" autoSingle={false}
              options={facs.map((f) => ({ code: String(f.reference), label: `${f.reference} · ${f.facilityType ?? ""}`.trim() }))} />
          </Field>
        )}
        <Field label="Principal">
          <input inputMode="decimal" value={form.principal} onChange={(e) => set("principal", e.target.value)} />
        </Field>
        <Field label="Currency" hint="ISO code, e.g. INR">
          <input value={form.currency} onChange={(e) => set("currency", e.target.value.toUpperCase())} maxLength={3} />
        </Field>
        <Field label="Annual rate" hint="A fraction, e.g. 0.095 for 9.5%">
          <input inputMode="decimal" value={form.annualRate} onChange={(e) => set("annualRate", e.target.value)} />
        </Field>
        <Field label="Tenor (months)">
          <input inputMode="numeric" value={form.tenorMonths} onChange={(e) => set("tenorMonths", e.target.value)} />
        </Field>
        <Field label="Method">
          <Select value={form.method} onChange={(v) => set("method", v)} autoSingle={false} options={METHODS} />
        </Field>
        <Field label="Frequency">
          <Select value={form.frequency} onChange={(v) => set("frequency", v)} autoSingle={false} options={FREQUENCIES} />
        </Field>
        <Field label="Moratorium (months)" hint="Interest only; none when blank">
          <input inputMode="numeric" value={form.moratoriumMonths} onChange={(e) => set("moratoriumMonths", e.target.value)} />
        </Field>
        <Field label="First due date" hint="yyyy-mm-dd; one period from today when blank">
          <DatePicker value={form.firstDueDate} onChange={(v) => set("firstDueDate", v)} ariaLabel="First due date" />
        </Field>
      </div>
      <div className="row">
        <Button disabled={!!block || act.busy} title={block ?? undefined} onClick={run}>Simulate</Button>
        {block && <span className="muted">{block}</span>}
      </div>
      {s && (
        <Card title="Simulated schedule" sub="A simulation — not a schedule of record"
          right={<DeterministicBadge label={String(result.label ?? "DETERMINISTIC · SIMULATION")} />}>
          <KeyValue items={[
            ...inputs.map(([k, v]) => [INPUT_LABEL[k] ?? k,
              <span key={k}>{String(v?.value ?? "")} <span className="muted">· {SOURCE_TEXT[v?.source] ?? v?.source}{v?.note ? ` (${v.note})` : ""}</span></span>,
            ] as [string, any]),
            ["Total principal", amt((s.totalPrincipal), ccy)],
            ["Total interest", amt((s.totalInterest), ccy)],
            ["Total payment", amt((s.totalPayment), ccy)],
            ["Engine", String(s.engineVersion ?? "")],
          ]} />
          <DataTable id="servicing-simulation-rows" minimal rows={s.rows ?? []} columns={scheduleColumns(ccy)} rowKey={(r) => String(r.n)} />
          <div className="row"><Button kind="ghost" onClick={print}>Print / PDF</Button></div>
        </Card>
      )}
    </div>
  );
}

/** The simulator folded away, for Pricing Lab (one mount line there). */
export function RepaymentSimulatorFold({ dealRef }: { dealRef?: string | null }) {
  // The deal's facilities of record, so a blank input can be filled from one (the server says which input came from it).
  const fq = useAsync<any>(() => (dealRef ? servicing.status(dealRef) : Promise.resolve(null)), [dealRef]);
  const facilities = ((fq.data?.facilities ?? []) as any[])
    .map((f) => ({ reference: f.facilityRef, facilityType: f.facilityType }));
  return (
    <Fold label="Repayment simulator" id="pricing-repayment-simulator">
      <RepaymentSimulator dealRef={dealRef} facilities={facilities} />
    </Fold>
  );
}
