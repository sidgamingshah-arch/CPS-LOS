import { useMemo, useState } from "react";
import { fmt, ratingReview } from "../api";
import { useApp } from "../app-context";
import {
  AsyncState, Button, Card, type Col, DataTable, DegradedNotice, DeterministicBadge, Field, GradeBadge, HumanBadge, Notice,
  RefusalNotice, Select, Stat, StatGrid, StatusChip, SubjectLink, Unchanged, useAction, useAsync,
} from "../ui";

/**
 * The rating-validity review queue (risk-service /api/rating-review): every rating whose validity
 * period has expired under the governed RATING_VALIDITY_POLICY gets a review that climbs
 * DUE → OVERDUE → ESCALATED. The queue never moves a grade — a review closes by a fresh rating
 * (Risk Lab) or a named human's time-boxed exception. The sweep is a SYSTEM run that a named
 * operator triggers; it only runs after confirmation and reports what it did.
 */

export const OPEN_REVIEW_STATUSES = ["DUE", "OVERDUE", "ESCALATED", "EXCEPTION_GRANTED"];

const STATUS_FILTERS = [
  { code: "OPEN", label: "Open (due, overdue, escalated, exception granted)" },
  { code: "DUE", label: "Due" },
  { code: "OVERDUE", label: "Overdue" },
  { code: "ESCALATED", label: "Escalated" },
  { code: "EXCEPTION_GRANTED", label: "Exception granted" },
  { code: "COMPLETED", label: "Completed" },
  { code: "ALL", label: "All" },
];

/** The header action of the Rating reviews tab: asks for the as-of date, then runs the sweep. */
export function useRatingReviewSweep(onDone?: () => void) {
  const ctx = useApp();
  const act = useAction();
  const [result, setResult] = useState<Record<string, any> | null>(null);
  const run = () => act.run(
    (v) => ratingReview.sweep({ asOf: String(v?.asOf ?? "").trim() || undefined }, ctx.actor),
    {
      confirm: {
        title: "Run the rating-review sweep",
        body: "Evaluates every rating of record against the governed RATING_VALIDITY_POLICY as of the date below: raises a review for each expired rating, ages open reviews through OVERDUE and ESCALATED, and expires elapsed exceptions. It never moves a grade. The run is stamped SYSTEM and names you as the operator who triggered it.",
        confirmLabel: "Run sweep",
        fields: [{ name: "asOf", label: "As of", kind: "date", hint: "Blank evaluates as of today." }],
      },
      success: (r: any) => (r?.skipped ? "Sweep skipped — no active rating-validity policy" : `Sweep done · ${r?.raised ?? 0} raised · ${r?.escalated ?? 0} escalated`),
      onDone: (r: any) => { setResult(r); onDone?.(); },
    });
  return { run, busy: act.busy, refusal: act.refusal, result };
}

export function SweepResult({ r }: { r: Record<string, any> }) {
  if (r.skipped) {
    return (
      <Notice kind="warn" title={<StatusChip status="NOT_CONFIGURED" label="NOT CONFIGURED · SKIPPED" />}>
        {String(r.reason ?? "No active rating-validity policy resolved — the sweep raised nothing and defaulted nothing.")}
      </Notice>
    );
  }
  const n = (k: string) => (r[k] == null ? "—" : String(r[k]));
  const counts: [string, string][] = [
    ["Scanned", "scanned"], ["Raised", "raised"], ["Raised beyond due", "raisedBeyondDue"], ["Refreshed", "refreshed"],
    ["Marked overdue", "markedOverdue"], ["Escalated", "escalated"], ["Auto-completed", "autoCompleted"],
    ["Withdrawn", "withdrawn"], ["Deferred", "deferred"], ["Exceptions expired", "exceptionsExpired"],
    ["Not due", "notDue"], ["No rule matched", "noRuleMatched"], ["No anchor", "noAnchor"],
  ];
  return (
    <Notice kind="info" lane="det" laneLabel="SWEEP · DETERMINISTIC"
      title={<>Sweep as of {fmt.date(r.asOf)} · policy {String(r.policyMaster ?? "—")} v{String(r.policyVersion ?? "—")} · triggered by {String(r.triggeredBy ?? "—")}</>}>
      <StatGrid>
        {counts.map(([label, k]) => <Stat key={k} label={label} value={n(k)} />)}
      </StatGrid>
    </Notice>
  );
}

