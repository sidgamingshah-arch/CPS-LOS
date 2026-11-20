import { useMemo, useState } from "react";
import { escrow, fmt, origination } from "../api";
import { useApp } from "../app-context";
import {
  AsyncState, Button, Card, CodeSelect, type Col, DataTable, DatePicker, DegradedNotice, DeterministicBadge, EmptyState,
  EntityPicker, ErrorState, Field, KeyValue, LoadingState, Modal, NavLink, Notice, PageHeader, RefusalNotice, Select, Stat,
  StatGrid, StatusChip, type Tone, useAction, useAsync, useCounterparty, useFocus,
} from "../ui";
import { SubjectPicker, SubjectRef, type SubjectType, useContextSubject } from "./monitor-subject";

/**
 * Escrow monitoring — a record / monitoring surface (post-disbursement). Accounts host
 * append-only versioned budget lines and category-tagged transactions; the budget-vs-actual read
 * is DETERMINISTIC (sum of tagged transactions vs the active budget line), banded by the
 * server from the VALIDATION_PARAMETER thresholds it reports. It never moves an authoritative
 * ECL / exposure / limit figure.
 */

// ui-contract: allow raw-vocab — no CODE_VALUE domain ESCROW_SUBJECT (the escrow API stores OBLIGOR | FACILITY)
const ESCROW_SUBJECTS: SubjectType[] = [
  { code: "OBLIGOR", kind: "counterparty" },
  { code: "FACILITY", kind: "facility" },
];

// ui-contract: allow raw-vocab — no CODE_VALUE domain ESCROW_BUDGET_CATEGORY (backend follow-up: seed it); the account's own active categories are always offered too
const BUDGET_CATEGORIES = ["LAND", "CONSTRUCTION", "MATERIALS", "LABOUR", "APPROVALS", "MARKETING", "CONTINGENCY", "OTHER"];

// ui-contract: allow raw-vocab — no CODE_VALUE domain for the transaction direction (the escrow API takes DEBIT | CREDIT)
const DIRECTIONS = [{ code: "DEBIT", label: "Debit (spend)" }, { code: "CREDIT", label: "Credit (receipt)" }];

/**
 * The budget variance band is the server's GREEN / AMBER / RED, which the shared vocabulary does
 * not carry — tone override per contract §5 (a context-specific band, not a workflow status).
 */
const BAND_TONE: Record<string, Tone> = { GREEN: "ok", AMBER: "warn", RED: "bad" };
const Band = ({ band }: { band?: string | null }) => (band
  ? <StatusChip status={band} tone={BAND_TONE[band] ?? "neutral"} />
  : <span className="muted">—</span>);

const positive = (v: string) => {
  const n = Number(v);
  return v.trim() === "" ? "Enter an amount" : !Number.isFinite(n) || n <= 0 ? "Enter a positive amount" : null;
};

