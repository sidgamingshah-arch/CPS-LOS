/**
 * Quick decision (BDB H.7) — the INDICATIVE automated-decision quote.
 *
 * A person who may quote (auto-decision-quote: RM, RM head, credit officer, head of credit) enters a few facts about a
 * prospective deal and reads what the dual-signed AUTO_DECISION_POLICY in force would do with them: INDICATIVE_APPROVE,
 * INDICATIVE_DECLINE or REFER, every rule and cap result, the evidence a real deal would still have to show (each one
 * TO_BE_EVIDENCED, never entered) and the scheme's standard conditions.
 *
 * Governance (contract §3.8): the quote is DETERMINISTIC · POLICY — the same evaluator the route runs, no model — and it
 * is NOT a decision: it is recorded append-only for the person who asked, writes no decision, assessment, outbox row or
 * notice, and the route of a real deal also counts the obligor's other live exposure and the evidence of record. No AI
 * badge is shown. The print page is escaped server-side and carries its own nonce CSP (printing.openHtmlWindow).
 */
import { useState } from "react";
import { autoDecisionQuote, config, fmt, printing, type AutoDecisionQuoteBody } from "../api";
import { useApp } from "../app-context";
import { useCodes } from "../code-values";
import { ratioIsStandard, ratioLabel, ratioUnit } from "./ratio-format";
import {
  Button, Card, type Col, DataTable, DeterministicBadge, EmptyState, Field, KeyValue, Notice, PageHeader,
  RefusalNotice, Select, StatusChip, useAction, useAsync,
} from "../ui";

const opts = (vals: { code: string; label: string }[]) => vals.map((v) => ({ code: v.code, label: v.label || v.code }));

/** The quote's outcome in words beside its chip. */
const OUTCOME_TEXT: Record<string, string> = {
  INDICATIVE_APPROVE: "The policy would approve these facts, once every evidence item below is shown on a deal of record",
  INDICATIVE_DECLINE: "The policy would decline these facts",
  REFER: "People would decide — the policy does not decide these facts",
};

type Form = {
  jurisdiction: string; scheme: string; segment: string; currency: string; amount: string; facilityType: string;
  sector: string; tenorMonths: string; collateralValue: string; secured: string; collateralType: string; grade: string;
  pd: string;
};
const EMPTY: Form = {
  jurisdiction: "", scheme: "", segment: "", currency: "", amount: "", facilityType: "", sector: "", tenorMonths: "",
  collateralValue: "", secured: "", collateralType: "", grade: "", pd: "",
};

/** Whether the deal is secured: entered or not (never assumed). */
const SECURED_OPTIONS = [{ code: "true", label: "Secured" }, { code: "false", label: "Unsecured" }];

/** How a standard ratio is entered: the unit its shared table declares (ratio-format), as a plain number. */
const ratioHint = (code: string) => {
  const unit = ratioUnit(code);
  return unit === "fraction" ? "A fraction, e.g. 0.2 for 20%" : unit === "multiple" ? "A multiple, e.g. 2.5" : undefined;
};

const num = (s: string) => (s.trim() === "" ? undefined : Number(s));
const badNum = (s: string, label: string, positive = true) => {
  if (s.trim() === "") return null;
  const n = Number(s);
  return !Number.isFinite(n) || (positive ? n <= 0 : n < 0) ? `${label} must be a number${positive ? " above 0" : ""}` : null;
};

