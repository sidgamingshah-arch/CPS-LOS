/**
 * The three grades a decision surface keeps apart (prototype-alignment audit, rating truth).
 *
 *   1. MODEL RESULT — what the engine computed (`rating.modelGrade`: the scorecard, or the model of
 *      record's composite when `scoreBreakdown.gradeSource` says MODEL_OF_RECORD). No human moved it.
 *   2. CURRENT / PROPOSED — the rating row's `finalGrade` WITH its approval state. It is the grade
 *      "of record" only once a named human confirmed it (`rating.confirmed`). An override re-opens the
 *      confirmation gate (RiskService.overrideRating sets confirmed=false), so an unconfirmed override
 *      reads "Proposed (pending approval)" — never "of record".
 *   3. APPROVED AT SANCTION — the grade the credit decision of record carries (`CreditDecision
 *      .finalGrade`, stamped at routing from the then-confirmed rating). It is the sanction's grade
 *      only on a DECIDED APPROVE / CONDITIONAL_APPROVE; a pending decision shows it as "Routed for
 *      decision". A decision read with no grade reads NOT STATED, never a guess.
 *
 * Nothing here computes a grade: every value is quoted from the risk-service rating read or the
 * decision-service decision read.
 */
import { type ReactNode } from "react";
import { decision, fmt } from "../api";
import { GradeBadge, Notice, StatusChip, humanize, useAsync, type AsyncResult } from "../ui";

/** Outcomes that make a DECIDED decision a sanction (limits may be built and released under it). */
export const APPROVING_OUTCOMES = new Set(["APPROVE", "CONDITIONAL_APPROVE"]);

/** True when `d` is a DECIDED APPROVE / CONDITIONAL_APPROVE credit decision. */
export function isSanction(d: any): boolean {
  return !!d && d.status === "DECIDED" && APPROVING_OUTCOMES.has(String(d.outcome ?? ""));
}

/**
 * The sanction of record: the most recently DECIDED approving decision in the deal's decision
 * history (decision-service returns it newest first; it is re-sorted on decidedAt so the order of
 * the read never decides which sanction is meant). `latest` is used when the history read failed.
 */
export function sanctionOf(history: any[] | null | undefined, latest?: any): any | null {
  const rows = [...(history ?? []), ...(latest ? [latest] : [])].filter(isSanction);
  rows.sort((a, b) => String(b.decidedAt ?? "").localeCompare(String(a.decidedAt ?? "")));
  return rows[0] ?? null;
}

/** The deal's decision history (newest first). A deal never routed answers an empty list. */
export function useDecisionHistory(reference: string | null | undefined): AsyncResult<any[]> {
  return useAsync<any[]>(() => (reference ? decision.history(reference) : Promise.resolve([] as any[])), [reference]);
}

/** What the current rating row IS: of record only once a named human confirmed it. */
export type CurrentGrade = {
  /** The label the grade is shown under — "Grade of record" or "Proposed (pending approval)". */
  label: string;
  /** The status chip's status (CONFIRMED, or the rating's own approvalStatus / PENDING_APPROVAL). */
  status: string;
  chipLabel: string;
  ofRecord: boolean;
};

export function currentGrade(rating: any): CurrentGrade {
  if (rating?.confirmed) {
    return { label: "Grade of record", status: "CONFIRMED", chipLabel: "CONFIRMED · OF RECORD", ofRecord: true };
  }
  // Unconfirmed: an override (or a fresh /rate) waits for a named human with the routed authority.
  const st = String(rating?.approvalStatus || "PENDING_APPROVAL");
  const status = st === "APPROVED" || st === "NOT_REQUIRED" ? "PENDING_CONFIRMATION" : st;
  return {
    label: "Proposed (pending approval)",
    status,
    chipLabel: rating?.overridden ? "OVERRIDE · PENDING APPROVAL" : "PENDING APPROVAL",
    ofRecord: false,
  };
}

/** "Model result (scorecard)" — or the model of record's composite when that produced the grade. */
export function modelResultLabel(rating: any): string {
  return rating?.scoreBreakdown?.gradeSource === "MODEL_OF_RECORD" ? "Model result (model of record)" : "Model result (scorecard)";
}

/** The grade a credit decision carries, labelled by what the decision is. */
export type SanctionGrade = {
  label: string;
  /** The decision's own grade; null when the read carries none (NOT STATED). */
  grade: string | null;
  /** A decision exists (sanction or not). */
  routed: boolean;
  /** The grade is the grade APPROVED at sanction. */
  sanctioned: boolean;
  decision: any | null;
  note: string;
};

