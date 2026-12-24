/**
 * In-Principle Notes — in-principle sponsorship notes that PRECEDE a full deal (contract §2.4: a record-scoped
 * screen whose records are not deal-owned, so the header carries a labelled IP note picker).
 *
 * An RM raises a lightweight note for a prospect / obligor with the proposed structure, a different
 * named human holding a credit-approval authority approves or rejects it (SoD + authority, both
 * server-enforced), and once APPROVED it converts into a real deal via the existing origination
 * path. The note is authoritative AS A RECORD — it never moves a limit, exposure, rating or price.
 */
import { type ReactNode, useMemo, useState } from "react";
import { config, fmt, ipNotes } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import {
  AsyncState, Button, Card, CodeSelect, type Col, DataTable, EmptyState, EntityPicker, type EntityPickerItem, Field,
  GateButton, HumanBadge, KeyValue, Modal, NavLink, Notice, PageHeader, Panel, RefusalNotice, reloadDeals, Select,
  StatusChip, SubjectLink, useAction, useAsync, useCounterparties, useCounterparty, useFocus,
} from "../ui";

const CONFLICT = "Already decided / changed since you loaded it — reload to see the note's current status.";

export default function IpNotes() {
  const list = useAsync<any[]>(() => ipNotes.list(), []);
  const { cp } = useCounterparty();
  const [selected, setSelected] = useState<string | null>(null);
  const [showAll, setShowAll] = useState(false);
  const [creating, setCreating] = useState(false);
  // A focused note may belong to another counterparty: lift the pre-filter so the counterparty
  // pre-filter, once it loads, does not drop the very row the link opened (as Scf / Escrow / Srm do).
  useFocus("note", (v) => { setSelected(v); setShowAll(true); });

  const rows: any[] = list.data ?? [];
  // Pre-filtered to the active counterparty when there is one (contract §2.4) — "Show all" lifts it.
  const scoped = cp && !showAll ? rows.filter((r) => r.counterpartyRef === cp.reference) : rows;
  const items: EntityPickerItem[] = useMemo(() => {
    const base = scoped.slice();
    const sel = selected ? rows.find((r) => r.ipNoteRef === selected) : undefined;
    if (sel && !base.includes(sel)) base.unshift(sel);
    return base.map((r) => ({
      id: String(r.ipNoteRef),
      label: `${r.ipNoteRef} · ${r.counterpartyName || r.counterpartyRef}`,
      sublabel: `${r.facilityType ?? "—"} · ${r.currency ? fmt.moneyFull(r.proposedAmount, r.currency) : r.proposedAmount}`,
      meta: r.status,
    }));
  }, [scoped, rows, selected]);

  const cols: Col<any>[] = [
    { key: "ipNoteRef", header: "IP note", nowrap: true, render: (r) => <span className="ref">{r.ipNoteRef}</span> },
    {
      key: "counterpartyName", header: "Counterparty", value: (r) => r.counterpartyName ?? "",
      render: (r) => <span>{r.counterpartyName} <SubjectLink type="Counterparty" id={r.counterpartyRef} /></span>,
    },
    { key: "facilityType", header: "Facility", render: (r) => r.facilityType ?? "—" },
    {
      key: "proposedAmount", header: "Proposed amount", align: "right", nowrap: true, value: (r) => r.proposedAmount ?? 0,
      render: (r) => (r.currency ? fmt.money(r.proposedAmount, r.currency) : String(r.proposedAmount ?? "—")),
    },
    { key: "raisedBy", header: "Raised by", render: (r) => r.raisedBy ?? "—" },
    { key: "status", header: "Status", render: (r) => <StatusChip status={r.status} /> },
  ];

  const context = (
    <div className="deal-bar-row">
      <EntityPicker label="IP note" items={items} value={selected} onChange={setSelected}
        placeholder="Select an IP note" loading={list.loading} className="deal-bar-picker" />
      {cp && (
        <div className="deal-bar-facts">
          {showAll
            ? <span className="small muted">Showing every counterparty's notes</span>
            : <span className="small muted">Showing records for <span className="ref">{cp.reference}</span></span>}
          <Button kind="ghost" size="sm" onClick={() => setShowAll(!showAll)}>
            {showAll ? `Only ${cp.reference}` : "Show all"}
          </Button>
        </div>
      )}
    </div>
  );

  return (
    <div className="grid">
      <PageHeader
        lanes={["human"]}
        context={context}
        actions={<Button onClick={() => setCreating(true)}>+ New IP note</Button>}
      />

      {selected && (
        <IpNoteDetail key={selected} refId={selected} onChange={list.reload} />
      )}

      <Card title={cp && !showAll ? `Note register · ${cp.reference}` : "Note register"}
        right={<HumanBadge label="NAMED HUMAN DECIDES" />}>
        <DataTable id="ipnotes-list" columns={cols} rows={scoped} rowKey={(r: any) => String(r.ipNoteRef)}
          loading={list.loading} error={list.error}
          onRowClick={(r: any) => setSelected(r.ipNoteRef)}
          rowClassName={(r: any) => (r.ipNoteRef === selected ? "is-selected" : undefined)}
          initialSort={{ key: "id", dir: "desc" }}
          empty={<EmptyState glyph="◳"
            title={cp && !showAll ? `No IP notes for ${cp.reference}` : "No IP notes yet"}
            sub="An IP note captures the prospect and proposed structure, is decided by a different named human, and on approval converts into a deal. Raise one with + New IP note."
            action={<Button kind="subtle" onClick={() => setCreating(true)}>+ New IP note</Button>} />} />
      </Card>

      {creating && (
        <CreateIpNoteModal
          onClose={() => setCreating(false)}
          onDone={(ref) => { setCreating(false); list.reload(); setSelected(ref); }}
        />
      )}
    </div>
  );
}

