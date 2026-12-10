import { useEffect, useState, type ReactNode } from "react";
import { annexures, masters, fmt } from "../api";
import { useApp } from "../app-context";
import { sameActor, sodReason } from "../authz";
import {
  Button, Card, DataTable, DegradedNotice, EmptyState, ErrorState, Field, GateButton, GovFlow, HumanBadge, KeyValue,
  LoadingState, NavLink, Notice, PageHeader, ProvenanceBadge, RefusalNotice, RequireDeal, RichText, Select,
  StatusChip, SubjectLink, DealInboxTabs, Unchanged, useAction, useAiCapability, useAsync, useFocus,
} from "../ui";
import type { Col } from "../ui";

/**
 * CAM annexures (CLoM R1-09) — ONE master-driven authoring lifecycle for every annexure
 * type (CRI sheet · industry-scenario · ESG · exchange-risk · project-deferment ·
 * group-analysis), driven by the ANNEXURE_TYPE master (config-as-data — a new type is a
 * new master row, no code change). Sections are materialised from the master template and
 * the master version is pinned. An author drafts the sections (optionally with a governed
 * draft at the model boundary, which fills empty sections only when a model returned text),
 * then the workflow routes DRAFT → SUBMITTED → REVIEWED → APPROVED (or → REJECTED) with
 * maker-checker SoD (reviewer / approver ≠ author). It NEVER moves the deal's grade / PD / spread.
 *
 * Provenance: each section's badge follows the annexure's persisted `sectionProvenance[key]`
 * ({source: AI | AUTHOR, llmDrafted, by, at}): AI → AI-DRAFTED, AUTHOR → the author wrote it. With
 * no persisted entry (an untouched section, an annexure written before the column existed, or a
 * service that predates it) a section shows AI-DRAFTED only for a draft this session observed, and
 * every other filled section is PROVENANCE NOT STATED.
 */

type Annexure = {
  annexureRef: string; annexureType: string; subjectType?: string; subjectRef?: string;
  title?: string; status: string; author: string; reviewer?: string;
  sections?: Record<string, any>; typeVersion?: number; advisory?: boolean;
  reviewNotes?: string; rejectReason?: string; approvedBy?: string; rejectedBy?: string;
  updatedAt?: string; createdAt?: string;
  /** Who wrote each section's current content (decision V99.5); null / absent = not recorded. */
  sectionProvenance?: Record<string, { source?: string; llmDrafted?: boolean; by?: string; at?: string; model?: string } | null> | null;
};

/** The persisted source of one section's content: "AI", "AUTHOR", or null when none is recorded. */
const sectionSource = (a: Annexure, k: string): "AI" | "AUTHOR" | null => {
  const p = (a.sectionProvenance ?? {})[k];
  const s = p && typeof p === "object" ? String(p.source ?? "").toUpperCase() : "";
  return s === "AI" || s === "AUTHOR" ? s : null;
};

const CAPABILITY = "commentary"; // CAPABILITY_CONTROLS "annexures.draft"
const RULE = "REVIEWER ≠ AUTHOR";
const OPEN = new Set(["DRAFT", "SUBMITTED", "REVIEWED"]);
const cellText = (cell: any) => String((cell && typeof cell === "object" ? cell.content : cell) || "");

export default function Annexures() {
  return (
    <div className="grid">
      <PageHeader context="deal" lanes={["ai", "human"]} aiCapability={CAPABILITY}
        actions={<NavLink to="creditproposal" kind="chip">Credit Proposal →</NavLink>} />
      <RequireDeal title="Pick a deal to author its annexures">
        {(ref) => <AnnexureBody reference={ref} />}
      </RequireDeal>
    </div>
  );
}

