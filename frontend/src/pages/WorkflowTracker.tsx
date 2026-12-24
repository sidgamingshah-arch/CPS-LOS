/**
 * Workflow Tracker — one deal's lifecycle from the WORKFLOW_DEFINITION pack it materialised from.
 *
 * Each stage states its governance posture truthfully: a `humanGate` stage is a NAMED HUMAN
 * DECIDES gate (HumanBadge); `aiAllowed` is a PERMISSION ("an AI agent may advance this stage"),
 * not an observation that one did, so it renders as a neutral "AI PERMITTED · <autonomy>" badge —
 * never as an AI output. Every transition this screen issues is a named human's act: advance,
 * block / unblock, record a stage outcome, send back to an earlier stage, withdraw the case (the
 * owning RM's act only — owner decision 2026-12-03); ops roles also run the book-wide SLA and
 * auto-movement sweeps. The engine stays authoritative (role gate WORKFLOW_ADVANCE, the owner-only
 * withdrawal, humanGate/autonomy guard, committee quorum); rating, capital and pricing figures are
 * never touched here.
 *
 * Focus kind: stage:<stageKey> (scrolls to and marks that stage).
 */
import { useEffect, useState } from "react";
import { counterparty, fmt, origination, workflow, type WorkflowStage, type WorkflowView } from "../api";
import { useApp } from "../app-context";
import { isOpsRole, sameActor } from "../authz";
import { CommitteeGateChip } from "../governed";
import { ReasonCodesUnreadable, chosenReasonCode, reasonCodeFields, useReasonCodes } from "../components/ReasonCodePicker";
import {
  ActorTypeChip, AsyncState, Badge, Button, Card, type Col, DataTable, DeterministicBadge, Fold, GateButton, HumanBadge,
  NavLink, Notice, PageHeader, Panel, RefusalNotice, RequireDeal, StatGrid, StatusChip, Tabs, useAction, useAsync,
  useFocus,
} from "../ui";

/** Stage status. COMPLETE is the engine's spelling of the shared COMPLETED tone. */
function StageStatus({ status }: { status?: string }) {
  const s = String(status || "").toUpperCase();
  // The workflow engine writes COMPLETE (not COMPLETED) for a finished stage: same ok tone.
  if (s === "COMPLETE") return <StatusChip status={s} tone="ok" />;
  return <StatusChip status={s} />;
}

/** The stage's governance posture: a human gate, an AI permission (neutral), or an engine step. */
function StagePosture({ s }: { s: WorkflowStage }) {
  return (
    <span className="row gap-6">
      {s.humanGate && <HumanBadge label="NAMED HUMAN DECIDES" />}
      {s.aiAllowed
        ? <Badge kind="info">{`AI PERMITTED${s.autonomy && s.autonomy !== "—" ? ` · ${s.autonomy}` : ""}`}</Badge>
        : !s.humanGate && <Badge kind="neutral">SYSTEM STEP</Badge>}
      <Badge kind="neutral">SLA {s.slaHours}h</Badge>
      {s.slaBreached && <StatusChip status="BREACHED" label="SLA BREACHED" />}
    </span>
  );
}

/** Who owns the case: the deal's counterparty's RM of record, or why it cannot be named. */
type CaseOwner = { held: "OK" | "NO_DEAL" | "NO_COUNTERPARTY"; rmId: string | null };

/** A read where 404 is an answer ("not held"), resolved as null; every other failure still surfaces. */
const orNull = <T,>(p: Promise<T>): Promise<T | null> =>
  p.catch((e: any) => { if (e?.status === 404) return null; throw e; });

/**
 * Withdraw the case — the owning RM's act (owner decision 2026-12-03, the deal withdrawal's rule). The owner is read
 * the way workflow-service reads it: origination's application → its counterpartyId → counterparty-service's
 * rmId. When that RM is unavailable or has left, an RM head reassigns the counterparty (Counterparties → Reassign)
 * and the new owner withdraws. The engine enforces the rule (403 naming the owner) whatever this button shows.
 */
