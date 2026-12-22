/**
 * BDB H.4 / H.6 — the people's acts on an AUTOMATED decline, and the impact preview before a policy activates.
 *
 * Override, appeal and the applicant-notice release are decided by decision-service: who may act, the window, the
 * authority the deal would route to (DoA evaluated at the moment of the act) and the segregation of duties (never the
 * RM of record for an override, never a signer of the policy). This card asks the server's own readiness
 * (`GET /auto/gates`) and shows its reason beside each GateButton; the server stays authoritative.
 *
 * The preview is DETERMINISTIC · POLICY: the candidate pack re-evaluated over the decision memory. It writes nothing
 * and involves no model, so it never carries an AI badge.
 */
import { autoDecisionMonitor, autoDecisionReversal, decision, fmt, pdCalibration, type AutoGates } from "../api";
import { useApp } from "../app-context";
import {
  Card, DataTable, DeterministicBadge, ErrorState, GateButton, HumanBadge, KeyValue, LoadingState, Modal, Notice,
  RefusalNotice, StatusChip, useAction, useAsync, type AsyncResult, type Col,
} from "../ui";

/** An automated APPROVAL is overridden only to a decline or a conditional approval (a plain APPROVE is refused, 400). */
const APPROVAL_OVERRIDE_OUTCOMES = [
  { code: "DECLINE", label: "Decline (a person's decline replaces the automated approval)" },
  { code: "CONDITIONAL_APPROVE", label: "Approve with conditions (a person's conditions are added; the policy's standard conditions stay in force)" },
];

const isApproval = (o: string | null | undefined) => o === "APPROVE" || o === "CONDITIONAL_APPROVE";

const OVERRIDE_OUTCOMES = [
  { code: "APPROVE", label: "Approve" },
  { code: "CONDITIONAL_APPROVE", label: "Approve with conditions" },
  { code: "DECLINE", label: "Decline (a person's decline replaces the automated one)" },
];

type ReleaseRow = { outcome?: string | null; noticeState?: string | null; noticeStateReason?: string | null };

/**
 * A release in words. The server's `noticeState` is read from the notice row NOW, so it is worded first: the stored
 * `outcome` is what the release itself saw, and a release recorded while the notice was PENDING keeps "PENDING" after
 * the notice was sent — or held, when nothing will send it unless a person releases it again.
 */
function releaseText(r: ReleaseRow): string {
  const why = String(r.noticeStateReason ?? "").trim();
  switch (r.noticeState) {
    case "SENT": return "Sent to the applicant";
    case "NOT_HELD": return why || "Nothing was held — the notice had no held applicant leg";
    case "HELD_RELEASE_AGAIN": return "Not sent — the notice was held; release it again";
    case "UNDER_REVIEW": return why || "Held while people review the automated decline";
    case "AWAITING_DELIVERY": return "Recorded — the notice is still being built; it is sent when delivered";
    case "NOTICE_FAILED": return why || "Not sent — the decline notice failed";
    case "HELD": return why || "The notice's applicant legs are held";
    case "NOT_STATED": return why || "Not stated";
    default: return outcomeText(r.outcome);
  }
}

/** The stored outcome in words (a server that states no `noticeState`): RELEASED, NOT_HELD, or PENDING. */
function outcomeText(outcome: string | null | undefined): string {
  const o = String(outcome ?? "");
  if (o.startsWith("RELEASED")) return "Sent to the applicant";
  if (o.startsWith("NOT_HELD")) return `Nothing was held — ${o.replace(/^NOT_HELD:?\s*/, "").replace(/^NOT_STATED:\s*/, "") || "the notice had no held applicant leg"}`;
  if (o.startsWith("PENDING")) return "Recorded — the notice is still being built; it is sent when delivered";
  return o || "Recorded";
}

const minReason = (v: unknown) => (String(v ?? "").trim().length < 10 ? "At least 10 characters" : null);

