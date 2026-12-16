/**
 * Counterparty · Lifecycle tab — new-business eligibility, the segment reclassification
 * maker-checker, re-rate flags on the deals a reclassification touched, relending to a closed
 * obligor (RELEND_POLICY), RM ownership history and the lifecycle trail.
 *
 * Every transition is a named-human act the server gates (maker ≠ checker, closer ≠ reopener,
 * approver roles from the jurisdiction's policy). The UI pre-checks the identity it can see and
 * renders the server's refusal otherwise; it never decides eligibility or policy itself.
 */
import { useState } from "react";
import { counterpartyLifecycle, fmt, initiation } from "../api";
import { useApp } from "../app-context";
import { sameActor, sodReason } from "../authz";
import {
  ActorTypeChip, AsyncState, Button, Card, CodeSelect, type Col, DataTable, DeterministicBadge, Field, GateButton,
  HumanBadge, KeyValue, Notice, Panel, RefusalNotice, StatusChip, SubjectLink, humanize, useAction, useAsync,
} from "../ui";

const isPending = (s?: string) => /^(PENDING|PROPOSED)/i.test(String(s ?? ""));

export default function CounterpartyLifecycle({ id, c, onChange }: { id: number; c: any; onChange: () => void }) {
  const { actor } = useApp();
  const hist = useAsync<any>(() => counterpartyLifecycle.history(id), [id]);
  const flags = useAsync<any[]>(() => counterpartyLifecycle.rerateFlags(id), [id]);
  const owners = useAsync<any[]>(() => initiation.ownership(id), [id]);
  const { run, busy, refusal } = useAction();
  const [toSegment, setToSegment] = useState("");
  const [reason, setReason] = useState("");
  const [formError, setFormError] = useState<string | null>(null);

  const reloadAll = () => { hist.reload(); flags.reload(); owners.reload(); onChange(); };

  const propose = () => {
    if (!toSegment) { setFormError("Choose the target segment"); return; }
    if (!reason.trim()) { setFormError("A reason is required"); return; }
    setFormError(null);
    run(() => counterpartyLifecycle.proposeReclassify(id, { toSegment, reason: reason.trim() }, actor), {
      success: `Reclassification to ${humanize(toSegment)} submitted for approval`,
      reload: reloadAll,
      onDone: () => { setToSegment(""); setReason(""); },
    });
  };
  const approve = (r: any) => run((input) => counterpartyLifecycle.approveReclassify(id, r.id, (input?.note as string) || undefined, actor), {
    confirm: {
      title: `Approve the reclassification ${humanize(r.fromSegment)} → ${humanize(r.toSegment)}?`,
      body: `Moves ${c.reference} to ${humanize(r.toSegment)} and flags its live deals for re-rating. The grades of record do not move until each deal is re-rated.`,
      confirmLabel: "Approve",
      fields: [{ name: "note", label: "Note (optional)", kind: "textarea" }],
    },
    success: "Reclassification approved — the affected deals are flagged for re-rate",
    reload: reloadAll,
  });
  const reject = (r: any) => run((input) => counterpartyLifecycle.rejectReclassify(id, r.id, String(input?.reason ?? ""), actor), {
    confirm: {
      title: "Reject this reclassification?", tone: "danger", confirmLabel: "Reject",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
    },
    success: "Reclassification rejected",
    reload: reloadAll,
  });
  const clearFlag = (f: any) => run((input) => counterpartyLifecycle.clearRerateFlag(f.id, String(input?.reason ?? ""), actor), {
    confirm: {
      title: `Clear the re-rate flag on ${f.applicationRef}?`,
      body: "Clearing records that the deal needs no fresh rating for this change. The grade of record is not touched.",
      confirmLabel: "Clear flag",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
    },
    success: `Re-rate flag on ${f.applicationRef} cleared`,
    reload: reloadAll,
  });
  const relend = (closure: any) => run((input) => counterpartyLifecycle.relend(id, {
    reason: String(input?.reason ?? ""),
    note: (input?.note as string) || undefined,
    overrideClosureBlock: input?.override === true,
    overrideJustification: input?.override === true ? String(input?.justification ?? "") : undefined,
  }, actor), {
    confirm: {
      title: `Reopen ${c.reference} for new business?`,
      body: closure?.basis ? `RELEND_POLICY: ${closure.basis}` : "The RELEND_POLICY preconditions are checked by the server.",
      confirmLabel: "Reopen",
      fields: [
        { name: "reason", label: "Reason", kind: "textarea", required: true },
        { name: "note", label: "Note (optional)", kind: "text" },
        ...(closure?.reopenForbidden ? [
          { name: "override", label: "Override the closure-category block (CRO / committee authority only)", kind: "checkbox" as const },
          {
            name: "justification", label: "Override justification", kind: "textarea" as const,
            validate: (v: string | boolean, all: Record<string, string | boolean>) =>
              all.override === true && !String(v ?? "").trim() ? "A justification is required to override the block" : null,
          },
        ] : []),
      ],
    },
    success: `${c.reference} reopened for new business`,
    reload: reloadAll,
  });

  const flagCols: Col<any>[] = [
    {
      key: "applicationRef", header: "Deal", nowrap: true,
      render: (f) => <SubjectLink type="RerateFlag" id={f.id} label={f.applicationRef} deal={f.applicationRef} title="Re-rate in Risk Lab" />,
    },
    { key: "applicationStatus", header: "Deal status", render: (f) => <StatusChip status={f.applicationStatus} /> },
    { key: "flagType", header: "Flag", render: (f) => humanize(f.flagType) },
    { key: "segment", header: "Change", value: (f) => `${f.fromSegment} ${f.toSegment}`, render: (f) => `${humanize(f.fromSegment)} → ${humanize(f.toSegment)}` },
    { key: "raisedAt", header: "Raised", nowrap: true, value: (f) => f.raisedAt ?? "", render: (f) => fmt.dateTime(f.raisedAt) },
    { key: "status", header: "Status", render: (f) => <StatusChip status={f.status} /> },
    {
      key: "act", header: "Human gate", sortable: false, filterable: false, csv: false,
      render: (f) => f.status === "OPEN"
        ? <Button size="sm" kind="ghost" busy={busy} onClick={() => clearFlag(f)}>Clear…</Button>
        : <span className="small muted">{f.clearedBy ? `cleared by ${f.clearedBy}` : "—"}</span>,
    },
  ];
  const reclassCols: Col<any>[] = [
    { key: "change", header: "Change", value: (r) => `${r.fromSegment} ${r.toSegment}`, render: (r) => `${humanize(r.fromSegment)} → ${humanize(r.toSegment)}` },
    { key: "proposedBy", header: "Proposed by", render: (r) => <span>{r.proposedBy}<div className="small muted">{fmt.dateTime(r.proposedAt)}</div></span> },
    { key: "status", header: "Status", render: (r) => <StatusChip status={r.status} /> },
    { key: "decidedBy", header: "Decided by", render: (r) => r.decidedBy ? <span>{r.decidedBy}<div className="small muted">{fmt.dateTime(r.decidedAt)}</div></span> : "—" },
    { key: "flagsRaised", header: "Re-rate flags", align: "right", render: (r) => r.flagsRaised ?? 0 },
  ];
  const ownerCols: Col<any>[] = [
    { key: "mode", header: "Mode", render: (o) => humanize(o.mode) },
    { key: "fromRm", header: "From", render: (o) => o.fromRm || "—" },
    { key: "toRm", header: "To", render: (o) => o.toRm },
    { key: "requestedBy", header: "Requested by", render: (o) => <span>{o.requestedBy}<div className="small muted">{fmt.dateTime(o.requestedAt)}</div></span> },
    { key: "status", header: "Status", render: (o) => <StatusChip status={o.status} /> },
    { key: "decidedAt", header: "Decided", nowrap: true, value: (o) => o.decidedAt ?? "", render: (o) => o.decidedAt ? fmt.dateTime(o.decidedAt) : "—" },
  ];
  const eventCols: Col<any>[] = [
    { key: "occurredAt", header: "When", nowrap: true, value: (e) => e.occurredAt ?? "", render: (e) => fmt.dateTime(e.occurredAt) },
    { key: "eventType", header: "Event", render: (e) => humanize(e.eventType) },
    {
      key: "change", header: "Change", value: (e) => `${e.fromValue ?? ""} ${e.toValue ?? ""}`,
      render: (e) => e.fromValue || e.toValue ? `${e.fromValue ?? "—"} → ${e.toValue ?? "—"}` : "—",
    },
    { key: "reason", header: "Reason", render: (e) => e.reason || "—" },
    { key: "actor", header: "By", render: (e) => <span className="row gap-6">{e.actor || "—"} <ActorTypeChip type={e.actorType} /></span> },
  ];

  return (
    <AsyncState q={hist} what="the lifecycle history">
      {(h: any) => {
        const nb = h.newBusiness;
        const closure = nb?.closure;
        const recl: any[] = h.reclassifications ?? [];
        const pending = recl.filter((r) => isPending(r.status));
        const closed = String(h.lifecycleStatus ?? c.lifecycleStatus ?? "").toUpperCase() === "CLOSED";
        const closerReason = closure?.closedBy && sameActor(actor, closure.closedBy)
          ? `You (${actor}) closed this relationship — a different person must reopen it (SoD · CLOSER ≠ REOPENER)`
          : null;
        return (
          <>
            <Card title="New-business eligibility" right={<DeterministicBadge label="POLICY CHECK · DETERMINISTIC" />}>
              {nb ? (
                <>
                  <KeyValue items={[
                    ["Eligible for new business", <StatusChip status={nb.eligible ? "ELIGIBLE" : "NOT_ELIGIBLE"} />],
                    ["Record type · lifecycle", `${humanize(nb.recordType)} · ${humanize(nb.lifecycleStatus)}`],
                    ["KYC", <StatusChip status={nb.kycStatus} />],
                    ["Segment", humanize(nb.segment) || "—"],
                    ["Relend required", nb.relendRequired ? "Yes — reopen through Relend below" : "No"],
                  ]} />
                  {(nb.blockers ?? []).length > 0 && (
                    <div className="mt-12">
                      <Notice kind="warn" title="Blocked">
                        <ul className="mb-0">{nb.blockers.map((b: string, i: number) => <li key={i}>{b}</li>)}</ul>
                      </Notice>
                    </div>
                  )}
                  {(nb.advisories ?? []).length > 0 && (
                    <div className="mt-8">
                      <Notice kind="info" title="Advisories">
                        <ul className="mb-0">{nb.advisories.map((b: string, i: number) => <li key={i}>{b}</li>)}</ul>
                      </Notice>
                    </div>
                  )}
                </>
              ) : <Notice kind="warn">The server did not return a new-business eligibility verdict.</Notice>}
            </Card>

            <Card title="Segment reclassification" sub="Maker-checker: a different named human approves; the live deals are then flagged for re-rate."
              right={<HumanBadge label="MAKER-CHECKER" />}>
              {pending.map((r) => {
                const sod = sodReason(actor, { maker: r.proposedBy, rule: "PROPOSER ≠ APPROVER", makerRole: "proposer" });
                return (
                  <Panel key={r.id} title={`${humanize(r.fromSegment)} → ${humanize(r.toSegment)} · awaiting approval`}
                    right={<StatusChip status={r.status} />}>
                    <KeyValue items={[
                      ["Reason", r.reason || "—"],
                      ["Proposed by", `${r.proposedBy} · ${fmt.dateTime(r.proposedAt)}`],
                      ["Deal-book visibility", r.dealBookVisibility || "—"],
                      ["Affected deals", (r.affectedDeals ?? []).length === 0 ? "None live" : (
                        <span className="row gap-6">
                          {(r.affectedDeals ?? []).map((d: any) => (
                            <SubjectLink key={d.applicationRef} type="Application" id={d.applicationRef} />
                          ))}
                        </span>
                      )],
                    ]} />
                    {(r.warnings ?? []).length > 0 && (
                      <div className="mt-8"><Notice kind="warn"><ul className="mb-0">{r.warnings.map((w: string, i: number) => <li key={i}>{w}</li>)}</ul></Notice></div>
                    )}
                    <div className="btnrow mt-12">
                      <GateButton allowed={!sod} reason={sod} busy={busy} onClick={() => approve(r)}>Approve</GateButton>
                      <GateButton kind="ghost" allowed={!sod} reason={sod ? "The proposer cannot decide their own proposal" : null}
                        busy={busy} onClick={() => reject(r)}>Reject…</GateButton>
                    </div>
                  </Panel>
                );
              })}
              {pending.length === 0 && (
                <Panel title="Propose a reclassification">
                  <div className="form-grid">
                    <Field label="Target segment" required error={formError && !toSegment ? formError : null}>
                      <CodeSelect domain="SEGMENT" value={toSegment} onChange={setToSegment} placeholder="— choose —"
                        applyMasterDefault={false} autoSingle={false} ariaLabel="Target segment"
                        filter={(code) => code !== (h.segment ?? c.segment)} />
                    </Field>
                    <Field label="Reason" required error={formError && toSegment && !reason.trim() ? formError : null}>
                      <textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value)} />
                    </Field>
                  </div>
                  <div className="btnrow">
                    <Button busy={busy} onClick={propose}>Submit for approval</Button>
                    <span className="small muted">Currently {humanize(h.segment ?? c.segment) || "—"}.</span>
                  </div>
                </Panel>
              )}
              {refusal && <div className="mt-8"><RefusalNotice message={refusal} rule="PROPOSER ≠ APPROVER" /></div>}
              {recl.length > 0 && (
                <div className="mt-12">
                  <DataTable minimal id="cp-reclassifications" columns={reclassCols} rows={recl} rowKey={(r) => String(r.id)} />
                </div>
              )}
            </Card>

            <Card title="Re-rate flags" sub="Deals a reclassification touched. Each opens Risk Lab on that deal's rating.">
              <AsyncState q={flags} what="re-rate flags" isEmpty={(d) => d.length === 0}
                empty={{ title: "No re-rate flags", sub: "An approved reclassification flags the counterparty's live deals here." }}>
                {(rows) => <DataTable minimal id="cp-rerate-flags" columns={flagCols} rows={rows} rowKey={(f) => String(f.id)} />}
              </AsyncState>
            </Card>

            {closed && (
              <Card title="Relend (reopen)" sub="A closed obligor reopens for new business only under the jurisdiction's RELEND_POLICY."
                right={<HumanBadge label="SoD · CLOSER ≠ REOPENER" />}>
                <KeyValue items={[
                  ["Closed by", closure?.closedBy ? `${closure.closedBy}${closure.closedAt ? ` · ${fmt.dateTime(closure.closedAt)}` : ""}` : "Not recorded"],
                  ["Close reason", closure?.closeReason || "—"],
                  ["Closure category", closure?.categorised ? humanize(closure.category) : "Uncategorised"],
                  ["RELEND_POLICY verdict", closure?.reopenForbidden
                    ? <StatusChip status="BLOCKED" label="REOPEN BLOCKED BY CATEGORY" />
                    : <StatusChip status={nb?.relendable ? "ELIGIBLE" : "NOT_ELIGIBLE"} label={nb?.relendable ? "RELENDABLE" : "NOT RELENDABLE"} />],
                  ["Basis", closure?.basis || "—"],
                ]} />
                <div className="btnrow mt-12">
                  <GateButton allowed={!closerReason} reason={closerReason} busy={busy} onClick={() => relend(closure)}>Relend (reopen)…</GateButton>
                </div>
              </Card>
            )}

            <Card title="RM ownership history" right={<HumanBadge label="RECEIVING RM ACCEPTS" />}>
              <AsyncState q={owners} what="ownership history" isEmpty={(d) => d.length === 0}
                empty={{ title: "No ownership transfers", sub: `Owned by ${c.rmId || "—"} since onboarding.` }}>
                {(rows) => <DataTable minimal id="cp-ownership" columns={ownerCols} rows={rows} rowKey={(o) => String(o.id)} />}
              </AsyncState>
            </Card>

            <Card title="Lifecycle trail">
              {(h.events ?? []).length === 0
                ? <Notice kind="info">No lifecycle events recorded yet.</Notice>
                : <DataTable id="cp-lifecycle-events" columns={eventCols} rows={h.events} rowKey={(e) => String(e.id ?? `${e.eventType}-${e.occurredAt}`)} initialPageSize={10} />}
            </Card>
          </>
        );
      }}
    </AsyncState>
  );
}