function WithdrawCase({ reference, busy, onWithdraw }: { reference: string; busy: boolean; onWithdraw: () => void }) {
  const { actor } = useApp();
  const o = useAsync<CaseOwner>(async () => {
    const app = await orNull(origination.get(reference));
    if (!app) return { held: "NO_DEAL", rmId: null };
    const cp = app.counterpartyId == null ? null : await orNull(counterparty.get(Number(app.counterpartyId)));
    if (!cp) return { held: "NO_COUNTERPARTY", rmId: null };
    const rm = String(cp.rmId ?? "").trim();
    return { held: "OK", rmId: rm || null };
  }, [reference]);
  const owner = o.data?.rmId ?? null;
  const reason = o.loading ? "Reading the owning RM…"
    : o.error ? `The owning RM cannot be read (${o.error}), so the withdrawal would be refused`
    : o.data?.held === "NO_DEAL" ? "Origination holds no deal for this case, so it has no owning RM and the withdrawal would be refused"
    : o.data?.held === "NO_COUNTERPARTY" ? "The deal's counterparty cannot be found, so its owning RM cannot be read and the withdrawal would be refused"
    : !owner ? "No owning RM is recorded: an RM head assigns one first"
    : !sameActor(actor, owner) ? `Only the owning RM (${owner}) may withdraw this case`
    : null;
  return (
    <GateButton kind="danger" busy={busy} allowed={!reason} reason={reason}
      title={owner && !sameActor(actor, owner) ? `If ${owner} is unavailable or has left, an RM head reassigns the counterparty on Counterparties` : undefined}
      consequence={<>This ends the case's workflow under your name. It is terminal; the deal's own status does not change.</>}
      onClick={onWithdraw}>Withdraw case</GateButton>
  );
}

