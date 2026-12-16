/**
 * hub-monitoring — the Monitoring stage summary (docs/CASE-NAV-PLAN.md §6.3; UI contract §17), rendered in the case
 * frame's stage summary strip (pages/hub-strip.tsx; the hub pages are retired).
 *
 * ObligationsCard: what the sanction left to monitor, each part quoted from its own record —
 *   covenants of record   decision.covenants, each with ADDED / CHANGED AFTER SANCTION against the sanction
 *                         of record (sanctionOf over decision.history; the latest decision when the history
 *                         read fails, said so)
 *   covenant tests        tracking.list: BREACHED / OVERDUE schedules and the next stated test date
 *   MER items             the case state's MER facts: by status, open items with owner and due date
 *   conditions            the sanction's free-text conditions, verbatim — NOT materialised as monitoring items
 *   collections           the case state's collections cases (open ones listed)
 *   rating reviews        the case state's rating reviews (due / overdue / escalated listed)
 *   EWS signals           portfolio.signals (a read; no scan), DegradedNotice on failure
 * Hub-only reads (covenants, schedules, history, signals) go through case-header's shared() under the case
 * keys (`cov|…`, `sched|…` are the case state's own), and only once the deal is sanctioned (gating on
 * SANCTION, never on release — a sanctioned but unreleased deal's obligations are never hidden).
 * Nothing is computed across records. It never writes (lint nba-no-write): its only controls are links.
 * Out of the viewer's workspace scope (§4) it renders ONE Notice and nothing else.
 */
import type { ReactNode } from "react";
import { decision, fmt, portfolio, tracking } from "../api";
import { StageSummaryPlaceholder } from "../case-frame";
import { caseKey, maybe, useBump, useRead, type CaseRead } from "../case-header";
import { codeLead, isPostSanction, SOURCE_LABEL, STAGE_TONE, type CaseSource, type Fact } from "../case-rules";
import type { CaseStateResult, StageSummaryProps } from "../case-state";
import { Card, DegradedNotice, NavLink, Notice, Panel, StatusChip } from "../ui";
import {
  AddedAfterSanctionChip, ChangedAfterSanctionChip, addedAfterSanction, changedAfterSanction, statesChanges,
} from "./covenant-sanction";
import { sanctionOf } from "./rating-grades";
import "./hub-post.css";
import { HubLayout, type HubTile } from "./hub-layout";

export default function MonitoringSummary({ reference, cs, inScope, readiness }: StageSummaryProps) {
  if (!inScope) return <StageSummaryPlaceholder stage="monitoring" cs={cs} inScope={false} />;
  const stage = cs.state.stages.find((x) => x.key === "monitoring");
  return (
    <HubLayout stage="monitoring" tiles={monitoringTiles(cs)} readiness={readiness}
      status={stage ? <>{stage.detail}</> : <>Reading the case…</>}
      detailsLabel="Show all obligations — covenants, tests, conditions, MER items, collections, reviews and signals">
      <ObligationsCard reference={reference} cs={cs} />
    </HubLayout>
  );
}

