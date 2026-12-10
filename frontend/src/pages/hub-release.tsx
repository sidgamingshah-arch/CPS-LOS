/**
 * hub-release — the Documentation & release stage summary (docs/CASE-NAV-PLAN.md §6.3, §8; UI contract §17 e),
 * rendered in the case frame's stage summary strip (pages/hub-strip.tsx; the hub pages are retired).
 *
 * SanctionToDrawCard: SEVEN facts, each on its own line, each quoted from its own record and never merged
 * (CR-01 / CR-05) —
 *   1 Sanctioned              the credit decision of record (decision · outcome · date · authority)
 *   2 Documentation complete  the CAD case (status; mandatory items complied or waived; waivers L1 / L2)
 *   3 Security perfection     the perfection cases by status (a fact: the gate is off by default)
 *   4 Release recorded        the CAD limit release, and limit-service's release status (who, when)
 *   5 Available to draw       limit-service's node statuses (ACTIVE n of m)
 *   6 CP gate                 decision-service's own pre-disbursement gate, per main-line facility
 *   7 First drawdown          the drawdowns (latest; RELEASED amounts per currency)
 * Nothing is computed across records and no amount is ever added across currencies.
 *
 * Every fact comes from the shell's single case state (case-state.ts → case-rules.ts). The release time is
 * limit-service's own `releasedAt` on the release-status read; where a read does not carry it, it reads NOT
 * STATED, never "never released". It never writes (lint nba-no-write): its only controls are links.
 * Out of the viewer's workspace scope (§4) it renders ONE Notice and nothing else (StageSummaryPlaceholder).
 */
import type { ReactNode } from "react";
import { fmt, type LimitReleaseStatus } from "../api";
import { StageSummaryPlaceholder } from "../case-frame";
import {
  CAD_OPEN, codeLead, isSanctioned, SOURCE_LABEL, STAGE_TONE, standingSanctionLine,
  type CaseSource, type DrawdownFact, type Fact, type ReleaseFact,
} from "../case-rules";
import type { CaseStateResult, StageSummaryProps } from "../case-state";
import { Card, NavLink, StageLink, StatusChip, type Tone } from "../ui";
import { ReleasePostureChip } from "./LimitReleaseStatus";
import "./hub-post.css";
import { HubLayout, type HubTile } from "./hub-layout";

export default function ReleaseSummary({ cs, inScope, readiness }: StageSummaryProps) {
  if (!inScope) return <StageSummaryPlaceholder stage="release" cs={cs} inScope={false} />;
  const stage = cs.state.stages.find((x) => x.key === "release");
  return (
    <HubLayout stage="release" tiles={releaseTiles(cs)} readiness={readiness}
      status={stage ? <>{stage.detail}</> : <>Reading the case…</>}
      detailsLabel="Show sanction to draw — the seven facts from sanction to first drawdown">
      <SanctionToDrawCard cs={cs} />
    </HubLayout>
  );
}

/**
 * The four headline tiles: documentation, limits, the CP gate and what is drawn — each quoted from its own fact (the
 * same facts the seven lines below quote). Counts of conditions are added across facilities; money never is across
 * currencies (a drawn total is shown only when every released drawdown is in one currency).
 */