/** Deal Workspace: override / appeal / release on an automated decline, plus the append-only reversal history. */
export function AutoDecisionReversalCard({ reference, onChange }: { reference: string; onChange?: () => void }) {
  const { actor } = useApp();
  const gates = useAsync<AutoGates>(() => autoDecisionReversal.gates(reference, actor), [reference, actor]);
  const hist = useAsync<{ reversals: any[]; noticeReleases: any[] }>(() => autoDecisionReversal.reversals(reference), [reference]);
  const act = useAction();
  const g = gates.data;
  const rows = hist.data?.reversals ?? [];
  const releases = hist.data?.noticeReleases ?? [];
  if (gates.loading && !g) return null;
  if (g && g.automatedDecisionId == null && rows.length === 0 && releases.length === 0) return null;
  if (g && isApproval(g.automatedOutcome ?? g.lastAutomatedOutcome)) {
    return <AutoApprovalReviewCard reference={reference} gates={gates} hist={hist} onChange={onChange} />;
  }
  const reload = () => { gates.reload(); hist.reload(); onChange?.(); };

  const block = (x?: { allowed: boolean; reason: string | null }) =>
    !actor ? "Sign in as a named person first" : !x ? "Checking who may act…" : x.allowed ? null : (x.reason || "Not allowed");

  const cols: Col<any>[] = [
    { key: "id", header: "#", render: (r) => `#${r.id}` },
    { key: "kind", header: "Act", render: (r) => <StatusChip status={r.kind} /> },
    { key: "status", header: "Status", render: (r) => <StatusChip status={r.status} /> },
    { key: "requestedBy", header: "By", render: (r) => <span className="ref">{r.requestedBy}</span> },
    { key: "requestedOutcome", header: "Outcome asked", render: (r) => r.requestedOutcome || <span className="muted">Routed to people</span> },
    { key: "requiredAuthority", header: "Authority at the time", render: (r) => r.requiredAuthority || <span className="muted">Not stated</span> },
    { key: "windowEndsAt", header: "Window ends" },
    { key: "routedDecisionId", header: "Decision", render: (r) => (r.routedDecisionId ? `#${r.routedDecisionId}` : <span className="muted">—</span>) },
  ];

  return (
    <Card title="Automated decline · people's review"
      sub="An automated decline stays on record. A person with the authority the deal would route to may override it; the deal's RM may appeal it; the applicant's notice is held until a named person releases it."
      right={<HumanBadge label="HUMAN GATE" />}>
      {gates.error && <Notice kind="warn">Who may act cannot be read: {gates.error}</Notice>}
      {act.refusal && <RefusalNotice message={act.refusal} kind={act.refusalKind ?? undefined}
        rule="AUTHORITY ≥ ROUTED TIER · NOT THE RM · NOT A POLICY SIGNER" />}
      {g && (
        <div className="row">
          <GateButton allowed={!block(g.override)} reason={block(g.override)} busy={act.busy}
            consequence="a new decision row that supersedes the automated one (both are kept); the deal is routed per DoA at this moment"
            onClick={() => act.run((i) => autoDecisionReversal.override(reference, {
              outcome: String(i?.outcome ?? ""), reason: String(i?.reason ?? "").trim(),
              reasonCode: String(i?.reasonCode ?? "").trim() || null,
              conditions: String(i?.conditions ?? "").split("\n").map((c) => c.trim()).filter(Boolean),
            }, actor), {
              confirm: {
                title: "Override the automated decline", confirmLabel: "Override",
                fields: [
                  { name: "outcome", label: "Your decision", kind: "select", required: true, options: OVERRIDE_OUTCOMES },
                  { name: "reason", label: "Why the automated outcome is overridden (at least 10 characters)", kind: "textarea", required: true, validate: minReason },
                  { name: "reasonCode", label: "Decline reason code (a decline only)", hint: "A DECLINE_REASON code; leave empty for an approval" },
                  { name: "conditions", label: "Conditions (approve with conditions only; one per line)", kind: "textarea",
                    validate: (v, all) => (all.outcome === "CONDITIONAL_APPROVE" && !String(v ?? "").trim()
                      ? "Approve with conditions needs at least one condition" : null) },
                ],
              },
              success: "Override recorded and routed", onDone: reload,
            })}>Override…</GateButton>
          <GateButton allowed={!block(g.appeal)} reason={block(g.appeal)} busy={act.busy} kind="ghost"
            consequence="the deal is referred to people per DoA (REFERRED_ON_APPEAL); the automated decision stays on record"
            onClick={() => act.run((i) => autoDecisionReversal.appeal(reference, String(i?.reason ?? "").trim(), actor), {
              confirm: {
                title: "Appeal the automated decline", confirmLabel: "Appeal",
                fields: [{ name: "reason", label: "Grounds for the appeal (at least 10 characters)", kind: "textarea", required: true, validate: minReason }],
              },
              success: "Appeal recorded and referred to people", onDone: reload,
            })}>Appeal…</GateButton>
          <GateButton allowed={!block(g.release)} reason={block(g.release)} busy={act.busy} kind="ghost"
            consequence="the held applicant notice is sent with the governed customer text of the decline reason"
            onClick={() => act.run((i) => autoDecisionReversal.releaseNotice(reference, String(i?.reason ?? "").trim(), actor), {
              confirm: {
                title: "Release the applicant's decline notice", confirmLabel: "Release",
                fields: [{ name: "reason", label: "Why the notice can go to the applicant (at least 10 characters)", kind: "textarea", required: true, validate: minReason }],
              },
              success: "Applicant notice released", onDone: reload,
            })}>Release applicant notice…</GateButton>
        </div>
      )}
      {hist.error ? <Notice kind="warn">The review history cannot be read: {hist.error}</Notice>
        : rows.length > 0 && <DataTable id="auto-decision-reversals" minimal rows={rows} columns={cols} rowKey={(r) => String(r.id)} />}
      {releases.length > 0 && (
        <KeyValue items={releases.map((r: any) => [`Notice release #${r.id}`,
          <span key={r.id}>{releaseText(r)} · by <span className="ref">{r.releasedBy}</span> · {fmt.dateTime(r.releasedAt)}</span>])} />
      )}
    </Card>
  );
}

