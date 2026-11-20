import { useEffect, useMemo, useState } from "react";
import { bankingAsr, fmt } from "../api";
import { useApp } from "../app-context";
import {
  Button, Card, CodeSelect, type Col, DataTable, DatePicker, DeterministicBadge, EmptyState, ErrorState, Field, GovFlow,
  HumanBadge, KeyValue, LoadingState, Modal, Notice, PageHeader, ProvenanceBadge, RefusalNotice, RequireDeal, Select,
  Stat, StatGrid, StatusChip, Tabs, useAction, useAsync, useDeals, useFocus, type AsyncResult,
} from "../ui";

/**
 * Banking ASR (Account Statement Review) — account-conduct analysis captured during origination
 * (CLoM R1-10). An analyst captures a counterparty's banking-arrangement monthly statement lines;
 * the service computes conduct metrics DETERMINISTICALLY (average balance, peak/avg utilisation,
 * credit/debit summations, cheque returns, min/max). An OPTIONAL advisory narrative is drafted at
 * the AI boundary and never mutates a metric. A named human confirms the review. The ASR never
 * writes to a limit, exposure, rating or price.
 */

type LineRow = {
  monthLabel: string;
  openingBalance: string; closingBalance: string;
  totalCredit: string; totalDebit: string;
  peakBalance: string; minBalanceInMonth: string;
  drawn: string;
  chequeReturnsInward: string; chequeReturnsOutward: string;
  transactionCount: string;
};

const emptyLine = (label: string): LineRow => ({
  monthLabel: label, openingBalance: "", closingBalance: "", totalCredit: "", totalDebit: "",
  peakBalance: "", minBalanceInMonth: "", drawn: "", chequeReturnsInward: "", chequeReturnsOutward: "",
  transactionCount: "",
});

/**
 * Whether a model drafted the advisory summary, from the API's OWN flag. The record carries no
 * such flag today (only `summaryModel`, a name — which must not be read as a provenance claim), so
 * this is undefined → PROVENANCE NOT STATED until the backend exposes it.
 */
function summaryDraftedFlag(a: any): boolean | undefined {
  if (typeof a?.summaryLlmDrafted === "boolean") return a.summaryLlmDrafted;
  if (typeof a?.llmDrafted === "boolean") return a.llmDrafted;
  return undefined;
}

type Sel = { asrRef: string; applicationRef?: string };

/** The inbox ("All open", contract §2.4) lists the reviews a human still has to confirm. */
const isOpenAsr = (r: any) => r?.status !== "CONFIRMED";

/** A period bound as stored: an ISO date renders as a date; a legacy "YYYY-MM" month stays as typed. */
const periodText = (v?: string | null) => (!v ? "" : /^\d{4}-\d{2}-\d{2}/.test(v) ? fmt.date(v) : v);