function AnnexureBody({ reference }: { reference: string }) {
  const { actor, setDeal } = useApp();
  const [tab, setTab] = useState<"deal" | "open">("deal");
  const rows = useAsync<Annexure[]>(
    () => (tab === "deal" ? annexures.list({ subjectRef: reference }) : annexures.list()),
    [tab, reference],
  );
  const types = useAsync<any[]>(() => masters.list("ANNEXURE_TYPE"), []);
  const [selectedRef, setSelectedRef] = useState<string | null>(null);
  const [annexureType, setAnnexureType] = useState("");
  const [title, setTitle] = useState("");
  const create = useAction();

  const list = (rows.data ?? []).filter((r) => tab === "deal" || OPEN.has(r.status));
  // The deal's single annexure auto-selects; a focused record wins (useFocus below).
  useEffect(() => {
    if (tab === "deal" && !selectedRef && rows.data && rows.data.length === 1) setSelectedRef(rows.data[0].annexureRef);
  }, [tab, rows.data, selectedRef]);
  useFocus("annexure", (v) => { setTab("open"); setSelectedRef(v); });

  const cols: Col<Annexure>[] = [
    { key: "annexureRef", header: "Ref", nowrap: true, render: (r) => <span className="ref">{r.annexureRef}</span> },
    { key: "annexureType", header: "Type", render: (r) => typeLabel(types.data, r.annexureType) },
    { key: "subjectRef", header: "Deal", nowrap: true, render: (r) => (r.subjectRef ? <SubjectLink type="Application" id={r.subjectRef} /> : "—") },
    { key: "title", header: "Title", render: (r) => r.title || "—" },
    { key: "status", header: "Status", render: (r) => <StatusChip status={r.status} /> },
    { key: "author", header: "Author", render: (r) => <span className="ref">{r.author}</span> },
    { key: "reviewer", header: "Reviewer", render: (r) => r.reviewer || "—" },
    { key: "updatedAt", header: "Updated", nowrap: true, render: (r) => fmt.dateTime(r.updatedAt), value: (r) => r.updatedAt || "" },
  ];

  return (
    <>
      <Card title="New annexure" sub="Sections are materialised from the ANNEXURE_TYPE master and its version is pinned."
        right={<GovFlow lane="human" ai="AUTHOR WRITES" human={`SoD · ${RULE}`} note="figures quoted verbatim" />}>
        {types.error && <DegradedNotice source="ANNEXURE_TYPE master" error={types.error}>annexure types cannot be listed</DegradedNotice>}
        <div className="form-grid">
          <Field label="Annexure type" required hint="Driven by the ANNEXURE_TYPE master">
            <Select value={annexureType} onChange={setAnnexureType} placeholder="Select a type" autoSingle={false}
              options={(types.data ?? []).map((t: any) => ({ code: t.recordKey, label: t.payload?.label ? `${t.payload.label} · ${t.recordKey}` : t.recordKey }))} />
          </Field>
          <Field label="Deal">
            <span className="ref">{reference}</span>
          </Field>
          <Field label="Title (optional)"><input value={title} onChange={(e) => setTitle(e.target.value)} /></Field>
        </div>
        <div className="row">
          <Button busy={create.busy} disabled={!annexureType}
            onClick={() => create.run(() => annexures.create({ annexureType, subjectType: "APPLICATION", subjectRef: reference, title: title.trim() }, actor), {
              success: (a: any) => `Created ${a.annexureRef} as DRAFT`,
              onDone: (a: any) => { setTitle(""); setTab("deal"); rows.reload(); setSelectedRef(a.annexureRef); },
            })}>Create draft</Button>
        </div>
        {create.refusal && <RefusalNotice message={create.refusal} kind={create.refusalKind ?? undefined} />}
      </Card>

      <Card title="Annexures" right={<span className="row small"><Unchanged label="OF RECORD · UNCHANGED" /><span className="muted">deal grade / PD / spread</span></span>}>
        <div className="stack">
          <DealInboxTabs inboxKey="open" active={tab} onChange={(k) => { setTab(k); setSelectedRef(null); }}
            count={tab === "open" && rows.data ? list.length : null} />
          {rows.error ? <ErrorState what="annexures" error={rows.error} status={rows.errorStatus} onRetry={rows.reload} />
            : (
              <DataTable<Annexure> id="annexures" columns={cols} rows={list} loading={rows.loading && !rows.data}
                rowKey={(r) => r.annexureRef}
                onRowClick={(r) => { if (r.subjectRef && r.subjectRef !== reference) setDeal(r.subjectRef); setSelectedRef(r.annexureRef); }}
                rowClassName={(r) => (r.annexureRef === selectedRef ? "is-selected" : undefined)}
                empty={<EmptyState glyph="◴" title={tab === "deal" ? `No annexures on ${reference} yet` : "No open annexures"}
                  sub={tab === "deal" ? "Create a draft above." : undefined} />} />
            )}
        </div>
      </Card>

      {selectedRef && <AnnexureDetail key={selectedRef} annexureRef={selectedRef} typeName={(t) => typeLabel(types.data, t)}
        onClose={() => setSelectedRef(null)} onChanged={rows.reload} />}
    </>
  );
}

function typeLabel(types: any[] | null, key: string): string {
  const t = (types ?? []).find((x: any) => x.recordKey === key);
  return t?.payload?.label || key;
}

