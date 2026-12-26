/**
 * Structuring — specialised deal / counterparty structure page.
 *
 * Covers group, joint/dual-obligor, syndication, FI ICR, and renewal-copy structures that sit
 * alongside a deal in origination-service. An RM or credit analyst sets the structure type,
 * manages participants (obligors, guarantors, lead bank, participant lenders), reads the
 * deterministic validation findings, copies a structure from a prior deal for renewals, and
 * proposes DoA-routed amendments to the facility of record. Every amount is in the DEAL's own
 * currency.
 */

import { type ReactNode, useEffect, useRef, useState } from "react";
import { amendments, initiation, origination, structure, syndication, fmt } from "../api";
import { ShariaAmendmentStatus } from "./ShariaAmendmentStatus";
import { useApp } from "../app-context";
import { sameActor, sodReason } from "../authz";
import {
  Badge, Button, Card, CodeSelect, type Col, DataTable, DeterministicBadge, EmptyState, ErrorState, Field,
  GateButton, HumanBadge, KeyValue, LoadingState, NavLink, Notice, PageHeader, Panel, RefusalNotice, RequireDeal,
  Select, Stat, StatGrid, StatusChip, SubjectLink, useAction, useAsync, useCounterparties, useDeals, useFocus,
} from "../ui";
import { ReasonCodePicker, chosenReasonCode } from "../components/ReasonCodePicker";

/** Validation finding levels (OK / WARN / ERROR) → chip tone. ERROR is not in the status vocabulary. */
function FindingChip({ level }: { level: string }) {
  // tone override: a validation ERROR blocks the structure (bad), WARN is advisory (warn)
  const tone = level === "OK" ? "ok" : level === "WARN" ? "warn" : level === "ERROR" ? "bad" : "neutral";
  return <StatusChip status={level} tone={tone} />;
}

const num = (s: string) => { const v = parseFloat(String(s).replace(/[, ]/g, "")); return Number.isFinite(v) ? v : NaN; };

export default function Structuring() {
  // focus=amendment:<id> (collections restructure / amendment deep links) — read once, here, so it
  // is consumed even while the deal is still loading.
  const focusAmendment = useFocus("amendment");
  return (
    <div className="grid">
      <PageHeader lanes={["human", "det"]} context="deal" />
      <RequireDeal sub="Choose a deal in the Deal picker above to view or configure its structure, participants and amendments.">
        {(ref, deal) => <StructuringBody key={ref} refId={ref} deal={deal} focusAmendment={focusAmendment} />}
      </RequireDeal>
    </div>
  );
}

function StructuringBody({ refId, deal, focusAmendment }: { refId: string; deal: any; focusAmendment?: string }) {
  const sv = useAsync(() => structure.get(refId), [refId]);
  const ccy: string = deal?.currency || "";
  const notSet = !sv.data && sv.errorStatus === 404;
  const s = sv.data?.structure;
  const parts: any[] = sv.data?.participants ?? [];

  return (
    <>
      {sv.loading && !sv.data ? <LoadingState label="Loading the structure" /> : notSet ? (
        <SetStructureCard refId={refId} onSaved={sv.reload} />
      ) : sv.error && !sv.data ? (
        <ErrorState what="the deal structure" error={sv.error} status={sv.errorStatus} onRetry={sv.reload} />
      ) : s ? (
        <>
          <StructureCard refId={refId} ccy={ccy} view={sv.data} />
          <ParticipantsCard refId={refId} ccy={ccy} parts={parts} onChanged={sv.reload} />
          {s.structureType === "SYNDICATION" && <SyndicationLifecycleCard refId={refId} ccy={ccy} participants={parts} onChanged={sv.reload} />}
        </>
      ) : null}

      <CopyFromCard refId={refId} onCopied={sv.reload} />
      <AmendmentsCard refId={refId} ccy={ccy} focusId={focusAmendment} />
    </>
  );
}

/* ------------------------------------------------------------------ set structure (none yet) */

