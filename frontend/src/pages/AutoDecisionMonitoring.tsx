/**
 * Automated-decision monitoring (BDB H.5) — the kill switch, the QA queue and the deterministic monitoring read of the
 * automated decision lane. Nothing here is AI: the lane is a dual-signed rule pack and every figure on this screen is a
 * count of recorded rows, so provenance is DETERMINISTIC · POLICY and no AI badge is ever shown.
 *
 *  - Kill switch: one person holding CRO / Head of Credit suspends ALL, one pack or one scheme; it takes effect on the
 *    next route. Resuming is maker-checker: a second person approves. The server enforces both (403 / 409); the
 *    buttons only show the reason before the click.
 *  - QA queue: sampled automated decisions waiting for a credit officer's confirm / flag (with a reason). The deal
 *    link opens the Deal Workspace.
 *  - Monitoring: every rate states its numerator and denominator; no denominator reads Not stated, never 0. A deal a
 *    control referred (the kill switch, a retired or unreadable decline reason code) is not the policy's outcome: the
 *    server leaves it out of the rates and counts it apart. Override and appeal rates count the people's reversals of
 *    automated declines (BDB H.4) over the automated declines of the period; the approval override rate counts the
 *    overrides of automated approvals (BDB week 3) over the automated approvals. A REFER the lane's own check before an
 *    approval produced (a standing decision, eligibility not ELIGIBLE, the DoA tier above the cap) is the lane's
 *    behaviour, so it is counted in the refers and broken out beside them.
 */
import { useMemo, useState } from "react";
import { autoDecisionMonitor, type AutoDecisionRate } from "../api";
import { useApp } from "../app-context";
import {
  AsyncState, Card, type Col, DataTable, DatePicker, DeterministicBadge, Field, GateButton, KeyValue, Notice,
  PageHeader, Select, StatusChip, SubjectLink, useAction, useAsync,
} from "../ui";

const REASON_MIN = 10;
const reasonCheck = (v: string | boolean) =>
  String(v ?? "").trim().length >= REASON_MIN ? null : `State a reason of at least ${REASON_MIN} characters`;

/** A rate as the server stated it: "2 of 9 · 22.2 %", or Not stated with the reason. */
function RateText({ r }: { r?: AutoDecisionRate | null }) {
  if (!r) return <span className="muted">Not stated</span>;
  if (r.status !== "STATED" || r.value == null) {
    return <span className="muted" title={r.reason ?? r.basis}>Not stated · {r.numerator} of {r.denominator}</span>;
  }
  return <span title={r.basis}>{(r.value * 100).toFixed(1)} % · {r.numerator} of {r.denominator}</span>;
}

/** The controls whose referrals the server counts apart from the policy's own outcomes. */
const REGISTER_TEXT: Record<string, string> = {
  SUSPENDED: "kill switch on (or unreadable)",
  REASON_CODE_INACTIVE: "decline reason code retired",
  REASON_CODES_UNREADABLE: "decline reason codes unreadable",
};

/** Referrals a control produced, in plain words: "3 · kill switch on (or unreadable) 3", or None. */
function RegisterText({ b }: { b?: { count?: number; byRegister?: Record<string, number>; basis?: string } | null }) {
  if (!b || b.count == null) return <span className="muted">Not stated</span>;
  if (b.count === 0) return <span className="muted" title={b.basis}>None</span>;
  const parts = Object.entries(b.byRegister ?? {}).filter(([, n]) => n > 0)
    .map(([k, n]) => `${REGISTER_TEXT[k] ?? k.toLowerCase().replace(/_/g, " ")} ${n}`);
  return <span title={b.basis}>{b.count}{parts.length ? ` · ${parts.join(", ")}` : ""}</span>;
}

const REVERSAL_STATUS_TEXT: Record<string, string> = {
  OPEN: "open", ROUTED: "with people", DECIDED: "decided", ROUTE_FAILED: "route refused (not counted)",
};

