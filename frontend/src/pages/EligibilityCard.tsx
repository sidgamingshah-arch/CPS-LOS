/**
 * BDB H.1 / H.3 — the deal's eligibility verdict and the automated-decision lane's provenance.
 *
 * Eligibility is DETERMINISTIC: origination evaluates the governed ELIGIBILITY_POLICY and keeps every
 * assessment append-only; routing refuses a blocking verdict (409 ELIGIBILITY_NOT_MET). The only human act is the
 * SOFT-exception override, which origination gates (eligibility-override, a person, never the deal's RM of record,
 * the fingerprint still current) whatever this screen shows.
 *
 * An automated decision is a DETERMINISTIC policy outcome, never an AI output: it reads
 * `DETERMINISTIC · POLICY <code> v<n>` with the two people who signed the pack off.
 */
import { counterparty, decision, origination, type EligibilityRead } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import { isUnmasked, maskValue, piiRuleFor, usePiiPolicy } from "../pii";
import {
  Card, DataTable, DeterministicBadge, GateButton, KeyValue, Notice, StatusChip, useAction, useAsync, type Col,
} from "../ui";

const OVERRIDE_ROLES = new Set(["CREDIT_OFFICER", "CREDIT_HEAD", "RM_HEAD"]);
const EVALUATE_ROLES = new Set(["RM", "RM_HEAD", "CREDIT_OFFICER", "CREDIT_HEAD", "ANALYST", "CREDIT_ANALYST"]);

const OUTCOME_TEXT: Record<string, string> = {
  NO_POLICY: "No eligibility policy applies to this deal",
  ELIGIBLE: "Every eligibility rule passes",
  ELIGIBLE_WITH_EXCEPTIONS: "Eligible with soft exceptions",
  NOT_ELIGIBLE: "Not eligible",
  INCOMPLETE: "A hard rule cannot be evaluated",
  SOFT_EXCEPTIONS_OVERRIDDEN: "Soft exceptions overridden",
};

type RuleRow = { id: string; label?: string; severity: string; fact: string; status: string; actual?: unknown; detail?: string; reasonCode?: string };

const ruleCols: Col<RuleRow>[] = [
  { key: "label", header: "Rule", render: (r) => r.label || r.id },
  { key: "severity", header: "Severity", render: (r) => <StatusChip status={r.severity} tone={r.severity === "HARD" ? "bad" : "warn"} /> },
  { key: "fact", header: "Fact" },
  { key: "actual", header: "Value read", render: (r) => (r.actual == null ? <span className="muted">Not stated</span> : String(r.actual)) },
  { key: "status", header: "Result", render: (r) => <StatusChip status={r.status}
      tone={r.status === "PASS" ? "ok" : r.status === "FAIL" ? "bad" : "warn"} /> },
  { key: "reasonCode", header: "Decline reason", render: (r) => r.reasonCode || <span className="muted">—</span> },
];

