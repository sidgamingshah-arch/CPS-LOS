import { useMemo, useState, type ReactNode } from "react";
import { fmt, masters, notings } from "../api";
import { useApp } from "../app-context";
import { sameActor, sodReason } from "../authz";
import { subjectTypeLabel } from "../screens";
import {
  Button, Card, CodeSelect, DataTable, DeterministicBadge, EmptyState, EntityPicker, ErrorState, Field, GateButton,
  HumanBadge, KeyValue, LoadingState, MarkdownView, Modal, NavLink, Notice, PageHeader, RefusalNotice, RichText,
  Select, StatusChip, SubjectLink, humanize, useAction, useAsync, useDeal, useDeals, useFocus,
  type EntityPickerItem, type Tone,
} from "../ui";

/**
 * Notings — governed decision RECORDS (TOD/intraday excess, CAM note, product paper,
 * deferral extension/waiver/closure, second-stage disbursement, SRM renewal). A noting
 * routes for approval (DoA or fixed-role, driven by the NOTING_TYPE master), captures a
 * named human approval + optional CAD authorization, and can be rejected / reversed /
 * withdrawn. It is authoritative AS A RECORD — it never mutates a limit, exposure,
 * rating or price. Every action is human-gated and audited; the approver differs from the
 * raiser (SoD), and only the raiser withdraws.
 */

// Conservative fallback list if no NOTING_TYPE master rows are seeded yet.
const FALLBACK_TYPES = [
  "TOD_INTRADAY", "CAM_NOTE", "PRODUCT_PAPER", "DEFERRAL_EXTENSION",
  "DEFERRAL_WAIVER", "DEFERRAL_CLOSURE", "DISB_SECOND_STAGE", "SRM_RENEWAL",
];
// The subject types a noting is raised against (Noting.subjectType); no CODE_VALUE domain exists.
const SUBJECT_TYPES = ["Application", "Counterparty", "Facility", "Group"];
const PENDING = ["PENDING_APPROVAL", "PENDING_CAD"];
const SOD_RULE = "APPROVER ≠ RAISER";

// Two noting statuses the shared vocabulary does not list yet (shared-file request filed): PENDING_CAD
// waits on a human like any PENDING_* (warn); REVERSED is a terminal, superseded record (neutral).
const NOTING_TONE: Record<string, Tone> = { PENDING_CAD: "warn", REVERSED: "neutral" };
const NotingStatus = ({ status }: { status?: string }) => <StatusChip status={status} tone={status ? NOTING_TONE[status] : undefined} />;

const isDealSubject = (t?: string | null) => /^(application|deal)$/i.test(String(t ?? ""));

