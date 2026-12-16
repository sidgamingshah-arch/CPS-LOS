import { useEffect, useRef, useState } from "react";
import { fmt, masters, monitoringArtifacts } from "../api";
import { useApp } from "../app-context";
import { sameActor, sodReason } from "../authz";
import {
  Button, Card, type Col, DataTable, DegradedNotice, EmptyState, EntityPicker, ErrorState, Field, GateButton, HumanBadge,
  KeyValue, LoadingState, Modal, Notice, PageHeader, Panel, RefusalNotice, Select, StatusChip, useAction, useAsync,
  useCounterparty, useFocus,
} from "../ui";
import { SubjectPicker, SubjectRef, type SubjectType, useContextSubject } from "./monitor-subject";

/**
 * Post-disbursement monitoring artifacts — ONE governed lifecycle for every artifact type (call
 * memo · plant/site visit · LCR · QPR · broker review · stock audit · audit note), driven by the
 * MONITORING_ARTIFACT_TYPE master (config-as-data — a new type is a new master row, no code
 * change). Governed records: the workflow gathers monitoring evidence and routes it DRAFT →
 * SUBMITTED → REVIEWED → APPROVED (→ AUTHORIZED) with maker-checker SoD at each gate (reviewer ≠
 * owner, approver ≠ reviewer, authorizer ≠ approver; only the owner edits and submits). It NEVER
 * moves an authoritative figure (ECL / IRAC / exposure).
 */

type Artifact = {
  artifactRef: string; artifactType: string; subjectType?: string; subjectRef?: string;
  title?: string; status: string; owner: string; reviewer?: string; approver?: string;
  sections?: Record<string, any>; masterVersion?: number; requiresAuthorize?: boolean;
  vendorRfq?: boolean; vendorRef?: string; vendorQueryRef?: string;
  reviewNotes?: string; approvalNotes?: string; authorisationNotes?: string;
  updatedAt?: string; createdAt?: string;
};

// ui-contract: allow raw-vocab — no CODE_VALUE domain MONITORING_ARTIFACT_SUBJECT (the artifact API stores OBLIGOR | FACILITY | EXPOSURE)
const ARTIFACT_SUBJECTS: SubjectType[] = [
  { code: "OBLIGOR", kind: "counterparty" },
  { code: "FACILITY", kind: "facility" },
  { code: "EXPOSURE", kind: "exposure" },
];

