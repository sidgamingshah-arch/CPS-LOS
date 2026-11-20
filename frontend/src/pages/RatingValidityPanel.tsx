/**
 * RatingValidityPanel — "until when is this rating valid", and the human review gate behind it.
 *
 * Reads GET /risk/api/rating-review/validity (derived on the fly from the confirmed rating's own
 * timestamps plus the RATING_VALIDITY_POLICY master; persists nothing). When no policy applies the
 * server says configured=false and the panel says NOT CONFIGURED · SKIPPED — no period is invented
 * here. Grade and PD are read-only copies of the confirmed rating: nothing on this panel moves them.
 *
 * Writes (Risk Lab only — Company Rating mounts it readOnly):
 *  - Record review complete — optional note, a named human.
 *  - Grant exception — reason required; defer days capped by the policy's maxExceptionDays (the
 *    item's own exceptionCapDays when the sweep stamped one); refused for the rating's confirmer
 *    (SoD · NOT THE RATING CONFIRMER). The server stays authoritative on both rules.
 */
import { ratingReview, fmt, type RatingValidity } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import {
  Card, DeterministicBadge, ErrorState, GateButton, GradeBadge, HumanBadge, KeyValue, LoadingState,
  Notice, RefusalNotice, StatusChip, Unchanged, useAction, useAsync,
} from "../ui";

/** Statuses on which a review is still open (a deferral or a completion is possible). */
const OPEN_REVIEW = new Set(["DUE", "OVERDUE", "ESCALATED"]);
const SOD_RULE = "NOT THE RATING CONFIRMER";

function ValidityStrip({ v }: { v: RatingValidity }) {
  // No policy applies: the policy chip says NOT CONFIGURED · SKIPPED and no period is invented.
  if (!v.configured) return null;
  if (!v.confirmed) return <StatusChip status="PENDING" label="NO CONFIRMED RATING" />;
  if (v.expired && !v.rung) {
    return <StatusChip status="EXPIRED" label={`EXPIRED${v.dueDate ? ` · ${fmt.date(v.dueDate).toUpperCase()}` : ""}`} />;
  }
  if (v.rung) return <StatusChip status={v.rung} />;
  return (
    <StatusChip status="ACTIVE" tone="ok"
      label={`VALID UNTIL ${v.dueDate ? fmt.date(v.dueDate).toUpperCase() : "—"}${v.daysToExpiry != null ? ` · ${v.daysToExpiry} DAYS` : ""}`} />
  );
}

function PolicyChip({ v }: { v: RatingValidity }) {
  if (!v.configured) return <StatusChip status="NOT_CONFIGURED" label="NOT CONFIGURED · SKIPPED" title={v.note ?? undefined} />;
  return (
    <span className="badge neutral nowrap" title={v.policyJurisdiction ? `Jurisdiction ${v.policyJurisdiction}` : undefined}>
      {v.masterType ?? "RATING_VALIDITY_POLICY"} v{v.policyVersion ?? "?"}{v.policyRuleId ? ` · rule ${v.policyRuleId}` : ""}
    </span>
  );
}