export default function Escrow() {
  const ctx = useApp();
  const { cpRef } = useCounterparty();
  const accounts = useAsync(() => escrow.list(), []);
  const facilities = useAsync(() => (ctx.ref ? origination.facilities(ctx.ref) : Promise.resolve([] as any[])), [ctx.ref]);
  const [pick, setPick] = useState<string | null>(null);
  const [showAll, setShowAll] = useState(false);
  const [showCreate, setShowCreate] = useState(false);
  useFocus("account", (id) => { setPick(id); setShowAll(true); });

  const all = (accounts.data ?? []) as any[];
  const scope = useMemo(() => [
    ctx.ref, cpRef, ...((facilities.data ?? []) as any[]).map((f) => f.reference),
  ].filter(Boolean) as string[], [ctx.ref, cpRef, facilities.data]);
  const rows = scope.length > 0 && !showAll ? all.filter((a) => scope.includes(a.subjectRef)) : all;
  const selected = pick ?? (rows.length === 1 ? rows[0].escrowRef : null);
  const items = rows.map((a) => ({
    id: String(a.escrowRef), label: String(a.purpose || a.escrowRef), sublabel: `${a.escrowRef} · ${a.subjectRef ?? "—"}`,
    meta: [a.currency, a.status].filter(Boolean).join(" · "),
  }));
  const scopeLabel = [ctx.ref, cpRef].filter(Boolean).join(" · ");

  return (
    <div className="grid">
      <PageHeader lanes={["det"]}
        context={
          <div className="stack">
            <EntityPicker label="Escrow account" items={items} value={selected} onChange={(id) => setPick(id)}
              loading={accounts.loading && all.length === 0} placeholder="Select an escrow account" />
            {scope.length > 0 && (
              <div className="row small muted">
                <span>{showAll ? `Showing all ${all.length} account(s)` : `Showing accounts for ${scopeLabel}`}</span>
                <Button kind="subtle" size="sm" onClick={() => setShowAll((v) => !v)}>{showAll ? "Show this context only" : "Show all"}</Button>
              </div>
            )}
          </div>
        }
        actions={<Button onClick={() => setShowCreate(true)}>+ New account</Button>} />

      {accounts.error ? (
        <ErrorState what="escrow accounts" error={accounts.error} status={accounts.errorStatus} onRetry={accounts.reload} />
      ) : selected ? (
        <AccountView key={selected} escrowRef={selected} />
      ) : accounts.loading ? (
        <LoadingState label="Loading escrow accounts" />
      ) : (
        <Card title="Escrow account">
          <EmptyState glyph="◴" title={rows.length ? "Select an escrow account" : scope.length && !showAll ? "No escrow account in this context" : "No escrow accounts yet"}
            sub={rows.length ? "Pick one in the Escrow account picker above." : "Open one with + New account."}
            action={<Button kind="ghost" onClick={() => setShowCreate(true)}>+ New account</Button>} />
        </Card>
      )}

      {showCreate && (
        <Modal title="Open an escrow account" sub="Escrow of record for a counterparty or facility; the opening balance is captured for context only."
          onClose={() => setShowCreate(false)}>
          <CreateAccount onDone={(ref) => { accounts.reload(); setPick(ref); setShowCreate(false); }} />
        </Modal>
      )}
    </div>
  );
}

function CreateAccount({ onDone }: { onDone: (ref: string) => void }) {
  const ctx = useApp();
  const act = useAction();
  const [subjectType, setSubjectType] = useState("OBLIGOR");
  const kind = ESCROW_SUBJECTS.find((t) => t.code === subjectType)?.kind;
  const [subjectPick, setSubjectPick] = useState<string | null>(null);
  const contextSubject = useContextSubject(kind);
  const subjectRef = subjectPick ?? contextSubject;
  const [purpose, setPurpose] = useState("");
  const [currency, setCurrency] = useState("");
  const [opening, setOpening] = useState("");
  const [tried, setTried] = useState(false);
  const openingN = Number(opening);
  const errors = {
    subject: subjectRef ? null : "Choose the subject this escrow belongs to",
    currency: currency ? null : "Choose the account currency",
    opening: opening.trim() === "" ? null : !Number.isFinite(openingN) || openingN < 0 ? "Enter zero or a positive amount" : null,
  };

  const create = () => {
    setTried(true);
    if (errors.subject || errors.currency || errors.opening) return;
    act.run(() => escrow.create({
      subjectType, subjectRef, purpose: purpose.trim() || undefined, currency,
      openingBalance: opening.trim() === "" ? undefined : openingN,
    }, ctx.actor), {
      success: (a: any) => `Escrow ${a.escrowRef} opened`,
      onDone: (a: any) => { if (a?.escrowRef) onDone(a.escrowRef); },
    });
  };

  return (
    <div className="stack">
      {act.refusal && <RefusalNotice message={act.refusal} />}
      <div className="form-grid">
        <SubjectPicker types={ESCROW_SUBJECTS} type={subjectType} onType={setSubjectType} value={subjectRef}
          onValue={setSubjectPick} error={tried ? errors.subject : null} />
        <Field label="Purpose" hint="e.g. RERA project escrow">
          <input value={purpose} onChange={(e) => setPurpose(e.target.value)} />
        </Field>
        <Field label="Currency" required error={tried ? errors.currency : null}>
          <CodeSelect domain="CURRENCY" value={currency} onChange={setCurrency} placeholder="Select a currency" applyMasterDefault={false} autoSingle={false} />
        </Field>
        <Field label="Opening balance" hint={currency ? `Optional, in ${currency} — context only` : "Optional — context only"} error={tried ? errors.opening : null}>
          <input inputMode="decimal" value={opening} onChange={(e) => setOpening(e.target.value)} />
        </Field>
      </div>
      <div className="row">
        <Button onClick={create} busy={act.busy}>Open account</Button>
      </div>
    </div>
  );
}

