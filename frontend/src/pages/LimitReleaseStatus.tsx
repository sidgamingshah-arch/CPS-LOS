/**
 * The real limit-release posture of a deal, from limit-service's release-status read
 * (GET /limits/api/limits/by-application/{ref}/release-status).
 *
 * Whether a release gates utilisation is decided when the tree is BUILT: only with the limit pack's
 * `release_required_for_utilisation` on are the nodes built SANCTIONED (utilisation refused until a
 * named human releases them, SANCTIONED → ACTIVE). With it off — the default — every node is built
 * ACTIVE and already passes utilisation validation, so a CAD limit release is a record for the audit
 * trail, not what makes the line usable. This module says which of those is true for THIS deal, and
 * never claims more than the read states: the read names the releasers and, from limit-service with releasedAt, the latest release time.
 * Read-only; it never flips the flag (an owner decision).
 */
import { type ReactNode } from "react";
import { fmt, limits, type LimitReleaseStatus } from "../api";
import { DeterministicBadge, KeyValue, Notice, StatusChip, useAsync, type AsyncResult } from "../ui";

export type ReleasePosture =
  /** The read failed: nothing can be said about the gate. */
  | "UNKNOWN"
  /** No limit tree is built for the deal yet. */
  | "NO_TREE"
  /** Built SANCTIONED: some node still awaits its release; utilisation of it is refused. */
  | "REQUIRED_AWAITING"
  /** Built SANCTIONED and every such node has been released. */
  | "REQUIRED_RELEASED"
  /** Built ACTIVE (release_required_for_utilisation off): utilisation is not gated by a release. */
  | "NOT_REQUIRED";

export function releasePosture(rs: LimitReleaseStatus | null | undefined, failed?: boolean): ReleasePosture {
  if (failed || !rs) return "UNKNOWN";
  if (!rs.totalNodes) return "NO_TREE";
  if (rs.releaseRequiredNodes > 0) return rs.awaitingRelease > 0 ? "REQUIRED_AWAITING" : "REQUIRED_RELEASED";
  return "NOT_REQUIRED";
}

/** True when a release is what makes the line usable for this deal (the tree was built SANCTIONED). */
export const releaseGatesUtilisation = (p: ReleasePosture) => p === "REQUIRED_AWAITING" || p === "REQUIRED_RELEASED";

export function useReleaseStatus(reference: string | null | undefined, deps: any[] = []): AsyncResult<LimitReleaseStatus | null> {
  return useAsync<LimitReleaseStatus | null>(
    () => (reference ? limits.releaseStatus(reference) : Promise.resolve(null)), [reference, ...deps]);
}

const nodes = (n: number) => `${n} node${n === 1 ? "" : "s"}`;

/** The posture as a chip (StatusChip; the tone is the posture's, stated at each call). */
export function ReleasePostureChip({ rs, failed }: { rs: LimitReleaseStatus | null | undefined; failed?: boolean }) {
  const p = releasePosture(rs, failed);
  switch (p) {
    case "UNKNOWN": return <StatusChip status="UNKNOWN" label="RELEASE POSTURE UNKNOWN" />;
    case "NO_TREE": return <StatusChip status="NOT_APPLICABLE" label="NO LIMIT TREE YET" />;
    // tone override: SANCTIONED nodes are blocked for utilisation until released
    case "REQUIRED_AWAITING": return <StatusChip status="SANCTIONED" tone="warn" label={`AWAITING RELEASE · ${rs!.awaitingRelease} OF ${rs!.totalNodes} SANCTIONED`} />;
    case "REQUIRED_RELEASED": return <StatusChip status="RELEASED" label="RELEASED · UTILISATION OPEN" />;
    // tone override: not gated is a posture, not a failure — neutral, never "ok"
    case "NOT_REQUIRED": return <StatusChip status="NOT_REQUIRED" tone="neutral" label="RELEASE NOT REQUIRED · BUILT ACTIVE" />;
  }
}

