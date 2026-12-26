/**
 * My book opportunities (F4) — book-level RM next-best-action.
 *
 * Every obligor the RM owns as RM of record, scored on the governed OPPORTUNITY_SCORING policy: renewal due,
 * utilisation headroom, cross-sell whitespace and wallet share (from the client planning template), less the penalty
 * for open early-warning signals, plus the optional PROPENSITY factor when a bank adds it (never an opportunity type:
 * it carries actionable false). Each factor shows its weight, signal, contribution and the facts it was read from.
 * DETERMINISTIC and ADVISORY: the platform never contacts anyone. The RM records an opportunity TAKEN or DISMISSED
 * with a reason (the server keeps the score as it stood), links the application it converted into (verified against
 * origination), and — only when the policy allows — proposes supplier / customer leads for an RM head's approval.
 */
import { useState } from "react";
import { opportunities } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import {
  Button, Card, DataTable, DeterministicBadge, EmptyState, Field, GateButton, HumanBadge, KeyValue, NavLink, Notice,
  PageHeader, Panel, RefusalNotice, Stat, StatGrid, StatusChip, Tabs, ValueView, useAction, useAsync, type Col,
} from "../ui";
import OpportunityUnitBook from "./OpportunityUnitBook";

const label = (s?: string | null) => (s ? String(s).replace(/_/g, " ").toLowerCase() : "—");

function FactorTable({ factors }: { factors: any[] }) {
  return (
    <DataTable id="opp-factors" minimal rows={factors} rowKey={(f: any) => f.factor}
      columns={[
        { key: "label", header: "Factor", render: (f: any) => <span className="stack"><span>{f.label}</span>
          {f.penalty && <span className="muted small">penalty</span>}</span> },
        { key: "weight", header: "Weight", align: "right" },
        { key: "signal", header: "Signal", align: "right" },
        { key: "contribution", header: "Contribution", align: "right" },
        { key: "status", header: "Read", render: (f: any) => <StatusChip status={f.status} label={f.status === "READ" ? "READ" : "NOT STATED"} title={f.reason} /> },
        { key: "facts", header: "Facts", render: (f: any) => f.status === "READ" ? <ValueView value={f.facts} compact /> : <span className="muted small">{f.reason}</span> },
        { key: "source", header: "Read from", render: (f: any) => <span className="mono small">{f.source}</span> },
      ]} />
  );
}

function ObligorPanel({ o, onDone, onClose }: { o: any; onDone: () => void; onClose: () => void }) {
  const { actor } = useApp();
  const { run, busy, refusal } = useAction();
  const types = (o.factors ?? []).filter((f: any) => !f.penalty && f.actionable !== false).map((f: any) => ({ code: f.factor, label: f.label })).concat([{ code: "GENERAL", label: "General" }]);
  const owner = sameActor(actor, o.rmId);
  const reason = `The RM of record (${o.rmId}) or an RM head records what was done with this opportunity`;
  const record = (action: "TAKEN" | "DISMISSED") => run((i) => opportunities.act({
    counterpartyRef: o.counterpartyRef, opportunityType: String(i?.type ?? "GENERAL"), action, reason: String(i?.reason ?? "").trim(),
  }, actor), {
    confirm: {
      title: `${action === "TAKEN" ? "Take up" : "Dismiss"} an opportunity · ${o.counterpartyName}`,
      confirmLabel: action === "TAKEN" ? "Record as taken" : "Dismiss", tone: action === "DISMISSED" ? "danger" : undefined,
      body: "Recorded with the score as it stands now. The platform contacts no one; you decide what happens next.",
      fields: [{ name: "type", label: "Opportunity", kind: "select", options: types, required: true },
        { name: "reason", label: "Reason", kind: "textarea", required: true }],
    },
    success: action === "TAKEN" ? "Recorded as taken" : "Dismissed", reload: onDone,
  });
  return (
    <Panel title={`${o.counterpartyName} · score ${o.score} (${o.band})`} right={<Button size="sm" kind="ghost" onClick={onClose}>Close</Button>}>
      <div className="stack">
        {o.reviewBeforeApproach && <Notice kind="warn" title="Review before any approach">Open early-warning signals weigh against an approach.</Notice>}
        <FactorTable factors={o.factors ?? []} />
        {(o.suggestedActions ?? []).length > 0 && <KeyValue items={(o.suggestedActions as string[]).map((s, i) => [`Suggestion ${i + 1}`, s])} />}
        <span className="row">
          <GateButton allowed={owner} reason={reason} busy={busy} consequence="a record of what you decided; nothing is sent to anyone" onClick={() => record("TAKEN")}>Take up</GateButton>
          <GateButton kind="ghost" allowed={owner} reason={reason} busy={busy} onClick={() => record("DISMISSED")}>Dismiss</GateButton>
          <NavLink kind="chip" to="companyintel" opts={{ cp: o.counterpartyRef }} withoutDeal>Company intelligence</NavLink>
          <NavLink kind="chip" to="cpt" opts={{ cp: o.counterpartyRef }} withoutDeal>Client planning</NavLink>
        </span>
        {refusal && <RefusalNotice message={refusal} />}
      </div>
    </Panel>
  );
}