function Lifecycle({ reference, focusStage }: { reference: string; focusStage?: string }) {
  const { actor } = useApp();
  const view = useAsync<WorkflowView>(() => workflow.view(reference), [reference]);
  const gate = useAsync(() => workflow.gate(reference), [reference]);
  const { run, busy, refusal, refusalKind } = useAction();
  const returnCodes = useReasonCodes("RETURN_REASON");
  const reload = () => { view.reload(); gate.reload(); };

  // Deep link stage:<key> — scroll to it once the stages are on screen.
  useEffect(() => {
    if (!focusStage || !view.data) return;
    document.getElementById(`wf-stage-${focusStage}`)?.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [focusStage, view.data]);

  return (
    <AsyncState q={view} what={`the workflow for ${reference}`} notFoundIsEmpty
      empty={{
        glyph: "◴", title: `No workflow instance for ${reference}`,
        sub: "A workflow materialises from the WORKFLOW_DEFINITION pack when the deal is created; this deal has none.",
        action: <NavLink to="workspace" deal={reference} kind="chip">Deal Workspace</NavLink>,
      }}>
      {(v) => {
        const inst = v.instance;
        const stages = [...(v.stages || [])].sort((a, b) => a.ordinal - b.ordinal);
        const current = stages.find((s) => s.stageKey === inst.currentStageKey);
        const frontier = current?.ordinal ?? Math.max(-1, ...stages.filter((s) => s.status === "COMPLETE" || s.status === "IN_PROGRESS").map((s) => s.ordinal));
        const sendBackTargets = stages.filter((s) => s.ordinal < frontier);
        const active = String(inst.status).toUpperCase() === "ACTIVE";
        const g = gate.data;
        const roundOpen = !!g && g.armed && !g.satisfied;
        const approvalStage = stages.find((s) => s.stageKey === (g?.stageKey ?? "APPROVAL"));
        const missingFocus = focusStage && !stages.some((s) => s.stageKey === focusStage);

        const advance = (s: WorkflowStage) => run((i) => workflow.advance(reference, s.stageKey, "HUMAN", String(i?.note ?? "").trim(), actor), {
          confirm: {
            title: `Advance ${s.stageKey}`,
            body: <>You ({actor}) record that <b>{s.label}</b> is done and move {reference} to the next stage.
              {s.humanGate ? " This is a human-gated stage: the engine checks that you hold a role permitted to advance it." : ""}</>,
            confirmLabel: "Advance",
            fields: [{ name: "note", label: "Note (optional)", kind: "textarea" }],
          },
          success: `Stage ${s.stageKey} advanced`,
          reload,
        });
        const block = (s: WorkflowStage) => run((i) => workflow.block(reference, s.stageKey, String(i?.reason ?? "").trim(), actor), {
          confirm: {
            title: `Block ${s.stageKey}`, confirmLabel: "Block", tone: "danger",
            body: "The stage stays blocked until someone unblocks it; the reason is recorded on the stage and the audit trail.",
            fields: [{ name: "reason", label: "Why is this stage blocked?", kind: "textarea", required: true }],
          },
          success: `Stage ${s.stageKey} blocked`,
          reload,
        });
        const unblock = (s: WorkflowStage) => run(() => workflow.unblock(reference, s.stageKey, actor), {
          success: `Stage ${s.stageKey} unblocked`, reload,
        });
        // Stages whose outcome can be recorded out of order: not yet started, and not the committee
        // gate (its outcome is the quorum of recorded approvals, never a single actor's assertion).
        const recordable = stages.filter((s) => s.status === "PENDING" && s.stageKey !== (g?.stageKey ?? "APPROVAL"));
        const record = () => run((i) => {
          const key = String(i?.stageKey ?? "");
          return workflow.record(reference, key, "HUMAN", String(i?.note ?? "").trim(), actor);
        }, {
          confirm: {
            title: `Record a stage outcome on ${reference}`,
            body: <>Record that a stage already happened (out of order) — for example a domain act done on its own screen. This
              skips the ordering check only: the human-gate, role and committee-quorum checks still apply.</>,
            confirmLabel: "Record outcome",
            fields: [
              { name: "stageKey", label: "Stage", kind: "select", required: true,
                options: recordable.map((s) => ({ code: s.stageKey, label: `${s.stageKey} · ${s.label}` })) },
              { name: "note", label: "What happened, and where it is evidenced", kind: "textarea", required: true },
            ],
          },
          success: (r) => `Stage outcome recorded · ${reference} now at ${r?.currentStageKey ?? "—"}`,
          reload,
        });
        const sendBack = () => run((i) => {
          // A RETURN_REASON code only when one was chosen: with none the body is the one sent before (no key).
          const reasonCode = chosenReasonCode(i?.reasonCode);
          return workflow.sendBack(reference, { toStageKey: String(i?.toStageKey ?? ""), note: String(i?.note ?? "").trim(),
            ...(reasonCode ? { reasonCode } : {}) }, actor);
        }, {
          confirm: {
            title: `Send ${reference} back`,
            body: (
              <div className="stack">
                <span>The chosen stage re-opens and every later stage returns to PENDING, so each human gate after it must be satisfied again.</span>
                {roundOpen && approvalStage && (
                  <Notice kind="warn" title="An approval round is open">
                    The open approval round on {approvalStage.stageKey} will be superseded — its recorded approvals stay in the history but no longer count.
                  </Notice>
                )}
                <CommitteeGateChip reference={reference} />
                <ReasonCodesUnreadable type="RETURN_REASON" codes={returnCodes} />
              </div>
            ),
            confirmLabel: "Send back",
            tone: "danger",
            fields: [
              { name: "toStageKey", label: "Send back to", kind: "select", required: true,
                options: sendBackTargets.map((s) => ({ code: s.stageKey, label: `${s.stageKey} · ${s.label}` })) },
              { name: "note", label: "What must be redone", kind: "textarea", required: true },
              ...reasonCodeFields("RETURN_REASON", returnCodes),
            ],
          },
          success: (r) => `Sent back to ${r?.currentStageKey ?? "the chosen stage"}`,
          reload,
        });
        const withdraw = () => run((i) => workflow.withdraw(reference, { note: String(i?.note ?? "").trim() }, actor), {
          confirm: {
            title: `Withdraw the ${reference} workflow?`,
            body: "Withdrawing ends the case's lifecycle for good (terminal). The transition history is kept; no figure of record changes.",
            confirmLabel: "Withdraw case", tone: "danger",
            fields: [{ name: "note", label: "Reason", kind: "textarea", required: true }],
          },
          success: `Workflow for ${reference} withdrawn`,
          reload,
        });

        const transitionCols: Col<any>[] = [
          { key: "occurredAt", header: "When", nowrap: true, render: (t) => fmt.dateTime(t.occurredAt), value: (t) => t.occurredAt ?? "" },
          // A transition kind (MATERIALISED, ADVANCED, SENT_BACK, …) is an event, not a state: always info.
          { key: "kind", header: "Transition", render: (t) => <StatusChip status={t.kind} tone="info" /> },
          { key: "fromStageKey", header: "From → to", nowrap: true, render: (t) => <span className="ref">{t.fromStageKey ?? "—"} → {t.toStageKey ?? "—"}</span> },
          { key: "actor", header: "By", nowrap: true, render: (t) => <span className="row gap-6"><span className="ref">{t.actor ?? "—"}</span><ActorTypeChip type={t.actorType} /></span> },
          { key: "note", header: "Note", render: (t) => t.note || <span className="muted">—</span> },
        ];

        return (
          <>
            <Card title={`Lifecycle · ${inst.definitionCode ?? "workflow"} v${inst.definitionVersion ?? "—"}`}
              right={<span className="row gap-6"><StatusChip status={inst.status} />{inst.slaBreached && <StatusChip status="BREACHED" label="SLA BREACHED" />}</span>}>
              <p className="muted small mb-8">
                {inst.jurisdiction} · {inst.segment} · started {fmt.dateTime(inst.startedAt)}
                {current ? <> · currently at <b className="ref">{current.stageKey}</b> ({current.label}), entered {fmt.dateTime(current.enteredAt)}
                  {current.slaDueAt ? ` · SLA due ${fmt.dateTime(current.slaDueAt)}` : ""}</> : null}
              </p>
              {missingFocus && <Notice kind="warn" title={`Record ${focusStage} not found`}>This workflow has no stage {focusStage}.</Notice>}
              {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} />}
              {active && (
                <div className="row mb-8">
                  <GateButton kind="ghost" busy={busy} allowed={sendBackTargets.length > 0}
                    reason="No earlier stage to send back to — the case is at its first stage" onClick={sendBack}>
                    Send back to…
                  </GateButton>
                  <GateButton kind="ghost" busy={busy} allowed={recordable.length > 0}
                    reason="No pending stage outside the committee gate to record" onClick={record}>
                    Record stage outcome…
                  </GateButton>
                  <WithdrawCase reference={reference} busy={busy} onWithdraw={withdraw} />
                </div>
              )}
              <StatGrid>
                {stages.map((s) => {
                  const isCurrent = s.stageKey === inst.currentStageKey;
                  const focused = s.stageKey === focusStage;
                  return (
                    <div key={s.id} id={`wf-stage-${s.stageKey}`}>
                      <Panel
                        title={<span className="ref">{s.stageKey}</span>}
                        right={<span className="row gap-6">{focused && <Badge kind="info">LINKED</Badge>}<StageStatus status={s.status} /></span>}>
                        <div className="small">{s.label}{isCurrent ? " · current" : ""}</div>
                        <div className="mt-8"><StagePosture s={s} /></div>
                        {s.completedBy && (
                          <div className="row gap-6 small mt-8">
                            <span className="muted">Completed by</span><span className="ref">{s.completedBy}</span>
                            <ActorTypeChip type={s.completedByType} />
                            {s.completedAt && <span className="muted">{fmt.dateTime(s.completedAt)}</span>}
                          </div>
                        )}
                        {s.blockedReason && <div className="mt-8"><Notice kind="warn" title="Blocked">{s.blockedReason}</Notice></div>}
                        {active && (s.status === "IN_PROGRESS" || s.status === "BLOCKED") && (
                          <div className="row gap-6 mt-8">
                            {s.status === "IN_PROGRESS" && <>
                              <Button size="sm" busy={busy} onClick={() => advance(s)}>Advance</Button>
                              <Button size="sm" kind="ghost" busy={busy} onClick={() => block(s)}>Block</Button>
                            </>}
                            {s.status === "BLOCKED" && <Button size="sm" kind="ghost" busy={busy} onClick={() => unblock(s)}>Unblock</Button>}
                          </div>
                        )}
                      </Panel>
                    </div>
                  );
                })}
              </StatGrid>
            </Card>

            {/* The lifecycle's history: one line under the stages it explains. */}
            <Fold label="Show the transition history" count={(v.transitions ?? []).length}>
              <Card title="Transitions" right={<DeterministicBadge label="APPEND-ONLY" />}>
                <DataTable id="wf.transitions" columns={transitionCols} rows={v.transitions ?? []} rowKey={(t) => String(t.id)}
                  initialSort={{ key: "occurredAt", dir: "desc" }} initialPageSize={10}
                  empty={<Notice kind="info">No transition recorded yet.</Notice>} />
              </Card>
            </Fold>
          </>
        );
      }}
    </AsyncState>
  );
}