/** Deal Workspace card: the verdict routing applies, the rule results, evaluate and the governed override. */
export function EligibilityCard({ reference, deal }: { reference: string; deal: any }) {
  const { actor, roles } = useApp();
  const q = useAsync<EligibilityRead>(() => origination.eligibility(reference), [reference]);
  const cp = useAsync<any>(() => (deal?.counterpartyId != null ? counterparty.get(Number(deal.counterpartyId)) : Promise.resolve(null)),
    [deal?.counterpartyId]);
  const act = useAction();
  const pii = usePiiPolicy(actor);
  const v = q.data?.verdict ?? null;
  const latest = (q.data?.history ?? []).find((h: any) => h.outcome !== "SOFT_EXCEPTIONS_OVERRIDDEN") ?? null;
  const owner: string | null = cp.data?.rmId ?? null;

  const evaluateBlock = !roles.some((r) => EVALUATE_ROLES.has(r)) ? "Your role does not evaluate eligibility" : null;
  const overrideBlock = !v || v.outcome !== "ELIGIBLE_WITH_EXCEPTIONS" ? "Only soft exceptions can be overridden"
    : v.overrideId != null ? "These exceptions are already overridden"
    : !latest ? "Evaluate the deal first"
    : !roles.some((r) => OVERRIDE_ROLES.has(r)) ? "Needs a credit officer, credit head or RM head (eligibility-override)"
    : cp.loading ? "Reading the RM of record…"
    : cp.error ? "The RM of record cannot be read, so the override cannot be checked"
    : !owner ? "The counterparty has no RM of record — assign one before overriding"
    : sameActor(actor, owner) ? `The deal's RM of record (${owner}) cannot override its own exceptions`
    : null;

  return (
    <Card title="Eligibility" sub="Deterministic check of the deal against the bank's governed eligibility policy. A blocking verdict stops routing."
      right={<DeterministicBadge />}>
      {q.error && <Notice kind="warn">Eligibility cannot be read: {q.error}</Notice>}
      {q.data && !v && <Notice kind="warn">Verdict not stated: {q.data.verdictNotStated ?? "the policy could not be read"}</Notice>}
      {v && (
        <KeyValue items={[
          ["Verdict", <><StatusChip status={v.outcome} tone={v.blocking ? "bad" : v.outcome === "ELIGIBLE" || v.outcome === "NO_POLICY" ? "ok" : "warn"} />
            {" "}{OUTCOME_TEXT[v.outcome] ?? v.outcome}</>],
          ["Routing", v.blocking ? <b>Blocked — {v.reason}</b> : <>Not blocked — {v.reason}</>],
          ["Policy", v.policyKey ? `${v.policyKey} v${v.policyVersion}` : <span className="muted">None applies</span>],
          ["Decline reasons", v.declineCodes.length ? v.declineCodes.join(", ") : <span className="muted">None</span>],
          ["Soft exceptions", v.softExceptions.length ? v.softExceptions.join(", ") : <span className="muted">None</span>],
          ["Override", v.overrideId != null ? `Overridden (assessment #${v.overrideId})` : <span className="muted">None</span>],
        ]} />
      )}
      {v && v.rules.length > 0 && <DataTable id="eligibility-rules" minimal rows={v.rules as RuleRow[]}
        columns={(v.rules as any[]).some((r) => r.subject)
          // a per-person rule (Theme P) names its person by reference and role only — never a name, ID or date of birth
          ? [ruleCols[0], { key: "subject", header: "Person", render: (r: any) => !r.subject ? <span className="muted">The deal</span>
            : r.subject.individualRef
              ? <span className="stack"><span className="ref">{r.subject.individualRef}</span><span className="muted small">{String(r.subject.role ?? "").replace(/_/g, " ")}</span></span>
              : <span className="stack"><span className="muted">{String(r.subject.role ?? "").replace(/_/g, " ")}</span><span className="small">{r.detail}</span></span> } as Col<RuleRow>,
            ...ruleCols.slice(1).map((c) => c.key !== "actual" ? c : { ...c, render: (r: any) => {
              // a person's fact under the PII masking policy (e.g. nationality) is masked as the People list masks it
              const rule = r.subject && r.actual != null ? piiRuleFor(pii.policy, r.fact) : null;
              return rule && !isUnmasked(pii.policy, roles) ? maskValue(r.actual, rule) : c.render ? c.render(r) : String(r.actual ?? "");
            } } as Col<RuleRow>)]
          : ruleCols}
        rowKey={(r: any) => r.subject?.individualRef ? `${r.id}|${r.subject.individualRef}` : r.id} />}
      <div className="row">
        <GateButton allowed={!evaluateBlock} reason={evaluateBlock} busy={act.busy} kind="ghost"
          consequence="a new append-only assessment under the active policy; nothing on the deal changes"
          onClick={() => act.run(() => origination.evaluateEligibility(reference, actor),
            { success: "Eligibility evaluated", reload: q.reload })}>Evaluate eligibility</GateButton>
        {v?.outcome === "ELIGIBLE_WITH_EXCEPTIONS" && <GateButton allowed={!overrideBlock} reason={overrideBlock} busy={act.busy}
          consequence="that the soft exceptions are accepted under your name; hard rules can never be overridden"
          onClick={() => latest && act.run((i) => origination.overrideEligibility(reference, Number(latest.id), String(i?.reason ?? "").trim(), actor), {
            confirm: { title: "Override the soft eligibility exceptions", confirmLabel: "Override",
              fields: [{ name: "reason", label: "Why these exceptions are acceptable (at least 10 characters)", kind: "textarea", required: true }] },
            success: "Soft exceptions overridden", reload: q.reload,
          })}>Override soft exceptions…</GateButton>}
      </div>
    </Card>
  );
}