export default function MonitoringArtifacts() {
  const ctx = useApp();
  const { cpRef } = useCounterparty();
  const artifacts = useAsync(() => monitoringArtifacts.list(), []);
  const [selectedRef, setSelectedRef] = useState<string | null>(null);
  const [showAll, setShowAll] = useState(false);
  const [showCreate, setShowCreate] = useState(false);
  useFocus("artifact", (id) => { setSelectedRef(id); setShowAll(true); });

  const all = (artifacts.data ?? []) as Artifact[];
  const scope = [ctx.ref, cpRef].filter(Boolean) as string[];
  const rows = scope.length > 0 && !showAll ? all.filter((a) => a.subjectRef && scope.includes(a.subjectRef)) : all;
  const pickerItems = rows.map((a) => ({
    id: a.artifactRef, label: a.title || a.artifactRef, sublabel: `${a.artifactRef} · ${a.artifactType}`,
    meta: String(a.status ?? "").replace(/_/g, " "),
  }));

  const detailRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (selectedRef) detailRef.current?.scrollIntoView?.({ block: "start", behavior: "smooth" });
  }, [selectedRef]);

  const cols: Col<Artifact>[] = [
    { key: "artifactRef", header: "Ref", nowrap: true, render: (r) => <span className="ref">{r.artifactRef}</span> },
    { key: "artifactType", header: "Type", render: (r) => String(r.artifactType ?? "").replace(/_/g, " ") },
    { key: "subjectRef", header: "Subject", render: (r) => <SubjectRef type={r.subjectType} id={r.subjectRef} />, value: (r) => r.subjectRef ?? "" },
    { key: "status", header: "Status", nowrap: true, render: (r) => <StatusChip status={r.status} />, value: (r) => r.status ?? "" },
    { key: "owner", header: "Owner", nowrap: true },
    { key: "updatedAt", header: "Updated", nowrap: true, render: (r) => fmt.dateTime(r.updatedAt), value: (r) => r.updatedAt || "" },
  ];

  return (
    <div className="grid">
      <PageHeader lanes={["human"]}
        context={
          <div className="stack">
            <EntityPicker label="Monitoring artifact" items={pickerItems} value={selectedRef}
              onChange={(id) => setSelectedRef(id)} loading={artifacts.loading && all.length === 0} placeholder="Select an artifact" />
            {scope.length > 0 && (
              <div className="row small muted">
                <span>{showAll ? `Showing all ${all.length} artifact(s)` : `Showing artifacts for ${scope.join(" · ")}`}</span>
                <Button kind="subtle" size="sm" onClick={() => setShowAll((v) => !v)}>{showAll ? "Show this context only" : "Show all"}</Button>
              </div>
            )}
          </div>
        }
        actions={<Button onClick={() => setShowCreate(true)}>+ New artifact</Button>} />

      <div className="grid cols-2">
        <div>
        <Card title="Artifacts" sub={`${rows.length} artifact(s) · governed records — ECL / IRAC / exposure are never touched`}>
          {artifacts.error ? (
            <ErrorState what="monitoring artifacts" error={artifacts.error} status={artifacts.errorStatus} onRetry={artifacts.reload} />
          ) : artifacts.loading && !artifacts.data ? (
            <LoadingState label="Loading monitoring artifacts" />
          ) : (
            <DataTable<Artifact> id="monitoring-artifacts" columns={cols} rows={rows} rowKey={(r) => r.artifactRef}
              onRowClick={(r) => setSelectedRef(r.artifactRef)}
              rowClassName={(r) => (r.artifactRef === selectedRef ? "is-selected" : undefined)}
              empty={<EmptyState glyph="◴" title={scope.length && !showAll ? "No artifact in this context" : "No artifacts yet"}
                sub="Open one with + New artifact."
                action={<Button kind="ghost" onClick={() => setShowCreate(true)}>+ New artifact</Button>} />} />
          )}
        </Card>
        </div>
        <div ref={detailRef}>
          {selectedRef ? (
            <ArtifactDetail key={selectedRef} artifactRef={selectedRef} onChange={artifacts.reload} onClose={() => setSelectedRef(null)} />
          ) : (
            <Card title="Artifact">
              <EmptyState glyph="◳" title="Select an artifact" sub="Pick one in the list or the Monitoring artifact picker to edit, submit, review or approve it." />
            </Card>
          )}
        </div>
      </div>

      {showCreate && (
        <Modal title="Open a monitoring artifact"
          sub="Sections are materialised from the MONITORING_ARTIFACT_TYPE master and its version is pinned. You are the owner."
          onClose={() => setShowCreate(false)}>
          <CreateArtifact onDone={(ref) => { artifacts.reload(); setSelectedRef(ref); setShowCreate(false); }} />
        </Modal>
      )}
    </div>
  );
}