/** An override / appeal rate: the rate (or Not stated with the reason) and the reversals by status. */
function ReversalText({ r }: { r?: (AutoDecisionRate & { byStatus?: Record<string, number> }) | null }) {
  const parts = Object.entries(r?.byStatus ?? {}).filter(([, n]) => n > 0)
    .map(([k, n]) => `${n} ${REVERSAL_STATUS_TEXT[k] ?? k.toLowerCase().replace(/_/g, " ")}`);
  return (
    <span>
      {r?.status === "NOT_STATED" ? <span className="muted">Not stated — {r.reason ?? "not reported"}</span> : <RateText r={r} />}
      {parts.length > 0 && <span className="muted"> · {parts.join(", ")}</span>}
    </span>
  );
}

function scopeText(r: any): string {
  if (r?.scope === "ALL") return "Every automated lane";
  if (r?.scope === "PACK") return `Policy ${r.packCode}`;
  return `Scheme ${r?.schemeCode}${r?.packCode ? ` of policy ${r.packCode}` : ""}`;
}

/** A column whose cell is its computed value (DataTable otherwise shows the row's own field named by the key). */
function shown<T>(cols: Col<T>[]): Col<T>[] {
  return cols.map((c) => (c.render || !c.value ? c : { ...c, render: (r: T) => String(c.value!(r) ?? "") }));
}

type OutcomeRow = {
  key: string; scheme: string; period?: string; volume: number; autoDeclines: number; refers: number;
  byControl?: number; declineRate?: AutoDecisionRate; referRate?: AutoDecisionRate; qaFlagRate?: AutoDecisionRate;
  overrideRate?: AutoDecisionRate; appealRate?: AutoDecisionRate;
  // BDB week 3 (H.3): automated approvals, and the people's overrides of them.
  autoApproves?: number; approveRate?: AutoDecisionRate; approvalOverrideRate?: AutoDecisionRate;
};

const CHECK_TEXT: Record<string, string> = {
  STANDING_DECISION: "a standing decision", APPROVAL_ELIGIBILITY: "eligibility not ELIGIBLE",
  APPROVAL_AUTHORITY: "the DoA tier above the cap", IN_PEOPLES_HANDS: "a person's round pending",
};

/** The lane's checks before an approval that sent a case to people: "2 · eligibility not ELIGIBLE 1, …", or None. */
function ApprovalChecksText({ b }: { b?: { count?: number; byCheck?: Record<string, number>; basis?: string } | null }) {
  if (!b || b.count == null) return <span className="muted">Not stated</span>;
  if (b.count === 0) return <span className="muted" title={b.basis}>None</span>;
  const parts = Object.entries(b.byCheck ?? {}).filter(([, n]) => n > 0)
    .map(([k, n]) => `${CHECK_TEXT[k] ?? k.toLowerCase().replace(/_/g, " ")} ${n}`);
  return <span title={b.basis}>{b.count}{parts.length ? ` · ${parts.join(", ")}` : ""}</span>;
}

