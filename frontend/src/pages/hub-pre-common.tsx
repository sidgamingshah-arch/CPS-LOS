/**
 * hub-pre-common — what the three pre-sanction stage-hub summaries (pages/hub-request.tsx,
 * hub-evidence.tsx, hub-review.tsx) and the Decision brief (pages/DecisionBrief.tsx) share
 * (docs/CASE-NAV-PLAN.md §6.3; unit U3 case-nav-hubs-pre-sanction). Imported only by those four files.
 *
 *  - Facts come from the shell's single case state (`cs`, case-state.ts → case-rules.ts). A hub-only read
 *    (the envelope's facility rows, the decision history, the committee votes, the covenants) goes through
 *    case-header.ts `useRead` under the case keys `<kind>|<ref>|<deal status>|<bump>` — so a row the case
 *    state or the header already read is shared (5 s de-dup) and every useAction write re-reads it
 *    (invalidateCaseHeader). A 404 is "none yet"; any other failure is a DegradedNotice, never a blank.
 *  - A field a read does not return is NOT STATED, naming what was not read — never inferred.
 *  - Nothing here writes (lint nba-no-write covers pages/hub-*.tsx): its only controls are links.
 */
import { type ReactNode } from "react";
import "./hub-pre.css";
import { fmt } from "../api";
import { caseKey, maybe, useBump, useRead, type CaseFigure, type CaseRead } from "../case-header";
import { STAGE_LABELS, STAGE_TONE, type Fact } from "../case-rules";
import type { CaseStateResult } from "../case-state";
import type { StageKey } from "../screens";
import { InfoDot, KeyValue, StatusChip } from "../ui";

/** A fact's value, or null (none yet / failed / loading / skipped). */
export const okv = <T,>(f: Fact<T> | undefined): T | null => (f && f.s === "ok" ? f.v : null);
export const up = (v: unknown) => String(v ?? "").trim().toUpperCase();
export const human = (v: unknown) => String(v ?? "").replace(/_/g, " ").trim();
export const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);
export const str = (v: unknown): string | null => (typeof v === "string" && v.trim() ? v : null);
export const arr = (v: unknown): any[] => (Array.isArray(v) ? v : []);

/** The deal's status — the `version` part of every case key (the value DealContextBar and the case state pass). */
export function dealVersion(cs: CaseStateResult, deal: any): string | undefined {
  return (cs.deal?.status ?? deal?.status ?? undefined) || undefined;
}

/**
 * A hub-only read under the shared case key. `on` false reads nothing. The read's 404 is null ("none yet").
 */
export function useHubRead<T>(kind: string, ref: string, version: string | undefined, on: boolean, fn: () => Promise<T>): CaseRead<T | null> {
  const bump = useBump(on ? ref : undefined);
  return useRead<T | null>(on ? caseKey(kind, ref, version, bump) : null, on ? `${kind}|${ref}` : null, () => maybe(fn()));
}

/**
 * The raw latest decision row the case state holds (routed only; null otherwise). The one accessor of
 * `cs.decisionRow`, so a change of the case state's shape is adapted in one place.
 */
export function decisionRowOf(cs: CaseStateResult): any | null {
  return cs.decisionRow ?? null;
}
/** The raw risk summary row the case state holds (rating with its calibration pins, capital, pricing). */
export function summaryRowOf(cs: CaseStateResult): any | null {
  return cs.raw?.summary ?? null;
}

/** NOT STATED with what was not read (the title and the visible reason say which source). */
export function NotStated({ why }: { why: string }) {
  return <span className="hub-ns" data-not-stated="" title={why}>NOT STATED <span className="muted small">— {why}</span></span>;
}

/** "Reading…" for a fact still loading. */
export function Reading() {
  return <span className="muted">Reading…</span>;
}

/** Label / value facts in the case navigator's prose layout (left-aligned values). */
export function Facts({ id, items }: { id: string; items: Array<[ReactNode, ReactNode]> }) {
  return <div className="case-kv hub-facts" data-hub-facts={id}><KeyValue keyPrefix={id} items={items} /></div>;
}

/** The stage's own status and one-sentence detail, quoted from the case rules (the hub summary's first line). */
export function StageLine({ stage, cs }: { stage: StageKey; cs: CaseStateResult }) {
  const s = cs.state.stages.find((x) => x.key === stage);
  if (!s) return null;
  return (
    <div className="hub-stage-line" data-stage-line={stage} data-status={s.status}>
      {/* tone override: the stage status tone is the case rules' (STAGE_TONE), not the label word's */}
      <StatusChip status={s.status} tone={STAGE_TONE[s.status]} label={s.label} title={`${STAGE_LABELS[stage]}: ${s.detail}`} />
      <span className="small">{s.code && !s.detail.includes(s.code) ? <b>{s.code}: </b> : null}{s.detail}</span>
    </div>
  );
}

/** Group rows by a key → "TYPE ×n" (counts of records, never a sum of amounts). */
export function countBy(rows: any[], key: (r: any) => string): { k: string; n: number }[] {
  const m = new Map<string, number>();
  for (const r of rows) { const k = key(r) || "NOT STATED"; m.set(k, (m.get(k) ?? 0) + 1); }
  return [...m.entries()].map(([k, n]) => ({ k, n }));
}

/** A read that failed, named — what is not shown because of it. */
export function failedText(f: Fact<unknown> | undefined): string | null {
  return f && f.s === "failed" ? f.error : null;
}

/** A quoted figure (case-header CaseFigure) with its basis; NOT STATED with the reason and the per-currency totals. */
export function FigureText({ f }: { f: CaseFigure }) {
  if (f.state === "NOT_STATED") {
    return (
      <span className="stack">
        <span className="hub-ns">NOT STATED</span>
        <span className="hub-note">{f.reason}{f.perCurrency && f.perCurrency.length > 0
          ? ` Per currency: ${f.perCurrency.map((m) => fmt.money(m.amount, m.currency)).join(" · ")}.` : ""}</span>
      </span>
    );
  }
  // The basis is prose: it sits behind one InfoDot (title on desktop, tap on a phone), as the case cards do.
  return (
    <span className="row gap-6" data-figure-source={f.source}>
      <b className="num">{fmt.money(f.amount, f.currency)}</b>
      {f.alt ? <span className="muted">{fmt.money(f.alt.amount, f.alt.currency)} in the deal currency</span> : null}
      <InfoDot title="Basis" text={f.basis} align="right" />
    </span>
  );
}