export default function BankingAsr() {
  const ctx = useApp();
  const [tab, setTab] = useState<"deal" | "all">("deal");
  const [sel, setSel] = useState<Sel | null>(null);
  const [showCreate, setShowCreate] = useState(false);
  const [listTick, setListTick] = useState(0);

  // focus=asr:<ref> (a finding or the inbox): select it; its deal becomes the active deal once read.
  useFocus("asr", (v) => setSel({ asrRef: v }));
  // A deal switched in the Deal picker drops a selection that belongs to another deal.
  useEffect(() => {
    if (sel?.applicationRef && ctx.ref && sel.applicationRef !== ctx.ref) setSel(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ctx.ref]);

  const pick = (r: any) => {
    if (r.applicationRef && r.applicationRef !== ctx.ref) ctx.setDeal(r.applicationRef);
    setSel({ asrRef: r.asrRef, applicationRef: r.applicationRef });
  };
  const resolved = (asrRef: string, applicationRef: string) => {
    if (applicationRef && applicationRef !== ctx.ref) ctx.setDeal(applicationRef);
    setSel((s) => (s && s.asrRef === asrRef ? { asrRef, applicationRef } : s));
  };
  const reloadLists = () => setListTick((t) => t + 1);
  const inbox = useAsync(() => bankingAsr.list(), [listTick]);
  const openCount = inbox.data ? inbox.data.filter(isOpenAsr).length : null;

  return (
    <div className="grid">
      <PageHeader lanes={["ai", "human", "det"]} context="deal"
        actions={<Button onClick={() => setShowCreate(true)}>+ New ASR</Button>} />

      <Tabs active={tab} onChange={(k) => setTab(k as "deal" | "all")}
        tabs={[{ key: "deal", label: "This deal" }, { key: "all", label: `All open${openCount != null ? ` (${openCount})` : ""}` }]} />

      {tab === "deal" ? (
        <RequireDeal sub="Choose a deal in the Deal picker above to list its account statement reviews, or open the All open tab.">
          {(ref) => <AsrList key={`${ref}:${listTick}`} applicationRef={ref} selected={sel?.asrRef} onPick={pick} autoSelect={!sel}
            onNew={() => setShowCreate(true)} />}
        </RequireDeal>
      ) : (
        <AsrList key={`all:${listTick}`} inbox={inbox} selected={sel?.asrRef} onPick={pick} onNew={() => setShowCreate(true)} />
      )}

      {sel && <AsrDetail key={sel.asrRef} asrRef={sel.asrRef} onResolved={resolved} onChange={reloadLists} />}

      {showCreate && (
        <CreateAsrModal defaultRef={ctx.ref}
          onClose={() => setShowCreate(false)}
          onDone={(a) => { setShowCreate(false); reloadLists(); setTab("deal"); pick(a); }} />
      )}
    </div>
  );
}

function AsrList({ applicationRef, inbox, selected, onPick, autoSelect, onNew }: {
  applicationRef?: string; selected?: string; onPick: (r: any) => void; autoSelect?: boolean; onNew: () => void;
  /** The book-wide read (All open): its open reviews are listed; no read of its own. */
  inbox?: AsyncResult<any[]>;
}) {
  const own = useAsync(() => (inbox ? Promise.resolve([] as any[]) : bankingAsr.list(applicationRef)), [applicationRef, !!inbox]);
  const list = inbox ?? own;
  const rows: any[] = useMemo(() => (inbox ? (list.data ?? []).filter(isOpenAsr) : list.data ?? []), [inbox, list.data]);
  // The deal's single record auto-selects (contract §2.4).
  useEffect(() => {
    if (applicationRef && autoSelect && rows.length === 1) onPick(rows[0]);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [list.data]);

  const cols: Col<any>[] = [
    { key: "asrRef", header: "ASR", nowrap: true, render: (r) => <span className="ref">{r.asrRef}</span> },
    ...(applicationRef ? [] : [{ key: "applicationRef", header: "Deal", nowrap: true, render: (r: any) => <span className="ref">{r.applicationRef}</span> } as Col<any>]),
    { key: "bankName", header: "Bank" },
    { key: "period", header: "Period", nowrap: true, render: (r) => [r.periodFrom, r.periodTo].filter(Boolean).map((d: string) => periodText(d)).join(" → ") || "—", value: (r) => r.periodFrom ?? "" },
    { key: "averageBankBalance", header: "Average balance", align: "right", nowrap: true, render: (r) => fmt.money(r.averageBankBalance, r.currency), value: (r) => r.averageBankBalance ?? 0 },
    { key: "status", header: "Status", render: (r) => <StatusChip status={r.status} />, value: (r) => r.status ?? "" },
  ];

  if (list.error && !list.data) return <ErrorState what="banking ASRs" error={list.error} status={list.errorStatus} onRetry={list.reload} />;
  return (
    <Card>
      <DataTable id={applicationRef ? "banking-asr-deal" : "banking-asr-all"} columns={cols} rows={rows} rowKey={(r) => r.asrRef}
        loading={list.loading && !list.data} onRowClick={onPick}
        rowClassName={(r) => (r.asrRef === selected ? "is-selected" : undefined)}
        empty={<EmptyState glyph="◳" title={applicationRef ? `No banking ASR on ${applicationRef} yet` : inbox ? "No open banking ASR" : "No banking ASR yet"}
          sub="Capture the monthly statement lines with + New ASR; the conduct metrics are computed on save and a named human confirms the review."
          action={<Button size="sm" onClick={onNew}>+ New ASR</Button>} />} />
    </Card>
  );
}

function CreateAsrModal({ defaultRef, onClose, onDone }: { defaultRef?: string; onClose: () => void; onDone: (a: any) => void }) {
  const ctx = useApp();
  const { run, busy } = useAction();
  const { deals } = useDeals();
  const [applicationRef, setApplicationRef] = useState(defaultRef ?? "");
  const deal = deals.find((d) => d.reference === applicationRef);
  const [bankName, setBankName] = useState("");
  const [accountNoMasked, setAccountNoMasked] = useState("");
  const [currency, setCurrency] = useState("");
  const [sanctionedLimit, setSanctionedLimit] = useState("");
  const [periodFrom, setPeriodFrom] = useState("");
  const [periodTo, setPeriodTo] = useState("");
  const [lines, setLines] = useState<LineRow[]>([emptyLine("M1"), emptyLine("M2"), emptyLine("M3")]);
  const [err, setErr] = useState<Record<string, string>>({});

  // The deal's currency is the default (contract §7.3); the analyst may change it.
  useEffect(() => { if (!currency && deal?.currency) setCurrency(deal.currency); }, [deal?.currency]); // eslint-disable-line react-hooks/exhaustive-deps

  const setLine = (i: number, patch: Partial<LineRow>) => setLines((ls) => ls.map((l, idx) => (idx === i ? { ...l, ...patch } : l)));
  const addLine = () => setLines((ls) => [...ls, emptyLine(`M${ls.length + 1}`)]);
  const removeLine = (i: number) => setLines((ls) => ls.filter((_, idx) => idx !== i));
  const num = (v: string) => (v.trim() === "" ? 0 : Number(v.replace(/[, ]/g, "")));

  const submit = async () => {
    const e: Record<string, string> = {};
    if (!applicationRef) e.deal = "Select the deal the statements belong to";
    if (!bankName.trim()) e.bank = "Bank name is required";
    if (!currency) e.currency = "Select the account currency";
    if (sanctionedLimit.trim() && !(num(sanctionedLimit) >= 0)) e.limit = "Enter an amount";
    if (periodFrom && periodTo && periodTo < periodFrom) e.periodTo = "The period ends before it starts";
    if (lines.length === 0) e.lines = "At least one monthly line is required";
    else if (lines.some((l) => !l.monthLabel.trim())) e.lines = "Every line needs a month label";
    else if (lines.some((l) => Object.entries(l).some(([k, v]) => k !== "monthLabel" && v.trim() !== "" && !Number.isFinite(num(v))))) e.lines = "Line figures must be numbers";
    setErr(e);
    if (Object.keys(e).length) return;
    const a = await run(() => bankingAsr.create({
      applicationRef, bankName: bankName.trim(), accountNoMasked: accountNoMasked.trim(), currency,
      sanctionedLimit: num(sanctionedLimit), periodFrom: periodFrom || undefined, periodTo: periodTo || undefined,
      lines: lines.map((l) => ({
        monthLabel: l.monthLabel.trim(),
        openingBalance: num(l.openingBalance), closingBalance: num(l.closingBalance),
        totalCredit: num(l.totalCredit), totalDebit: num(l.totalDebit),
        peakBalance: num(l.peakBalance), minBalanceInMonth: num(l.minBalanceInMonth),
        drawn: num(l.drawn),
        chequeReturnsInward: num(l.chequeReturnsInward), chequeReturnsOutward: num(l.chequeReturnsOutward),
        transactionCount: Math.trunc(num(l.transactionCount)),
      })),
    }, ctx.actor), { success: (x: any) => `ASR ${x.asrRef} computed (DRAFT)` });
    if (a) onDone(a);
  };

  return (
    <Modal wide title="+ New ASR" sub="Metrics are computed deterministically on save; a named human then confirms the review."
      onClose={onClose}
      footer={<>
        <Button kind="subtle" onClick={onClose}>Cancel</Button>
        <Button busy={busy} onClick={submit}>Compute ASR</Button>
      </>}>
      <div className="form-grid">
        <Field label="Deal" required hint="The deal the statements belong to" error={err.deal ?? null}>
          <Select value={applicationRef} onChange={setApplicationRef} placeholder="Select a deal" autoSingle={false}
            options={deals.map((d: any) => ({ code: d.reference, label: `${d.reference} · ${d.counterpartyName} · ${d.status}` }))} />
        </Field>
        <Field label="Bank" required error={err.bank ?? null}>
          <input value={bankName} onChange={(e) => setBankName(e.target.value)} />
        </Field>
        <Field label="Account (masked)">
          <input value={accountNoMasked} onChange={(e) => setAccountNoMasked(e.target.value)} placeholder="e.g. XXXXXX1234" />
        </Field>
        <Field label="Currency" required error={err.currency ?? null}>
          <CodeSelect domain="CURRENCY" value={currency} onChange={setCurrency} placeholder="Select…" applyMasterDefault={false} />
        </Field>
        <Field label={`Sanctioned limit${currency ? ` (${currency})` : ""}`} hint="Utilisation is drawn ÷ this limit" error={err.limit ?? null}>
          <input value={sanctionedLimit} onChange={(e) => setSanctionedLimit(e.target.value)} inputMode="decimal" />
        </Field>
        <Field label="Period from" hint="First day of the first month">
          <DatePicker value={periodFrom} onChange={setPeriodFrom} max={periodTo || undefined} ariaLabel="Period from" />
        </Field>
        <Field label="Period to" hint="Last day of the last month" error={err.periodTo ?? null}>
          <DatePicker value={periodTo} onChange={setPeriodTo} min={periodFrom || undefined} ariaLabel="Period to" />
        </Field>
      </div>

      <div className="asr-lines-head">
        <strong>Monthly conduct lines</strong>
        <Button kind="ghost" size="sm" onClick={addLine}>+ Add month</Button>
      </div>
      {err.lines && <Notice kind="err">{err.lines}</Notice>}
      <div className="asr-lines">
        {lines.map((l, i) => (
          <div className="asr-line" key={i}>
            <div className="asr-line-top">
              <input className="asr-month" value={l.monthLabel} aria-label={`Month ${i + 1} label`}
                onChange={(e) => setLine(i, { monthLabel: e.target.value })} placeholder="Month" />
              {lines.length > 1 && <Button kind="danger" size="sm" onClick={() => removeLine(i)}>Remove</Button>}
            </div>
            <div className="asr-line-grid">
              <label>Opening<input value={l.openingBalance} onChange={(e) => setLine(i, { openingBalance: e.target.value })} inputMode="decimal" /></label>
              <label>Closing<input value={l.closingBalance} onChange={(e) => setLine(i, { closingBalance: e.target.value })} inputMode="decimal" /></label>
              <label>Credits<input value={l.totalCredit} onChange={(e) => setLine(i, { totalCredit: e.target.value })} inputMode="decimal" /></label>
              <label>Debits<input value={l.totalDebit} onChange={(e) => setLine(i, { totalDebit: e.target.value })} inputMode="decimal" /></label>
              <label>Peak bal<input value={l.peakBalance} onChange={(e) => setLine(i, { peakBalance: e.target.value })} inputMode="decimal" /></label>
              <label>Min bal<input value={l.minBalanceInMonth} onChange={(e) => setLine(i, { minBalanceInMonth: e.target.value })} inputMode="decimal" /></label>
              <label>Drawn<input value={l.drawn} onChange={(e) => setLine(i, { drawn: e.target.value })} inputMode="decimal" /></label>
              <label>Chq in<input value={l.chequeReturnsInward} onChange={(e) => setLine(i, { chequeReturnsInward: e.target.value })} inputMode="numeric" /></label>
              <label>Chq out<input value={l.chequeReturnsOutward} onChange={(e) => setLine(i, { chequeReturnsOutward: e.target.value })} inputMode="numeric" /></label>
              <label>Txns<input value={l.transactionCount} onChange={(e) => setLine(i, { transactionCount: e.target.value })} inputMode="numeric" /></label>
            </div>
          </div>
        ))}
      </div>
    </Modal>
  );
}

function AsrDetail({ asrRef, onResolved, onChange }: {
  asrRef: string; onResolved: (asrRef: string, applicationRef: string) => void; onChange: () => void;
}) {
  const ctx = useApp();
  const { run, busy, refusal, refusalKind } = useAction();
  const view = useAsync(() => bankingAsr.get(asrRef), [asrRef]);
  const a = view.data;
  useEffect(() => { if (a?.applicationRef) onResolved(asrRef, a.applicationRef); }, [a?.applicationRef]); // eslint-disable-line react-hooks/exhaustive-deps

  if (view.loading && !a) return <LoadingState label={`Loading ${asrRef}`} />;
  if (!a) {
    if (view.errorStatus === 404) return <Notice kind="warn">Record {asrRef} not found.</Notice>;
    return <ErrorState what={`banking ASR ${asrRef}`} error={view.error ?? "Not found"} status={view.errorStatus} onRetry={view.reload} />;
  }
  const st: string = a.status;
  const ccy: string = a.currency || "";
  const drafted = summaryDraftedFlag(a);
  const refresh = () => { view.reload(); onChange(); };

  const draftSummary = () => run(() => bankingAsr.summary(asrRef, ctx.actor), { success: "Advisory summary drafted", reload: refresh });
  const confirm = () => run((input) => bankingAsr.confirm(asrRef, String(input?.note ?? "").trim() || undefined, ctx.actor), {
    confirm: {
      title: `Confirm banking ASR ${asrRef}?`, confirmLabel: "Confirm review",
      body: "Confirming records your named accountability for this reviewed conduct record. The metrics and summary are unchanged by it.",
      fields: [{ name: "note", label: "Note (optional)", kind: "textarea" }],
    },
    success: "ASR confirmed", reload: refresh,
  });

  const lineCols: Col<any>[] = [
    { key: "monthLabel", header: "Month" },
    { key: "openingBalance", header: "Opening", align: "right", nowrap: true, render: (l) => fmt.money(l.openingBalance, ccy), value: (l) => l.openingBalance ?? 0 },
    { key: "closingBalance", header: "Closing", align: "right", nowrap: true, render: (l) => fmt.money(l.closingBalance, ccy), value: (l) => l.closingBalance ?? 0 },
    { key: "totalCredit", header: "Credits", align: "right", nowrap: true, render: (l) => fmt.money(l.totalCredit, ccy), value: (l) => l.totalCredit ?? 0 },
    { key: "totalDebit", header: "Debits", align: "right", nowrap: true, render: (l) => fmt.money(l.totalDebit, ccy), value: (l) => l.totalDebit ?? 0 },
    { key: "utilisationPct", header: "Utilisation", align: "right", render: (l) => fmt.pct(l.utilisationPct), value: (l) => l.utilisationPct ?? 0 },
    { key: "chequeReturns", header: "Cheque returns", align: "right", render: (l) => fmt.num(l.chequeReturns, 0), value: (l) => l.chequeReturns ?? 0 },
  ];

  return (
    <>
      <Card title={`Banking ASR · ${a.asrRef}`}
        sub={`${a.bankName}${a.accountNoMasked ? ` · ${a.accountNoMasked}` : ""} · deal ${a.applicationRef}`}
        right={<span className="row gap-6"><DeterministicBadge label="DETERMINISTIC METRICS" /><StatusChip status={st} /></span>}>
        <p className="muted small">
          These figures are computed deterministically from the monthly lines. The ASR never changes a limit, exposure, rating or price.
        </p>
        <StatGrid>
          <Stat label="Average bank balance" value={fmt.money(a.averageBankBalance, ccy)} title={fmt.moneyFull(a.averageBankBalance, ccy)} />
          <Stat label="Avg utilisation" value={fmt.pct(a.avgUtilisationPct)} />
          <Stat label="Peak utilisation" value={fmt.pct(a.peakUtilisationPct)} />
          <Stat label="Total credits" value={fmt.money(a.totalCredits, ccy)} title={fmt.moneyFull(a.totalCredits, ccy)} />
          <Stat label="Total debits" value={fmt.money(a.totalDebits, ccy)} title={fmt.moneyFull(a.totalDebits, ccy)} />
          <Stat label="Credit summation (monthly avg)" value={fmt.money(a.creditSummationMonthlyAvg, ccy)} />
          <Stat label="Cheque returns in" value={fmt.num(a.chequeReturnsInward, 0)} />
          <Stat label="Cheque returns out" value={fmt.num(a.chequeReturnsOutward, 0)} />
          <Stat label="Minimum balance" value={fmt.money(a.minBalance, ccy)} />
          <Stat label="Maximum balance" value={fmt.money(a.maxBalance, ccy)} />
          <Stat label="Transactions" value={fmt.num(a.transactionCount, 0)} />
          <Stat label="Sanctioned limit" value={fmt.money(a.sanctionedLimit, ccy)} title={fmt.moneyFull(a.sanctionedLimit, ccy)} />
        </StatGrid>
      </Card>

      <Card title="Monthly conduct" right={<DeterministicBadge />}>
        <DataTable minimal id={`asr-lines-${asrRef}`} columns={lineCols} rows={a.lines || []} rowKey={(l) => String(l.id)} />
      </Card>

      <Card title="Advisory summary"
        sub="Optional narrative — advisory and human-confirmed; it never changes a metric."
        right={a.advisorySummary ? <ProvenanceBadge modelDrafted={drafted} /> : undefined}>
        <GovFlow modelDrafted={drafted} ai="SUMMARY DRAFTED" aiLabel="AI DRAFTS SUMMARY" engineLabel="TEMPLATE DRAFTS SUMMARY"
          human="HUMAN CONFIRMS REVIEW" note="the deterministic metrics above are never changed by the narrative" />
        {a.advisorySummary
          ? <p className="asr-summary mt-8">{a.advisorySummary}</p>
          : <p className="muted mt-8">No summary drafted yet.</p>}
        {a.advisorySummary && a.summaryModel && (
          <KeyValue keyPrefix="asr-sum" items={[["Summary engine (as recorded)", <span key="m" className="mono">{a.summaryModel}</span>]]} />
        )}
        {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} />}
        <div className="row mt-8">
          {st !== "CONFIRMED" && (
            <Button kind="ghost" busy={busy} onClick={draftSummary}>{a.advisorySummary ? "Redraft summary" : "Draft advisory summary"}</Button>
          )}
          {st === "DRAFT" && <Button busy={busy} onClick={confirm}>Confirm review</Button>}
          {st === "CONFIRMED" && (
            <span className="asr-confirmed"><HumanBadge label="HUMAN CONFIRMS" /> Confirmed by {a.confirmedBy}{a.confirmedAt ? ` · ${fmt.dateTime(a.confirmedAt)}` : ""}</span>
          )}
        </div>
      </Card>
    </>
  );
}