/**
 * Deal Workspace: an AUTOMATED approval, its policy provenance (DETERMINISTIC · POLICY, both signers), its conditions,
 * its QA sample state, and the people's acts on it — an override by a person holding the authority the deal routes to
 * now (before CAD opens), and the release of the held applicant notice. There is no appeal of an approval.
 */
function AutoApprovalReviewCard({ reference, gates, hist, onChange }: {
  reference: string; gates: AsyncResult<AutoGates>; hist: AsyncResult<{ reversals: any[]; noticeReleases: any[] }>;
  onChange?: () => void;
}) {
  const { actor } = useApp();
  const act = useAction();
  const g = gates.data!;
  const history = useAsync<any[]>(() => decision.history(reference), [reference]);
  const qa = useAsync<any[]>(() => autoDecisionMonitor.qa(), [reference]);
  const autoId = g.automatedDecisionId ?? g.lastAutomatedDecisionId ?? null;
  const superseded = g.automatedDecisionId == null && autoId != null;
  const d = (history.data ?? []).find((x: any) => x.id === autoId) ?? null;
  const qaRow = (qa.data ?? []).find((x: any) => x.decisionId === autoId) ?? null;
  const rows = hist.data?.reversals ?? [];
  const releases = hist.data?.noticeReleases ?? [];
  const reload = () => { gates.reload(); hist.reload(); history.reload(); onChange?.(); };
  const block = (x?: { allowed: boolean; reason: string | null }) =>
    !actor ? "Sign in as a named person first" : !x ? "Checking who may act…" : x.allowed ? null : (x.reason || "Not allowed");
  const code = d?.decidedByPolicy ?? String(d?.decidedBy ?? "").replace(/^policy:/, "").split("@")[0];
  const version = d?.policyPackVersion ?? String(d?.decidedBy ?? "").split("@")[1];
  const qaText = qa.error ? <span className="muted">Not stated — the QA register cannot be read: {qa.error}</span>
    : !qaRow ? <span className="muted">Not sampled for QA</span>
    : <span><StatusChip status={qaRow.status} />{qaRow.reviewedBy ? <> · by <span className="ref">{qaRow.reviewedBy}</span></> : null}{qaRow.reviewReason ? ` — ${qaRow.reviewReason}` : ""}</span>;
  const cols: Col<any>[] = [
    { key: "id", header: "#", render: (r) => `#${r.id}` },
    { key: "kind", header: "Act", render: (r) => <StatusChip status={r.kind} /> },
    { key: "status", header: "Status", render: (r) => <StatusChip status={r.status} /> },
    { key: "requestedBy", header: "By", render: (r) => <span className="ref">{r.requestedBy}</span> },
    { key: "requestedOutcome", header: "Outcome asked", render: (r) => r.requestedOutcome || <span className="muted">Not stated</span> },
    { key: "requiredAuthority", header: "Authority at the time", render: (r) => r.requiredAuthority || <span className="muted">Not stated</span> },
    { key: "routedDecisionId", header: "Decision", render: (r) => (r.routedDecisionId ? `#${r.routedDecisionId}` : <span className="muted">—</span>) },
  ];
  return (
    <Card title="Automated approval · people's review"
      sub="An automated approval stays on record. Until CAD opens, a person with the authority the deal would route to now may override it; the applicant's notice is held until a named person who did not sign the policy releases it."
      right={<HumanBadge label="HUMAN GATE" />}>
      {gates.error && <Notice kind="warn">Who may act cannot be read: {gates.error}</Notice>}
      {act.refusal && <RefusalNotice message={act.refusal} kind={act.refusalKind ?? undefined}
        rule="AUTHORITY ≥ ROUTED TIER · NOT THE RM · NOT A POLICY SIGNER · BEFORE CAD" />}
      {superseded && <Notice kind="info">The automated approval #{autoId} is superseded by a later decision of people; it stays on record.</Notice>}
      {history.error ? <Notice kind="warn">The decision cannot be read: {history.error}</Notice> : d && (
        <div className="stack">
          <span><DeterministicBadge label={`DETERMINISTIC · POLICY ${code} v${version}`} /></span>
          <KeyValue items={[
            ["Outcome", <StatusChip key="o" status={d.outcome} />],
            ["Decision basis", `Automated policy ${code} v${version} — no person decided this outcome`],
            ["Policy signed off by", d.authorisedBy || <span className="muted">Not stated</span>],
            ["Conditions", (d.conditions ?? []).length ? (d.conditions as string[]).join("; ") : <span className="muted">None</span>],
            ["QA sample", qaText],
          ]} />
        </div>
      )}
      <div className="row">
        <GateButton allowed={!block(g.override)} reason={block(g.override)} busy={act.busy}
          consequence="a new decision row that supersedes the automated approval (both are kept); the deal is routed per DoA at this moment"
          onClick={() => act.run((i) => autoDecisionReversal.override(reference, {
            outcome: String(i?.outcome ?? ""), reason: String(i?.reason ?? "").trim(),
            reasonCode: String(i?.reasonCode ?? "").trim() || null,
            conditions: String(i?.conditions ?? "").split("\n").map((c) => c.trim()).filter(Boolean),
          }, actor), {
            confirm: {
              title: "Override the automated approval", confirmLabel: "Override",
              fields: [
                { name: "outcome", label: "Your decision", kind: "select", required: true, options: APPROVAL_OVERRIDE_OUTCOMES },
                { name: "reason", label: "Why the automated approval is overridden (at least 10 characters)", kind: "textarea", required: true, validate: minReason },
                { name: "reasonCode", label: "Decline reason code (a decline only)", hint: "A DECLINE_REASON code; leave empty for an approval with conditions" },
                { name: "conditions", label: "Conditions (approve with conditions only; one per line)", kind: "textarea",
                  validate: (v, all) => (all.outcome === "CONDITIONAL_APPROVE" && !String(v ?? "").trim()
                    ? "Approve with conditions needs at least one condition" : null) },
              ],
            },
            success: "Override recorded and routed", onDone: reload,
          })}>Override…</GateButton>
        <GateButton allowed={!block(g.release)} reason={block(g.release)} busy={act.busy} kind="ghost"
          consequence="the held applicant notice of the approval is sent"
          onClick={() => act.run((i) => autoDecisionReversal.releaseNotice(reference, String(i?.reason ?? "").trim(), actor), {
            confirm: {
              title: "Release the applicant's approval notice", confirmLabel: "Release",
              fields: [{ name: "reason", label: "Why the notice can go to the applicant (at least 10 characters)", kind: "textarea", required: true, validate: minReason }],
            },
            success: "Applicant notice released", onDone: reload,
          })}>Release applicant notice…</GateButton>
      </div>
      {hist.error ? <Notice kind="warn">The review history cannot be read: {hist.error}</Notice>
        : rows.length > 0 && <DataTable id="auto-approval-reversals" minimal rows={rows} columns={cols} rowKey={(r) => String(r.id)} />}
      {releases.length > 0 && (
        <KeyValue items={releases.map((r: any) => [`Notice release #${r.id}`,
          <span key={r.id}>{releaseText(r)} · by <span className="ref">{r.releasedBy}</span> · {fmt.dateTime(r.releasedAt)}</span>])} />
      )}
    </Card>
  );
}

type CaseRow = Record<string, any>;

/**
 * Why the preview on screen cannot be recorded as the model-risk evidence, or null. It mirrors config-service's own
 * refusal of the acknowledgement (409 PREVIEW_TRUNCATED / PREVIEW_INCOMPLETE), so the gate shows the reason before the
 * click; the server stays authoritative (the acknowledgement re-runs the preview).
 */
export function previewIncompleteReason(p: any): string | null {
  if (!p) return null;
  if (p.truncated === true || (typeof p.casesNotEvaluated === "number" && p.casesNotEvaluated > 0)) {
    return p.truncatedNote
      || "The run was cut short by its time budget, so this preview is incomplete and cannot be recorded; run it again";
  }
  const outages: any[] = Array.isArray(p.upstreamOutages) ? p.upstreamOutages : [];
  const affecting = outages.filter((o) => !o || typeof o !== "object" || o.affectsRuleFacts !== false);
  if (affecting.length > 0) {
    const names = affecting.map((o) => o?.service).filter(Boolean).map(String);
    return `The preview could not read ${names.length > 0 ? names.join(" and ") : "a service it needs"} during the run, `
      + `so it is incomplete and cannot be recorded; run it again when ${names.length > 1 ? "they answer" : "it answers"}`;
  }
  return null;
}

/** The candidate's agreement with what people decided, and the would-be declines of approved deals. */
export function AutoDecisionPreviewPanel({ packCode, version }: { packCode: string; version: number }) {
  const { actor } = useApp();
  const q = useAsync<any>(() => autoDecisionReversal.preview(packCode, version, actor), [packCode, version, actor]);
  return <AutoDecisionPreviewView q={q} />;
}

/** One read of the preview, rendered (the modal holds the read so its gate can state why a preview cannot be recorded). */
function AutoDecisionPreviewView({ q }: { q: AsyncResult<any> }) {
  if (q.loading && !q.data) return <LoadingState label="Re-evaluating the decision memory" />;
  if (q.error) return <ErrorState what="the automated-decision impact preview" error={q.error} onRetry={q.reload} />;
  const p = q.data;
  const people = ["APPROVE", "CONDITIONAL_APPROVE", "DECLINE"];
  const matrixRows = ["AUTO_DECLINE", "AUTO_APPROVE", "REFER"].map((k) => ({ k, ...(p.matrix?.[k] ?? {}) }));
  const matrixCols: Col<CaseRow>[] = [
    { key: "k", header: "Candidate would", render: (r) => <StatusChip status={r.k} /> },
    ...people.map((pe) => ({ key: pe, header: `People: ${pe}`, align: "right" as const, render: (r: CaseRow) => String(r[pe] ?? 0) })),
  ];
  const perf = (lp: any) => (!lp || lp.status !== "STATED" ? <span className="muted">Not stated{lp?.reason ? ` — ${lp.reason}` : ""}</span>
    : <span>DPD {lp.daysPastDue ?? "Not stated"} · stage {lp.stage ?? "Not stated"}{lp.delinquent ? " · delinquent" : ""}</span>);
  const declineCols: Col<CaseRow>[] = [
    { key: "applicationReference", header: "Deal", render: (r) => <span className="ref">{r.applicationReference}</span> },
    { key: "peopleOutcome", header: "People decided", render: (r) => <StatusChip status={r.peopleOutcome} /> },
    { key: "reasonCodes", header: "Would decline for", render: (r) => (r.reasonCodes ?? []).join(", ") || "—" },
    { key: "inputsBasis", header: "Inputs from" },
    { key: "laterPerformance", header: "Later performance", render: (r) => perf(r.laterPerformance) },
  ];
  const approvalCols: Col<CaseRow>[] = [
    { key: "applicationReference", header: "Deal", render: (r) => <span className="ref">{r.applicationReference}</span> },
    { key: "peopleOutcome", header: "People decided", render: (r) => <StatusChip status={r.peopleOutcome} /> },
    { key: "peopleReasonCodes", header: "People's decline reasons", render: (r) => (r.peopleReasonCodes ?? []).join(", ") || "—" },
    { key: "inputsBasis", header: "Inputs from" },
  ];
  const approvalsOfDeclines: CaseRow[] = p.wouldBeApprovalsOfDeclinedDeals ?? [];
  const ag = p.agreement ?? {};
  return (
    <div className="stack">
      <span><DeterministicBadge label="DETERMINISTIC · POLICY" /></span>
      <KeyValue items={[
        ["Mode", <span key="m">{p.mode} — {p.modeNote}</span>],
        ["Cases re-evaluated", `${p.casesConsidered}${p.caseCapApplied ? ` (${p.caseCapNote})` : ""}`],
        ...(p.truncated ? [["Run cut short", String(p.truncatedNote ?? "")] as [string, string]] : []),
        ...((p.upstreamOutages ?? []).length > 0 ? [["Services not read",
          (p.upstreamOutages as any[]).map((o) => `${o.service} (${o.reason}; ${o.readsNotMade ?? 0} later reads not made)`
            + (o.effect ? ` — ${o.effect}` : ""))
            .join("; ")] as [string, string]] : []),
        ["Agreement with people", ag.agreementRate == null ? <span className="muted">{ag.agreementRateBasis}</span>
          : `${(ag.agreementRate * 100).toFixed(1)}% — ${ag.agreementRateBasis}`],
        ["Referred to people", String(ag.referredToPeople ?? 0)],
        ["Scope", p.scope?.statement],
        ["Writes", "Nothing — no decision, figure or status is changed by this preview"],
      ]} />
      <DataTable id="auto-preview-matrix" minimal rows={matrixRows} columns={matrixCols} rowKey={(r) => r.k} />
      <Card title="Would-be declines of deals people approved"
        sub="Each one is a deal the candidate would have declined; its later performance is read from the portfolio.">
        {(p.wouldBeDeclinesOfApprovedDeals ?? []).length === 0
          ? <div className="muted">None — the candidate would decline no deal that people approved.</div>
          : <DataTable id="auto-preview-declines" minimal rows={p.wouldBeDeclinesOfApprovedDeals} columns={declineCols}
              rowKey={(r) => String(r.decisionId)} />}
      </Card>
      {(p.mode === "APPROVE_AND_DECLINE" || approvalsOfDeclines.length > 0) && (
        <Card title="Would-be approvals of deals people declined"
          sub="Each one is a deal the candidate would have approved automatically although people declined it — the cases a model-risk signer weighs before approvals go live.">
          {approvalsOfDeclines.length === 0
            ? <div className="muted">None — the candidate would approve no deal that people declined.</div>
            : <DataTable id="auto-preview-approvals" minimal rows={approvalsOfDeclines} columns={approvalCols}
                rowKey={(r) => String(r.decisionId)} />}
        </Card>
      )}
    </div>
  );
}

/** The preview with the model-risk signer's acknowledgement (config-service enforces who may record it). */
export function AutoDecisionPreviewModal({ packId, packCode, version, actor, blockReason, onClose, onRecorded }: {
  packId: number; packCode: string; version: number; actor: string; blockReason?: string | null;
  onClose: () => void; onRecorded: () => void;
}) {
  const { run, busy, refusal, refusalKind } = useAction();
  const q = useAsync<any>(() => autoDecisionReversal.preview(packCode, version, actor), [packCode, version, actor]);
  // The same order the view renders in: a failed read shows the error (not the last answer), then the answer.
  const previewReason = q.error ? "The preview could not be read, so there is nothing to record; run it again"
    : q.data ? previewIncompleteReason(q.data)
    : "Reading the preview…";
  const reason = !actor ? "Sign in as a named person first" : blockReason ?? previewReason;
  return (
    <Modal wide title={`Automated-decision impact preview · ${packCode} v${version}`}
      sub="Read-only. The candidate policy re-evaluated over past decisions; nothing is decided or written." onClose={onClose}
      footer={
        <GateButton allowed={!reason} reason={reason} busy={busy}
          onClick={() => run(() => pdCalibration.previewAck(packId, actor), {
            confirm: {
              title: `Record the impact preview · ${packCode} v${version}`,
              body: "This records that you, the prospective model-risk signer, reviewed the preview. The model-risk sign-off of a policy that decides cases stays blocked until it is recorded.",
              confirmLabel: "Record",
              fields: [{ name: "attest", label: "I have reviewed this automated-decision impact preview", kind: "checkbox", required: true }],
            },
            success: `Impact preview recorded by ${actor}`,
            onDone: () => { onRecorded(); onClose(); },
          })}>Record that I reviewed it</GateButton>
      }>
      {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} rule="MODEL-RISK SIGNER RECORDS" />}
      <AutoDecisionPreviewView q={q} />
    </Modal>
  );
}
