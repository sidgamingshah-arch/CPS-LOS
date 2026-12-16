/**
 * Credit-proposal citations, read for a human (contract §8A). A proposal's `citations` map names the
 * platform read each section quoted ("rating" → "risk-service GET /api/risk/HLX-…/rating"): the label
 * says WHAT was read ("Rating of record"), and the detail names the service with the exact endpoint as
 * small mono text beside it (visible, not hover-only, so an examiner can retrace the read on any device). Any other entry — the AI CAM weave {narrativeIds, memoIds, packageSha256s}, a
 * document reference, a nested object — goes through the shared normalizeCitations, which never
 * dumps JSON ("Narrative 19 · Memo 1 · Package b1225e…ef90").
 *
 * Shared by the Deal Workspace proposal card and the Credit Proposal screen, so both read the same.
 */
import type { ReactNode } from "react";
import { humanizeKey } from "../ui";
import { CitationList, normalizeCitations, type XaiCitation } from "../xai";

/** "risk-service GET /api/risk/HLX-2026-WSVUHA/rating" → service, method, path. */
const ENDPOINT_RE = /^([a-z][\w-]*-service)\s+(GET|POST|PUT|PATCH|DELETE)\s+(\/\S*)$/i;

/** The citation key the proposal generator writes → what that read IS. */
const KEY_LABEL: Record<string, string> = {
  envelope: "Deal envelope (facilities, collateral, financials)",
  rating: "Rating of record",
  capital: "Capital projection",
  pricing: "Pricing of record",
  covenants: "Covenants",
  decision: "Credit decision",
  aicamNarrative: "AI CAM narrative",
};

/** The same, from the endpoint path when the key is not one the generator is known to write. */
function labelFromPath(path: string): string | null {
  const p = path.replace(/[?#].*$/, "").replace(/\/+$/, "");
  if (/\/rating$/.test(p)) return "Rating of record";
  if (/\/capital$/.test(p)) return "Capital projection";
  if (/\/envelope$/.test(p)) return KEY_LABEL.envelope;
  if (/\/covenants$/.test(p)) return "Covenants";
  if (/^\/api\/risk\/[^/]+$/.test(p)) return "Pricing of record";
  if (/^\/api\/decisions\/[^/]+$/.test(p)) return "Credit decision";
  return null;
}

/** One proposal citation entry → a citation row. */
function citationFor(key: string, value: unknown): XaiCitation[] {
  if (typeof value === "string") {
    const m = ENDPOINT_RE.exec(value.trim());
    if (m) {
      const label = KEY_LABEL[key] ?? labelFromPath(m[3]) ?? humanizeKey(key);
      const detail: ReactNode = <span>read from {m[1]} · <span className="ref ref-wrap small">{m[2].toUpperCase()} {m[3]}</span></span>;
      return [{ source: label, labelled: true, detail }];
    }
  }
  const rows = normalizeCitations({ [key]: value });
  return KEY_LABEL[key] ? rows.map((r) => (r.labelled ? { ...r, source: KEY_LABEL[key] } : r)) : rows;
}

/** A proposal's citations map (or list) as citation rows. */
export function proposalCitations(citations: unknown): XaiCitation[] {
  if (citations == null) return [];
  if (typeof citations !== "object" || Array.isArray(citations)) return normalizeCitations(citations);
  return Object.entries(citations as Record<string, unknown>)
    .filter(([, v]) => v != null && v !== "")
    .flatMap(([k, v]) => citationFor(k, v));
}

/** The rendered list — every figure in the proposal traces to one of these reads. */
export function ProposalCitations({ citations, empty }: { citations: unknown; empty?: ReactNode }) {
  return <CitationList citations={proposalCitations(citations)} empty={empty} />;
}