function SlaBreaches() {
  const { ref, nav } = useApp();
  const breaches = useAsync<any[]>(() => workflow.slaBreaches(), []);
  const [tab, setTab] = useState<"all" | "deal">("all");
  const all = breaches.data ?? [];
  const mine = ref ? all.filter((b) => b.applicationReference === ref) : [];
  const rows = tab === "deal" ? mine : all;
  const open = (b: any) => nav("workflowtracker", b.applicationReference, { focus: `stage:${b.stageKey}` });

  const cols: Col<any>[] = [
    {
      key: "applicationReference", header: "Deal", nowrap: true,
      render: (b) => <Button kind="subtle" size="sm" title={`Open ${b.applicationReference} at ${b.stageKey}`} onClick={() => open(b)}>
        <span className="ref">{b.applicationReference}</span>
      </Button>,
    },
    { key: "stageKey", header: "Stage", nowrap: true, render: (b) => <span className="row gap-6"><span className="ref">{b.stageKey}</span>{b.humanGate && <HumanBadge label="NAMED HUMAN DECIDES" />}</span> },
    { key: "label", header: "Label" },
    { key: "status", header: "Status", render: (b) => <StageStatus status={b.status} /> },
    { key: "slaDueAt", header: "SLA due", nowrap: true, render: (b) => fmt.dateTime(b.slaDueAt), value: (b) => b.slaDueAt ?? "" },
    {
      key: "links", header: "Resolve", sortable: false, filterable: false, csv: false,
      render: (b) => <span className="row gap-6 nowrap">
        <NavLink to="workspace" deal={b.applicationReference} opts={{ focus: "section:approval" }}>Workspace</NavLink>
        <NavLink to="casework">Casework</NavLink>
      </span>,
    },
  ];

  const card = (
    <Card title="SLA breaches" right={<span className="badge neutral nowrap">{all.length} open</span>}>
      <p className="muted small mb-8">Stages past their SLA due time across the book. The sweep runs every 5 minutes; a deal opens its stage here.</p>
      {ref && (
        <Tabs tabs={[{ key: "all", label: `All (${all.length})` }, { key: "deal", label: `${ref} (${mine.length})` }]}
          active={tab} onChange={(k) => setTab(k as "all" | "deal")} />
      )}
      <div className="mt-8">
        <AsyncState q={breaches} what="SLA breaches">
          {() => (
            <DataTable id="wf.breaches" columns={cols} rows={rows}
              rowKey={(b) => `${b.applicationReference}|${b.stageKey}`}
              rowClassName={(b) => (b.applicationReference === ref ? "is-selected" : undefined)}
              initialPageSize={10}
              empty={<Notice kind="ok" title="No SLA breaches">{tab === "deal" ? `${ref} is on time.` : "The book is on time."}</Notice>} />
          )}
        </AsyncState>
      </div>
    </Card>
  );
  // With no deal chosen the book's breaches ARE the screen (each opens a deal at its stage). With a deal open, its
  // lifecycle leads and the book-wide list is one line under it — open on its own when this deal has a breach of its
  // own or the read failed.
  if (!ref) return card;
  return (
    <Fold label="Show the SLA breaches across the book" count={breaches.data ? all.length : null}
      defaultOpen={!!breaches.error || mine.length > 0}>
      {card}
    </Fold>
  );
}