function SetStructureCard({ refId, onSaved }: { refId: string; onSaved: () => void }) {
  const ctx = useApp();
  const { run, busy } = useAction();
  const groups = useAsync(() => initiation.listGroups(), []);
  const [sType, setSType] = useState("");
  const [islamic, setIslamic] = useState(false);
  const [group, setGroup] = useState("");
  const [lead, setLead] = useState("");
  const [total, setTotal] = useState("");
  const [ours, setOurs] = useState("");
  const [notes, setNotes] = useState("");
  const [err, setErr] = useState<Record<string, string>>({});

  const save = async () => {
    const e: Record<string, string> = {};
    if (!sType) e.sType = "Select a structure type";
    if (total.trim() && !(num(total) > 0)) e.total = "Enter a positive amount, or leave it blank";
    if (ours.trim() && !(num(ours) > 0)) e.ours = "Enter a positive amount, or leave it blank";
    setErr(e);
    if (Object.keys(e).length) return;
    await run(() => structure.set(refId, {
      structureType: sType, islamic,
      groupReference: group || undefined, leadArranger: lead.trim() || undefined,
      totalDealAmount: total.trim() ? num(total) : undefined, ourShareAmount: ours.trim() ? num(ours) : undefined,
      notes: notes.trim() || undefined,
    }, ctx.actor), { success: "Structure saved", reload: onSaved });
  };

  const groupList: any[] = groups.data || [];
  return (
    <Card title="Set structure" sub="No structure is set for this deal yet. Define the structure type before adding participants.">
      <div className="form-grid">
        <Field label="Structure type" required error={err.sType ?? null}>
          <CodeSelect domain="STRUCTURE_TYPE" value={sType} onChange={setSType} placeholder="Select…" />
        </Field>
        <Field label="Borrower group" hint={groupList.length === 0 && !groups.loading ? "No borrower group is listed — create one on Borrower Groups." : "For a GROUP structure."}>
          <Select value={group} onChange={setGroup} placeholder="(none)" autoSingle={false}
            options={groupList.map((g) => ({ code: String(g.reference), label: `${g.name} · ${g.reference}` }))} />
        </Field>
        <Field label="Lead arranger">
          <input value={lead} onChange={(e) => setLead(e.target.value)} placeholder="Bank name" />
        </Field>
        <Field label="Total deal amount" error={err.total ?? null}>
          <input inputMode="decimal" value={total} onChange={(e) => setTotal(e.target.value)} />
        </Field>
        <Field label="Our share amount" error={err.ours ?? null}>
          <input inputMode="decimal" value={ours} onChange={(e) => setOurs(e.target.value)} />
        </Field>
        <Field label="Notes">
          <input value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="Optional context" />
        </Field>
        <Field label="Islamic window">
          <label className="row gap-6">
            <input type="checkbox" checked={islamic} onChange={(e) => setIslamic(e.target.checked)} />
            Islamic (Shariah-compliant)
          </label>
        </Field>
      </div>
      <p className="muted small">Amounts are in the deal currency. {groupList.length === 0 && !groups.loading && <>Groups are managed on <NavLink to="groups">Borrower Groups</NavLink>.</>}</p>
      <div className="row mt-8">
        <Button busy={busy} onClick={save}>Save structure</Button>
      </div>
    </Card>
  );
}

/* ------------------------------------------------------------------ structure detail */

function StructureCard({ refId, ccy, view }: { refId: string; ccy: string; view: any }) {
  const s = view.structure;
  const findings: any[] = view.findings ?? [];
  return (
    <Card title="Structure"
      right={<span className="row gap-6">
        <DeterministicBadge />
        {/* tone override: VALID / INVALID is the structure validator verdict, not a workflow status */}
        <StatusChip status={view.valid ? "VALID" : "INVALID"} tone={view.valid ? "ok" : "bad"} />
      </span>}>
      <div className="row gap-6">
        <Badge kind="info">{s.structureType}</Badge>
        {s.islamic && <Badge kind="info">ISLAMIC WINDOW</Badge>}
        {s.copiedFromReference && (
          <span className="muted small">copied from <SubjectLink type="Application" id={s.copiedFromReference} deal={s.copiedFromReference} /></span>
        )}
        {s.structureType === "SYNDICATION" && (
          <>
            <NavLink to="syndication" kind="chip">Syndication →</NavLink>
            <NavLink to="syndicationim" kind="chip">Syndication IM →</NavLink>
          </>
        )}
      </div>
      {(s.groupReference || s.leadArranger || s.notes) && (
        <div className="mt-12">
          <KeyValue keyPrefix="structure" items={[
            ...(s.groupReference ? [["Borrower group", <SubjectLink key="g" type="Group" id={s.groupReference} />] as [ReactNode, ReactNode]] : []),
            ...(s.leadArranger ? [["Lead arranger", s.leadArranger] as [ReactNode, ReactNode]] : []),
            ...(s.notes ? [["Notes", s.notes] as [ReactNode, ReactNode]] : []),
          ]} />
        </div>
      )}
      <div className="mt-12">
        <StatGrid>
          <Stat label="Our share" value={s.ourSharePct != null ? `${fmt.num(s.ourSharePct, 1)}%` : "—"} />
          <Stat label={`Total deal (${ccy || "ccy not stated"})`} value={s.totalDealAmount != null ? fmt.money(s.totalDealAmount, ccy) : "—"} />
          <Stat label="Our amount" value={s.ourShareAmount != null ? fmt.money(s.ourShareAmount, ccy) : "—"} />
          <Stat label="Obligor Σ%" value={view.obligorShareSumPct != null ? `${fmt.num(view.obligorShareSumPct, 1)}%` : "—"} />
          <Stat label="Lender committed Σ" value={view.lenderCommittedSum != null ? fmt.money(view.lenderCommittedSum, ccy) : "—"} />
        </StatGrid>
      </div>
      {findings.length > 0 && (
        <Panel title="Validation findings" right={<DeterministicBadge label="DETERMINISTIC CHECKS" />}>
          <DataTable minimal id={`structure-findings-${refId}`} rows={findings.map((f, i) => ({ ...f, _i: i }))} rowKey={(f: any) => String(f._i)}
            columns={[
              { key: "level", header: "Level", render: (f: any) => <FindingChip level={f.level} /> },
              { key: "message", header: "Finding" },
            ]} />
        </Panel>
      )}
    </Card>
  );
}