function CreateArtifact({ onDone }: { onDone: (ref: string) => void }) {
  const ctx = useApp();
  const act = useAction();
  const types = useAsync(() => masters.list("MONITORING_ARTIFACT_TYPE"), []);
  const [artifactType, setArtifactType] = useState("");
  const [subjectType, setSubjectType] = useState("OBLIGOR");
  const kind = ARTIFACT_SUBJECTS.find((t) => t.code === subjectType)?.kind;
  const [subjectPick, setSubjectPick] = useState<string | null>(null);
  const contextSubject = useContextSubject(kind);
  const subjectRef = subjectPick ?? contextSubject;
  const [title, setTitle] = useState("");
  const [tried, setTried] = useState(false);
  const errors = {
    type: artifactType ? null : "Choose the artifact type",
    subject: subjectRef ? null : "Choose the subject this artifact monitors",
  };

  const create = () => {
    setTried(true);
    if (errors.type || errors.subject) return;
    act.run(() => monitoringArtifacts.create({ artifactType, subjectType, subjectRef, title: title.trim() || undefined }, ctx.actor), {
      success: (a: any) => `Created ${a.artifactRef} (DRAFT)`,
      onDone: (a: any) => { if (a?.artifactRef) onDone(a.artifactRef); },
    });
  };

  return (
    <div className="stack">
      {act.refusal && <RefusalNotice message={act.refusal} />}
      {types.error && <ErrorState what="artifact types (MONITORING_ARTIFACT_TYPE master)" error={types.error} status={types.errorStatus} onRetry={types.reload} />}
      <div className="form-grid">
        <Field label="Artifact type" required error={tried ? errors.type : null} hint="From the MONITORING_ARTIFACT_TYPE master">
          <Select value={artifactType} onChange={setArtifactType} placeholder="Select a type" autoSingle={false}
            options={((types.data ?? []) as any[]).map((t) => ({ code: t.recordKey, label: String(t.recordKey).replace(/_/g, " ") }))} />
        </Field>
        <SubjectPicker types={ARTIFACT_SUBJECTS} type={subjectType} onType={setSubjectType} value={subjectRef}
          onValue={setSubjectPick} error={tried ? errors.subject : null} />
        <Field label="Title" hint="Optional — defaults to the artifact type">
          <input value={title} onChange={(e) => setTitle(e.target.value)} />
        </Field>
      </div>
      <div className="row">
        <Button onClick={create} busy={act.busy}>Create draft</Button>
      </div>
    </div>
  );
}

