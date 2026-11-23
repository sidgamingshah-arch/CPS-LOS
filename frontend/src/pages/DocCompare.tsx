import { useState } from "react";
import { docCompare, docs, decision, fmt, type Comparison, type DiffRow } from "../api";
import { useApp } from "../app-context";
import {
  AsyncState, Button, Card, DataTable, DeterministicBadge, EmptyState, Field, NavLink, PageHeader, RefusalNotice,
  RequireDeal, Select, StatusChip, Unchanged, useAction, useAsync,
} from "../ui";
import type { Col } from "../ui";

/**
 * Document comparison / incremental-change diff (CLoM F57). A deterministic, read-only engine
 * compares two versioned artifacts already held in decision-service — two credit-proposal
 * versions or two generated-document versions — and renders a structured change table
 * (ADDED / REMOVED / CHANGED / UNCHANGED) beside a side-by-side view. The engine never mutates
 * either source, so the two artifacts stay records of themselves: the same pair always yields a
 * byte-identical diff. No model is involved anywhere on this screen.
 */

type Kind = "PROPOSAL_VERSIONS" | "DOCUMENT_VERSIONS";
type Option = { code: string; label: string };

const KINDS: Option[] = [
  { code: "PROPOSAL_VERSIONS", label: "Two credit-proposal versions" },
  { code: "DOCUMENT_VERSIONS", label: "Two generated documents" },
];
const kindLabel = (k: string) => (k === "PROPOSAL_VERSIONS" ? "Proposal" : "Document");

export default function DocCompare() {
  return (
    <div className="grid">
      <PageHeader context="deal" lanes={["det"]}
        actions={
          <>
            <NavLink to="creditproposal" kind="chip">Credit Proposal →</NavLink>
            <NavLink to="docgen" kind="chip">Document Generation →</NavLink>
          </>
        } />
      <RequireDeal title="Pick the deal whose artifact versions you want to compare">
        {(ref) => <CompareBody key={ref} reference={ref} />}
      </RequireDeal>
    </div>
  );
}

function CompareBody({ reference }: { reference: string }) {
  const { actor } = useApp();
  const [kind, setKind] = useState<Kind>("PROPOSAL_VERSIONS");
  const [leftRef, setLeftRef] = useState("");
  const [rightRef, setRightRef] = useState("");
  const [result, setResult] = useState<Comparison | null>(null);
  const compare = useAction();
  const open = useAction();

  // The two selectable artifact lists for the deal + kind.
  const artifacts = useAsync<Option[]>(async () => {
    if (kind === "PROPOSAL_VERSIONS") {
      const versions = await decision.proposalVersions(reference);
      return (versions ?? []).map((p: any) => ({
        code: String(p.version),
        label: `v${p.version} · ${p.format ?? "STANDARD"} · ${fmt.dateTime(p.generatedAt)}`,
      }));
    }
    const list = await docs.list(reference);
    return (list ?? []).map((d: any) => ({ code: String(d.id), label: `#${d.id} · ${d.title} · ${d.status}` }));
  }, [reference, kind]);

  const history = useAsync<Comparison[]>(() => docCompare.list(reference), [reference]);

  const opts = artifacts.data ?? [];
  const enough = !artifacts.error && opts.length >= 2;
  const what = kind === "PROPOSAL_VERSIONS" ? "proposal versions" : "generated documents";
  const changeKind = (k: string) => { setKind(k as Kind); setLeftRef(""); setRightRef(""); setResult(null); };
  const same = !!leftRef && leftRef === rightRef;

  const runCompare = () => compare.run(
    () => docCompare.compare({ kind, subjectRef: reference, leftRef, rightRef }, actor),
    {
      success: (c: Comparison) => `Comparison ${c.comparisonRef} computed — ${c.changed} changed, ${c.added} added, ${c.removed} removed`,
      onDone: (c: Comparison) => { setResult(c); history.reload(); },
    },
  );

  const openComparison = (comparisonRef: string) => open.run(() => docCompare.get(comparisonRef), {
    onDone: (c: Comparison) => { setResult(c); setKind(c.kind as Kind); },
  });

  const historyCols: Col<Comparison>[] = [
    { key: "comparisonRef", header: "Ref", nowrap: true, render: (c) => <span className="ref">{c.comparisonRef}</span> },
    { key: "kind", header: "Kind", render: (c) => kindLabel(c.kind) },
    { key: "pair", header: "Left → Right", nowrap: true, value: (c) => `${c.leftRef} ${c.rightRef}`, render: (c) => <span className="ref">{c.leftRef} → {c.rightRef}</span> },
    { key: "changed", header: "Changed", align: "right" },
    { key: "added", header: "Added", align: "right" },
    { key: "removed", header: "Removed", align: "right" },
    { key: "unchanged", header: "Unchanged", align: "right" },
    { key: "createdBy", header: "By", render: (c) => <span className="ref">{c.createdBy}</span> },
    { key: "createdAt", header: "When", nowrap: true, value: (c) => c.createdAt || "", render: (c) => fmt.dateTime(c.createdAt) },
    {
      key: "open", header: "", sortable: false, filterable: false, csv: false,
      render: (c) => (
        <Button kind="ghost" size="sm" busy={open.busy} ariaLabel={`Open comparison ${c.comparisonRef}`}
          onClick={() => openComparison(c.comparisonRef)}>Open</Button>
      ),
    },
  ];

  return (
    <>
      <Card title="Pick two versions to compare"
        right={<span className="row small"><Unchanged label="SOURCE DOCUMENT · UNCHANGED" /><span className="muted">both versions are read, never written</span></span>}>
        <div className="form-grid">
          <Field label="Artifact kind">
            <Select value={kind} onChange={changeKind} options={KINDS} autoSingle={false} />
          </Field>
          <Field label="Left (baseline)" required>
            <Select value={leftRef} onChange={setLeftRef} placeholder="Select the baseline" options={opts} autoSingle={false} disabled={!enough} />
          </Field>
          <Field label="Right (revised)" required error={same ? "Pick two different versions" : undefined}>
            <Select value={rightRef} onChange={setRightRef} placeholder="Select the revision" options={opts} autoSingle={false} disabled={!enough} />
          </Field>
        </div>
        {!enough && (
          <div className="mt-12">
            <AsyncState q={artifacts} what={what} isEmpty={(o) => o.length < 2}
              empty={kind === "PROPOSAL_VERSIONS"
                ? {
                  title: "At least two proposal versions are needed",
                  sub: "Generate the credit proposal more than once to compare its versions.",
                  action: <NavLink to="creditproposal" kind="button">Open Credit Proposal</NavLink>,
                  glyph: "⇄",
                }
                : {
                  title: "At least two generated documents are needed",
                  sub: "Generate more than one document for this deal to compare them.",
                  action: <NavLink to="docgen" kind="button">Open Document Generation</NavLink>,
                  glyph: "⇄",
                }}>
              {() => null}
            </AsyncState>
          </div>
        )}
        {enough && (
          <div className="row mt-12">
            <Button onClick={runCompare} busy={compare.busy} disabled={!leftRef || !rightRef || same}>Compare</Button>
            <span className="muted small">Left is the baseline, right the revision — the same pair always yields the same diff.</span>
          </div>
        )}
        {compare.refusal && <RefusalNotice message={compare.refusal} kind={compare.refusalKind ?? undefined} />}
      </Card>

      {result && <ComparisonResult c={result} />}

      <Card title="Comparison history" right={<DeterministicBadge label="DETERMINISTIC · READ-ONLY" />}>
        {open.refusal && <RefusalNotice message={open.refusal} kind={open.refusalKind ?? undefined} />}
        <AsyncState q={history} what="comparison history" notFoundIsEmpty isEmpty={(rows) => !rows || rows.length === 0}
          empty={{ glyph: "⇄", title: `No comparisons on ${reference} yet`, sub: "Pick two versions above and compare them." }}>
          {(rows) => (
            <DataTable<Comparison> id="doccompare-history" columns={historyCols} rows={rows}
              rowKey={(c) => c.comparisonRef}
              rowClassName={(c) => (c.comparisonRef === result?.comparisonRef ? "is-selected" : undefined)} />
          )}
        </AsyncState>
      </Card>
    </>
  );
}