function AccountView({ escrowRef }: { escrowRef: string }) {
  const ctx = useApp();
  const view = useAsync(() => escrow.get(escrowRef), [escrowRef]);
  const summary = useAsync(() => escrow.budgetVsActual(escrowRef), [escrowRef]);
  const budgetHist = useAsync(() => escrow.budgetHistory(escrowRef), [escrowRef]);
  const reloadAll = () => { view.reload(); summary.reload(); budgetHist.reload(); };

  if (view.errorStatus === 404) return <Notice kind="warn">Record {escrowRef} not found.</Notice>;
  if (view.error) return <ErrorState what={`escrow account ${escrowRef}`} error={view.error} status={view.errorStatus} onRetry={view.reload} />;
  const v = view.data as any;
  if (!v) return <LoadingState label={`Loading ${escrowRef}`} />;
  const acct = v.account ?? {};
  const ccy = acct.currency ?? "";
  const activeLines = (v.activeBudgetLines ?? []) as any[];
  const isFacility = String(acct.subjectType ?? "").toUpperCase() === "FACILITY";

  const txnCols: Col<any>[] = [
    { key: "createdAt", header: "Posted", nowrap: true, render: (r) => fmt.dateTime(r.createdAt), value: (r) => r.createdAt ?? "" },
    { key: "valueDate", header: "Value date", nowrap: true, render: (r) => fmt.date(r.valueDate), value: (r) => r.valueDate ?? "" },
    { key: "direction", header: "Direction", nowrap: true, render: (r) => String(r.direction ?? "—") },
    { key: "taggedCategory", header: "Category", render: (r) => r.taggedCategory ?? <span className="muted">untagged</span> },
    { key: "amount", header: "Amount", align: "right", nowrap: true, render: (r) => fmt.money(r.amount, ccy), value: (r) => r.amount ?? 0 },
    { key: "memo", header: "Memo", render: (r) => r.memo ?? "—" },
    { key: "postedBy", header: "By", nowrap: true },
  ];
  const histCols: Col<any>[] = [
    { key: "category", header: "Category" },
    { key: "versionNo", header: "Version", align: "right", render: (l) => `v${l.versionNo}`, value: (l) => l.versionNo ?? 0 },
    { key: "budgetedAmount", header: "Budgeted", align: "right", nowrap: true, render: (l) => fmt.money(l.budgetedAmount, ccy), value: (l) => l.budgetedAmount ?? 0 },
    { key: "effectiveFrom", header: "Effective", nowrap: true, render: (l) => fmt.date(l.effectiveFrom), value: (l) => l.effectiveFrom ?? "" },
    { key: "active", header: "Active", render: (l) => <StatusChip status={l.active ? "ACTIVE" : "SUPERSEDED"} />, value: (l) => (l.active ? 1 : 0) },
    { key: "createdBy", header: "By", nowrap: true },
    { key: "createdAt", header: "When", nowrap: true, render: (l) => fmt.dateTime(l.createdAt), value: (l) => l.createdAt ?? "" },
  ];

  return (
    <>
      <Card title={`${acct.escrowRef} · ${acct.purpose || "escrow account"}`} right={<StatusChip status={acct.status} />}>
        <KeyValue items={[
          ["Subject", <SubjectRef key="s" type={acct.subjectType} id={acct.subjectRef} />],
          ["Currency", ccy || "—"],
          ["Opening balance", acct.openingBalance == null ? "—" : fmt.money(acct.openingBalance, ccy)],
          ["Opened by", `${acct.createdBy ?? "—"} · ${fmt.dateTime(acct.createdAt)}`],
          ["Open in", (
            <span key="o" className="row gap-6">
              {isFacility && <NavLink to="disbursement" kind="chip" opts={{ focus: `facility:${acct.subjectRef}` }}>Disbursement · CPs</NavLink>}
              {ctx.ref && <NavLink to="customer360" kind="chip" deal={ctx.ref}>Customer-360</NavLink>}
              {ctx.ref && <NavLink to="workspace" kind="chip" deal={ctx.ref}>Deal Workspace</NavLink>}
              {!isFacility && !ctx.ref && "—"}
            </span>
          )],
        ]} />
      </Card>

      <Card title="Budget vs actual"
        sub={summary.data ? `Bands from ${summary.data.thresholdSource} thresholds · amber ${summary.data.amberPct}% · red ${summary.data.redPct}% utilisation` : undefined}
        right={<DeterministicBadge label="DETERMINISTIC · MONITORING" />}>
        <AsyncState q={summary} what="the budget-vs-actual read" isEmpty={(s: any) => !s}>
          {(s: any) => (
            <div className="stack">
              <StatGrid>
                <Stat label="Total budgeted" value={fmt.money(s.totalBudgeted, s.currency ?? ccy)} />
                <Stat label="Total actual (spend)" value={fmt.money(s.totalActual, s.currency ?? ccy)} />
                <Stat label="Budget variance band" value={<Band band={s.overallRag} />} />
              </StatGrid>
              {(s.categories ?? []).length === 0 ? (
                <EmptyState glyph="◴" title="No active budget lines yet" sub="Add a budget line below to baseline a category." />
              ) : (
                <DataTable minimal id="escrow-bva" rows={s.categories} rowKey={(c: any) => String(c.category)} columns={[
                  { key: "category", header: "Category" },
                  { key: "budgetVersion", header: "Ver", align: "right", render: (c: any) => `v${c.budgetVersion}`, value: (c: any) => c.budgetVersion ?? 0 },
                  { key: "budgetedAmount", header: "Budgeted", align: "right", nowrap: true, render: (c: any) => fmt.money(c.budgetedAmount, s.currency ?? ccy), value: (c: any) => c.budgetedAmount ?? 0 },
                  { key: "credited", header: "Credited", align: "right", nowrap: true, render: (c: any) => fmt.money(c.credited, s.currency ?? ccy), value: (c: any) => c.credited ?? 0 },
                  { key: "actual", header: "Debited (actual)", align: "right", nowrap: true, render: (c: any) => fmt.money(c.actual, s.currency ?? ccy), value: (c: any) => c.actual ?? 0 },
                  { key: "variance", header: "Variance", align: "right", nowrap: true, render: (c: any) => fmt.money(c.variance, s.currency ?? ccy), value: (c: any) => c.variance ?? 0 },
                  { key: "utilisationPct", header: "Utilisation", align: "right", nowrap: true, render: (c: any) => (c.utilisationPct == null ? "—" : `${fmt.num(c.utilisationPct, 1)}%`), value: (c: any) => c.utilisationPct ?? 0 },
                  { key: "rag", header: "Band", nowrap: true, render: (c: any) => <Band band={c.rag} />, value: (c: any) => c.rag ?? "" },
                ] as Col<any>[]} />
              )}
              <div className="small muted">Figures are deterministic sums of the tagged transactions; the band comes from the configured thresholds only.</div>
            </div>
          )}
        </AsyncState>
      </Card>

      <BudgetLineForm escrowRef={escrowRef} ccy={ccy} activeLines={activeLines} onDone={reloadAll} />
      <TransactionForm escrowRef={escrowRef} ccy={ccy} activeLines={activeLines} onDone={reloadAll} />

      <Card title="Transactions" sub={`${(v.transactions ?? []).length} posted`}>
        <DataTable id="escrow-txns" columns={txnCols} rows={v.transactions ?? []} rowKey={(r: any) => String(r.id)}
          initialSort={{ key: "createdAt", dir: "desc" }}
          empty={<EmptyState glyph="◴" title="No transactions yet" sub="Post one above." />} />
      </Card>

      <Card title="Budget line history" sub="Append-only versions across all categories.">
        {budgetHist.error
          ? <DegradedNotice source="Budget line history" error={budgetHist.error}>the version history is not shown</DegradedNotice>
          : (
            <DataTable id="escrow-budget-history" columns={histCols} rows={(budgetHist.data ?? []) as any[]} rowKey={(l: any) => String(l.id)}
              loading={budgetHist.loading && !budgetHist.data}
              empty={<EmptyState glyph="◴" title="No budget lines yet" />} />
          )}
      </Card>
    </>
  );
}

