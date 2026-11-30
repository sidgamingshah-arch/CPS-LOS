/**
 * StageHub — the five stage hubs `#/stage-<key>/<ref>` (docs/CASE-NAV-PLAN.md §6.3; UI contract §12.1, §17).
 *
 * A hub is always its own case frame (App frames a hub in both navigation modes once a deal is active).
 * Its body, decision content first:
 *   main  the stage summary (pages/hub-<stage>.tsx, filled by the Wave B units) and "In this stage" — one
 *         panel per screen of the stage with its purpose, a one-line status from the facts and "Open →";
 *   side  the Next-action card and the Case readiness card (this stage's row expanded; focus row:<key>).
 * Everything is read from the shell's single case state (case-state.ts → case-rules.ts). It NEVER writes:
 * no GateButton, no useAction, no write call — its only controls are links (lint nba-no-write).
 * Out-of-scope stages are status-only (§4): the word and "Waiting on <role>", never counts or record ids.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { useApp } from "../app-context";
import { screenMeta, stageDef, stageTabs, type StageKey } from "../screens";
import { useCaseFrame } from "../case-frame-context";
import {
  READINESS_LABELS, SOURCE_LABEL, STAGE_LABELS, STAGE_OWNER, STAGE_TONE, codeLead, stageInScope, waitingOnFor,
  type ReadinessKey, type ReadinessRow,
} from "../case-rules";
import type { CaseStateResult, StageSummaryProps } from "../case-state";
import { buildViewer, describeStep, RULE_DERIVED_LABEL, viewerOpenItems } from "../case-next-action";
import { stageTabFlags, withheldLine } from "../case-frame";
import { Badge, Card, KeyValue, LoadingState, NavLink, Notice, PageHeader, Panel, RequireDeal, StatusChip, useFocus } from "../ui";
import RequestSummary from "./hub-request";
import EvidenceSummary from "./hub-evidence";
import ReviewSummary from "./hub-review";
import ReleaseSummary from "./hub-release";
import MonitoringSummary from "./hub-monitoring";

const SUMMARY: Record<StageKey, (p: StageSummaryProps) => JSX.Element | null> = {
  request: RequestSummary, evidence: EvidenceSummary, review: ReviewSummary, release: ReleaseSummary, monitoring: MonitoringSummary,
};

/** The readiness row each stage expands by default. */
const STAGE_ROW: Record<StageKey, ReadinessKey> = { request: "request", evidence: "evidence", review: "sanction", release: "release", monitoring: "release" };

function useViewerScope() {
  const ctx = useApp();
  const viewer = useMemo(() => buildViewer(ctx), [ctx]);
  const inScope = (st: StageKey) => stageInScope(stageDef(st).tabs.map((t) => t.key), viewer.canOpen);
  return { viewer, inScope };
}

/** The stage's status chip in the hub's PageHeader (status word only when the stage is out of scope). */
function StageStatusChip({ stage }: { stage: StageKey }) {
  const frame = useCaseFrame();
  const { inScope } = useViewerScope();
  const s = frame?.state?.state.stages.find((x) => x.key === stage);
  if (!frame?.state || !s) return null;
  const scoped = inScope(stage);
  // tone override: the stage status tone is the case rules' (STAGE_TONE), not the label word's
  return <span data-stage-status={s.status}><StatusChip status={s.status} tone={STAGE_TONE[s.status]} label={scoped ? s.label : s.label.split(" · ")[0]} title={scoped ? s.detail : withheldLine(stage)} /></span>;
}

/**
 * The stages already on the clean layout (rolled out one stage at a time): the page carries no description line,
 * the side column only the compact Case readiness (every row folded — the frame's Next-action strip already says
 * what to do), and no "In this stage" tile grid (the frame's stage tabs are the way to each screen).
 */
const CLEAN: ReadonlySet<StageKey> = new Set<StageKey>(["evidence"]);

