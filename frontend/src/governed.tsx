/**
 * governed.tsx — read-only governed chips shared across page units (foundation-owned).
 *
 * Each chip fetches ONCE for its subject, renders a StatusChip + its lane badge + a NavLink to the
 * screen that owns (and resolves) the state, and degrades to a DegradedNotice when the source
 * cannot be read — never a silent blank and never a guessed state. None of them writes, except
 * ReRateBanner's explicit human "Clear" (useAction + a required reason).
 */
import { collateralRegistry, collections, counterpartyLifecycle, fmt, ratingReview, workflow } from "./api";
import { useApp } from "./app-context";
import { sameActor, sodReason } from "./authz";
import {
  DegradedNotice, DeterministicBadge, GateButton, HumanBadge, NavLink, Notice, StatusChip,
  useAction, useAsync,
} from "./ui";

/**
 * Rating validity for a deal: "VALID UNTIL <date> · N DAYS", or the rung (DUE / OVERDUE /
 * ESCALATED / EXPIRED); "NOT CONFIGURED · SKIPPED" when no RATING_VALIDITY_POLICY applies.
 * Deterministic (derived on the fly, persists nothing); links to Risk Lab's rating tab.
 */
export function RatingValidityChip({ reference }: { reference: string }) {
  const q = useAsync(() => ratingReview.validity({ reference }), [reference]);
  if (q.loading && !q.data) return <span className="badge neutral nowrap">VALIDITY …</span>;
  if (q.error || !q.data) return <DegradedNotice source="Rating validity" error={q.error}>validity is not shown</DegradedNotice>;
  const v = q.data;
  let chip;
  if (!v.configured) chip = <StatusChip status="NOT_CONFIGURED" label="NOT CONFIGURED · SKIPPED" title={v.note ?? undefined} />;
  else if (!v.confirmed) chip = <StatusChip status="PENDING" label="NO CONFIRMED RATING" />;
  else if (v.expired) chip = <StatusChip status="EXPIRED" label={`EXPIRED${v.dueDate ? ` · ${fmt.date(v.dueDate)}` : ""}`} />;
  else if (v.rung) chip = <StatusChip status={v.rung} />;
  else chip = (
    <StatusChip status="ACTIVE" tone="ok"
      label={`VALID UNTIL ${v.dueDate ? fmt.date(v.dueDate).toUpperCase() : "—"}${v.daysToExpiry != null ? ` · ${v.daysToExpiry} DAYS` : ""}`} />
  );
  return (
    <span className="governed-chip" data-chip="rating-validity">
      <DeterministicBadge label="RATING VALIDITY" />
      {chip}
      <NavLink to="risklab" deal={reference} opts={{ focus: "tab:rating" }}>Risk Lab →</NavLink>
    </span>
  );
}

/**
 * Charge posture for a deal's collateral — COVERAGE, not presence. A coverage below 1 always shows
 * the caveats; there is never a "clean" chip for an empty findings list. Links to Collateral Journey.
 */
export function ChargePostureChip({ reference }: { reference: string }) {
  const q = useAsync(() => collateralRegistry.chargePosture(reference), [reference]);
  if (q.loading && !q.data) return <span className="badge neutral nowrap">CHARGE POSTURE …</span>;
  if (q.error || !q.data) return <DegradedNotice source="Collateral registry" error={q.error}>charge posture is not shown</DegradedNotice>;
  const p = q.data;
  const coverage = Number.isFinite(p.searchCoverage) ? Math.round(p.searchCoverage * 100) : null;
  return (
    <span className="governed-chip" data-chip="charge-posture">
      <DeterministicBadge label="CHARGE POSTURE" />
      <StatusChip status={p.searchStatus} />
      <span className="small muted nowrap">{p.searchedHoldings}/{p.registrableHoldings} searched{coverage != null ? ` (${coverage}%)` : ""}</span>
      {p.pendingReviewFindings > 0 && <StatusChip status="PENDING" label={`${p.pendingReviewFindings} PRIOR-CHARGE FINDING${p.pendingReviewFindings === 1 ? "" : "S"} TO REVIEW`} />}
      <NavLink to="collateraljourney" deal={reference}>Collateral Journey →</NavLink>
      {p.searchCoverage < 1 && p.caveats?.length > 0 && (
        <Notice kind="warn" title="Coverage is incomplete">{p.caveats.join(" ")}</Notice>
      )}
    </span>
  );
}