function ArtifactDetail({ artifactRef, onChange, onClose }: { artifactRef: string; onChange: () => void; onClose: () => void }) {
  const ctx = useApp();
  const act = useAction();
  const view = useAsync(() => monitoringArtifacts.get(artifactRef), [artifactRef]);
  const a: Artifact | null = (view.data as any)?.artifact ?? null;
  const vendorQuery = (view.data as any)?.vendorQuery ?? null;
  const [sectionEdits, setSectionEdits] = useState<Record<string, string>>({});
  useEffect(() => {
    const edits: Record<string, string> = {};
    Object.entries(a?.sections || {}).forEach(([k, cell]: [string, any]) => {
      edits[k] = (cell && typeof cell === "object" ? cell.content : cell) || "";
    });
    setSectionEdits(edits);
  }, [a?.artifactRef, a?.updatedAt]); // eslint-disable-line react-hooks/exhaustive-deps

  if (view.errorStatus === 404) return <Notice kind="warn">Record {artifactRef} not found.</Notice>;
  if (view.error) return <ErrorState what={`artifact ${artifactRef}`} error={view.error} status={view.errorStatus} onRetry={view.reload} />;
  if (!a) return <LoadingState label={`Loading ${artifactRef}`} />;

  const reload = () => { view.reload(); onChange(); };
  const isOwner = sameActor(ctx.actor, a.owner);
  const ownerReason = isOwner ? null : `Only the owner (${a.owner}) may edit or submit this artifact`;
  const isDraft = a.status === "DRAFT";

  const saveSections = () => {
    const sections: Record<string, any> = {};
    Object.entries(a.sections || {}).forEach(([k, cell]: [string, any]) => {
      const label = cell && typeof cell === "object" ? cell.label : k;
      sections[k] = { label, content: sectionEdits[k] ?? "" };
    });
    act.run(() => monitoringArtifacts.updateSections(a.artifactRef, sections, ctx.actor), { success: "Sections saved", reload });
  };
  const submit = () => act.run(() => monitoringArtifacts.submit(a.artifactRef, ctx.actor), {
    confirm: { title: `Submit ${a.artifactRef} for review`, body: "Sections lock once submitted. A different person reviews it.", confirmLabel: "Submit for review" },
    success: `${a.artifactRef} submitted for review`, reload,
  });
  const note = (verb: string) => [{ name: "notes", label: `${verb} note (optional)`, kind: "textarea" as const }];
  const review = () => act.run((v) => monitoringArtifacts.review(a.artifactRef, String(v?.notes ?? "").trim(), ctx.actor), {
    confirm: { title: `Review ${a.artifactRef}`, body: `Records you as the reviewer. The owner (${a.owner}) cannot review it.`, confirmLabel: "Record review", fields: note("Review") },
    success: `${a.artifactRef} reviewed`, reload,
  });
  const approve = () => act.run((v) => monitoringArtifacts.approve(a.artifactRef, String(v?.notes ?? "").trim(), ctx.actor), {
    confirm: { title: `Approve ${a.artifactRef}`, body: `Approves the reviewed artifact. The reviewer (${a.reviewer ?? "—"}) cannot approve it.`, confirmLabel: "Approve", fields: note("Approval") },
    success: `${a.artifactRef} approved`, reload,
  });
  const authorize = () => act.run((v) => monitoringArtifacts.authorize(a.artifactRef, String(v?.notes ?? "").trim(), ctx.actor), {
    confirm: { title: `Authorize ${a.artifactRef}`, body: `Authorization is the terminal state. The approver (${a.approver ?? "—"}) cannot authorize it.`, confirmLabel: "Authorize", fields: note("Authorization") },
    success: `${a.artifactRef} authorized`, reload,
  });

  const reviewReason = sodReason(ctx.actor, { maker: a.owner, rule: "REVIEWER ≠ OWNER", makerRole: "owner" });
  const approveReason = sodReason(ctx.actor, { maker: a.reviewer, rule: "APPROVER ≠ REVIEWER", makerRole: "reviewer" });
  const authorizeReason = sodReason(ctx.actor, { maker: a.approver, rule: "AUTHORIZER ≠ APPROVER", makerRole: "approver" });

  return (
    <Card title={`${a.artifactRef} · ${String(a.artifactType).replace(/_/g, " ")}`}
      sub={`${a.title || ""} · master v${a.masterVersion ?? 0}${a.requiresAuthorize ? " · requires authorization" : ""}`}
      right={<div className="row gap-6"><StatusChip status={a.status} /><Button kind="ghost" size="sm" onClick={onClose}>Close</Button></div>}>
      <div className="stack">
        <KeyValue items={[
          ["Subject", <SubjectRef key="s" type={a.subjectType} id={a.subjectRef} />],
          ["Owner", a.owner],
          ["Reviewer", a.reviewer ?? "—"],
          ["Approver", a.approver ?? "—"],
          ...(a.reviewNotes ? [["Review note", a.reviewNotes] as [string, string]] : []),
          ...(a.approvalNotes ? [["Approval note", a.approvalNotes] as [string, string]] : []),
          ...(a.authorisationNotes ? [["Authorization note", a.authorisationNotes] as [string, string]] : []),
        ]} />
        <Notice kind="gate" lane="human" laneLabel="MAKER-CHECKER">
          The owner drafts and submits; a different person reviews, a third approves
          {a.requiresAuthorize ? ", and a fourth authorizes" : ""}. Each step is a named human, audited.
        </Notice>
        {act.refusal && <RefusalNotice message={act.refusal} />}

        {Object.entries(a.sections || {}).map(([k, cell]: [string, any]) => {
          const label = cell && typeof cell === "object" ? cell.label : k;
          return (
            <Field key={k} label={label}>
              <textarea rows={3} disabled={!isDraft || !isOwner} value={sectionEdits[k] ?? ""}
                onChange={(e) => setSectionEdits({ ...sectionEdits, [k]: e.target.value })}
                placeholder={isDraft ? "Monitoring notes" : "Locked after submission"} />
            </Field>
          );
        })}

        <div className="row">
          {isDraft && <GateButton kind="subtle" allowed={isOwner} reason={ownerReason} onClick={saveSections} busy={act.busy}>Save sections</GateButton>}
          {isDraft && <GateButton allowed={isOwner} reason={ownerReason} onClick={submit} busy={act.busy}>Submit for review…</GateButton>}
          {a.status === "SUBMITTED" && <GateButton allowed={!reviewReason} reason={reviewReason} onClick={review} busy={act.busy}>Review…</GateButton>}
          {a.status === "REVIEWED" && <GateButton allowed={!approveReason} reason={approveReason} onClick={approve} busy={act.busy}>Approve…</GateButton>}
          {a.status === "APPROVED" && a.requiresAuthorize && (
            <GateButton allowed={!authorizeReason} reason={authorizeReason} onClick={authorize} busy={act.busy}>Authorize…</GateButton>
          )}
        </div>

        {a.vendorRfq && (
          <>
            <hr className="hr" />
            <VendorRfq a={a} vendorQuery={vendorQuery} onDone={reload} />
          </>
        )}
      </div>
    </Card>
  );
}

