/**
 * CollectionsCard — the collections / NPA case workflow for a deal (Deal Workspace → "Book,
 * provision & monitor"). Not a routed screen.
 *
 * Every transition is a named human act through useAction (+ useConfirm for its typed inputs; no
 * amount is ever prefilled). A write-off is DoA-routed: the server resolves the required authority
 * from the DOA_MATRIX pack and refuses the proposer as approver — the approve / reject buttons are
 * pre-checked here for the proposer, and the authority is shown as a hint from the signed-in roles
 * (the server stays authoritative). The event timeline is the case's own audit trail.
 */
import { useEffect, useState, type ReactNode } from "react";
import { audit, collections, fmt } from "../api";
import { useApp } from "../app-context";
import { authorityLabel, meetsAuthority, sameActor } from "../authz";
import { isSanctionedDeal } from "../screens";
import {
  ActorTypeChip, Button, Card, DataTable, DeterministicBadge, GateButton, HumanBadge, KeyValue, NavLink,
  Notice, Panel, RefusalNotice, StatusChip, useAction, useAsync, type Col,
} from "../ui";

const CLOSED = new Set(["CLOSED", "CURED", "WRITTEN_OFF"]);
const isOpen = (c: any) => !CLOSED.has(String(c?.status ?? "").toUpperCase());

