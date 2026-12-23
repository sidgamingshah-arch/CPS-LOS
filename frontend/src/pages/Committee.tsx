import { useMemo, useState, type ReactNode } from "react";
import { decision, workflow, printing, fmt, type WorkflowApproval, type WorkflowGateView } from "../api";
import { useApp } from "../app-context";
import { authorityLabel, sameActor } from "../authz";
import {
  AsyncState, Badge, Button, Card, DataTable, DeterministicBadge, DocumentFrame, EmptyState, ErrorState, Fold, GovFlow,
  HumanBadge, KeyValue, LoadingState, NavLink, Notice, PageHeader, Panel, Progress, RefusalNotice, RequireDeal,
  StatusChip, useAction, useAsync, type AsyncResult, type Col,
} from "../ui";
import PrecedentsCard from "./PrecedentsCard";
import { DecisionOutcome, outcomeLabel } from "./DecisionOutcome";
import { decideConsequence } from "./gate-consequence";
import { ExposureNormsTable } from "./ExposureNorms";

/**
 * Committee Room — quorum voting on a committee-routed decision (D9 / committee mode) and the
 * sanction letter that follows an approval. Voting is a named-human process with segregation of
 * duties (the deal's router cannot vote, no member votes twice) enforced server-side by the
 * WORKFLOW ENGINE's approval gate, which is where the committee's state lives: the gate is a
 * lifecycle stage, so block / send-back / withdraw / SLA act on a convened committee exactly as
 * they act on any other stage. Every count on this screen is read back from that gate — the
 * browser never tallies a quorum. A vote is cast as the signed-in identity (ctx.actor); the
 * server resolves the qualifying role. The sanction letter is rendered deterministically from the
 * DOC_TEMPLATE_MASTER (DocGenService calls no model on the generate path) and then
 * human-confirmed in Document Generation. AI never appears in the voter column.
 */
const ROUTER_RULE = "ROUTER ≠ VOTER";
const APPROVING = new Set(["APPROVE", "CONDITIONAL_APPROVE"]);

/* ================================================================ the routing (sanction) record */

/** Shown wherever a routing-evidence field is absent — the decision was routed before it was recorded. */
export const NOT_RECORDED = "not recorded (routed before this field existed)";
const COMMITTEE_CLASS = new Set(["CREDIT_COMMITTEE", "BOARD_COMMITTEE"]);

/**
 * How this decision is taken, from the decision's own `decisionMode` (decision V99.1). A decision
 * routed before that field existed has none: when its authority is a committee tier yet it was NOT
 * routed in committee mode, it was taken by one signatory under a committee label — that is named
 * LEGACY_SINGLE_SIGNATORY, never presented as a committee. Otherwise the mode is not recorded (null).
 */
export function decisionModeOf(d: any): "COMMITTEE" | "SINGLE_SIGNATORY" | "LEGACY_SINGLE_SIGNATORY" | string | null {
  if (!d) return null;
  if (d.decisionMode) return String(d.decisionMode).toUpperCase();
  if (COMMITTEE_CLASS.has(String(d.requiredAuthority ?? "").toUpperCase()) && d.committeeMode === false && d.decisionMode == null) {
    return "LEGACY_SINGLE_SIGNATORY";
  }
  return null;
}

/** A neutral chip for the decision mode (a mode is a fact about the route, not a governance lane). */
export function DecisionModeChip({ d }: { d: any }) {
  const m = decisionModeOf(d);
  if (!m) return null;
  if (m === "LEGACY_SINGLE_SIGNATORY") {
    return <span title="Routed before the decision mode was recorded: a committee-tier authority decided by one signatory, not a convened committee">
      <StatusChip status="LEGACY_SINGLE_SIGNATORY" label="LEGACY · SINGLE SIGNATORY" tone="warn" />
    </span>;
  }
  // A recorded mode is neutral information about how the decision is taken.
  return <StatusChip status={m} label={m.replace(/_/g, " ")} tone="neutral" />;
}