function releaseTiles(cs: CaseStateResult): HubTile[] {
  const f = cs.facts;
  const cad = ok(f.cad);
  const rel = ok(f.release);
  const gates = ok(f.cpGates);
  const dds = ok(f.drawdowns) ?? [];
  const word = (x: Fact<unknown>, none: string) => (x.s === "loading" ? "…" : x.s === "failed" ? "Not stated" : x.s === "skipped" ? "After sanction" : none);
  const sentence = (t: string) => { const h = human(t).toLowerCase(); return h.charAt(0).toUpperCase() + h.slice(1); };
  const released = dds.filter((d) => up(d.status) === "RELEASED");
  const ccys = [...new Set(released.map((d) => d.currency).filter((c): c is string => !!c))];
  const drawn = released.length && ccys.length === 1 && released.every((d) => d.amount != null)
    ? fmt.money(released.reduce((a, d) => a + (d.amount ?? 0), 0), ccys[0]) : null;
  const open = gates ? gates.gates.reduce((a, g) => a + (g.mandatoryOpen ?? 0), 0) : null;
  const total = gates ? gates.gates.reduce((a, g) => a + (g.mandatoryTotal ?? 0), 0) : null;
  const blocked = gates ? gates.gates.some((g) => g.canDrawdown === false) : null;
  return [
    { key: "documentation", label: "Documentation", value: cad ? sentence(cad.status) : word(f.cad, "No CAD case"), word: true,
      note: cad && cad.mandatoryTotal != null ? `${cad.mandatoryResolved ?? 0} of ${cad.mandatoryTotal} mandatory resolved` : undefined,
      tone: cad ? (CAD_OPEN.has(up(cad.status)) ? "warn" : "ok") : undefined, to: "cad" },
    { key: "limits", label: "Limits", value: rel && rel.totalNodes ? `${rel.active} of ${rel.totalNodes}` : word(f.release, "No tree"),
      word: !(rel && rel.totalNodes), note: rel && rel.totalNodes ? `active · ${human(rel.posture).toLowerCase()}` : undefined,
      tone: rel && rel.totalNodes ? (rel.awaitingRelease > 0 ? "warn" : "ok") : undefined, to: "limits" },
    { key: "cp-gate", label: "CP gate", value: gates && gates.gates.length ? (blocked ? "Blocked" : "Can draw") : word(f.cpGates, "No gate"), word: true,
      note: gates && gates.gates.length && total != null ? `${open} of ${total} mandatory open` : undefined,
      tone: gates && gates.gates.length ? (blocked ? "bad" : "ok") : undefined, to: "disbursement" },
    { key: "drawn", label: "Drawn", value: drawn ?? (released.length ? String(released.length) : f.drawdowns.s === "ok" || f.drawdowns.s === "none" ? "Nothing yet" : word(f.drawdowns, "Nothing yet")),
      word: !drawn && !released.length,
      note: released.length ? `${released.length} drawdown${released.length === 1 ? "" : "s"} released${!drawn && ccys.length > 1 ? ` in ${ccys.length} currencies` : ""}` : undefined,
      to: "disbursement" },
  ];
}

/* ------------------------------------------------------------------ the line vocabulary */

/** data-state of a line: a condition (MET / NOT_MET / BLOCKED) or a fact (STATED), or why it is not shown. */
export type S2dState = "MET" | "NOT_MET" | "BLOCKED" | "STATED" | "NOT_STATED" | "LOADING" | "NOT_APPLICABLE";
const S2D_TONE: Record<S2dState, Tone> = {
  MET: "ok", NOT_MET: "warn", BLOCKED: "bad", STATED: "info", NOT_STATED: "neutral", LOADING: "neutral", NOT_APPLICABLE: "neutral",
};
const S2D_WORD: Record<S2dState, string> = {
  MET: "YES", NOT_MET: "NOT YET", BLOCKED: "BLOCKED", STATED: "STATED", NOT_STATED: "NOT STATED", LOADING: "READING", NOT_APPLICABLE: "NOT APPLICABLE",
};

type Line = { state: S2dState; chip?: ReactNode; text: ReactNode; code?: string; note?: ReactNode; link?: ReactNode };

const human = (s: unknown) => String(s ?? "").replace(/_/g, " ").trim();
const up = (s: unknown) => String(s ?? "").trim().toUpperCase();
const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const ok = <T,>(f: Fact<T>): T | null => (f.s === "ok" ? f.v : null);

/** A post-sanction fact that is not (yet) a record: gated off, reading, failed. Null when the fact is ok / none. */
function unread(f: Fact<unknown>, source: CaseSource, declined: boolean): Line | null {
  if (f.s === "skipped") {
    return declined
      ? { state: "NOT_APPLICABLE", text: "Not applicable: the credit decision declined the deal." }
      : { state: "NOT_APPLICABLE", text: "Opens after sanction: read once the credit decision sanctions the deal." };
  }
  if (f.s === "loading") return { state: "LOADING", text: `Reading ${SOURCE_LABEL[source]}…` };
  if (f.s === "failed") return { state: "NOT_STATED", text: `Not stated: ${SOURCE_LABEL[source]} could not be read (${f.error}).` };
  return null;
}