/**
 * Committee / approval gate state from the workflow engine. A workflow-engine failure is
 * "committee state unknown", never "no votes yet". Links to Workflow Tracker.
 */
export function CommitteeGateChip({ reference, stageKey = "APPROVAL" }: { reference: string; stageKey?: string }) {
  const q = useAsync(() => workflow.gate(reference, stageKey), [reference, stageKey]);
  if (q.loading && !q.data) return <span className="badge neutral nowrap">COMMITTEE …</span>;
  if (q.error || !q.data) {
    return <DegradedNotice source="Workflow engine" error={q.error}>committee state unknown</DegradedNotice>;
  }
  const g = q.data;
  const state = !g.armed ? "NOT_CONVENED" : g.satisfied ? "SATISFIED" : g.blockedReason ? "BLOCKED" : "OPEN";
  return (
    <span className="governed-chip" data-chip="committee-gate">
      <HumanBadge label="NAMED HUMAN DECIDES" />
      <StatusChip status={state} tone={state === "NOT_CONVENED" ? "neutral" : undefined} />
      {g.armed && <span className="small muted nowrap">{g.approvals}/{g.quorum} approvals{g.dissents ? ` · ${g.dissents} dissent` : ""}</span>}
      {g.slaBreached && <StatusChip status="BREACHED" label="SLA BREACHED" />}
      {g.excludedActor && <span className="badge neutral nowrap" title="The router cannot vote (SoD)">EXCLUDED: {g.excludedActor}</span>}
      <NavLink to="workflowtracker" deal={reference} opts={{ focus: `stage:${stageKey}` }}>Workflow Tracker →</NavLink>
    </span>
  );
}

/**
 * Open re-rate flags for a deal (or a counterparty), each clearable by a named human with a
 * reason. A segment reclassification raises these: the deal's scoring basis is stale until a
 * human re-rates or clears it. Links to Risk Lab's rating tab.
 *
 * SoD pre-check (contract §7.4): the server refuses the clear from the human whose approval of the
 * reclassification put the flag there — the approver of the reclassification the flag CURRENTLY
 * points at, falling back to the flag's `raisedBy` (CounterpartyLifecycleService.currentAsserterOf).
 * The flag view carries `reclassificationId` + `raisedBy`, so the banner reads the counterparty's
 * reclassifications for the approver and blocks that human with a visible reason; when that read
 * fails it falls back to `raisedBy`, exactly as the server does. The server stays authoritative.
 */
