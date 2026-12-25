/**
 * Decision memory (F2) — past sanctions, declines, renewals, amendments and closures.
 *
 *  - Search: filters (kind, outcome, segment, sector, grade, authority, request type, dates, an amount band in ONE
 *    stated currency) and lexical ranking (BM25) over each entry's passages; an entry opens with its cited passages.
 *  - Precedents: for a live, rated case — the deterministic precedent selection, approved / declined / referred, each
 *    with the reasons its decision recorded and the proposal version of record.
 *  - Related: other counterparties' decisions sharing a group, a promoter / UBO, a guarantor or a collateral.
 *  - Analytics: deterministic counts (outcomes, recurring conditions and deviations, turnaround); a narrative over
 *    them is advisory and cites the counts.
 *  - Ask: a cited answer from the passages your scope may read, or an abstention.
 * Everything is limited to the reader's scope (bank-wide, or the RM's own book) and says so. Read-only over the rows
 * of record.
 */
import { useMemo, useState } from "react";
import { decisionMemory, fmt, type MemoryFilters } from "../api";
import { HybridNote, RetrievalBadge, withFoundBy } from "./hybrid-retrieval";
import { useApp } from "../app-context";
import { CAPABILITY_CONTROLS } from "../screens";
import {
  Button, Card, DataTable, DatePicker, DeterministicBadge, EmptyState, Field, KeyValue, NavLink, Notice, PageHeader,
  Panel, ProvenanceBadge, RefusalNotice, SafetyFlags, Select, Stat, StatGrid, StatusChip, Tabs, ValueView, useAction,
  useAiCapability, useAsync, useDeal, type Col,
} from "../ui";

const CAPABILITY = CAPABILITY_CONTROLS["decisionmemory.ask"];
const opts = (xs: string[] | undefined) => (xs ?? []).map((x) => ({ code: x, label: x.replace(/_/g, " ").toLowerCase() }));
const label = (s?: string | null) => (s ? String(s).replace(/_/g, " ").toLowerCase() : "—");

function ScopeNotice({ scope }: { scope?: any }) {
  if (!scope) return null;
  return (
    <Notice kind={scope.level === "BANK_WIDE" ? "info" : "warn"} title={scope.level === "BANK_WIDE" ? "Scope · bank-wide" : scope.level === "OWN_UNIT" ? "Scope · your unit" : "Scope · your book only"}>
      {scope.statement}
      {scope.unitNote ? <> {scope.unitNote}</> : null}
    </Notice>
  );
}

function Money({ amount, currency, basis }: { amount?: number | null; currency?: string | null; basis?: string | null }) {
  if (amount == null) return <span className="muted" title={basis ?? undefined}>Not stated</span>;
  return <span title={basis ?? undefined}>{fmt.money(amount, currency ?? "")}</span>;
}

/* ------------------------------------------------------------------ one entry */

function EntryPanel({ entryKey, onClose }: { entryKey: string; onClose: () => void }) {
  const { actor } = useApp();
  const e = useAsync<any>(() => decisionMemory.entry(entryKey, actor), [entryKey, actor]);
  const d = e.data;
  return (
    <Panel title={`Entry · ${entryKey}`} right={<Button size="sm" kind="ghost" onClick={onClose}>Close</Button>}>
      {e.error && <RefusalNotice message={e.error} />}
      {d && (
        <div className="stack">
          <KeyValue items={[
            ["Kind / outcome", <span className="row gap-6"><StatusChip status={d.kind} /><StatusChip status={d.outcome} /></span>],
            ["Deal", d.applicationReference ? <NavLink to="workspace" deal={d.applicationReference}>{d.applicationReference}</NavLink> : "—"],
            ["Counterparty", `${d.counterpartyName ?? "—"} (${d.counterpartyRef ?? "not stated"})`],
            ["Request type", <span title={d.requestTypeBasis}>{label(d.requestType)}</span>],
            ["Authority", label(d.authority)],
            ["Amount", <Money amount={d.amount} currency={d.currency} basis={d.amountBasis} />],
            ["Decided", `${d.decidedAt ?? "—"} by ${d.decidedBy ?? "—"}`],
            ["Proposal of record", d.proposalOfRecord ? `v${d.proposalOfRecord.version} — ${d.proposalOfRecord.basis}` : (d.proposalNote ?? "none")],
            ["Read from", <span className="mono small">{d.citationPath}</span>],
          ]} />
          {!d.enrichmentComplete && <Notice kind="warn" title="Indexed with a read missing">
            <ValueView value={d.enrichment} compact />
          </Notice>}
          <DataTable id="memory-passages" minimal rows={d.passages ?? []} rowKey={(p: any) => String(p.passageId)}
            columns={[
              { key: "label", header: "Passage", render: (p: any) => <span className="stack"><span>{p.label}</span>
                <span className="muted small mono">{p.citationPath}{p.proposalVersion ? ` · v${p.proposalVersion}` : ""}</span></span> },
              { key: "quote", header: "Text", render: (p: any) => <span className="small">“{p.quote}”</span> },
            ]} empty={<span className="muted">No citable passage was recorded.</span>} />
        </div>
      )}
    </Panel>
  );
}