export default function Notings() {
  const { ref, setDeal } = useApp();
  const [scope, setScope] = useState<"deal" | "all">("deal");
  const dealScoped = scope === "deal" && !!ref;
  const list = useAsync<any[]>(() => notings.list(dealScoped ? { subjectRef: ref } : undefined), [dealScoped, ref]);
  const typeRows = useAsync<any[]>(() => masters.list("NOTING_TYPE"), []);
  const [selected, setSelected] = useState<string | null>(null);
  const [showCreate, setShowCreate] = useState(false);

  // A focused noting (notifications, My Workspace): show every noting, then select it. Its deal
  // becomes the active deal once its detail has loaded (NotingDetail), so focus wins.
  useFocus("noting", (v) => { setScope("all"); setSelected(v); });

  const typeKeys = useMemo(() => {
    const keys = (typeRows.data || []).map((r: any) => r.recordKey).filter(Boolean);
    return keys.length ? keys : FALLBACK_TYPES;
  }, [typeRows.data]);

  const rows: any[] = list.data || [];
  const items: EntityPickerItem[] = rows.map((r) => ({
    id: r.notingRef, label: r.title || r.notingRef,
    sublabel: `${r.notingRef} · ${humanize(r.notingType)} · ${r.subjectRef}`, meta: r.status,
  }));

  return (
    <div className="grid">
      <PageHeader lanes={["human", "det"]}
        context={
          <div className="stack">
            <div className="form-grid">
              <EntityPicker label="Noting" items={items} value={selected} onChange={setSelected} placeholder="Select a noting"
                ariaLabel="Select a noting" loading={list.loading && rows.length === 0} />
            </div>
            {/* Notings are not deal-owned (contract §2.4): a pre-filter to the active deal, lifted by Show all. */}
            {ref && (
              <div className="row gap-6">
                {dealScoped
                  ? <span className="muted small">Showing records for <span className="ref">{ref}</span></span>
                  : <span className="muted small">Showing every deal&apos;s notings</span>}
                <Button kind="ghost" size="sm" onClick={() => setScope(dealScoped ? "all" : "deal")}>
                  {dealScoped ? "Show all" : `Only ${ref}`}
                </Button>
              </div>
            )}
          </div>
        }
        actions={<Button onClick={() => setShowCreate(true)}>+ New noting</Button>} />

      {selected && (
        <NotingDetail refId={selected} onChange={list.reload} onClose={() => setSelected(null)}
          onDeal={(r) => { if (r !== ref) setDeal(r); }} />
      )}

      <Card title={dealScoped ? `Notings on ${ref}` : "All notings"} right={<HumanBadge label={`SoD · ${SOD_RULE}`} />}>
        {list.error ? <ErrorState what="notings" error={list.error} status={list.errorStatus} onRetry={list.reload} />
          : (
            <DataTable id="notings" rows={rows} loading={list.loading && !list.data} rowKey={(r: any) => r.notingRef}
              onRowClick={(r: any) => setSelected(r.notingRef)}
              rowClassName={(r: any) => (r.notingRef === selected ? "is-selected" : undefined)}
              initialSort={{ key: "updatedAt", dir: "desc" }}
              empty={<EmptyState glyph="◳" title={dealScoped ? `No notings on ${ref} yet` : "No notings yet"}
                sub="Raise one with + New noting above." />}
              columns={[
                { key: "notingRef", header: "Ref", nowrap: true, render: (r: any) => <span className="ref">{r.notingRef}</span> },
                { key: "notingType", header: "Type", render: (r: any) => humanize(r.notingType) },
                { key: "subjectRef", header: "Subject", nowrap: true, render: (r: any) => (
                  <span>{subjectTypeLabel(r.subjectType) || humanize(r.subjectType)}{" "}
                    <SubjectLink type={r.subjectType} id={r.subjectRef} deal={isDealSubject(r.subjectType) ? r.subjectRef : undefined} cp={/counterparty/i.test(r.subjectType ?? "") ? r.subjectRef : undefined} />
                  </span>
                ) },
                { key: "title", header: "Title", render: (r: any) => r.title || "—" },
                { key: "status", header: "Status", render: (r: any) => <NotingStatus status={r.status} /> },
                { key: "raisedBy", header: "Raised by", render: (r: any) => <span className="ref">{r.raisedBy}</span> },
                { key: "updatedAt", header: "Updated", nowrap: true, value: (r: any) => r.updatedAt ?? "", render: (r: any) => fmt.dateTime(r.updatedAt) },
              ]} />
          )}
      </Card>

      {showCreate && (
        <CreateNoting typeKeys={typeKeys} onClose={() => setShowCreate(false)}
          onDone={(r) => { list.reload(); setSelected(r); setShowCreate(false); }} />
      )}
    </div>
  );
}