/**
 * The committee row: a convened committee shows its label; any other mode shows the PACK's tier
 * label and says one signatory decides (the pack may label an individual tier a "committee" —
 * whether those tiers are committees is an open owner decision, REVIEW-ASSESSMENT (h)3).
 */
export function committeeRow(d: any): [string, ReactNode] {
  const m = decisionModeOf(d);
  const committee = m === "COMMITTEE" || (m == null && !!d?.committeeMode);
  if (committee) return ["Committee", d.committeeLabel ?? "Committee tier"];
  return ["Pack tier label", d.committeeLabel ? `${d.committeeLabel} · decided by one signatory` : "Single approver · decided by one signatory"];
}

/** The routing evidence of record: mode, DoA pack, matched rule, routed exposure and its per-facility basis. */
export function RoutingRecord({ d }: { d: any }) {
  const mode = decisionModeOf(d);
  const basis = d?.routingBasis && typeof d.routingBasis === "object" ? d.routingBasis : null;
  const lines: any[] = Array.isArray(basis?.facilities) ? basis.facilities : [];
  const ccy: string | undefined = d?.currency ?? basis?.currency ?? undefined;
  return (
    <div className="stack">
      <KeyValue keyPrefix="routing" items={[
        ["Decision mode", mode ? <DecisionModeChip d={d} /> : <span className="muted">{NOT_RECORDED}</span>],
        ["DoA pack", d?.doaPackCode
          ? <span className="ref">{d.doaPackCode} v{d.doaPackVersion ?? "?"}</span>
          : <span className="muted">{NOT_RECORDED}</span>],
        ["Rule applied", d?.ruleApplied ? <span className="mono">{d.ruleApplied}</span> : <span className="muted">{NOT_RECORDED}</span>],
        ["Routed exposure", d?.routedExposure != null
          ? <span className="mono">{fmt.money(d.routedExposure, d.currency)}</span>
          : <span className="muted">{NOT_RECORDED}</span>],
        ["Exposure basis", basis?.basis ? <span className="ref">{basis.basis}</span> : <span className="muted">{NOT_RECORDED}</span>],
      ]} />
      {basis && (
        <>
          {basis.note && <span className="small muted">{basis.note}</span>}
          {lines.length === 0
            ? <span className="small muted">The deal envelope carried no proposed facility.</span>
            : (
              <DataTable minimal id="routing-basis" rows={lines} rowKey={(f: any) => String(f.reference ?? `ordinal-${f.ordinal}`)}
                columns={[
                  { key: "facility", header: "Facility", render: (f: any) => (
                    <span>Facility {f.ordinal ?? "—"}{f.facilityType ? ` — ${f.facilityType}` : ""}{f.primary ? " · primary" : ""}
                      {f.reference && <span className="small muted"> <span className="ref">{f.reference}</span></span>}</span>) },
                  { key: "amount", header: "Amount", align: "right", render: (f: any) => <span className="mono">{fmt.num(f.amount, 2)}</span> },
                  { key: "currency", header: "Ccy", render: (f: any) => f.currency ?? "—" },
                  { key: "fxRate", header: "FX rate (cited)", align: "right",
                    render: (f: any) => (f.fxRate == null ? <span className="muted">—</span> : <span className="mono">{fmt.num(f.fxRate, 6)}</span>) },
                  { key: "convertedAmount", header: `Converted${ccy ? ` (${ccy})` : ""}`, align: "right",
                    render: (f: any) => (f.convertedAmount == null
                      ? <span className="muted">{f.counted === false ? "not counted" : "—"}</span>
                      : <span className="mono">{fmt.money(f.convertedAmount, ccy as string)}</span>) },
                ]} />
            )}
          {basis.fxSource && <span className="small muted">FX rates cited from {basis.fxSource}.</span>}
          {/* The exposure norms the route evaluated (B4) and the escalation a breach caused — quoted from the
              decision's own routingBasis.exposureNorms. */}
          <ExposureNormsTable section={basis.exposureNorms} id="routing-exposure-norms" />
        </>
      )}
    </div>
  );
}