/* ------------------------------------------------------------------ participants */

const OBLIGOR_ROLES = new Set(["PRIMARY_OBLIGOR", "CO_OBLIGOR", "JOINT_OBLIGOR", "GUARANTOR", "CO_BORROWER"]);

function ParticipantsCard({ refId, ccy, parts, onChanged }: { refId: string; ccy: string; parts: any[]; onChanged: () => void }) {
  const ctx = useApp();
  const { run, busy } = useAction();
  const { counterparties } = useCounterparties();
  const known = new Set(counterparties.map((c) => c?.reference).filter(Boolean));
  const [open, setOpen] = useState(false);
  const [pick, setPick] = useState("");
  const [role, setRole] = useState("");
  const [name, setName] = useState("");
  const [extRef, setExtRef] = useState("");
  const [share, setShare] = useState("");
  const [committed, setCommitted] = useState("");
  const [liability, setLiability] = useState("");
  const [err, setErr] = useState<Record<string, string>>({});

  const choose = (id: string) => {
    setPick(id);
    const cp = counterparties.find((c) => String(c.id) === id);
    if (cp) { setName(cp.legalName || ""); setExtRef(cp.reference || ""); }
  };

  const add = async () => {
    const e: Record<string, string> = {};
    if (!role) e.role = "Select a role";
    if (!name.trim()) e.name = "Name is required";
    if (share.trim() && !(num(share) >= 0)) e.share = "Enter a percentage";
    if (committed.trim() && !(num(committed) >= 0)) e.committed = "Enter an amount";
    setErr(e);
    if (Object.keys(e).length) return;
    const r = await run(() => structure.addParticipant(refId, {
      role, name: name.trim(), externalRef: extRef.trim() || undefined,
      sharePct: share.trim() ? num(share) : undefined, committedAmount: committed.trim() ? num(committed) : undefined,
      liabilityType: liability || undefined,
    }, ctx.actor), { success: "Participant added", reload: onChanged });
    if (r) { setPick(""); setName(""); setExtRef(""); setShare(""); setCommitted(""); setOpen(false); }
  };

  const remove = (p: any) => run(() => structure.removeParticipant(p.id, ctx.actor), {
    confirm: {
      title: `Remove ${p.name}?`, tone: "danger", confirmLabel: "Remove participant",
      body: `${p.name} (${p.role}) leaves this deal's structure. Shares and validation findings are recomputed.`,
    },
    success: "Participant removed", reload: onChanged,
  });

  const cols: Col<any>[] = [
    { key: "ordinal", header: "#", align: "right", width: "48px", render: (p) => p.ordinal, value: (p) => p.ordinal ?? 0 },
    { key: "role", header: "Role", render: (p) => <Badge kind="info">{p.role}</Badge>, value: (p) => p.role ?? "" },
    { key: "name", header: "Name", render: (p) => (p.externalRef && known.has(p.externalRef) && OBLIGOR_ROLES.has(p.role)
      ? <SubjectLink type="Counterparty" id={p.externalRef} cp={p.externalRef} label={p.name} />
      : p.name), value: (p) => p.name ?? "" },
    { key: "externalRef", header: "Ext ref", nowrap: true, render: (p) => (p.externalRef
      ? (known.has(p.externalRef) ? <SubjectLink type="Counterparty" id={p.externalRef} cp={p.externalRef} /> : <span className="ref">{p.externalRef}</span>)
      : <span className="muted">—</span>), value: (p) => p.externalRef ?? "" },
    { key: "sharePct", header: "Share %", align: "right", render: (p) => (p.sharePct ? `${fmt.num(p.sharePct, 1)}%` : "—"), value: (p) => p.sharePct ?? 0 },
    { key: "committedAmount", header: `Committed (${ccy || "ccy not stated"})`, align: "right", nowrap: true,
      render: (p) => (p.committedAmount != null ? fmt.money(p.committedAmount, ccy) : "—"), value: (p) => p.committedAmount ?? 0 },
    { key: "liabilityType", header: "Liability", render: (p) => (p.liabilityType ? <Badge>{p.liabilityType}</Badge> : <span className="muted">—</span>), value: (p) => p.liabilityType ?? "" },
    { key: "_actions", header: "", sortable: false, filterable: false, csv: false,
      render: (p) => <Button kind="subtle" size="sm" busy={busy} onClick={() => { void remove(p); }}>Remove</Button> },
  ];

  return (
    <Card title="Participants"
      right={<Button kind="ghost" onClick={() => setOpen((o) => !o)}>{open ? "Cancel" : "+ Add participant"}</Button>}>
      <DataTable id={`structuring-participants-${refId}`} columns={cols} rows={parts} rowKey={(p) => String(p.id)}
        empty={<EmptyState glyph="◫" title="No participants yet" sub="Add obligors, guarantors or lenders with + Add participant." />} />
      {open && (
        <Panel title="Add participant">
          <div className="form-grid">
            <Field label="Role" required error={err.role ?? null}>
              <CodeSelect domain="PARTICIPANT_ROLE" value={role} onChange={setRole} placeholder="Select…" />
            </Field>
            <Field label="Counterparty (optional)" hint="Fills the name and reference for an onboarded counterparty.">
              <Select value={pick} onChange={choose} placeholder="(not onboarded / a lender)" autoSingle={false}
                options={counterparties.map((c) => ({ code: String(c.id), label: `${c.legalName} · ${c.reference}` }))} />
            </Field>
            <Field label="Name" required error={err.name ?? null}>
              <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Counterparty or bank name" />
            </Field>
            <Field label="External ref">
              <input value={extRef} onChange={(e) => setExtRef(e.target.value)} placeholder="CIF / external ID" />
            </Field>
            <Field label="Liability type">
              <CodeSelect domain="LIABILITY_TYPE" value={liability} onChange={setLiability} placeholder="(none)" autoSingle={false} />
            </Field>
            <Field label="Share %" error={err.share ?? null}>
              <input inputMode="decimal" value={share} onChange={(e) => setShare(e.target.value)} />
            </Field>
            <Field label={`Committed amount (${ccy || "deal currency"})`} error={err.committed ?? null}>
              <input inputMode="decimal" value={committed} onChange={(e) => setCommitted(e.target.value)} />
            </Field>
          </div>
          <div className="row mt-8">
            <Button busy={busy} onClick={add}>Add participant</Button>
            <Button kind="subtle" onClick={() => setOpen(false)}>Cancel</Button>
          </div>
        </Panel>
      )}
    </Card>
  );
}

