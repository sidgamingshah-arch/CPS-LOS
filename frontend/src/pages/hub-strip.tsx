/**
 * hub-strip — the stage summary strip (docs/WORKBENCH-IA-PLAN.md W2; the owner retired the five stage hub pages,
 * 2026-12-09). It sits in the case frame directly above the stage's tabs, on every framed screen of that stage, and
 * holds what the hub page held:
 *
 *   section.stage-strip[data-stage-strip=<stage>][data-expanded]
 *     COLLAPSED (the default): ONE line — the stage's status in plain words beside the Case readiness ticks
 *                              (the hub's .hub-strip), and the toggle;
 *     EXPANDED:                that line, then the stage's headline tiles and its full record fold (the hub's
 *                              HubLayout body), and the "Derived from" line.
 *
 * The figures are the stage summaries' own (pages/hub-<stage>.tsx, unchanged): each renders its HubLayout in the
 * strip variant (HubStripContext). The expanded / collapsed choice is a per-viewer preference in localStorage (every
 * access wrapped; a blocked store reads collapsed). Out of the viewer's scope (§4) the strip is the stage's status
 * only — the summary's one Notice beside the readiness ticks — and has nothing to expand.
 *
 * Not a page header (no .page-header, no h1): the routed page keeps its single PageHeader. It NEVER writes (lint
 * nba-no-write): its only controls are links, the readiness rows' disclosures and the toggle. Loaded lazily by the case
 * frame (case-frame.tsx), so the summaries are fetched on the first framed screen, not with the shell.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { useApp } from "../app-context";
import type { StageKey } from "../screens";
import {
  READINESS_LABELS, SOURCE_LABEL, STAGE_LABELS, codeLead, waitingOnFor, type ReadinessKey, type ReadinessRow,
} from "../case-rules";
import type { CaseStateResult, StageSummaryProps } from "../case-state";
import { buildViewer } from "../case-next-action";
import { useStageScope, withheldLine } from "../case-frame";
import { KeyValue, useDeal, useFocus } from "../ui";
import { HubStripContext } from "./hub-layout";
import RequestSummary from "./hub-request";
import EvidenceSummary from "./hub-evidence";
import ReviewSummary from "./hub-review";
import ReleaseSummary from "./hub-release";
import MonitoringSummary from "./hub-monitoring";
import "./hub-layout.css";

const SUMMARY: Record<StageKey, (p: StageSummaryProps) => JSX.Element | null> = {
  request: RequestSummary, evidence: EvidenceSummary, review: ReviewSummary, release: ReleaseSummary, monitoring: MonitoringSummary,
};

/** The strip's expanded / collapsed preference (identity-free UI state, like the case facts fold). */
export const STRIP_KEY = "helix.case.strip";
const readExpanded = (): boolean => { try { return localStorage.getItem(STRIP_KEY) === "open"; } catch { return false; } };
const writeExpanded = (open: boolean) => { try { localStorage.setItem(STRIP_KEY, open ? "open" : "closed"); } catch { /* best-effort */ } };

export default function StageSummaryStrip({ stage, reference, cs }: { stage: StageKey; reference: string; cs: CaseStateResult | null }) {
  const ctx = useApp();
  const viewer = useMemo(() => buildViewer(ctx), [ctx]);
  const inScope = useStageScope();
  const { deal } = useDeal();
  const [expanded, setExpanded] = useState(readExpanded);
  const label = STAGE_LABELS[stage];
  if (!cs || cs.ref !== reference) {
    return <section className="stage-strip stage-strip-loading" data-stage-strip={stage} aria-busy="true" aria-label={`${label} — reading the case`} />;
  }
  const scoped = inScope(stage);
  const Summary = SUMMARY[stage];
  const row = deal && deal.reference === reference ? deal : cs.deal;
  const readiness = <ReadinessInline cs={cs} />;
  if (!scoped) {
    // Out of scope: the status only (the summary's one Notice, §4) beside the readiness ticks; nothing to expand.
    return (
      <section className="stage-strip" data-stage-strip={stage} data-expanded="false" data-withheld="true" aria-label={`${label} — where it stands`}>
        <div className="hub-strip">
          <div className="hub-strip-cell">
            <div className="hub-strip-k">Status</div>
            <Summary reference={reference} deal={row} cs={cs} viewer={viewer} inScope={false} readiness={readiness} />
          </div>
          <div className="hub-strip-cell"><div className="hub-strip-k">Case readiness</div>{readiness}</div>
        </div>
      </section>
    );
  }
  const toggle = (
    <button type="button" className="stage-strip-toggle" aria-expanded={expanded}
      title={expanded ? "Hide the stage's figures and its full record" : `Show the ${label} figures and the full record`}
      onClick={() => { const next = !expanded; setExpanded(next); writeExpanded(next); }}>
      {expanded ? "Hide summary" : "Stage summary"}
    </button>
  );
  return (
    <section className="stage-strip" data-stage-strip={stage} data-expanded={expanded ? "true" : "false"}
      aria-label={`${label} — where it stands`}>
      <HubStripContext.Provider value={{ expanded, toggle }}>
        <Summary reference={reference} deal={row} cs={cs} viewer={viewer} inScope readiness={readiness} />
      </HubStripContext.Provider>
      {/* Where the stepper, the next action and the readiness were read from (the rules read records; the server stays
          the gate) — the records of the viewer's own scope only. */}
      {expanded && (
        <div className="small muted hub-derived" data-derived-from="">
          Derived from: {cs.state.derivedFrom.filter((x) => inScope(x.stage)).map((x) => x.text).join(" · ") || "records outside your workspace scope"}
        </div>
      )}
    </section>
  );
}