/* ---------------------------------------------------------------- create */

function CreateIpNoteModal({ onClose, onDone }: { onClose: () => void; onDone: (ref: string) => void }) {
  const { actor } = useApp();
  const { cp } = useCounterparty();
  const { counterparties, loading: cpLoading, error: cpError } = useCounterparties();
  // Every ACTIVE jurisdiction profile, not the onboarding list: an IP note is not onboarding, and
  // JURISDICTION_AVAILABILITY governs only which jurisdictions a NEW counterparty may be onboarded under.
  const profiles = useAsync<any[]>(() => config.jurisdictions(), []);
  const { run, busy, refusal } = useAction();

  // The sponsored counterparty defaults to the active one; its segment defaults from the counterparty
  // record and stays the human's to change. The jurisdiction is the counterparty's own and is not a
  // choice: the deal the note converts into is booked under it, as + New deal books one (Deals.tsx).
  // Nothing here ever picks another jurisdiction for the counterparty.
  const [cpPick, setCpPick] = useState<string | null>(null);
  const cpId = cpPick ?? (cp?.id != null ? String(cp.id) : "");
  const sel = counterparties.find((c: any) => String(c.id) === cpId);
  const jurisdiction = sel?.jurisdiction ? String(sel.jurisdiction) : "";
  const activeCodes = useMemo(() => new Set<string>((profiles.data ?? [])
    .map((j: any) => String(j?.code ?? "")).filter(Boolean)), [profiles.data]);
  const jurisdictionProblem = !sel ? null
    : !jurisdiction ? `${sel.legalName ?? sel.reference} states no jurisdiction — record it on the counterparty first`
    : profiles.error ? `Jurisdiction profiles unavailable — ${profiles.error}`
    : profiles.data && !activeCodes.has(jurisdiction)
      ? `${jurisdiction}, the counterparty's jurisdiction, is not an active jurisdiction profile — no note can be raised under it`
      : null;
  const [segPick, setSegPick] = useState<string | null>(null);
  const segment = segPick ?? (sel?.segment ?? "");
  const [facilityType, setFacilityType] = useState("");
  const [proposedAmount, setProposedAmount] = useState("");
  const [currency, setCurrency] = useState("");
  const [tenorMonths, setTenorMonths] = useState("");
  const [purpose, setPurpose] = useState("");
  const [prospectSummary, setProspectSummary] = useState("");
  const [tried, setTried] = useState(false);

  const errors = {
    cp: !sel ? "Select a counterparty" : null,
    jurisdiction: jurisdictionProblem ?? (sel && profiles.loading ? "Still reading the jurisdiction profiles — try again in a moment" : null),
    segment: !segment ? "Select a segment" : null,
    facilityType: !facilityType ? "Select a facility type" : null,
    amount: !(Number(proposedAmount) > 0) ? "Proposed amount must be a positive number" : null,
    currency: !currency ? "Select a currency" : null,
    tenor: !(Number(tenorMonths) > 0) ? "Tenor must be a positive number of months" : null,
  };
  const valid = Object.values(errors).every((e) => !e);
  const show = (e: string | null) => (tried ? e : null);

  const submit = () => {
    setTried(true);
    if (!valid || !sel) return;
    run(() => ipNotes.create({
      counterpartyId: Number(sel.id),
      counterpartyRef: String(sel.reference ?? ""),
      counterpartyName: String(sel.legalName ?? ""),
      jurisdiction, segment, facilityType,
      proposedAmount: Number(proposedAmount),
      currency, tenorMonths: Number(tenorMonths),
      purpose: purpose.trim() || undefined,
      prospectSummary: prospectSummary.trim() || undefined,
    }, actor), {
      success: (n: any) => `IP note ${n?.ipNoteRef} created as DRAFT`,
      onDone: (n: any) => onDone(String(n?.ipNoteRef ?? "")),
    });
  };

  return (
    <Modal
      title="Raise an IP note"
      sub="Created as DRAFT under your name; submit it to route it for a credit decision."
      onClose={onClose}
      footer={
        <>
          <Button kind="subtle" onClick={onClose}>Cancel</Button>
          <Button onClick={submit} busy={busy}>Create draft</Button>
        </>
      }
    >
      <div className="form-grid">
        <Field label="Counterparty" required error={show(errors.cp) ?? (cpError ? `Counterparty list unavailable — ${cpError}` : null)}
          hint="The prospect / obligor this note sponsors.">
          <Select value={cpId} onChange={(v) => setCpPick(v)} autoSingle={false} ariaLabel="Counterparty"
            placeholder={cpLoading ? "Loading counterparties…" : "Select a counterparty"}
            options={counterparties.map((c: any) => ({ code: String(c.id), label: `${c.legalName} · ${c.reference}` }))} />
        </Field>
        <Field label="Jurisdiction" required error={jurisdictionProblem ?? show(errors.jurisdiction)}
          hint="The counterparty's own: the deal this note converts into is booked under it.">
          <input value={jurisdiction} readOnly aria-readonly="true" aria-label="Jurisdiction"
            placeholder={sel ? "" : "Select a counterparty first"} />
        </Field>
        <Field label="Segment" required error={show(errors.segment)}>
          <CodeSelect domain="SEGMENT" value={segment} onChange={(v) => setSegPick(v)} placeholder="Select a segment" ariaLabel="Segment" />
        </Field>
        <Field label="Facility type" required error={show(errors.facilityType)}>
          <CodeSelect domain="FACILITY_TYPE" value={facilityType} onChange={setFacilityType} placeholder="Select a facility type" ariaLabel="Facility type" />
        </Field>
        <Field label="Proposed amount" required error={show(errors.amount)} hint="A captured input — quoted verbatim on the note.">
          <input value={proposedAmount} onChange={(e) => setProposedAmount(e.target.value)} inputMode="decimal" placeholder="e.g. 400000000" />
        </Field>
        <Field label="Currency" required error={show(errors.currency)}>
          <CodeSelect domain="CURRENCY" value={currency} onChange={setCurrency} placeholder="Select a currency" ariaLabel="Currency" />
        </Field>
        <Field label="Tenor (months)" required error={show(errors.tenor)}>
          <input value={tenorMonths} onChange={(e) => setTenorMonths(e.target.value)} inputMode="numeric" placeholder="e.g. 60" />
        </Field>
        <Field label="Purpose">
          <input value={purpose} onChange={(e) => setPurpose(e.target.value)} placeholder="e.g. Capex" />
        </Field>
      </div>
      <Field label="Prospect summary">
        <textarea value={prospectSummary} onChange={(e) => setProspectSummary(e.target.value)} rows={3}
          placeholder="Relationship and rationale supporting the in-principle ask" />
      </Field>
      {refusal && <RefusalNotice message={refusal} />}
    </Modal>
  );
}

