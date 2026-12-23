/**
 * People (Theme P) — the individuals linked to one counterparty: its beneficial owners (UBO), key persons and
 * guarantors, with their identity verification (ID&V).
 *
 * One person is ONE record however many counterparties they are linked to: registering an identity that is already
 * held is refused with the existing reference, and the screen offers to link that person instead. The national ID is
 * never shown in clear (the server masks it); a UBO's share is read live from the counterparty's UBO graph, and reads
 * Not stated when a later resolve dropped the node — never 0.
 *
 * ID&V is deterministic: a document seen by the bank (stored in the DMS, scanned like every document) or the
 * registry's answer through the external data hub. Either is PENDING REVIEW until a person other than its recorder or
 * requester verifies or rejects it. Nothing here writes the counterparty master, the UBO graph or a figure of record.
 */
import { useState } from "react";
import { documents, individuals, integrity, masters, fmt } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import { PolicyField, policyMissing, useFormPolicy } from "../policy-field";
import IndividualCandidates from "./IndividualCandidates";
import IndividualScreening from "./IndividualScreening";
import IndividualExposureCard from "./IndividualExposureCard";
import KycPeopleReadinessCard, { useKycPeopleReadiness } from "./KycPeopleReadiness";
import {
  Button, Card, CodeSelect, DataTable, DatePicker, DegradedNotice, DeterministicBadge, Field, Fold, GateButton, HumanBadge, KeyValue,
  MultiFileInput, Notice, RefusalNotice, Select, StatusChip, useAction, useAsync, type Col, type Tone,
} from "../ui";

const MAINTAIN_ROLES = ["RM", "RM_HEAD", "ANALYST", "CREDIT_OPS", "COMPLIANCE"];
const VERIFY_ROLES = ["COMPLIANCE", "CREDIT_OPS"];
// external-data-fetch (ProtectedAction EXTERNAL_DATA_FETCH): the hub's own gate on the online check, beside individual-maintain
const FETCH_ROLES = ["RM", "ANALYST", "CREDIT_OPS", "CREDIT_OFFICER", "COMPLIANCE", "PORTFOLIO"];
const ROLE_OPTIONS = [
  { code: "GUARANTOR", label: "Guarantor" },
  { code: "KEY_PERSON", label: "Key person" },
  { code: "UBO", label: "Beneficial owner (UBO)" },
];
// the labels FIELD_POLICY INDIVIDUAL's refusals and gaps fall back to (the create request's own component names)
const REGISTER_LABELS: Record<string, string> = {
  fullName: "Full name", idType: "ID type", issuingCountry: "Issuing country", nationalId: "National ID",
  nationality: "Nationality", dateOfBirth: "Date of birth", idExpiry: "ID expiry",
};
const DUPLICATE = /INDIVIDUAL_ALREADY_REGISTERED.*?\b(IND-[A-Z0-9]{8})\b/;

/** The ID&V words are their own vocabulary (not the generic status table): toned here, with the label as sent. */
function idvTone(s?: string | null): Tone {
  switch (s) {
    case "VERIFIED": return "ok";
    case "PENDING": case "PENDING_REVIEW": case "STALE": case "EXPIRED": return "warn";
    case "REJECTED": case "NO_MATCH": return "bad";
    default: return "neutral";
  }
}

function IdvChip({ status }: { status?: string | null }) {
  const s = status || "NONE";
  // ui-contract: allow tone-override — the ID&V states are not in the shared status vocabulary
  return <StatusChip status={s} label={s.replace(/_/g, " ")} tone={idvTone(s)} />;
}

function share(r: any) {
  if (r.role !== "UBO") return <span className="muted">—</span>;
  if (!r.uboShareStated || r.uboEffectiveOwnership == null) {
    return <span className="muted small" title={r.uboShareBasis}>Not stated</span>;
  }
  return <span className="stack"><span>{(Number(r.uboEffectiveOwnership) * 100).toFixed(2)}%</span><DeterministicBadge label="UBO GRAPH" /></span>;
}

/**
 * The register door's form. From a "People named elsewhere" row (`initialName` and `linkWord` set, review
 * d-conformance-1) the candidate's name is prefilled, shown and editable, never an ID; a registration, or the 409 naming
 * the reference the identity is already held under, then leads to absorbing that reference into the candidate.
 */