/* ------------------------------------------------------------------ copy from another deal */

function CopyFromCard({ refId, onCopied }: { refId: string; onCopied: () => void }) {
  const ctx = useApp();
  const { run, busy } = useAction();
  const { deals } = useDeals();
  const [src, setSrc] = useState("");
  const others = deals.filter((d) => d.reference !== refId);
  const copy = () => run(() => structure.copyFrom(refId, src, ctx.actor), {
    confirm: {
      title: `Copy the structure of ${src} onto ${refId}?`,
      body: "Copies the structure type and participants from the source deal. The server refuses (409) if this deal already has a structure that may not be replaced.",
      confirmLabel: "Copy structure",
    },
    success: `Structure copied from ${src}`, reload: onCopied,
    conflict: (m) => `Not copied — ${m}`,
  });
  return (
    <Card title="Copy structure from another deal" sub="For amendments and renewals — copies the structure type and participants from the source deal.">
      <div className="form-grid">
        <Field label="Source deal">
          <Select value={src} onChange={setSrc} placeholder="Select a deal" autoSingle={false}
            options={others.map((d: any) => ({ code: d.reference, label: `${d.reference} · ${d.counterpartyName} · ${d.status}` }))} />
        </Field>
        <div className="row">
          <Button disabled={!src} busy={busy} onClick={copy}>Copy from</Button>
        </div>
      </div>
    </Card>
  );
}

/* ------------------------------------------------------------------ amendments */

/**
 * Post-sanction facility amendments: propose an increase / decrease / tenor extension; the
 * required authority is routed from the DoA matrix on the post-amendment total exposure, and
 * approval needs that authority RANK plus a different human than the proposer. On approval the
 * facility of record and the limit tree update immediately.
 */