const entryCols = (onOpen: (k: string) => void, ranked: boolean): Col<any>[] => [
  { key: "decidedAt", header: "Decided", nowrap: true, render: (r) => r.decidedAt ? String(r.decidedAt).slice(0, 10) : <span className="muted">Not stated</span> },
  { key: "outcome", header: "Outcome", render: (r) => <span className="stack"><StatusChip status={r.outcome} /><span className="muted small">{label(r.kind)}</span></span> },
  { key: "applicationReference", header: "Deal", render: (r) => r.applicationReference ?? <span className="muted">—</span> },
  { key: "counterpartyName", header: "Counterparty" },
  { key: "sector", header: "Sector", render: (r) => `${label(r.segment)} · ${label(r.sector)}` },
  { key: "grade", header: "Grade", render: (r) => r.grade ?? "—" },
  { key: "authority", header: "Authority", render: (r) => label(r.authority) },
  { key: "amount", header: "Amount", align: "right", render: (r) => <Money amount={r.amount} currency={r.currency} basis={r.amountBasis} /> },
  { key: "requestType", header: "Request", render: (r) => <span title={r.requestTypeBasis}>{label(r.requestType)}</span> },
  { key: "conditionCount", header: "Conditions", align: "right" },
  { key: "deviationCount", header: "Deviations", align: "right" },
  ...(ranked ? [{ key: "score", header: "Score", align: "right" as const, render: (r: any) => <span title={`matched: ${(r.matchedTerms ?? []).join(", ")}`}>{r.score}</span> }] : []),
  { key: "open", header: "", sortable: false, filterable: false, csv: false, render: (r) => <Button size="sm" kind="ghost" onClick={() => onOpen(r.entryKey)}>Open</Button> },
];

/* ------------------------------------------------------------------ search */

