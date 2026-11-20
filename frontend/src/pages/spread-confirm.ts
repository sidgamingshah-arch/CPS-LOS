/**
 * The Confirm-spread maker ≠ checker pre-check, shared by Financial Spreading and the Deal
 * Workspace spread card so the same act is never allowed on one screen and refused on the other.
 *
 * Mirrors OriginationService.confirmSpread: the server refuses the confirmer who entered the latest
 * spread version, who adopted the FinExtract batch behind it, or who overrode a cell on ANY period
 * of the spread. Who entered each version is read from the deal's audit trail
 * (SPREAD_VERSION_RECORDED). When that read fails the version half of the pre-check cannot be made
 * — the caller shows a DegradedNotice; the server still enforces maker ≠ checker.
 */
import { useMemo } from "react";
import { audit } from "../api";
import { sameActor } from "../authz";
import { useAsync, type AsyncResult } from "../ui";

export type SpreadVersion = { versionNo: number; source: string; maker: string; at?: string };

export const SIMULATED_SOURCE = "SIMULATED";

export type SpreadConfirmCheck = {
  /** The audit-trail read behind the version list (reload it after a spread write). */
  trail: AsyncResult<any[]>;
  /** Spread versions, newest first. */
  versions: SpreadVersion[];
  latest?: SpreadVersion;
  /** Any cell on any period holds SIMULATED demo data (never confirmable). */
  simulated: boolean;
  /** The reason Confirm is refused for this actor, or null. Server stays authoritative. */
  block: string | null;
  /** The SoD rule the block (or a server refusal) names. */
  rule: string;
};

export function useSpreadConfirmCheck(refId: string, actor: string | null | undefined, periods: any[] | null | undefined): SpreadConfirmCheck {
  const trail = useAsync<any[]>(() => audit.subject("origination", "Application", refId), [refId]);
  const versions: SpreadVersion[] = useMemo(() => (trail.data || [])
    .filter((e: any) => e?.eventType === "SPREAD_VERSION_RECORDED" && e?.detail?.versionNo != null)
    .map((e: any) => ({ versionNo: Number(e.detail.versionNo), source: String(e.detail.source ?? ""), maker: String(e.actor ?? ""), at: e.occurredAt }))
    .sort((x: SpreadVersion, y: SpreadVersion) => y.versionNo - x.versionNo), [trail.data]);
  const latest = versions[0];
  const cells: any[] = (periods || []).flatMap((p: any) => p?.lines || []);
  const simulated = cells.some((c) => c?.sourceDocument === SIMULATED_SOURCE);
  const overrode = cells.some((c) => c?.overridden && sameActor(actor, c?.overriddenBy));

  let block: string | null = null;
  let rule = "MAKER ≠ CHECKER";
  if (simulated) block = "Demo data cannot become a spread of record";
  else if (latest && sameActor(actor, latest.maker)) {
    if (latest.source === "FINEXTRACT") {
      rule = "ADOPTER ≠ CONFIRMER";
      block = `You (${actor}) adopted the FinExtract batch behind spread version ${latest.versionNo} — a different person must confirm it (SoD · ${rule})`;
    } else {
      block = `You (${actor}) entered spread version ${latest.versionNo} — a different person must confirm it (SoD · ${rule})`;
    }
  } else if (overrode) {
    block = `You (${actor}) overrode a cell on this spread — a different person must confirm it (SoD · ${rule})`;
  }
  return { trail, versions, latest, simulated, block, rule };
}