/* ------------------------------------------------------------------ the seven lines */

function sanctionedLine(cs: CaseStateResult): Line {
  const f = cs.facts.decision;
  const link = <StageLink showDisabled stage="review">Review &amp; sanction</StageLink>;
  if (f.s === "loading") return { state: "LOADING", text: "Reading the credit decision…" };
  if (f.s === "failed") return { state: "NOT_STATED", text: `Not stated: the credit decision could not be read (${f.error}).`, link };
  if (cs.state.contradiction) return { state: "NOT_STATED", text: cs.state.contradiction, link };
  // #301: a sanction of record stands under a later round (origination's lifecycle verdict, quoted by the case rules —
  // the same verdict the review stage reads DONE on); the latest row's own state is the later round, named in the text.
  const standing = standingSanctionLine(cs.state.standing, f.s === "ok" ? f.v : null);
  if (standing) {
    return {
      state: standing.state,
      // tone override: a sanction of record is an approving outcome of record (SANCTIONED is ok)
      chip: <StatusChip status="SANCTIONED" tone="ok" label={standing.chipLabel} />,
      text: standing.text, note: standing.note, link,
    };
  }
  if (f.s !== "ok") return { state: "NOT_MET", text: "No credit decision is routed yet.", link };
  const d = f.v;
  const status = up(d.status), outcome = up(d.outcome);
  const authority = human(d.requiredAuthority) || "authority not stated";
  const mode = d.decisionMode ? human(d.decisionMode) : "LEGACY · SINGLE SIGNATORY";
  if (isSanctioned(d)) {
    return {
      state: "MET",
      // tone override: a sanction is the decision's approving outcome of record (SANCTIONED is ok)
      chip: <StatusChip status="SANCTIONED" tone="ok" label={`SANCTIONED · ${human(outcome)}`} />,
      text: <>Credit decision #{d.id ?? "—"} · {human(outcome)} · decided {fmt.date(d.decidedAt)}
        {d.decidedBy ? <> by {d.decidedBy}{d.deciderRole ? ` (${human(d.deciderRole)})` : ""}</> : " · decided by not stated"} · authority {authority}
        {" "}· {mode} mode{d.committeeLabel ? ` (${d.committeeLabel})` : ""}
        {d.finalGrade ? <> · grade at sanction {d.finalGrade}</> : null}.</>,
      link,
    };
  }
  if (status === "PENDING_APPROVAL") {
    return { state: "NOT_MET", chip: <StatusChip status="PENDING_APPROVAL" />, text: `Credit decision #${d.id ?? "—"} is pending approval at ${authority} (${mode}).`, link };
  }
  if (status === "DECIDED" && outcome === "REFER") {
    return { state: "BLOCKED", code: "REFER", chip: <StatusChip status="REFER" label="REFERRED BACK" />,
      text: `Credit decision #${d.id ?? "—"} referred the deal back on ${fmt.date(d.decidedAt)}: rework, then re-route (a new credit decision).`, link };
  }
  if (status === "DECIDED" && outcome === "DECLINE") {
    return { state: "NOT_MET", chip: <StatusChip status="DECLINED" />, text: `Credit decision #${d.id ?? "—"} declined the deal on ${fmt.date(d.decidedAt)}.`, link };
  }
  return { state: "NOT_STATED", text: `Not stated: credit decision #${d.id ?? "—"} reads ${human(status) || "no status"} ${human(outcome)}.`, link };
}

