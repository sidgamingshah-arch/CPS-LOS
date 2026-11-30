/**
 * StageHub — the five stage hubs `#/stage-<key>/<ref>` (docs/CASE-NAV-PLAN.md §6.3; docs/NAV-REDESIGN.md §2.6; UI
 * contract §12.1, §17).
 *
 * A hub is always its own case frame (App frames a hub in both navigation modes once a deal is active): the case band
 * above it carries the borrower, the stepper (each stage's status) and the next action, and the stage's screens are the
 * tabs on the title row. The hub's body is its stage summary (pages/hub-<stage>.tsx) in the one hub layout
 * (pages/hub-layout.tsx): the headline tiles, the status in plain words beside the Case readiness ticks, and the full
 * record behind one fold. Everything is read from the shell's single case state (case-state.ts → case-rules.ts). It
 * NEVER writes: no GateButton, no useAction, no write call — its only controls are links (lint nba-no-write).
 * Out-of-scope stages are status-only (§4): the word and "Waiting on <role>", never counts or record ids.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { useApp } from "../app-context";
import { stageDef, type StageKey } from "../screens";
import { useCaseFrame } from "../case-frame-context";
import {
  READINESS_LABELS, SOURCE_LABEL, codeLead, stageInScope, waitingOnFor, type ReadinessKey, type ReadinessRow,
} from "../case-rules";
import type { CaseStateResult, StageSummaryProps } from "../case-state";
import { buildViewer } from "../case-next-action";
import { withheldLine } from "../case-frame";
import { KeyValue, LoadingState, PageHeader, RequireDeal, useFocus } from "../ui";
import RequestSummary from "./hub-request";
import EvidenceSummary from "./hub-evidence";
import ReviewSummary from "./hub-review";
import ReleaseSummary from "./hub-release";
import MonitoringSummary from "./hub-monitoring";

const SUMMARY: Record<StageKey, (p: StageSummaryProps) => JSX.Element | null> = {
  request: RequestSummary, evidence: EvidenceSummary, review: ReviewSummary, release: ReleaseSummary, monitoring: MonitoringSummary,
};


function useViewerScope() {
  const ctx = useApp();
  const viewer = useMemo(() => buildViewer(ctx), [ctx]);
  const inScope = (st: StageKey) => stageInScope(stageDef(st).tabs.map((t) => t.key), viewer.canOpen);
  return { viewer, inScope };
}

export default function StageHub({ stage }: { stage: StageKey }) {
  const ctx = useApp();
  // The stage's status is on the stepper above and its screens are the tabs beside the title: the header is the title.
  return (
    <div className="grid">
      <PageHeader lanes={["human", "det"]} context="deal" purpose={ctx.ref ? "" : undefined} />
      <RequireDeal sub="Pick a deal to see where its case stands.">{(ref, deal) => <HubBody stage={stage} reference={ref} deal={deal} />}</RequireDeal>
    </div>
  );
}

function HubBody({ stage, reference, deal }: { stage: StageKey; reference: string; deal: any }) {
  const frame = useCaseFrame();
  const cs = frame?.state ?? null;
  const { viewer, inScope } = useViewerScope();
  if (!cs || cs.ref !== reference) return <LoadingState label={`Reading the case ${reference}`} />;
  const scoped = inScope(stage);
  const Summary = SUMMARY[stage];
  const readiness = <ReadinessInline cs={cs} />;
  return (
    <div className="hub-clean" data-hub={stage}>
      <Summary reference={reference} deal={deal} cs={cs} viewer={viewer} inScope={scoped} readiness={readiness} />
      {/* Out of scope the summary is ONE status Notice (§4); the readiness ticks still say where the case stands. */}
      {!scoped && (
        <div className="hub-strip hub-strip-one">
          <div className="hub-strip-cell"><div className="hub-strip-k">Case readiness</div>{readiness}</div>
        </div>
      )}
      {/* Where the stepper, the next action and the readiness were read from (the rules read records; the server
          stays the gate) — the records of the viewer's own scope only. */}
      <div className="small muted hub-derived" data-derived-from="">
        Derived from: {cs.state.derivedFrom.filter((x) => inScope(x.stage)).map((x) => x.text).join(" · ") || "records outside your workspace scope"}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ Case readiness (§8) */

/** The four readiness rows as ticks on one line; each opens its reason and facts (focus row:<key> opens one). */
function ReadinessInline({ cs }: { cs: CaseStateResult }) {
  const { inScope } = useViewerScope();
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