export default function AutoDecisionQuote() {
  const { actor, notify } = useApp();
  const [form, setForm] = useState<Form>(EMPTY);
  const set = (k: keyof Form, v: string) => setForm((f) => ({ ...f, [k]: v }));
  const [ratios, setRatios] = useState<Record<string, string>>({});
  const [result, setResult] = useState<any>(null);
  const jurs = useAsync<any[]>(() => config.jurisdictions(), []);
  const ctx = useAsync<any>(() => (form.jurisdiction ? autoDecisionQuote.context(form.jurisdiction) : Promise.resolve(null)),
    [form.jurisdiction]);
  const mine = useAsync<any[]>(() => (actor ? autoDecisionQuote.mine(actor) : Promise.resolve([])), [actor]);
  const segments = useCodes("SEGMENT");
  const currencies = useCodes("CURRENCY");
  const facilityTypes = useCodes("FACILITY_TYPE");
  const sectors = useCodes("SECTOR");
  const grades = useCodes("GRADE_SCALE");
  const collateralTypes = useCodes("COLLATERAL_TYPE");
  const act = useAction();

  const schemes: any[] = ctx.data?.schemes ?? [];
  const pack = ctx.data?.pack;
  // The ratios a quote takes are the server's own list (helix-common StandardRatios.KEYS), labelled by the shared table.
  const ratioKeys: string[] = ((ctx.data?.facts?.ratios ?? []) as unknown[]).map(String).filter(ratioIsStandard);
  const enteredRatios = ratioKeys.filter((k) => (ratios[k] ?? "").trim() !== "");
  const ratioErr = (k: string) => {
    const v = (ratios[k] ?? "").trim();
    return v !== "" && !Number.isFinite(Number(v)) ? `${ratioLabel(k)} must be a number` : null;
  };
  const errs = {
    amount: badNum(form.amount, "The amount"),
    tenorMonths: badNum(form.tenorMonths, "The tenor"),
    collateralValue: badNum(form.collateralValue, "The collateral value", false),
    pd: form.pd.trim() !== "" && !(Number(form.pd) >= 0 && Number(form.pd) <= 1) ? "The PD is a probability between 0 and 1" : null,
    ratios: enteredRatios.map(ratioErr).find(Boolean) ?? null,
  };
  const missing = ["jurisdiction", "scheme", "segment", "currency", "amount"].filter((k) => !form[k as keyof Form].trim());
  const block = !actor ? "Sign in as a named person first"
    : missing.length ? `Enter ${missing.join(", ")}`
    : Object.values(errs).find(Boolean) ?? null;

  const submit = () => {
    const body: AutoDecisionQuoteBody = {
      jurisdiction: form.jurisdiction, scheme: form.scheme, segment: form.segment, currency: form.currency,
      amount: Number(form.amount),
      ...(form.facilityType ? { facilityType: form.facilityType } : {}),
      ...(form.sector ? { sector: form.sector } : {}),
      ...(num(form.tenorMonths) != null ? { tenorMonths: num(form.tenorMonths) } : {}),
      ...(num(form.collateralValue) != null ? { collateralValue: num(form.collateralValue) } : {}),
      ...(form.secured ? { secured: form.secured === "true" } : {}),
      ...(form.collateralType ? { collateralType: form.collateralType } : {}),
      ...(enteredRatios.length ? { ratios: Object.fromEntries(enteredRatios.map((k) => [k, Number(ratios[k])])) } : {}),
      ...(form.grade || form.pd ? { rating: { ...(form.grade ? { grade: form.grade } : {}), ...(num(form.pd) != null ? { pd: num(form.pd) } : {}) } } : {}),
    };
    act.run(() => autoDecisionQuote.quote(body, actor), {
      success: "Indicative quote recorded (not a decision)",
      onDone: (q: any) => { setResult(q); mine.reload(); },
    });
  };

  const print = async (id: number) => {
    try {
      printing.openHtmlWindow(await autoDecisionQuote.printHtml(id, actor), notify);
    } catch (e: any) {
      notify(`The print page could not be read: ${e?.message ?? "unknown error"}`, true);
    }
  };

  const r = result?.result ?? {};
  const ruleCols: Col<any>[] = [
    { key: "list", header: "Kind", render: (x) => ({ declineWhen: "Decline rule", approveWhen: "Approval condition", approveCaps: "Approval cap" } as Record<string, string>)[x.list] ?? x.list },
    { key: "label", header: "Rule", render: (x) => x.label || x.id },
    { key: "status", header: "Result", render: (x) => <StatusChip status={x.status} /> },
    { key: "detail", header: "Detail" },
    { key: "reasonCode", header: "Reason code", render: (x) => x.reasonCode || <span className="muted">—</span> },
  ];
  const evCols: Col<any>[] = [
    { key: "item", header: "Evidence item" },
    { key: "status", header: "Status", render: (x) => <StatusChip status={String(x.status ?? "TO_BE_EVIDENCED")} label={x.status && x.status !== "TO_BE_EVIDENCED" ? undefined : "To be evidenced"} tone="warn" /> },
  ];
  const mineCols: Col<any>[] = [
    { key: "reference", header: "Quote", render: (x) => <span className="ref">{x.reference}</span> },
    { key: "createdAt", header: "When", render: (x) => fmt.dateTime(x.createdAt) },
    { key: "schemeCode", header: "Scheme" },
    { key: "outcome", header: "Indicative outcome", render: (x) => <StatusChip status={x.outcome} /> },
    { key: "packCode", header: "Policy", render: (x) => (x.packCode ? `${x.packCode} v${x.packVersion} (${x.packMode})` : <span className="muted">No policy in force</span>) },
    { key: "print", header: "Print", csv: false, sortable: false, filterable: false, render: (x) => <Button kind="ghost" onClick={() => print(x.id)}>Print / PDF</Button> },
  ];

  return (
    <div className="stack">
      <PageHeader lanes={["det"]} />
      <Notice kind="info">
        Indicative — not a decision. This reads what the automated-decision policy would do with the facts you enter. It
        records the quote for you only; it decides nothing and writes nothing to a deal.
      </Notice>
      <Card title="Facts" sub="Every figure is entered by you; none is a fact of record. Evidence (KYC, screening, the confirmed spread and rating, the price of record …) is never entered here: a real deal shows it."
        right={<DeterministicBadge label="DETERMINISTIC · POLICY" />}>
        {act.refusal && <RefusalNotice message={act.refusal} kind={act.refusalKind ?? undefined} rule="A PERSON WHO MAY QUOTE" />}
        <div className="grid-3">
          <Field label="Jurisdiction" required error={jurs.error ? `Jurisdictions unavailable — ${jurs.error}` : undefined}>
            <Select value={form.jurisdiction} onChange={(v) => { set("jurisdiction", v); set("scheme", ""); }} placeholder="Choose…"
              autoSingle={false} options={(jurs.data ?? []).map((j: any) => ({ code: String(j.code), label: `${j.code} · ${j.name ?? ""}`.trim() }))} />
          </Field>
          <Field label="Scheme" required
            hint={!form.jurisdiction ? "Choose a jurisdiction first" : ctx.error ? undefined : !pack ? "No dual-signed policy is in force: every quote refers to people" : undefined}
            error={ctx.error ? `The policy in force cannot be read — ${ctx.error}` : undefined}>
            {form.jurisdiction && !ctx.loading && !ctx.error && schemes.length === 0
              ? <input value={form.scheme} onChange={(e) => set("scheme", e.target.value)} placeholder="Scheme code" />
              : <Select value={form.scheme} onChange={(v) => set("scheme", v)} placeholder="Choose…" autoSingle={false}
                  options={schemes.map((s) => ({ code: String(s.code), label: `${s.code}${s.label ? ` · ${s.label}` : ""}${s.suspended ? " (suspended)" : ""}` }))} />}
          </Field>
          <Field label="Segment" required>
            <Select value={form.segment} onChange={(v) => set("segment", v)} placeholder="Choose…" autoSingle={false} options={opts(segments)} />
          </Field>
          <Field label="Currency" required>
            <Select value={form.currency} onChange={(v) => set("currency", v)} placeholder="Choose…" autoSingle={false} options={opts(currencies)} />
          </Field>
          <Field label="Amount" required error={errs.amount} hint="This request only; a route also counts the obligor's other live exposure">
            <input inputMode="decimal" value={form.amount} onChange={(e) => set("amount", e.target.value)} />
          </Field>
          <Field label="Facility type">
            <Select value={form.facilityType} onChange={(v) => set("facilityType", v)} placeholder="Not entered" autoSingle={false} options={opts(facilityTypes)} />
          </Field>
          <Field label="Sector">
            <Select value={form.sector} onChange={(v) => set("sector", v)} placeholder="Not entered" autoSingle={false} options={opts(sectors)} />
          </Field>
          <Field label="Tenor (months)" error={errs.tenorMonths}>
            <input inputMode="numeric" value={form.tenorMonths} onChange={(e) => set("tenorMonths", e.target.value)} />
          </Field>
          <Field label="Collateral value" error={errs.collateralValue}>
            <input inputMode="decimal" value={form.collateralValue} onChange={(e) => set("collateralValue", e.target.value)} />
          </Field>
          <Field label="Assumed grade">
            <Select value={form.grade} onChange={(v) => set("grade", v)} placeholder="Not entered" autoSingle={false} options={opts(grades)} />
          </Field>
          <Field label="Assumed PD" error={errs.pd} hint="A probability, e.g. 0.012; a fact not entered is NOT_EVALUATED, never 0">
            <input inputMode="decimal" value={form.pd} onChange={(e) => set("pd", e.target.value)} />
          </Field>
          <Field label="Secured">
            <Select value={form.secured} onChange={(v) => set("secured", v)} placeholder="Not entered" autoSingle={false} options={SECURED_OPTIONS} />
          </Field>
          <Field label="Collateral type">
            <Select value={form.collateralType} onChange={(v) => set("collateralType", v)} placeholder="Not entered" autoSingle={false} options={opts(collateralTypes)} />
          </Field>
        </div>
        {ratioKeys.length > 0 && (
          <>
            <p className="muted">Ratios (optional): the standard ratios only. A ratio not entered is NOT_EVALUATED, never 0.</p>
            <div className="grid-3">
              {ratioKeys.map((k) => (
                <Field key={k} label={ratioLabel(k)} hint={ratioHint(k)} error={ratioErr(k) ?? undefined}>
                  <input inputMode="decimal" value={ratios[k] ?? ""} onChange={(e) => setRatios((r) => ({ ...r, [k]: e.target.value }))} />
                </Field>
              ))}
            </div>
          </>
        )}
        <div className="row">
          <Button disabled={!!block || act.busy} title={block ?? undefined} onClick={submit}>Get indicative quote</Button>
          {block && <span className="muted">{block}</span>}
        </div>
      </Card>

      {result && (
        <Card title={`Indicative quote ${result.reference}`} sub="Indicative — not a decision"
          right={<DeterministicBadge label={result.packCode ? `DETERMINISTIC · POLICY ${result.packCode} v${result.packVersion}` : "DETERMINISTIC · POLICY"} />}>
          <KeyValue items={[
            ["Indicative outcome", <span key="o"><StatusChip status={result.outcome} /> {OUTCOME_TEXT[result.outcome] ?? ""}</span>],
            ["Policy", result.packCode ? `${result.packCode} v${result.packVersion} (${result.packMode})` : <span className="muted">No policy in force</span>],
            ["Reasons", (r.reasons ?? []).length ? (r.reasons as string[]).join("; ") : <span className="muted">None</span>],
            ...((r.customerTexts ?? []).length ? [["What the applicant would be told", (r.customerTexts as string[]).join(" ")] as [string, string]] : []),
            ...((r.standardConditions ?? []).length ? [["Standard conditions", (r.standardConditions as any[]).map((c) => c.title).join("; ")] as [string, string]] : []),
            ...((r.checkedAtRoute ?? []).length ? [["Checked only when a real deal is routed", (r.checkedAtRoute as string[]).join("; ")] as [string, string]] : []),
            ["Amount", r.amountNote],
            ["Fingerprint", <span key="f" className="ref">{result.fingerprint}</span>],
          ]} />
          <DataTable id="auto-quote-rules" minimal rows={r.ruleResults ?? []} columns={ruleCols}
            rowKey={(x) => `${x.list}-${x.id}`} />
          {(r.evidence ?? []).length > 0 && (
            <DataTable id="auto-quote-evidence" minimal rows={r.evidence} columns={evCols} rowKey={(x) => x.item} />
          )}
          <div className="row"><Button kind="ghost" onClick={() => print(result.id)}>Print / PDF</Button></div>
        </Card>
      )}

      <Card title="My recent quotes" sub="Only your own quotes are listed; nobody else can read them.">
        {mine.error ? <Notice kind="warn">Your quotes cannot be read: {mine.error}</Notice>
          : (mine.data ?? []).length === 0 ? <EmptyState title="No quotes yet" sub="A quote you ask for is listed here." />
          : <DataTable id="auto-quote-mine" rows={mine.data ?? []} columns={mineCols} rowKey={(x) => String(x.id)} />}
      </Card>
    </div>
  );
}