/** The headline tiles: what the sanction left to watch, each a count of its own records (never a sum of amounts). */
function monitoringTiles(cs: CaseStateResult): HubTile[] {
  const f = cs.facts;
  const d = f.decision.s === "ok" ? f.decision.v : null;
  const dealStatus = f.deal.s === "ok" ? f.deal.v.status : null;
  if (f.decision.s === "loading" || f.decision.s === "failed" || !isPostSanction(d, dealStatus)) return [];
  const rows = <T,>(x: Fact<T[]>): T[] | null => (x.s === "ok" ? x.v : x.s === "none" ? [] : null);
  const covs = f.covenants.s === "ok" ? f.covenants.v : null;
  const sched = rows(f.schedules);
  const mer = rows(f.mer);
  const coll = rows(f.collections);
  const rrev = rows(f.ratingReviews);
  const merOpen = mer ? mer.filter((m) => MER_OPEN.has(up(m.status))) : null;
  const merLate = mer ? mer.filter((m) => up(m.status) === "OVERDUE" || up(m.status) === "ESCALATED").length : 0;
  const testsAttn = sched ? sched.filter((x) => SCHED_ATTN.has(up(x.status))).length : 0;
  const collOpen = coll ? coll.filter((c) => COLL_OPEN.has(up(c.status))).length : null;
  const rrevOpen = rrev ? rrev.filter((r) => RREV_OPEN.has(up(r.status))).length : null;
  const n = (v: number | null | undefined) => (v == null ? "—" : String(v));
  return [
    { key: "covenants", label: "Covenants", value: n(covs?.count ?? (f.covenants.s === "none" ? 0 : null)),
      note: sched == null ? "of record" : sched.length ? `${plural(sched.length, "test")} scheduled${testsAttn ? ` · ${testsAttn} need attention` : ""}` : "no test scheduled",
      tone: testsAttn ? "bad" : undefined, to: "covenants" },
    { key: "mer", label: "MER items", value: n(merOpen?.length), note: mer ? `open · ${plural(mer.length, "item")} on the register` : undefined,
      tone: merLate ? "bad" : merOpen && merOpen.length ? "warn" : merOpen ? "ok" : undefined, to: "monitoring" },
    { key: "reviews", label: "Rating reviews", value: n(rrevOpen), note: rrev ? (rrev.length ? `open · ${rrev.length} raised` : "none raised") : undefined,
      tone: rrevOpen ? "warn" : undefined, to: "exceptions" },
    { key: "collections", label: "Collections", value: n(collOpen), note: coll ? (coll.length ? `open · ${coll.length} case(s)` : "no case opened") : undefined,
      tone: collOpen ? "bad" : undefined },
  ];
}

const human = (s: unknown) => String(s ?? "").replace(/_/g, " ").trim();
const up = (s: unknown) => String(s ?? "").trim().toUpperCase();
const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const arr = (v: unknown): any[] => (Array.isArray(v) ? v : []);

const SCHED_ATTN = new Set(["BREACHED", "OVERDUE"]);
const SCHED_LIVE = new Set(["SCHEDULED", "COMPLIANT", "EXTENDED"]);
const MER_OPEN = new Set(["OPEN", "SUBMITTED", "OVERDUE", "ESCALATED"]);
const COLL_OPEN = new Set(["OPEN", "RESTRUCTURED", "LEGAL"]);
const RREV_OPEN = new Set(["DUE", "OVERDUE", "ESCALATED"]);

/** Counts by status as chips (each status's own tone). */
function Counts({ rows, empty }: { rows: { status: string }[]; empty: string }) {
  if (rows.length === 0) return <span className="small muted">{empty}</span>;
  const by = new Map<string, number>();
  for (const r of rows) by.set(up(r.status) || "NOT_STATED", (by.get(up(r.status) || "NOT_STATED") ?? 0) + 1);
  return <span className="obl-counts">{[...by.entries()].map(([s, n]) => <StatusChip key={s} status={s} label={`${human(s)} · ${n}`} />)}</span>;
}

/** A case-state fact that is not a record (reading / failed / gated off), as one line. */
function factGap(f: Fact<unknown>, source: CaseSource): ReactNode | null {
  if (f.s === "loading") return <span className="small muted">Reading {SOURCE_LABEL[source]}…</span>;
  if (f.s === "failed") return <DegradedNotice source={SOURCE_LABEL[source]} error={f.error}>not stated: this part is not shown</DegradedNotice>;
  if (f.s === "skipped") return <span className="small muted">Opens after sanction.</span>;
  return null;
}

/** A hub-only read that is not an answer yet (reading / failed), as one line. */
function readGap(r: CaseRead<unknown>, source: string, failedText: string): ReactNode | null {
  if (r.loading) return <span className="small muted">Reading {source}…</span>;
  if (r.error) return <DegradedNotice source={source} error={r.error}>{failedText}</DegradedNotice>;
  return null;
}

/**
 * Obligations — exported so another screen can host the same facts. `reference` is the case's deal.
 */