/** One sentence on what the release means for this deal's utilisation — the dialog's claim. */
export function releaseMeaning(rs: LimitReleaseStatus | null | undefined, failed?: boolean, error?: string | null): string {
  const p = releasePosture(rs, failed);
  switch (p) {
    case "UNKNOWN":
      return failed
        ? `The release posture could not be read from limit-service${error ? ` (${error})` : ""}, so this screen cannot say whether utilisation is gated by the release.`
        : "The release posture has not been read from limit-service yet, so this screen cannot say whether utilisation is gated by the release.";
    case "NO_TREE":
      return "No limit tree is built for this deal yet. Whether a line needs a release before it can be used is fixed when the tree is built, by the limit pack's release_required_for_utilisation; the release is recorded for the audit trail either way.";
    case "REQUIRED_AWAITING":
      return `Release is required for this deal: its limit tree was built SANCTIONED (release_required_for_utilisation on), and ${rs!.awaitingRelease} of ${nodes(rs!.totalNodes)} cannot be utilised until they are released. The release is what makes the line usable.`;
    case "REQUIRED_RELEASED":
      return `Release was required for this deal and every SANCTIONED node has been released${rs!.releasedBy.length ? ` (by ${rs!.releasedBy.join(", ")})` : ""}; the line is open for utilisation.`;
    case "NOT_REQUIRED":
      return `Release is recorded for the audit trail. Utilisation is not gated by it under the current limit pack: release_required_for_utilisation was off when this deal's tree was built, so its ${nodes(rs!.totalNodes)} ${rs!.totalNodes === 1 ? "was" : "were"} built ACTIVE and already pass utilisation validation.`;
  }
}

/** Node counts by status, as chips (SANCTIONED / ACTIVE / FROZEN / CLOSED). */
export function NodeStatusCounts({ byStatus }: { byStatus: Record<string, number> }) {
  const entries = Object.entries(byStatus ?? {});
  if (entries.length === 0) return <span className="muted">—</span>;
  return (
    <span className="row gap-6">
      {entries.map(([s, n]) => (
        // tone override: a SANCTIONED node awaits its release (not in the shared vocabulary)
        <StatusChip key={s} status={s} tone={s === "SANCTIONED" ? "warn" : undefined} label={`${s.replace(/_/g, " ")} · ${n}`} />
      ))}
    </span>
  );
}

/** The release-status facts as KeyValue rows: posture, nodes by status, released by / at. */
export function releaseRows(rs: LimitReleaseStatus): Array<[ReactNode, ReactNode]> {
  const required = rs.releaseRequiredNodes > 0;
  return [
    ["Limit nodes", <NodeStatusCounts byStatus={rs.byStatus} />],
    ["Release required", required ? `Yes · ${rs.releaseRequiredNodes} of ${nodes(rs.totalNodes)} built SANCTIONED` : "No · built ACTIVE"],
    ...(required ? [["Awaiting release", rs.awaitingRelease > 0 ? nodes(rs.awaitingRelease) : "none"] as [ReactNode, ReactNode]] : []),
    ["Released by", rs.releasedBy.length ? rs.releasedBy.join(", ") : <span className="muted">{required ? "not released yet" : "no release recorded (none needed)"}</span>],
    // The read carries no timestamp: say so rather than leave a blank that reads as "never".
    ["Released at", rs.releasedAt === undefined ? <span className="muted">not stated by the release-status read</span> : rs.releasedAt ? fmt.dateTime(rs.releasedAt) : <span className="muted">{required ? "not released yet" : "no node release (none needed)"}</span>],
  ];
}

/**
 * The release status of one deal as a block: chip + the meaning sentence + the facts. Used by CAD,
 * Limits and Disbursement so all three state the same posture from the same read.
 */
export function ReleaseStatusBlock({ reference, q, compact }: {
  reference: string; q: AsyncResult<LimitReleaseStatus | null>; compact?: boolean;
}) {
  if (q.loading && !q.data) return <span className="badge neutral nowrap">RELEASE STATUS …</span>;
  const failed = !!q.error;
  const rs = q.data;
  const p = releasePosture(rs, failed);
  return (
    <div className="stack" data-release-posture={p}>
      <div className="row gap-6">
        <DeterministicBadge label={`LIMIT RELEASE · ${reference}`} />
        <ReleasePostureChip rs={rs} failed={failed} />
      </div>
      <Notice kind={p === "REQUIRED_AWAITING" || p === "UNKNOWN" ? "warn" : "info"}>{releaseMeaning(rs, failed, q.error)}</Notice>
      {!compact && rs && rs.totalNodes > 0 && <KeyValue keyPrefix={`release-${reference}`} items={releaseRows(rs)} />}
    </div>
  );
}