function RegisterForm({ policy, onDone, onLink, initialName, linkWord = "Link" }: {
  policy: any; onDone: (ref: string) => void; onLink: (ref: string) => void; initialName?: string; linkWord?: string;
}) {
  const { actor } = useApp();
  const { run, busy, refusal } = useAction();
  const types: any[] = policy?.idTypes ?? [];
  const [f, setF] = useState<Record<string, string>>({ idType: "", issuingCountry: "", ...(initialName ? { fullName: initialName } : {}) });
  const [dup, setDup] = useState<string | null>(null);
  const set = (k: string) => (e: any) => setF({ ...f, [k]: typeof e === "string" ? e : e.target.value });
  const type = types.find((t) => t.code === f.idType);
  // FIELD_POLICY INDIVIDUAL (Master Data → Field rules): labels, help, show / hide and required — the server enforces
  // the same rules on registration, before anything is written
  const pol = useFormPolicy("INDIVIDUAL", f);
  const gaps = policyMissing(pol, { ...f, issuingCountry: f.issuingCountry || type?.issuingCountry || "" }, REGISTER_LABELS);
  const submit = () => run(() => individuals.register({
    fullName: f.fullName, idType: f.idType, issuingCountry: (f.issuingCountry || type?.issuingCountry || "").toUpperCase(),
    nationalId: f.nationalId, nationality: (f.nationality || "").toUpperCase() || undefined,
    dateOfBirth: f.dateOfBirth || undefined, idExpiry: f.idExpiry || undefined,
  }, actor), {
    success: (r: any) => `Registered ${r.reference}`,
    conflict: (m: string) => m,
    onDone: (r: any) => { setDup(null); onDone(r.reference); },
    onError: (e: any) => { const m = DUPLICATE.exec(String(e?.message ?? "")); setDup(m ? m[1] : null); },
  });
  return (
    <div className="stack">
      <div className="form-grid">
        <Field label="Full name" required><input value={f.fullName ?? ""} onChange={set("fullName")} /></Field>
        <Field label="ID type" required>
          <Select value={f.idType} onChange={set("idType")} placeholder="Choose…"
            options={types.map((t) => ({ code: t.code, label: t.label }))} />
        </Field>
        <PolicyField policy={pol} name="issuingCountry" label="Issuing country" hint={type?.issuingCountry ? `This ID is issued by ${type.issuingCountry}` : "ISO 3166 alpha-2, a two-letter country code"}>
          <input value={f.issuingCountry || type?.issuingCountry || ""} onChange={set("issuingCountry")} maxLength={2} />
        </PolicyField>
        <Field label="National ID" required hint="Stored encrypted and shown masked; never repeated back">
          <input value={f.nationalId ?? ""} onChange={set("nationalId")} autoComplete="off" />
        </Field>
        <PolicyField policy={pol} name="nationality" label="Nationality" hint="ISO 3166 alpha-2, a two-letter country code"><input value={f.nationality ?? ""} onChange={set("nationality")} maxLength={2} /></PolicyField>
        <PolicyField policy={pol} name="dateOfBirth" label="Date of birth"><DatePicker value={f.dateOfBirth ?? ""} onChange={set("dateOfBirth")} max={new Date().toISOString().slice(0, 10)} /></PolicyField>
        <PolicyField policy={pol} name="idExpiry" label="ID expiry"><DatePicker value={f.idExpiry ?? ""} onChange={set("idExpiry")} /></PolicyField>
      </div>
      <div className="row">
        <Button busy={busy} disabled={!f.fullName || !f.idType || !f.nationalId || gaps.length > 0} onClick={submit}>Register person</Button>
        {gaps.length > 0 && <span className="muted small">Required by the field rules: {gaps.join(", ")}</span>}
      </div>
      {dup && (
        <Notice kind="warn" title="This person is already registered">
          <span className="row">One identity is one record: {linkWord.toLowerCase()} {dup} instead.
            <Button size="sm" onClick={() => onLink(dup)}>{linkWord} {dup}</Button></span>
        </Notice>
      )}
      {refusal && <RefusalNotice message={refusal} />}
    </div>
  );
}