export default function Committee() {
  return (
    <div className="grid">
      <PageHeader context="deal" lanes={["human", "det"]}
        actions={
          <>
            <NavLink to="cockpit" kind="chip">Decision Cockpit →</NavLink>
            <NavLink to="coi" kind="chip">Conflict of Interest →</NavLink>
            <NavLink to="commentary" kind="chip">Proposal Commentary →</NavLink>
            <NavLink to="committeemeetings" kind="chip">Committee Meetings →</NavLink>
          </>
        } />
      <RequireDeal title="Pick a routed deal" sub="Choose a deal whose decision was routed to a committee tier in the Deal picker above.">
        {(ref, deal) => <CommitteeBody reference={ref} deal={deal} />}
      </RequireDeal>
    </div>
  );
}

function CommitteeBody({ reference, deal }: { reference: string; deal: any }) {
  const decA = useAsync<any>(() => decision.latest(reference), [reference]);
  return (
    <AsyncState q={decA} what="the committee decision" notFoundIsEmpty
      empty={{
        title: "Not routed for approval yet", glyph: "⚖",
        sub: "The committee convenes once the deal is routed for approval.",
        action: <NavLink to="workspace" kind="chip" opts={{ focus: "section:approval" }}>Route it in the Deal Workspace →</NavLink>,
      }}>
      {(d) => <Room reference={reference} deal={deal} d={d} reloadDecision={decA.reload} />}
    </AsyncState>
  );
}

