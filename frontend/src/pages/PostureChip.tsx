import { governance } from "../api";
import { useAsync } from "../ui";

/**
 * Identity-cluster chip showing the RBAC directory-outage posture (G7) — fail-open vs fail-closed.
 * A posture is a NEUTRAL fact, not a governance lane: it is a status Badge (info / warn), never a
 * HumanBadge or DeterministicBadge, and it sits beside "Signed in as", not in the AI / Human /
 * Deterministic triad. It reports decision-service's posture only (a platform-wide aggregate is
 * a deferred backend item), and the title says so.
 */
export default function PostureChip() {
  // ui-contract: allow optional-read — a missing posture simply hides the chip
  const { data } = useAsync(() => governance.posture("decision").catch(() => null), []);
  // The shipped, normal posture (fail-closed) needs no chip on every user's screen; only a fail-open
  // posture — a directory outage would ALLOW actions — is worth a warning beside "Signed in as".
  if (!data || data.failClosed) return null;
  return (
    <span className={`badge nowrap posture-chip ${data.failClosed ? "info" : "warn"}`}
      title={`RBAC directory-outage posture reported by ${data.service || "decision-service"}: `
        + (data.failClosed ? "fail-closed — a directory outage DENIES actions" : "fail-open — a directory outage ALLOWS actions")}>
      {data.failClosed ? "RBAC · FAIL-CLOSED" : "RBAC · FAIL-OPEN"}
    </span>
  );
}