function LinkForm({ cpId, initialRef, onDone }: { cpId: number; initialRef?: string; onDone: () => void }) {
  const { actor } = useApp();
  const { run, busy, refusal } = useAction();
  const [f, setF] = useState<Record<string, string>>({ individualRef: initialRef ?? "", role: "GUARANTOR", designation: "" });
  const set = (k: string) => (e: any) => setF({ ...f, [k]: typeof e === "string" ? e : e.target.value });
  const submit = () => run(() => individuals.link(cpId, {
    individualRef: f.individualRef.trim(), role: f.role,
    designation: f.role === "KEY_PERSON" ? f.designation : undefined,
    uboNodeKey: f.role === "UBO" ? f.uboNodeKey : undefined,
    applicationRef: f.role === "GUARANTOR" && f.applicationRef ? f.applicationRef.trim() : undefined,
  }, actor), { success: (r: any) => `${r.individualRef} linked as ${String(r.role).replace(/_/g, " ").toLowerCase()}`, conflict: (m: string) => m, onDone });
  return (
    <div className="stack">
      <div className="form-grid">
        <Field label="Person reference" required hint="IND-…"><input value={f.individualRef} onChange={set("individualRef")} /></Field>
        <Field label="Role" required><Select value={f.role} onChange={set("role")} options={ROLE_OPTIONS} /></Field>
        {f.role === "KEY_PERSON" && (
          <Field label="Designation" required hint="Beneficial ownership is the UBO role">
            <CodeSelect domain="PERSON_TYPE" value={f.designation} onChange={set("designation")} placeholder="Choose…"
              filter={(code) => code !== "BENEFICIAL_OWNER"} applyMasterDefault={false} />
          </Field>
        )}
        {f.role === "UBO" && (
          <Field label="UBO graph node" required hint="The PERSON node's key in the counterparty's current UBO graph">
            <input value={f.uboNodeKey ?? ""} onChange={set("uboNodeKey")} />
          </Field>
        )}
        {f.role === "GUARANTOR" && (
          <Field label="Application guaranteed" hint="Leave empty to cover all the counterparty's deals">
            <input value={f.applicationRef ?? ""} onChange={set("applicationRef")} />
          </Field>
        )}
      </div>
      <div className="row"><Button busy={busy} disabled={!f.individualRef.trim()} onClick={submit}>Link person</Button></div>
      {refusal && <RefusalNotice message={refusal} />}
    </div>
  );
}