function ComparisonResult({ c }: { c: Comparison }) {
  const rows = c.diff ?? [];
  const diffCols: Col<DiffRow>[] = [
    { key: "section", header: "Section", render: (r) => <span className="cmp-section">{r.section}</span> },
    { key: "changeType", header: "Change", render: (r) => <StatusChip status={r.changeType} /> },
  ];
  return (
    <>
      <Card title={`Change table · ${c.comparisonRef}`} sub={`${c.leftLabel} → ${c.rightLabel}`}
        right={
          <div className="cmp-summary">
            <StatusChip status="CHANGED" label={`${c.changed} changed`} />
            <StatusChip status="ADDED" label={`${c.added} added`} />
            <StatusChip status="REMOVED" label={`${c.removed} removed`} />
            <StatusChip status="UNCHANGED" label={`${c.unchanged} unchanged`} />
            <DeterministicBadge label="DETERMINISTIC · READ-ONLY" />
          </div>
        }>
        <DataTable<DiffRow> id="doccompare-diff" minimal columns={diffCols} rows={rows}
          rowKey={(r) => r.section}
          rowClassName={(r) => `cmp-row cmp-${r.changeType.toLowerCase()}`}
          empty={<EmptyState glyph="⇄" title="The two versions have no sections to compare" />} />
      </Card>

      <Card title="Side-by-side" sub="Left (baseline) vs right (revised) — added, removed and changed sections are marked."
        right={<Unchanged label="SOURCE DOCUMENT · UNCHANGED" />}>
        <div className="cmp-sxs">
          <div className="cmp-col">
            <div className="cmp-col-head">{c.leftLabel}</div>
            {rows.filter((r) => r.changeType !== "ADDED").map((r) => <SidePane key={r.section} row={r} side="old" />)}
          </div>
          <div className="cmp-col">
            <div className="cmp-col-head">{c.rightLabel}</div>
            {rows.filter((r) => r.changeType !== "REMOVED").map((r) => <SidePane key={r.section} row={r} side="new" />)}
          </div>
        </div>
      </Card>
    </>
  );
}

function SidePane({ row, side }: { row: DiffRow; side: "old" | "new" }) {
  const value = side === "old" ? row.oldValue : row.newValue;
  return (
    <div className={`cmp-pane cmp-${row.changeType.toLowerCase()}`}>
      <div className="cmp-pane-head">
        <span className="cmp-pane-title">{row.section}</span>
        <StatusChip status={row.changeType} />
      </div>
      {/* ui-contract-allow no-raw-json: oldValue / newValue are always document PROSE — a proposal section's markdown body or a clause's text (DocComparisonService.parseProposalSections / parseDocumentSections, String values only) — so the pre keeps its line breaks, never a serialised object */}
      <pre className="cmp-body">{value || <span className="muted">— (absent)</span>}</pre>
    </div>
  );
}