/** New-deal modal note: the deal is checked against the policy once it exists; nothing here decides. */
export function EligibilityIntakeNote() {
  return (
    <Notice kind="info" title="Eligibility">
      Once created, the deal is checked against the bank's eligibility policy for its jurisdiction, segment and
      scheme (Deal Workspace → Eligibility). A hard-rule failure stops routing; soft exceptions need an override by
      someone other than the RM.
    </Notice>
  );
}

/** Provenance of a decision row: an automated policy decision reads DETERMINISTIC · POLICY, never an AI badge. */
export function AutoDecisionProvenance({ d }: { d: any }) {
  if (!d || d.decisionMode !== "AUTOMATED") return null;
  const code = d.decidedByPolicy ?? String(d.decidedBy ?? "").replace(/^policy:/, "").split("@")[0];
  const version = d.policyPackVersion ?? String(d.decidedBy ?? "").split("@")[1];
  return (
    <div className="stack">
      <span><DeterministicBadge label={`DETERMINISTIC · POLICY ${code} v${version}`} /></span>
      <KeyValue items={[
        ["Decision basis", `Automated policy ${code} v${version} — no person decided this outcome`],
        ["Policy signed off by", d.authorisedBy || <span className="muted">Not stated</span>],
        ["Reason codes", (d.reasonCodes ?? []).length ? d.reasonCodes.join(", ") : <span className="muted">None</span>],
      ]} />
    </div>
  );
}

/** Deal Workspace: the automated lane's evaluations of this deal (REFER rows included), read-only. */
export function AutoDecisionLog({ reference }: { reference: string }) {
  const q = useAsync<any>(() => decision.autoDecisions(reference), [reference]);
  const rows: any[] = [...(q.data?.evaluations ?? []), ...(q.data?.shadows ?? []).map((s: any) => ({ ...s, mode: "SHADOW", outcome: `WOULD ${s.wouldBeOutcome}` }))];
  if (q.loading || (!q.error && rows.length === 0)) return null;
  const cols: Col<any>[] = [
    { key: "packCode", header: "Policy", render: (r) => `${r.packCode} v${r.packVersion}` },
    { key: "mode", header: "Mode" },
    { key: "outcome", header: "Outcome", render: (r) => <StatusChip status={r.outcome} /> },
    { key: "reasonCodes", header: "Reasons", render: (r) => [...(r.reasonCodes ?? []), ...(r.referReasons ?? [])].join("; ") || "—" },
    { key: "createdAt", header: "When" },
  ];
  return (
    <Card title="Automated decision lane" sub="Each evaluation of this deal by a dual-signed AUTO_DECISION_POLICY. A referral leaves the deal to people."
      right={<DeterministicBadge />}>
      {q.error ? <Notice kind="warn">The automated lane cannot be read: {q.error}</Notice>
        : <DataTable id="auto-decision-log" minimal rows={rows} columns={cols} rowKey={(r) => `${r.mode}-${r.id}`} />}
    </Card>
  );
}
