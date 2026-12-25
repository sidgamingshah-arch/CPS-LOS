/**
 * The unit book (F4, week U3 lane b) — a READ-ONLY view of the active obligors homed in the reader's org unit or a
 * unit under it, each scored exactly as their RM's book scores them. A person holding opportunity-own-unit (shipped
 * with no role; a bank grants it through ACTION_ROLE) reads it. Nothing can be recorded here: taking up or dismissing
 * an opportunity stays with the RM of record or an RM head, on the Book tab.
 */
import { useState } from "react";
import { opportunities } from "../api";
import { useApp } from "../app-context";
import {
  Button, Card, DataTable, DeterministicBadge, EmptyState, LoadingState, Notice, Panel, RefusalNotice, StatusChip, ValueView,
  useAsync, type Col,
} from "../ui";

const label = (s?: string | null) => (s ? String(s).replace(/_/g, " ").toLowerCase() : "—");

function UnitFactorTable({ factors }: { factors: any[] }) {
  return (
    <DataTable id="opp-unit-factors" minimal rows={factors} rowKey={(f: any) => f.factor}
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

export default function OpportunityUnitBook() {
  const { actor } = useApp();
  const book = useAsync<any>(() => opportunities.unitBook(actor), [actor]);
  const [open, setOpen] = useState<string | null>(null);
  const b = book.data;
  const cols: Col<any>[] = [
    { key: "counterpartyName", header: "Obligor", render: (o) => <span className="stack"><span>{o.counterpartyName}</span><span className="muted small mono">{o.counterpartyRef}</span></span> },
    { key: "score", header: "Score", align: "right" },
    { key: "band", header: "Band", render: (o) => <StatusChip status={o.band} tone={o.band === "HIGH" ? "ok" : o.band === "MEDIUM" ? "info" : "neutral"} /> },
    { key: "rmId", header: "RM of record", render: (o) => o.rmId ?? <span className="muted">Not stated</span> },
    { key: "sector", header: "Sector", render: (o) => `${label(o.segment)} · ${label(o.sector)}` },
    { key: "latestAction", header: "Last action", render: (o) => o.latestAction ? <StatusChip status={o.latestAction.status} /> : <span className="muted">none</span> },
    { key: "open", header: "", sortable: false, filterable: false, csv: false, render: (o) => <Button size="sm" kind="ghost" onClick={() => setOpen(o.counterpartyRef)}>Explain</Button> },
  ];
  return (
    <div className="stack">
      {book.error && <RefusalNotice message={book.error} />}
      {book.loading && <LoadingState label="Reading the unit book" rows={2} />}
      {/* useAsync keeps the last answer while a re-read is in flight and after a failed one: never show a previous
          reader's book under a refusal or while the next reader's read is out. */}
      {!book.error && !book.loading && b && (
        <Card title={`Unit book (${b.bookSize} obligor${b.bookSize === 1 ? "" : "s"})`} sub={b.basis}
          right={<DeterministicBadge label={`SCORE · ${b.policy?.source}`} />}>
          <div className="stack">
            <Notice kind="info" title="Scope · your unit">{b.scope?.statement}</Notice>
            <Notice kind="info">{b.statement}</Notice>
            {(b.policy?.warnings ?? []).map((w: string, i: number) => <Notice key={i} kind="warn">{w}</Notice>)}
            {b.ewsWarning && <Notice kind="warn">{b.ewsWarning}</Notice>}
            <DataTable id="opp-unit-book" rows={b.obligors ?? []} rowKey={(o: any) => o.counterpartyRef} columns={cols} initialPageSize={15}
              empty={<EmptyState title="No obligor in this unit" sub="Active obligors whose home branch is in your unit appear here." />} />
            {open && (b.obligors ?? []).filter((o: any) => o.counterpartyRef === open).map((o: any) => (
              <Panel key={o.counterpartyRef} title={`${o.counterpartyName} · score ${o.score} (${o.band})`}
                right={<Button size="sm" kind="ghost" onClick={() => setOpen(null)}>Close</Button>}>
                <div className="stack">
                  <UnitFactorTable factors={o.factors ?? []} />
                  <Notice kind="info">Read-only: the RM of record ({o.rmId ?? "not stated"}) or an RM head records what is done with this opportunity.</Notice>
                </div>
              </Panel>
            ))}
          </div>
        </Card>
      )}
    </div>
  );
}