function VendorRfq({ a, vendorQuery, onDone }: { a: Artifact; vendorQuery: any; onDone: () => void }) {
  const ctx = useApp();
  const act = useAction();
  const vendors = useAsync(() => (a.vendorQueryRef ? Promise.resolve([] as any[]) : masters.list("VENDOR_MASTER")), [a.vendorQueryRef]);
  const [vendorId, setVendorId] = useState("");
  const [question, setQuestion] = useState("");
  const raise = () => act.run(() => monitoringArtifacts.vendorRfq(a.artifactRef, vendorId, question.trim(), ctx.actor), {
    success: `Vendor RFQ raised to ${vendorId}`, reload: onDone,
  });
  return (
    <Panel title="Vendor RFQ (stock audit)" right={<HumanBadge label="NAMED HUMAN DECIDES" />}>
      {a.vendorQueryRef ? (
        <div className="stack">
          <div className="small">
            Query <span className="ref">{a.vendorQueryRef}</span> raised to vendor <b>{a.vendorRef}</b>
            {vendorQuery?.thread && <> · <StatusChip status={vendorQuery.thread.status} /></>}
          </div>
          {(vendorQuery?.messages ?? []).length > 0 && (
            <ul>
              {vendorQuery.messages.map((m: any) => (
                <li key={m.id}><b>{m.author}</b>{m.inbound ? " (inbound)" : ""}: {m.body}</li>
              ))}
            </ul>
          )}
        </div>
      ) : (
        <div className="stack">
          {act.refusal && <RefusalNotice message={act.refusal} />}
          {vendors.error && <DegradedNotice source="VENDOR_MASTER" error={vendors.error}>no vendor can be chosen until it loads</DegradedNotice>}
          <div className="form-grid">
            <Field label="Vendor" required hint="Chosen from VENDOR_MASTER — never auto-selected">
              <Select value={vendorId} onChange={setVendorId} placeholder="Select a vendor" autoSingle={false}
                options={((vendors.data ?? []) as any[]).map((v) => ({ code: v.recordKey, label: v.payload?.name ? `${v.recordKey} · ${v.payload.name}` : v.recordKey }))} />
            </Field>
            <Field label="Question" hint="Optional">
              <input value={question} onChange={(e) => setQuestion(e.target.value)} />
            </Field>
          </div>
          <div className="row">
            <Button kind="ghost" onClick={raise} disabled={!vendorId} busy={act.busy}>Raise RFQ</Button>
          </div>
        </div>
      )}
    </Panel>
  );
}