function Room({ reference, deal, d, reloadDecision }: { reference: string; deal: any; d: any; reloadDecision: () => void }) {
  const { actor } = useApp();
  const stageKey: string = d.approvalGateStageKey || "APPROVAL";
  const gateA = useAsync<WorkflowGateView>(() => workflow.gate(reference, stageKey), [reference, stageKey]);
  const votesA = useAsync<any[]>(() => decision.votes(reference), [reference]);
  const reloadAll = () => { reloadDecision(); gateA.reload(); votesA.reload(); };
  const gate = gateA.data;
  const excluded = gate?.excludedActor || d.routedBy || null;
  const decided = d.status === "DECIDED";

  // Vote pre-checks (contract §7.4) — the server stays authoritative.
  let voteBlock: string | null = null;
  if (gateA.error) voteBlock = "Committee state unknown — the workflow engine could not be read";
  else if (sameActor(actor, excluded)) voteBlock = `You (${actor}) routed this deal — a different person must vote (SoD · ${ROUTER_RULE})`;
  else if ((gate?.recordedApprovals ?? []).some((a) => !a.superseded && sameActor(a.approver, actor))) {
    voteBlock = `You (${actor}) have already voted in this round — a member votes once (SoD · NO DOUBLE VOTE)`;
  }

  return (
    <>
      <Card title="Decision state" right={<StatusChip status={d.status} />}>
        <KeyValue items={[
          ["Required authority", authorityLabel(d.requiredAuthority)],
          committeeRow(d),
          ...(d.committeeComposition ? [["Composition", d.committeeComposition] as [string, string]] : []),
          ["Quorum required", String(d.quorumRequired ?? 1)],
          ["Routed by", <span className="ref">{d.routedBy || "—"}</span>],
          ["Outcome", d.outcome ? <StatusChip status={d.outcome} label={outcomeLabel(d.outcome).toUpperCase()} /> : "—"],
          ["Decided by", d.decidedBy ? <span className="ref">{d.decidedBy}</span> : "—"],
          ["Gate stage (workflow engine)", <span className="ref">{stageKey}</span>],
        ]} />
        <Fold label="Show the routing record and the DoA ladder">
          <Panel title="Routing record" right={<DeterministicBadge label="DoA ROUTING · OF RECORD" />}>
            <RoutingRecord d={d} />
          </Panel>
          <DoaLadder jurisdiction={deal.jurisdiction} required={d.requiredAuthority} />
        </Fold>
      </Card>

      {/* The member's act leads while the round is open; the gate's live state follows it. */}
      {d.committeeMode && !decided && (
        <Card title="Cast a committee vote" right={<HumanBadge label={`SoD · ${ROUTER_RULE}`} />}>
          <div className="stack">
            <span className="muted">Your vote is recorded as <b className="ref">{actor}</b>, the signed-in identity; the server resolves your qualifying role.</span>
            <DecisionOutcome verb="vote" allowed={!voteBlock} reason={voteBlock} rule={ROUTER_RULE}
              reload={reloadAll}
              // The pre-vote conflict-of-interest prompt, from the decision's own flag (the server stays the gate).
              coiGate={{ required: !!d.requireCoiAttestation, reference }}
              // A vote records the committee's decision only when approving votes reach the quorum —
              // said from the engine's own approvals / quorum read (DecisionService.castCommitteeVote).
              consequenceFor={(o) => decideConsequence(o, d, gate)}
              success={(o) => `Vote recorded: ${outcomeLabel(o)}`}
              summary={
                <KeyValue items={[
                  ["Deal", <span className="ref">{reference}</span>],
                  ["Counterparty", deal.counterpartyName ?? "—"],
                  ["Required authority", authorityLabel(d.requiredAuthority)],
                  ["Quorum", gate ? `${gate.approvals} of ${gate.quorum} approving` : "—"],
                  ["Voter", <span className="ref">{actor}</span>],
                ]} />
              }
              onDecide={(o) => decision.decide(reference,
                { outcome: o.outcome, role: d.requiredAuthority, rationale: o.rationale, conditions: o.conditions }, actor)} />
          </div>
        </Card>
      )}

      <GateCard gateA={gateA} stageKey={stageKey} reference={reference} />

      <Card title="Votes cast" right={<HumanBadge label="NAMED HUMAN DECIDES" />}>
        <AsyncState q={votesA} what="committee votes" notFoundIsEmpty isEmpty={(v) => v.length === 0}
          empty={{ title: "No votes cast yet", sub: d.committeeMode ? "Members vote above; the quorum is tallied by the workflow engine." : "This decision is not committee-routed — a single approver decides it on the Decision Cockpit." }}>
          {(votes) => (
            <DataTable id="committee-votes" rows={votes} rowKey={(v: any) => String(v.id)}
              initialSort={{ key: "castAt", dir: "desc" }}
              columns={[
                { key: "castAt", header: "When", nowrap: true, value: (v: any) => v.castAt ?? "", render: (v: any) => fmt.dateTime(v.castAt) },
                { key: "voter", header: "Voter", render: (v: any) => <span className="ref">{v.voter}</span> },
                { key: "voterRole", header: "Role", render: (v: any) => authorityLabel(v.voterRole) || "—" },
                { key: "voteOutcome", header: "Vote", render: (v: any) => <StatusChip status={v.voteOutcome} label={outcomeLabel(v.voteOutcome).toUpperCase()} /> },
                { key: "dissent", header: "Dissent", value: (v: any) => (v.dissent ? 1 : 0), // A dissent flag on a vote, not a workflow status: warn by design.
                  render: (v: any) => (v.dissent ? <StatusChip status="DISSENT" label="DISSENT" tone="warn" /> : "—") },
                { key: "rationale", header: "Rationale", render: (v: any) => v.rationale || "—" },
                { key: "conditions", header: "Conditions", value: (v: any) => (v.conditions ?? []).join("; "), render: (v: any) => <VoteConditions a={v} /> },
              ]} />
          )}
        </AsyncState>
      </Card>

      <RoundHistory reference={reference} stageKey={stageKey} currentStamp={gate?.entryStamp ?? null} />

      {decided && APPROVING.has(d.outcome) && <SanctionLetter reference={reference} />}

      <PrecedentsCard reference={reference} readOnly />
    </>
  );
}

/**
 * When a member's vote was cast. The workflow engine sends `castAt`; `recordedAt` is the name the
 * client type carried before, kept only as a fallback so an older engine still shows a time.
 */
const castAt = (a: WorkflowApproval): string | undefined => (a as any).castAt ?? a.recordedAt ?? undefined;

