/**
 * The `sources` of a commentary entry, read for a human (contract §8A). They are structured
 * provenance, not a citation list: the figures the drafter grounded on (ratios with their units, PD /
 * RAROC / hurdle as %, the grade as a badge, money in the deal currency) and, on an AI CAM section,
 * the module's own metadata as ONE sentence —
 *   "Drafted by AI CAM (offline) · 9 figures cited: 6 quoted, 3 derived, 0 unattributed"
 * — with the run / CAM / section UUIDs as short ids inside a collapsed "Technical detail" disclosure.
 * Every key is still readable: anything this file does not name goes through ValueView under its
 * humanised key. Never JSON.
 */
import type { ReactNode } from "react";
import { fmt } from "../api";
import { GradeBadge, ValueView, formatScalar, humanize, humanizeKey, isOpaqueId, shortId } from "../ui";
import { Readout } from "./readout";
import { RatioTable } from "./ratio-format";

const isObj = (v: unknown): v is Record<string, any> => v != null && typeof v === "object" && !Array.isArray(v);

/** Every AI CAM provenance key AiCamMemoService writes onto a section's sources. */
const MODULE_KEYS = new Set([
  "module", "moduleRunId", "moduleCamId", "moduleCamSectionId", "modulePart", "moduleHeadSource", "moduleHeadBy",
  "moduleCitationSummary", "moduleUntraceableCount", "moduleRecord", "cpsSlot",
]);
/** The built-in fallback's own markers (CommentaryService). */
const FALLBACK_KEYS = new Set(["fallback", "fallbackFor", "fallbackReason"]);

const LABEL: Record<string, string> = {
  grade: "Grade of record", pd: "PD", raroc: "RAROC", hurdleRaroc: "Hurdle RAROC", segment: "Segment",
  jurisdiction: "Jurisdiction", counterpartyName: "Counterparty", facilityCount: "Facilities",
  collateralCount: "Collaterals", totalCollateralCover: "Total collateral cover", reviewer_hint: "Reviewer hint",
  llm_model: "Drafted by model", ratios: "Ratios",
};
const PCT = new Set(["pd", "lgd", "raroc", "hurdleRaroc"]);
const MONEY = new Set(["totalCollateralCover", "ead", "exposure", "requestedAmount"]);

function value(k: string, v: unknown, ccy?: string): ReactNode {
  if (v === null || v === undefined || v === "") return <span className="muted">—</span>;
  if (typeof v === "number") {
    if (PCT.has(k)) return <span className="num">{fmt.pct(v, 2)}</span>;
    if (MONEY.has(k)) return <span className="num" title={fmt.moneyFull(v, ccy ?? "").trim()}>{fmt.money(v, ccy)}</span>;
    return <span className="num">{formatScalar(v, k)}</span>;
  }
  if (k === "grade" && typeof v === "string") return <GradeBadge grade={v} />;
  if (typeof v === "string" && /^[A-Z][A-Z_]+$/.test(v) && (k === "segment" || k === "fallbackReason")) {
    return <span title={v}>{humanize(v)}</span>;
  }
  return <ValueView value={v} k={k} />;
}

/** "PART II: CREDIT ASSESSMENT AND DUE DILIGENCE" → "Part II: Credit assessment and due diligence". */
function partLabel(p: string): string {
  const m = /^PART\s+([IVXLC\d]+)\s*:\s*(.*)$/i.exec(p.trim());
  if (!m) return p;
  const rest = m[2].toLowerCase();
  return `Part ${m[1].toUpperCase()}: ${rest.charAt(0).toUpperCase()}${rest.slice(1)}`;
}

/** The AI CAM metadata as one sentence. */
export function aiCamSentence(s: Record<string, any>): string {
  const rec = s.moduleRecord;
  const offline = isObj(rec) && rec.drafted_offline === true;
  const bits: string[] = [`Drafted by AI CAM${offline ? " (offline)" : isObj(rec) && rec.drafted_offline === false ? " (model-drafted)" : ""}`];
  const cs = s.moduleCitationSummary;
  if (isObj(cs)) {
    const n = (k: string) => Number(cs[k] ?? 0);
    const parts = [`${n("quoted")} quoted`, `${n("derived")} derived`, `${n("unattributed")} unattributed`];
    if (n("external_only") > 0) parts.push(`${n("external_only")} external-only`);
    if (n("ambiguous") > 0) parts.push(`${n("ambiguous")} ambiguous`);
    bits.push(`${n("figures")} figure${n("figures") === 1 ? "" : "s"} cited: ${parts.join(", ")}`);
  }
  if (Number(s.moduleUntraceableCount) > 0) {
    bits.push(`${s.moduleUntraceableCount} untraceable figure${Number(s.moduleUntraceableCount) === 1 ? "" : "s"}`);
  }
  if (rec === "MISSING") bits.push("no CPS record for this section");
  return bits.join(" · ");
}