/* ------------------------------------------------------------------ Case readiness (§8) */

/** The four readiness rows as ticks on one line; each opens its reason and facts (focus row:<key> opens one). */
function ReadinessInline({ cs }: { cs: CaseStateResult }) {
  const inScope = useStageScope();
  const [open, setOpen] = useState<ReadinessKey>("" as ReadinessKey);
  const rowsRef = useRef<HTMLDivElement>(null);
  const focused = useFocus("row", (v) => { if (v in READINESS_LABELS) setOpen(v as ReadinessKey); });
  useEffect(() => {
    if (!focused || !(focused in READINESS_LABELS)) return;
    rowsRef.current?.querySelector(`[data-row="${focused}"]`)?.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [focused]);
  return (
    <div className="readiness readiness-inline" ref={rowsRef}>
      {cs.state.readiness.map((r) => <ReadinessRowView key={r.key} r={r} open={open === r.key} onToggle={() => setOpen(open === r.key ? ("" as ReadinessKey) : r.key)}
        scoped={inScope(r.stage)} waiting={waitingOnFor(r.stage, cs.state, cs.steps)} />)}
    </div>
  );
}

const READINESS_MARK: Record<string, string> = { MET: "✓", NOT_MET: "!", BLOCKED: "✕", NOT_APPLICABLE: "–", NOT_STATED: "?", LOADING: "…" };
const READINESS_TONE: Record<string, "ok" | "warn" | "bad" | "info" | "neutral"> = {
  MET: "ok", NOT_MET: "warn", BLOCKED: "bad", NOT_APPLICABLE: "neutral", NOT_STATED: "neutral", LOADING: "neutral",
};

function ReadinessRowView({ r, open, onToggle, scoped, waiting }: { r: ReadinessRow; open: boolean; onToggle: () => void; scoped: boolean; waiting: string }) {
  const word = r.state.replace(/_/g, " ");
  return (
    <div className="readiness-row" data-row={r.key} data-state={r.state} data-withheld={scoped ? undefined : "true"}>
      <details open={open} onToggle={(e) => { if ((e.currentTarget as HTMLDetailsElement).open !== open) onToggle(); }}>
        <summary>
          <span className={`readiness-mark tone-${READINESS_TONE[r.state]}`} aria-hidden="true">{READINESS_MARK[r.state] ?? "·"}</span>
          <span className="readiness-label">{r.label}</span>
          {/* the word is always there for assistive tech; on screen only a state other than MET is spelled out */}
          <span className={r.state === "MET" ? "sr-only" : `readiness-word tone-${READINESS_TONE[r.state]}`}>{word}</span>
        </summary>
        {scoped ? (
          <div className="stack">
            <div className="small">{codeLead(r.code, r.reason) ? <b>{codeLead(r.code, r.reason)}: </b> : null}{r.reason}</div>
            <div className="case-kv"><KeyValue keyPrefix={`rd-${r.key}`} items={r.facts.map((f) => [
              f.k,
              <span key={f.k}>{f.v}<span className="muted small"> · {f.source === "rule" ? "rule" : SOURCE_LABEL[f.source]}</span>{f.note ? <span className="muted small"> — {f.note}</span> : null}</span>,
            ])} /></div>
          </div>
        ) : (
          <div className="small muted">
            {r.state === "MET" || r.state === "NOT_APPLICABLE" ? "" : `Waiting on ${waiting}. `}{withheldLine(r.stage)}.
          </div>
        )}
      </details>
    </div>
  );
}
