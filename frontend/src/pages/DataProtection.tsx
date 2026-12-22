/**
 * Data protection (G3, the Digital Personal Data Protection Act 2023) — the admin screen over counterparty-service's
 * data-protection hub and the governed masters:
 *
 *  - Overview: the masters (PROCESSING_PURPOSE, CONSENT_RECORD, RETENTION_RULE, LEGAL_HOLD, PII_MASKING_POLICY), each
 *    READ / NOT STATED, and every service's personal-data inventory (a service that cannot be read is NOT STATED,
 *    never zero); the masking policy in force for the signed-in reader.
 *  - Purposes · Consents · Retention & holds: the governed records (maker-checker — a capture here is a submission a
 *    second person approves on Master Data); a consent's withdrawal is a new version of the record.
 *  - Retention sweeps: a dry run (PREVIEWED) per service and category — due, not yet due, not eligible, held — that
 *    changes nothing; execution only on a second person's approval (never the requester), each row re-checked.
 *  - Data-subject requests: the register (access / correction / erasure, received and due dates, a named handler);
 *    a read-only export across services (a labelled JSON download); an erasure assessed per row, proposed by the
 *    handler and executed on a second person's approval, refused with the reason under a retention obligation.
 *
 * Nothing here changes a figure of record, and no audit trail is ever in scope.
 */
import { useState } from "react";
import { masters, privacy } from "../api";
import { useApp } from "../app-context";
import {
  Button, Card, DataTable, Field, GateButton, KeyValue, Notice, PageHeader, Panel, RefusalNotice, Select, StatusChip, Tabs,
  humanizeKey, plainText, useAction, useAsync, type Col,
} from "../ui";
import { usePiiPolicy, isUnmasked } from "../pii";

const TABS = [
  { key: "overview", label: "Overview" }, { key: "purposes", label: "Purposes" }, { key: "consents", label: "Consents" },
  { key: "retention", label: "Retention & holds" }, { key: "sweeps", label: "Retention sweeps" },
  { key: "requests", label: "Data-subject requests" },
];
// ui-contract: allow raw-vocab — DSR request types are the hub's own vocabulary (DataProtectionHubService.REQUEST_TYPES)
const REQUEST_TYPES = [{ code: "ACCESS", label: "Access" }, { code: "CORRECTION", label: "Correction" }, { code: "ERASURE", label: "Erasure" }];
// ui-contract: allow raw-vocab — completion outcomes are the hub's own vocabulary (DataProtectionHubService.OUTCOMES)
const OUTCOMES = [{ code: "FULFILLED", label: "Fulfilled" }, { code: "PARTIALLY_FULFILLED", label: "Partially fulfilled" },
  { code: "REFUSED", label: "Refused" }];