function documentationLine(cs: CaseStateResult, declined: boolean): Line {
  const f = cs.facts.cad;
  const pending = unread(f, "cad", declined);
  if (pending) return pending;
  const c = ok(f);
  if (!c) {
    return { state: "NOT_MET", text: "No CAD case is opened for this deal yet.", link: <NavLink showDisabled to="cad">CAD Checklist</NavLink> };
  }
  const status = up(c.status);
  const done = status === "COMPLETED" || status === "LIMIT_RELEASED";
  const mand = c.mandatoryTotal != null
    ? `${c.mandatoryResolved ?? 0} of ${plural(c.mandatoryTotal, "mandatory item")} complied or waived`
    : `mandatory items not stated — the CAD case view could not be read${c.viewError ? ` (${c.viewError})` : ""}`;
  const devs = (c.pendingDeviations ?? []).map((x) => `waiver / deviation #${x.id} awaiting level ${up(x.status) === "PENDING_L2" ? 2 : 1}`);
  const parts = [mand, ...devs, `opened by ${c.createdBy ?? "not stated"}`];
  return {
    state: done ? "MET" : CAD_OPEN.has(status) ? "NOT_MET" : "NOT_STATED",
    chip: <StatusChip status={status} />,
    text: done
      ? `CAD case #${c.id} ${human(status)}: documentation complete · ${parts.join(" · ")}.`
      : CAD_OPEN.has(status) ? `CAD case #${c.id} ${human(status)}: ${parts.join(" · ")}. CAD complete refuses until every mandatory item is complied or waived.`
      : `Not stated: CAD case #${c.id} reads ${human(status)}.`,
    link: <NavLink showDisabled to="cad" opts={{ focus: `case:${c.id}` }}>CAD case #{c.id}</NavLink>,
  };
}

function perfectionLine(cs: CaseStateResult, declined: boolean): Line {
  const f = cs.facts.perfection;
  const note = "the perfection gate is off unless the DOA_MATRIX pack sets perfectionRequired — no seeded pack does";
  const pending = unread(f, "perfection", declined);
  if (pending) return { ...pending, note };
  const p = ok(f);
  const link = <NavLink showDisabled to="perfection">Security perfection</NavLink>;
  if (!p || p.total === 0) return { state: "STATED", text: "No security perfection case is opened for this deal.", note, link };
  const entries = Object.entries(p.byStatus);
  return {
    state: "STATED",
    chip: <span className="s2d-chips">{entries.map(([s, n]) => <StatusChip key={s} status={s} label={`${human(s)} · ${n}`} />)}</span>,
    text: `${plural(p.total, "perfection case")}: ${entries.map(([s, n]) => `${n} ${human(s)}`).join(" · ")}.`,
    note, link,
  };
}

/** limit-service's own release time, when the read carries one (an older limit-service does not). */
function releasedAtOf(raw: unknown): { stated: boolean; at: string | null } {
  if (!raw || typeof raw !== "object" || !Object.prototype.hasOwnProperty.call(raw, "releasedAt")) return { stated: false, at: null };
  const at = (raw as { releasedAt?: unknown }).releasedAt;
  return { stated: true, at: typeof at === "string" && at ? at : null };
}

/** The raw release-status read, when the case state carries it in that shape (for ReleasePostureChip). */
function rawRelease(cs: CaseStateResult): LimitReleaseStatus | null {
  const r: any = cs.raw?.release;
  return r && typeof r === "object" && typeof r.totalNodes === "number" && typeof r.releaseRequiredNodes === "number" ? r as LimitReleaseStatus : null;
}

function postureChip(cs: CaseStateResult, rel: ReleaseFact) {
  const raw = rawRelease(cs);
  if (raw) return <ReleasePostureChip rs={raw} />;
  // tone override: a release posture is a posture, never a failure (the case state's word, neutral)
  return <StatusChip status={rel.posture} tone="neutral" label={human(rel.posture)} />;
}