/* ---------------------------------------------------------------- detail + workflow */

function IpNoteDetail({ refId, onChange }: { refId: string; onChange: () => void }) {
  const view = useAsync<any>(() => ipNotes.get(refId), [refId]);
  if (view.errorStatus === 404) return <Notice kind="warn">Record {refId} not found</Notice>;
  return (
    <AsyncState q={view} what={`IP note ${refId}`}>
      {(n: any) => <IpNoteBody n={n} onChange={() => { view.reload(); onChange(); }} />}
    </AsyncState>
  );
}

function IpNoteBody({ n, onChange }: { n: any; onChange: () => void }) {
  const { actor } = useApp();
  const { run, busy, refusal } = useAction();
  const ref = String(n.ipNoteRef);
  const st = String(n.status ?? "");
  const isRaiser = sameActor(actor, n.raisedBy);
  const sodText = `You (${actor}) raised this note — a different person must decide it (SoD)`;

  const submit = () => run(() => ipNotes.submit(ref, actor), {
    success: `${ref} submitted for approval`, reload: onChange, conflict: CONFLICT,
  });
  const approve = () => run((input) => ipNotes.approve(ref, (input?.note as string)?.trim() || undefined, actor), {
    confirm: {
      title: `Approve IP note ${ref}?`,
      body: "Approval needs a credit-approval authority and is recorded under your name. It moves no limit, exposure, rating or price.",
      confirmLabel: "Approve",
      fields: [{ name: "note", label: "Note (optional)", kind: "textarea" }],
    },
    success: `${ref} approved`, reload: onChange, conflict: CONFLICT,
  });
  const reject = () => run((input) => ipNotes.reject(ref, String(input?.reason ?? "").trim(), actor), {
    confirm: {
      title: `Reject IP note ${ref}?`,
      confirmLabel: "Reject", tone: "danger",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
    },
    success: `${ref} rejected`, reload: onChange, conflict: CONFLICT,
  });
  const withdraw = () => run(() => ipNotes.withdraw(ref, actor), {
    confirm: {
      title: `Withdraw IP note ${ref}?`,
      body: "The note leaves the approval queue and cannot be converted. The server records the withdrawal under your name; it takes no reason.",
      confirmLabel: "Withdraw", tone: "danger",
    },
    success: `${ref} withdrawn`, reload: onChange, conflict: CONFLICT,
  });
  const convert = () => run(() => ipNotes.convert(ref, actor), {
    confirm: {
      title: `Convert IP note ${ref} into a deal?`,
      body: "Creates a deal through the existing origination path; the new deal carries this note's reference.",
      confirmLabel: "Convert to deal",
    },
    success: (r: any) => `${ref} converted${r?.applicationRef ? ` to ${r.applicationRef}` : ""}`,
    reload: () => { onChange(); reloadDeals(); },
    conflict: CONFLICT,
  });

  return (
    <div className="grid">
      <Card title={`IP note · ${ref}`} sub={`${n.counterpartyName ?? ""} · ${n.counterpartyRef ?? ""}`}
        right={<StatusChip status={st} />}>
        <KeyValue keyPrefix="ipn" items={[
          ["Counterparty", <span key="cp">{n.counterpartyName ?? "—"} <SubjectLink type="Counterparty" id={n.counterpartyRef} /></span>],
          ["Facility", n.facilityType ?? "—"],
          ["Proposed amount", <span key="amt" className="ref">{n.currency ? fmt.moneyFull(n.proposedAmount, n.currency) : String(n.proposedAmount ?? "—")}</span>],
          ["Tenor", n.tenorMonths ? `${n.tenorMonths} months` : "—"],
          ["Jurisdiction · Segment", `${n.jurisdiction ?? "—"} · ${n.segment ?? "—"}`],
          ...(n.purpose ? [["Purpose", n.purpose] as [string, string]] : []),
          ["Raised by", n.raisedBy ?? "—"],
          ...(n.approverRole ? [["Authority", n.approverRole] as [string, string]] : []),
          ...(n.decidedBy ? [["Decided by", `${n.decidedBy}${n.decidedAt ? ` · ${fmt.dateTime(n.decidedAt)}` : ""}`] as [string, string]] : []),
          ...(n.decisionNote ? [["Decision note", n.decisionNote] as [string, string]] : []),
          ...(n.applicationRef ? [["Deal", <span key="deal">converted to <SubjectLink type="Application" id={n.applicationRef} deal={n.applicationRef} /></span>] as [string, ReactNode]] : []),
        ]} />
        {n.prospectSummary && (
          <Panel title="Prospect summary" className="mt-12">
            <p className="mt-4">{n.prospectSummary}</p>
          </Panel>
        )}
      </Card>

      <Card title="Workflow" right={<HumanBadge label="NAMED HUMAN DECIDES" />}>
        <div className="row">
          {st === "DRAFT" && <Button onClick={submit} busy={busy}>Submit for approval</Button>}
          {st === "PENDING_APPROVAL" && (
            <GateButton allowed={!isRaiser} reason={sodText} onClick={approve} busy={busy}>Approve</GateButton>
          )}
          {st === "PENDING_APPROVAL" && (
            <GateButton allowed={!isRaiser} reason={sodText} kind="danger" onClick={reject} busy={busy}>Reject</GateButton>
          )}
          {(st === "DRAFT" || st === "PENDING_APPROVAL") && (
            <GateButton allowed={isRaiser} reason={`Only the raiser (${n.raisedBy ?? "—"}) can withdraw this note`}
              kind="ghost" onClick={withdraw} busy={busy}>Withdraw</GateButton>
          )}
          {st === "APPROVED" && <Button onClick={convert} busy={busy}>Convert to deal</Button>}
          {st === "CONVERTED" && n.applicationRef && (
            <NavLink kind="button" to="workspace" deal={n.applicationRef}>Open the new deal</NavLink>
          )}
        </div>
        {refusal && <RefusalNotice message={refusal} />}
        <Notice kind="info">
          Approval and rejection need a credit-approval authority and a different person than the raiser (SoD); only the
          raiser can withdraw. Convert reuses the deal-creation path, and the new deal carries this note's reference. All
          server-enforced.
        </Notice>
      </Card>
    </div>
  );
}