export function ObligationsCard({ reference, cs }: { reference: string; cs: CaseStateResult }) {
  const stage = cs.state.stages.find((x) => x.key === "monitoring");
  const d = cs.facts.decision;
  const dv = d.s === "ok" ? d.v : null;
  const dealStatus = cs.facts.deal.s === "ok" ? cs.facts.deal.v.status : null;
  const post = d.s !== "loading" && d.s !== "failed" && isPostSanction(dv, dealStatus);
  const declined = !!dv && up(dv.status) === "DECIDED" && up(dv.outcome) === "DECLINE";

  // Hub-only reads, shared with the case state's keys where it reads the same endpoint (cov, sched).
  const version: string | undefined = cs.deal?.status ?? undefined;
  const bump = useBump(reference);
  const key = (kind: string) => (post ? caseKey(kind, reference, version, bump) : null);
  const sub = (kind: string) => (post ? `${kind}|${reference}` : null);
  const covR = useRead<any[] | null>(key("cov"), sub("cov"), () => maybe(decision.covenants(reference)));
  const schedR = useRead<any[] | null>(key("sched"), sub("sched"), () => maybe(tracking.list(reference)));
  const histR = useRead<any[] | null>(key("dhist"), sub("dhist"), () => maybe(decision.history(reference)));
  const ewsR = useRead<any[] | null>(key("ews"), sub("ews"), () => maybe(portfolio.signals(reference)));

  const head = stage && (
    <div className="s2d-stage">
      {/* tone override: the stage status tone is the case rules' (STAGE_TONE) */}
      <StatusChip status={stage.status} tone={STAGE_TONE[stage.status]} label={stage.label} />
      <span className="small">{codeLead(stage.code === "ATTENTION" ? null : stage.code, stage.detail) ? <b>{codeLead(stage.code, stage.detail)}: </b> : null}{stage.detail}</span>
    </div>
  );

  if (!post) {
    return (
      <Card title="Obligations">
        <div className="stack" data-stage-summary="monitoring" data-obligations="pre-sanction">
          {head}
          <Notice kind="info">
            {declined
              ? "Not applicable: the credit decision declined the deal, so nothing is monitored."
              : "Monitoring opens once the credit decision sanctions the deal: the covenants of record, covenant tests, MER items, conditions of sanction, collections cases, rating reviews and early-warning signals are read from then on."}
          </Notice>
        </div>
      </Card>
    );
  }

  // The sanction of record: the latest approving DECIDED decision in the history (the latest decision when
  // the history read failed — said so below).
  const sanction = sanctionOf(histR.error ? null : histR.data, cs.decisionRow);
  const conditions: string[] = arr(sanction?.conditions).filter((c) => typeof c === "string" && c.trim());

  return (
    <Card title="Obligations" sub="What the sanction left to monitor, each from its own record. Monitoring continues while the facility is live.">
      <div className="obl" data-stage-summary="monitoring" data-obligations="">
        {head}
        {cs.state.contradiction && <Notice kind="warn">{cs.state.contradiction}</Notice>}

        <Panel title="Covenants of record">
          <div className="stack" data-obl="covenants">
            {readGap(covR, "The covenants of record", "the covenants are not shown")
              ?? <CovenantList rows={arr(covR.data)} sanction={sanction} historyFailed={!!histR.error} historyError={histR.error} />}
          </div>
        </Panel>

        <Panel title="Covenant tests">
          <div className="stack" data-obl="schedules">
            {readGap(schedR, "The covenant test schedules", "the covenant tests are not shown") ?? <ScheduleList rows={arr(schedR.data)} />}
          </div>
        </Panel>

        <Panel title="Conditions of sanction">
          <div className="stack" data-obl="conditions">
            {!sanction
              ? <span className="small muted">No sanction of record yet{histR.error ? " (the decision history could not be read)" : ""}.</span>
              : conditions.length === 0
                ? <span className="small muted">Credit decision #{sanction.id ?? "—"} records no condition.</span>
                : <ol className="hub-list obl-list">{conditions.map((c, i) => <li key={i}>{c}</li>)}</ol>}
            <div className="small muted obl-note">
              Free text as recorded on the sanction{sanction ? ` (credit decision #${sanction.id ?? "—"})` : ""}: not materialised as monitoring items (CR-06) — no covenant, MER item or test schedule is created from it.
            </div>
          </div>
        </Panel>

        <Panel title="MER items">
          <div className="stack" data-obl="mer">
            {factGap(cs.facts.mer, "mer") ?? <MerList rows={cs.facts.mer.s === "ok" ? cs.facts.mer.v : []} />}
          </div>
        </Panel>

        <Panel title="Collections">
          <div className="stack" data-obl="collections">
            {factGap(cs.facts.collections, "collections") ?? <CollectionsList rows={cs.facts.collections.s === "ok" ? cs.facts.collections.v : []} />}
          </div>
        </Panel>

        <Panel title="Rating reviews">
          <div className="stack" data-obl="rating-reviews">
            {factGap(cs.facts.ratingReviews, "ratingReviews") ?? <ReviewList rows={cs.facts.ratingReviews.s === "ok" ? cs.facts.ratingReviews.v : []} />}
          </div>
        </Panel>

        <Panel title="Early-warning signals">
          <div className="stack" data-obl="ews">
            {readGap(ewsR, "Early-warning signals (portfolio-service)", "the signals are not shown; the Deal Workspace's Book & monitor lists them")
              ?? <SignalList rows={arr(ewsR.data)} />}
          </div>
        </Panel>

        <div className="small muted">
          Book-wide RAROC tracking is on <NavLink showDisabled to="rarocrollup" withoutDeal>RAROC Roll-ups</NavLink> (All screens).
        </div>
      </div>
    </Card>
  );
}