/** A vote's conditions — the engine sends a List<String>; one condition per line, never run together. */
function VoteConditions({ a }: { a: WorkflowApproval }) {
  const c: unknown = (a as any).conditions;
  const list = Array.isArray(c) ? c.map((x) => String(x ?? "").trim()).filter(Boolean)
    : typeof c === "string" && c.trim() ? [c.trim()] : [];
  if (list.length === 0) return <span className="muted">—</span>;
  if (list.length === 1) return <span>{list[0]}</span>;
  return <ul className="mb-0 small">{list.map((x, i) => <li key={i}>{x}</li>)}</ul>;
}

/** The committee's live state, read from the workflow engine — never a client-side count. */
function GateCard({ gateA, stageKey, reference }: { gateA: AsyncResult<WorkflowGateView>; stageKey: string; reference: string }) {
  const gate = gateA.data;
  const cols: Col<WorkflowApproval>[] = [
    { key: "castAt", header: "When", nowrap: true, value: (a) => castAt(a) ?? "", render: (a) => fmt.dateTime(castAt(a)) },
    { key: "approver", header: "Member", render: (a) => <span className="ref">{a.approver}</span> },
    { key: "approverRole", header: "Role", render: (a) => authorityLabel(a.approverRole) || "—" },
    { key: "outcome", header: "Vote", render: (a) => <StatusChip status={a.outcome} label={outcomeLabel(a.outcome).toUpperCase()} /> },
    { key: "conditions", header: "Conditions", sortable: false,
      value: (a) => { const c: unknown = (a as any).conditions; return Array.isArray(c) ? c.join("; ") : String(c ?? ""); },
      render: (a) => <VoteConditions a={a} /> },
  ];
  return (
    <Card title="Committee gate" right={<DeterministicBadge label="WORKFLOW ENGINE · GATE STATE" />}>
      {gateA.loading && !gate ? <LoadingState label="Loading the committee gate" />
        : gateA.error ? (
          <div className="stack">
            <Notice kind="err" title="Workflow engine unreachable — committee state unknown">
              The quorum, dissents and votes of this round cannot be read, so none are shown. {gateA.error}
            </Notice>
            <div><Button kind="ghost" size="sm" onClick={gateA.reload}>Retry</Button></div>
          </div>
        ) : gate ? (
          <div className="stack">
            <div className="row">
              <StatusChip status={gate.stageStatus} />
              <StatusChip status={gate.satisfied ? "SATISFIED" : "PENDING"} label={gate.satisfied ? "QUORUM SATISFIED" : "QUORUM NOT MET"} />
              {/* ARMED is the gate's own state (a round convened), not a workflow status in the vocabulary. */}
              <StatusChip status={gate.armed ? "ARMED" : "NOT_ARMED"} label={gate.armed ? "ARMED" : "NOT ARMED"} tone={gate.armed ? "info" : "neutral"} />
              {gate.slaBreached
                ? <StatusChip status="BREACHED" label={`SLA BREACHED${gate.slaDueAt ? ` · ${fmt.date(gate.slaDueAt).toUpperCase()}` : ""}`} />
                : gate.slaDueAt ? <StatusChip status="DUE" label={`SLA DUE ${fmt.dateTime(gate.slaDueAt).toUpperCase()}`} /> : null}
              {gate.excludedActor && <Badge kind="info">Excluded: {gate.excludedActor}</Badge>}
            </div>
            {gate.quorum > 0
              ? <Progress value={gate.approvals} max={gate.quorum} tone={gate.satisfied ? "ok" : "warn"}
                  label={`${gate.approvals} of ${gate.quorum} approving · ${gate.dissents} dissent${gate.dissents === 1 ? "" : "s"}`} />
              : <span className="muted small">No committee round is convened on {stageKey}.</span>}
            {gate.blockedReason && (
              <Notice kind="warn" title="The committee gate is blocked">
                {gate.blockedReason}{" "}
                <NavLink to="workflowtracker" deal={reference} opts={{ focus: `stage:${stageKey}` }}>Workflow Tracker →</NavLink>
              </Notice>
            )}
            {(gate.recordedApprovals ?? []).length > 0
              ? (
                <Fold label="Show the votes the gate recorded in this round" count={gate.recordedApprovals.length}>
                  <DataTable minimal id="committee-round" rows={gate.recordedApprovals} rowKey={(a) => String(a.id)} columns={cols} />
                </Fold>
              )
              : gate.quorum > 0 ? <span className="muted small">No member has voted in this round yet.</span> : null}
          </div>
        ) : null}
    </Card>
  );
}

