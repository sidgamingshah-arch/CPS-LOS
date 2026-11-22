/**
 * RatingValidityPanel — "until when is this rating valid", and the human review gate behind it.
 *
 * Reads GET /risk/api/rating-review/validity (derived on the fly from the confirmed rating's own
 * timestamps plus the RATING_VALIDITY_POLICY master; persists nothing). When no policy applies the
 * server says configured=false and the panel says NOT CONFIGURED · SKIPPED — no period is invented
 * here. Grade and PD are read-only copies of the confirmed rating: nothing on this panel moves them.
 *
 * The validity read describes ONE rating — `ratingId`, the latest CONFIRMED rating — which is not
 * always the rating on screen (an override re-opens the confirmation gate, so the row on screen can
 * be a newer, unconfirmed one). The panel and the chip name the rating id and grade they apply to,
 * and flag when that differs from the rating the caller shows (`ratingId` / `grade` props).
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
  Card, DegradedNotice, DeterministicBadge, ErrorState, GateButton, GradeBadge, HumanBadge, KeyValue, LoadingState,
  NavLink, Notice, RefusalNotice, StatusChip, Unchanged, useAction, useAsync,
} from "../ui";

/** The rating the caller has on screen, to compare with the rating the validity read describes. */
export type OnScreenRating = { ratingId?: number | null; grade?: string | null; label?: string };

/**
 * Whether the validity read describes a different rating than the one on screen: a different
 * rating id, or a different grade. Null when nothing can be compared (no confirmed rating, or the
 * caller names no rating).
 */
export function validityMismatch(v: RatingValidity | null | undefined, on?: OnScreenRating | null): string | null {
  if (!v || !v.confirmed || !on) return null;
  const idDiffers = on.ratingId != null && v.ratingId != null && on.ratingId !== v.ratingId;
  const gradeDiffers = !!on.grade && !!v.grade && on.grade !== v.grade;
  if (!idDiffers && !gradeDiffers) return null;
  const theirs = `rating #${v.ratingId ?? "?"}${v.grade ? ` (grade ${v.grade})` : ""}`;
  const ours = `${on.ratingId != null ? `rating #${on.ratingId}` : "the rating"}`
    + `${on.grade ? ` (grade ${on.grade}${on.label ? `, ${on.label.toLowerCase()}` : ""})` : ""}`;
  return `This validity applies to ${theirs}, the latest confirmed rating — not ${ours} shown on this screen.`;
}

/** "RATING #1 · A" — the rating a validity read describes. */
function appliesTo(v: RatingValidity): string {
  return `RATING #${v.ratingId ?? "?"}${v.grade ? ` · ${v.grade}` : ""}`;
}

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

export function RatingValidityPanel({ reference, confirmer, ratingId, grade, gradeLabel, readOnly }: {
  reference: string;
  /** The confirmer of the rating in force, when the caller knows it (the SoD pre-check). */
  confirmer?: string | null;
  /** The id of the rating on screen (the one `confirmer` belongs to) — the SoD pre-check applies
   *  only when it matches, and an id different from the validity read's is flagged. */
  ratingId?: number | null;
  /** The grade on screen, and its state ("Proposed (pending approval)") — flagged when it differs. */
  grade?: string | null;
  gradeLabel?: string;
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
  const mismatch = validityMismatch(v, { ratingId, grade, label: gradeLabel });

  return (
    <Card title="Rating validity"
      sub="Derived from the confirmed rating's own timestamps and the RATING_VALIDITY_POLICY master; nothing here moves the grade or PD."
      right={right}>
      <div className="row">
        <ValidityStrip v={v} />
        <PolicyChip v={v} />
      </div>

      {v.confirmed && (
        <div className="row mt-12" data-validity-rating={v.ratingId ?? undefined}>
          <span className="small muted">Applies to</span>
          <span className="badge neutral nowrap">{appliesTo(v)}</span>
          <span className="small muted">Confirmed grade in force</span>
          <GradeBadge grade={v.grade ?? undefined} />
          <span className="small muted">PD</span>
          <span className="num">{v.pd != null ? fmt.pct(v.pd, 2) : "—"}</span>
          <DeterministicBadge label="OF RECORD" />
          <Unchanged label="OF RECORD · UNCHANGED" />
        </div>
      )}
      {mismatch && (
        <div className="mt-8">
          <Notice kind="warn" title="Not the rating on screen"><span data-validity-mismatch="true">{mismatch}</span></Notice>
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

/**
 * The validity chip for a deal that NAMES the rating it describes ("RATING #1 · A") and flags when
 * that is not the rating on screen. The same read and the same states as governed.tsx's
 * RatingValidityChip; a failed read degrades, never a guessed state.
 */
export function RatingValidityFor({ reference, onScreen }: { reference: string; onScreen?: OnScreenRating | null }) {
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
  const mismatch = validityMismatch(v, onScreen);
  return (
    <span className="governed-chip" data-chip="rating-validity" data-validity-rating={v.ratingId ?? undefined}>
      <DeterministicBadge label="RATING VALIDITY" />
      {v.confirmed && <span className="badge neutral nowrap">{appliesTo(v)}</span>}
      {chip}
      {/* tone override: the validity describes another rating than the one on screen */}
      {mismatch && <StatusChip status="DIFFERS" label="NOT THE RATING ON SCREEN" tone="warn" title={mismatch} />}
      <NavLink to="risklab" deal={reference} opts={{ focus: "tab:rating" }}>Risk Lab →</NavLink>
      {mismatch && <Notice kind="warn"><span data-validity-mismatch="true">{mismatch}</span></Notice>}
    </span>
  );
}

export default RatingValidityPanel;