function AmendmentsCard({ refId, ccy, focusId }: { refId: string; ccy: string; focusId?: string }) {
  const ctx = useApp();
  const { run, busy, refusal, refusalKind } = useAction();
  const facs = useAsync(() => origination.facilities(refId), [refId]);
  const history = useAsync(() => amendments.history(refId), [refId]);
  const [facilityRef, setFacilityRef] = useState("");
  const [newAmount, setNewAmount] = useState("");
  const [newTenor, setNewTenor] = useState("");
  const [reason, setReason] = useState("");
  const [reasonCode, setReasonCode] = useState("");
  const [err, setErr] = useState<Record<string, string>>({});
  const [selected, setSelected] = useState<string | undefined>(focusId);
  const cardRef = useRef<HTMLDivElement>(null);

  useEffect(() => { if (focusId) setSelected(focusId); }, [focusId]);
  const rows: any[] = history.data ?? [];
  const focusMissing = !!selected && !!history.data && !rows.some((a) => String(a.id) === selected);
  useEffect(() => {
    if (selected && history.data && rows.some((a) => String(a.id) === selected)) {
      cardRef.current?.scrollIntoView({ block: "start", behavior: "smooth" });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected, history.data]);

  const facility = (facs.data ?? []).find((f: any) => f.reference === facilityRef);
  const facCcy: string = facility?.currency || ccy;

  async function propose() {
    const e: Record<string, string> = {};
    if (!facilityRef) e.facility = "Pick a facility";
    if (!reason.trim()) e.reason = "A reason is required";
    const amt = num(newAmount), ten = parseInt(newTenor, 10);
    if (newAmount.trim() && !(amt > 0)) e.amount = "Enter a positive amount, or leave it blank";
    if (newTenor.trim() && !(ten > 0)) e.tenor = "Enter whole months, or leave it blank";
    if (!newAmount.trim() && !newTenor.trim()) e.amount = "Change the amount, the tenor, or both";
    setErr(e);
    if (Object.keys(e).length) return;
    const body: any = { facilityRef, reason: reason.trim() };
    // An AMENDMENT_REASON code only when one was chosen: with none the body is the one sent before (no key).
    const code = chosenReasonCode(reasonCode);
    if (code) body.reasonCode = code;
    if (newAmount.trim()) body.newAmount = amt;
    if (newTenor.trim()) body.newTenorMonths = ten;
    const a = await run(() => amendments.propose(refId, body, ctx.actor), {
      success: (x: any) => `Amendment proposed — needs ${x.requiredAuthority} to approve`, reload: history.reload,
    });
    if (a) { setNewAmount(""); setNewTenor(""); setReason(""); setReasonCode(""); setSelected(String(a.id)); }
  }

  const describe = (a: any) => {
    const c = a.currency || ccy;
    return [
      a.proposedAmount != null ? `${fmt.money(a.currentAmount, c)} → ${fmt.money(a.proposedAmount, c)}` : null,
      a.proposedTenorMonths != null ? `${a.currentTenorMonths}m → ${a.proposedTenorMonths}m` : null,
    ].filter(Boolean).join(" · ");
  };

  const approve = (a: any) => run((input) => amendments.approve(a.id, { comment: String(input?.reason ?? "").trim() }, ctx.actor), {
    confirm: {
      title: `Approve amendment #${a.id}?`,
      body: (
        <>
          <KeyValue keyPrefix="amend" items={[["Change", describe(a)], ["Required authority", a.requiredAuthority], ["Proposed by", a.proposedBy ?? "—"], ["Proposer's reason", a.reason ?? "—"]]} />
          <Notice kind="warn">Approving moves the facility of record and the limit tree.</Notice>
        </>
      ),
      confirmLabel: "Approve amendment",
      fields: [{ name: "reason", label: "Approval reason", kind: "textarea", required: true }],
    },
    success: "Amendment approved — facility of record and limit tree updated", reload: history.reload,
  });

  const reject = (a: any) => run((input) => amendments.reject(a.id, { reason: String(input?.reason ?? "").trim() }, ctx.actor), {
    confirm: {
      title: `Reject amendment #${a.id}?`, tone: "danger", confirmLabel: "Reject amendment",
      body: `${describe(a)} — the facility of record stays as it is.`,
      fields: [{ name: "reason", label: "Rejection reason", kind: "textarea", required: true }],
    },
    success: "Amendment rejected", reload: history.reload,
  });

  const cols: Col<any>[] = [
    { key: "id", header: "#", align: "right", value: (a) => a.id },
    { key: "amendmentType", header: "Type", render: (a) => <span className="mono">{a.amendmentType}</span> },
    { key: "change", header: "Change", sortable: false, render: (a) => describe(a) || "—" },
    { key: "requiredAuthority", header: "Authority", render: (a) => <Badge kind="info">{a.requiredAuthority}</Badge> },
    { key: "proposedBy", header: "Proposed by", render: (a) => <span className="ref">{a.proposedBy ?? "—"}</span> },
    { key: "status", header: "Status", render: (a) => <span className="row gap-6"><StatusChip status={a.status} />
      <ShariaAmendmentStatus reference={refId} amendmentId={a.id} onChange={history.reload} /></span>, value: (a) => a.status ?? "" },
    { key: "_act", header: "", sortable: false, filterable: false, csv: false, render: (a) => {
      if (a.status !== "PROPOSED") return a.decidedBy ? <span className="muted small">by {a.decidedBy}</span> : null;
      const why = sodReason(ctx.actor, { maker: a.proposedBy, rule: "PROPOSER ≠ APPROVER", makerRole: "proposer" });
      return (
        <span className="row gap-6">
          <GateButton allowed={!why} reason={why} kind="subtle" size="sm" busy={busy} onClick={() => { void approve(a); }}>Approve</GateButton>
          <GateButton allowed={!why} reason={why} kind="ghost" size="sm" busy={busy} onClick={() => { void reject(a); }}>Reject</GateButton>
        </span>
      );
    } },
  ];

  return (
    <div ref={cardRef}>
      <Card title="Post-sanction amendments" right={<HumanBadge label="DoA-ROUTED" />}
        sub="Increase, decrease or tenor extension — routed through the same DoA matrix that sanctioned the deal. The approver needs the routed authority rank; proposer ≠ approver.">
        {focusMissing && (
          <Notice kind="warn" title={`Amendment ${selected} is not on ${refId}`}>
            No read locates an amendment by its id alone, so this screen cannot switch to its deal — pick the deal the
            amendment belongs to in the Deal picker above.
          </Notice>
        )}
        {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} rule="PROPOSER ≠ APPROVER" />}
        <div className="form-grid">
          <Field label="Facility" required error={err.facility ?? null}>
            {facs.error ? <ErrorState what="facilities" error={facs.error} status={facs.errorStatus} onRetry={facs.reload} /> : (
              <Select value={facilityRef} onChange={setFacilityRef} placeholder="Select a facility" autoSingle={false}
                options={(facs.data ?? []).map((f: any) => ({
                  code: f.reference, label: `${f.facilityType} · ${fmt.money(f.amount, f.currency || ccy)} · ${f.tenorMonths}m`,
                }))} />
            )}
          </Field>
          <Field label={`New amount (${facCcy || "facility currency"}) — blank = unchanged`} error={err.amount ?? null}>
            <input inputMode="decimal" value={newAmount} onChange={(e) => setNewAmount(e.target.value)} />
          </Field>
          <Field label="New tenor months — blank = unchanged" error={err.tenor ?? null}>
            <input inputMode="numeric" value={newTenor} onChange={(e) => setNewTenor(e.target.value)} />
          </Field>
          <Field label="Reason" required error={err.reason ?? null}>
            <input value={reason} onChange={(e) => setReason(e.target.value)} />
          </Field>
          <ReasonCodePicker type="AMENDMENT_REASON" value={reasonCode} onChange={setReasonCode} />
        </div>
        <div className="row mt-8">
          <Button busy={busy} onClick={propose}>Propose amendment</Button>
        </div>
        <div className="mt-12">
          {history.error ? <ErrorState what="amendments" error={history.error} status={history.errorStatus} onRetry={history.reload} /> : (
            <DataTable id={`amendments-${refId}`} columns={cols} rows={rows} rowKey={(a) => String(a.id)} loading={history.loading && !history.data}
              initialSort={{ key: "id", dir: "desc" }}
              rowClassName={(a) => (String(a.id) === selected ? "is-selected" : undefined)}
              empty={<EmptyState glyph="◫" title="No amendments on this deal yet" sub="Propose one above once the deal is sanctioned." />} />
          )}
        </div>
      </Card>
    </div>
  );
}

