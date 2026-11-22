/**
 * "Added after sanction" — a covenant whose `createdAt` is later than the `decidedAt` of the deal's
 * sanction of record (the latest DECIDED APPROVE / CONDITIONAL_APPROVE decision, rating-grades.tsx
 * sanctionOf). Such a covenant was not part of what the approver sanctioned; the chip says so and
 * names who added it. It does not lock or block anything (whether post-sanction covenants need a
 * fresh approval is an owner decision).
 *
 * Only ADDITIONS are detectable: the covenant record carries createdAt / createdBy but no
 * updated-at, so a later change (e.g. a deactivation) cannot be dated from this read.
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