function releaseRecordedLine(cs: CaseStateResult, declined: boolean): Line {
  const cadF = cs.facts.cad;
  const relF = cs.facts.release;
  const pending = unread(cadF, "cad", declined);
  if (pending) return pending;
  const c = ok(cadF);
  const cadStatus = up(c?.status);
  const recorded = cadStatus === "LIMIT_RELEASED";
  const cadPart = !c ? "No CAD case, so no CAD limit release is recorded."
    : recorded ? `CAD case #${c.id} LIMIT_RELEASED: the CAD limit release is recorded (the CAD case names no releaser or release time).`
    : cadStatus === "COMPLETED" ? `CAD case #${c.id} COMPLETED: checklist complete, limit release not yet triggered.`
    : `Not recorded: CAD case #${c.id} is ${human(cadStatus)}.`;
  const rel = ok(relF);
  const relPending = unread(relF, "release", declined);
  let limitPart: ReactNode;
  if (relPending) limitPart = relPending.text;
  else if (!rel) limitPart = "limit-service holds no release status for this deal.";
  else {
    const at = releasedAtOf(cs.raw?.release);
    const when = !at.stated ? "the release time is not stated by the release-status read" : at.at ? `at ${fmt.dateTime(at.at)}` : "no release time (nothing released)";
    limitPart = rel.posture === "REQUIRED_RELEASED" ? `limit-service released its SANCTIONED nodes${rel.releasedBy.length ? ` (by ${rel.releasedBy.join(", ")})` : ""}, ${when}.`
      : rel.posture === "REQUIRED_AWAITING" ? `limit-service: ${rel.awaitingRelease} of ${plural(rel.totalNodes, "node")} still await their release${rel.releasedBy.length ? ` (released so far by ${rel.releasedBy.join(", ")}, ${when})` : ""}.`
      : rel.posture === "NOT_REQUIRED" ? `limit-service: the tree was built ACTIVE, so no node needs a release — a CAD limit release is a record for the audit trail${rel.releasedBy.length ? `; a node release by ${rel.releasedBy.join(", ")} is recorded, ${when}` : ""}.`
      : rel.posture === "NO_TREE" ? "limit-service: no limit tree is built for this deal yet."
      : rel.meaning;
  }
  const state: S2dState = !recorded ? "NOT_MET"
    : relF.s === "failed" || rel?.posture === "UNKNOWN" ? "NOT_STATED"
    : rel?.posture === "REQUIRED_AWAITING" ? "BLOCKED"
    : "MET";
  return {
    state, code: state === "BLOCKED" ? "REQUIRED_AWAITING" : undefined,
    chip: rel ? postureChip(cs, rel) : c ? <StatusChip status={cadStatus} /> : undefined,
    text: <>{cadPart} {limitPart}</>,
    link: c ? <NavLink showDisabled to="cad" opts={{ focus: `case:${c.id}` }}>CAD case #{c.id}</NavLink> : undefined,
  };
}

function availableLine(cs: CaseStateResult, declined: boolean, cp: string | undefined): Line {
  const f = cs.facts.release;
  const note = "the CP gate below is a separate gate on each drawdown";
  const link = <NavLink showDisabled to="limits" opts={cp ? { cp } : undefined}>Limits</NavLink>;
  const pending = unread(f, "release", declined);
  if (pending) return { ...pending, note };
  const r = ok(f);
  if (!r || r.posture === "NO_TREE") return { state: "NOT_MET", text: "No limit tree is built for this deal: there is nothing to draw against yet.", note, link };
  if (r.posture === "UNKNOWN") return { state: "NOT_STATED", text: r.meaning, note, link };
  // tone override: ACTIVE n of m is a count of node statuses, toned by what it means for utilisation
  const chip = (tone: Tone) => <StatusChip status="ACTIVE" tone={tone} label={`ACTIVE ${r.active} OF ${r.totalNodes}`} />;
  if (r.posture === "NOT_REQUIRED") {
    return { state: "MET", chip: chip("ok"), note, link,
      text: `ACTIVE ${r.active} of ${plural(r.totalNodes, "node")}: built ACTIVE — drawable before release (release_required_for_utilisation was off when the tree was built).` };
  }
  if (r.posture === "REQUIRED_AWAITING") {
    return { state: "BLOCKED", code: "REQUIRED_AWAITING", chip: chip("bad"), note, link,
      text: `ACTIVE ${r.active} of ${plural(r.totalNodes, "node")}: ${plural(r.awaitingRelease, "node")} still SANCTIONED — utilisation is refused until they are released.` };
  }
  return { state: "MET", chip: chip("ok"), note, link,
    text: `ACTIVE ${r.active} of ${plural(r.totalNodes, "node")}: every SANCTIONED node is released.` };
}

