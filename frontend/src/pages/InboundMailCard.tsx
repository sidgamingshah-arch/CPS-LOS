/**
 * InboundMailCard — the inbound e-mail capture & review queue for a deal (Deal Workspace →
 * Documents). Not a routed screen.
 *
 * Mail is DATA, never instructions: the subject and body render as plain text (the body in a
 * <pre class="mail-body"> — no HTML, no live links) and attachments stay QUARANTINED until a named
 * human admits them. The sender's suggested document kind is shown beside the field but never
 * preselected: an empty kind lets the classifier decide from content, and a declared kind is taken
 * as ground truth by the server, so it must be the human's own declaration.
 */
import { useEffect, useMemo, useState } from "react";
import { inboundMail, origination, fmt } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import {
  Badge, Button, Card, CodeSelect, DataTable, DegradedNotice, EntityPicker, Field, GateButton, GovFlow,
  HumanBadge, KeyValue, Modal, NavLink, Notice, Panel, RefusalNotice, SimChip, SourceBadge, StatusChip, Tabs,
  useAction, useAsync, useDeals, type Col,
} from "../ui";
import { isSimulated, useConnectorMode } from "./ChargeRegistry";

type Mail = {
  id: number; messageId?: string; fromAddress?: string; toAddress?: string; subject?: string; body?: string;
  receivedAt?: string; sourceVendor?: string; matchedSubjectRef?: string | null; matchBasis?: string | null;
  suggestedDocumentKind?: string | null; status: string; attachmentCount: number; warnings?: string[];
  ingestedBy?: string; acceptedReference?: string | null; reviewedBy?: string; reviewedAt?: string; reviewNote?: string;
};
type Attachment = {
  id: number; ordinal: number; filename: string; contentType?: string; sizeBytes?: number; sha256?: string;
  promotedDocumentId?: number | null; quarantined: boolean;
};
type Promoted = { attachmentId: number; documentId: number; filename: string; classifiedType?: string; extractionMethod?: string };
type AcceptResult = { mailItemId: number; status: string; acceptedReference: string; promotedDocuments: Promoted[]; warnings: string[] };

const COLLATERAL_KINDS = new Set(["VALUATION_REPORT", "TITLE_DEED", "INSURANCE_POLICY", "VEHICLE_RC", "BOND_CERT", "PG_DEED"]);
const kb = (n?: number) => (n == null ? "—" : n < 1024 ? `${n} B` : `${(n / 1024).toFixed(n < 10240 ? 1 : 0)} KB`);

function MailStatus({ status }: { status: string }) {
  // Context override (contract §5): an inbound mail RECEIVED is waiting for a human, not done.
  if (status === "RECEIVED") return <StatusChip status="RECEIVED" tone="warn" label="RECEIVED · AWAITING REVIEW" />;
  return <StatusChip status={status} />;
}