function BudgetLineForm({ escrowRef, ccy, activeLines, onDone }: { escrowRef: string; ccy: string; activeLines: any[]; onDone: () => void }) {
  const ctx = useApp();
  const act = useAction();
  const [category, setCategory] = useState("");
  const [amount, setAmount] = useState("");
  const [effective, setEffective] = useState("");
  const [note, setNote] = useState("");
  const [tried, setTried] = useState(false);
  const categories = useMemo(() => {
    const set = new Set(BUDGET_CATEGORIES);
    activeLines.forEach((l) => l.category && set.add(String(l.category)));
    return [...set].map((c) => ({ code: c, label: c.replace(/_/g, " ") }));
  }, [activeLines]);
  const existing = activeLines.find((l) => l.category === category);
  const errors = { category: category ? null : "Choose a category", amount: positive(amount) };

  const save = () => {
    setTried(true);
    if (errors.category || errors.amount) return;
    act.run(() => escrow.addBudgetLine(escrowRef, {
      category, budgetedAmount: Number(amount), effectiveFrom: effective || undefined, note: note.trim() || undefined,
    }, ctx.actor), {
      confirm: existing ? {
        title: `Re-version the ${category} budget line`,
        body: `${category} already has an active budget line (v${existing.versionNo}, ${fmt.money(existing.budgetedAmount, ccy)}). Saving adds v${(existing.versionNo ?? 0) + 1} at ${fmt.money(Number(amount), ccy)} and supersedes the current baseline; the history is kept.`,
        confirmLabel: "Supersede baseline",
      } : undefined,
      success: (l: any) => `Budget line ${l.category} saved (v${l.versionNo})`,
      onDone: () => { setAmount(""); setNote(""); setTried(false); onDone(); },
    });
  };

  return (
    <Card title="Add or re-version a budget line" sub="Append-only: a new version for a category supersedes its active baseline and keeps the history.">
      <div className="stack">
        {act.refusal && <RefusalNotice message={act.refusal} />}
        <div className="form-grid">
          <Field label="Category" required error={tried ? errors.category : null}>
            <Select value={category} onChange={setCategory} options={categories} placeholder="Select a category" autoSingle={false} />
          </Field>
          <Field label={`Budgeted amount${ccy ? ` (${ccy})` : ""}`} required error={tried ? errors.amount : null}>
            <input inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} />
          </Field>
          <Field label="Effective from"><DatePicker value={effective} onChange={setEffective} /></Field>
          <Field label="Note"><input value={note} onChange={(e) => setNote(e.target.value)} /></Field>
        </div>
        <div className="row">
          <Button kind="ghost" onClick={save} busy={act.busy}>{existing ? "Save new version…" : "Save budget line"}</Button>
        </div>
      </div>
    </Card>
  );
}