export default function CollectionsCard({ reference, deal, facilities, focusCaseId, focusSeq }: {
  reference: string; deal: any; facilities: any[];
  /** section:collections:<case id> — the linked case is the one shown (focus wins over auto-select). */
  focusCaseId?: string; focusSeq?: number;
}) {
  const { actor } = useApp();
  const act = useAction();
  const q = useAsync<any[]>(() => collections.list(reference), [reference]);
  const cases = (q.data ?? []).filter((c) => !c.applicationReference || c.applicationReference === reference)
    .sort((a, b) => b.id - a.id);
  const active = cases.find(isOpen);
  const [pickedId, setPickedId] = useState<number | null>(null);
  useEffect(() => {
    const n = Number(focusCaseId);
    if (focusCaseId && Number.isFinite(n)) setPickedId(n);
  }, [focusCaseId, focusSeq]);
  const focusMissing = !!focusCaseId && !q.loading && !!q.data && !cases.some((c) => String(c.id) === focusCaseId);
  const shown = cases.find((c) => c.id === pickedId) ?? active ?? cases[0];
  const sanctioned = isSanctionedDeal(deal);
  const facOptions = facilities.map((f: any) => ({ code: String(f.reference), label: `#${f.ordinal} ${f.facilityType} · ${f.reference}` }));

  const openCase = () => act.run((v) => collections.open(reference, {
    facilityRef: String(v?.facilityRef ?? ""), daysPastDue: Number(v?.daysPastDue), overdueAmount: Number(v?.overdueAmount),
  }, actor), {
    confirm: {
      title: `Open a collections case on ${reference}`,
      body: "Opens a case on one facility of this deal. The NPA stage follows the days past due; the server refuses a second active case.",
      confirmLabel: "Open case",
      fields: [
        { name: "facilityRef", label: "Facility", kind: "select", required: true, options: facOptions },
        { name: "daysPastDue", label: "Days past due", kind: "number", required: true, min: 0 },
        { name: "overdueAmount", label: `Overdue amount (${deal?.currency ?? "deal currency"})`, kind: "number", required: true, min: 0 },
      ],
    },
    success: "Collections case opened", reload: q.reload,
  });

  return (
    <Card title="Collections" right={
      <span className="row gap-6">
        {sanctioned && !active && facilities.length > 0 && (
          <Button size="sm" kind="ghost" busy={act.busy} onClick={openCase}>Open collections case</Button>
        )}
      </span>}>
      {focusMissing && <Notice kind="warn">Collections case #{focusCaseId} not found on this deal.</Notice>}
      {q.loading && !q.data ? <div className="small muted" aria-busy="true">Reading collections cases…</div>
        : q.error ? <Notice kind="err" title="Couldn't load collections cases">{q.error} <Button size="sm" kind="ghost" onClick={q.reload}>Retry</Button></Notice>
        : cases.length === 0 ? (
          <div className="small muted">
            No collections case on this deal.{" "}
            {sanctioned ? "Open one on a facility when it falls overdue." : "Cases open on sanctioned deals."}
          </div>
        ) : (
          <>
            {cases.length > 1 && (
              <div className="row">
                <span className="small muted">Cases</span>
                {cases.map((c) => (
                  <Button key={c.id} size="sm" kind={shown?.id === c.id ? "" : "subtle"} onClick={() => setPickedId(c.id)}>
                    #{c.id} · {String(c.status).replace(/_/g, " ")}
                  </Button>
                ))}
              </div>
            )}
            {shown && <CaseView c={shown} reload={q.reload} />}
          </>
        )}
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Card>
  );
}

function CaseView({ c, reload }: { c: any; reload: () => void }) {
  const { actor, roles } = useApp();
  const act = useAction();
  const [proposal, setProposal] = useState<any | null>(null);
  const [amendmentId, setAmendmentId] = useState<number | null>(null);
  const timeline = useAsync<any[]>(() => audit.subject("decision", "CollectionsCase", String(c.id)), [c.id, c.updatedAt]);
  const ccy = c.currency ?? "";
  const status = String(c.status ?? "").toUpperCase();
  const open = status === "OPEN";
  const awaitingWriteOff = !!c.writeOffProposedBy && !c.writeOffDecidedBy && open;
  const proposer = sameActor(actor, c.writeOffProposedBy);
  const authority = c.writeOffAuthority ?? proposal?.requiredAuthority;
  const rankOk = authority ? meetsAuthority(roles, authority) : undefined;
  const amendment = amendmentId ?? c.restructureAmendmentId ?? null;

  const decide = (approve: boolean) => act.run((v) => (approve
    ? collections.approveWriteOff(c.id, String(v?.comment ?? "").trim() || undefined, actor)
    : collections.rejectWriteOff(c.id, String(v?.comment ?? "").trim(), actor)), {
    confirm: {
      title: approve ? `Approve the write-off on case #${c.id}` : `Reject the write-off on case #${c.id}`,
      tone: approve ? "default" : "danger",
      body: approve
        ? `Writes off ${fmt.money(Number(c.writeOffAmount), ccy)} and releases it from the limit ledger. Requires ${authorityLabel(authority)} authority.`
        : "The case stays open; the proposal is closed.",
      confirmLabel: approve ? "Approve write-off" : "Reject write-off",
      fields: [{ name: "comment", label: approve ? "Comment" : "Reason", kind: "textarea", required: !approve }],
    },
    success: approve ? "Write-off approved" : "Write-off rejected", reload,
    conflict: (m) => /limit release/i.test(m)
      ? `The limit ledger could not release the written-off amount, so the write-off was not applied: ${m}`
      : `Already decided / changed since you loaded it — reload. (${m})`,
  });

  const timelineCols: Col<any>[] = [
    { key: "occurredAt", header: "When", render: (e) => fmt.dateTime(e.occurredAt), nowrap: true },
    { key: "eventType", header: "Event", render: (e) => <span className="ref">{e.eventType}</span> },
    { key: "actor", header: "Actor", render: (e) => <span className="row gap-6"><ActorTypeChip type={e.actorType} /><span className="ref">{e.actor}</span></span> },
    { key: "summary", header: "Summary" },
  ];

  return (
    <div className="stack mt-8">
      <div className="row">
        <span className="ref">Case #{c.id}</span>
        <StatusChip status={c.status} />
        {c.npaStage && <StatusChip status={c.npaStage} />}
        <span className="small muted">on facility <span className="ref">{c.facilityRef}</span></span>
      </div>
      <KeyValue keyPrefix={`case-${c.id}`} items={[
        ["Days past due", String(c.daysPastDue ?? "—")],
        ["Overdue", fmt.money(Number(c.overdueAmount ?? 0), ccy)],
        ["Outstanding at open", fmt.money(Number(c.outstandingAtOpen ?? 0), ccy)],
        ["Assigned to", c.assignedTo ? <span className="ref">{c.assignedTo}</span> : "Unassigned"],
        ["Trigger", c.triggerReason ?? "—"],
        ["Opened", <span>{c.openedAt ? fmt.dateTime(c.openedAt) : "—"} by <span className="ref">{c.openedBy ?? "—"}</span></span>],
        ...(c.legalRef ? [["Legal reference", <span className="ref">{c.legalRef}</span>] as [string, ReactNode]] : []),
      ]} />

      {open && (
        <div className="row">
          <Button size="sm" kind="ghost" busy={act.busy} onClick={() => act.run((v) => collections.updateDpd(c.id, {
            daysPastDue: Number(v?.daysPastDue), overdueAmount: Number(v?.overdueAmount), note: String(v?.note ?? "").trim() || undefined,
          }, actor), {
            confirm: {
              title: "Update days past due", confirmLabel: "Update",
              fields: [
                { name: "daysPastDue", label: "Days past due", kind: "number", required: true, min: 0 },
                { name: "overdueAmount", label: `Overdue amount (${ccy || "case currency"})`, kind: "number", required: true, min: 0 },
                { name: "note", label: "Note", kind: "textarea" },
              ],
            },
            success: "Days past due updated", reload,
          })}>Update DPD</Button>
          <Button size="sm" kind="ghost" busy={act.busy} onClick={() => act.run((v) => collections.assign(c.id, String(v?.assignee ?? "").trim(), actor), {
            confirm: {
              title: "Assign the case", confirmLabel: "Assign",
              fields: [{ name: "assignee", label: "Assignee (login)", required: true, hint: "The named collections officer who will work the case" }],
            },
            success: "Case assigned", reload,
          })}>Assign</Button>
          <Button size="sm" kind="ghost" busy={act.busy} onClick={() => act.run((v) => collections.cure(c.id, String(v?.note ?? "").trim() || undefined, actor), {
            confirm: {
              title: `Cure case #${c.id}`, body: "Records that the account is regular again and closes the case as CURED.", confirmLabel: "Cure",
              fields: [{ name: "note", label: "Note", kind: "textarea" }],
            },
            success: "Case cured", reload,
          })}>Cure</Button>
          <Button size="sm" kind="ghost" busy={act.busy} onClick={() => act.run((v) => collections.legal(c.id, {
            legalRef: String(v?.legalRef ?? "").trim(), note: String(v?.note ?? "").trim() || undefined,
          }, actor), {
            confirm: {
              title: "Initiate legal proceedings", confirmLabel: "Initiate legal", tone: "danger",
              fields: [
                { name: "legalRef", label: "Legal reference (case / filing number)", required: true },
                { name: "note", label: "Note", kind: "textarea" },
              ],
            },
            success: "Legal proceedings recorded", reload,
          })}>Initiate legal</Button>
          <Button size="sm" kind="ghost" busy={act.busy} onClick={() => act.run((v) => collections.proposeRestructure(c.id, {
            newAmount: String(v?.newAmount ?? "").trim() ? Number(v?.newAmount) : undefined,
            newTenorMonths: String(v?.newTenorMonths ?? "").trim() ? Number(v?.newTenorMonths) : undefined,
            reason: String(v?.reason ?? "").trim(),
          }, actor), {
            confirm: {
              title: "Propose a restructure",
              body: "Creates a DoA-routed facility amendment. The facility of record changes only when that amendment is approved on Deal Structuring.",
              confirmLabel: "Propose",
              fields: [
                { name: "newAmount", label: `New facility amount (${ccy || "case currency"})`, kind: "number", min: 0 },
                { name: "newTenorMonths", label: "New tenor (months)", kind: "number", min: 1 },
                { name: "reason", label: "Reason", kind: "textarea", required: true },
              ],
            },
            success: "Restructure proposed — the amendment awaits approval on Deal Structuring",
            onDone: (r: any) => { if (r?.id != null) setAmendmentId(Number(r.id)); },
            reload,
          })}>Propose restructure</Button>
          {!c.writeOffProposedBy && (
            <Button size="sm" kind="danger" busy={act.busy} onClick={() => act.run((v) => collections.proposeWriteOff(c.id, {
              amount: Number(v?.amount), reason: String(v?.reason ?? "").trim(),
            }, actor), {
              confirm: {
                title: "Propose a write-off", tone: "danger", confirmLabel: "Propose write-off",
                body: "The server resolves the required authority from the DOA_MATRIX pack. A different named human with that authority decides.",
                fields: [
                  { name: "amount", label: `Write-off amount (${ccy || "case currency"})`, kind: "number", required: true, min: 0 },
                  { name: "reason", label: "Reason", kind: "textarea", required: true },
                ],
              },
              success: (r: any) => `Write-off proposed — requires ${authorityLabel(r?.requiredAuthority)}`,
              onDone: (r: any) => setProposal(r), reload,
            })}>Propose write-off</Button>
          )}
        </div>
      )}

      {amendment != null && (
        <Notice kind="info" title={`Restructure amendment #${amendment}`}>
          The amendment is decided on Deal Structuring.{" "}
          <NavLink to="structuring" deal={c.applicationReference} opts={{ focus: `amendment:${amendment}` }}>Open amendment #{amendment} →</NavLink>
          {open && (
            <>{" "}<Button size="sm" kind="subtle" busy={act.busy} onClick={() => act.run(() => collections.restructureApplied(c.id, actor), {
              confirm: { title: "Mark the case restructured", body: "Use once the amendment has been approved and applied.", confirmLabel: "Mark restructured" },
              success: "Case marked restructured", reload,
            })}>Mark restructured</Button></>
          )}
        </Notice>
      )}

      {c.writeOffProposedBy && (
        <Panel title="Write-off" right={<span className="row gap-6"><HumanBadge label="DoA-ROUTED" /><HumanBadge label="SoD · APPROVER ≠ PROPOSER" /></span>}>
          <KeyValue keyPrefix={`wo-${c.id}`} items={[
            ["Amount", fmt.money(Number(c.writeOffAmount ?? proposal?.amount ?? 0), ccy)],
            ["Proposed by", <span className="ref">{c.writeOffProposedBy}</span>],
            ["Required authority", <span className="row gap-6"><span>{authorityLabel(authority) || "—"}</span><DeterministicBadge label="DoA MATRIX · DETERMINISTIC" /></span>],
            ["Rule applied", proposal?.ruleApplied ?? <span className="muted">shown at proposal time only</span>],
            ["Decided by", c.writeOffDecidedBy ? <span className="ref">{c.writeOffDecidedBy}</span> : "Awaiting decision"],
          ]} />
          {awaitingWriteOff && (
            <>
              {rankOk === false && (
                <div className="small muted">Your signed-in roles do not appear to meet {authorityLabel(authority)} — the server decides.</div>
              )}
              <div className="row mt-8">
                <GateButton allowed={!proposer} busy={act.busy} onClick={() => decide(true)}
                  reason={proposer ? "You proposed this write-off — a different person must approve it (SoD)" : null}>Approve write-off</GateButton>
                <GateButton allowed={!proposer} kind="ghost" busy={act.busy} onClick={() => decide(false)}
                  reason={proposer ? "You proposed this write-off — a different person must decide it (SoD)" : null}>Reject write-off</GateButton>
              </div>
            </>
          )}
        </Panel>
      )}

      {act.refusal && <RefusalNotice message={act.refusal} />}

      <Panel title="Event timeline">
        <DataTable id={`collections-timeline-${c.id}`} minimal columns={timelineCols} rows={timeline.data ?? []}
          rowKey={(e) => String(e.id)} loading={timeline.loading} error={timeline.error}
          initialSort={{ key: "occurredAt", dir: "desc" }} empty={<span className="muted">No events recorded.</span>} />
      </Panel>
    </div>
  );
}