/** The collapsed technical detail behind the sentence: every AI CAM key, ids short with the full value in a title. */
function ModuleDetail({ s }: { s: Record<string, any> }) {
  const id = (v: unknown) => (typeof v === "string" && v
    ? <span className="mono" title={v}>{isOpaqueId(v) ? shortId(v) : v}</span>
    : <span className="muted">—</span>);
  const items: Array<[ReactNode, ReactNode]> = [];
  if (s.module != null) items.push(["Module", String(s.module) === "ai-cam" ? "AI CAM" : formatScalar(s.module)]);
  if ("moduleRunId" in s) items.push(["Module run", id(s.moduleRunId)]);
  if ("moduleCamId" in s) items.push(["Module CAM", id(s.moduleCamId)]);
  if ("moduleCamSectionId" in s) items.push(["Module CAM section", id(s.moduleCamSectionId)]);
  if ("modulePart" in s) items.push(["Part", s.modulePart ? partLabel(String(s.modulePart)) : <span className="muted">—</span>]);
  if ("moduleHeadSource" in s || "moduleHeadBy" in s) {
    items.push(["Section head", <>{formatScalar(s.moduleHeadSource)}{s.moduleHeadBy ? <> by <span className="ref">{String(s.moduleHeadBy)}</span></> : null}</>]);
  }
  if ("cpsSlot" in s) items.push(["CPS section", s.cpsSlot ? <span title={String(s.cpsSlot)}>{humanize(String(s.cpsSlot))}</span> : <span className="muted">none (AI CAM only)</span>]);
  if ("moduleUntraceableCount" in s) items.push(["Untraceable figures", formatScalar(s.moduleUntraceableCount)]);
  if (isObj(s.moduleCitationSummary)) {
    items.push(["Citation summary", <span className="chip-row">{Object.entries(s.moduleCitationSummary).map(([k, v]) => (
      <span key={k} className="badge neutral" title={k}>{humanizeKey(k)} · {formatScalar(v)}</span>))}</span>]);
  }
  if ("moduleRecord" in s) {
    items.push(["CPS record", isObj(s.moduleRecord)
      ? <ValueView value={Object.fromEntries(Object.entries(s.moduleRecord).map(([k, v]) => [k === "drafted_offline" ? "draftedOffline" : k, v]))} compact />
      : s.moduleRecord === "MISSING" ? "missing" : <ValueView value={s.moduleRecord} />]);
  }
  return <Readout keyPrefix="aicam-src" items={items} />;
}

/** A commentary entry's sources, rendered for a reviewer. */
export function CommentarySources({ sources, ccy, empty }: { sources: unknown; ccy?: string; empty?: ReactNode }) {
  if (!isObj(sources)) {
    if (Array.isArray(sources) && sources.length) return <ValueView value={sources} />;
    if (typeof sources === "string" && sources) return <ValueView value={sources} />;
    return <div className="muted small">{empty ?? "No sources cited."}</div>;
  }
  const s = sources;
  const entries = Object.entries(s).filter(([, v]) => v !== undefined);
  if (entries.length === 0) return <div className="muted small">{empty ?? "No sources cited."}</div>;
  const isModule = s.module === "ai-cam" || entries.some(([k]) => k.startsWith("module"));
  const isFallback = s.fallback === true;
  const rest = entries.filter(([k]) => !(isModule && MODULE_KEYS.has(k)) && !(isFallback && FALLBACK_KEYS.has(k)) && k !== "ratios");
  return (
    <div className="stack gap-6">
      {isModule && (
        <div className="small">
          {aiCamSentence(s)}
          {s.modulePart ? <span className="muted"> · {partLabel(String(s.modulePart))}</span> : null}
          <details className="mt-4">
            <summary className="small muted">Technical detail</summary>
            <ModuleDetail s={s} />
          </details>
        </div>
      )}
      {isFallback && (
        <div className="small">
          Built-in draft{s.fallbackFor ? ` standing in for ${s.fallbackFor === "ai-cam" ? "AI CAM" : formatScalar(s.fallbackFor)}` : ""}
          {s.fallbackReason ? <> — <span title={String(s.fallbackReason)}>{humanize(String(s.fallbackReason)).toLowerCase()}</span></> : null}.
        </div>
      )}
      {rest.length > 0 && (
        <Readout keyPrefix="src" items={rest.map(([k, v]): [ReactNode, ReactNode] => [<span title={k}>{LABEL[k] ?? humanizeKey(k)}</span>, value(k, v, ccy)])} />
      )}
      {"ratios" in s && (
        <div>
          <div className="small muted">Ratios</div>
          <RatioTable id="commentary-source-ratios" ratios={s.ratios} />
        </div>
      )}
    </div>
  );
}