/**
 * What RATING_VALIDITY_POLICY resolves to right now. `configured === false` is the SKIP case: the
 * sweep raises nothing and no validity period is invented in code, so it reads NOT CONFIGURED.
 */
function PolicyPosture({ reloadKey }: { reloadKey?: unknown }) {
  const p = useAsync(() => ratingReview.policy(), [reloadKey]);
  if (p.error) return <DegradedNotice source="The rating-validity policy" error={p.error}>its posture is not shown</DegradedNotice>;
  const v = p.data;
  if (!v) return null;
  if (v.configured === false) {
    return (
      <Notice kind="warn" title={<StatusChip status="NOT_CONFIGURED" label="NOT CONFIGURED · SKIPPED" />}>
        {String(v.note ?? "No active rating-validity policy resolves — a sweep raises nothing and defaults nothing.")}
      </Notice>
    );
  }
  return (
    <div className="row small">
      <StatusChip status="ACTIVE" label="POLICY CONFIGURED" />
      <span>
        {String(v.masterType ?? "RATING_VALIDITY_POLICY")} · {String(v.policyKey ?? "—")} v{String(v.version ?? "—")}
        {v.jurisdiction ? ` · ${v.jurisdiction}` : ""} · {(v.rules ?? []).length} rule(s)
        {v.maxExceptionDays != null ? ` · a deferral is capped at ${v.maxExceptionDays} days, ${v.maxExceptions ?? "—"} per review` : ""}
      </span>
    </div>
  );
}