export default function AutoDecisionMonitoring() {
  const { actor, roles } = useApp();
  const { run, busy } = useAction();
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [scheme, setScheme] = useState("");
  const mon = useAsync(() => autoDecisionMonitor.monitoring(from || undefined, to || undefined, scheme || undefined),
    [from, to, scheme]);
  // The suspend dialog's and the filter's options come from the UNFILTERED read (a filter must not narrow its own list).
  const all = useAsync(() => autoDecisionMonitor.monitoring(), []);
  const control = useAsync(() => autoDecisionMonitor.control(), []);
  const queue = useAsync(() => autoDecisionMonitor.qa("OPEN"), []);

  const switchRoles: string[] = control.data?.suspendRoles ?? ["CRO", "CREDIT_HEAD"];
  const holdsSwitch = roles.some((r) => switchRoles.includes(r));
  const holdsQa = roles.some((r) => r === "CREDIT_OFFICER" || r === "CREDIT_HEAD");
  const switchReason = holdsSwitch ? null : `Only a person holding ${switchRoles.join(" or ")} may do this`;
  const reloadControl = () => { control.reload(); mon.reload(); all.reload(); };

  const schemes: any[] = mon.data?.schemes ?? [];
  const allSchemes: any[] = all.data?.schemes ?? [];
  const schemeOptions = useMemo(() => allSchemes.filter((s) => s.scheme && s.scheme !== "(out of scope)")
    .map((s) => ({ code: String(s.scheme), label: String(s.scheme) })), [allSchemes]);
  const packOptions = useMemo(() => {
    const set = new Set<string>();
    allSchemes.forEach((s) => (s.packCodes ?? []).forEach((p: string) => set.add(p)));
    (all.data?.drift ?? []).forEach((d: any) => d.packCode && set.add(String(d.packCode)));
    return [...set].sort().map((p) => ({ code: p, label: p }));
  }, [allSchemes, all.data]);

  function suspend(scope: "ALL" | "PACK" | "SCHEME") {
    const fields: any[] = [];
    if (scope === "PACK") fields.push({ name: "packCode", label: "Policy (pack code)", kind: "select", required: true, options: packOptions });
    if (scope === "SCHEME") {
      fields.push({ name: "packCode", label: "Policy (pack code)", kind: "select", required: false, options: packOptions,
        hint: "Leave empty to suspend the scheme under every policy" });
    }
    if (scope === "SCHEME") fields.push({ name: "schemeCode", label: "Scheme", kind: "select", required: true, options: schemeOptions });
    fields.push({ name: "reason", label: "Reason", kind: "textarea", required: true, validate: reasonCheck });
    return run((input) => autoDecisionMonitor.suspend({
      scope, packCode: input?.packCode ? String(input.packCode) : undefined,
      schemeCode: input?.schemeCode ? String(input.schemeCode) : undefined, reason: String(input?.reason ?? "").trim(),
    }, actor), {
      confirm: {
        title: scope === "ALL" ? "Suspend every automated lane" : scope === "PACK" ? "Suspend one policy" : "Suspend one scheme",
        tone: "danger", confirmLabel: "Suspend now", fields,
        body: <>The next route of a deal in scope refers it to people. No automated decision already made is changed.</>,
        consequence: <>a suspension in your name, effective at once</>,
        nextOwner: <>a second person holding {switchRoles.join(" or ")} approves any resumption</>,
      },
      success: (r: any) => `${scopeText(r)} suspended — the next route refers to people`,
      reload: reloadControl,
    });
  }

  function requestResume(rec: any) {
    return run((input) => autoDecisionMonitor.requestResume(rec.recordKey, String(input?.reason ?? "").trim(), actor), {
      confirm: {
        title: `Request resumption · ${scopeText(rec)}`, confirmLabel: "Request resumption",
        fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true, validate: reasonCheck }],
        body: <>The lane stays suspended until a different person approves.</>,
        consequence: <>a resumption request in your name</>,
        nextOwner: <>a different person holding {switchRoles.join(" or ")} approves or rejects it</>,
      },
      success: () => "Resumption requested — a different person must approve it",
      reload: reloadControl,
    });
  }

  function decideResume(req: any, approve: boolean) {
    return run((input) => (approve
      ? autoDecisionMonitor.approveResume(req.id, String(input?.reason ?? "").trim(), actor)
      : autoDecisionMonitor.rejectResume(req.id, String(input?.reason ?? "").trim(), actor)), {
      confirm: {
        title: `${approve ? "Approve" : "Reject"} resumption · ${scopeText(req)}`, tone: approve ? "default" : "danger",
        confirmLabel: approve ? "Approve resumption" : "Reject resumption",
        fields: [{ name: "reason", label: approve ? "Comment" : "Reason", kind: "textarea", required: !approve,
          validate: approve ? undefined : reasonCheck }],
        body: approve ? <>The lane decides again from the next route.</> : <>The lane stays suspended.</>,
        consequence: approve ? <>the resumption, approved in your name</> : <>the rejection, in your name</>,
      },
      success: () => (approve ? "Resumed — the lane decides again from the next route" : "Resumption rejected — still suspended"),
      reload: reloadControl,
    });
  }

  function review(row: any, verdict: "CONFIRM" | "FLAG") {
    return run((input) => (verdict === "CONFIRM"
      ? autoDecisionMonitor.confirm(row.id, String(input?.reason ?? "").trim(), actor)
      : autoDecisionMonitor.flag(row.id, String(input?.reason ?? "").trim(), actor)), {
      confirm: {
        title: `${verdict === "CONFIRM" ? "Confirm" : "Flag"} automated decision #${row.decisionId}`,
        tone: verdict === "FLAG" ? "danger" : "default", confirmLabel: verdict === "CONFIRM" ? "Confirm" : "Flag",
        fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true, validate: reasonCheck }],
        body: <>The review records your judgement of the automated decision. It does not change the decision of record.</>,
        consequence: <>a QA review in your name; a flag counts against the scheme</>,
      },
      success: () => `Decision #${row.decisionId} ${verdict === "CONFIRM" ? "confirmed" : "flagged"}`,
      reload: () => { queue.reload(); mon.reload(); },
    });
  }

  const active: any[] = control.data?.active ?? [];
  const suspended = active.filter((r) => r.suspended === true);
  const pending: any[] = control.data?.pendingResumptions ?? [];

  const controlCols: Col<any>[] = [
    { key: "scope", header: "Scope", value: (r) => scopeText(r) },
    { key: "state", header: "State", nowrap: true, render: (r) => <StatusChip status={r.suspended ? "SUSPENDED" : "ACTIVE"} />,
      value: (r) => (r.suspended ? "SUSPENDED" : "ACTIVE") },
    { key: "reason", header: "Reason", value: (r) => String(r.reason ?? "") },
    { key: "maker", header: "By", nowrap: true, value: (r) => `${r.maker ?? ""}${r.checker && r.checker !== r.maker ? ` · approved by ${r.checker}` : ""}` },
    {
      key: "_act", header: "", sortable: false, filterable: false, csv: false,
      render: (r) => {
        if (!r.suspended) return <span className="muted">—</span>;
        const p = pending.find((x) => x.recordKey === r.recordKey);
        return (
          <GateButton size="sm" kind="ghost" busy={busy} allowed={holdsSwitch && !p}
            reason={p ? `A resumption requested by ${p.maker} is waiting for approval` : switchReason}
            onClick={() => requestResume(r)}>Request resumption…</GateButton>
        );
      },
    },
  ];

  const pendingCols: Col<any>[] = [
    { key: "scope", header: "Scope", value: (r) => scopeText(r) },
    { key: "maker", header: "Requested by", nowrap: true, value: (r) => String(r.maker ?? "") },
    { key: "reason", header: "Reason", value: (r) => String(r.reason ?? "") },
    {
      key: "_act", header: "", sortable: false, filterable: false, csv: false,
      render: (r) => {
        const own = r.maker === actor;
        const why = own ? "You requested this resumption — a different person must decide it" : switchReason;
        return (
          <span className="row gap-6">
            <GateButton size="sm" busy={busy} allowed={holdsSwitch && !own} reason={why}
              onClick={() => decideResume(r, true)}>Approve…</GateButton>
            <GateButton size="sm" kind="danger" busy={busy} allowed={holdsSwitch && !own} reason={why}
              onClick={() => decideResume(r, false)}>Reject…</GateButton>
          </span>
        );
      },
    },
  ];

  const qaCols: Col<any>[] = [
    { key: "deal", header: "Deal", nowrap: true,
      render: (r) => <SubjectLink type="Application" id={r.applicationReference} title="Open the Deal Workspace" />,
      value: (r) => String(r.applicationReference) },
    { key: "decision", header: "Decision", nowrap: true, value: (r) => `#${r.decisionId}` },
    { key: "outcome", header: "Outcome", nowrap: true, render: (r) => <StatusChip status={r.outcome} />, value: (r) => String(r.outcome) },
    { key: "policy", header: "Policy", value: (r) => `${r.packCode} v${r.packVersion}${r.schemeCode ? ` · ${r.schemeCode}` : ""}` },
    { key: "basis", header: "Why sampled", value: (r) => String(r.sampleBasis ?? "") },
    {
      key: "_act", header: "", sortable: false, filterable: false, csv: false,
      render: (r) => {
        const why = holdsQa ? null : "Only a credit officer or the Head of Credit reviews automated decisions";
        return (
          <span className="row gap-6">
            <GateButton size="sm" busy={busy} allowed={holdsQa} reason={why} onClick={() => review(r, "CONFIRM")}>Confirm…</GateButton>
            <GateButton size="sm" kind="danger" busy={busy} allowed={holdsQa} reason={why} onClick={() => review(r, "FLAG")}>Flag…</GateButton>
          </span>
        );
      },
    },
  ];

  const outcomeRows: OutcomeRow[] = useMemo(() => {
    const out: OutcomeRow[] = [];
    for (const s of schemes) {
      out.push({ key: `${s.scheme}`, scheme: String(s.scheme), period: "All", volume: s.volume, autoDeclines: s.autoDeclines,
        refers: s.refers, byControl: s.referredByRegister?.count, declineRate: s.declineRate, referRate: s.referRate,
        qaFlagRate: s.qa?.flagRate, overrideRate: s.overrides, appealRate: s.appeals,
        autoApproves: s.autoApproves, approveRate: s.approveRate, approvalOverrideRate: s.approvalOverrides });
      for (const p of s.periods ?? []) {
        out.push({ key: `${s.scheme}|${p.period}`, scheme: String(s.scheme), period: String(p.period), volume: p.volume,
          autoDeclines: p.autoDeclines, refers: p.refers, byControl: p.referredByRegister?.count, declineRate: p.declineRate,
          referRate: p.referRate, overrideRate: p.overrides, appealRate: p.appeals,
          autoApproves: p.autoApproves, approveRate: p.approveRate, approvalOverrideRate: p.approvalOverrides });
      }
    }
    return out;
  }, [schemes]);
  const outcomeCols: Col<OutcomeRow>[] = [
    { key: "scheme", header: "Scheme", nowrap: true, value: (r) => r.scheme },
    { key: "period", header: "Period", nowrap: true, value: (r) => r.period ?? "" },
    { key: "volume", header: "Evaluations", value: (r) => r.volume },
    { key: "autoDeclines", header: "Automated declines", value: (r) => r.autoDeclines },
    { key: "autoApproves", header: "Automated approvals", value: (r) => (r.autoApproves == null ? "Not stated" : r.autoApproves) },
    { key: "refers", header: "Referred to people", value: (r) => r.refers },
    { key: "byControl", header: "Referred by a control", value: (r) => (r.byControl == null ? "Not stated" : r.byControl) },
    { key: "declineRate", header: "Decline rate", render: (r) => <RateText r={r.declineRate} />, value: (r) => r.declineRate?.value ?? "" },
    { key: "approveRate", header: "Approval rate", render: (r) => <RateText r={r.approveRate} />, value: (r) => r.approveRate?.value ?? "" },
    { key: "referRate", header: "Refer rate", render: (r) => <RateText r={r.referRate} />, value: (r) => r.referRate?.value ?? "" },
    { key: "approvalOverrideRate", header: "Approval override rate", render: (r) => <RateText r={r.approvalOverrideRate} />, value: (r) => r.approvalOverrideRate?.value ?? "" },
    { key: "overrideRate", header: "Override rate (declines)", render: (r) => <RateText r={r.overrideRate} />, value: (r) => r.overrideRate?.value ?? "" },
    { key: "appealRate", header: "Appeal rate", render: (r) => <RateText r={r.appealRate} />, value: (r) => r.appealRate?.value ?? "" },
    { key: "qaFlagRate", header: "QA flag rate", render: (r) => (r.period === "All" ? <RateText r={r.qaFlagRate} /> : <span className="muted">—</span>),
      value: (r) => r.qaFlagRate?.value ?? "" },
  ];

  const driftCols: Col<any>[] = [
    { key: "policy", header: "Policy", value: (r) => `${r.packCode} v${r.packVersion}` },
    { key: "scheme", header: "Scheme", nowrap: true, value: (r) => String(r.scheme ?? "") },
    { key: "status", header: "Status", nowrap: true, render: (r) => <StatusChip status={r.status} title={r.reason} />, value: (r) => String(r.status) },
    { key: "metrics", header: "Metrics", sortable: false,
      render: (r) => (r.metrics?.length
        ? <span className="stack gap-4">{r.metrics.map((m: any) => (
            <span key={m.metric}><StatusChip status={m.status} /> {m.metric}: {m.value == null ? "Not stated" : `${(m.value * 100).toFixed(1)} %`}
              {" "}({m.numerator} of {m.denominator}){m.thresholdText ? ` · ${m.thresholdText}` : ""}</span>))}
            {r.referredByRegister?.count > 0 && (
              <span className="muted">{r.referredByRegister.count} referred by a control in the window, not judged</span>)}</span>
        : <span className="muted">{r.reason ?? "—"}</span>),
      value: (r) => (r.metrics ?? []).map((m: any) => `${m.metric}:${m.status}`).join(" ") },
  ];
  const alertCols: Col<any>[] = [
    { key: "raised", header: "Raised", nowrap: true, value: (r) => String(r.createdAt ?? "").slice(0, 19).replace("T", " ") },
    { key: "policy", header: "Policy", value: (r) => `${r.packCode} v${r.packVersion}` },
    { key: "scheme", header: "Scheme", nowrap: true, value: (r) => String(r.schemeCode ?? "") },
    { key: "metric", header: "Metric", nowrap: true, value: (r) => String(r.metric ?? "") },
    { key: "observed", header: "Observed", value: (r) => (r.observed == null ? "Not stated" : `${(r.observed * 100).toFixed(1)} %`) },
    { key: "window", header: "Window end", nowrap: true, value: (r) => String(r.windowEnd ?? "").slice(0, 10) },
  ];

  const totals = mon.data?.totals;
  const qa = mon.data?.qa;
  const ed = mon.data?.earlyDelinquency;
  /** An early-delinquency cohort: the server's NOT_STATED block, or its rate with what was observed. */
  const delinquency = (b: any) => (b?.status === "NOT_STATED" || !b?.rate
    ? <span className="muted">Not stated — {b?.reason ?? "not reported"}</span>
    : <span><RateText r={b.rate} /> <span className="muted">· {b.observed} observed of {b.approvals} approvals
        {b.notBooked ? `, ${b.notBooked} not booked` : ""}{b.readingAfterWindow ? `, ${b.readingAfterWindow} read after the window` : ""}</span></span>);

  return (
    <div className="stack">
      <PageHeader lanes={["det", "human"]}
        context={
          <span className="row gap-8">
            <Field label="From"><DatePicker value={from} onChange={setFrom} ariaLabel="From" /></Field>
            <Field label="To"><DatePicker value={to} onChange={setTo} ariaLabel="To" /></Field>
            <Field label="Scheme">
              <Select value={scheme} onChange={setScheme} placeholder="All schemes" autoSingle={false} options={schemeOptions} />
            </Field>
          </span>
        } />

      <Card title="Kill switch" id="kill-switch"
        sub="One person holding CRO or Head of Credit suspends at once; resuming needs a second person."
        right={<DeterministicBadge label="DETERMINISTIC · POLICY" />}>
        <AsyncState q={control} what="the kill switch">
          {() => (
            <div className="stack">
              {suspended.length > 0
                ? <Notice kind="warn" title="Suspended">{suspended.map(scopeText).join("; ")} — deals in scope refer to people.</Notice>
                : <Notice kind="info" title="No lane is suspended">Every automated lane decides under its signed policy. If the switch
                    cannot be read, a route treats it as suspended and refers the deal to people.</Notice>}
              <div className="row gap-6">
                <GateButton kind="danger" busy={busy} allowed={holdsSwitch} reason={switchReason} onClick={() => suspend("ALL")}>
                  Suspend every lane…</GateButton>
                <GateButton kind="danger" busy={busy} allowed={holdsSwitch && packOptions.length > 0}
                  reason={switchReason ?? (packOptions.length ? null : "No policy has evaluated a deal yet")} onClick={() => suspend("PACK")}>
                  Suspend a policy…</GateButton>
                <GateButton kind="danger" busy={busy} allowed={holdsSwitch && schemeOptions.length > 0}
                  reason={switchReason ?? (schemeOptions.length ? null : "No scheme has evaluated a deal yet")} onClick={() => suspend("SCHEME")}>
                  Suspend a scheme…</GateButton>
              </div>
              <DataTable id="auto-decision-control" columns={shown(controlCols)} rows={active} rowKey={(r) => String(r.recordKey)}
                initialPageSize={10} />
              {pending.length > 0 && (
                <DataTable id="auto-decision-resume-requests" columns={shown(pendingCols)} rows={pending} rowKey={(r) => String(r.id)}
                  initialPageSize={10} />
              )}
            </div>
          )}
        </AsyncState>
      </Card>

      <Card title="QA queue" id="qa-queue" sub="Sampled automated decisions waiting for a credit officer's review.">
        <AsyncState q={queue} what="the QA queue" isEmpty={(rows: any[]) => !rows?.length}
          empty={{ title: "Nothing to review", sub: "No sampled automated decision is waiting for review." }}>
          {(rows: any[]) => (
            <DataTable id="auto-decision-qa" columns={shown(qaCols)} rows={rows} rowKey={(r) => String(r.id)} initialPageSize={10} />
          )}
        </AsyncState>
      </Card>

      <Card title="Monitoring" id="monitoring" sub={mon.data?.basis}>
        <AsyncState q={mon} what="the monitoring read">
          {() => (
            <div className="stack">
              <KeyValue items={[
                ["Evaluations", String(totals?.volume ?? 0)],
                ["Referred by a control (not counted in the rates)", <RegisterText b={mon.data?.referredByRegister ?? totals?.referredByRegister} />],
                ["Decline rate", <RateText r={totals?.declineRate} />],
                ["Approval rate", <RateText r={totals?.approveRate} />],
                ["Refer rate", <RateText r={totals?.referRate} />],
                ["Referred by a lane check before an approval (counted in the refers)", <ApprovalChecksText b={mon.data?.approvalChecks ?? totals?.approvalChecks} />],
                ["QA sampled", <RateText r={qa?.sampledShare} />],
                ["QA flag rate", <RateText r={qa?.flagRate} />],
                ["QA flag rate, automated approvals", <RateText r={mon.data?.qaByOutcome?.AUTO_APPROVE?.flagRate} />],
                ["Override rate (declines)", <ReversalText r={mon.data?.overrides} />],
                ["Override rate (approvals)", <ReversalText r={mon.data?.approvalOverrides} />],
                ["Appeal rate", <ReversalText r={mon.data?.appeals} />],
                [`Early delinquency, automated (${ed?.definition ?? ""})`, delinquency(ed?.automated)],
                ["Early delinquency, decided by people", delinquency(ed?.human)],
              ]} />
              <DataTable id="auto-decision-outcomes" columns={shown(outcomeCols)} rows={outcomeRows} rowKey={(r) => r.key} initialPageSize={25} />
            </div>
          )}
        </AsyncState>
      </Card>

      <Card title="Drift" id="drift" sub="Each scheme against its pack's driftThresholds; a breach raises an alert once per day.">
        <AsyncState q={mon} what="the drift assessment">
          {() => (
            <div className="stack">
              <DataTable id="auto-decision-drift" columns={shown(driftCols)} rows={mon.data?.drift ?? []}
                rowKey={(r) => `${r.packCode}|${r.scheme}`} initialPageSize={10} />
              <DataTable id="auto-decision-drift-alerts" columns={shown(alertCols)} rows={mon.data?.alerts ?? []}
                rowKey={(r) => String(r.id ?? r.dedupeKey)} initialPageSize={10} />
            </div>
          )}
        </AsyncState>
      </Card>
    </div>
  );
}
