/**
 * "Added after sanction" — a covenant whose `createdAt` is later than the `decidedAt` of the deal's
 * sanction of record (the latest DECIDED APPROVE / CONDITIONAL_APPROVE decision, rating-grades.tsx
 * sanctionOf). Such a covenant was not part of what the approver sanctioned; the chip says so and
 * names who added it. It does not lock or block anything (whether post-sanction covenants need a
 * fresh approval is an owner decision).
 *
 * "Changed after sanction" — a covenant that existed at the sanction (createdAt at or before its
 * decidedAt) whose `updatedAt` is later than that decidedAt, naming `updatedBy`. The covenant read
 * carries updatedAt / updatedBy only once decision-service publishes them (optional here): until it
 * does, a change cannot be dated, so only ADDITIONS are marked and changes read NOT STATED
 * (statesChanges). A row the read states with updatedAt null was never changed. Neither chip locks or
 * blocks anything.
 */
import { fmt } from "../api";
import { StatusChip } from "../ui";

export type AfterSanction = { by: string | null; at: string; sanctionAt: string; decisionId: number | null };

const t = (iso: unknown) => (typeof iso === "string" && iso ? Date.parse(iso) : NaN);

/** The covenant's post-sanction addition, or null (no sanction, no timestamps, or added before it). */
export function addedAfterSanction(cov: any, sanction: any | null): AfterSanction | null {
  if (!cov || !sanction) return null;
  const created = t(cov.createdAt);
  const decided = t(sanction.decidedAt);
  if (!Number.isFinite(created) || !Number.isFinite(decided) || created <= decided) return null;
  return { by: cov.createdBy ?? null, at: String(cov.createdAt), sanctionAt: String(sanction.decidedAt), decisionId: sanction.id ?? null };
}

/**
 * The covenant's post-sanction CHANGE, or null: no sanction, no updatedAt on the read, updated at or
 * before the sanction, or added after it (that covenant already reads ADDED AFTER SANCTION).
 */
export function changedAfterSanction(cov: any, sanction: any | null): AfterSanction | null {
  if (!cov || !sanction) return null;
  const updated = t(cov.updatedAt);
  const decided = t(sanction.decidedAt);
  if (!Number.isFinite(updated) || !Number.isFinite(decided) || updated <= decided) return null;
  if (addedAfterSanction(cov, sanction)) return null;
  return { by: cov.updatedBy ?? null, at: String(cov.updatedAt), sanctionAt: String(sanction.decidedAt), decisionId: sanction.id ?? null };
}

/** True when the covenant read states an updated-at at all (the field is present, even null, on a row). */
export function statesChanges(covs: any[] | null | undefined): boolean {
  return (covs ?? []).some((c) => c != null && typeof c === "object" && Object.prototype.hasOwnProperty.call(c, "updatedAt"));
}

/** The chip: CHANGED AFTER SANCTION, with who changed it and when, against which decision. */
export function ChangedAfterSanctionChip({ a }: { a: AfterSanction | null }) {
  if (!a) return null;
  const title = `Changed ${fmt.dateTime(a.at)}${a.by ? ` by ${a.by}` : ""} — after the sanction of record`
    + `${a.decisionId != null ? ` (decision #${a.decisionId}` : " ("}decided ${fmt.dateTime(a.sanctionAt)}).`;
  return (
    <span className="row gap-6" data-chip="changed-after-sanction">
      {/* tone override: the covenant no longer reads as the approver sanctioned it — a caution, not a failure */}
      <StatusChip status="CHANGED_AFTER_SANCTION" tone="warn" label="CHANGED AFTER SANCTION" title={title} />
      <span className="small muted">{a.by ? `by ${a.by}` : "changed by — not stated"} · {fmt.dateTime(a.at)}</span>
    </span>
  );
}

/** The chip: ADDED AFTER SANCTION, with who added it and when, against which decision. */
export function AddedAfterSanctionChip({ a, showDate = true }: {
  a: AfterSanction | null;
  /** False where the row already shows the covenant's createdAt beside the chip. */
  showDate?: boolean;
}) {
  if (!a) return null;
  const title = `Added ${fmt.dateTime(a.at)}${a.by ? ` by ${a.by}` : ""} — after the sanction of record`
    + `${a.decisionId != null ? ` (decision #${a.decisionId}` : " ("}decided ${fmt.dateTime(a.sanctionAt)}).`;
  return (
    <span className="row gap-6" data-chip="added-after-sanction">
      {/* tone override: a covenant the approver did not sanction — a caution, not a failure */}
      <StatusChip status="ADDED_AFTER_SANCTION" tone="warn" label="ADDED AFTER SANCTION" title={title} />
      <span className="small muted">{a.by ? `by ${a.by}` : "added by — not stated"}{showDate ? ` · ${fmt.dateTime(a.at)}` : ""}</span>
    </span>
  );
}