export default function StageHub({ stage }: { stage: StageKey }) {
  return (
    <div className="grid">
      <PageHeader lanes={["human", "det"]} context="deal" status={<StageStatusChip stage={stage} />}
        purpose={CLEAN.has(stage) ? "" : undefined} />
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
  const clean = CLEAN.has(stage);
  return (
    <div className={`hub-grid${clean ? " hub-clean" : ""}`} data-hub={stage}>
      <div className="hub-side">
        {!clean && <NextActionCard cs={cs} />}
        <ReadinessCard cs={cs} stage={stage} folded={clean} />
      </div>
      <div className="hub-main">
        <Summary reference={reference} deal={deal} cs={cs} viewer={viewer} inScope={scoped} />
        {!clean && <StageScreensCard stage={stage} cs={cs} scoped={scoped} />}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ Next action (§7.3) */

function NextActionCard({ cs }: { cs: CaseStateResult }) {
  const { viewer, inScope } = useViewerScope();
  const [step, ...also] = cs.steps;
  if (!step) return null;
  const scoped = inScope(step.stage);
  const t = describeStep(step, cs, viewer);
  const mine = viewerOpenItems(cs, viewer);
  return (
    <Card title="Next action" right={<Badge kind="info" chip="rule-derived" title="The rules' reading of the records — not a record, not AI; the server stays the gate">{RULE_DERIVED_LABEL}</Badge>}>
      <div className="nba-card stack" data-nba-card="" data-nba-step={step.key} data-nba-stance={t.stance.stance} data-nba-owner={step.owner.label}
        data-withheld={scoped ? undefined : "true"}>
        {scoped ? (
          <>
            <div className="nba-card-head"><b>{step.headline}</b></div>
            <div className="case-kv"><KeyValue keyPrefix="nba" items={[
              ["Owner", <span key="o">{step.owner.label}{step.owner.kind === "CONVENTION" ? " (by convention; the server does not gate this role)" : ""}</span>],
              ["You", <span key="s">{t.stance.text}</span>],
              ...(step.terminal ? [] : [["This records", <span key="c">{t.consequence.consequence}</span>] as [string, JSX.Element]]),
              ...(t.consequence.nextOwner && !step.terminal ? [["Then", <span key="n">{t.consequence.nextOwner}</span>] as [string, JSX.Element]] : []),
              ...(t.blockedBy ? [["Blocked", <span key="b"><StatusChip status="BLOCKED" label={`BLOCKED · ${t.blockedBy.code}`} /> {t.blockedBy.text}</span>] as [string, JSX.Element]] : []),
              ["Owner rule", <span key="r" className="small">{step.owner.basis}</span>],
            ]} /></div>
            {t.link && (
              <div className="btnrow">
                {t.stance.control === "action"
                  ? <NavLink to={t.link.to} kind="action" opts={{ focus: t.link.focus, cp: t.link.cp }}>Open {t.link.label} →</NavLink>
                  : <NavLink to={t.link.to} kind="button" opts={{ focus: t.link.focus, cp: t.link.cp }}>View on {t.link.label}</NavLink>}
              </div>
            )}
          </>
        ) : (
          <Notice kind="info">{STAGE_LABELS[step.stage]}: waiting on {step.owner.label}. {withheldLine(step.stage)}.</Notice>
        )}
        {(also.length > 0 || mine.length > 0) && (
          <div className="stack">
            <div className="small muted">Also open</div>
            <ul className="hub-list">
              {also.map((a) => {
                const at = describeStep(a, cs, viewer);
                const ok = inScope(a.stage);
                return (
                  <li key={`${a.key}-${a.focus ?? ""}`} data-nba-also={a.key}>
                    {ok ? <>{a.headline} · <span className="muted">{at.stance.text}</span>{at.link && <> · <NavLink to={at.link.to} opts={{ focus: at.link.focus, cp: at.link.cp }}>{at.link.label}</NavLink></>}</>
                      : <>{STAGE_LABELS[a.stage]}: waiting on {a.owner.label}</>}
                  </li>
                );
              })}
              {mine.map((m) => (
                <li key={m.taskRef} data-nba-also="own-item">Your open item: {m.taskType} · <NavLink to="casework" opts={{ focus: `task:${m.taskRef}` }}>{m.taskRef}</NavLink></li>
              ))}
            </ul>
          </div>
        )}
        <div className="small muted" data-derived-from="">Derived from: {cs.state.derivedFrom.filter((x) => inScope(x.stage)).map((x) => x.text).join(" · ") || "records outside your workspace scope"}</div>
      </div>
    </Card>
  );
}

/* ------------------------------------------------------------------ Case readiness (§8) */

function ReadinessCard({ cs, stage, folded = false }: { cs: CaseStateResult; stage: StageKey; folded?: boolean }) {
  const { inScope } = useViewerScope();
  const initial = (folded ? "" : STAGE_ROW[stage]) as ReadinessKey;
  const [open, setOpen] = useState<ReadinessKey>(initial);
  const rowsRef = useRef<HTMLDivElement>(null);
  const focused = useFocus("row", (v) => { if (v in READINESS_LABELS) setOpen(v as ReadinessKey); });
  useEffect(() => { setOpen(initial); }, [stage, initial]);
  useEffect(() => {
    if (!focused || !(focused in READINESS_LABELS)) return;
    rowsRef.current?.querySelector(`[data-row="${focused}"]`)?.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [focused]);
  return (
    <Card title="Case readiness">
      <div className="readiness" ref={rowsRef}>
        {cs.state.readiness.map((r) => <ReadinessRowView key={r.key} r={r} open={open === r.key} onToggle={() => setOpen(open === r.key ? ("" as ReadinessKey) : r.key)}
          scoped={inScope(r.stage)} waiting={waitingOnFor(r.stage, cs.state, cs.steps)} />)}
      </div>
    </Card>
  );
}

const READINESS_TONE: Record<string, "ok" | "warn" | "bad" | "info" | "neutral"> = {
  MET: "ok", NOT_MET: "warn", BLOCKED: "bad", NOT_APPLICABLE: "neutral", NOT_STATED: "neutral", LOADING: "neutral",
};

function ReadinessRowView({ r, open, onToggle, scoped, waiting }: { r: ReadinessRow; open: boolean; onToggle: () => void; scoped: boolean; waiting: string }) {
  const word = r.state.replace(/_/g, " ");
  return (
    <div className="readiness-row" data-row={r.key} data-state={r.state} data-withheld={scoped ? undefined : "true"}>
      <details open={open} onToggle={(e) => { if ((e.currentTarget as HTMLDetailsElement).open !== open) onToggle(); }}>
        <summary>
          <span className="readiness-label">{r.label}</span>
          {/* tone override: MET / NOT MET are the readiness vocabulary, toned by the rules */}
          <StatusChip status={r.state} tone={READINESS_TONE[r.state]} label={word} />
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

/* ------------------------------------------------------------------ In this stage */

/** A one-line status per screen, from the facts only (nothing computed across records). */
function tabStatus(key: string, cs: CaseStateResult): string | null {
  const f = cs.facts;
  const ok = <T,>(x: { s: string; v?: T }) => (x.s === "ok" ? (x as { v: T }).v : null);
  switch (key) {
    case "spreading": { const a = ok(f.analysis); return a ? `${a.periods} period(s) · ${a.spreadConfirmed ? "confirmed" : "draft"}${a.simulatedCells ? ` · ${a.simulatedCells} SIMULATED` : ""}` : f.analysis.s === "failed" ? "not stated" : null; }
    case "docintel": { const d = ok(f.documents); return d ? `${d.count} document(s)` : null; }
    case "risklab": { const r = ok(f.summary)?.rating; return r ? `grade ${r.finalGrade ?? "—"} · ${r.confirmed ? "confirmed" : "proposed (pending approval)"}` : f.summary.s === "ok" || f.summary.s === "none" ? "not rated" : null; }
    case "pricinglab": { const p = ok(f.summary)?.pricing; return p ? (p.belowHurdle === true ? "priced · BELOW_HURDLE" : p.belowHurdle === false ? "priced · MEETS_HURDLE" : "priced") : f.summary.s === "ok" ? "not priced" : null; }
    case "creditproposal": { const p = ok(f.proposals); return p ? (p.count ? `latest v${p.latestVersion ?? p.count}` : "none yet") : null; }
    case "commentary": { const c = ok(f.commentary); return c ? `${c.total} section(s)` : null; }
    case "cockpit": case "committee": { const d = ok(f.decision); return d ? `decision #${d.id ?? "—"} ${String(d.status ?? "").replace(/_/g, " ")}` : f.decision.s === "none" ? "not routed" : null; }
    case "cad": { const c = ok(f.cad); return c ? `CAD case #${c.id} ${c.status.replace(/_/g, " ")}` : f.cad.s === "none" ? "no CAD case" : null; }
    case "limits": { const r = ok(f.release); return r ? `release posture ${r.posture.replace(/_/g, " ")}` : null; }
    case "disbursement": { const d = ok(f.drawdowns); return d ? `${d.length} drawdown(s)` : null; }
    case "covenants": { const c = ok(f.covenants); return c ? `${c.count} covenant(s) of record` : null; }
    case "monitoring": { const m = ok(f.mer); return m ? `${m.length} MER item(s)` : null; }
    default: return null;
  }
}

function StageScreensCard({ stage, cs, scoped }: { stage: StageKey; cs: CaseStateResult; scoped: boolean }) {
  const tabs = stageTabs(stage, stageTabFlags(cs)).filter((t) => !t.caseWide);
  return (
    <Card title="In this stage" sub={`${STAGE_LABELS[stage]} · ${tabs.length} screen(s)`}>
      <div className="hub-screens">
        {tabs.map((t) => {
          const m = screenMeta(t.key);
          const line = scoped ? tabStatus(t.key, cs) : null;
          const opts = t.carry === "cp" && cs.deal?.counterpartyRef ? { cp: String(cs.deal.counterpartyRef) } : undefined;
          return (
            <Panel key={t.key} title={m?.label ?? t.key} className="hub-screen">
              <div className="small muted">{m?.purpose}</div>
              {line && <div className="small" data-tab-status={t.key}>{line}</div>}
              <div className="mt-4">
                <NavLink to={t.key} kind="chip" opts={opts} showDisabled>Open →</NavLink>
              </div>
              {!scoped && <div className="small muted">Worked by {STAGE_OWNER[stage]}</div>}
            </Panel>
          );
        })}
      </div>
    </Card>
  );
}
