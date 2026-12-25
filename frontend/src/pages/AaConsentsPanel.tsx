/**
 * Week U3 (lane d) — Account Aggregator consents of one counterparty.
 *
 * An Account Aggregator statement is fetched only inside a consent registered here, while it is live. The register
 * keeps the AA's consent handle, the customer's AA handle (encrypted at rest; the server returns it MASKED only), the
 * purpose, the FI types, the data range, the validity, the fetch frequency and the approved CONSENT_RECORD it stands on.
 * Registering, pausing, resuming and revoking are a named person holding aa-consent-manage (RM, credit operations,
 * compliance), with a reason for a move; the server decides every refusal. A row's fold shows its event trail.
 *
 * Nothing here fetches data, writes the counterparty master or moves a figure of record.
 */
import { aaConsents, externalData, fmt } from "../api";
import { useApp } from "../app-context";
import {
  Card, DataTable, DegradedNotice, Fold, GateButton, HumanBadge, KeyValue, RefusalNotice, StatusChip, ValueView,
  useAction, useAsync, type AskField, type Col,
} from "../ui";

/** Mirrors the server's ProtectedAction.AA_CONSENT_MANAGE roles (the server decides). */
export const MANAGE_ROLES = ["RM", "CREDIT_OPS", "COMPLIANCE"];
const REASON_HINT = "an operational reason; no personal details";

function reasonField(label: string): AskField {
  return { name: "reason", label, kind: "textarea", required: true, hint: REASON_HINT };
}

function frequencyText(c: any): string {
  if (c?.fetchType === "ONETIME") return "once";
  if (c?.frequencyValue && c?.frequencyUnit) return `${c.frequencyValue} per ${String(c.frequencyUnit).toLowerCase()}`;
  return "Not stated";
}