export default function WorkflowTracker() {
  const { actor, roles } = useApp();
  const focusStage = useFocus("stage");
  const ops = isOpsRole(roles);
  const { run, busy } = useAction();
  const [sweepTick, setSweepTick] = useState(0);

  const slaSweep = () => run(() => workflow.slaSweep(actor), {
    confirm: {
      title: "Run the SLA sweep?",
      body: "Flags every stage past its SLA due time across the whole book (it also runs every 5 minutes). It changes no stage status and no figure.",
      confirmLabel: "Run SLA sweep",
    },
    success: (r) => `SLA sweep flagged ${r?.flagged ?? 0} stage(s)`,
    onDone: () => setSweepTick((t) => t + 1),
  });
  const autoSweep = () => run(() => workflow.autoMovementSweep(actor), {
    confirm: {
      title: "Run the auto-movement sweep?",
      body: "Moves every case whose stage or work-item declared an auto-advance / auto-lapse key across the whole book. A no-op for stages that declared none.",
      confirmLabel: "Run auto-movement sweep",
    },
    success: (r) => `Auto-movement sweep moved ${r?.moved ?? 0} case(s)`,
    onDone: () => setSweepTick((t) => t + 1),
  });

  // Book-wide sweeps are ops actions (ADMIN or any *_OPS role); the server stays authoritative.
  const actions = ops ? <>
    <Button kind="ghost" busy={busy} onClick={slaSweep}>Run SLA sweep</Button>
    <Button kind="ghost" busy={busy} onClick={autoSweep}>Run auto-movement sweep</Button>
  </> : null;

  return (
    <div className="grid">
      <PageHeader lanes={["human", "det"]} laneLabels={{ det: "DETERMINISTIC · ENGINE" }} context="deal" actions={actions} />
      <RequireDeal sub="Choose a deal in the Deal picker above to see its lifecycle, or open one from the SLA breaches below.">
        {(ref) => <Lifecycle key={`${ref}|${sweepTick}`} reference={ref} focusStage={focusStage} />}
      </RequireDeal>
      <SlaBreaches key={sweepTick} />
    </div>
  );
}