function BookTab({ rm }: { rm?: string }) {
  const { actor } = useApp();
  const book = useAsync<any>(() => opportunities.book(rm, actor), [rm, actor]);
  const [open, setOpen] = useState<string | null>(null);
  const b = book.data;
  const cols: Col<any>[] = [
    { key: "counterpartyName", header: "Obligor", render: (o) => <span className="stack"><span>{o.counterpartyName}</span><span className="muted small mono">{o.counterpartyRef}</span></span> },
    { key: "score", header: "Score", align: "right" },
    // the band is the policy's opportunity band, not a risk status: shown neutral / info / ok, never warning-red
    { key: "band", header: "Band", render: (o) => <StatusChip status={o.band} tone={o.band === "HIGH" ? "ok" : o.band === "MEDIUM" ? "info" : "neutral"} /> },
    { key: "sector", header: "Sector", render: (o) => `${label(o.segment)} · ${label(o.sector)}` },
    { key: "suggestedActions", header: "Suggested", render: (o) => <span className="small">{(o.suggestedActions ?? [])[0] ?? <span className="muted">—</span>}</span> },
    { key: "review", header: "", render: (o) => o.reviewBeforeApproach ? <StatusChip status="WARNING" label="EWS OPEN" /> : null },
    { key: "latestAction", header: "Last action", render: (o) => o.latestAction ? <span className="stack"><StatusChip status={o.latestAction.status} />
      <span className="muted small">{o.latestAction.actedBy} · {String(o.latestAction.actedAt ?? "").slice(0, 10)}</span></span> : <span className="muted">none</span> },
    { key: "open", header: "", sortable: false, filterable: false, csv: false, render: (o) => <Button size="sm" kind="ghost" onClick={() => setOpen(o.counterpartyRef)}>Explain</Button> },
  ];
  const conv = b?.conversion;
  return (
    <div className="stack">
      {book.error && <RefusalNotice message={book.error} />}
      {b && (
        <Card title={`Book of ${b.rm} (${b.bookSize} obligor${b.bookSize === 1 ? "" : "s"})`} sub={b.basis}
          right={<span className="row gap-6"><DeterministicBadge label={`SCORE · ${b.policy?.source}`} /><HumanBadge label="RM DECIDES" /></span>}>
          <div className="stack">
            <Notice kind="info">{b.statement}</Notice>
            {(b.policy?.warnings ?? []).map((w: string, i: number) => <Notice key={i} kind="warn">{w}</Notice>)}
            {b.ewsWarning && <Notice kind="warn">{b.ewsWarning}</Notice>}
            <StatGrid>
              <Stat label="Taken" value={conv?.taken ?? 0} />
              <Stat label="Converted" value={conv?.converted ?? 0} />
              <Stat label="Dismissed" value={conv?.dismissed ?? 0} />
              <Stat label="Conversion rate" value={conv?.conversionRatePct == null ? "Not stated" : `${conv.conversionRatePct}%`} title={conv?.basis} />
            </StatGrid>
            <DataTable id="opp-book" rows={b.obligors ?? []} rowKey={(o: any) => o.counterpartyRef} columns={cols} initialPageSize={15}
              empty={<EmptyState title="No obligor in this book" sub="Counterparties you own as RM of record, ACTIVE obligors, appear here." />} />
            {open && (b.obligors ?? []).filter((o: any) => o.counterpartyRef === open).map((o: any) =>
              <ObligorPanel key={o.counterpartyRef} o={o} onDone={book.reload} onClose={() => setOpen(null)} />)}
          </div>
        </Card>
      )}
    </div>
  );
}