function CreateNoting({ typeKeys, onClose, onDone }: {
  typeKeys: string[]; onClose: () => void; onDone: (ref: string) => void;
}) {
  const { actor } = useApp();
  const { deal } = useDeal();
  const { deals } = useDeals();
  const { run, busy, refusal, refusalKind } = useAction();
  const [notingType, setNotingType] = useState("");
  const [subjectType, setSubjectType] = useState("Application");
  const [subjectPick, setSubjectPick] = useState("");
  const [title, setTitle] = useState("");
  const [narrative, setNarrative] = useState("");
  const [amount, setAmount] = useState("");
  const [currency, setCurrency] = useState("");
  const [tried, setTried] = useState(false);

  // A deal subject defaults to the active deal until the human picks another one.
  const dealSubject = isDealSubject(subjectType);
  const subjectRef = (subjectPick || (dealSubject ? deal?.reference ?? "" : "")).trim();
  const ccy = currency || (dealSubject ? deals.find((d) => d.reference === subjectRef)?.currency ?? "" : "");
  const amountBad = amount.trim() !== "" && !Number.isFinite(Number(amount));
  const errors = {
    notingType: !notingType ? "Pick a noting type" : null,
    subject: !subjectRef ? "A subject is required" : null,
    title: !title.trim() ? "A title is required" : null,
    amount: amountBad ? "Enter a number" : null,
    currency: amount.trim() && !ccy ? "Pick the amount's currency" : null,
  };
  const valid = !Object.values(errors).some(Boolean);

  const submit = () => {
    setTried(true);
    if (!valid) return;
    const payload: Record<string, unknown> = {};
    if (amount.trim()) { payload.amount = Number(amount); payload.currency = ccy; }
    run(() => notings.create({ notingType, subjectType, subjectRef, title: title.trim(), narrative, payload }, actor), {
      success: (n: any) => `Noting ${n.notingRef} created as DRAFT — submit it for approval`,
      onDone: (n: any) => onDone(n.notingRef),
    });
  };

  return (
    <Modal title="Raise a noting" sub="Created as DRAFT under your name; submit it to route it for approval." onClose={onClose}
      footer={<><Button kind="ghost" onClick={onClose}>Cancel</Button><Button busy={busy} onClick={submit}>Create draft</Button></>}>
      <div className="form-grid">
        <Field label="Noting type" required error={tried ? errors.notingType : null}>
          <Select value={notingType} onChange={setNotingType} placeholder="Select a type" autoSingle={false}
            options={typeKeys.map((k) => ({ code: k, label: humanize(k) }))} />
        </Field>
        <Field label="Subject type" required>
          <Select value={subjectType} onChange={(v) => { setSubjectType(v); setSubjectPick(""); }}
            options={SUBJECT_TYPES.map((t) => ({ code: t, label: subjectTypeLabel(t) || t }))} />
        </Field>
        {dealSubject ? (
          <Field label="Deal" required error={tried ? errors.subject : null}>
            <EntityPicker value={subjectRef || null} onChange={setSubjectPick} placeholder="Select a deal" ariaLabel="Deal"
              items={deals.map((d) => ({ id: d.reference, label: d.reference, sublabel: d.counterpartyName, meta: d.status }))} />
          </Field>
        ) : (
          <Field label={`${subjectTypeLabel(subjectType) || subjectType} reference`} required error={tried ? errors.subject : null}>
            <input value={subjectPick} onChange={(e) => setSubjectPick(e.target.value)}
              placeholder={/counterparty/i.test(subjectType) ? "CP-XXXXXXXX" : /facility/i.test(subjectType) ? "FAC-XXXXXXX" : "Reference"} />
          </Field>
        )}
        <Field label="Title" required error={tried ? errors.title : null}>
          <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Short note title" />
        </Field>
        <Field label="Amount (optional)" hint="Used only for DoA-routed types; recorded as stated — never a figure mutation"
          error={tried ? errors.amount : null}>
          <input value={amount} onChange={(e) => setAmount(e.target.value)} inputMode="decimal" />
        </Field>
        <Field label="Currency" error={tried ? errors.currency : null}>
          <CodeSelect domain="CURRENCY" value={ccy} onChange={setCurrency} placeholder="Currency" />
        </Field>
      </div>
      <Field label="Narrative">
        <RichText rows={4} value={narrative} onChange={setNarrative} ariaLabel="Narrative" placeholder="Context and justification for the note" />
      </Field>
      {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} />}
    </Modal>
  );
}

