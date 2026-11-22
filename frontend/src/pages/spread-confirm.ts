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

/** One recorded spread version. `confirmedBy` / `confirmedAt` are the latest SPREAD_CONFIRMED of THIS
 *  version (the checker), undefined when the trail records none — confirmation is a single pointer, so
 *  a version confirmed and then superseded keeps its checker here while `versionStatus` reads it as
 *  SUPERSEDED. */
export type SpreadVersion = { versionNo: number; source: string; maker: string; at?: string; confirmedBy?: string; confirmedAt?: string };

/**
 * A version's status for a reader, from the trail plus the spread's own `spreadConfirmed` flag (the
 * authoritative gate — an override after confirmation clears it without a SPREAD_* event on the deal):
 * the latest version is CONFIRMED only while the gate is set, CONFIRMATION CLEARED when the trail
 * confirmed it but the gate was since reset, else DRAFT; every older version is SUPERSEDED.
 */
export function versionStatus(v: SpreadVersion, latest: SpreadVersion | undefined, spreadConfirmed: boolean | null | undefined):
  "CONFIRMED" | "CONFIRMATION CLEARED" | "DRAFT" | "SUPERSEDED" {
  if (!latest || v.versionNo !== latest.versionNo) return "SUPERSEDED";
  if (spreadConfirmed === true) return "CONFIRMED";
  return v.confirmedBy ? "CONFIRMATION CLEARED" : "DRAFT";
}

export const SIMULATED_SOURCE = "SIMULATED";

/** Format (Cf) characters — zero-width spaces / joiners, the BOM, the soft hyphen, the bidi controls: invisible,
 *  so never part of what a reader sees as the marker. The same category origination strips (SourceMarkers). */
const INVISIBLE = /\p{Cf}/gu;
/** Unicode whitespace at either end, the no-break spaces (U+00A0, U+2007, U+202F) included. */
const EDGE_SPACE = /^[\s\u00A0\u2007\u202F]+|[\s\u00A0\u2007\u202F]+$/g;

/**
 * True when a cell's sourceDocument is the SIMULATED demo marker. Mirrors origination's
 * SourceMarkers.isSimulated, the rule confirmSpread refuses on (409 SIMULATED_SPREAD): case-insensitive,
 * every invisible character removed and edge whitespace stripped — so "SIMULATED\u00A0" or
 * "SIMULATED\u200B" is the marker here exactly as it is on the server, and Confirm is never offered on a
 * spread the server will refuse. Interior visible spacing is kept ("SIMU LATED" is not the marker).
 */
export function isSimulatedSource(sourceDocument: unknown): boolean {
  if (typeof sourceDocument !== "string") return false;
  return sourceDocument.replace(INVISIBLE, "").replace(EDGE_SPACE, "").toUpperCase() === SIMULATED_SOURCE;
}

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
  const versions: SpreadVersion[] = useMemo(() => {
    const events: any[] = trail.data || [];
    // The checker of each version: the newest SPREAD_CONFIRMED naming it (detail.checker, else its actor).
    const confirmed = new Map<number, { by: string; at?: string }>();
    for (const e of events) {
      if (e?.eventType !== "SPREAD_CONFIRMED" || e?.detail?.versionNo == null) continue;
      const n = Number(e.detail.versionNo);
      const prev = confirmed.get(n);
      if (!prev || String(e.occurredAt ?? "") >= String(prev.at ?? "")) {
        confirmed.set(n, { by: String(e.detail.checker ?? e.actor ?? ""), at: e.occurredAt });
      }
    }
    return events
      .filter((e: any) => e?.eventType === "SPREAD_VERSION_RECORDED" && e?.detail?.versionNo != null)
      .map((e: any) => {
        const n = Number(e.detail.versionNo);
        const c = confirmed.get(n);
        return { versionNo: n, source: String(e.detail.source ?? ""), maker: String(e.actor ?? ""), at: e.occurredAt,
          confirmedBy: c?.by || undefined, confirmedAt: c?.at };
      })
      .sort((x: SpreadVersion, y: SpreadVersion) => y.versionNo - x.versionNo);
  }, [trail.data]);
  const latest = versions[0];
  const cells: any[] = (periods || []).flatMap((p: any) => p?.lines || []);
  const simulated = cells.some((c) => isSimulatedSource(c?.sourceDocument));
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