export function ReRateBanner({ reference, counterpartyId }: { reference?: string; counterpartyId?: number }) {
  const { actor } = useApp();
  const q = useAsync(
    () => counterpartyId != null
      ? counterpartyLifecycle.rerateFlags(counterpartyId)
      : reference ? counterpartyLifecycle.allRerateFlags({ applicationRef: reference, status: "OPEN" }) : Promise.resolve([]),
    [reference, counterpartyId],
  );
  const open = (q.data ?? []).filter((f: any) => String(f.status ?? "").toUpperCase() === "OPEN"
    && (!reference || f.applicationRef === reference));
  const cpIds = Array.from(new Set(open.map((f: any) => f.counterpartyId).filter((id: any) => id != null))) as number[];
  const cpKey = cpIds.sort((a, b) => a - b).join(",");
  // The approver of each flag's reclassification (the human the server segregates the clear from).
  const approvers = useAsync(async () => {
    if (!cpKey) return {} as Record<number, string>;
    const lists = await Promise.all(cpIds.map((id) => counterpartyLifecycle.reclassifications(id)));
    const out: Record<number, string> = {};
    for (const r of lists.flat()) if (r?.id != null && r.decidedBy) out[Number(r.id)] = String(r.decidedBy);
    return out;
  }, [cpKey]);
  const { run, busy } = useAction();
  if (q.loading && !q.data) return null;
  if (q.error) return <DegradedNotice source="Re-rate flags" error={q.error}>re-rate flags are not shown</DegradedNotice>;
  if (open.length === 0) return null;
  const RULE = "CLEARER ≠ RECLASSIFICATION APPROVER";
  return (
    <Notice kind="warn" lane="human" laneLabel={`SoD · ${RULE}`} title={`${open.length} open re-rate flag${open.length === 1 ? "" : "s"}`}>
      {approvers.error && (
        <DegradedNotice source="Reclassification approvers" error={approvers.error}>
          the clear pre-check uses the flag&apos;s raiser; the server still checks the approver
        </DegradedNotice>
      )}
      {open.map((f: any) => {
        const asserter = (f.reclassificationId != null ? approvers.data?.[Number(f.reclassificationId)] : undefined) ?? f.raisedBy ?? null;
        const reason = !actor ? "Sign in to clear a flag"
          : sodReason(actor, { maker: asserter, rule: RULE, makerRole: "approver of the reclassification behind this flag" });
        return (
          <div key={f.id} className="rerate-row">
            <StatusChip status={f.status} label="OPEN · RE-RATE REQUIRED" />{" "}
            <span className="ref">{f.applicationRef}</span>{" "}
            <span>{f.reason}</span>{" "}
            <span className="muted small">raised by {f.raisedBy ?? "SYSTEM"}{f.raisedAt ? ` · ${fmt.dateTime(f.raisedAt)}` : ""}</span>{" "}
            <NavLink to="risklab" deal={f.applicationRef} opts={{ focus: "tab:rating" }}>Re-rate in Risk Lab →</NavLink>{" "}
            <GateButton size="sm" kind="ghost" allowed={!!actor && !sameActor(actor, asserter)} reason={reason} busy={busy}
              onClick={() => run((input) => counterpartyLifecycle.clearRerateFlag(f.id, String(input?.note ?? ""), actor), {
                confirm: {
                  title: `Clear re-rate flag on ${f.applicationRef}`,
                  body: "Clearing records that this deal's rating basis was re-rated, re-spread or reviewed after the reclassification. The approver of that reclassification may not clear it.",
                  confirmLabel: "Clear flag",
                  fields: [{ name: "note", label: "What was re-run (reason)", kind: "textarea", required: true }],
                },
                success: "Re-rate flag cleared", reload: q.reload,
              })}>Clear</GateButton>
          </div>
        );
      })}
    </Notice>
  );
}

/**
 * Collections / NPA state for a deal: case status, NPA stage, DPD and a pending write-off decision
 * if any. Links to the Deal Workspace collections section (the resolver).
 */
export function CollectionsChip({ reference }: { reference: string }) {
  const q = useAsync(() => collections.list(reference), [reference]);
  if (q.loading && !q.data) return null;
  if (q.error) return <DegradedNotice source="Collections" error={q.error}>collections state is not shown</DegradedNotice>;
  const cases = (q.data ?? []).filter((c: any) => c.applicationReference === reference || !c.applicationReference);
  if (cases.length === 0) return null;
  const c = cases.find((x: any) => !["CLOSED", "CURED", "WRITTEN_OFF"].includes(String(x.status ?? "").toUpperCase())) ?? cases[0];
  const awaitingWriteOff = !!c.writeOffProposedBy && !c.writeOffDecidedBy && String(c.status ?? "").toUpperCase() === "OPEN";
  return (
    <span className="governed-chip" data-chip="collections">
      <DeterministicBadge label="COLLECTIONS" />
      <StatusChip status={c.status} />
      {c.npaStage && <StatusChip status={c.npaStage} />}
      <span className="small muted nowrap">DPD {c.daysPastDue ?? "—"}{c.overdueAmount != null && c.currency ? ` · overdue ${fmt.money(Number(c.overdueAmount), c.currency)}` : ""}</span>
      {awaitingWriteOff && <StatusChip status="PENDING" label="WRITE-OFF AWAITING DECISION" />}
      <NavLink to="workspace" deal={reference} opts={{ focus: "section:collections" }}>Collections case →</NavLink>
    </span>
  );
}