function NotingDetail({ refId, onChange, onClose, onDeal }: {
  refId: string; onChange: () => void; onClose: () => void; onDeal: (dealRef: string) => void;
}) {
  const { actor } = useApp();
  const view = useAsync<any>(async () => {
    const n = await notings.get(refId);
    if (n && isDealSubject(n.subjectType) && n.subjectRef) onDeal(n.subjectRef);
    return n;
  }, [refId]);
  const { run, busy, refusal, refusalKind } = useAction();
  const done = () => { view.reload(); onChange(); };

  if (view.loading && !view.data) return <Card title={refId}><LoadingState label={`Loading ${refId}`} /></Card>;
  if (view.error) {
    return view.errorStatus === 404
      ? <Notice kind="warn" title={`Record ${refId} not found`}>It may have been removed. <Button kind="ghost" size="sm" onClick={onClose}>Close</Button></Notice>
      : <ErrorState what={`noting ${refId}`} error={view.error} status={view.errorStatus} onRetry={view.reload} />;
  }
  const n = view.data;
  if (!n) return null;
  const st: string = n.status;
  const raiserSod = sodReason(actor, { maker: n.raisedBy, rule: SOD_RULE, makerRole: "raiser" });
  const amount = typeof n.payload?.amount === "number" ? n.payload.amount : null;
  const amountCcy: string | undefined = n.payload?.currency;
  const isRaiser = sameActor(actor, n.raisedBy);

  return (
    <Card title={`${humanize(n.notingType)} · ${n.notingRef}`}
      right={<div className="row"><NotingStatus status={st} /><Button kind="ghost" size="sm" onClick={onClose}>Close</Button></div>}>
      <div className="stack">
        <Notice kind="gate" lane="human" laneLabel="HUMAN-GATED">
          Every transition is a named-human action, audited. This record never mutates a limit, exposure, rating or price.
        </Notice>
        <KeyValue items={[
          ["Subject", <span>{subjectTypeLabel(n.subjectType) || humanize(n.subjectType)}{" "}
            <SubjectLink type={n.subjectType} id={n.subjectRef} deal={isDealSubject(n.subjectType) ? n.subjectRef : undefined} cp={/counterparty/i.test(n.subjectType ?? "") ? n.subjectRef : undefined} /></span>],
          ["Title", n.title || "—"],
          ["Raised by", <span className="ref">{n.raisedBy}</span>],
          ["Routing", `${humanize(n.routing) || "—"}${n.approverRole ? ` → ${humanize(n.approverRole)}` : ""}`],
          ["CAD required", n.cadRequired ? "Yes" : "No"],
          ...(n.approver ? [["Approved by", `${n.approver}${n.decidedAt ? ` · ${fmt.dateTime(n.decidedAt)}` : ""}`] as [string, string]] : []),
          ...(n.authorisedBy ? [["CAD-authorized by", `${n.authorisedBy}${n.authorisedAt ? ` · ${fmt.dateTime(n.authorisedAt)}` : ""}`] as [string, string]] : []),
          ...(n.decisionNote ? [["Note", n.decisionNote] as [string, string]] : []),
          ...(amount != null ? [["Amount (record)", (
            <span>
              {amountCcy ? fmt.money(amount, amountCcy) : <>{fmt.num(amount, 0)} <span className="muted small">currency not stated</span></>}
              {" "}<DeterministicBadge label="AS RECORDED" />
            </span>
          )] as [string, ReactNode]] : []),
        ]} />
        {n.narrative && <MarkdownView md={n.narrative} />}

        <div className="row">
          {st === "DRAFT" && (
            <Button busy={busy} onClick={() => run(() => notings.submit(refId, actor), { success: "Submitted for approval", reload: done })}>
              Submit for approval
            </Button>
          )}
          {st === "PENDING_APPROVAL" && (
            <GateButton allowed={!raiserSod} reason={raiserSod} busy={busy}
              onClick={() => run((i) => notings.approve(refId, String(i?.note ?? "").trim() || undefined, actor), {
                confirm: { title: `Approve noting ${refId}`, confirmLabel: "Approve",
                  body: "Approval records you as the named approver at the routed authority. It changes no figure.",
                  fields: [{ name: "note", label: "Note (optional)", kind: "textarea" }] },
                success: "Approved", reload: done,
              })}>Approve</GateButton>
          )}
          {st === "PENDING_CAD" && (
            <Button busy={busy}
              onClick={() => run((i) => notings.cadAuthorize(refId, String(i?.note ?? "").trim() || undefined, actor), {
                confirm: { title: `CAD authorize noting ${refId}`, confirmLabel: "Authorize",
                  fields: [{ name: "note", label: "Note (optional)", kind: "textarea" }] },
                success: "CAD authorized", reload: done,
              })}>CAD authorize</Button>
          )}
          {PENDING.includes(st) && (
            <GateButton kind="danger" allowed={!raiserSod} reason={raiserSod} busy={busy}
              onClick={() => run((i) => notings.reject(refId, String(i?.reason ?? "").trim(), actor), {
                confirm: { title: `Reject noting ${refId}`, confirmLabel: "Reject", tone: "danger",
                  fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }] },
                success: "Rejected", reload: done,
              })}>Reject</GateButton>
          )}
          {(st === "APPROVED" || st === "AUTHORIZED") && (
            <Button kind="danger" busy={busy}
              onClick={() => run((i) => notings.reverse(refId, String(i?.reason ?? "").trim(), actor), {
                confirm: { title: `Reverse noting ${refId}`, confirmLabel: "Reverse", tone: "danger",
                  body: "This records a reversal — it does not change any figure.",
                  fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }] },
                success: "Reversed", reload: done,
              })}>Reverse</Button>
          )}
          {(st === "DRAFT" || st === "PENDING_APPROVAL") && (
            <GateButton kind="danger" allowed={isRaiser} reason={`Only the raiser (${n.raisedBy}) can withdraw this noting`} busy={busy}
              onClick={() => run(() => notings.withdraw(refId, actor), {
                confirm: { title: `Withdraw noting ${refId}`, confirmLabel: "Withdraw", tone: "danger" },
                success: "Withdrawn", reload: done,
              })}>Withdraw</GateButton>
          )}
        </div>
        {refusal && <RefusalNotice message={refusal} rule={refusalKind === "sod" ? SOD_RULE : undefined} kind={refusalKind ?? undefined} />}
        <div className="row small">
          {n.cadRequired && <NavLink to="cad" kind="chip">CAD →</NavLink>}
          {n.notingType === "SRM_RENEWAL" && <NavLink to="srm" kind="chip">SRM →</NavLink>}
          {n.notingType === "SRM_RENEWAL" && <NavLink to="monitoring" kind="chip">Deferrals & Conditions (MER) →</NavLink>}
        </div>
        <span className="muted small">
          Approval requires the routed authority and a different person than the raiser (SoD); CAD authorization requires a
          CAD-authority role. All server-enforced.
        </span>
      </div>
    </Card>
  );
}