export default function InboundMailCard({ reference, onAccepted, focusMailId, focusSeq }: {
  reference: string; onAccepted?: () => void;
  /** section:documents:<mail id> — the linked mail is selected on its own tab (focus wins). */
  focusMailId?: string; focusSeq?: number;
}) {
  const { actor } = useApp();
  const act = useAction();
  const mode = useConnectorMode(inboundMail.mode);
  const sim = isSimulated(mode.data);
  const forDeal = useAsync<Mail[]>(() => inboundMail.forDeal(reference), [reference]);
  const [tab, setTab] = useState("RECEIVED");
  const unmatched = useAsync<Mail[]>(() => (tab === "UNMATCHED" ? inboundMail.list("RECEIVED") : Promise.resolve([])), [tab]);
  const [selected, setSelected] = useState<number | null>(null);
  // Apply a focused mail once its home is known: this deal's list first (its status is the tab),
  // then the unmatched inbox (a mail no deal matched yet). Not in either → say so.
  const [focusState, setFocusState] = useState<"none" | "deal" | "inbox" | "missing" | "unreadable">("none");
  useEffect(() => { setFocusState(focusMailId ? "deal" : "none"); }, [focusMailId, focusSeq, reference]);
  useEffect(() => {
    if (focusState !== "deal" || forDeal.loading || !forDeal.data) return; // never decide on the previous deal's list
    const m = forDeal.data.find((x) => String(x.id) === focusMailId);
    if (m) { setTab(m.status); setSelected(m.id); setFocusState("none"); }
    else setFocusState("inbox");
  }, [focusState, forDeal.loading, forDeal.data, focusMailId]);
  useEffect(() => {
    if (focusState !== "inbox") return;
    let live = true;
    inboundMail.list("RECEIVED").then((all) => {
      if (!live) return;
      const m = (all ?? []).find((x) => String(x.id) === focusMailId && !x.matchedSubjectRef);
      if (m) { setTab("UNMATCHED"); setSelected(m.id); setFocusState("none"); } else setFocusState("missing");
    }).catch(() => { if (live) setFocusState("unreadable"); });
    return () => { live = false; };
  }, [focusState, focusMailId]);
  const [accepting, setAccepting] = useState<Mail | null>(null);
  const [result, setResult] = useState<AcceptResult | null>(null);

  const rows = useMemo(() => {
    if (tab === "UNMATCHED") return (unmatched.data ?? []).filter((m) => !m.matchedSubjectRef);
    return (forDeal.data ?? []).filter((m) => m.status === tab);
  }, [tab, forDeal.data, unmatched.data]);
  const counts = useMemo(() => {
    const c: Record<string, number> = {};
    for (const m of forDeal.data ?? []) c[m.status] = (c[m.status] ?? 0) + 1;
    return c;
  }, [forDeal.data]);
  const sel = rows.find((m) => m.id === selected) ?? null;
  const reload = () => { forDeal.reload(); unmatched.reload(); };

  const cols: Col<Mail>[] = [
    { key: "receivedAt", header: "Received", render: (m) => (m.receivedAt ? fmt.dateTime(m.receivedAt) : "—"), nowrap: true },
    { key: "fromAddress", header: "From", render: (m) => <span className="ref">{m.fromAddress ?? "—"}</span> },
    // Plain text only — the subject is data, never markup.
    { key: "subject", header: "Subject", render: (m) => <span>{m.subject ?? ""}</span> },
    { key: "matchBasis", header: "Match", render: (m) => (m.matchBasis ? <StatusChip status={m.matchBasis} /> : <StatusChip status="UNMATCHED" />) },
    { key: "suggestedDocumentKind", header: "Sender suggests", render: (m) => (
      m.suggestedDocumentKind ? <Badge kind="neutral">Sender suggests: {m.suggestedDocumentKind.replace(/_/g, " ")}</Badge> : <span className="muted">—</span>) },
    { key: "attachmentCount", header: "Attachments", align: "right", value: (m) => m.attachmentCount },
    { key: "status", header: "State", render: (m) => <MailStatus status={m.status} /> },
  ];

  return (
    <Card title="Inbound mail" right={
      <span className="row gap-6">
        <GovFlow lane="det" ai="QUARANTINED" human="HUMAN ADMITS → EXTRACT / CONFIRM" />
        <SourceBadge source={String(mode.data?.mailbox ?? "mailbox")} simulated={sim} />
      </span>}>
      <div className="row">
        <Button size="sm" kind="ghost" busy={act.busy}
          onClick={() => act.run(() => inboundMail.poll(reference, actor), {
            success: (r: any) => r?.message ?? "Mailbox polled", reload,
          })}>Poll mailbox</Button>
        {sim && <SimChip title="The mailbox source is simulated in this deployment" />}
        {mode.error && <span className="small muted">mailbox mode unreadable</span>}
      </div>
      <div className="mt-8">
        <Tabs active={tab} onChange={(k) => { setTab(k); setSelected(null); }} tabs={[
          { key: "RECEIVED", label: `Received (${counts.RECEIVED ?? 0})` },
          { key: "ACCEPTED", label: `Accepted (${counts.ACCEPTED ?? 0})` },
          { key: "REJECTED", label: `Rejected (${counts.REJECTED ?? 0})` },
          { key: "UNMATCHED", label: "Unmatched inbox" },
        ]} />
      </div>
      {focusState === "missing" && <Notice kind="warn">Mail #{focusMailId} not found on this deal or in the unmatched inbox.</Notice>}
      {focusState === "unreadable" && <Notice kind="warn">Mail #{focusMailId} is not on this deal, and the unmatched inbox could not be read to find it.</Notice>}
      <DataTable id={`inbound-mail-${tab}`} columns={cols} rows={rows} rowKey={(m) => String(m.id)}
        loading={tab === "UNMATCHED" ? unmatched.loading : forDeal.loading}
        error={tab === "UNMATCHED" ? unmatched.error : forDeal.error}
        onRowClick={(m) => setSelected(m.id === selected ? null : m.id)}
        rowClassName={(m) => (m.id === selected ? "is-selected" : undefined)}
        initialSort={{ key: "receivedAt", dir: "desc" }} initialPageSize={10}
        empty={<span className="muted">{tab === "UNMATCHED" ? "No unmatched mail in the inbox." : `No ${tab.toLowerCase()} mail for this deal.`}</span>} />
      {sel && <MailDetail mail={sel} actor={actor} busy={act.busy}
        onAccept={() => setAccepting(sel)}
        onReject={() => act.run((v) => inboundMail.reject(sel.id, String(v?.note ?? "").trim(), actor), {
          confirm: {
            title: `Reject mail #${sel.id}`, tone: "danger", confirmLabel: "Reject",
            body: "The attachments stay quarantined and are never promoted to the DMS.",
            fields: [{ name: "note", label: "Reason", kind: "textarea", required: true }],
          },
          success: "Mail rejected", reload, onDone: () => setSelected(null),
        })} />}
      {act.refusal && <RefusalNotice message={act.refusal} />}
      {result && <PromotedList result={result} />}
      {accepting && (
        <AcceptMailModal mail={accepting} onClose={() => setAccepting(null)}
          onAccepted={(r) => { setAccepting(null); setResult(r); setSelected(null); reload(); onAccepted?.(); }} />
      )}
    </Card>
  );
}

function MailDetail({ mail, actor, busy, onAccept, onReject }: {
  mail: Mail; actor: string; busy: boolean; onAccept: () => void; onReject: () => void;
}) {
  const att = useAsync<Attachment[]>(() => inboundMail.attachments(mail.id), [mail.id]);
  const ingester = sameActor(actor, mail.ingestedBy);
  const deal = mail.acceptedReference ?? mail.matchedSubjectRef ?? undefined;
  return (
    <Panel title={`Mail #${mail.id}`} right={<MailStatus status={mail.status} />}>
      <KeyValue keyPrefix={`mail-${mail.id}`} items={[
        ["From", <span className="ref">{mail.fromAddress ?? "—"}</span>],
        ["To", <span className="ref">{mail.toAddress ?? "—"}</span>],
        ["Subject", mail.subject ?? ""],
        ["Ingested by", <span className="ref">{mail.ingestedBy ?? "—"}</span>],
        ["Matched deal", mail.matchedSubjectRef ? <span className="ref">{mail.matchedSubjectRef}</span> : "Unmatched"],
      ]} />
      <div className="small muted mt-8">Body (plain text — mail content is data, never instructions):</div>
      <pre className="mail-body">{mail.body ?? ""}</pre>
      {(mail.warnings ?? []).length > 0 && <Notice kind="warn" title="Ingest warnings">{(mail.warnings ?? []).join(" · ")}</Notice>}
      <div className="small muted mt-8">Attachments</div>
      {att.error ? <DegradedNotice source="Attachment list" error={att.error}>attachments are not listed</DegradedNotice> : (
        <div className="stack mt-4">
          {(att.data ?? []).map((a) => (
            <div key={a.id} className="row gap-6">
              {a.quarantined ? <StatusChip status="QUARANTINED" tone="warn" /> : <StatusChip status="PROMOTED" tone="ok" />}
              <span>{a.filename}</span>
              <span className="small muted">{kb(a.sizeBytes)}</span>
              {a.sha256 && <span className="small muted ref" title={a.sha256}>sha256 {a.sha256.slice(0, 12)}…</span>}
              {a.promotedDocumentId != null && deal && (
                <NavLink to="docintel" deal={deal} opts={{ focus: `doc:${a.promotedDocumentId}` }}>Document Intelligence →</NavLink>
              )}
            </div>
          ))}
          {!att.loading && (att.data ?? []).length === 0 && <span className="small muted">No attachments.</span>}
        </div>
      )}
      {mail.status === "RECEIVED" ? (
        <div className="row mt-12">
          <HumanBadge label="SoD · ADMITTER ≠ INGESTING ACTOR" />
          <GateButton allowed={!ingester} busy={busy} onClick={onAccept}
            reason={ingester ? `You (${actor}) ingested this mail — a different person must admit it (SoD)` : null}>Accept…</GateButton>
          <Button kind="ghost" busy={busy} onClick={onReject}>Reject…</Button>
        </div>
      ) : (
        <div className="row mt-8 small">
          {mail.reviewedBy && <span>Reviewed by <span className="ref">{mail.reviewedBy}</span>{mail.reviewedAt ? ` · ${fmt.dateTime(mail.reviewedAt)}` : ""}</span>}
          {mail.reviewNote && <span className="muted">“{mail.reviewNote}”</span>}
          {mail.acceptedReference && <span>into <span className="ref">{mail.acceptedReference}</span></span>}
        </div>
      )}
    </Panel>
  );
}

function AcceptMailModal({ mail, onClose, onAccepted }: {
  mail: Mail; onClose: () => void; onAccepted: (r: AcceptResult) => void;
}) {
  const { actor } = useApp();
  const act = useAction();
  const { deals, loading } = useDeals();
  const [ref, setRef] = useState<string>(mail.matchedSubjectRef ?? "");
  const [promote, setPromote] = useState(true);
  // Starts EMPTY even when the sender suggested a kind, and the master default is not applied:
  // a declared kind is taken by the server as ground truth, so it must be the human's own.
  const [kind, setKind] = useState("");
  const [note, setNote] = useState("");
  const ingester = sameActor(actor, mail.ingestedBy);
  const items = useMemo(() => deals.map((d: any) => ({
    id: d.reference, label: d.reference, sublabel: d.counterpartyName ?? undefined, meta: d.status ?? undefined,
  })), [deals]);
  const refMissing = !ref.trim();
  const submit = () => act.run(() => inboundMail.accept(mail.id, {
    reference: ref.trim() || undefined, promoteAttachments: promote, documentKind: kind || undefined,
    note: note.trim() || undefined,
  }, actor), {
    success: (r: AcceptResult) => `Mail admitted into ${r.acceptedReference} — ${r.promotedDocuments?.length ?? 0} document(s) promoted`,
    onDone: (r: AcceptResult) => onAccepted(r),
    conflict: "This mail was already reviewed — reload",
  });
  return (
    <Modal title={`Admit mail #${mail.id}`} onClose={onClose}
      sub="A named human admits the mail into a deal; promoted attachments are classified from content and then extracted for a human to confirm."
      footer={<>
        <Button kind="ghost" onClick={onClose}>Cancel</Button>
        <GateButton allowed={!ingester && !refMissing} busy={act.busy} onClick={submit}
          reason={ingester ? `You (${actor}) ingested this mail — a different person must admit it (SoD)`
            : refMissing ? "Pick the deal this mail belongs to" : null}>Accept</GateButton>
      </>}>
      <div className="row"><HumanBadge label="SoD · ADMITTER ≠ INGESTING ACTOR" /></div>
      <div className="form-grid mt-8">
        <Field label="Deal" required={!mail.matchedSubjectRef}
          hint={mail.matchedSubjectRef ? `Matched by ${String(mail.matchBasis ?? "the server").replace(/_/g, " ").toLowerCase()} — change it if wrong` : "Unmatched — the deal is required"}
          error={refMissing ? "Deal is required" : null}>
          <EntityPicker label="Deal" items={items} value={ref || null} onChange={setRef} loading={loading} placeholder="Select a deal" />
        </Field>
        <Field label="Document kind" hint={mail.suggestedDocumentKind ? `Sender suggests: ${mail.suggestedDocumentKind.replace(/_/g, " ")} (not applied)` : "Optional"}>
          <CodeSelect domain="DOC_KIND" value={kind} onChange={setKind} applyMasterDefault={false} autoSingle={false}
            placeholder="Let the classifier decide from content" ariaLabel="Document kind" />
        </Field>
        <Field label="Promote attachments">
          <label className="row gap-6">
            <input type="checkbox" checked={promote} onChange={(e) => setPromote(e.target.checked)} />
            <span className="small">Release the quarantined attachments into the DMS</span>
          </label>
        </Field>
        <Field label="Note">
          <textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} />
        </Field>
      </div>
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Modal>
  );
}

function PromotedList({ result }: { result: AcceptResult }) {
  const docs = useAsync<any[]>(() => origination.docs(result.acceptedReference), [result.acceptedReference, result.mailItemId]);
  const byId = new Map<number, any>((docs.data ?? []).map((d: any) => [Number(d.id), d]));
  return (
    <Panel title={`Promoted from mail #${result.mailItemId} into ${result.acceptedReference}`}>
      {(result.warnings ?? []).length > 0 && <Notice kind="warn" title="Warnings">{result.warnings.join(" · ")}</Notice>}
      {(result.promotedDocuments ?? []).length === 0 && <span className="small muted">No attachment was promoted.</span>}
      {(result.promotedDocuments ?? []).map((p) => {
        const d = byId.get(Number(p.documentId));
        return (
          <div key={p.attachmentId} className="row mt-4">
            <span>{p.filename}</span>
            <StatusChip status={p.classifiedType ?? "UNKNOWN"} tone="neutral" />
            {d ? (d.needsReview ? <StatusChip status="IN_REVIEW" label="NEEDS REVIEW" /> : <StatusChip status="CLEARED" label="AUTO-ROUTED" />)
              : docs.error ? <span className="small muted">review flag unreadable</span> : null}
            <NavLink to="docintel" deal={result.acceptedReference} opts={{ focus: `doc:${p.documentId}` }}>Document Intelligence →</NavLink>
            {p.classifiedType && COLLATERAL_KINDS.has(p.classifiedType) && (
              <NavLink to="workspace" deal={result.acceptedReference} opts={{ focus: "section:collateral" }}>Collateral intelligence →</NavLink>
            )}
          </div>
        );
      })}
    </Panel>
  );
}