function TransactionForm({ escrowRef, ccy, activeLines, onDone }: { escrowRef: string; ccy: string; activeLines: any[]; onDone: () => void }) {
  const ctx = useApp();
  const act = useAction();
  const [direction, setDirection] = useState("DEBIT");
  const [amount, setAmount] = useState("");
  const [category, setCategory] = useState("");
  const [valueDate, setValueDate] = useState("");
  const [memo, setMemo] = useState("");
  const [tried, setTried] = useState(false);
  const amountError = positive(amount);

  const post = () => {
    setTried(true);
    if (amountError) return;
    act.run(() => escrow.postTransaction(escrowRef, {
      amount: Number(amount), direction, category: category || undefined, valueDate: valueDate || undefined, memo: memo.trim() || undefined,
    }, ctx.actor), {
      success: (t: any) => `${t.direction} ${fmt.money(t.amount, ccy)} posted`,
      onDone: () => { setAmount(""); setMemo(""); setTried(false); onDone(); },
    });
  };

  return (
    <Card title="Post a transaction" sub="Tag it to a category so it counts toward that category's actuals.">
      <div className="stack">
        {act.refusal && <RefusalNotice message={act.refusal} />}
        <div className="form-grid">
          <Field label="Direction">
            <Select value={direction} onChange={setDirection} options={DIRECTIONS} autoSingle={false} />
          </Field>
          <Field label={`Amount${ccy ? ` (${ccy})` : ""}`} required error={tried ? amountError : null}>
            <input inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} />
          </Field>
          <Field label="Category">
            <Select value={category} onChange={setCategory} placeholder="Untagged" autoSingle={false}
              options={activeLines.map((l) => ({ code: String(l.category), label: String(l.category) }))} />
          </Field>
          <Field label="Value date"><DatePicker value={valueDate} onChange={setValueDate} /></Field>
          <Field label="Memo"><input value={memo} onChange={(e) => setMemo(e.target.value)} /></Field>
        </div>
        <div className="row">
          <Button kind="ghost" onClick={post} busy={act.busy}>Post transaction</Button>
        </div>
      </div>
    </Card>
  );
}