export default function AaConsentsPanel({ cpRef, onChanged }: { cpRef: string; onChanged?: () => void }) {
  const { actor, roles } = useApp();
  const list = useAsync<any[]>(async () => {
    const rows = await aaConsents.list(cpRef, actor);
    // the CONSENT_RECORD's live state and the trail are on the detail read; a detail that cannot be read keeps the
    // list row and is counted, so the card says so (never a silent "Not stated")
    return Promise.all((rows ?? []).map((r) => aaConsents.read(r.reference, actor)
      .then((d) => d, (e) => ({ ...r, detailError: String(e?.message ?? e) }))));
  }, [cpRef, actor]);
  const providers = useAsync<any[]>(() => externalData.providers(), []);
  const { run, busy, refusal } = useAction();
  const mayManage = (roles ?? []).some((r) => MANAGE_ROLES.includes(r));
  // a move here also changes which consents the AA fetch beside this card may name
  const reload = () => { list.reload(); onChanged?.(); };
  const why = "A person holding aa-consent-manage (RM, credit operations, compliance) registers and moves a consent";
  const aaProviders = (providers.data ?? []).filter((p: any) => p.domain === "AA")
    .map((p: any) => ({ code: String(p.providerCode), label: `${p.providerCode} — ${p.providerName ?? ""}` }));

  const register = () => run((input) => aaConsents.register({
    counterpartyRef: cpRef,
    aaProviderCode: String(input?.aaProviderCode ?? ""),
    consentHandle: String(input?.consentHandle ?? "").trim(),
    customerHandle: String(input?.customerHandle ?? "").trim(),
    purposeCode: String(input?.purposeCode ?? "").trim(),
    fiTypes: String(input?.fiTypes ?? "").split(",").map((s) => s.trim()).filter(Boolean),
    dataFrom: String(input?.dataFrom ?? ""),
    dataTo: String(input?.dataTo ?? ""),
    consentStart: String(input?.consentStart ?? ""),
    consentExpiry: String(input?.consentExpiry ?? ""),
    fetchType: String(input?.fetchType ?? ""),
    frequency: input?.fetchType === "PERIODIC"
      ? { unit: String(input?.frequencyUnit ?? ""), value: Number(input?.frequencyValue ?? 0) } : undefined,
    consentRecordKey: String(input?.consentRecordKey ?? "").trim(),
  }, actor), {
    confirm: {
      title: "Register an Account Aggregator consent",
      confirmLabel: "Register",
      body: "Record the consent the customer gave through their Account Aggregator, exactly as the AA states it. It must "
        + "stand on an approved CONSENT_RECORD of this counterparty; the customer's AA handle is kept encrypted and shown masked.",
      fields: [
        { name: "aaProviderCode", label: "Account Aggregator (provider)", kind: "select", required: true, options: aaProviders },
        { name: "consentHandle", label: "Consent handle (issued by the AA)", required: true },
        { name: "customerHandle", label: "Customer's AA handle", required: true, hint: "kept encrypted; shown masked after registration" },
        { name: "purposeCode", label: "Purpose code", required: true, hint: "one of the policy's purposes, e.g. AA_CREDIT_APPRAISAL" },
        { name: "fiTypes", label: "FI types", required: true, hint: "comma-separated codes the consent covers, e.g. DEPOSIT" },
        { name: "dataFrom", label: "Data from", kind: "date", required: true },
        { name: "dataTo", label: "Data to", kind: "date", required: true },
        { name: "consentStart", label: "Consent valid from", kind: "date", required: true },
        { name: "consentExpiry", label: "Consent valid until", kind: "date", required: true },
        { name: "fetchType", label: "Fetch type", kind: "select", required: true,
          options: [{ code: "ONETIME", label: "One time" }, { code: "PERIODIC", label: "Periodic" }] },
        { name: "frequencyUnit", label: "Frequency unit (periodic)", kind: "select",
          options: [{ code: "DAY", label: "per day" }, { code: "MONTH", label: "per month" }, { code: "YEAR", label: "per year" }] },
        { name: "frequencyValue", label: "Requests per unit (periodic)", kind: "number", min: 1 },
        { name: "consentRecordKey", label: "CONSENT_RECORD key", required: true, hint: "the approved data-protection consent record it stands on" },
      ],
    },
    success: (r: any) => `Registered ${r?.reference ?? "the consent"}`,
    reload,
  });

  const move = (c: any, verb: "pause" | "resume" | "revoke") => run((input) => {
    const reason = String(input?.reason ?? "").trim();
    return verb === "pause" ? aaConsents.pause(c.reference, reason, actor)
      : verb === "resume" ? aaConsents.resume(c.reference, reason, actor)
        : aaConsents.revoke(c.reference, reason, actor);
  }, {
    confirm: {
      title: `${verb === "pause" ? "Pause" : verb === "resume" ? "Resume" : "Revoke"} ${c.reference}`,
      confirmLabel: verb === "pause" ? "Pause" : verb === "resume" ? "Resume" : "Revoke",
      body: verb === "revoke" ? "A revoked consent is terminal: no further fetch is made under it."
        : verb === "pause" ? "While paused, no fetch is made under the consent." : "The consent becomes live again (a withdrawn CONSENT_RECORD refuses this).",
      fields: [reasonField("Reason")],
    },
    success: () => `${c.reference}: ${verb === "pause" ? "paused" : verb === "resume" ? "resumed" : "revoked"}`,
    reload,
  });

  const cols: Col<any>[] = [
    { key: "reference", header: "Consent", render: (c) => <span className="stack"><span className="ref">{c.reference}</span>
      <span className="muted small">{c.aaProviderCode}</span></span> },
    { key: "effectiveStatus", header: "Status", render: (c) => <span className="stack">
      <StatusChip status={c.effectiveStatus} />
      {c.notBefore && <span className="muted small">from {fmt.date(c.notBefore)}</span>}</span> },
    { key: "customerHandleMasked", header: "Customer's AA handle", render: (c) => <span className="mono small">{c.customerHandleMasked}</span> },
    { key: "purposeCode", header: "Purpose", render: (c) => <span className="stack"><span>{c.purposeCode}</span>
      <span className="muted small">{c.processingPurpose}</span></span> },
    { key: "fiTypes", header: "FI types", render: (c) => <ValueView value={c.fiTypes} compact /> },
    { key: "range", header: "Data range", nowrap: true, render: (c) => `${fmt.date(c.dataFrom)} – ${fmt.date(c.dataTo)}` },
    { key: "frequency", header: "Frequency", render: (c) => <span className="stack"><span>{frequencyText(c)}</span>
      {c.fetches && <span className="muted small">used {c.fetches.used} of {c.fetches.allowed}</span>}</span> },
    { key: "validity", header: "Valid", nowrap: true, render: (c) => `${fmt.date(c.consentStart)} – ${fmt.date(c.consentExpiry)}` },
    { key: "consentRecordKey", header: "CONSENT_RECORD", render: (c) => <span className="stack"><span className="ref">{c.consentRecordKey}</span>
      {c.consentRecord?.state === "STATED"
        ? <StatusChip status={c.consentRecord.status} />
        : <span className="muted small">{c.consentRecord?.reason ?? "Not stated"}</span>}</span> },
    { key: "act", header: "", sortable: false, filterable: false, csv: false, render: (c) => moves(c) },
  ];
  // The moves follow the state the chip shows (the server's effectiveStatus): an expiry derived after midnight UTC
  // offers nothing, even before the sweep records it on the stored status.
  function moves(c: any) {
    const st = c.effectiveStatus ?? c.status;
    return (
      <span className="row">
        {st === "ACTIVE" && <GateButton size="sm" kind="ghost" allowed={mayManage} reason={why} busy={busy}
          consequence="the consent is paused: no fetch is made under it until resumed" onClick={() => move(c, "pause")}>Pause</GateButton>}
        {st === "PAUSED" && <GateButton size="sm" kind="ghost" allowed={mayManage} reason={why} busy={busy}
          consequence="the consent is live again" onClick={() => move(c, "resume")}>Resume</GateButton>}
        {(st === "ACTIVE" || st === "PAUSED") && <GateButton size="sm" kind="ghost" allowed={mayManage} reason={why} busy={busy}
          consequence="the consent is revoked for good" onClick={() => move(c, "revoke")}>Revoke</GateButton>}
      </span>);
  }

  const rows = list.data ?? [];
  return (
    <Card title="Account Aggregator consents" sub="An Account Aggregator statement is fetched only inside a registered consent, while it is live."
      right={<HumanBadge label="A NAMED PERSON REGISTERS" />}>
      <div className="stack" data-aa-consents>
        <div className="row">
          <GateButton allowed={mayManage && !providers.error} busy={busy}
            reason={providers.error ? "The Account Aggregator providers could not be read, so none can be named" : why}
            consequence="a consent record of this counterparty; no data is fetched" onClick={register}>Register a consent</GateButton>
        </div>
        <DataTable id={`cp-aa-consents-${cpRef}`} rows={rows} loading={list.loading} error={list.error} rowKey={(c: any) => c.reference}
          columns={cols} minimal empty="No Account Aggregator consent is registered for this counterparty." />
        {providers.error && <DegradedNotice source="Account Aggregator providers" error={String(providers.error)}>
          no consent can be registered until they are read</DegradedNotice>}
        {rows.some((c: any) => c.detailError) && <DegradedNotice source="Consent details"
          error={rows.filter((c: any) => c.detailError).map((c: any) => c.reference).join(", ")}>
          the CONSENT_RECORD state and the event trail of these consents are not shown</DegradedNotice>}
        {refusal && <RefusalNotice message={refusal} />}
        {rows.filter((c: any) => (c.events ?? []).length > 0).map((c: any) => (
          <Fold key={c.reference} label={`${c.reference} · events`} count={(c.events ?? []).length}>
            <DataTable id={`aa-consent-events-${c.reference}`} rows={c.events} rowKey={(e: any) => String(e.seq)} minimal
              columns={[
                { key: "seq", header: "#" },
                { key: "toStatus", header: "To", render: (e: any) => <StatusChip status={e.toStatus} /> },
                { key: "fromStatus", header: "From", render: (e: any) => e.fromStatus ?? "—" },
                { key: "actor", header: "By", render: (e: any) => <span className="stack"><span>{e.actor}</span>
                  <span className="muted small">{e.actorType} · {e.source}</span></span> },
                { key: "reason", header: "Reason" },
                { key: "occurredAt", header: "When", nowrap: true, render: (e: any) => fmt.dateTime(e.occurredAt) },
              ]} />
            <KeyValue items={[["Consent handle", <span key="h" className="mono small">{c.consentHandle}</span>],
              ["Registered", `${fmt.dateTime(c.registeredAt)} by ${c.registeredBy}`]]} />
          </Fold>
        ))}
      </div>
    </Card>
  );
}