/* ------------------------------------------------------------------ the parts */

function CovenantList({ rows, sanction, historyFailed, historyError }: { rows: any[]; sanction: any | null; historyFailed: boolean; historyError: string | null }) {
  const live = rows.filter((c) => c && typeof c === "object");
  const added = live.filter((c) => !!addedAfterSanction(c, sanction)).length;
  const changed = live.filter((c) => !!changedAfterSanction(c, sanction)).length;
  return (
    <>
      <div className="small">
        {plural(live.length, "covenant")} of record
        {sanction ? <> · {added} added and {statesChanges(live) ? `${changed} changed` : "changes NOT STATED"} after the sanction of record (credit decision #{sanction.id ?? "—"}, decided {fmt.date(sanction.decidedAt)})</> : <> · no sanction of record to compare against</>}.
      </div>
      {historyFailed && (
        <DegradedNotice source="The decision history" error={historyError}>the sanction of record is taken from the latest decision</DegradedNotice>
      )}
      {live.length === 0 ? <span className="small muted">No covenant is recorded on this deal.</span> : (
        <ul className="hub-list obl-list">
          {live.map((c) => (
            <li key={String(c.id)} data-covenant={String(c.id)}>
              <b>{human(c.metric) || "metric not stated"} {c.operator ?? ""} {c.threshold ?? ""}</b>
              {" · "}{human(c.testFrequency) || "frequency not stated"}{c.covenantType ? ` · ${human(c.covenantType)}` : ""}
              {c.active === false && <> {" "}<StatusChip status="DISABLED" label="INACTIVE" /></>}
              {" "}<AddedAfterSanctionChip a={addedAfterSanction(c, sanction)} />
              <ChangedAfterSanctionChip a={changedAfterSanction(c, sanction)} />
            </li>
          ))}
        </ul>
      )}
      {!statesChanges(live) && live.length > 0 && (
        <div className="small muted obl-note">A change after sanction is NOT STATED: the covenant read carries no updatedAt, so only additions are marked.</div>
      )}
      <div className="small"><NavLink showDisabled to="covenants">Covenants</NavLink> holds the tests, remediation and approvals.</div>
    </>
  );
}

function ScheduleList({ rows }: { rows: any[] }) {
  const live = rows.filter((x) => x && typeof x === "object").map((x) => ({ ...x, status: up(x.status) }));
  const attn = live.filter((x) => SCHED_ATTN.has(x.status));
  const next = live.filter((x) => SCHED_LIVE.has(x.status) && typeof x.currentDueDate === "string")
    .sort((a, b) => String(a.currentDueDate).localeCompare(String(b.currentDueDate)))[0];
  return (
    <>
      <Counts rows={live} empty="No covenant test is scheduled on this deal." />
      {attn.length > 0 && (
        <ul className="hub-list obl-list">
          {attn.map((x) => (
            <li key={String(x.id)} data-schedule={String(x.id)}>
              {human(x.metric) || `schedule #${x.id}`} test <StatusChip status={x.status} /> · due {fmt.date(x.currentDueDate)}
              {x.lastTestedAt ? ` · last tested ${fmt.date(x.lastTestedAt)}` : ""} · <NavLink showDisabled to="covenants" opts={{ focus: `schedule:${x.id}` }}>open the test</NavLink>
            </li>
          ))}
        </ul>
      )}
      <div className="small">
        {next ? <>Next test due {fmt.date(next.currentDueDate)} ({human(next.metric) || `schedule #${next.id}`}, as the schedule states).</>
          : live.length ? "No upcoming test date is stated by a live schedule." : null}
      </div>
    </>
  );
}

function MerList({ rows }: { rows: { id: number; status: string; owner: string | null; itemType: string | null; dueDate: string | null }[] }) {
  const open = rows.filter((x) => MER_OPEN.has(up(x.status)));
  return (
    <>
      <Counts rows={rows} empty="No MER item is raised on this deal." />
      {open.length > 0 && (
        <ul className="hub-list obl-list">
          {open.map((x) => (
            <li key={x.id} data-mer={x.id}>
              MER #{x.id} {human(x.itemType) || "item"} <StatusChip status={up(x.status)} /> · owner {x.owner ?? "not stated"} · due {x.dueDate ? fmt.date(x.dueDate) : "not stated"} ·{" "}
              <NavLink showDisabled to="monitoring" opts={{ focus: `item:${x.id}` }}>open the item</NavLink>
            </li>
          ))}
        </ul>
      )}
      {rows.length > 0 && open.length === 0 && <span className="small muted">Every MER item is cleared or waived.</span>}
    </>
  );
}

function CollectionsList({ rows }: { rows: { id: number; status: string; assignedTo: string | null }[] }) {
  const open = rows.filter((x) => COLL_OPEN.has(up(x.status)));
  return (
    <>
      <Counts rows={rows} empty="No collections case is opened on this deal." />
      {open.length > 0 && (
        <ul className="hub-list obl-list">
          {open.map((x) => (
            <li key={x.id} data-collections={x.id}>
              Collections case #{x.id} <StatusChip status={up(x.status)} /> · {x.assignedTo ? `assigned to ${x.assignedTo}` : "unassigned"} ·{" "}
              <NavLink showDisabled to="workspace" opts={{ focus: `section:collections:${x.id}` }}>open the case</NavLink>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

function ReviewList({ rows }: { rows: { id: number; status: string; dueDate: string | null }[] }) {
  const open = rows.filter((x) => RREV_OPEN.has(up(x.status)));
  return (
    <>
      <Counts rows={rows} empty="No rating review is raised on this deal." />
      {open.length > 0 && (
        <ul className="hub-list obl-list">
          {open.map((x) => (
            <li key={x.id} data-rating-review={x.id}>
              Rating review #{x.id} <StatusChip status={up(x.status)} /> · due {x.dueDate ? fmt.date(x.dueDate) : "not stated"} ·{" "}
              <NavLink showDisabled to="risklab" opts={{ focus: "tab:rating" }}>open the rating</NavLink>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

function SignalList({ rows }: { rows: any[] }) {
  const live = rows.filter((x) => x && typeof x === "object").map((x) => ({ ...x, status: up(x.status) }));
  const open = live.filter((x) => x.status === "OPEN");
  return (
    <>
      <Counts rows={live} empty="No early-warning signal is recorded on this deal." />
      {open.length > 0 && (
        <ul className="hub-list obl-list">
          {open.map((x) => (
            <li key={String(x.id)} data-signal={String(x.id)}>
              {human(x.signalType) || "signal"} {x.severity ? <StatusChip status={up(x.severity)} /> : null} · {x.rationale ?? "no rationale stated"} ·{" "}
              <NavLink showDisabled to="workspace" opts={{ focus: `section:monitor:${x.id}` }}>disposition it</NavLink>
            </li>
          ))}
        </ul>
      )}
      {live.length > 0 && <div className="small muted obl-note">Signals of the portfolio early-warning scan, as recorded; a disposition (REVIEWED / DISMISSED) is recorded with its reviewer, on the Deal Workspace.</div>}
    </>
  );
}