export function RatingValidityPanel({ reference, confirmer, ratingId, readOnly }: {
  reference: string;
  /** The confirmer of the rating in force, when the caller knows it (the SoD pre-check). */
  confirmer?: string | null;
  /** The id of the rating `confirmer` belongs to — the pre-check applies only when it matches. */
  ratingId?: number | null;
  readOnly?: boolean;
}) {
  const { actor } = useApp();
  const q = useAsync(() => ratingReview.validity({ reference }), [reference]);
  const v = q.data;
  const itemId = v?.reviewItemId ?? null;
  const item = useAsync(() => (itemId != null ? ratingReview.get(itemId) : Promise.resolve(null)), [itemId]);
  const { run, busy, refusal } = useAction();
  const reload = () => { q.reload(); item.reload(); };

  const right = <DeterministicBadge label="RATING VALIDITY · DETERMINISTIC" />;
  if (q.loading && !v) {
    return <Card title="Rating validity" right={right}><LoadingState label="Loading rating validity" rows={2} /></Card>;
  }
  if (q.error || !v) {
    return (
      <Card title="Rating validity" right={right}>
        <ErrorState what="rating validity" error={q.error} status={q.errorStatus} onRetry={q.reload} />
      </Card>
    );
  }

  const it = item.data;
  const status: string | undefined = it?.status ?? v.reviewStatus ?? undefined;
  const reviewOpen = !!status && OPEN_REVIEW.has(status);
  // The confirmer is only known when the caller's rating IS the rating under review.
  const knownConfirmer = confirmer && (ratingId == null || v.ratingId == null || ratingId === v.ratingId) ? confirmer : null;
  const isConfirmer = sameActor(actor, knownConfirmer);
  const capDays: number | null = it?.exceptionCapDays ?? v.maxExceptionDays ?? null;
  const limit: number | null = it?.exceptionLimit ?? null;
  const used: number = it?.exceptionCount ?? 0;
  const remaining = limit == null ? null : Math.max(0, limit - used);
  const exhausted = remaining === 0;

  return (
    <Card title="Rating validity"
      sub="Derived from the confirmed rating's own timestamps and the RATING_VALIDITY_POLICY master; nothing here moves the grade or PD."
      right={right}>
      <div className="row">
        <ValidityStrip v={v} />
        <PolicyChip v={v} />
      </div>

      {v.confirmed && (
        <div className="row mt-12">
          <span className="small muted">Confirmed grade in force</span>
          <GradeBadge grade={v.grade ?? undefined} />
          <span className="small muted">PD</span>
          <span className="num">{v.pd != null ? fmt.pct(v.pd, 2) : "—"}</span>
          <DeterministicBadge label="OF RECORD" />
          <Unchanged label="OF RECORD · UNCHANGED" />
        </div>
      )}

      <div className="mt-12">
        <KeyValue items={[
          ["Valid from", v.anchorAt ? fmt.dateTime(v.anchorAt) : "—"],
          ["Due date", v.dueDate ? fmt.date(v.dueDate) : "—"],
          ["Validity period", v.validityMonths != null ? `${v.validityMonths} months` : "—"],
          ["Grace · escalation", v.graceDays != null || v.escalationDays != null
            ? `${v.graceDays ?? "—"} days · ${v.escalationDays ?? "—"} days` : "—"],
          ["Policy note", v.note ?? "—"],
        ]} />
      </div>

      {itemId != null && (
        <div className="mt-12">
          <div className="row">
            <b>Review item #{itemId}</b>
            {status && <StatusChip status={status} />}
            {it?.exceptionUntil && <span className="small muted">deferred until {fmt.date(it.exceptionUntil)}</span>}
            {it?.completedBy && <span className="small muted">completed by {it.completedBy}{it.completedAt ? ` · ${fmt.dateTime(it.completedAt)}` : ""}</span>}
            {limit != null && (
              <span className="badge neutral nowrap">{remaining} of {limit} exception{limit === 1 ? "" : "s"} remaining</span>
            )}
          </div>
          {item.error && <Notice kind="warn">Review item #{itemId} could not be read ({item.error}).</Notice>}

          {!readOnly && reviewOpen && (
            <div className="mt-12">
              <div className="row">
                <HumanBadge label={`SoD · ${SOD_RULE}`} />
                <GateButton kind="subtle" busy={busy}
                  allowed={!!actor}
                  reason={!actor ? "Sign in to record the review" : null}
                  onClick={() => run((input) => ratingReview.complete(itemId, String(input?.note ?? "") || undefined, actor), {
                    confirm: {
                      title: `Record the review of ${reference} as complete`,
                      body: "Records that a named human actually reviewed this rating. The grade and PD of record do not move.",
                      confirmLabel: "Record review complete",
                      fields: [{ name: "note", label: "Note (optional)", kind: "textarea" }],
                    },
                    success: "Review recorded complete", reload,
                  })}>
                  Record review complete
                </GateButton>
                <GateButton kind="ghost" busy={busy}
                  allowed={!!actor && !isConfirmer && !exhausted}
                  reason={!actor ? "Sign in to grant an exception"
                    : isConfirmer ? `You (${actor}) confirmed this rating — a different person must grant the exception (SoD · ${SOD_RULE})`
                    : exhausted ? `This review has used all ${limit} exception(s) the policy allows — it must be completed`
                    : null}
                  onClick={() => run((input) => ratingReview.grantException(itemId, {
                    reason: String(input?.reason ?? ""),
                    deferDays: Number(input?.deferDays),
                  }, actor), {
                    confirm: {
                      title: `Grant a review exception on ${reference}`,
                      body: <>Defers the review; the grade and PD of record do not move.
                        {capDays != null ? ` The policy caps one deferral at ${capDays} days.` : ""}
                        {remaining != null ? ` ${remaining} of ${limit} exception(s) remaining.` : ""}</>,
                      confirmLabel: "Grant exception",
                      fields: [
                        { name: "reason", label: "Reason", kind: "textarea", required: true },
                        { name: "deferDays", label: `Defer by (days${capDays != null ? `, max ${capDays}` : ""})`, kind: "number",
                          required: true, min: 1, ...(capDays != null ? { max: capDays } : {}) },
                      ],
                    },
                    success: "Review exception granted", reload,
                  })}>
                  Grant exception
                </GateButton>
              </div>
              {knownConfirmer == null && (
                <div className="small muted mt-4">The rating&apos;s confirmer is not known to this screen — the server checks it.</div>
              )}
              {refusal && <RefusalNotice message={refusal} rule={SOD_RULE} />}
            </div>
          )}
        </div>
      )}
    </Card>
  );
}

export default RatingValidityPanel;