function AnnexureDetail({ annexureRef, typeName, onClose, onChanged }: {
  annexureRef: string; typeName: (t: string) => string; onClose: () => void; onChanged: () => void;
}) {
  const { actor } = useApp();
  const aiOn = useAiCapability(CAPABILITY);
  const detail = useAsync<Annexure>(() => annexures.get(annexureRef), [annexureRef]);
  const { run, busy, refusal, refusalKind } = useAction();
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [aiDrafted, setAiDrafted] = useState<Set<string>>(new Set());
  const [hint, setHint] = useState("");

  useEffect(() => {
    const e: Record<string, string> = {};
    Object.entries(detail.data?.sections || {}).forEach(([k, cell]) => { e[k] = cellText(cell); });
    setEdits(e);
  }, [detail.data]);

  if (detail.loading && !detail.data) return <Card title={annexureRef}><LoadingState label={`Loading ${annexureRef}`} /></Card>;
  if (detail.error) {
    return detail.errorStatus === 404
      ? <Notice kind="warn" title={`Record ${annexureRef} not found`}><Button kind="ghost" size="sm" onClick={onClose}>Close</Button></Notice>
      : <ErrorState what={`annexure ${annexureRef}`} error={detail.error} status={detail.errorStatus} onRetry={detail.reload} />;
  }
  const a = detail.data;
  if (!a) return null;
  const isDraft = a.status === "DRAFT";
  const isAuthor = sameActor(actor, a.author);
  const canEdit = isDraft && isAuthor;
  // The server lets only the author edit, draft or submit (AnnexureService: forbiddenAutonomy).
  const authorOnly = `Only the author (${a.author}) edits, drafts or submits this annexure`;
  const sod = sodReason(actor, { maker: a.author, rule: RULE, makerRole: "author" });
  const done = () => { detail.reload(); onChanged(); };

  const cells = () => {
    const sections: Record<string, any> = {};
    Object.entries(a.sections || {}).forEach(([k, cell]: [string, any]) => {
      sections[k] = { title: cell && typeof cell === "object" ? cell.title : k, content: edits[k] ?? "" };
    });
    return sections;
  };

  const aiDraft = () => {
    // Remember which sections are empty NOW — those are the only ones the server drafts.
    const emptyBefore = Object.keys(edits).filter((k) => !(edits[k] ?? "").trim());
    return run(async () => {
      await annexures.updateSections(a.annexureRef, { sections: cells(), aiDraft: true, hint: hint.trim() || undefined }, actor);
      const refreshed = await annexures.get(a.annexureRef);
      const filled = new Set(aiDrafted);
      let newly = 0;
      emptyBefore.forEach((k) => { if (cellText((refreshed.sections || {})[k]).trim()) { filled.add(k); newly += 1; } });
      setAiDrafted(filled);
      return newly;
    }, {
      // A section comes back filled only when a model returned text (no deterministic fallback on
      // this path), so the message follows the same observation the per-section chips do.
      success: (newly: number) => (newly > 0
        ? `A model drafted ${newly} empty section(s) — advisory, review before submit`
        : "No model is configured, or it returned nothing — the empty sections are yours to write"),
      reload: done,
    });
  };

  return (
    <Card title={`${a.annexureRef} · ${typeName(a.annexureType)}`}
      right={<div className="row"><StatusChip status={a.status} /><Button kind="ghost" size="sm" onClick={onClose}>Close</Button></div>}>
      <div className="stack">
        <KeyValue items={[
          ["Deal", a.subjectRef ? <SubjectLink type="Application" id={a.subjectRef} /> : "—"],
          ["Title", a.title || "—"],
          ["Master version", `v${a.typeVersion ?? 0}`],
          ["Author", <span className="ref">{a.author}</span>],
          ...(a.reviewer ? [["Reviewer", <span className="ref">{a.reviewer}</span>] as [string, ReactNode]] : []),
          ...(a.approvedBy ? [["Approved by", <span className="ref">{a.approvedBy}</span>] as [string, ReactNode]] : []),
          ...(a.rejectedBy ? [["Rejected by", <span className="ref">{a.rejectedBy}</span>] as [string, ReactNode]] : []),
          ...(a.status === "REJECTED" && a.rejectReason ? [["Rejection reason", a.rejectReason] as [string, string]] : []),
        ]} />

        {Object.entries(a.sections || {}).map(([k, cell]: [string, any]) => {
          const label = cell && typeof cell === "object" ? cell.title : k;
          const hasText = !!(edits[k] ?? "").trim();
          const src = sectionSource(a, k);
          const by = (a.sectionProvenance ?? {})[k]?.by;
          return (
            <div key={k} className="anx-section">
              <div className="anx-sec-label">
                <span className="lbl">{label}</span>
                {/* The persisted sectionProvenance wins; without it, the session-observed draft path. */}
                {src === "AI" ? <ProvenanceBadge modelDrafted={src === "AI"} aiLabel="AI-DRAFTED" />
                  : src === "AUTHOR" ? <span title={by ? `Written by ${by}` : "Written by the author"}><HumanBadge label="AUTHOR" /></span>
                  /* ui-contract: allow ai-badge-needs-reason — observed this session: the server fills an empty section only when a model returned text (no deterministic fallback on this path); otherwise NOT STATED */
                  : aiDrafted.has(k) ? <ProvenanceBadge modelDrafted aiLabel="AI-DRAFTED" /> : hasText ? <ProvenanceBadge modelDrafted={undefined} /> : null}
              </div>
              <RichText rows={4} disabled={!canEdit} value={edits[k] ?? ""} ariaLabel={label}
                onChange={(v) => setEdits((e) => ({ ...e, [k]: v }))}
                placeholder={canEdit ? "Enter annexure content" : isDraft ? `Only the author (${a.author}) writes this section` : "(locked)"} />
            </div>
          );
        })}

        {isDraft && (
          aiOn ? (
            <div className="stack">
              {/* client-side only — server does not enforce (backend follow-up: an ANNEXURE capability). */}
              <div className="form-grid">
                <Field label="Draft hint (optional)">
                  <input value={hint} onChange={(e) => setHint(e.target.value)} placeholder="What a model draft should focus on" disabled={!isAuthor} />
                </Field>
              </div>
              <div className="row">
                <GateButton kind="subtle" allowed={isAuthor} reason={authorOnly} busy={busy} onClick={aiDraft}>Draft empty sections</GateButton>
                <span className="muted small">Fills empty sections only when a model is configured · the author reviews before submit</span>
              </div>
            </div>
          ) : (
            <Notice kind="info">
              AI capability {CAPABILITY} is switched off — <NavLink to="governance" opts={{ focus: `capability:${CAPABILITY}` }}>see AI Governance</NavLink>.
              Write the sections yourself; every review gate is unchanged.
            </Notice>
          )
        )}

        <div className="row">
          {isDraft && (
            // The visible reason sits on Submit beside it; Save carries it as its title.
            <GateButton kind="subtle" allowed={isAuthor} reason={null} title={authorOnly} busy={busy}
              onClick={() => run(() => annexures.updateSections(a.annexureRef, { sections: cells() }, actor), {
                success: "Sections saved", reload: done,
              })}>Save sections</GateButton>
          )}
          {isDraft && (
            <GateButton allowed={isAuthor} reason={authorOnly} busy={busy}
              onClick={() => run(() => annexures.submit(a.annexureRef, actor), {
                confirm: { title: `Submit ${a.annexureRef}`, confirmLabel: "Submit for approval",
                  body: "Sections lock after submission. Save any edits first." },
                success: `${a.annexureRef} submitted`, reload: done,
              })}>Submit for approval</GateButton>
          )}
          {a.status === "SUBMITTED" && (
            <GateButton allowed={!sod} reason={sod} busy={busy}
              onClick={() => run((i) => annexures.review(a.annexureRef, String(i?.note ?? "").trim(), actor), {
                confirm: { title: `Review ${a.annexureRef}`, confirmLabel: "Mark reviewed",
                  fields: [{ name: "note", label: "Review notes (optional)", kind: "textarea" }] },
                success: `${a.annexureRef} reviewed`, reload: done,
              })}>Review</GateButton>
          )}
          {a.status === "REVIEWED" && (
            <GateButton allowed={!sod} reason={sod} busy={busy}
              onClick={() => run((i) => annexures.approve(a.annexureRef, String(i?.note ?? "").trim(), actor), {
                confirm: { title: `Approve ${a.annexureRef}`, confirmLabel: "Approve",
                  fields: [{ name: "note", label: "Note (optional)", kind: "textarea" }] },
                success: `${a.annexureRef} approved`, reload: done,
              })}>Approve</GateButton>
          )}
          {(a.status === "SUBMITTED" || a.status === "REVIEWED") && (
            <GateButton kind="danger" allowed={!sod} reason={sod} busy={busy}
              onClick={() => run((i) => annexures.reject(a.annexureRef, String(i?.reason ?? "").trim(), actor), {
                confirm: { title: `Reject ${a.annexureRef}`, confirmLabel: "Reject", tone: "danger",
                  fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }] },
                success: `${a.annexureRef} rejected`, reload: done,
              })}>Reject</GateButton>
          )}
          {!isDraft && <HumanBadge label={`SoD · ${RULE}`} />}
        </div>
        {refusal && <RefusalNotice message={refusal} rule={refusalKind === "sod" ? RULE : undefined} kind={refusalKind ?? undefined} />}
      </div>
    </Card>
  );
}