function ActionsTab({ rm }: { rm?: string }) {
  const { actor } = useApp();
  const list = useAsync<any[]>(() => opportunities.actions(rm, actor), [rm, actor]);
  const { run, busy, refusal } = useAction();
  return (
    <Card title="What was done with each opportunity" sub="A conversion is linked by a named person and verified: the application must belong to the same counterparty and be created after the action.">
      <DataTable id="opp-actions" rows={list.data ?? []} loading={list.loading} error={list.error} rowKey={(a: any) => String(a.id)}
        columns={[
          { key: "actedAt", header: "When", nowrap: true, render: (a: any) => String(a.actedAt ?? "").slice(0, 16).replace("T", " ") },
          { key: "counterpartyName", header: "Obligor" },
          { key: "opportunityType", header: "Opportunity", render: (a: any) => label(a.opportunityType) },
          { key: "status", header: "Status", render: (a: any) => <StatusChip status={a.status} /> },
          { key: "reason", header: "Reason" },
          { key: "score", header: "Score then", align: "right", render: (a: any) => `${a.score} (${a.band})` },
          { key: "actedBy", header: "By" },
          { key: "conversionRef", header: "Converted into", render: (a: any) => a.conversionRef ?? <span className="muted">—</span> },
          { key: "convert", header: "", sortable: false, filterable: false, csv: false, render: (a: any) => a.status === "TAKEN" ? (
            <Button size="sm" kind="ghost" busy={busy} onClick={() => run((i) => opportunities.convert(a.id, String(i?.ref ?? "").trim(), String(i?.note ?? ""), actor), {
              confirm: { title: `Link a conversion · ${a.counterpartyName}`, confirmLabel: "Link",
                body: "The application is checked in origination: the same counterparty, created after the opportunity was taken.",
                fields: [{ name: "ref", label: "Application reference", kind: "text", required: true }, { name: "note", label: "Note", kind: "textarea" }] },
              success: "Conversion linked", reload: list.reload })}>Link conversion</Button>) : null },
        ]} empty={<span className="muted">Nothing recorded yet.</span>} />
      {refusal && <RefusalNotice message={refusal} />}
    </Card>
  );
}