/* ------------------------------------------------------------------ syndication lifecycle */

/**
 * Syndication lifecycle: invitations (lead sends, invitee accepts/declines — accepted invitees
 * materialise as participant rows) and secondary transfers (transferor sells unfunded commitment
 * to a new bank, agent settles — funded historical allocations stay with the seller).
 */
function SyndicationLifecycleCard({ refId, ccy, participants, onChanged }: {
  refId: string; ccy: string; participants: any[]; onChanged: () => void;
}) {
  const ctx = useApp();
  const { run, busy, refusal, refusalKind } = useAction();
  const invs = useAsync(() => syndication.invitations(refId), [refId]);
  const xfers = useAsync(() => syndication.transfers(refId), [refId]);

  const [iName, setIName] = useState("");
  const [iRef, setIRef] = useState("");
  const [iAmt, setIAmt] = useState("");
  const [iDays, setIDays] = useState("");
  const [iTerms, setITerms] = useState("");
  const [iErr, setIErr] = useState<Record<string, string>>({});

  const [tFrom, setTFrom] = useState("");
  const [tToBank, setTToBank] = useState("");
  const [tToBankRef, setTToBankRef] = useState("");
  const [tAmt, setTAmt] = useState("");
  const [tReason, setTReason] = useState("");
  const [tErr, setTErr] = useState<Record<string, string>>({});

  const lenders = participants.filter((p: any) => p.role === "LEAD_BANK" || p.role === "PARTICIPANT_LENDER");

  async function sendInvitation() {
    const e: Record<string, string> = {};
    if (!iName.trim()) e.name = "Bank name is required";
    if (!(num(iAmt) > 0)) e.amt = "Enter the proposed commitment";
    if (iDays.trim() && !(parseInt(iDays, 10) > 0)) e.days = "Enter whole days, or leave it blank";
    setIErr(e);
    if (Object.keys(e).length) return;
    const r = await run(() => syndication.invite(refId, {
      invitedBank: iName.trim(), invitedBankRef: iRef.trim() || undefined,
      proposedCommitment: num(iAmt), proposedRole: "PARTICIPANT_LENDER", currency: ccy || undefined,
      terms: iTerms.trim() || undefined, expiresInDays: iDays.trim() ? parseInt(iDays, 10) : undefined,
    }, ctx.actor), { success: `Invitation sent to ${iName.trim()}`, reload: invs.reload });
    if (r) { setIName(""); setIRef(""); setIAmt(""); setIDays(""); setITerms(""); }
  }

  const acceptInv = (inv: any) => run(() => syndication.acceptInvitation(inv.id, ctx.actor), {
    confirm: {
      title: `Accept the invitation to ${inv.invitedBank}?`, confirmLabel: "Accept invitation",
      body: `${inv.invitedBank} joins the syndicate as a participant lender with ${fmt.money(inv.proposedCommitment, inv.currency || ccy)} committed.`,
    },
    success: "Invitation accepted — the lender joins the syndicate", reload: () => { invs.reload(); onChanged(); },
  });
  const declineInv = (inv: any) => run((input) => syndication.declineInvitation(inv.id, { reason: String(input?.reason ?? "").trim() }, ctx.actor), {
    confirm: {
      title: `Decline the invitation to ${inv.invitedBank}?`, tone: "danger", confirmLabel: "Decline",
      fields: [{ name: "reason", label: "Decline reason", kind: "textarea", required: true }],
    },
    success: "Invitation declined", reload: invs.reload,
  });
  const withdrawInv = (inv: any) => run((input) => syndication.withdrawInvitation(inv.id, { reason: String(input?.reason ?? "").trim() }, ctx.actor), {
    confirm: {
      title: `Withdraw the invitation to ${inv.invitedBank}?`, tone: "danger", confirmLabel: "Withdraw",
      fields: [{ name: "reason", label: "Withdrawal reason", kind: "textarea", required: true }],
    },
    success: "Invitation withdrawn", reload: invs.reload,
  });

  async function proposeTransfer() {
    const e: Record<string, string> = {};
    if (!tFrom) e.from = "Pick the selling lender";
    if (!tToBank.trim()) e.to = "Buyer is required";
    if (!(num(tAmt) > 0)) e.amt = "Enter the transfer amount";
    setTErr(e);
    if (Object.keys(e).length) return;
    const r = await run(() => syndication.proposeTransfer(refId, {
      fromParticipantId: Number(tFrom), toBank: tToBank.trim(), toBankRef: tToBankRef.trim() || undefined,
      transferAmount: num(tAmt), currency: ccy || undefined, reason: tReason.trim() || undefined,
    }, ctx.actor), { success: `Transfer proposed: ${tToBank.trim()} buys ${fmt.money(num(tAmt), ccy)}`, reload: xfers.reload });
    if (r) { setTToBank(""); setTToBankRef(""); setTAmt(""); setTReason(""); }
  }

  const settle = (t: any) => run((input) => syndication.settleTransfer(t.id, { comment: String(input?.note ?? "").trim() || undefined }, ctx.actor), {
    confirm: {
      title: `Settle the transfer to ${t.toBank}?`, confirmLabel: "Settle transfer",
      body: `${fmt.money(t.transferAmount, t.currency || ccy)} of unfunded commitment moves from ${t.fromName} to ${t.toBank}. Funded allocations stay with the seller.`,
      fields: [{ name: "note", label: "Note (optional)", kind: "textarea" }],
    },
    success: "Transfer settled", reload: () => { xfers.reload(); onChanged(); },
  });
  const rejectTransfer = (t: any) => run((input) => syndication.rejectTransfer(t.id, { reason: String(input?.reason ?? "").trim() }, ctx.actor), {
    confirm: {
      title: `Reject the transfer to ${t.toBank}?`, tone: "danger", confirmLabel: "Reject transfer",
      fields: [{ name: "reason", label: "Rejection reason", kind: "textarea", required: true }],
    },
    success: "Transfer rejected", reload: xfers.reload,
  });

  const invCols: Col<any>[] = [
    { key: "id", header: "#", align: "right", value: (i) => i.id },
    { key: "invitedBank", header: "Bank" },
    { key: "proposedCommitment", header: "Commitment", align: "right", nowrap: true, render: (i) => fmt.money(i.proposedCommitment, i.currency || ccy), value: (i) => i.proposedCommitment ?? 0 },
    { key: "proposedRole", header: "Role", render: (i) => <span className="mono">{i.proposedRole}</span> },
    { key: "status", header: "Status", render: (i) => <StatusChip status={i.status} />, value: (i) => i.status ?? "" },
    { key: "by", header: "By", render: (i) => <span className="ref">{i.decidedBy ?? i.invitedBy}</span>, value: (i) => i.decidedBy ?? i.invitedBy ?? "" },
    { key: "_act", header: "", sortable: false, filterable: false, csv: false, render: (i) => {
      if (i.status !== "SENT") return null;
      const notInviter = sodReason(ctx.actor, { maker: i.invitedBy, rule: "INVITEE ≠ INVITER", makerRole: "inviter" });
      const isInviter = sameActor(ctx.actor, i.invitedBy);
      return (
        <span className="row gap-6">
          <GateButton allowed={!notInviter} reason={notInviter} kind="subtle" size="sm" busy={busy} onClick={() => { void acceptInv(i); }}>Accept</GateButton>
          <GateButton allowed={!notInviter} reason={notInviter} kind="ghost" size="sm" busy={busy} onClick={() => { void declineInv(i); }}>Decline</GateButton>
          <GateButton allowed={isInviter} reason={`Only the inviter (${i.invitedBy}) may withdraw it`} kind="ghost" size="sm" busy={busy}
            onClick={() => { void withdrawInv(i); }}>Withdraw</GateButton>
        </span>
      );
    } },
  ];

  const xferCols: Col<any>[] = [
    { key: "id", header: "#", align: "right", value: (t) => t.id },
    { key: "fromName", header: "From" },
    { key: "toBank", header: "To" },
    { key: "transferAmount", header: "Amount", align: "right", nowrap: true, render: (t) => fmt.money(t.transferAmount, t.currency || ccy), value: (t) => t.transferAmount ?? 0 },
    { key: "status", header: "Status", render: (t) => <StatusChip status={t.status} />, value: (t) => t.status ?? "" },
    { key: "agent", header: "Agent", render: (t) => <span className="ref">{t.agentDecidedBy ?? t.proposedBy}</span>, value: (t) => t.agentDecidedBy ?? t.proposedBy ?? "" },
    { key: "_act", header: "", sortable: false, filterable: false, csv: false, render: (t) => {
      if (t.status !== "PROPOSED") return null;
      const why = sodReason(ctx.actor, { maker: t.proposedBy, rule: "AGENT ≠ TRANSFEROR", makerRole: "transferor" });
      return (
        <span className="row gap-6">
          <GateButton allowed={!why} reason={why} kind="subtle" size="sm" busy={busy} onClick={() => { void settle(t); }}>Settle</GateButton>
          <GateButton allowed={!why} reason={why} kind="ghost" size="sm" busy={busy} onClick={() => { void rejectTransfer(t); }}>Reject</GateButton>
        </span>
      );
    } },
  ];

  return (
    <>
      <Card title="Syndicate invitations" right={<HumanBadge label="SoD · INVITEE ≠ INVITER" />}
        sub="The lead bank invites a participant lender. Accepting materialises a syndicate member.">
        {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} />}
        <div className="form-grid">
          <Field label="Bank name" required error={iErr.name ?? null}>
            <input value={iName} onChange={(e) => setIName(e.target.value)} />
          </Field>
          <Field label="External ref">
            <input value={iRef} onChange={(e) => setIRef(e.target.value)} placeholder="optional" />
          </Field>
          <Field label={`Proposed commitment (${ccy || "deal currency"})`} required error={iErr.amt ?? null}>
            <input inputMode="decimal" value={iAmt} onChange={(e) => setIAmt(e.target.value)} />
          </Field>
          <Field label="Expires in (days)" hint="Blank = the server's default" error={iErr.days ?? null}>
            <input inputMode="numeric" value={iDays} onChange={(e) => setIDays(e.target.value)} />
          </Field>
          <Field label="Terms">
            <input value={iTerms} onChange={(e) => setITerms(e.target.value)} placeholder="optional" />
          </Field>
        </div>
        <div className="row mt-8">
          <Button busy={busy} onClick={sendInvitation}>Send invitation</Button>
        </div>
        <div className="mt-12">
          {invs.error ? <ErrorState what="invitations" error={invs.error} status={invs.errorStatus} onRetry={invs.reload} /> : (
            <DataTable id={`synd-invitations-${refId}`} columns={invCols} rows={invs.data ?? []} rowKey={(i) => String(i.id)}
              loading={invs.loading && !invs.data}
              empty={<EmptyState glyph="◫" title="No invitations yet" sub="Send one above." />} />
          )}
        </div>
      </Card>

      <Card title="Secondary market transfers" right={<HumanBadge label="SoD · AGENT ≠ TRANSFEROR" />}
        sub="Sell down UNFUNDED commitment to a new bank. Funded historical allocations stay with the original lender.">
        <div className="form-grid">
          <Field label="Selling lender" required error={tErr.from ?? null}>
            <Select value={tFrom} onChange={setTFrom} placeholder="Select a lender" autoSingle={false}
              options={lenders.map((p: any) => ({
                code: String(p.id), label: `${p.name} (${p.role}, ${fmt.money(p.committedAmount || 0, ccy)})`,
              }))} />
          </Field>
          <Field label="Buyer (bank)" required error={tErr.to ?? null}>
            <input value={tToBank} onChange={(e) => setTToBank(e.target.value)} />
          </Field>
          <Field label="Buyer external ref">
            <input value={tToBankRef} onChange={(e) => setTToBankRef(e.target.value)} placeholder="optional" />
          </Field>
          <Field label={`Transfer amount (${ccy || "deal currency"})`} required error={tErr.amt ?? null}>
            <input inputMode="decimal" value={tAmt} onChange={(e) => setTAmt(e.target.value)} />
          </Field>
          <Field label="Reason">
            <input value={tReason} onChange={(e) => setTReason(e.target.value)} placeholder="optional" />
          </Field>
        </div>
        <div className="row mt-8">
          <Button busy={busy} onClick={proposeTransfer}>Propose transfer</Button>
        </div>
        <div className="mt-12">
          {xfers.error ? <ErrorState what="transfers" error={xfers.error} status={xfers.errorStatus} onRetry={xfers.reload} /> : (
            <DataTable id={`synd-transfers-${refId}`} columns={xferCols} rows={xfers.data ?? []} rowKey={(t) => String(t.id)}
              loading={xfers.loading && !xfers.data}
              empty={<EmptyState glyph="◫" title="No transfers yet" sub="Propose one above." />} />
          )}
        </div>
      </Card>
    </>
  );
}