export function sanctionGrade(sanction: any | null, latest: any | null): SanctionGrade {
  const gradeOf = (d: any) => (d?.finalGrade ? String(d.finalGrade) : null);
  if (sanction) {
    return {
      label: "Approved at sanction", grade: gradeOf(sanction), routed: true, sanctioned: true, decision: sanction,
      note: `decision #${sanction.id} · ${humanize(sanction.outcome)}${sanction.decidedBy ? ` · ${sanction.decidedBy}` : ""}`
        + `${sanction.decidedAt ? ` · ${fmt.dateTime(sanction.decidedAt)}` : ""}`,
    };
  }
  if (latest && latest.status !== "DECIDED") {
    return {
      label: "Routed for decision", grade: gradeOf(latest), routed: true, sanctioned: false, decision: latest,
      note: `decision #${latest.id} · pending approval${latest.routedBy ? ` · routed by ${latest.routedBy}` : ""}`,
    };
  }
  if (latest) {
    return {
      label: "Grade at decision", grade: gradeOf(latest), routed: true, sanctioned: false, decision: latest,
      note: `decision #${latest.id} · ${humanize(latest.outcome) || "decided"} · not a sanction`,
    };
  }
  return { label: "Approved at sanction", grade: null, routed: false, sanctioned: false, decision: null, note: "not routed yet" };
}

/** The decision's grade as a cell: the grade, NOT STATED when the read carries none, or "—" with no decision. */
export function SanctionGradeValue({ s }: { s: SanctionGrade }) {
  if (!s.routed) return <span className="muted">No sanction yet</span>;
  return (
    <span className="row gap-6" data-grade="sanction">
      {s.grade
        ? <GradeBadge grade={s.grade} />
        // The decision read carries no grade: say so — never fall back to the rating's grade.
        // tone override: NOT_STATED is the absence of a value, not a workflow status
        : <StatusChip status="NOT_STATED" label="NOT STATED" tone="neutral" title="The decision read carries no grade" />}
      <span className="small muted">{s.note}</span>
    </span>
  );
}

/** The current grade as a cell: the grade with its approval state. */
export function CurrentGradeValue({ rating }: { rating: any }) {
  const c = currentGrade(rating);
  return (
    <span className="row gap-6" data-grade="current">
      <GradeBadge grade={rating?.finalGrade} />
      {/* tone override: an unconfirmed grade awaits a named human; a confirmed one is of record */}
      <StatusChip status={c.status} label={c.chipLabel} tone={c.ofRecord ? "ok" : "warn"} />
    </span>
  );
}

/**
 * The three grades as KeyValue rows — model result, current / proposed (with its state), and the
 * decision's grade. Each is quoted, never derived.
 */
export function gradeRows(rating: any, s: SanctionGrade): Array<[ReactNode, ReactNode]> {
  return [
    [modelResultLabel(rating), <span data-grade="model"><GradeBadge grade={rating?.modelGrade} /></span>],
    [currentGrade(rating).label, <CurrentGradeValue rating={rating} />],
    [s.label, <SanctionGradeValue s={s} />],
  ];
}

/**
 * The three grades as a stacked block — label above value — for a narrow card (the Decision
 * Cockpit's rating card sits in a three-column grid, where a right-aligned KeyValue cell clips the
 * state chip and wraps the sanction note word by word).
 */
export function GradeTriad({ rating, s }: { rating: any; s: SanctionGrade }) {
  return (
    <div data-grade-triad="">
      {gradeRows(rating, s).map(([label, value], i) => (
        <div key={i} className={i ? "mt-8" : undefined}>
          <div className="small muted" data-grade-label="">{label}</div>
          <div className="mt-4">{value}</div>
        </div>
      ))}
    </div>
  );
}

/**
 * Says plainly when the grade on screen is not the grade of record, or not the grade the sanction
 * approved. Renders nothing when the three agree and the current grade is confirmed.
 */
export function GradeDivergence({ rating, s }: { rating: any; s: SanctionGrade }) {
  if (!rating) return null;
  const c = currentGrade(rating);
  const current = rating.finalGrade as string | undefined;
  const differs = !!s.grade && !!current && s.grade !== current;
  const differsFromSanction = s.sanctioned && differs;
  const differsFromRouting = s.routed && !s.sanctioned && differs;
  if (c.ofRecord && !differs) return null;
  const title = !c.ofRecord ? "The grade on screen is proposed, not of record"
    : differsFromSanction ? "The grade of record differs from the grade approved at sanction"
    : "The grade of record differs from the grade the decision was routed on";
  return (
    <Notice kind="warn" title={title}>
      <span data-grade-divergence={differsFromSanction ? "sanction" : differsFromRouting ? "routing" : "proposed"}>
        {!c.ofRecord && (
          <>The current grade <b>{current ?? "—"}</b> is {rating.overridden ? "an override" : "a rating"} awaiting a named
            human&apos;s approval{rating.overriddenBy ? ` (overridden by ${rating.overriddenBy})` : ""}; it is not the grade of record until it is confirmed. </>
        )}
        {differsFromSanction && (
          <>The sanction of record ({s.note}) approved grade <b>{s.grade}</b>; that decision still states {s.grade} — nothing on this screen re-decides it.</>
        )}
        {differsFromRouting && (
          <>The credit decision was routed on grade <b>{s.grade}</b> ({s.note}); the decision record carries {s.grade}, not the grade shown here.</>
        )}
      </span>
    </Notice>
  );
}