function download(name: string, data: unknown) {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

export default function DataProtection() {
  const [tab, setTab] = useState("overview");
  return (
    <div className="stack">
      <PageHeader lanes={["human", "det"]} context="config" />
      <Tabs tabs={TABS} active={tab} onChange={setTab} />
      {tab === "overview" && <OverviewTab />}
      {tab === "purposes" && <MasterList type="PROCESSING_PURPOSE" title="Processing purposes"
        sub="Why personal data is processed, per data category, with its lawful basis (purpose limitation). Edits are maker-checker on Master Data." />}
      {tab === "consents" && <ConsentsTab />}
      {tab === "retention" && <RetentionTab />}
      {tab === "sweeps" && <SweepsTab />}
      {tab === "requests" && <RequestsTab />}
    </div>
  );
}

/* ------------------------------------------------------------------ overview */

function OverviewTab() {
  const { roles, actor } = useApp();
  const ov = useAsync<any>(() => privacy.overview(), []);
  const pii = usePiiPolicy(actor);
  const mastersRows = Object.entries(ov.data?.masters ?? {}).map(([k, v]: [string, any]) => ({ type: k, ...v }));
  const services = (ov.data?.services ?? []) as any[];
  const inv = services.flatMap((s) => ((s.inventory?.categories ?? []) as any[]).map((c) => ({ service: s.service, ...c })));
  return (
    <>
      <Card title="Governed masters" sub={ov.data?.statement}>
        {ov.error && <Notice kind="err" title="Couldn't read the data-protection hub">{ov.error}</Notice>}
        <DataTable id="dp-masters" minimal rows={mastersRows} rowKey={(r: any) => r.type} columns={[
          { key: "type", header: "Master", render: (r: any) => humanizeKey(r.type) },
          { key: "state", header: "State", render: (r: any) => <StatusChip status={r.state} /> },
          { key: "count", header: "Active records", align: "right", render: (r: any) => (r.count == null ? "Not stated" : r.count) },
          { key: "reason", header: "Reason", render: (r: any) => r.reason ?? "" },
        ]} />
      </Card>
      <Card title="Personal data held, per service"
        sub="Each service declares its own categories in code; a service that cannot be read is NOT STATED. The audit trail is never a category.">
        <DataTable id="dp-inventory" rows={inv} rowKey={(r: any) => `${r.service}:${r.dataCategory}`} columns={[
          { key: "service", header: "Service" },
          { key: "dataCategory", header: "Category", render: (r: any) => humanizeKey(r.dataCategory) },
          { key: "table", header: "Table", nowrap: true },
          { key: "rows", header: "Rows", align: "right", render: (r: any) => (r.rows == null ? "Not stated" : r.rows) },
          { key: "anonymisedColumns", header: "Anonymised on retention", render: (r: any) => (r.anonymisedColumns ?? []).join(", ") },
          { key: "note", header: "Holds" },
        ]} />
        {services.filter((s) => s.state !== "READ").length > 0 && (
          <Notice kind="warn" title="Not stated">
            {services.filter((s) => s.state !== "READ").map((s) => `${s.service}: ${s.reason}`).join(" · ")}
          </Notice>
        )}
      </Card>
      <Card title="PII masking in lists" sub="Fields the governed PII_MASKING_POLICY names are masked in every list for a reader without one of its unmasked roles. Display only; nothing stored changes.">
        <KeyValue keyPrefix="pii" items={[
          ["Policy", pii.source === "MASTER" ? "PII_MASKING_POLICY / DEFAULT (governed)" : "Built-in default (the master could not be read)"],
          ["Identifiers", pii.policy.identifiers.map((i) => `${i.label ?? i.kind} (${i.fields.join(", ")})`).join(" · ")],
          ["Shown in full to", pii.policy.unmaskedRoles.join(", ")],
          ["You", isUnmasked(pii.policy, roles) ? "see identifiers in full" : "see identifiers masked"],
        ]} />
      </Card>
    </>
  );
}

/* ------------------------------------------------------------------ masters */

function MasterList({ type, title, sub, extra }: { type: string; title: string; sub: string; extra?: Col<any>[] }) {
  const recs = useAsync<any[]>(() => masters.list(type), [type]);
  const cols: Col<any>[] = [
    { key: "recordKey", header: "Key", nowrap: true },
    ...(extra ?? [{ key: "payload", header: "Record", render: (r: any) => <span className="small">{plainText(r.payload)}</span>,
      value: (r: any) => plainText(r.payload) }]),
    { key: "version", header: "Version", align: "right" },
    { key: "maker", header: "Captured by" },
    { key: "checker", header: "Approved by" },
  ];
  return (
    <Card title={title} sub={sub}>
      {recs.error && <Notice kind="err" title={`Couldn't read ${type}`}>{recs.error}</Notice>}
      <DataTable id={`dp-${type}`} rows={recs.data ?? []} loading={recs.loading} rowKey={(r: any) => `${r.recordKey}`} columns={cols} />
    </Card>
  );
}

function ConsentsTab() {
  const { actor } = useApp();
  const act = useAction();
  const [subjectRef, setSubjectRef] = useState("");
  const cs = useAsync<any[]>(() => privacy.consents(subjectRef.trim() || undefined), [subjectRef]);
  const capture = () => act.run((i) => masters.submit("CONSENT_RECORD", {
    recordKey: String(i?.recordKey ?? "").trim(), jurisdiction: null, payload: {
      subjectRef: String(i?.subjectRef ?? "").trim(), subjectName: String(i?.subjectName ?? "").trim(),
      subjectType: String(i?.subjectType ?? "").trim() || undefined, counterpartyRef: String(i?.counterpartyRef ?? "").trim() || undefined,
      purpose: String(i?.purpose ?? "").trim(), givenAt: String(i?.givenAt ?? "").trim(),
      evidence: { kind: String(i?.evidenceKind ?? "").trim(), reference: String(i?.evidenceReference ?? "").trim() },
    },
  }, actor), {
    confirm: {
      title: "Capture a consent record", confirmLabel: "Submit for approval",
      body: "A consent is a governed record: it is ACTIVE only once a second person approves it on Master Data.",
      consequence: "a CONSENT_RECORD submission awaiting a checker", nextOwner: "a checker on Master Data → approval queue",
      fields: [
        { name: "recordKey", label: "Consent id", required: true },
        { name: "subjectRef", label: "Subject reference", required: true, hint: "the person's reference, or the counterparty reference" },
        { name: "subjectName", label: "Subject name", required: true },
        { name: "subjectType", label: "Subject type", hint: "PROMOTER, DIRECTOR, GUARANTOR, BENEFICIAL_OWNER …" },
        { name: "counterpartyRef", label: "Counterparty reference" },
        { name: "purpose", label: "Processing purpose", required: true, hint: "a PROCESSING_PURPOSE code" },
        { name: "givenAt", label: "Given on", kind: "date", required: true },
        { name: "evidenceKind", label: "Evidence kind", required: true, hint: "SIGNED_FORM, ELECTRONIC, RECORDED_CALL, EMAIL, PORTAL_CHECKBOX" },
        { name: "evidenceReference", label: "Evidence reference", required: true, hint: "the document or record that shows it" },
      ],
    },
    success: "Consent submitted for approval", reload: cs.reload,
  });
  const withdraw = (c: any) => act.run((i) => masters.submit("CONSENT_RECORD", {
    recordKey: c.recordKey, jurisdiction: null,
    payload: { ...Object.fromEntries(Object.entries(c).filter(([k]) => !["recordKey", "version", "status", "capturedBy", "approvedBy"].includes(k))),
      withdrawnAt: String(i?.withdrawnAt ?? "").trim() },
  }, actor), {
    confirm: { title: `Record the withdrawal of ${c.recordKey}`, confirmLabel: "Submit withdrawal",
      body: "A withdrawal is a new version of the consent record; a second person approves it.",
      fields: [{ name: "withdrawnAt", label: "Withdrawn on", kind: "date", required: true }] },
    success: "Withdrawal submitted for approval", reload: cs.reload,
  });
  return (
    <Card title="Consent records" sub="Who consented, for which purpose, when, when it was withdrawn and the evidence. Captured here, approved by a second person."
      right={<Button onClick={capture} busy={act.busy}>Capture consent</Button>}>
      <Field label="Filter by subject or counterparty reference">
        <input value={subjectRef} onChange={(e) => setSubjectRef(e.target.value)} placeholder="e.g. CP-…" />
      </Field>
      {cs.error && <Notice kind="err" title="Couldn't read the consents">{cs.error}</Notice>}
      <DataTable id="dp-consents" rows={cs.data ?? []} loading={cs.loading} rowKey={(r: any) => r.recordKey} columns={[
        { key: "recordKey", header: "Consent", nowrap: true },
        { key: "subjectName", header: "Subject" },
        { key: "subjectRef", header: "Reference", nowrap: true },
        { key: "purpose", header: "Purpose", render: (r: any) => humanizeKey(r.purpose) },
        { key: "givenAt", header: "Given" },
        { key: "withdrawnAt", header: "Withdrawn", render: (r: any) => r.withdrawnAt ?? "" },
        { key: "status", header: "Status", render: (r: any) => <StatusChip status={r.status} /> },
        { key: "evidence", header: "Evidence", render: (r: any) => (r.evidence ? `${humanizeKey(r.evidence.kind)} · ${r.evidence.reference}` : "") },
        { key: "capturedBy", header: "Captured / approved", render: (r: any) => `${r.capturedBy ?? "—"} / ${r.approvedBy ?? "—"}` },
        { key: "act", header: "", sortable: false, filterable: false, csv: false,
          render: (r: any) => (r.status === "GIVEN" ? <Button size="sm" kind="ghost" busy={act.busy} onClick={() => withdraw(r)}>Withdraw</Button> : null) },
      ]} />
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Card>
  );
}

function RetentionTab() {
  const { actor } = useApp();
  const act = useAction();
  const holds = useAsync<any[]>(() => masters.list("LEGAL_HOLD"), []);
  const place = () => act.run((i) => masters.submit("LEGAL_HOLD", {
    recordKey: String(i?.recordKey ?? "").trim(), jurisdiction: null, payload: {
      scope: String(i?.scope ?? "SUBJECT"), subjectRef: String(i?.subjectRef ?? "").trim() || undefined,
      dataCategory: String(i?.dataCategory ?? "").trim() || undefined, matter: String(i?.matter ?? "").trim(),
      reason: String(i?.reason ?? "").trim(), placedOn: String(i?.placedOn ?? "").trim(), active: true,
    },
  }, actor), {
    confirm: { title: "Place a legal hold", confirmLabel: "Submit for approval",
      body: "A hold overrides every retention action and erasure it covers until it is released (a new version with active false).",
      consequence: "a LEGAL_HOLD submission awaiting a checker", nextOwner: "a checker on Master Data → approval queue",
      fields: [
        { name: "recordKey", label: "Hold id", required: true },
        // ui-contract: allow raw-vocab — the hold scope is DataProtection.LEGAL_HOLD's own vocabulary
        { name: "scope", label: "Scope", kind: "select", required: true, options: [{ code: "SUBJECT", label: "A subject" }, { code: "CATEGORY", label: "A data category" }] },
        { name: "subjectRef", label: "Subject reference", hint: "for a SUBJECT hold (the counterparty reference)" },
        { name: "dataCategory", label: "Data category", hint: "for a CATEGORY hold" },
        { name: "matter", label: "Matter", required: true, hint: "the case, inquiry or litigation" },
        { name: "reason", label: "Reason", kind: "textarea", required: true },
        { name: "placedOn", label: "Placed on", kind: "date", required: true },
      ] },
    success: "Hold submitted for approval", reload: holds.reload,
  });
  return (
    <>
      <MasterList type="RETENTION_RULE" title="Retention rules"
        sub="How long each data category is kept once its clock starts, what happens then (archive / anonymise / delete), and the legal or regulatory obligation that makes an erasure inside it a refusal. Illustrative as shipped; maker-checker on Master Data."
        extra={[
          { key: "cat", header: "Category", render: (r: any) => humanizeKey(r.payload?.dataCategory ?? r.recordKey), value: (r: any) => String(r.payload?.dataCategory ?? "") },
          { key: "days", header: "Retain (days)", align: "right", render: (r: any) => r.payload?.retainForDays, value: (r: any) => Number(r.payload?.retainForDays ?? 0) },
          { key: "action", header: "Then", render: (r: any) => humanizeKey(r.payload?.action ?? ""), value: (r: any) => String(r.payload?.action ?? "") },
          { key: "clock", header: "Clock starts", render: (r: any) => <span className="small">{r.payload?.clockStartsAt}</span>, value: (r: any) => String(r.payload?.clockStartsAt ?? "") },
          { key: "obl", header: "Obligation", render: (r: any) => <span className="small">{r.payload?.obligation
            ? `${r.payload.obligation.basis} (at least ${r.payload.obligation.minimumRetentionDays} days)` : "None recorded"}</span>,
            value: (r: any) => String(r.payload?.obligation?.basis ?? "") },
        ]} />
      <Card title="Legal holds" sub="A hold blocks the retention sweep and any erasure it covers, at preview and again at execution."
        right={<Button onClick={place} busy={act.busy}>Place a hold</Button>}>
        {holds.error && <Notice kind="err" title="Couldn't read the holds">{holds.error}</Notice>}
        <DataTable id="dp-holds" rows={holds.data ?? []} loading={holds.loading} rowKey={(r: any) => r.recordKey} columns={[
          { key: "recordKey", header: "Hold", nowrap: true },
          { key: "scope", header: "Scope", render: (r: any) => humanizeKey(r.payload?.scope ?? ""), value: (r: any) => String(r.payload?.scope ?? "") },
          { key: "on", header: "Covers", render: (r: any) => r.payload?.subjectRef ?? humanizeKey(r.payload?.dataCategory ?? ""), value: (r: any) => String(r.payload?.subjectRef ?? r.payload?.dataCategory ?? "") },
          { key: "matter", header: "Matter", render: (r: any) => r.payload?.matter, value: (r: any) => String(r.payload?.matter ?? "") },
          { key: "active", header: "In force", render: (r: any) => <StatusChip status={r.payload?.active === false ? "CLOSED" : "ACTIVE"} label={r.payload?.active === false ? "RELEASED" : "IN FORCE"} /> },
          { key: "maker", header: "Placed / approved", render: (r: any) => `${r.maker ?? "—"} / ${r.checker ?? "—"}` },
        ]} />
        {act.refusal && <RefusalNotice message={act.refusal} />}
      </Card>
    </>
  );
}

/* ------------------------------------------------------------------ sweeps */

function SweepsTab() {
  const { actor } = useApp();
  const act = useAction();
  const list = useAsync<any[]>(() => privacy.sweeps(), []);
  const [openId, setOpenId] = useState<number | null>(null);
  const open = (list.data ?? []).find((s) => s.id === openId) ?? (list.data ?? [])[0];
  const request = () => act.run((i) => privacy.requestSweep({ asOf: String(i?.asOf ?? "").trim() || undefined,
    subjectRef: String(i?.subjectRef ?? "").trim() || undefined, note: String(i?.note ?? "").trim() || undefined }, actor), {
    confirm: { title: "Preview a retention sweep", confirmLabel: "Preview (dry run)",
      body: "Every service reports what its governed retention rules would archive or anonymise, and what a legal hold blocks. Nothing changes until a second person approves.",
      fields: [
        { name: "asOf", label: "As of", kind: "date", hint: "today when empty; a future date is a forecast that cannot be executed" },
        { name: "subjectRef", label: "Scope to one counterparty", hint: "optional: only that subject's rows" },
        { name: "note", label: "Note", kind: "textarea" },
      ] },
    success: "Sweep previewed — nothing changed", reload: list.reload,
  });
  const decide = (s: any, approve: boolean) => act.run((i) => (approve
    ? privacy.approveSweep(s.id, String(i?.note ?? "").trim(), actor)
    : privacy.rejectSweep(s.id, String(i?.note ?? "").trim(), actor)), {
    confirm: { title: approve ? `Approve execution of ${s.reference}` : `Reject ${s.reference}`,
      confirmLabel: approve ? "Approve and execute" : "Reject", tone: approve ? "danger" : "default",
      body: approve ? "Each service re-checks every row against the rules and holds before it archives or anonymises it. Audit trails are never touched." : undefined,
      fields: [{ name: "note", label: approve ? "Note" : "Reason", kind: "textarea", required: !approve }] },
    success: approve ? "Sweep executed" : "Sweep rejected", reload: list.reload,
  });
  const rows = ((open?.plan?.services ?? []) as any[]).flatMap((svc) =>
    ((svc.categories ?? []) as any[]).map((c) => ({ service: svc.service, state: svc.state, reason: svc.reason, ...c })));
  const results = (open?.result?.services ?? []) as any[];
  return (
    <>
      <Card title="Retention sweeps" sub="A dry run by default; executed only on a second person's approval."
        right={<Button onClick={request} busy={act.busy}>Preview a sweep</Button>}>
        {list.error && <Notice kind="err" title="Couldn't read the sweeps">{list.error}</Notice>}
        <DataTable id="dp-sweeps" rows={list.data ?? []} loading={list.loading} rowKey={(r: any) => String(r.id)} onRowClick={(r: any) => setOpenId(r.id)}
          columns={[
            { key: "reference", header: "Sweep", nowrap: true },
            { key: "status", header: "Status", render: (r: any) => <StatusChip status={r.status} /> },
            { key: "asOf", header: "As of" },
            { key: "scope", header: "Scope", render: (r: any) => r.scope ?? "Whole book" },
            { key: "dueRows", header: "Due", align: "right" },
            { key: "heldRows", header: "Held", align: "right" },
            { key: "requestedBy", header: "Requested by" },
            { key: "decidedBy", header: "Decided by", render: (r: any) => r.decidedBy ?? "" },
          ]} />
      </Card>
      {open && (
        <Card title={`${open.reference} · ${humanizeKey(open.status)}`} sub={open.dryRun ? "Dry run: nothing has been archived or anonymised." : open.decisionNote}>
          {open.status === "PREVIEWED" && (
            <div className="row">
              <GateButton allowed={open.requestedBy !== actor} reason={open.requestedBy === actor ? "You requested this sweep; a second person approves it" : null}
                busy={act.busy} consequence="the archive / anonymisation of the due rows, each re-checked by its service"
                nextOwner="none — the act log in each service records every row" onClick={() => decide(open, true)}>Approve execution</GateButton>
              <GateButton kind="ghost" allowed={open.requestedBy !== actor} reason={open.requestedBy === actor ? "You requested this sweep; a second person decides it" : null}
                busy={act.busy} onClick={() => decide(open, false)}>Reject</GateButton>
            </div>
          )}
          <DataTable id={`dp-sweep-${open.id}`} minimal rows={rows} rowKey={(r: any) => `${r.service}:${r.dataCategory}`} columns={[
            { key: "service", header: "Service" },
            { key: "dataCategory", header: "Category", render: (r: any) => humanizeKey(r.dataCategory ?? "") },
            { key: "status", header: "Preview", render: (r: any) => <StatusChip status={r.status ?? r.state} /> },
            { key: "action", header: "Action", render: (r: any) => humanizeKey(r.action ?? "") },
            { key: "dueRows", header: "Due", align: "right" },
            { key: "notYetDue", header: "Not yet due", align: "right" },
            { key: "notEligible", header: "Not eligible", align: "right" },
            { key: "blockedByLegalHold", header: "Held", align: "right" },
          ]} />
          {results.length > 0 && (
            <Panel title="Execution">
              <DataTable id={`dp-sweep-res-${open.id}`} minimal rows={results} rowKey={(r: any) => r.service} columns={[
                { key: "service", header: "Service" },
                { key: "state", header: "State", render: (r: any) => <StatusChip status={r.state} /> },
                { key: "applied", header: "Applied", align: "right", render: (r: any) => r.applied ?? "" },
                { key: "refused", header: "Refused at execution", align: "right", render: (r: any) => r.refused ?? "" },
                { key: "reason", header: "Reason", render: (r: any) => r.reason ?? ((r.categories ?? []).flatMap((c: any) => (c.refusedRows ?? []).map((x: any) => x.reason)).slice(0, 2).join(" · ")) },
              ]} />
            </Panel>
          )}
          {act.refusal && <RefusalNotice message={act.refusal} />}
        </Card>
      )}
    </>
  );
}

/* ------------------------------------------------------------------ data-subject requests */

function RequestsTab() {
  const { actor } = useApp();
  const act = useAction();
  const list = useAsync<any[]>(() => privacy.requests(), []);
  const [openId, setOpenId] = useState<number | null>(null);
  const [assessment, setAssessment] = useState<any>(null);
  const open = (list.data ?? []).find((r) => r.id === openId);
  const [type, setType] = useState("ACCESS");
  const erasure = type === "ERASURE";
  // an ERASURE names the counterparty reference or the individual reference (or both) the person's data is held under:
  // the hub's own rule (DataProtectionHubService.ERASURE_SUBJECT_KINDS), so the dialog never sends what it must refuse
  const erasureSubject = (_: string | boolean, all: Record<string, string | boolean>) =>
    erasure && !String(all.counterpartyRef ?? "").trim() && !String(all.individualRef ?? "").trim()
      ? "An erasure names the counterparty reference or the individual reference (or both)" : null;
  const register = () => act.run((i) => privacy.register({
    requestType: type, subjectName: String(i?.subjectName ?? "").trim(), channel: String(i?.channel ?? "").trim() || undefined,
    details: String(i?.details ?? "").trim() || undefined, receivedOn: String(i?.receivedOn ?? "").trim() || undefined,
    identifiers: Object.fromEntries([["COUNTERPARTY_REF", i?.counterpartyRef], ["INDIVIDUAL_REF", i?.individualRef], ["PAN", i?.pan],
      ["NAME", i?.name], ["EMAIL", i?.email]]
      .filter(([, v]) => String(v ?? "").trim()).map(([k, v]) => [k, String(v).trim()])),
  }, actor), {
    confirm: { title: `Register a ${humanizeKey(type).toLowerCase()} request`, confirmLabel: "Register",
      body: "The request is due a fixed number of days after receipt; you are its handler unless you assign it.",
      fields: [
        { name: "subjectName", label: "Data principal", required: true },
        { name: "counterpartyRef", label: "Counterparty reference",
          hint: erasure ? "An erasure names this, the individual reference, or both" : undefined, validate: erasureSubject },
        { name: "individualRef", label: "Individual reference",
          hint: erasure ? "An erasure names this, the counterparty reference, or both" : "A guarantor, beneficial owner or key person (IND-…)",
          validate: erasureSubject },
        { name: "pan", label: "PAN" },
        { name: "name", label: "Name as held" },
        { name: "email", label: "Email" },
        { name: "receivedOn", label: "Received on", kind: "date" },
        { name: "channel", label: "Channel", hint: "EMAIL, PORTAL, BRANCH, LETTER" },
        { name: "details", label: "Details", kind: "textarea" },
      ] },
    success: "Request registered", reload: list.reload,
  });
  const exportData = (r: any) => act.run(async () => {
    const out = await privacy.exportData(r.id, actor);
    download(`${r.reference}-personal-data.json`, out);
    return out;
  }, { success: (o: any) => `Export downloaded (JSON) — ${o?.rowCount ?? 0} rows across services`, reload: list.reload });
  const assess = (r: any) => act.run(() => privacy.erasureAssessment(r.id), { onDone: (a) => setAssessment(a) });
  const propose = (r: any) => act.run(() => privacy.proposeErasure(r.id, actor), {
    confirm: { title: `Propose the erasure for ${r.reference}`, confirmLabel: "Propose",
      body: "Only the rows the assessment found ERASABLE are proposed; rows under a retention obligation or a hold stay, with their reason." },
    success: "Erasure proposed — a second person approves it", reload: list.reload,
  });
  const approve = (r: any) => act.run((i) => privacy.approveErasure(r.id, String(i?.note ?? "").trim(), actor), {
    confirm: { title: `Approve the erasure for ${r.reference}`, confirmLabel: "Approve and execute", tone: "danger",
      body: "Each service re-checks every row before it anonymises it. Audit trails are never erased.",
      fields: [{ name: "note", label: "Note", kind: "textarea" }] },
    success: "Erasure executed", reload: list.reload,
  });
  const complete = (r: any) => act.run((i) => privacy.complete(r.id, String(i?.outcome ?? ""), String(i?.note ?? "").trim(), actor), {
    confirm: { title: `Complete ${r.reference}`, confirmLabel: "Complete",
      fields: [{ name: "outcome", label: "Outcome", kind: "select", required: true, options: OUTCOMES },
        { name: "note", label: "What was provided, corrected, erased or refused, and why", kind: "textarea", required: true }] },
    success: "Request completed", reload: list.reload,
  });
  const cols: Col<any>[] = [
    { key: "reference", header: "Request", nowrap: true },
    { key: "requestType", header: "Type", render: (r: any) => humanizeKey(r.requestType) },
    { key: "subjectName", header: "Data principal" },
    { key: "pan", header: "PAN", render: (r: any) => r.identifiers?.PAN ?? "", value: (r: any) => String(r.identifiers?.PAN ?? "") },
    { key: "receivedOn", header: "Received" },
    { key: "dueOn", header: "Due", render: (r: any) => (r.overdue ? <StatusChip status="OVERDUE" label={`OVERDUE · ${r.dueOn}`} /> : r.dueOn) },
    { key: "status", header: "Status", render: (r: any) => <StatusChip status={r.status} /> },
    { key: "handler", header: "Handler" },
    { key: "outcome", header: "Outcome", render: (r: any) => (r.outcome ? <StatusChip status={r.outcome} /> : "") },
  ];
  return (
    <>
      <Card title="Data-subject requests" sub="Access, correction and erasure requests with their due dates and a named handler."
        right={<span className="row"><Select value={type} onChange={setType} options={REQUEST_TYPES} autoSingle={false} />
          <Button onClick={register} busy={act.busy}>Register request</Button></span>}>
        {list.error && <Notice kind="err" title="Couldn't read the register">{list.error}</Notice>}
        <DataTable id="dp-requests" rows={list.data ?? []} loading={list.loading} rowKey={(r: any) => String(r.id)}
          onRowClick={(r: any) => { setOpenId(r.id); setAssessment(null); }} columns={cols} />
      </Card>
      {open && (
        <Card title={`${open.reference} · ${humanizeKey(open.requestType)}`} sub={open.details}>
          <KeyValue keyPrefix={`dsr-${open.id}`} items={[
            ["Data principal", open.subjectName], ["Handler", open.handler], ["Registered by", open.registeredBy],
            ["Exports", open.exportCount], ["Erasure proposed / approved", `${open.erasureProposedBy ?? "—"} / ${open.erasureApprovedBy ?? "—"}`],
            ["Outcome", open.outcome ? `${humanizeKey(open.outcome)} — ${open.outcomeNote ?? ""}` : "Open"],
          ]} />
          <div className="row mt-8">
            <Button size="sm" busy={act.busy} onClick={() => exportData(open)}>Export the person's data (JSON)</Button>
            {open.requestType === "ERASURE" && <Button size="sm" kind="ghost" busy={act.busy} onClick={() => assess(open)}>Assess erasure</Button>}
            {open.requestType === "ERASURE" && open.status !== "COMPLETED" && open.status !== "ERASURE_PROPOSED" && (
              <GateButton size="sm" allowed={open.handler === actor} reason={open.handler === actor ? null : `Only the handler (${open.handler}) proposes the erasure`}
                busy={act.busy} onClick={() => propose(open)}>Propose erasure</GateButton>
            )}
            {open.status === "ERASURE_PROPOSED" && (
              <GateButton size="sm" kind="danger" allowed={open.erasureProposedBy !== actor}
                reason={open.erasureProposedBy === actor ? "You proposed this erasure; a second person approves it" : null}
                busy={act.busy} consequence="the anonymisation of the erasable rows, each re-checked by its service"
                onClick={() => approve(open)}>Approve erasure</GateButton>
            )}
            {open.status !== "COMPLETED" && (
              <GateButton size="sm" kind="ghost" allowed={open.handler === actor} reason={open.handler === actor ? null : `Only the handler (${open.handler}) completes it`}
                busy={act.busy} onClick={() => complete(open)}>Complete</GateButton>
            )}
          </div>
          {assessment && (
            <Panel title={`Erasure assessment · ${assessment.erasable} erasable · ${assessment.refused} refused`}>
              <DataTable id={`dsr-assess-${open.id}`} minimal rowKey={(r: any) => `${r.service}:${r.dataCategory}:${r.id}`}
                rows={((assessment.services ?? []) as any[]).flatMap((s) => ((s.categories ?? []) as any[]).flatMap((c) =>
                  ((c.rows ?? []) as any[]).map((row) => ({ service: s.service, dataCategory: c.dataCategory, ...row }))))}
                columns={[
                  { key: "service", header: "Service" },
                  { key: "dataCategory", header: "Category", render: (r: any) => humanizeKey(r.dataCategory ?? "") },
                  { key: "id", header: "Row", align: "right" },
                  { key: "verdict", header: "Verdict", render: (r: any) => <StatusChip status={r.verdict} /> },
                  { key: "reason", header: "Reason", render: (r: any) => <span className="small">{r.reason}</span> },
                ]} />
            </Panel>
          )}
          {act.refusal && <RefusalNotice message={act.refusal} />}
        </Card>
      )}
    </>
  );
}