function LeadsTab({ rm }: { rm?: string }) {
  const { actor } = useApp();
  const leads = useAsync<any>(() => opportunities.leads(rm, actor), [rm, actor]);
  const { run, busy, refusal } = useAction();
  const d = leads.data;
  return (
    <div className="stack">
      {leads.error && <RefusalNotice message={leads.error} />}
      {d && (
        <>
          <Notice kind={d.enabled ? "info" : "warn"} title={d.enabled ? "Value-chain leads are on" : "Value-chain leads are off"}>{d.statement}</Notice>
          {(d.sourcesNotRead ?? []).map((n: any) => (
            <Notice key={`${n.sourceCounterpartyRef}-${n.source}`} kind="warn" title={`${n.source} ${n.unreadable ? "could not be read" : "gives no lead"} for ${n.sourceCounterpartyRef} · ${label(n.state)}`}>{n.reason}</Notice>
          ))}
          {d.enabled && (
            <Card title={`Names your book's value chain states (${(d.candidates ?? []).length})`} sub="Not yet Helix counterparties. Proposing one asks an RM head (not you) to approve it.">
              <DataTable id="opp-lead-candidates" minimal rows={d.candidates ?? []} rowKey={(c: any, i?: number) => `${c.sourceCounterpartyRef}-${c.leadName}-${i}`}
                columns={[
                  { key: "leadName", header: "Name" },
                  { key: "relation", header: "Relation", render: (c: any) => label(c.relation) },
                  { key: "sourceCounterpartyName", header: "Of" },
                  { key: "evidence", header: "Stated in", render: (c: any) => <span className="small">{c.evidence}</span> },
                  { key: "propose", header: "", sortable: false, csv: false, render: (c: any) => (
                    <Button size="sm" kind="ghost" busy={busy} onClick={() => run((i) => opportunities.proposeLead({ sourceCounterpartyRef: c.sourceCounterpartyRef,
                      leadName: c.leadName, relation: c.relation, note: String(i?.note ?? "") }, actor), {
                      confirm: { title: `Propose ${c.leadName} as a lead`, confirmLabel: "Propose", fields: [{ name: "note", label: "Note", kind: "textarea" }] },
                      success: "Proposed — an RM head decides", reload: leads.reload })}>Propose</Button>) },
                ]} empty={<span className="muted">No unproposed name.</span>} />
            </Card>
          )}
          <Card title="Leads" right={<HumanBadge label="PROPOSER ≠ APPROVER" />}>
            <DataTable id="opp-leads" rows={d.leads ?? []} rowKey={(l: any) => String(l.id)}
              columns={[
                { key: "leadName", header: "Lead" },
                { key: "relation", header: "Relation", render: (l: any) => label(l.relation) },
                { key: "sourceCounterpartyName", header: "Of" },
                { key: "status", header: "Status", render: (l: any) => <StatusChip status={l.status} /> },
                { key: "proposedBy", header: "Proposed by" },
                { key: "decidedBy", header: "Decided by", render: (l: any) => l.decidedBy ? `${l.decidedBy}${l.decisionNote ? ` — ${l.decisionNote}` : ""}` : "—" },
                { key: "contacted", header: "Contacted", render: () => "no — the platform contacts no one" },
                { key: "decide", header: "", sortable: false, csv: false, render: (l: any) => l.status === "PROPOSED" ? (
                  <span className="row">
                    <GateButton size="sm" allowed={!sameActor(actor, l.proposedBy)} reason={`You (${actor}) proposed this lead; an RM head other than you decides it`} busy={busy}
                      onClick={() => run((i) => opportunities.decideLead(l.id, true, String(i?.note ?? ""), actor), {
                        confirm: { title: `Approve lead ${l.leadName}`, confirmLabel: "Approve", fields: [{ name: "note", label: "Note", kind: "textarea" }] },
                        success: "Approved", reload: leads.reload })}>Approve</GateButton>
                    <GateButton size="sm" kind="danger" allowed={!sameActor(actor, l.proposedBy)} reason={`You (${actor}) proposed this lead; an RM head other than you decides it`} busy={busy}
                      onClick={() => run((i) => opportunities.decideLead(l.id, false, String(i?.note ?? ""), actor), {
                        confirm: { title: `Reject lead ${l.leadName}`, confirmLabel: "Reject", tone: "danger", fields: [{ name: "note", label: "Reason", kind: "textarea", required: true }] },
                        success: "Rejected", reload: leads.reload })}>Reject</GateButton>
                  </span>) : null },
              ]} empty={<span className="muted">No lead proposed.</span>} />
          </Card>
        </>
      )}
      {refusal && <RefusalNotice message={refusal} />}
    </div>
  );
}

export default function Opportunities() {
  const { actor, roles } = useApp();
  const [tab, setTab] = useState("book");
  const [rmInput, setRmInput] = useState("");
  const [rm, setRm] = useState<string | undefined>(undefined);
  const oversees = (roles ?? []).includes("RM_HEAD");
  return (
    <div className="stack">
      <PageHeader context="none" lanes={["human", "det"]} />
      {oversees && (
        <Card title="Whose book" sub="An RM head may read any RM's book; an RM reads their own.">
          <div className="row">
            <Field label="RM"><input value={rmInput} placeholder={actor} onChange={(e) => setRmInput(e.target.value)} /></Field>
            <Button onClick={() => setRm(rmInput.trim() || undefined)}>Show</Button>
          </div>
        </Card>
      )}
      <Tabs tabs={[{ key: "book", label: "Book" }, { key: "actions", label: "Actions & conversions" }, { key: "leads", label: "Value-chain leads" }, { key: "unit", label: "Unit book" }]}
        active={tab} onChange={setTab} />
      {tab === "book" && <BookTab rm={rm} />}
      {tab === "actions" && <ActionsTab rm={rm} />}
      {tab === "leads" && <LeadsTab rm={rm} />}
      {tab === "unit" && <OpportunityUnitBook />}
    </div>
  );
}