function cpGateLine(cs: CaseStateResult, declined: boolean): Line {
  const f = cs.facts.cpGates;
  const source = "decision-service's own gate per main-line facility (canDrawdown), quoted — not predicted";
  const link = <NavLink showDisabled to="disbursement">Disbursement & CPs</NavLink>;
  const pending = unread(f, "cpGates", declined);
  if (pending) return { ...pending, note: source };
  const g = ok(f);
  if (!g || (g.gates.length === 0 && g.failed.length === 0 && g.notRead === 0)) {
    return { state: "STATED", text: "No main-line facility to gate.", note: source, link };
  }
  const shut = g.gates.filter((x) => x.canDrawdown === false);
  const open = g.gates.filter((x) => x.canDrawdown === true);
  const state: S2dState = shut.length ? "BLOCKED" : open.length === g.gates.length && !g.failed.length && !g.notRead ? "MET" : "NOT_STATED";
  return {
    state, code: shut.length ? shut[0].blockers[0]?.code || "CP_GATE" : undefined, note: source, link,
    text: (
      <ul className="hub-list s2d-gates">
        {g.gates.map((x) => (
          <li key={x.facilityRef} data-cp-gate={x.facilityRef}>
            <span className="ref">{x.facilityRef}</span>: {x.mandatoryOpen ?? "?"} of {x.mandatoryTotal ?? "?"} mandatory condition(s) open ·{" "}
            {x.canDrawdown === true
              ? <StatusChip status="ELIGIBLE" label="CAN DRAW" />
              : x.canDrawdown === false
                ? <StatusChip status="BLOCKED" label="GATE SHUT" />
                : <StatusChip status="NOT_STATED" label="NOT STATED" />}
            {x.blockers.length > 0 && <span className="small muted"> — {x.blockers.map((b) => `${b.code}${b.title ? `: ${b.title}` : ""}`).join("; ")}</span>}
          </li>
        ))}
        {g.failed.map((x) => <li key={`f-${x.facilityRef}`}><span className="ref">{x.facilityRef}</span>: not stated — the gate could not be read ({x.error})</li>)}
        {g.notRead > 0 && <li>{plural(g.notRead, "more facility", "more facilities")} not read here (the case reads at most six gates).</li>}
      </ul>
    ),
  };
}

function drawdownLine(cs: CaseStateResult, declined: boolean): Line {
  const f = cs.facts.drawdowns;
  const note = "amounts per currency, as recorded — never added across currencies";
  const link = <NavLink showDisabled to="disbursement">Disbursement & CPs</NavLink>;
  const pending = unread(f, "drawdowns", declined);
  if (pending) return { ...pending, note };
  const rows: DrawdownFact[] = ok(f) ?? [];
  if (rows.length === 0) return { state: "NOT_MET", text: "No drawdown is requested yet.", note, link };
  const latest = [...rows].sort((a, b) => b.id - a.id)[0];
  const released = rows.filter((x) => up(x.status) === "RELEASED");
  const perCcy = new Map<string, { n: number; amount: number | null }>();
  for (const x of released) {
    const k = x.currency ?? "currency not stated";
    const cur = perCcy.get(k) ?? { n: 0, amount: 0 };
    cur.n += 1;
    cur.amount = cur.amount == null || x.amount == null ? null : cur.amount + x.amount;
    perCcy.set(k, cur);
  }
  const drawn = [...perCcy.entries()].map(([ccy, v]) =>
    `${v.amount == null || ccy === "currency not stated" ? `${ccy}: amount not stated` : fmt.money(v.amount, ccy)} (${plural(v.n, "drawdown")})`);
  return {
    state: released.length ? "MET" : "STATED",
    chip: <StatusChip status={up(latest.status)} label={`LATEST · ${human(latest.status)}`} />,
    text: <>{plural(rows.length, "drawdown")} · latest #{latest.drawdownNo ?? latest.id} {human(latest.status)}
      {latest.facilityRef ? <> on <span className="ref">{latest.facilityRef}</span></> : null}
      {latest.amount != null && latest.currency ? <> · {fmt.money(latest.amount, latest.currency)}</> : <> · amount not stated</>}.{" "}
      {released.length ? <>Drawn (RELEASED): {drawn.join(" · ")}.</> : <>Nothing is drawn yet (no RELEASED drawdown).</>}</>,
    note, link,
  };
}