function IdvHistory({ cpId, person, policy, onChange }: { cpId: number; person: any; policy: any; onChange: () => void }) {
  const { actor, roles } = useApp();
  const ref = person.individualRef ?? person.reference;
  const hist = useAsync<any>(() => individuals.idvHistory(ref, actor), [ref, actor]);
  const { run, busy, refusal } = useAction();
  const [file, setFile] = useState<File | null>(null);
  const [kind, setKind] = useState("");
  // bumped after each recorded check: the file picker is mounted afresh, so its native input no longer holds the recorded
  // file and choosing that same file again (a re-record after a rejection) is a change the browser reports
  const [picker, setPicker] = useState(0);
  const [lastDoc, setLastDoc] = useState<any>(null);
  const mayMaintain = (roles ?? []).some((r) => MAINTAIN_ROLES.includes(r));
  const mayVerify = (roles ?? []).some((r) => VERIFY_ROLES.includes(r));
  const mayFetch = (roles ?? []).some((r) => FETCH_ROLES.includes(r));
  const onlineReason = mayMaintain && mayFetch ? null
    : !mayMaintain && !mayFetch ? "A person holding individual-maintain and external-data-fetch asks the registry"
    : !mayMaintain ? "A person holding individual-maintain (RM, RM head, analyst, credit ops, compliance) asks the registry"
    : "A person holding external-data-fetch (RM, analyst, credit ops / officer, compliance, portfolio) asks the registry";
  const kinds: any[] = (Array.isArray(policy?.documentKinds) ? policy.documentKinds : []).map((k: any) => ({ code: k.code, label: k.label ?? k.code }));
  const online = (policy?.onlineChecks ?? []).some((o: any) => o.idType === person.idType);
  const checks: any[] = hist.data?.checks ?? [];
  // The server decides only the person's LATEST check that was performed (a NOT_PERFORMED attempt is not one), while it
  // is PENDING REVIEW and the identity is unchanged since: the gates follow the same rule, so they never offer a click
  // the server must refuse.
  const latest = checks.find((c) => c.status !== "NOT_PERFORMED");
  const latestPending = latest?.status === "PENDING_REVIEW" ? latest : undefined;
  const reload = () => { hist.reload(); onChange(); };

  const recordManual = () => run(async () => {
    const doc: any = await documents.storeForSubject("Individual", ref, file as File, actor);
    // An unread report is said as unread, never as NOT_CHECKED (which means stored before the integrity checks existed)
    let report: any = null;
    let reportError: string | null = null;
    try { report = await integrity.report("counterparty", doc.id); } catch (e: any) { reportError = String(e?.message || "the read failed"); }
    setLastDoc({ doc, report, reportError });
    return individuals.idvManual(ref, doc.id, kind, actor);
  }, { success: "Manual check recorded (pending review)", conflict: (m: string) => m, reload,
    // the recorded file is not offered again: a second click would store and record it a second time
    onDone: () => { setFile(null); setKind(""); setPicker((n) => n + 1); } });
  const runOnline = () => run(() => individuals.idvOnline(ref, cpId, actor), {
    confirm: { title: `Run the online check for ${ref}`, confirmLabel: "Run check",
      body: "The registry is asked through the governed external data hub (a metered call). The person's ID is sent to the provider only as the request's identifier and recorded masked." },
    success: (r: any) => `Online check: ${String(r?.status ?? "").replace(/_/g, " ").toLowerCase()}`, conflict: (m: string) => m, reload,
  });
  const decide = (c: any, verdict: "verify" | "reject") => run((input) => individuals.idvDecide(ref, c.id, verdict, String(input?.reason ?? ""), actor), {
    confirm: { title: `${verdict === "verify" ? "Verify" : "Reject"} check #${c.id}`, confirmLabel: verdict === "verify" ? "Verify" : "Reject",
      tone: verdict === "reject" ? "danger" : "default", fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }] },
    success: verdict === "verify" ? "Identity verified" : "Check rejected", conflict: (m: string) => m, reload,
  });
  const sodReason = (c: any) => !mayVerify ? "A person holding individual-idv-verify (compliance, credit ops) decides a check"
    : sameActor(actor, c.recordedBy) || sameActor(actor, c.requestedBy) ? "Segregation of duties: you recorded or requested this check"
    : c.identityUnchanged === false ? "The person's identity was corrected after this check: record a new one" : null;

  const cols: Col<any>[] = [
    { key: "id", header: "Check", render: (c) => <span className="ref">#{c.id}</span> },
    { key: "method", header: "Method", render: (c) => c.method === "ONLINE"
      ? <span className="stack"><span>Registry ({c.providerCode ?? "—"})</span><span className="muted small">asked on {c.subjectMasked ?? "—"}</span></span>
      : <span className="stack"><span>Document</span><span className="muted small">{c.documentKind ?? "—"} · #{c.documentId ?? "—"}</span></span> },
    { key: "status", header: "Result", render: (c) => <span className="stack"><IdvChip status={c.status} />
      {c.expiryMismatch && <span className="small">⚠ the registry's expiry differs from the one captured</span>}
      {c.identityUnchanged === false && <span className="small">⚠ the identity was corrected since</span>}</span> },
    { key: "recordedAt", header: "Recorded", nowrap: true, render: (c) => <span className="stack"><span>{fmt.dateTime(c.recordedAt)}</span><span className="muted small">by {c.recordedBy}</span></span> },
    { key: "decidedBy", header: "Decided", render: (c) => c.decidedBy
      ? <span className="stack"><span>{c.decidedBy}</span><span className="muted small">{c.decisionReason}</span></span> : <span className="muted">—</span> },
    { key: "validUntil", header: "Valid until", render: (c) => c.validUntil ? fmt.date(c.validUntil) : <span className="muted">—</span> },
    { key: "act", header: "", sortable: false, filterable: false, csv: false, render: (c) => c.status === "PENDING_REVIEW" && c.id === latestPending?.id
      ? <span className="row">
        <GateButton size="sm" allowed={!sodReason(c)} reason={sodReason(c)} busy={busy} consequence="the person's ID&V state" onClick={() => decide(c, "verify")}>Verify</GateButton>
        <GateButton size="sm" kind="ghost" allowed={!sodReason(c)} reason={sodReason(c)} busy={busy} consequence="the person's ID&V state" onClick={() => decide(c, "reject")}>Reject</GateButton>
      </span> : null },
  ];

  return (
    <Card title={`ID&V · ${ref}`} sub="Deterministic: a document the bank saw, or the registry's answer. A person other than its recorder decides it."
      right={<span className="row"><DeterministicBadge /><HumanBadge label="A SECOND PERSON DECIDES" /></span>}>
      <div className="stack">
        <KeyValue items={[["State", <IdvChip key="s" status={hist.data?.idv?.state} />],
          ["Valid until", hist.data?.idv?.validUntil ? fmt.date(hist.data.idv.validUntil) : "—"]]} />
        <DataTable id={`idv-${ref}`} rows={checks} loading={hist.loading} error={hist.error} rowKey={(c: any) => String(c.id)} columns={cols} minimal />
        <Fold label="Record a manual check">
          <div className="stack">
            <div className="form-grid">
              <Field label="Identity document" required><MultiFileInput key={picker} multiple={false} files={file ? [file] : []} buttonLabel="Choose document" onChange={(fs) => setFile(fs[0] ?? null)} /></Field>
              <Field label="Document kind" required><Select value={kind} onChange={setKind} placeholder="Choose…" options={kinds} /></Field>
            </div>
            <div className="row">
              <GateButton allowed={mayMaintain} reason="A person holding individual-maintain records a check" busy={busy}
                disabled={!file || !kind} consequence="a PENDING REVIEW check for a second person to decide" onClick={recordManual}>Record manual check</GateButton>
            </div>
            {lastDoc && <KeyValue items={[["Stored document", `#${lastDoc.doc?.id} ${lastDoc.doc?.filename ?? ""}`],
              ["Integrity", lastDoc.report
                ? <StatusChip key="i" status={lastDoc.report.status ?? lastDoc.report.state} />
                : <DegradedNotice key="i" source="Integrity report" error={lastDoc.reportError}>the document's integrity could not be read and is not shown</DegradedNotice>]]} />}
          </div>
        </Fold>
        {online && (
          <div className="row">
            <GateButton allowed={!onlineReason} reason={onlineReason} busy={busy}
              consequence="a metered registry call; the answer is PENDING REVIEW" onClick={runOnline}>Run online check</GateButton>
          </div>
        )}
        {refusal && <RefusalNotice message={refusal} />}
      </div>
    </Card>
  );
}

export default function IndividualsPanel({ cpId }: { cpId: number }) {
  const { actor, roles } = useApp();
  const list = useAsync<any[]>(() => individuals.forCounterparty(cpId, actor), [cpId, actor]);
  const policyRec = useAsync<any>(() => masters.active("INDIVIDUAL_IDENTITY_POLICY", "DEFAULT"), []);
  const policy = policyRec.data?.payload;
  const { run, busy, refusal } = useAction();
  const [mode, setMode] = useState<"" | "register" | "link">("");
  const [linkRef, setLinkRef] = useState<string | undefined>(undefined);
  const [selected, setSelected] = useState<any>(null);
  const mayMaintain = (roles ?? []).some((r) => MAINTAIN_ROLES.includes(r));
  const reason = "A person holding individual-maintain (RM, RM head, analyst, credit ops, compliance) maintains people";
  const readiness = useKycPeopleReadiness(cpId);
  const [candidatesRead, setCandidatesRead] = useState(0);
  const changed = () => { list.reload(); readiness.reload(); setCandidatesRead((n) => n + 1); };

  const endRole = (r: any) => run((input) => individuals.endRole(cpId, r.roleId, String(input?.reason ?? ""), actor), {
    confirm: { title: `End ${r.individualRef}'s ${String(r.role).replace(/_/g, " ").toLowerCase()} role`, confirmLabel: "End role", tone: "danger",
      body: "The role is kept with who ended it, when and why; nothing is deleted.",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }] },
    success: "Role ended", reload: changed,
  });

  const cols: Col<any>[] = [
    { key: "individualRef", header: "Reference", render: (r) => <span className="ref">{r.individualRef}</span> },
    { key: "fullName", header: "Name" },
    { key: "role", header: "Role", render: (r) => <span className="stack"><span>{String(r.role).replace(/_/g, " ")}</span>
      {r.designation && <span className="muted small">{String(r.designation).replace(/_/g, " ")}</span>}
      {r.applicationRef && <span className="muted small">guarantees {r.applicationRef}</span>}
      {!r.active && <span className="muted small">ended {fmt.date(r.endedAt)} by {r.endedBy}: {r.endReason}</span>}</span> },
    { key: "nationality", header: "Nationality" },
    { key: "idType", header: "ID type" },
    { key: "nationalIdMasked", header: "ID (masked)", render: (r) => <span className="mono">{r.nationalIdMasked}</span> },
    { key: "idExpiry", header: "ID expiry", render: (r) => r.idExpiry ? fmt.date(r.idExpiry) : <span className="muted">Not stated</span> },
    { key: "share", header: "UBO share", sortable: false, render: share },
    { key: "idv", header: "ID&V", render: (r) => <IdvChip status={r.idv?.state} /> },
    { key: "act", header: "", sortable: false, filterable: false, csv: false, render: (r) => (
      <span className="row">
        <Button size="sm" kind="ghost" onClick={() => setSelected(r)}>ID&V</Button>
        {r.active && <GateButton size="sm" kind="ghost" allowed={mayMaintain} reason={reason} busy={busy}
          consequence="the role ends (kept, with the reason)" onClick={() => endRole(r)}>End role</GateButton>}
      </span>) },
  ];

  return (
    <div className="stack">
      <Card title="People" sub="Beneficial owners, key persons and guarantors. One person is one record however many counterparties they are linked to."
        right={<span className="row">
          <GateButton size="sm" allowed={mayMaintain} reason={reason} onClick={() => setMode(mode === "register" ? "" : "register")}>Register person</GateButton>
          <GateButton size="sm" kind="ghost" allowed={mayMaintain} reason={reason} onClick={() => { setLinkRef(undefined); setMode(mode === "link" ? "" : "link"); }}>Link existing</GateButton>
        </span>}>
        <div className="stack">
          {policyRec.error && <Notice kind="warn" title="The identity policy could not be read">Registration and ID&V need the active INDIVIDUAL_IDENTITY_POLICY.</Notice>}
          {mode === "register" && <RegisterForm policy={policy}
            onDone={(ref) => { setLinkRef(ref); setMode("link"); }}
            onLink={(ref) => { setLinkRef(ref); setMode("link"); }} />}
          {mode === "link" && <LinkForm key={linkRef ?? "new"} cpId={cpId} initialRef={linkRef} onDone={() => { setMode(""); changed(); }} />}
          <DataTable id={`cp-people-${cpId}`} rows={list.data ?? []} loading={list.loading} error={list.error}
            rowKey={(r: any) => String(r.roleId)} columns={cols} minimal />
          {refusal && <RefusalNotice message={refusal} />}
        </div>
      </Card>
      <KycPeopleReadinessCard readiness={readiness} />
      <IndividualCandidates cpId={cpId} onLinked={changed} readCount={candidatesRead}
        renderRegister={(name, onRegistered) => <RegisterForm policy={policy} initialName={name} linkWord="Absorb into"
          onDone={onRegistered} onLink={onRegistered} />} />
      {/* keyed by person: another person's card starts empty (no file, kind, stored document or refusal carried over) */}
      {selected && <IdvHistory key={selected.individualRef ?? selected.reference} cpId={cpId} person={selected} policy={policy} onChange={changed} />}
      {selected && <IndividualScreening key={`scr-${selected.individualRef ?? selected.reference}`} cpId={cpId} person={selected} policy={policy}
        policyRead={{ loading: policyRec.loading, error: policyRec.error }} onChange={changed} />}
      {selected && <IndividualExposureCard key={`exp-${selected.individualRef ?? selected.reference}`} person={selected} />}
    </div>
  );
}