export function RatingReviewQueue({ reloadKey, sweep }: { reloadKey?: unknown; sweep?: { refusal: string | null; result: Record<string, any> | null } }) {
  const ctx = useApp();
  const act = useAction();
  const [status, setStatus] = useState("OPEN");
  const serverStatus = status === "OPEN" || status === "ALL" ? undefined : status;
  const q = useAsync(() => ratingReview.list({ status: serverStatus }), [serverStatus, reloadKey]);
  const rows = useMemo(() => {
    const all = q.data ?? [];
    return status === "OPEN" ? all.filter((r: any) => OPEN_REVIEW_STATUSES.includes(r.status)) : all;
  }, [q.data, status]);

  const grant = (r: any) => act.run(
    (v) => ratingReview.grantException(r.id, { reason: String(v!.reason).trim(), deferUntil: String(v!.deferUntil) }, ctx.actor),
    {
      confirm: {
        title: `Grant a review exception · ${r.applicationReference}`,
        body: <>Defers the review of rating #{r.ratingId} to a date you choose. The grade of record is unchanged.
          {r.exceptionCapDays ? <> The policy caps a deferral at {r.exceptionCapDays} days; {r.exceptionLimit ?? "—"} deferral(s) are allowed and {r.exceptionCount ?? 0} used.</> : null}
          {" "}The rating&apos;s own confirmer cannot grant it.</>,
        confirmLabel: "Grant exception",
        fields: [
          { name: "reason", label: "Reason", kind: "textarea", required: true },
          { name: "deferUntil", label: "Defer until", kind: "date", required: true },
        ],
      },
      success: (x: any) => `Review deferred until ${fmt.date(x?.exceptionUntil)}`,
      reload: q.reload,
      conflict: (m) => m,
    });
  const complete = (r: any) => act.run(
    (v) => ratingReview.complete(r.id, String(v!.note).trim(), ctx.actor),
    {
      confirm: {
        title: `Complete the review · ${r.applicationReference}`,
        body: <>Closes the review of rating #{r.ratingId}. A fresh rating in Risk Lab is the usual way a review closes; it also completes automatically.</>,
        confirmLabel: "Complete review",
        fields: [{ name: "note", label: "What closed the review", kind: "textarea", required: true }],
      },
      success: "Review completed",
      reload: q.reload,
      conflict: (m) => m,
    });

  const cols: Col<any>[] = [
    { key: "applicationReference", header: "Deal", nowrap: true,
      render: (r) => <SubjectLink type="RatingReview" id={r.id} deal={r.applicationReference} label={r.applicationReference}
        title="Open the rating in Risk Lab" />,
      value: (r) => r.applicationReference ?? "" },
    { key: "counterpartyRef", header: "Counterparty", nowrap: true,
      render: (r) => (r.counterpartyRef ? <SubjectLink type="Counterparty" id={r.counterpartyRef} /> : "—"), value: (r) => r.counterpartyRef ?? "" },
    { key: "segment", header: "Segment", render: (r) => r.segment ?? "—" },
    { key: "gradeSnapshot", header: "Grade (rating reviewed)", nowrap: true,
      render: (r) => <><GradeBadge grade={r.gradeSnapshot} /> <span className="muted small">#{r.ratingId}</span></>, value: (r) => r.gradeSnapshot ?? "" },
    { key: "pdSnapshot", header: "PD", align: "right", render: (r) => fmt.pct(r.pdSnapshot, 2), value: (r) => r.pdSnapshot ?? 0 },
    { key: "dueDate", header: "Due", nowrap: true, render: (r) => fmt.date(r.dueDate), value: (r) => r.dueDate ?? "" },
    { key: "status", header: "Rung", render: (r) => <StatusChip status={r.status} />, value: (r) => r.status ?? "" },
    { key: "exception", header: "Exceptions", render: (r) => (
      <div className="small">
        <div>{r.exceptionCount ?? 0} of {r.exceptionLimit ?? "—"}</div>
        {r.exceptionUntil && <div className="muted">until {fmt.date(r.exceptionUntil)} · {r.exceptionGrantedBy ?? "—"}</div>}
        {r.exceptionExpiredOn && <div className="muted">expired {fmt.date(r.exceptionExpiredOn)}</div>}
      </div>
    ), value: (r) => r.exceptionCount ?? 0 },
    { key: "policy", header: "Policy", render: (r) => (
      <span className="small">{r.policyMasterKey ?? "—"} v{r.policyMasterVersion ?? "—"}{r.policyRuleId ? ` · ${r.policyRuleId}` : ""}</span>
    ), value: (r) => r.policyRuleId ?? "" },
    { key: "completedBy", header: "Closed by", render: (r) => (r.completedBy
      ? <span className="small" title={r.completionNote ?? undefined}>{r.completedBy} · {fmt.date(r.completedAt)}</span> : "—"),
      value: (r) => r.completedBy ?? "" },
    { key: "actions", header: "Actions", sortable: false, filterable: false, csv: false, render: (r) => {
      if (!OPEN_REVIEW_STATUSES.includes(r.status)) return <span className="muted">—</span>;
      const canDefer = r.status !== "EXCEPTION_GRANTED" && (r.exceptionLimit == null || (r.exceptionCount ?? 0) < r.exceptionLimit);
      return (
        <div className="row nowrap">
          {canDefer && <Button kind="subtle" size="sm" onClick={() => grant(r)} busy={act.busy}>Grant exception…</Button>}
          <Button kind="subtle" size="sm" onClick={() => complete(r)} busy={act.busy}>Complete…</Button>
        </div>
      );
    } },
  ];

  return (
    <Card title="Rating reviews" sub="Ratings whose validity expired under RATING_VALIDITY_POLICY. A review closes by a fresh rating in Risk Lab or a time-boxed exception by a named human."
      right={<div className="row"><DeterministicBadge label="VALIDITY · DETERMINISTIC" /><HumanBadge label="NAMED HUMAN DECIDES" /></div>}>
      <div className="stack">
        {sweep?.refusal && <RefusalNotice message={sweep.refusal} />}
        {act.refusal && <RefusalNotice message={act.refusal} rule="GRANTER ≠ RATING CONFIRMER" />}
        {sweep?.result && <SweepResult r={sweep.result} />}
        <PolicyPosture reloadKey={reloadKey} />
        <div className="row small">
          <Unchanged label="OF RECORD · UNCHANGED" />
          <span className="muted">Raising, escalating or deferring a review never moves the grade of record.</span>
        </div>
        <div className="form-grid">
          <Field label="Status">
            <Select value={status} onChange={setStatus} options={STATUS_FILTERS} autoSingle={false} />
          </Field>
        </div>
        <AsyncState q={q} what="rating reviews" isEmpty={() => rows.length === 0}
          empty={{ title: status === "OPEN" ? "No open rating reviews" : "No rating reviews in this status",
            sub: "Run the sweep from the page header to evaluate rating validity as of a date." }}>
          {() => (
            <DataTable id="rating-review-queue" columns={cols} rows={rows} rowKey={(r) => String(r.id)}
              initialSort={{ key: "dueDate", dir: "asc" }} />
          )}
        </AsyncState>
      </div>
    </Card>
  );
}