/* ------------------------------------------------------------------ the card */

/** The seven lines, each with the record it is quoted from (named on the line, beside its link). */
const LINES: { key: string; label: string; source: string }[] = [
  { key: "sanctioned", label: "Sanctioned", source: "the credit decision of record" },
  { key: "documentation", label: "Documentation complete", source: "the CAD case" },
  { key: "perfection", label: "Security perfection", source: "the security perfection cases" },
  { key: "release", label: "Release recorded", source: "the CAD case and limit-service's release status" },
  { key: "available", label: "Available to draw", source: "limit-service's node statuses" },
  { key: "cp-gate", label: "CP gate", source: "the conditions-precedent gate" },
  { key: "drawdown", label: "First drawdown", source: "the drawdowns" },
];

/**
 * Sanction to draw — the seven facts as seven lines (`[data-s2d=<key>][data-state]`), never merged. Exported
 * so another screen can host the same facts (e.g. the CAD page, later).
 */
export function SanctionToDrawCard({ cs }: { cs: CaseStateResult }) {
  const stage = cs.state.stages.find((x) => x.key === "release");
  const d = cs.facts.decision;
  const declined = d.s === "ok" && up(d.v.status) === "DECIDED" && up(d.v.outcome) === "DECLINE";
  const cp = cs.deal?.counterpartyRef ? String(cs.deal.counterpartyRef) : undefined;
  const lines: Record<string, Line> = {
    sanctioned: sanctionedLine(cs),
    documentation: documentationLine(cs, declined),
    perfection: perfectionLine(cs, declined),
    release: releaseRecordedLine(cs, declined),
    available: availableLine(cs, declined, cp),
    "cp-gate": cpGateLine(cs, declined),
    drawdown: drawdownLine(cs, declined),
  };
  return (
    <Card title="Sanction to draw" sub="Seven facts from seven records: sanctioned ≠ documentation complete ≠ release recorded ≠ available to draw ≠ drawn.">
      <div className="stack" data-stage-summary="release" data-s2d-card="">
        {stage && (
          <div className="s2d-stage">
            {/* tone override: the stage status tone is the case rules' (STAGE_TONE) */}
            <StatusChip status={stage.status} tone={STAGE_TONE[stage.status]} label={stage.label} />
            <span className="small">{codeLead(stage.code, stage.detail) ? <b>{codeLead(stage.code, stage.detail)}: </b> : null}{stage.detail}</span>
          </div>
        )}
        <div className="s2d">
          {LINES.map(({ key, label, source }) => {
            const l = lines[key];
            return (
              <div key={key} className="s2d-row" data-s2d={key} data-state={l.state}>
                <div className="s2d-k">{label}</div>
                <div className="s2d-v">
                  <div className="s2d-head">
                    {/* tone override: the line's own state word (a condition met / not yet / blocked, or a stated fact) */}
                    <StatusChip status={l.state} tone={S2D_TONE[l.state]} label={l.code ? `${S2D_WORD[l.state]} · ${l.code}` : S2D_WORD[l.state]} />
                    {l.chip}
                  </div>
                  <div className="s2d-text">{l.text}</div>
                  {/* the source is words beside the link, so the link sits in a sentence (tap-target inline rule) */}
                  <div className="small muted s2d-src">From {source}{l.note ? <> — {l.note}</> : null}{l.link ? <> · open {l.link}</> : null}</div>
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </Card>
  );
}