function SearchTab({ facets }: { facets: any }) {
  const { actor } = useApp();
  const [f, setF] = useState<MemoryFilters>({});
  const [applied, setApplied] = useState<MemoryFilters>({});
  const [open, setOpen] = useState<string | null>(null);
  const set = (k: keyof MemoryFilters) => (v: string) => setF((p) => ({ ...p, [k]: v }));
  const res = useAsync<any>(() => decisionMemory.search(applied, actor), [JSON.stringify(applied), actor]);
  const r = res.data;
  return (
    <div className="stack">
      <Card title="Search the decision memory" sub="Filters narrow the pool; a query ranks it by the words each entry's passages hold.">
        <div className="stack">
          <Field label="Query" hint="Words a rationale, condition, deviation, covenant or proposal section would hold.">
            <input value={f.q ?? ""} onChange={(e) => set("q")(e.target.value)} />
          </Field>
          <div className="form-grid">
            <Field label="Kind"><Select value={f.kind ?? ""} onChange={set("kind")} placeholder="Any" options={opts(facets?.kinds)} /></Field>
            <Field label="Outcome"><Select value={f.outcome ?? ""} onChange={set("outcome")} placeholder="Any"
              options={[{ code: "SANCTIONED", label: "sanctioned (approve / conditional)" }, ...opts(facets?.outcomes)]} /></Field>
            <Field label="Request type"><Select value={f.requestType ?? ""} onChange={set("requestType")} placeholder="Any" options={opts(facets?.requestTypes)} /></Field>
            <Field label="Segment"><Select value={f.segment ?? ""} onChange={set("segment")} placeholder="Any" options={opts(facets?.segments)} /></Field>
            <Field label="Sector"><Select value={f.sector ?? ""} onChange={set("sector")} placeholder="Any" options={opts(facets?.sectors)} /></Field>
            <Field label="Grade"><Select value={f.grade ?? ""} onChange={set("grade")} placeholder="Any" options={(facets?.grades ?? []).map((g: string) => ({ code: g, label: g }))} /></Field>
            <Field label="Authority"><Select value={f.authority ?? ""} onChange={set("authority")} placeholder="Any" options={opts(facets?.authorities)} /></Field>
            <Field label="Decided from"><DatePicker value={f.from ?? ""} onChange={set("from")} ariaLabel="Decided from" /></Field>
            <Field label="Decided to"><DatePicker value={f.to ?? ""} onChange={set("to")} ariaLabel="Decided to" /></Field>
            <Field label="Amount band currency" hint="A band is compared in one currency; nothing is converted.">
              <Select value={f.currency ?? ""} onChange={set("currency")} placeholder="No band" options={(facets?.currencies ?? []).map((c: string) => ({ code: c, label: c }))} />
            </Field>
            <Field label="Amount from"><input inputMode="decimal" value={f.minAmount ?? ""} onChange={(e) => set("minAmount")(e.target.value)} /></Field>
            <Field label="Amount to"><input inputMode="decimal" value={f.maxAmount ?? ""} onChange={(e) => set("maxAmount")(e.target.value)} /></Field>
          </div>
          <span className="row">
            <Button onClick={() => setApplied({ ...f })}>Search</Button>
            <Button kind="ghost" onClick={() => { setF({}); setApplied({}); }}>Clear</Button>
          </span>
        </div>
      </Card>
      {res.error && <RefusalNotice message={res.error} />}
      {r && (
        <Card title={`Results (${r.shown} of ${r.matched})`} sub={r.ranking}
          right={<DeterministicBadge label={applied.q ? "RANKED · BM25" : "SORTED · DECIDED DATE"} />}>
          <div className="stack">
            <ScopeNotice scope={r.scope} />
            {r.amountBand && <Notice kind="info">{r.amountBand.basis} {r.amountBand.otherCurrencyNotCompared > 0
              ? `${r.amountBand.otherCurrencyNotCompared} entr${r.amountBand.otherCurrencyNotCompared === 1 ? "y is" : "ies are"} in another currency and not compared.` : ""}</Notice>}
            <DataTable id="memory-results" rows={r.results ?? []} rowKey={(x: any) => x.entryKey} columns={entryCols(setOpen, !!applied.q)}
              initialPageSize={15} empty={<EmptyState title="Nothing in your scope matches" sub="Widen the filters, or ask with other words." />} />
            {open && <EntryPanel entryKey={open} onClose={() => setOpen(null)} />}
          </div>
        </Card>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ precedents */

function PrecedentTable({ id, rows }: { id: string; rows: any[] }) {
  return (
    <DataTable id={id} minimal rows={rows} rowKey={(x: any) => String(x.precedent?.decisionId)}
      columns={[
        { key: "deal", header: "Deal", render: (x: any) => <span className="stack"><span className="ref">{x.precedent?.applicationReference}</span>
          <span className="muted small">{x.precedent?.counterpartyName}</span></span> },
        { key: "outcome", header: "Outcome", render: (x: any) => <StatusChip status={x.precedent?.outcome} /> },
        { key: "decidedAt", header: "Decided", nowrap: true, render: (x: any) => String(x.precedent?.decidedAt ?? "").slice(0, 10) || "—" },
        { key: "matched", header: "Matched on", render: (x: any) => (x.precedent?.matchedCriteria ?? []).map(label).join(", ") },
        { key: "why", header: "Reasons recorded", render: (x: any) => (
          <span className="stack">
            {(x.precedent?.quotes ?? []).slice(0, 2).map((q: any, i: number) => <span key={i} className="small" title={q.citation}>“{q.rationale}” — {q.author}</span>)}
            {(x.memory?.conditions ?? []).length > 0 && <span className="small">Conditions: {(x.memory.conditions as string[]).join("; ")}</span>}
            {(x.memory?.deviations ?? []).length > 0 && <span className="small">Deviations: {(x.memory.deviations as string[]).join("; ")}</span>}
            {(x.memory?.covenants ?? []).length > 0 && <span className="small">Covenants: <ValueView value={x.memory.covenants} compact /></span>}
          </span>) },
        { key: "proposal", header: "Proposal of record", render: (x: any) => x.memory?.proposalOfRecord ? `v${x.memory.proposalOfRecord.version}` : <span className="muted">none</span> },
      ]} empty={<span className="muted">None in your scope.</span>} />
  );
}

function PrecedentsTab() {
  const { actor } = useApp();
  const { ref: openDeal } = useDeal();
  const [typed, setTyped] = useState("");
  const target = typed.trim() || openDeal || "";
  const [res, setRes] = useState<any | null>(null);
  const { run, busy, refusal } = useAction();
  const load = () => run(() => decisionMemory.precedents(target, actor), { onDone: setRes });
  return (
    <div className="stack">
      <Card title="Precedents for a live case" sub="Selected by the deterministic precedent match (jurisdiction, segment, sector, facility type, grade band, amount band); each carries the reasons its decision recorded.">
        <div className="row">
          <Field label="Deal reference" hint="A rated deal. Leave empty to use the deal you have open.">
            <input value={typed} placeholder={openDeal ?? ""} onChange={(e) => setTyped(e.target.value)} />
          </Field>
          <Button busy={busy} disabled={!target} onClick={load}>Find precedents</Button>
        </div>
        {refusal && <RefusalNotice message={refusal} />}
      </Card>
      {res && (
        <Card title={`Precedents for ${res.applicationReference} (${res.shownInScope} in your scope)`} sub={res.selectionBasis}
          right={<DeterministicBadge label="SELECTION · ATTRIBUTE MATCH" />}>
          <div className="stack">
            <ScopeNotice scope={res.scope} />
            <Notice kind="info">{res.governanceNote}</Notice>
            <Panel title={`Approved (${(res.approved ?? []).length})`}><PrecedentTable id="memory-prec-approved" rows={res.approved ?? []} /></Panel>
            <Panel title={`Declined (${(res.declined ?? []).length})`}><PrecedentTable id="memory-prec-declined" rows={res.declined ?? []} /></Panel>
            {(res.referred ?? []).length > 0 && <Panel title={`Referred (${res.referred.length})`}><PrecedentTable id="memory-prec-referred" rows={res.referred} /></Panel>}
            <span className="muted small">{res.reasonsBasis}</span>
          </div>
        </Card>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ related entities */

function RelatedTab() {
  const { actor, cp } = useApp();
  const [cpRef, setCpRef] = useState(cp ?? "");
  const [res, setRes] = useState<any | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const { run, busy, refusal } = useAction();
  const load = () => run(() => decisionMemory.related(cpRef.trim(), actor), { onDone: setRes });
  return (
    <div className="stack">
      <Card title="Related-entity discovery" sub="Other counterparties' decisions that share a group, a promoter / UBO / key person, a guarantor or a collateral with this one.">
        <div className="row">
          <Field label="Counterparty reference"><input value={cpRef} onChange={(e) => setCpRef(e.target.value)} /></Field>
          <Button busy={busy} disabled={!cpRef.trim()} onClick={load}>Discover</Button>
        </div>
        {refusal && <RefusalNotice message={refusal} />}
      </Card>
      {res && (
        <Card title={`${res.counterpartyName ?? res.counterpartyRef}: ${res.matched} related entr${res.matched === 1 ? "y" : "ies"}`} sub={res.basis}
          right={<DeterministicBadge label="MATCH · SHARED KEYS" />}>
          <div className="stack">
            <ScopeNotice scope={res.scope} />
            <Panel title="This counterparty's keys"><ValueView value={res.subjectKeys} /></Panel>
            <DataTable id="memory-related" rows={res.related ?? []} rowKey={(x: any) => x.entryKey}
              columns={[
                { key: "counterpartyName", header: "Counterparty" },
                { key: "applicationReference", header: "Deal", render: (x: any) => x.applicationReference ?? "—" },
                { key: "outcome", header: "Outcome", render: (x: any) => <StatusChip status={x.outcome} /> },
                { key: "links", header: "Shared", render: (x: any) => <span className="stack">{(x.links ?? []).map((l: any, i: number) => (
                  <span key={i} className="small"><StatusChip status="INFO" label={label(l.relation).toUpperCase()} /> {l.entryLabel} <span className="muted">({l.entrySource})</span></span>
                ))}</span> },
                { key: "open", header: "", sortable: false, filterable: false, csv: false, render: (x: any) => <Button size="sm" kind="ghost" onClick={() => setOpen(x.entryKey)}>Open</Button> },
              ]} empty={<EmptyState title="No related decision in your scope" sub="No other counterparty's decision shares a key with this one." />} />
            {open && <EntryPanel entryKey={open} onClose={() => setOpen(null)} />}
          </div>
        </Card>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ analytics */

function CitedSentences({ sentences }: { sentences?: any[] }) {
  if (!sentences || sentences.length === 0) return null;
  return (
    <div className="stack">
      {sentences.map((s: any, i: number) => (
        <div key={i} className="stack">
          <span>{s.text}</span>
          <span className="row gap-6">{(s.citations ?? []).map((c: any, j: number) => (
            <span key={j} className="badge" title={c.quote}>[{c.marker}] {c.label ?? c.entryKey}{c.proposalVersion ? ` · v${c.proposalVersion}` : ""}</span>
          ))}</span>
        </div>
      ))}
    </div>
  );
}

function AnswerBlock({ a }: { a: any }) {
  const chip = a.mode === "DRAFTED"
    ? <ProvenanceBadge modelDrafted={a.llmDrafted} aiLabel="AI · DRAFTED FROM CITED PASSAGES" />
    : a.mode === "PASSAGES_ONLY" ? <RetrievalBadge hybrid={a.retrieval?.hybrid} fallbackLabel="RANKED PASSAGES · BM25" /> : <StatusChip status="ABSTAINED" label="NOT ANSWERED" />;
  return (
    <Card title={a.question} sub={a.statement} right={chip}>
      <div className="stack">
        <Notice kind={a.mode === "ABSTAINED" ? "warn" : "info"}>{a.modeLabel}</Notice>
        <SafetyFlags safety={a.promptSafety} />
        {a.abstention && a.mode === "ABSTAINED" && <KeyValue items={[["Abstention", `${label(a.abstention.kind)} — ${a.abstention.reason}`],
          ["Stated by", a.abstention.by === "MODEL" ? "the model" : "the platform"]]} />}
        <CitedSentences sentences={a.answer} />
        <DataTable id="memory-answer-passages" minimal rows={a.passages ?? []} rowKey={(p: any, i?: number) => `${p.marker}-${i}`}
          columns={withFoundBy<any>([
            { key: "marker", header: "", render: (p: any) => <span className="mono">{p.marker}</span> },
            { key: "label", header: "Cited", render: (p: any) => <span className="stack"><span>{p.label}</span>
              <span className="muted small mono">{p.citationPath ?? p.section}{p.proposalVersion ? ` · v${p.proposalVersion}` : ""}</span></span> },
            { key: "quote", header: "Text", render: (p: any) => <span className="small">“{p.quote}”</span> },
          ], a.retrieval?.hybrid)} empty={<span className="muted">Nothing retrieved.</span>} />
        <HybridNote hybrid={a.retrieval?.hybrid} />
      </div>
    </Card>
  );
}

function AnalyticsTab({ facets }: { facets: any }) {
  const { actor } = useApp();
  const aiOn = useAiCapability(CAPABILITY);
  const [f, setF] = useState<{ from?: string; to?: string; period?: string; segment?: string; authority?: string }>({ period: "MONTH" });
  const [applied, setApplied] = useState(f);
  const [narr, setNarr] = useState<any | null>(null);
  const { run, busy, refusal } = useAction();
  const set = (k: string) => (v: string) => setF((p) => ({ ...p, [k]: v }));
  const res = useAsync<any>(() => decisionMemory.analytics(applied, actor), [JSON.stringify(applied), actor]);
  const a = res.data;
  const recurringCols: Col<any>[] = [
    { key: "text", header: "Recorded text" },
    { key: "decisions", header: "Decisions", align: "right" },
    { key: "byAuthority", header: "By authority", render: (x: any) => <ValueView value={x.byAuthority} compact /> },
    { key: "bySegment", header: "By segment", render: (x: any) => <ValueView value={x.bySegment} compact /> },
    { key: "byPeriod", header: "By period", render: (x: any) => <ValueView value={x.byPeriod} compact /> },
  ];
  const tat = a?.turnaround?.routeToDecisionHours;
  return (
    <div className="stack">
      <Card title="Decision analytics" sub="Deterministic counts over the decisions in your scope.">
        <div className="form-grid">
          <Field label="From"><DatePicker value={f.from ?? ""} onChange={set("from")} ariaLabel="From" /></Field>
          <Field label="To"><DatePicker value={f.to ?? ""} onChange={set("to")} ariaLabel="To" /></Field>
          <Field label="Period"><Select value={f.period ?? "MONTH"} onChange={set("period")} options={opts(["MONTH", "QUARTER", "YEAR"])} /></Field>
          <Field label="Segment"><Select value={f.segment ?? ""} onChange={set("segment")} placeholder="Any" options={opts(facets?.segments)} /></Field>
          <Field label="Authority"><Select value={f.authority ?? ""} onChange={set("authority")} placeholder="Any" options={opts(facets?.authorities)} /></Field>
        </div>
        <span className="row"><Button onClick={() => { setApplied({ ...f }); setNarr(null); }}>Count</Button></span>
      </Card>
      {res.error && <RefusalNotice message={res.error} />}
      {a && (
        <Card title="Counts" sub={a.basis} right={<DeterministicBadge label="DETERMINISTIC COUNTS" />}>
          <div className="stack">
            <ScopeNotice scope={a.scope} />
            <StatGrid>
              <Stat label="Decisions" value={a.decisions} />
              <Stat label="Sanctioned share" value={a.proposalToDecision?.sanctionedSharePct == null ? "Not stated" : `${a.proposalToDecision.sanctionedSharePct}%`} />
              <Stat label="Median route → decision" value={tat?.medianHours == null ? "Not stated" : `${tat.medianHours} h`} />
              <Stat label="With a proposal of record" value={`${a.proposalToDecision?.withProposalOfRecord ?? 0} of ${a.decisions}`} />
              <Stat label="Amendments · closures" value={`${a.amendments} · ${a.closures}`} />
            </StatGrid>
            <Panel title="Outcomes by authority"><ValueView value={a.outcomesByAuthority} /></Panel>
            <Panel title="Outcomes by period"><ValueView value={a.outcomesByPeriod} /></Panel>
            <Panel title={`Recurring conditions (${(a.recurringConditions ?? []).length})`}>
              <DataTable id="memory-recurring-conditions" minimal rows={a.recurringConditions ?? []} rowKey={(x: any) => x.key} columns={recurringCols}
                empty={<span className="muted">No condition recorded.</span>} />
            </Panel>
            <Panel title={`Recurring deviations (${(a.recurringDeviations ?? []).length})`}>
              <DataTable id="memory-recurring-deviations" minimal rows={a.recurringDeviations ?? []} rowKey={(x: any) => x.key} columns={recurringCols}
                empty={<span className="muted">No deviation recorded.</span>} />
            </Panel>
            <Panel title="Turnaround"><ValueView value={a.turnaround} /></Panel>
            <span className="row">
              <Button busy={busy} onClick={() => run(() => decisionMemory.narrative(applied, actor), { onDone: setNarr })}>Draft a narrative over these counts</Button>
              {!aiOn && <span className="muted small">AI suggestions are off: the counts are shown as numbered facts, with no drafted prose.</span>}
            </span>
            {refusal && <RefusalNotice message={refusal} />}
          </div>
        </Card>
      )}
      {narr && <AnswerBlock a={narr} />}
    </div>
  );
}

/* ------------------------------------------------------------------ ask */

function AskTab({ facets }: { facets: any }) {
  const { actor } = useApp();
  const aiOn = useAiCapability(CAPABILITY);
  const [question, setQuestion] = useState("");
  const [sector, setSector] = useState("");
  const [answer, setAnswer] = useState<any | null>(null);
  const { run, busy, refusal } = useAction();
  const history = useAsync<any[]>(() => decisionMemory.answers(actor), [actor, answer?.id]);
  return (
    <div className="stack">
      <Card title="Ask the decision memory" sub="Answered only from the decisions your scope may read; every drafted sentence cites the decision or proposal version it rests on.">
        <div className="stack">
          <Field label="Question"><textarea rows={3} value={question} onChange={(e) => setQuestion(e.target.value)} /></Field>
          <div className="row">
            <Field label="Sector (optional)"><Select value={sector} onChange={setSector} placeholder="Any" options={opts(facets?.sectors)} /></Field>
            <Button busy={busy} disabled={!question.trim()} onClick={() => run(() => decisionMemory.ask(question.trim(), { sector: sector || undefined }, actor), { onDone: setAnswer })}>Ask</Button>
          </div>
          {!aiOn && <Notice kind="info">AI suggestions are off for decision-memory answers: the ranked passages with their citations are shown, with no drafted answer.</Notice>}
          {refusal && <RefusalNotice message={refusal} />}
        </div>
      </Card>
      {answer && <AnswerBlock a={answer} />}
      <Card title="Your recent questions">
        <DataTable id="memory-answers" minimal rows={history.data ?? []} loading={history.loading} error={history.error} rowKey={(h: any) => String(h.id)}
          columns={[
            { key: "askedAt", header: "Asked", nowrap: true },
            { key: "question", header: "Question" },
            { key: "mode", header: "Answer", render: (h: any) => <StatusChip status={h.mode} /> },
            { key: "view", header: "", sortable: false, csv: false, render: (h: any) => <Button size="sm" kind="ghost" onClick={() => setAnswer(h)}>Show</Button> },
          ]} empty={<span className="muted">No questions yet.</span>} />
      </Card>
    </div>
  );
}

/* ------------------------------------------------------------------ page */

export default function DecisionMemory() {
  const { actor } = useApp();
  const status = useAsync<any>(() => decisionMemory.status(actor), [actor]);
  const [tab, setTab] = useState("search");
  const facets = useMemo(() => status.data?.facets ?? {}, [status.data]);
  const s = status.data;
  return (
    <div className="stack">
      <PageHeader context="none" lanes={["ai", "det"]} aiCapability={CAPABILITY} />
      {status.error && <RefusalNotice message={status.error} />}
      {s && (
        <Card title="Your decision memory" right={<DeterministicBadge label="INDEX · DERIVED" />}
          sub={`${s.entriesInScope} entr${s.entriesInScope === 1 ? "y" : "ies"} in your scope · index refreshed ${s.index?.indexedAt ?? "—"}`}>
          <div className="stack">
            <ScopeNotice scope={s.scope} />
            <KeyValue items={[["By kind", <ValueView value={s.byKind} compact />], ["Statement", s.statement]]} />
          </div>
        </Card>
      )}
      <Tabs tabs={[{ key: "search", label: "Search" }, { key: "precedents", label: "Precedents" }, { key: "related", label: "Related entities" },
        { key: "analytics", label: "Analytics" }, { key: "ask", label: "Ask" }]} active={tab} onChange={setTab} />
      {tab === "search" && <SearchTab facets={facets} />}
      {tab === "precedents" && <PrecedentsTab />}
      {tab === "related" && <RelatedTab />}
      {tab === "analytics" && <AnalyticsTab facets={facets} />}
      {tab === "ask" && <AskTab facets={facets} />}
    </div>
  );
}