/** Superseded rounds on the gate (grouped by entry stamp) and the decision rows of record. */
function RoundHistory({ reference, stageKey, currentStamp }: { reference: string; stageKey: string; currentStamp: number | null }) {
  const histA = useAsync<WorkflowApproval[]>(() => workflow.gateHistory(reference, stageKey), [reference, stageKey]);
  const decHistA = useAsync<any[]>(() => decision.history(reference), [reference]);
  const rounds = useMemo(() => {
    const by = new Map<number, WorkflowApproval[]>();
    for (const a of histA.data ?? []) {
      if (currentStamp != null && a.entryStamp === currentStamp) continue;
      by.set(a.entryStamp, [...(by.get(a.entryStamp) ?? []), a]);
    }
    return [...by.entries()].sort((x, y) => y[0] - x[0]);
  }, [histA.data, currentStamp]);
  return (
    <Card title="Previous rounds">
      <div className="stack">
        {histA.loading && !histA.data ? <LoadingState label="Loading round history" rows={2} />
          : histA.error ? <ErrorState what="the round history" error={histA.error} status={histA.errorStatus} onRetry={histA.reload} />
          : rounds.length === 0 ? <span className="muted small">No earlier committee round on {stageKey}.</span>
          : (
            <Fold label="Show the previous rounds" count={rounds.length}>
            {rounds.map(([stamp, rows]) => (
            <Panel key={stamp} title={<>Round entered <span className="ref">#{stamp}</span></>} right={<StatusChip status="SUPERSEDED" />}>
              <DataTable minimal id={`committee-round-${stamp}`} rows={rows} rowKey={(a) => String(a.id)}
                columns={[
                  { key: "castAt", header: "When", nowrap: true, value: (a) => castAt(a) ?? "", render: (a) => fmt.dateTime(castAt(a)) },
                  { key: "approver", header: "Member", render: (a) => <span className="ref">{a.approver}</span> },
                  { key: "outcome", header: "Vote", render: (a) => <StatusChip status={a.outcome} label={outcomeLabel(a.outcome).toUpperCase()} /> },
                  { key: "rationale", header: "Rationale", render: (a) => a.rationale || "—" },
                  { key: "conditions", header: "Conditions", sortable: false,
                    value: (a) => { const c: unknown = (a as any).conditions; return Array.isArray(c) ? c.join("; ") : String(c ?? ""); },
                    render: (a) => <VoteConditions a={a} /> },
                ]} />
            </Panel>
            ))}
            </Fold>
          )}
        {/* A failed read opens the fold, so its error is never hidden behind it. */}
        <Fold label="Show the decision records" count={decHistA.data ? decHistA.data.length : null}
          defaultOpen={!!decHistA.error && decHistA.errorStatus !== 404}>
        <Panel>
          <AsyncState q={decHistA} what="the decision history" notFoundIsEmpty isEmpty={(r) => r.length === 0}
            empty={{ title: "No decision record yet" }}>
            {(rows) => (
              <DataTable minimal={rows.length <= 12} id="committee-decision-history" rows={rows} rowKey={(r: any) => String(r.id)}
                columns={[
                  { key: "createdAt", header: "Routed", nowrap: true, render: (r: any) => fmt.dateTime(r.createdAt) },
                  { key: "status", header: "Status", render: (r: any) => <StatusChip status={r.status} /> },
                  { key: "requiredAuthority", header: "Authority", render: (r: any) => authorityLabel(r.requiredAuthority) },
                  { key: "outcome", header: "Outcome", render: (r: any) => (r.outcome ? <StatusChip status={r.outcome} label={outcomeLabel(r.outcome).toUpperCase()} /> : "—") },
                  { key: "decidedBy", header: "Decided by", render: (r: any) => r.decidedBy || "—" },
                ]} />
            )}
          </AsyncState>
        </Panel>
        </Fold>
      </div>
    </Card>
  );
}

/** The DoA ladder of the deal's jurisdiction, from the DOA_MATRIX pack (read-only). */
function DoaLadder({ jurisdiction, required }: { jurisdiction?: string; required?: string }) {
  const [open, setOpen] = useState(false);
  const q = useAsync<any>(() => (open ? decision.doaLadder(jurisdiction) : Promise.resolve(null)), [open, jurisdiction]);
  return (
    <details className="mt-8" onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
      <summary className="small">DoA ladder{jurisdiction ? ` · ${jurisdiction}` : ""}</summary>
      {open && (
        <AsyncState q={q} what="the DoA ladder" notFoundIsEmpty empty={{ title: "No DoA ladder for this jurisdiction" }}>
          {(l) => (
            <div className="stack mt-8">
              <DeterministicBadge label={`DoA LADDER · ${l.pack ?? "DOA_MATRIX"}`} />
              <DataTable minimal id="committee-doa-ladder" rows={l.tiers ?? []} rowKey={(t: any) => String(t.authority)}
                rowClassName={(t: any) => (t.authority === required ? "is-selected" : undefined)}
                columns={[
                  { key: "authority", header: "Authority", render: (t: any) => authorityLabel(t.authority) },
                  // The pack states no currency for its bands, so the bound is quoted as a plain number.
                  { key: "max_amount", header: "Max amount (pack units)", align: "right",
                    render: (t: any) => (Number(t.max_amount) >= 1e300 ? "No limit" : fmt.num(Number(t.max_amount), 0)) },
                  { key: "min_grade", header: "Min grade" },
                  { key: "committee_label", header: "Committee" },
                ]} />
            </div>
          )}
        </AsyncState>
      )}
    </details>
  );
}

/** Deterministic template render; a named human confirms it in Document Generation. */
function SanctionLetter({ reference }: { reference: string }) {
  const { actor, notify } = useApp();
  const { run, busy, refusal, refusalKind } = useAction();
  const [letter, setLetter] = useState<any>(null);
  return (
    <Card title="Sanction letter" right={<DeterministicBadge label="TEMPLATE · DETERMINISTIC" />}>
      {/* NOT "(AI draft)". DocGenService.generate renders from DOC_TEMPLATE_MASTER and calls no model
          under any configuration, which this flow says. */}
      <div className="stack">
        <GovFlow lane="det" ai="TEMPLATE RENDERS" human="HUMAN CONFIRMS" note="rendered from DOC_TEMPLATE_MASTER · confirm-lock in Document Generation" />
        <div>
          <Button busy={busy} onClick={() => run(() => decision.sanctionLetter(reference, actor), {
            success: "Sanction letter drafted — confirm it in Document Generation", onDone: setLetter,
          })}>Generate sanction letter</Button>
        </div>
        {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} />}
        {letter ? (
          <div className="stack">
            <div className="row">
              <StatusChip status={letter.status} />
              <span className="ref">{letter.templateKey}</span>
              <span className="muted small">clauses: {(letter.clauseOrder || []).join(", ") || "—"}</span>
            </div>
            <div className="row">
              <NavLink to="docgen" kind="chip" opts={{ focus: `doc:${letter.id}` }}>Confirm in Document Generation →</NavLink>
              <Button kind="ghost" onClick={() => printing.print(printing.documentHtml(letter.id, actor), notify)}>Download PDF</Button>
            </div>
            {letter.html && <DocumentFrame html={letter.html} title="Sanction letter" />}
          </div>
        ) : (
          <EmptyState glyph="§" title="No letter generated in this session"
            sub="Generated letters are listed and confirmed in Document Generation."
            action={<NavLink to="docgen" kind="chip">Document Generation →</NavLink>} />
        )}
      </div>
    </Card>
  );
}
