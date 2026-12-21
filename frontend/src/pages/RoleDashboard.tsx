import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  tasks, queries, counterparty, origination, ipNotes, notings, optimiser, cad, perfection, mer, portfolio,
  masters, inboundMail, collections, ratingReview, counterpartyLifecycle, fmt, opportunities,
} from "../api";
import { canOpen, normaliseType, routeForMaster, useApp } from "../app-context";
import { authorityLabel, meetsAuthority, sameActor } from "../authz";
import { buildViewer } from "../case-next-action";
import { isDemoSuperUser, personaLabel, personasFor, type Persona } from "../role-scope";
import { screenMeta, stageEntry, stageLabel, subjectTypeLabel, type StageKey } from "../screens";
import {
  type AsyncResult, ActorTypeChip, AsyncState, Badge, Button, Card, type Col, DataTable, DegradedNotice, DeterministicBadge,
  EmptyState, Fold, GradeBadge, HumanBadge, KeyValue, Modal, NavLink, Notice, PageHeader, Panel, ProvenanceBadge, SourceBadge, Stat,
  StatGrid, StatusChip, SubjectLink, Tabs, type Tone, humanize, useAsync, useCanOpen, useDeals, useFocus,
} from "../ui";
import { bookMoney } from "./BookShared";
import {
  type Bucket, type CadViewRead, type CaseWorked, type DealLite, type PricingExceptionRead, type QueueRow, type TaskPlace,
  type TileKey, type WorkItemRow,
  ENGINE_STAGE_TO_CASE, TILE_KEYS, ageDays, ageing, bucketCounts, casesIWork, classifyTask, dealRefOf, dealStageOf, engineStageKey,
  engineStale, isEngineItem, isOpenItem, isReturn, narrowCadView, narrowWorkItem, pastDueInBrowser, queueMismatches,
  sortQueue, tileCounts,
} from "./work-items";

/*
 * My Workspace — the role-scoped landing. It is composed from read-only queues; it holds no figure
 * of record and writes nothing. Every queue is a real read (loading / error / empty states, never a
 * swallowed failure), every row deep-links to the screen that resolves it with the row's identity as
 * focus (contract §13.4), and the human gates those screens carry are named on the card.
 *
 * Case-led navigation (docs/CASE-NAV-PLAN.md §9): the WorkItem queue is "What needs my attention?" —
 * each row is placed and classified by pages/work-items.ts from the WorkItem's own taskType, payload,
 * assignee and createdBy (never a per-row case state; the only per-row read is the CAD case view of a
 * VISIBLE CAD row). Workflow-engine stage items are folded away (tracker rows close when their stage closes; the fold is the legacy backstop). Every domain queue card below
 * stays: the WorkItem mirror is best-effort, so where it and a domain card disagree, a Notice says so.
 *
 * Layout (declutter round): the queue leads; the stage tiles and the ageing tiles sit in folds inside it; one row of lane
 * counters follows (the rest behind a fold); then the queues that hold work, in lane order. A queue whose read came back
 * empty moves, with its empty state, into one "Show empty queues" fold; a loading or failed read stays in place. The
 * pipeline breakdowns (deals pipeline, deals to analyse) and the quick links are folded.
 */

type Rows = AsyncResult<any[]>;
const LIMIT = 12;
const up = (s: unknown) => String(s ?? "").toUpperCase();
/** Fetch only for the personas that show the queue; the others never render the card. */
const when = (on: boolean, fn: () => Promise<any[]>) => (on ? fn() : Promise.resolve([] as any[]));

const QUERY_CLOSED = new Set(["RESOLVED", "CLOSED", "CANCELLED", "WITHDRAWN"]);
const PIPELINE = new Set(["INTAKE", "SPREADING", "RATING", "CAPITAL", "PRICING", "PENDING_APPROVAL"]);
const ANALYSIS = new Set(["INTAKE", "SPREADING", "RATING", "CAPITAL", "PRICING"]);
const COLL_CLOSED = new Set(["CURED", "WRITTEN_OFF", "CLOSED"]);
const REVIEW_STATUSES = ["DUE", "OVERDUE", "ESCALATED"];
/** Each lane's most-used screens; a multi-lane identity sees the union (QuickLinks drops what it cannot open). */
const QUICK_LINKS: Record<Persona, string[]> = {
  RELATIONSHIP: ["counterparties", "deals", "ipnotes", "groups"],
  CREDIT: ["cockpit", "committee", "risklab", "commentary", "docgen"],
  RISK: ["risklab", "projections", "pricinglab", "spreading"],
  CAD: ["limits", "disbursement", "drawingpower"],
  PORTFOLIO: ["dashboard", "mis", "customer360", "exports"],
  ADMIN: ["rulepacks", "masters", "governance", "audit", "workflowtracker"],
};

/** Holds the routed role outright, or out-ranks it on the authority ladder (critic 35). */
const holdsOrMeets = (roles: string[], role?: string | null) =>
  !!role && ((roles ?? []).map(up).includes(up(role)) || meetsAuthority(roles, role));
const cadOpen = (c: any) => up(c.status) !== "LIMIT_RELEASED";
const perfOpen = (p: any) => ["OPEN", "IN_PROGRESS"].includes(up(p.status));
/** critic 35: proposed, not yet decided, case still OPEN. */
const writeOffAwaiting = (c: any) => !!c.writeOffProposedBy && !c.writeOffDecidedBy && up(c.status) === "OPEN";
const notingAwaitsMe = (n: any, actor: string, roles: string[]) =>
  up(n.status) === "PENDING_APPROVAL" && holdsOrMeets(roles, n.approverRole) && !sameActor(n.raisedBy, actor);
const pricingAwaitsMe = (x: any, actor: string, roles: string[]) =>
  ["PENDING_L1", "PENDING_L2"].includes(up(x.status)) && holdsOrMeets(roles, x.requiredAuthority)
  && !sameActor(x.proposedBy, actor) && !(up(x.status) === "PENDING_L2" && sameActor(x.approverL1, actor));

/** A persona KPI: loading shows a busy marker (never 0), a failed read shows "—" with the reason. */
function countOf(qs: Rows[], n: () => number): React.ReactNode {
  if (qs.some((q) => q.loading && q.data == null)) return <span className="muted" aria-busy="true" title="Loading">…</span>;
  const failed = qs.find((q) => q.error);
  if (failed) return <span className="muted" title={`Couldn't load — ${failed.error}`}>—</span>;
  return n();
}
/** Jump to a queue card; a card that sits in a closed fold opens it first. */
const scrollTo = (id: string) => {
  const el = document.getElementById(id);
  const fold = el?.closest("details");
  if (fold && !fold.open) fold.open = true;
  el?.scrollIntoView({ behavior: "smooth", block: "start" });
};
/** The counters shown in the one row under the queue; any more sit behind a fold (one row at 1460 px). */
const COUNTER_ROW = 6;

/* ---- per-viewer conveniences (never state of record; storage may be unavailable) ---- */
const TILE_PREF = "helix.home.stageTile";
const BUCKET_PREF = "helix.home.queueTab";
function readPref(key: string, actor: string): string | null {
  try {
    const o = JSON.parse(localStorage.getItem(key) ?? "{}");
    return o && typeof o[actor] === "string" ? o[actor] : null;
  } catch { return null; }
}
function writePref(key: string, actor: string, value: string) {
  try {
    const o = JSON.parse(localStorage.getItem(key) ?? "{}") || {};
    o[actor] = value;
    localStorage.setItem(key, JSON.stringify(o));
  } catch { /* storage unavailable (private window): the choice lasts this visit only */ }
}
type TileChoice = TileKey | "all";
type TabChoice = Bucket | "all";
const isTile = (v: string | null): v is TileChoice => v === "all" || (TILE_KEYS as readonly string[]).includes(v ?? "");
const isTab = (v: string | null): v is TabChoice => v === "all" || v === "mine" || v === "waiting" || v === "blocked";
/** The landing tab: what needs the viewer's own act first (a remembered choice wins). */
const DEFAULT_TAB: TabChoice = "mine";

const narrowAll = (d: any[] | null | undefined): WorkItemRow[] =>
  (d ?? []).map(narrowWorkItem).filter((t): t is WorkItemRow => !!t && isOpenItem(t));
const tileLabel = (k: TileKey) => (k === "other" ? "Other" : stageLabel(k));
const cadCaseIdOf = (t: WorkItemRow): number | null => {
  const k = String(t.taskType ?? "").toUpperCase();
  const v = t.payload.cadCaseId;
  return (k === "CAD_DOCUMENTATION" || k === "CAD_DEVIATION_APPROVAL") && (typeof v === "number" || (typeof v === "string" && /^\d+$/.test(v))) ? Number(v) : null;
};

/**
 * The CAD case views of the CAD rows that are VISIBLE in the queue (plan §9: the only per-row read). Each id is
 * read once per visit and kept, so switching tabs does not re-read; a failed read is kept and stated on the row.
 */
function useCadViews(): { views: Map<number, CadViewRead>; want: (ids: number[]) => void } {
  const [views, setViews] = useState<Map<number, CadViewRead>>(() => new Map());
  const asked = useRef(new Set<number>());
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const want = useCallback((ids: number[]) => {
    const todo = [...new Set(ids)].filter((id) => !asked.current.has(id));
    if (!todo.length) return;
    todo.forEach((id) => asked.current.add(id));
    setViews((m) => { const n = new Map(m); todo.forEach((id) => n.set(id, { s: "loading" })); return n; });
    for (const id of todo) {
      cad.view(id).then(
        (raw) => {
          if (!alive.current) return;
          const v = narrowCadView(raw);
          setViews((m) => new Map(m).set(id, v ? { s: "ok", v } : { s: "failed", error: "the CAD case view states no case" }));
        },
        (e: any) => { if (alive.current) setViews((m) => new Map(m).set(id, { s: "failed", error: String(e?.message ?? e) })); },
      );
    }
  }, []);
  return { views, want };
}

export default function RoleDashboard() {
  const app = useApp();
  const { actor, roles } = app;
  // P1-WS-a: one lane per held role, unioned — never a see-all collapse to ADMIN. Nav scope is separate.
  const lanes = personasFor(actor, roles);
  const demoSuper = isDemoSuperUser(actor);
  const isRel = lanes.includes("RELATIONSHIP");
  const isCredit = lanes.includes("CREDIT");
  const isRisk = lanes.includes("RISK");
  const isCad = lanes.includes("CAD");
  const isPortfolio = lanes.includes("PORTFOLIO");
  const isAdmin = lanes.includes("ADMIN");
  const showMail = isRel || isCad || isAdmin;
  const showWriteOffs = isCredit || isPortfolio || isAdmin;
  const showReviews = isRisk || isCredit || isPortfolio || isAdmin;
  const showRerate = isRisk || isRel || isCredit || isAdmin;
  const canMasters = useCanOpen("masters");
  // Master approvals are not a role lane: the server gates them on checker ≠ maker only (no role), so
  // the queue follows access to the screen that resolves it (Master Data), as well as the ADMIN lane.
  const showMasters = isAdmin || canMasters;

  // ---- always-on "my work": my own task inbox and the query threads addressed to me ----
  const [scope, setScope] = useState<"self" | "team">("self");
  const myTasks = useAsync(() => tasks.inbox(actor), [actor]);
  // Team scope folds in my direct reports (USER_HIERARCHY); fetched only while that tab is open.
  const teamTasks = useAsync(() => when(scope === "team", () => tasks.inbox(actor, "team", actor)), [actor, scope]);
  const taskLane = scope === "team" ? teamTasks : myTasks;
  const myQueries = useAsync(() => queries.list({ addressee: actor }, "decision", actor), [actor]);
  const coll = useAsync(() => collections.list(), []);
  const [openQuery, setOpenQuery] = useState<string | null>(null);
  useFocus("query", (v) => setOpenQuery(v));

  // ---- persona queues ----
  const dep = [actor, lanes.join("|"), showMasters];
  const deals = useAsync(() => when(isRel || isRisk || isCredit, () => origination.list()), dep);
  const cps = useAsync(() => when(isRel, () => counterparty.list()), dep);
  const notes = useAsync(() => when(isRel, () => ipNotes.list()), dep);
  // F4: the RM's book scored on the governed OPPORTUNITY_SCORING policy (deterministic, advisory; contacts no one)
  const opps = useAsync(() => when(isRel, () => opportunities.book(undefined, actor).then((b: any) => (b?.obligors ?? []) as any[])), dep);
  const pendNotings = useAsync(() => when(isCredit, () => notings.list({ status: "PENDING_APPROVAL" })), dep);
  const pendPricing = useAsync(() => when(isCredit, () => optimiser.pendingExceptions()), dep);
  const cadCases = useAsync(() => when(isCredit || isCad, () => cad.inbox()), dep);
  const perfCases = useAsync(() => when(isCad, () => perfection.list()), dep);
  const merInbox = useAsync(() => when(isCad, () => mer.inbox(actor)), dep);
  const watch = useAsync(() => when(isPortfolio, () => portfolio.watchlist()), dep);
  const pendMasters = useAsync(() => when(showMasters, () => masters.pending()), dep);
  const mail = useAsync(() => when(showMail, () => inboundMail.list("RECEIVED")), dep);
  const mailMode = useAsync(() => (showMail ? inboundMail.mode() : Promise.resolve(null)), dep);
  const reviews = useAsync(() => when(showReviews, () =>
    Promise.all(REVIEW_STATUSES.map((status) => ratingReview.list({ status }))).then((a) => a.flat())), dep);
  const rerate = useAsync(() => when(showRerate, () => counterpartyLifecycle.allRerateFlags({ status: "OPEN" })), dep);

  const openQueries = (d: any[]) => d.filter((q) => !QUERY_CLOSED.has(up(q.status)));
  const myColl = (d: any[]) => d.filter((c) => sameActor(c.assignedTo, actor) && !COLL_CLOSED.has(up(c.status)));
  const writeOffsForMe = (d: any[]) => d.filter((c) =>
    writeOffAwaiting(c) && meetsAuthority(roles, c.writeOffAuthority ?? c.requiredAuthority) && !sameActor(c.writeOffProposedBy, actor));
  const awaitingDecision = (d: any[]) => d.filter((x) => up(x.status) === "PENDING_APPROVAL");
  const myCps = (d: any[]) => d.filter((c) => sameActor(c.rmId, actor));
  const pipeline = (d: any[]) => d.filter((x) => PIPELINE.has(up(x.status)));
  const toAnalyse = (d: any[]) => d.filter((x) => ANALYSIS.has(up(x.status)));
  const notingsForMe = (d: any[]) => d.filter((n) => notingAwaitsMe(n, actor, roles));
  const pricingForMe = (d: any[]) => d.filter((x) => pricingAwaitsMe(x, actor, roles));
  const len = (q: Rows, f: (d: any[]) => any[] = (d) => d) => f(q.data ?? []).length;

  // The union of every held lane's quick links, in lane order, without repeats.
  const quick = [...new Set(lanes.flatMap((l) => QUICK_LINKS[l]))];

  // ---- "What needs my attention?" (plan §9): the WorkItem queue, placed and classified per row ----
  const viewer = useMemo(() => buildViewer(app),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [app.actor, app.roles, app.workspace, app.aiEnabled]);
  // The deal list (session-cached) names each row's counterparty and recorded status; a failure is stated.
  const dealStore = useDeals();
  const dealsByRef = useMemo(() => new Map<string, any>(dealStore.deals.map((d: any) => [String(d?.reference), d])), [dealStore.deals]);
  const dealsRead = !dealStore.loading && !dealStore.error;
  const laneItems = useMemo(() => narrowAll(taskLane.data), [taskLane.data]);
  const selfItems = useMemo(() => narrowAll(myTasks.data), [myTasks.data]);
  const domainItems = useMemo(() => laneItems.filter((t) => !isEngineItem(t)), [laneItems]);
  const engineItems = useMemo(() => laneItems.filter(isEngineItem), [laneItems]);
  const pricingById = useMemo(() => new Map<number, PricingExceptionRead>((pendPricing.data ?? [])
    .map((x: any) => [Number(x?.id), { status: x?.status ?? null, approverL1: x?.approverL1 ?? null }])), [pendPricing.data]);
  const { views: cadViews, want: wantCadViews } = useCadViews();
  const rows: QueueRow[] = domainItems.map((item) => {
    const cid = cadCaseIdOf(item);
    const pid = Number(item.payload.pricingExceptionId);
    return { item, cls: classifyTask(item, viewer, cid != null ? cadViews.get(cid) : undefined, { pricing: Number.isFinite(pid) ? pricingById.get(pid) : undefined }) };
  });
  const [tile, setTileState] = useState<TileChoice>(() => { const v = readPref(TILE_PREF, actor); return isTile(v) ? v : "all"; });
  const [tab, setTabState] = useState<TabChoice>(() => { const v = readPref(BUCKET_PREF, actor); return isTab(v) ? v : DEFAULT_TAB; });
  useEffect(() => {
    const t = readPref(TILE_PREF, actor); setTileState(isTile(t) ? t : "all");
    const b = readPref(BUCKET_PREF, actor); setTabState(isTab(b) ? b : DEFAULT_TAB);
  }, [actor]);
  const setTile = (k: TileChoice) => { setTileState(k); writePref(TILE_PREF, actor, k); };
  const setTab = (k: TabChoice) => { setTabState(k); writePref(BUCKET_PREF, actor, k); };
  const tiles = tileCounts(rows);
  const inTile = tile === "all" ? rows : rows.filter((r) => r.cls.place.stage === tile);
  const counts = bucketCounts(inTile);
  const shown = sortQueue(tab === "all" ? inTile : inTile.filter((r) => r.cls.bucket === tab));
  const visibleCad = shown.slice(0, LIMIT).map((r) => cadCaseIdOf(r.item)).filter((x): x is number => x != null);
  const visibleKey = visibleCad.join(",");
  useEffect(() => { wantCadViews(visibleCad); },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [visibleKey, wantCadViews]);
  const nowMs = Date.now();
  const aged = ageing(rows, nowMs);
  // The WorkItem mirror is best-effort: compare it with each domain card shown above, on the viewer's own rows.
  const okRead = (q: Rows) => !q.loading && !q.error && q.data != null;
  const mismatches = scope === "self" && okRead(myTasks) ? queueMismatches([
    ...(isCredit ? [
      { what: "The decision queue", taskType: "CREDIT_DECISION_APPROVAL", domainLabel: "Deals awaiting my decision", domain: okRead(deals) ? len(deals, awaitingDecision) : null },
      { what: "The noting queue", taskType: "NOTING_APPROVAL", domainLabel: "Notings awaiting my approval", domain: okRead(pendNotings) ? len(pendNotings, notingsForMe) : null },
      { what: "The pricing-exception queue", taskType: "PRICING_EXCEPTION_APPROVAL", domainLabel: "Pricing exceptions awaiting me", domain: okRead(pendPricing) ? len(pendPricing, pricingForMe) : null },
    ] : []),
    ...(isCad ? [{ what: "The CAD documentation queue", taskType: "CAD_DOCUMENTATION", domainLabel: "CAD inbox", domain: okRead(cadCases) ? len(cadCases, (d) => d.filter(cadOpen)) : null }] : []),
  ], selfItems) : [];
  const myCpRefs = useMemo(() => new Set<string>((cps.data ?? []).filter((c: any) => sameActor(c.rmId, actor)).map((c: any) => String(c.reference))), [cps.data, actor]);
  const dealLites: DealLite[] = useMemo(() => dealStore.deals.map((d: any) => ({
    reference: String(d?.reference), counterpartyRef: d?.counterpartyRef ?? null, counterpartyName: d?.counterpartyName ?? null,
    status: d?.status ?? null, updatedAt: d?.updatedAt ?? null,
  })), [dealStore.deals]);
  const worked = casesIWork(selfItems, dealLites, myCpRefs, 12, dealsRead);
  const returns = sortQueue(rows.filter((r) => isReturn(r.item)));

  // The lane counters: each opens its queue card below. (The open-task count is the queue's own "All open (n)" tab.)
  const counters: React.ReactNode[] = [
    <Stat key="queries" label="My open queries / RFIs" value={countOf([myQueries], () => len(myQueries, openQueries))}
      onClick={() => scrollTo("home-queries")} title="Jump to the query threads" />,
    ...(isCredit ? [
      <Stat key="decisions" label="Deals awaiting my decision" value={countOf([deals], () => len(deals, awaitingDecision))}
        onClick={() => scrollTo("home-decisions")} title="Jump to the decision queue" />,
      <Stat key="notings" label="Notings & pricing exceptions awaiting me"
        value={countOf([pendNotings, pendPricing], () => len(pendNotings, notingsForMe) + len(pendPricing, pricingForMe))}
        onClick={() => scrollTo("home-notings")} title="Jump to the approval queues" />,
    ] : []),
    ...(isCad ? [<Stat key="cad" label="Open CAD / perfection cases"
      value={countOf([cadCases, perfCases], () => len(cadCases, (d) => d.filter(cadOpen)) + len(perfCases, (d) => d.filter(perfOpen)))}
      onClick={() => scrollTo("home-cad")} title="Jump to the CAD inbox" />] : []),
    ...(isRel ? [<Stat key="cps" label="My counterparties" value={countOf([cps], () => len(cps, myCps))}
      onClick={() => scrollTo("home-cps")} title="Jump to my counterparties" />] : []),
    ...(isRisk ? [<Stat key="analyse" label="Deals to analyse" value={countOf([deals], () => len(deals, toAnalyse))}
      onClick={() => scrollTo("home-analyse")} title="Jump to the analysis queue" />] : []),
    ...(isPortfolio ? [<Stat key="ews" label="Open EWS signals" value={countOf([watch], () => len(watch))}
      onClick={() => scrollTo("home-ews")} title="Jump to the early-warning watchlist" />] : []),
    ...(showMasters ? [<Stat key="masters" label="Master approvals pending" value={countOf([pendMasters], () => len(pendMasters))}
      onClick={() => scrollTo("home-masters")} title="Jump to the master approval queue" />] : []),
  ];

  // ---- the queues, in lane order. A queue whose read succeeded with nothing in it moves into one "empty queues" fold
  //      (its empty state intact): the page leads with the queues that hold work. Loading and failed reads stay in place.
  const emptyOf = (q: Rows, select?: (d: any[]) => any[]) => okRead(q) && (select ? select(q.data ?? []) : q.data ?? []).length === 0;
  const queueSlots: QueueSlot[] = [
    { key: "cases", group: "mine", empty: okRead(myTasks) && worked.length === 0, node: (
      <Card id="home-cases" title="Cases I am working"
        sub="Deals among my open queue items, then live deals of counterparties I own as RM (at most 12). The stage is from the deal's recorded status; the case's own status is computed in its case frame.">
        <AsyncState q={myTasks} what="your open items" isEmpty={() => worked.length === 0}
          empty={{ title: "No cases in your queue", sub: "A deal appears here once a queue item for it is assigned to you, or you own its counterparty as RM." }}>
          {() => (
            <>
              {!dealsRead && dealStore.error && <DegradedNotice source="The deal list" error={dealStore.error}>counterparty names and stages are not shown</DegradedNotice>}
              <DataTable minimal id="home-cases" columns={caseCols} rows={worked} rowKey={(c) => c.ref} />
            </>
          )}
        </AsyncState>
      </Card>) },
    { key: "returns", group: "mine", empty: okRead(taskLane) && returns.length === 0, node: (
      <Card id="home-returns" title="Returned for rework"
        sub="Open items a send-back reopened to me (rework cycle 1 or more). The returned row itself is closed; this is the fresh item it opened.">
        <AsyncState q={taskLane} what="your returned items" isEmpty={() => returns.length === 0}
          empty={{ title: "Nothing returned for rework", sub: "An item sent back to you appears here with the sender's reason." }}>
          {() => <DataTable minimal id="home-returns" columns={returnCols(dealsByRef, dealsRead, nowMs)} rows={returns.slice(0, LIMIT)} rowKey={(r) => r.item.taskRef} />}
        </AsyncState>
      </Card>) },
    { key: "queries", group: "mine", empty: emptyOf(myQueries, openQueries), node: (
      <QueueCard id="home-queries" title="My queries / RFIs" sub="Open collaboration threads addressed to me. Open one to read the thread."
        q={myQueries} select={openQueries} what="your query threads" cols={queryCols(setOpenQuery, dealsByRef)}
        rowKey={(x) => String(x.queryRef ?? x.id)} onRowClick={(x) => x.queryRef && setOpenQuery(x.queryRef)}
        footer={<span title="A query thread carries no proposal-section key (plan §13)">Linked to the proposal section: NOT STATED</span>}
        empty={{ title: "No open queries", sub: "Queries and RFIs addressed to you appear here." }} />) },
    { key: "collections", group: "mine", empty: emptyOf(coll, myColl), node: (
      <QueueCard id="home-collections" title="My collections cases" sub="Open collections cases assigned to me. A case opens the deal's collections section."
        right={<HumanBadge label="NAMED HUMAN DECIDES" />}
        q={coll} select={myColl} what="your collections cases" cols={collectionCols} rowKey={(c) => String(c.id)}
        empty={{ title: "No collections cases assigned to you", sub: "A case is assigned on the Deal Workspace collections section." }}
        viewAll={<NavLink to="dashboard" kind="chip">Collections book on Portfolio Dashboard →</NavLink>} />) },

    /* ---- RELATIONSHIP ---- */
    ...(isRel ? [
      { key: "cps", group: "rel", empty: emptyOf(cps, myCps), node: (
        <QueueCard id="home-cps" title="My counterparties" sub="Counterparties where I am the relationship manager of record."
          q={cps} select={myCps} what="your counterparties" cols={cpCols} rowKey={(c) => String(c.id ?? c.reference)}
          empty={{ title: "No counterparties assigned to you", sub: "Counterparties you own as RM appear here." }}
          viewAll={<NavLink to="counterparties" kind="chip">View all counterparties →</NavLink>} />) },
      { key: "opportunities", group: "rel", empty: emptyOf(opps), node: (
        <QueueCard id="home-opportunities" title="My book opportunities"
          sub="Obligors I own as RM of record, scored on the governed OPPORTUNITY_SCORING policy, highest first. Advisory: nothing is sent to anyone; I decide."
          right={<DeterministicBadge label="SCORE · GOVERNED POLICY" />}
          q={opps} what="your book opportunities" cols={oppCols} rowKey={(o) => String(o.counterpartyRef)}
          empty={{ title: "No obligor in your book", sub: "ACTIVE obligors you own as RM of record are scored here." }}
          viewAll={<NavLink to="opportunities" kind="chip">Explain every score →</NavLink>} />) },
      { key: "ipnotes", group: "rel", empty: emptyOf(notes), node: (
        <QueueCard id="home-ipnotes" title="In-principle notes" sub="Sponsorship notes that precede a full application."
          q={notes} what="in-principle notes" cols={ipNoteCols} rowKey={(n) => String(n.ipNoteRef ?? n.id)}
          empty={{ title: "No in-principle notes", sub: "Notes raised before a full application appear here." }}
          viewAll={<NavLink to="ipnotes" kind="chip">View all IP notes →</NavLink>} />) },
    ] : []),

    /* ---- CREDIT ---- */
    ...(isCredit ? [
      { key: "decisions", group: "credit", empty: emptyOf(deals, awaitingDecision), node: (
        <QueueCard id="home-decisions" title="Deals awaiting my decision"
          sub="Deals routed for a credit decision and not yet decided. Review and decide on the Decision Cockpit."
          right={<HumanBadge label="DoA-ROUTED" />}
          q={deals} select={awaitingDecision} what="the decision queue" cols={dealCols("cockpit")} rowKey={(d) => String(d.reference)}
          empty={{ title: "No deals awaiting a decision", sub: "A deal appears here once it is routed for approval." }}
          viewAll={<NavLink to="deals" kind="chip">View all deals →</NavLink>} />) },
      { key: "notings", group: "credit", empty: emptyOf(pendNotings, notingsForMe), node: (
        <QueueCard id="home-notings" title="Notings awaiting my approval"
          sub="Submitted notings routed to an authority I hold. Notings I raised are not listed (SoD)."
          right={<HumanBadge label="MAKER-CHECKER" />}
          q={pendNotings} select={notingsForMe} what="notings awaiting approval" cols={notingCols} rowKey={(n) => String(n.notingRef ?? n.id)}
          empty={{ title: "No notings awaiting you", sub: "Notings routed to your authority appear here." }}
          viewAll={<NavLink to="notings" kind="chip">View all notings →</NavLink>} />) },
      { key: "pricing", group: "credit", empty: emptyOf(pendPricing, pricingForMe), node: (
        <QueueCard id="home-pricing" title="Pricing exceptions awaiting me"
          sub="Concessions at L1 or L2 within my authority. Ones I proposed or approved at L1 are not listed (SoD)."
          right={<HumanBadge label="MAKER-CHECKER" />}
          q={pendPricing} select={pricingForMe} what="pricing exceptions" cols={pricingCols} rowKey={(x) => String(x.id)}
          empty={{ title: "No pricing exceptions awaiting you", sub: "Concessions routed to your authority appear here." }} />) },
      // A CREDIT + CAD identity sees the CAD lane's inbox below instead (one card, one #home-cad).
      ...(!isCad ? [{ key: "cad-credit", group: "credit", empty: emptyOf(cadCases, (d) => d.filter(cadOpen)), node: (
        <QueueCard id="home-cad" title="CAD cases" sub="Credit-administration checklists in flight (limit not yet released)."
          q={cadCases} select={(d) => d.filter(cadOpen)} what="CAD cases" cols={cadCols} rowKey={(c) => String(c.id)}
          empty={{ title: "No CAD cases in flight", sub: "A CAD case opens after sanction." }}
          viewAll={<NavLink to="cad" kind="chip">View all on CAD →</NavLink>} />) }] : []),
    ] : []),

    /* ---- CAD / OPERATIONS ---- */
    ...(isCad ? [
      { key: "cad", group: "cad", empty: emptyOf(cadCases, (d) => d.filter(cadOpen)), node: (
        <QueueCard id="home-cad" title="CAD inbox" sub="Documentation checklists, deviations and waivers (limit not yet released)."
          right={<HumanBadge label="SECOND HUMAN CONFIRMS" />}
          q={cadCases} select={(d) => d.filter(cadOpen)} what="the CAD inbox" cols={cadCols} rowKey={(c) => String(c.id)}
          empty={{ title: "No CAD cases in flight", sub: "A CAD case opens after sanction." }}
          viewAll={<NavLink to="cad" kind="chip">View all on CAD →</NavLink>} />) },
      { key: "perfection", group: "cad", empty: emptyOf(perfCases, (d) => d.filter(perfOpen)), node: (
        <QueueCard id="home-perfection" title="Perfection cases" sub="Security / MOE perfection open or in progress."
          q={perfCases} select={(d) => d.filter(perfOpen)} what="perfection cases" cols={perfectionCols} rowKey={(p) => String(p.perfRef ?? p.id)}
          empty={{ title: "No perfection cases open", sub: "A perfection case opens per collateral after sanction." }}
          viewAll={<NavLink to="perfection" kind="chip">View all on Security Perfection (MOE) →</NavLink>} />) },
      { key: "mer", group: "cad", empty: emptyOf(merInbox), node: (
        <QueueCard id="home-mer" title="MER inbox" sub="Deferred documents and renewals I own."
          right={<HumanBadge label="SoD · VERIFIER ≠ SUBMITTER" />}
          q={merInbox} what="your MER items" cols={merCols} rowKey={(x) => String(x.id)}
          empty={{ title: "No MER items owned by you", sub: "Deferred documents and renewals you own appear here." }}
          viewAll={<NavLink to="monitoring" kind="chip">View all on Deferrals & Conditions (MER) →</NavLink>} />) },
    ] : []),

    /* ---- PORTFOLIO ---- */
    ...(isPortfolio ? [{ key: "ews", group: "ews", wide: true, empty: emptyOf(watch), node: (
      <QueueCard id="home-ews" title="Early-warning watchlist"
        sub="EWS signals ranked by score. A named human dispositions each one; nothing is reclassified automatically."
        right={<span className="row gap-6"><DeterministicBadge label="SEVERITY · SCORE" /><HumanBadge label="NAMED HUMAN DECIDES" /></span>}
        q={watch} what="the watchlist" cols={ewsCols} rowKey={(s) => String(s.id)}
        empty={{ title: "No open signals", sub: "The book-wide EWS scan runs from the Portfolio Dashboard." }}
        footer={<span className="row gap-6">Rationale text <ProvenanceBadge /></span>}
        viewAll={<NavLink to="dashboard" kind="chip">Watchlist on Portfolio Dashboard →</NavLink>} />) }] : []),

    /* ---- ADMIN lane, or anyone who can open Master Data (the approval needs checker ≠ maker, no role) ---- */
    ...(showMasters ? [{ key: "masters", group: "masters", wide: true, empty: emptyOf(pendMasters), node: (
      <QueueCard id="home-masters" title="Master approvals pending" sub="Maker-checker queue across the master-data engine. Each row opens its owning screen."
        right={<HumanBadge label="MAKER-CHECKER" />}
        q={pendMasters} what="pending master approvals" cols={masterCols} rowKey={(m) => String(m.id)}
        empty={{ title: "No master approvals pending", sub: "Submitted master records appear here for a checker." }}
        viewAll={canMasters ? <NavLink to="masters" kind="chip">View all on Master Data →</NavLink> : undefined} />) }] : []),

    /* ---- shared queues (P0/P1). The wide tables take the full width. ---- */
    ...(showMail ? [{ key: "mail", group: "mail", wide: true, empty: emptyOf(mail), node: (
      <QueueCard id="home-mail" title="Inbound mail to triage"
        sub="Mail received on the monitored mailbox, awaiting a named human to accept or reject it on the deal's documents."
        right={<span className="row gap-6"><MailSource q={mailMode} /><HumanBadge label="HUMAN CONFIRMS" /></span>}
        q={mail} what="inbound mail" cols={mailCols} rowKey={(m) => String(m.id)}
        empty={{ title: "No inbound mail to triage", sub: "Received mail appears here until it is accepted or rejected." }} />) }] : []),
    ...(showWriteOffs ? [{ key: "writeoffs", group: "approvals", empty: emptyOf(coll, writeOffsForMe), node: (
      <QueueCard id="home-writeoffs" title="Write-offs awaiting my authority"
        sub="Proposed write-offs whose required authority I meet. Proposals I raised are not listed (SoD)."
        right={<HumanBadge label="SoD · APPROVER ≠ PROPOSER" />}
        q={coll} select={writeOffsForMe} what="write-off proposals" cols={writeOffCols} rowKey={(c) => String(c.id)}
        empty={{ title: "No write-offs awaiting you", sub: "A proposed write-off within your authority appears here." }} />) }] : []),
    ...(showReviews ? [{ key: "reviews", group: "approvals", empty: emptyOf(reviews), node: (
      <QueueCard id="home-reviews" title="Rating reviews due"
        sub="Ratings due, overdue or escalated for review under the rating-validity policy."
        right={<span className="row gap-6"><DeterministicBadge label="DUE DATE · POLICY" /><HumanBadge label="NAMED HUMAN DECIDES" /></span>}
        q={reviews} what="rating reviews" cols={reviewCols} rowKey={(r) => String(r.id)}
        empty={{ title: "No rating reviews due", sub: "The rating-validity sweep raises reviews as ratings approach expiry." }}
        viewAll={<NavLink to="exceptions" opts={{ focus: "tab:rating-reviews" }} kind="chip">All rating reviews on Exceptions →</NavLink>} />) }] : []),
    ...(showRerate ? [{ key: "rerate", group: "rerate", wide: true, empty: emptyOf(rerate), node: (
      <QueueCard id="home-rerate" title="Open re-rate flags"
        sub="Deals whose rating or spread basis went stale after a counterparty change."
        right={<HumanBadge label="NAMED HUMAN DECIDES" />}
        q={rerate} what="re-rate flags" cols={rerateCols} rowKey={(f) => String(f.id)}
        empty={{ title: "No open re-rate flags", sub: "A flag is raised when a counterparty change makes a deal's basis stale." }} />) }] : []),
  ];
  const emptySlots = queueSlots.filter((x) => x.empty);

  return (
    <div className="stack">
      <PageHeader lanes={["human"]}
        status={<>
          {demoSuper && (
            <span title="A demo identity holding many operational roles so a walkthrough needs no login switching. Its lanes are the union of the roles it holds; segregation of duties still applies on every write.">
              <Badge kind="warn">DEMO SUPER-USER</Badge>
            </span>
          )}
          {lanes.length === 0
            ? <Badge kind="info">No workspace lane</Badge>
            : lanes.map((l) => <Badge key={`lane-${l}`} kind="info">{personaLabel(l)}</Badge>)}
          {/* A see-all identity holds a dozen roles: the first two show, the rest sit behind a count. */}
          {(roles ?? []).slice(0, 2).map((r) => <Badge key={r} kind="info">{r.replace(/_/g, " ")}</Badge>)}
          {(roles ?? []).length > 2 && (
            <span title={(roles ?? []).slice(2).join(", ")}><Badge kind="info">+{(roles ?? []).length - 2} roles</Badge></span>
          )}
        </>}
        actions={<>
          <NavLink to="dashboard" kind="button">Portfolio Dashboard →</NavLink>
          <NavLink to="copilot" kind="button">Ask Credit Intel</NavLink>
        </>} />

      {lanes.length === 0 && (
        <Notice kind="info" title="No workspace lane for your roles">
          {(roles ?? []).length === 0
            ? "Your identity carries no roles, so My Workspace has no lane queues. Your tasks and queries are below; other screens open from the navigation."
            : `None of the roles you hold (${(roles ?? []).map((r) => r.replace(/_/g, " ")).join(", ")}) maps to a My Workspace lane. Your tasks and queries are below; other screens open from the navigation.`}
        </Notice>
      )}

      {/* ---- your next step (the Studio hero): the first item that needs the viewer's own action ---- */}
      <NextStepHero q={taskLane} rows={rows} />

      {/* ---- one row of counters: each opens its queue below (the rest behind a fold) ---- */}
      {counters.length > 0 && <StatGrid>{counters.slice(0, COUNTER_ROW)}</StatGrid>}
      {counters.length > COUNTER_ROW && (
        <Fold label="Show more counters" count={counters.length - COUNTER_ROW}>
          <StatGrid>{counters.slice(COUNTER_ROW)}</StatGrid>
        </Fold>
      )}

      {/* ---- my work leads: What needs my attention? (plan §9) ---- */}
      <Card id="home-tasks" title="What needs my attention?"
        sub={scope === "team"
          ? "Open work items across me and my direct reports (USER_HIERARCHY), each placed in its case stage with its next action."
          : "Case-management work items assigned to me, each placed in its case stage with its next action."}>
        <div className="stack mb-8">
          <Tabs active={scope} onChange={(k) => setScope(k as "self" | "team")}
            tabs={[{ key: "self", label: "My tasks" }, { key: "team", label: "My team" }]} />
        </div>
        {/* Stage tiles: a tile filters the queue below (remembered per viewer); counts are the open queue items per case
            stage. Folded; a remembered filter opens the fold so the tile that filters is in view. */}
        <div className="mb-8">
          <Fold label="Show open items by case stage" forceOpen={tile !== "all"}>
            <StatGrid>
              {TILE_KEYS.map((k) => (
                <Stat key={`tile-${k}`} label={tileLabel(k)} value={countOf([taskLane], () => tiles[k])}
                  delta={tile === k ? "Filtering the queue" : undefined}
                  onClick={() => setTile(tile === k ? "all" : k)}
                  title={tile === k ? `Showing ${tileLabel(k)} items only — click to show every stage` : `Show only ${tileLabel(k)} items in What needs my attention?`} />
              ))}
            </StatGrid>
          </Fold>
        </div>
        <AsyncState q={taskLane} what="your tasks" isEmpty={(d) => narrowAll(d).length === 0}
          empty={{ title: scope === "team" ? "No open team tasks" : "No open tasks", sub: "Work items routed to you appear here.",
            action: <NavLink to="casework" kind="chip">View all in Queues & Delegation →</NavLink> }}>
          {() => (
            <>
              <Tabs active={tab} onChange={(k) => setTab(k as TabChoice)}
                tabs={[
                  { key: "mine", label: `Needs my action (${counts.mine})` },
                  { key: "waiting", label: `Waiting on others (${counts.waiting})` },
                  { key: "blocked", label: `Blocked (${counts.blocked})` },
                  { key: "all", label: `All open (${counts.all})` },
                ]} />
              {tile !== "all" && (
                <div className="row gap-6 mt-8 small">
                  <span>Showing {tileLabel(tile)} items only.</span>
                  <Button kind="subtle" size="sm" onClick={() => setTile("all")}>Show every stage</Button>
                </div>
              )}
              {!dealsRead && dealStore.error && (
                <DegradedNotice source="The deal list" error={dealStore.error}>counterparty names and deal statuses are not shown on the rows</DegradedNotice>
              )}
              <div className="mt-8">
                <DataTable minimal id="home-tasks" columns={queueCols(dealsByRef, dealsRead, nowMs)} rows={shown.slice(0, LIMIT)}
                  rowKey={(r) => r.item.taskRef}
                  empty={<EmptyState title={tab === "mine" ? "Nothing needs your action" : tab === "waiting" ? "Nothing is waiting on others"
                    : tab === "blocked" ? "Nothing is blocked" : "No open items"}
                    sub={tile === "all" ? "The other tabs hold the rest of your open items." : `In ${tileLabel(tile)}; other stages are filtered out.`} />} />
              </div>
              <div className="row gap-6 mt-8 small muted">
                {shown.length > LIMIT && <span>Showing {LIMIT} of {shown.length}</span>}
                <span title="calendar days · checked in browser; business-day SLA not stated">Age is in calendar days, checked in this browser; the business-day SLA and the escalation owner are not stated by the server.</span>
                <NavLink to="casework" kind="chip">View all in Queues & Delegation →</NavLink>
              </div>
              {engineItems.length > 0 && <EnginePanel items={engineItems} dealsByRef={dealsByRef} dealsRead={dealsRead} nowMs={nowMs} />}
            </>
          )}
        </AsyncState>
        {/* Ageing & blockers (plan §9 item 6): no new reads; engine stage items are not counted (their clock does not follow
            the deal). Folded; an item past its server SLA opens it. */}
        <Fold label="Show ageing and blockers" forceOpen={aged.slaBreached > 0}>
          <StatGrid>
            <Stat label="Past due · server SLA" value={countOf([taskLane], () => aged.slaBreached)} tone={aged.slaBreached ? "bad" : undefined}
              title="Open items the server flags slaBreached" />
            <Stat label="Past due · checked in browser" value={countOf([taskLane], () => aged.pastDueBrowser)} tone={aged.pastDueBrowser ? "warn" : undefined}
              title="Open items whose dueAt is before now, checked in this browser — not a server SLA status" />
            <Stat label="Blocked" value={countOf([taskLane], () => aged.blocked)} tone={aged.blocked ? "warn" : undefined}
              title="Items whose next step the record states is held (e.g. a waiver awaiting its decision)" />
            <Stat label="Oldest open (calendar days)" value={aged.oldestDays == null && okRead(taskLane) ? "—" : countOf([taskLane], () => aged.oldestDays ?? 0)}
              title="calendar days · checked in browser; business-day SLA not stated" />
            <Stat label="Escalation owner" value="NOT STATED"
              title="A WorkItem carries no escalation owner; none is invented (backend follow-up, plan §13)" />
          </StatGrid>
        </Fold>
      </Card>



      {mismatches.length > 0 && (
        <Notice kind="info" title="The queue and the records it mirrors disagree">
          {mismatches.map((m) => (
            <div key={m.what}>
              {m.what} shows {m.queueRows} row{m.queueRows === 1 ? "" : "s"} for you; “{m.domainLabel}” lists {m.domain}.
            </div>
          ))}
          <div className="small muted mt-4">
            The queue mirror is best-effort and assigns each item to one member of its pool, so each card reads its own records — nothing is reconciled here.
          </div>
        </Notice>
      )}

      <QueueFlow slots={queueSlots.filter((x) => !x.empty)} />

      {openQuery && <QueryThreadModal queryRef={openQuery} onClose={() => setOpenQuery(null)} />}

      {/* Pipeline breakdowns (every deal in a status band, not a queue addressed to me): folded, counted. */}
      {isRel && (
        <Fold label="Show deals pipeline" count={okRead(deals) ? len(deals, pipeline) : null}>
          <QueueCard id="home-pipeline" title="Deals pipeline" sub="Deals in origination, before a decision."
            q={deals} select={pipeline} what="the deals pipeline" cols={dealCols()} rowKey={(d) => String(d.reference)}
            empty={{ title: "No deals in origination", sub: "Deals appear here from intake until a decision." }}
            viewAll={<NavLink to="deals" kind="chip">View all deals →</NavLink>} />
        </Fold>
      )}
      {isRisk && (
        <Fold label="Show deals to analyse" count={okRead(deals) ? len(deals, toAnalyse) : null}>
          <QueueCard id="home-analyse" title="Deals to analyse" sub="Deals in spreading, rating, capital or pricing."
            q={deals} select={toAnalyse} what="the analysis queue" cols={dealCols("risklab")} rowKey={(d) => String(d.reference)}
            empty={{ title: "No deals to analyse", sub: "Deals in spreading, rating, capital or pricing appear here." }}
            viewAll={<NavLink to="deals" kind="chip">View all deals →</NavLink>} />
        </Fold>
      )}

      {emptySlots.length > 0 && (
        <Fold label="Show empty queues" count={emptySlots.length}>
          <QueueFlow slots={emptySlots} />
        </Fold>
      )}

      <QuickLinks keys={quick} />
    </div>
  );
}

/* ================================================================ the queue card */

/**
 * Two queues side by side. Each cell is a `.stack` (min-width 0) so a wide table scrolls inside its
 * own card instead of widening the grid track and the page. A single queue takes the full width.
 */
function Pair({ children }: { children: React.ReactNode }) {
  const items = React.Children.toArray(children);
  if (items.length <= 1) return <>{items}</>;
  return (
    <div className="grid cols-2">
      {items.map((c, i) => <div key={(c as React.ReactElement).key ?? i} className="stack">{c}</div>)}
    </div>
  );
}

/** One queue card in the page's flow: its lane group, whether its read came back empty, and whether it is a wide table. */
type QueueSlot = { key: string; group: string; empty: boolean; wide?: boolean; node: React.ReactNode };

/** Queue cards two to a row, a lane per grid (as Pair); a wide queue takes the full width on its own. */
function QueueFlow({ slots }: { slots: QueueSlot[] }) {
  const out: React.ReactNode[] = [];
  let run: QueueSlot[] = [];
  const flush = () => {
    if (run.length) out.push(<Pair key={`pair-${run[0].key}`}>{run.map((x) => <React.Fragment key={x.key}>{x.node}</React.Fragment>)}</Pair>);
    run = [];
  };
  for (const x of slots) {
    if (x.wide || (run.length && run[0].group !== x.group)) flush();
    if (x.wide) out.push(<React.Fragment key={x.key}>{x.node}</React.Fragment>);
    else run.push(x);
  }
  flush();
  return <>{out}</>;
}

/**
 * One queue: a real read through AsyncState, the first LIMIT rows as DataTable minimal and a
 * "View all" link to the owning screen. A queue with no owning list screen pages in place instead.
 */
function QueueCard({ id, title, sub, right, head, q, select, cols, rowKey, what, empty, viewAll, footer, onRowClick }: {
  id: string; title: string; sub?: string; right?: React.ReactNode; head?: React.ReactNode;
  q: Rows; select?: (rows: any[]) => any[]; cols: Col<any>[]; rowKey: (r: any) => string; what: string;
  empty: { title: string; sub?: string; action?: React.ReactNode };
  viewAll?: React.ReactNode; footer?: React.ReactNode; onRowClick?: (r: any) => void;
}) {
  const pick = (d: any[] | null | undefined) => (select ? select(d ?? []) : d ?? []);
  return (
    <Card id={id} title={title} sub={sub} right={right}>
      {head && <div className="stack mb-8">{head}</div>}
      <AsyncState q={q} what={what} isEmpty={(d) => pick(d).length === 0} empty={{ ...empty, action: empty.action ?? viewAll }}>
        {(d) => {
          const rows = pick(d);
          const paged = rows.length > LIMIT && !viewAll;
          return (
            <>
              {paged
                ? <DataTable id={id} columns={cols} rows={rows} rowKey={rowKey} onRowClick={onRowClick} initialPageSize={10} />
                : <DataTable minimal id={id} columns={cols} rows={rows.slice(0, LIMIT)} rowKey={rowKey} onRowClick={onRowClick} />}
              {(footer || viewAll) && (
                <div className="row gap-6 mt-8 small muted">
                  {footer}
                  {!paged && rows.length > LIMIT && <span>Showing {LIMIT} of {rows.length}</span>}
                  {viewAll}
                </div>
              )}
            </>
          );
        }}
      </AsyncState>
    </Card>
  );
}

/** A row of links into the screens a persona uses most; hidden links (scope / AI off) drop out. */
function QuickLinks({ keys }: { keys: string[] }) {
  const ctx = useApp();
  const visible = keys.filter((k) => canOpen(k, ctx));
  if (visible.length === 0) return null;
  return (
    <Fold label="Show quick links · screens you use most" count={visible.length}>
      <div className="row gap-6">
        {visible.map((k) => <NavLink key={k} to={k} kind="chip">{screenMeta(k)?.label ?? k}</NavLink>)}
      </div>
    </Fold>
  );
}

/* ================================================================ cells */

const ref = (v: unknown) => (v ? <span className="ref">{String(v)}</span> : <span className="muted">—</span>);
const who = (v: unknown) => (v ? <span className="ref">{String(v)}</span> : <span className="muted">unassigned</span>);
/** A record's money in its own currency; a missing currency is quoted as returned, never INR. */
const money = (v: number | null | undefined, ccy?: string | null) => (v == null ? "—" : ccy ? fmt.money(v, ccy) : bookMoney(v));

// tone: a work item that is ASSIGNED is in progress (info); SENT_BACK awaits rework (warn) — §5 override
const TASK_TONE: Record<string, Tone> = { ASSIGNED: "info", SENT_BACK: "warn" };
// tone: a CAD case at CHECKLIST is being worked (info); a DEVIATION awaits approval (warn) — §5 override
const CAD_TONE: Record<string, Tone> = { CHECKLIST: "info", DEVIATION: "warn" };
// tone: a RESOLVED query thread is closed out (ok) — §5 override
const QUERY_TONE: Record<string, Tone> = { RESOLVED: "ok", ANSWERED: "ok" };

/** A task's subject: a workflow stage opens Workflow Tracker on that stage; anything else via routeFor. */
function TaskSubject({ t }: { t: any }) {
  const stageKey = t.payload?.stageKey as string | undefined;
  const isStage = normaliseType(t.subjectType) === "WORKFLOW_INSTANCE" && !!stageKey;
  // A workflow instance is keyed by its deal: when this identity cannot open Workflow Tracker the
  // stage task still opens the deal it belongs to (the Deal Workspace), never a blank landing.
  const canTracker = useCanOpen("workflowtracker");
  return (
    <span>
      <span className="small muted">{subjectTypeLabel(t.subjectType) || humanize(t.subjectType) || "Subject"}{isStage ? ` · ${t.payload?.stageLabel ?? humanize(stageKey)}` : ""}</span>
      <br />
      {!t.subjectRef ? <span className="muted">—</span>
        : isStage && canTracker ? <SubjectLink type="WorkflowStage" id={stageKey!} deal={t.subjectRef} label={t.subjectRef} title="Open this stage on Workflow Tracker" />
          : isStage ? <SubjectLink type="Application" id={t.subjectRef} title="Open the deal on the Deal Workspace" />
            : <SubjectLink type={t.subjectType} id={t.subjectRef} label={t.subjectRef} />}
    </span>
  );
}

/* ---------------------------------------------------------------- the queue's cells (plan §9 item 1) */

const AGE_BASIS = "calendar days · checked in browser; business-day SLA not stated";

/** A stage label as a chip: a place, not a state. */
function StageChip({ stage, title }: { stage: TileKey | StageKey | null; title?: string }) {
  const label = stage == null ? "STAGE NOT STATED" : tileLabel(stage);
  // tone: a case stage names WHERE an item sits, never a status of record — neutral (contract §5 override)
  return <StatusChip label={label} tone="neutral" title={title ?? (stage == null ? "No case stage is stated for this item" : undefined)} />;
}

/** The row's own deal: the reference (its Deal Workspace), the counterparty and the item's case stage. */
function CaseCell({ t, place, dealsByRef, dealsRead }: { t: WorkItemRow; place: TaskPlace; dealsByRef: Map<string, any>; dealsRead: boolean }) {
  if (!place.deal) {
    return (
      <span>
        <span className="small muted">{subjectTypeLabel(t.subjectType) || humanize(t.subjectType) || "Subject"}</span>{" "}
        {t.subjectRef ? <SubjectLink type={t.subjectType ?? ""} id={t.subjectRef} deal={null} /> : <span className="muted">—</span>}
        <br /><span className="small muted">This item names no deal</span>
        <br /><StageChip stage={place.stage} />
      </span>
    );
  }
  const d = dealsByRef.get(place.deal);
  const cp = d?.counterpartyName ?? (typeof t.payload.counterpartyName === "string" ? t.payload.counterpartyName : null);
  const known = !!d || !dealsRead;
  return (
    <span>
      {known ? <SubjectLink type="Application" id={place.deal} title="Open the deal" /> : <span className="ref">{place.deal}</span>}
      <br /><span className="small muted">{cp ?? (dealsRead && !d ? "Not on the deal list" : "Counterparty not stated")}</span>
      <br /><StageChip stage={place.stage} title="The case stage this item's act belongs to" />
    </span>
  );
}

/** The one link per row: the screen that resolves the item, carrying the row's OWN deal (contract §13.1) and focus. */
/**
 * The one next step (Studio's hero): the first row of the viewer's own queue that needs THEIR action, in the queue's
 * own order (sortQueue), with the same link the row's Next action cell carries. It states nothing the queue does not:
 * while the queue is unread it says so; with nothing waiting it says that, and points at the pipeline.
 */
function NextStepHero({ q, rows }: { q: Rows; rows: QueueRow[] }) {
  const mine = sortQueue(rows.filter((r) => r.cls.bucket === "mine"));
  const top = mine[0];
  const read = !q.loading && !q.error && q.data != null;
  const p = top?.cls.place;
  // A headline is often a stage token in capitals ("CREDIT REVIEW"); the hero says it in sentence case.
  const sentence = (x: string) => (x === x.toUpperCase() ? x.charAt(0) + x.slice(1).toLowerCase() : x);
  const title = !read ? (q.error ? "Your queue could not be read" : "Reading your queue…")
    : top ? sentence(p!.headline) : "Nothing is waiting on you";
  const where = top ? [humanize(top.item.taskType) || top.item.taskRef, p?.deal ?? top.item.subjectRef].filter(Boolean).join(" · ") : null;
  return (
    <section className="studio-hero" aria-label="Your next step">
      <div className="studio-hero-body">
        <div className="hero-eyebrow">Your next step</div>
        <h2>{title}</h2>
        <p>
          {!read ? "My Workspace lists the work routed to you as soon as your queue is read."
            : top ? <>{where}{top.cls.stance ? <> · {top.cls.stance}</> : null}{mine.length > 1 ? <>. {mine.length - 1} more {mine.length > 2 ? "items need" : "item needs"} your action.</> : "."}</>
              : "Work routed to you appears here first. Your pipeline and your counterparties are one click away."}
        </p>
        <div className="hero-actions">
          {top && p?.screen
            ? <NavLink to={p.screen} deal={p.deal ?? undefined} withoutDeal={!p.deal} opts={p.focus ? { focus: p.focus } : undefined}
                title={`${p.headline} — on ${screenMeta(p.screen)?.label ?? p.screen}`}>Open {screenMeta(p.screen)?.label ?? "the screen"} →</NavLink>
            : top && top.item.subjectRef
              ? <SubjectLink type={top.item.subjectType ?? ""} id={top.item.subjectRef} deal={p?.deal} label={`Open ${p?.deal ?? top.item.subjectRef} →`} />
              : <NavLink to="deals">Open the pipeline →</NavLink>}
          {read && mine.length > 0 && (
            <a className="hero-link" href="#home-tasks" onClick={(e) => { e.preventDefault(); scrollTo("home-tasks"); }}>
              See all {mine.length} in What needs my attention?
            </a>
          )}
        </div>
      </div>
      <div className="hero-art" aria-hidden="true">
        <span className="ring r1" /><span className="ring r2" /><span className="ring r3" /><span className="mark">H</span>
      </div>
    </section>
  );
}

function NextActionCell({ r }: { r: QueueRow }) {
  const { item: t, cls } = r;
  const p = cls.place;
  const link = p.screen
    ? <NavLink to={p.screen} deal={p.deal ?? undefined} withoutDeal={!p.deal} opts={p.focus ? { focus: p.focus } : undefined} showDisabled
        title={`${p.headline} — on ${screenMeta(p.screen)?.label ?? p.screen}`}>{p.headline} →</NavLink>
    : t.subjectRef
      ? <SubjectLink type={t.subjectType ?? ""} id={t.subjectRef} deal={p.deal} label={`${p.headline} →`} />
      : <span>{p.headline}</span>;
  return (
    <span>
      {link}
      <br /><span className="small muted">{cls.stance}</span>
    </span>
  );
}

function BlockedByCell({ cls }: { cls: QueueRow["cls"] }) {
  if (cls.stale) return <span><StatusChip status="STALE" /> <span className="small">{cls.stale}</span></span>;
  if (cls.blockedBy) {
    return (
      <span>
        {cls.bucket === "blocked" && <><StatusChip status="BLOCKED" title={cls.blockedBy.code ? `Server code ${cls.blockedBy.code}` : undefined} /> </>}
        <span className="small">{cls.blockedBy.text}</span>
      </span>
    );
  }
  if (cls.note) return <span className="small muted">{cls.note}</span>;
  return <span className="muted" title="Nothing on the item or its record states a block">—</span>;
}

function DueCell({ t, nowMs }: { t: WorkItemRow; nowMs: number }) {
  const past = pastDueInBrowser(t, nowMs);
  if (!t.dueAt && !t.slaBreached) return <span className="muted">—</span>;
  return (
    <span className="row gap-6">
      {t.dueAt ? fmt.date(t.dueAt) : <span className="muted">no due date</span>}
      {t.slaBreached
        ? <StatusChip status="OVERDUE" label="SLA BREACHED" title="The server's SLA flag (slaBreached)" />
        // tone: a due date passed in the browser's clock is a check, not a server status — warn (contract §8.6)
        : past ? <StatusChip label="PAST DUE · CHECKED IN BROWSER" tone="warn" title="dueAt is before now in this browser's clock; the server has not flagged an SLA breach" />
        // Theme J: the server's derived state — past the governed about-to-breach share of the task's SLA hours
        : t.slaState === "ABOUT_TO_BREACH" && <StatusChip status="ABOUT_TO_BREACH" title="Past the governed share of this task's SLA hours (SLA notice policy); the SLA sweep notifies the assignee" />}
    </span>
  );
}

const ageText = (createdAt: string | null, nowMs: number) => {
  const a = ageDays(createdAt, nowMs);
  return a == null ? "age not stated" : `open ${a} day${a === 1 ? "" : "s"}`;
};

/**
 * The task itself, on Queues & Delegation. It carries the row's OWN deal (contract §13.1), never the active
 * one: Casework pre-filters to that deal, so the focused task is on its first page; an item that names no
 * deal opens Casework unscoped.
 */
function WorkItemCell({ t }: { t: WorkItemRow }) {
  const deal = dealRefOf(t);
  const canCasework = useCanOpen("casework");
  const label = <span className="ref">{humanize(t.taskType) || t.taskRef}</span>;
  return (
    <span>
      {canCasework
        ? <NavLink to="casework" deal={deal ?? undefined} withoutDeal={!deal} opts={{ focus: `task:${t.taskRef}` }}
            title="Open this task on Queues & Delegation">{label}</NavLink>
        : label}
      <br /><span className="small muted ref">{t.taskRef}</span>
      {/* tone: a returned (rework) item awaits rework — warn, as SENT_BACK does (contract §5 override) */}
      {isReturn(t) && <><br /><StatusChip label={`RETURNED · CYCLE ${t.reworkCycle}`} tone="warn" title="Returned for rework by a send-back" /></>}
    </span>
  );
}

const queueCols = (dealsByRef: Map<string, any>, dealsRead: boolean, nowMs: number): Col<QueueRow>[] => [
  { key: "taskType", header: "Work item", render: (r) => <WorkItemCell t={r.item} />, value: (r) => r.item.taskType ?? "" },
  { key: "case", header: "Case", render: (r) => <CaseCell t={r.item} place={r.cls.place} dealsByRef={dealsByRef} dealsRead={dealsRead} />,
    value: (r) => r.cls.place.deal ?? r.item.subjectRef ?? "" },
  { key: "assignee", header: "Owner", render: (r) => (r.item.assignee ? ref(r.item.assignee) : <span className="muted">Unclaimed · {r.item.queueKey ?? "queue not stated"}</span>),
    value: (r) => r.item.assignee ?? "" },
  { key: "blockedBy", header: "Blocked by", render: (r) => <BlockedByCell cls={r.cls} />, value: (r) => r.cls.blockedBy?.text ?? r.cls.stale ?? "" },
  { key: "next", header: "Next action", render: (r) => <NextActionCell r={r} />, value: (r) => r.cls.place.headline },
  { key: "age", header: "Age", nowrap: true, title: AGE_BASIS, render: (r) => <span title={AGE_BASIS}>{ageText(r.item.createdAt, nowMs)}</span>,
    value: (r) => ageDays(r.item.createdAt, nowMs) ?? -1 },
  { key: "dueAt", header: "Due · SLA", nowrap: true, render: (r) => <DueCell t={r.item} nowMs={nowMs} />, value: (r) => r.item.dueAt ?? "" },
  { key: "status", header: "Status", render: (r) => <StatusChip status={r.item.status} tone={TASK_TONE[up(r.item.status)]} />, value: (r) => r.item.status ?? "" },
];

const returnCols = (dealsByRef: Map<string, any>, dealsRead: boolean, nowMs: number): Col<QueueRow>[] => [
  { key: "taskType", header: "Work item", render: (r) => <WorkItemCell t={r.item} />, value: (r) => r.item.taskType ?? "" },
  { key: "case", header: "Case", render: (r) => <CaseCell t={r.item} place={r.cls.place} dealsByRef={dealsByRef} dealsRead={dealsRead} />,
    value: (r) => r.cls.place.deal ?? r.item.subjectRef ?? "" },
  { key: "createdBy", header: "Returned by", render: (r) => ref(r.item.createdBy), value: (r) => r.item.createdBy ?? "" },
  // The sender's reason is DATA, never instructions: plain text (contract §9.5).
  { key: "reason", header: "Reason", render: (r) => (typeof r.item.payload.reworkReason === "string" && r.item.payload.reworkReason
    ? <span>{r.item.payload.reworkReason}</span> : <span className="muted">No reason recorded</span>), value: (r) => String(r.item.payload.reworkReason ?? "") },
  { key: "next", header: "Next action", render: (r) => <NextActionCell r={r} />, value: (r) => r.cls.place.headline },
  { key: "age", header: "Age", nowrap: true, title: AGE_BASIS, render: (r) => <span title={AGE_BASIS}>{ageText(r.item.createdAt, nowMs)}</span>,
    value: (r) => ageDays(r.item.createdAt, nowMs) ?? -1 },
];

const caseCols: Col<CaseWorked>[] = [
  { key: "ref", header: "Case", nowrap: true, render: (c) => (
    <span><SubjectLink type="Application" id={c.ref} title="Open the deal" /><br /><span className="small muted">{c.counterpartyName ?? "Counterparty not stated"}</span></span>
  ), value: (c) => c.ref },
  { key: "stage", header: "Stage", render: (c) => <StageChip stage={c.stage} title={`From the deal's recorded status${c.status ? ` (${c.status})` : ""}; the case's own status is computed in its case frame`} />,
    value: (c) => c.stage ?? "" },
  { key: "status", header: "Deal status (origination)", render: (c) => (c.status ? <StatusChip status={c.status} /> : <span className="muted">Not stated</span>), value: (c) => c.status ?? "" },
  { key: "why", header: "Why listed", render: (c) => (
    <span className="small">{[c.items ? `${c.items} open item${c.items === 1 ? "" : "s"} of yours` : null, c.rm ? "your counterparty (RM)" : null].filter(Boolean).join(" · ")}</span>
  ), value: (c) => c.items },
  { key: "open", header: "", sortable: false, filterable: false, csv: false, render: (c) => (c.stage
    ? <OpenAtStage stage={c.stage} reference={c.ref} />
    : <NavLink to="workspace" deal={c.ref} title="No stage is stated for this deal's recorded status">Full case file →</NavLink>) },
];

/**
 * Opens a case in its stage (the stage hubs are retired, docs/WORKBENCH-IA-PLAN.md W2): the stage's landing for this
 * reader, else the stage's first screen they can open, else the case-wide Deal file.
 */
function OpenAtStage({ stage, reference }: { stage: StageKey; reference: string }) {
  const ctx = useApp();
  const to = stageEntry(stage, (k) => canOpen(k, ctx)) ?? "workspace";
  return <NavLink to={to} deal={reference} title={`Open the case at ${stageLabel(stage)}`}>Open case →</NavLink>;
}

/* ---------------------------------------------------------------- workflow-engine stage items (folded, plan §9 item 3) */

type EngineRow = { t: WorkItemRow; key: string | null; stale: ReturnType<typeof engineStale>; dealStatus: string | null };

function EnginePanel({ items, dealsByRef, dealsRead, nowMs }: { items: WorkItemRow[]; dealsByRef: Map<string, any>; dealsRead: boolean; nowMs: number }) {
  const rows: EngineRow[] = items.map((t) => {
    const ds = t.subjectRef ? dealsByRef.get(t.subjectRef)?.status ?? null : null;
    return { t, key: engineStageKey(t), stale: engineStale(t, ds), dealStatus: ds };
  });
  const groups = new Map<string, EngineRow[]>();
  for (const r of rows) { const k = r.key ?? "—"; groups.set(k, [...(groups.get(k) ?? []), r]); }
  const oldestFirst = (a: EngineRow, b: EngineRow) => String(a.t.createdAt ?? "").localeCompare(String(b.t.createdAt ?? ""));
  const summary = [...groups.entries()].map(([key, rs]) => ({ key, rows: rs.sort(oldestFirst) }))
    .sort((a, b) => TILE_KEYS.indexOf(ENGINE_STAGE_TO_CASE[a.key] ?? "other") - TILE_KEYS.indexOf(ENGINE_STAGE_TO_CASE[b.key] ?? "other") || a.key.localeCompare(b.key));
  const staleN = rows.filter((r) => r.stale).length;
  const staleText = (r: EngineRow) => (r.stale
    ? `The engine item sits in ${stageLabel(r.stale.engineStage)}; the deal's recorded status reads ${r.stale.dealStatus}${r.stale.dealStage ? ` (${stageLabel(r.stale.dealStage)})` : ""}`
    : "");
  return (
    <Panel className="mt-12" title={`Workflow-engine stage items (${items.length}): tracker rows close when their stage closes`}
      right={staleN ? <StatusChip status="STALE" label={`${staleN} STALE`} title="Engine items whose stage sorts before the deal's recorded status" /> : undefined}>
      {!dealsRead && <div className="small muted mb-8">The deal list could not be read, so STALE is not judged.</div>}
      {/* One row per engine stage. Its oldest item is linked twice — the engine view (Workflow Tracker) and the task itself
          (Queues & Delegation) — so both are reachable without opening the full list below. */}
      <DataTable minimal id="home-engine-summary" rows={summary} rowKey={(g) => g.key} columns={[
        { key: "key", header: "Engine stage", render: (g) => <span>{String(g.rows[0]?.t.payload.stageLabel ?? humanize(g.key))}<br /><span className="small muted ref">{g.key}</span></span>, value: (g) => g.key },
        { key: "case", header: "Case stage", render: (g) => <StageChip stage={ENGINE_STAGE_TO_CASE[g.key] ?? null} title="ENGINE_STAGE_TO_CASE (the seeded WORKFLOW_DEFINITION's stage keys)" />, value: (g) => ENGINE_STAGE_TO_CASE[g.key] ?? "" },
        { key: "n", header: "Items", align: "right", render: (g) => g.rows.length, value: (g) => g.rows.length },
        { key: "stale", header: "STALE", align: "right", render: (g) => { const n = g.rows.filter((r) => r.stale).length; return n ? <StatusChip status="STALE" label={`${n} STALE`} /> : <span className="muted">0</span>; }, value: (g) => g.rows.filter((r) => r.stale).length },
        { key: "oldest", header: "Oldest", render: (g) => { const o = g.rows[0]; return o ? <span><TaskSubject t={o.t} /><br /><span className="small muted">{ageText(o.t.createdAt, nowMs)}</span></span> : <span className="muted">—</span>; }, value: (g) => g.rows[0]?.t.createdAt ?? "" },
        { key: "oldestItem", header: "Oldest item", render: (g) => (g.rows[0] ? <WorkItemCell t={g.rows[0].t} /> : <span className="muted">—</span>), value: (g) => g.rows[0]?.t.taskRef ?? "" },
      ]} />
      <Fold label={`Show all ${items.length} engine stage item${items.length === 1 ? "" : "s"}`} className="mt-8">
        <div className="small muted">
          These rows are the engine's own stage-entry items. Their stage does not follow the deal, so they never place a case, set an owner or count toward the tabs above; open one on Workflow Tracker to see the engine view.
        </div>
        <div>
          <DataTable id="home-engine" rows={rows.sort(oldestFirst)} rowKey={(r) => r.t.taskRef} initialPageSize={10} columns={[
            { key: "taskType", header: "Stage item", render: (r) => <WorkItemCell t={r.t} />, value: (r) => r.t.taskType ?? "" },
            { key: "deal", header: "Deal", render: (r) => (r.t.subjectRef
              ? <span><span className="ref">{r.t.subjectRef}</span><br /><span className="small muted">{dealsByRef.get(r.t.subjectRef)?.counterpartyName ?? "Counterparty not stated"}</span></span>
              : <span className="muted">—</span>), value: (r) => r.t.subjectRef ?? "" },
            { key: "dealStage", header: "Deal's recorded status", render: (r) => (r.dealStatus
              ? <span><StatusChip status={r.dealStatus} /><br /><StageChip stage={dealStageOf(r.dealStatus)} title="From the deal's recorded status" /></span>
              : <span className="muted">Not stated</span>), value: (r) => r.dealStatus ?? "" },
            { key: "stale", header: "STALE", render: (r) => (r.stale ? <span title={staleText(r)}><StatusChip status="STALE" /></span> : <span className="muted">—</span>), value: (r) => (r.stale ? 1 : 0) },
            { key: "assignee", header: "Owner", render: (r) => who(r.t.assignee), value: (r) => r.t.assignee ?? "" },
            { key: "age", header: "Age", nowrap: true, title: AGE_BASIS, render: (r) => <span title={AGE_BASIS}>{ageText(r.t.createdAt, nowMs)}</span>, value: (r) => ageDays(r.t.createdAt, nowMs) ?? -1 },
            { key: "open", header: "Engine view", render: (r) => <TaskSubject t={r.t} />, value: (r) => r.key ?? "" },
          ]} />
        </div>
      </Fold>
    </Panel>
  );
}

const queryCols = (open: (ref: string) => void, dealsByRef: Map<string, any>): Col<any>[] => [
  {
    key: "topic", header: "Query",
    render: (x) => <span>{x.topic || humanize(x.subjectType) || "Query"}<br /><span className="small muted ref">{x.queryRef}</span></span>,
    value: (x) => x.topic ?? "",
  },
  { key: "subjectRef", header: "About", render: (x) => (x.subjectRef ? <SubjectLink type={x.subjectType} id={x.subjectRef} /> : ref(null)), value: (x) => x.subjectRef ?? "" },
  {
    key: "case", header: "Case",
    // A thread names a deal only when its subject IS the deal (Application / Deal); nothing else is inferred.
    render: (x) => {
      const isDeal = ["APPLICATION", "DEAL"].includes(normaliseType(x.subjectType ?? "")) && !!x.subjectRef;
      if (!isDeal) return <span className="muted">Not a deal</span>;
      const d = dealsByRef.get(String(x.subjectRef));
      return <span><SubjectLink type="Application" id={x.subjectRef} /><br /><StageChip stage={d ? dealStageOf(d.status) : null} title={d ? `From the deal's recorded status (${d.status})` : "The deal's recorded status is not on the deal list"} /></span>;
    },
    value: (x) => x.subjectRef ?? "",
  },
  { key: "raisedBy", header: "Raised by", render: (x) => ref(x.raisedBy), value: (x) => x.raisedBy ?? "" },
  { key: "dueAt", header: "Due", nowrap: true, render: (x) => (x.dueAt ? fmt.date(x.dueAt) : <span className="muted">—</span>), value: (x) => x.dueAt ?? "" },
  { key: "status", header: "Status", render: (x) => <StatusChip status={x.status} tone={QUERY_TONE[up(x.status)]} />, value: (x) => x.status ?? "" },
  {
    key: "open", header: "", sortable: false, filterable: false, csv: false,
    render: (x) => (x.queryRef ? <Button kind="ghost" size="sm" onClick={() => open(x.queryRef)}>Open thread</Button> : null),
  },
];

const collectionCols: Col<any>[] = [
  { key: "id", header: "Case", nowrap: true, render: (c) => <SubjectLink type="CollectionsCase" id={c.id} deal={c.applicationReference} label={`#${c.id}`} title="Open the collections section of the Deal Workspace" />, value: (c) => c.id },
  { key: "applicationReference", header: "Deal", nowrap: true, render: (c) => ref(c.applicationReference), value: (c) => c.applicationReference ?? "" },
  { key: "counterpartyName", header: "Counterparty", value: (c) => c.counterpartyName ?? "" },
  { key: "npaStage", header: "NPA stage", render: (c) => <StatusChip status={c.npaStage} />, value: (c) => c.npaStage ?? "" },
  { key: "daysPastDue", header: "DPD", align: "right", value: (c) => c.daysPastDue ?? 0 },
  { key: "overdueAmount", header: "Overdue", align: "right", nowrap: true, render: (c) => money(c.overdueAmount, c.currency), value: (c) => c.overdueAmount ?? 0 },
  { key: "status", header: "Status", render: (c) => <StatusChip status={c.status} />, value: (c) => c.status ?? "" },
];

const writeOffCols: Col<any>[] = [
  { key: "id", header: "Case", nowrap: true, render: (c) => <SubjectLink type="WriteOff" id={c.id} deal={c.applicationReference} label={`#${c.id}`} title="Decide on the Deal Workspace collections section" />, value: (c) => c.id },
  { key: "applicationReference", header: "Deal", nowrap: true, render: (c) => ref(c.applicationReference), value: (c) => c.applicationReference ?? "" },
  { key: "counterpartyName", header: "Counterparty", value: (c) => c.counterpartyName ?? "" },
  { key: "writeOffAmount", header: "Write-off", align: "right", nowrap: true, render: (c) => money(c.writeOffAmount, c.currency), value: (c) => c.writeOffAmount ?? 0 },
  { key: "writeOffProposedBy", header: "Proposed by", render: (c) => ref(c.writeOffProposedBy), value: (c) => c.writeOffProposedBy ?? "" },
  { key: "writeOffAuthority", header: "Required authority", render: (c) => authorityLabel(c.writeOffAuthority ?? c.requiredAuthority) || "—", value: (c) => c.writeOffAuthority ?? "" },
];

/** F4 book opportunities: the score is the governed policy's, the band its own scale (not a risk status). */
const oppCols: Col<any>[] = [
  { key: "counterpartyName", header: "Obligor", render: (o) => <SubjectLink type="Counterparty" id={o.counterpartyRef} label={o.counterpartyName || o.counterpartyRef} />, value: (o) => o.counterpartyName ?? "" },
  { key: "score", header: "Score", align: "right", value: (o) => Number(o.score ?? 0) },
  // the opportunity band is the policy's own scale, not a risk status: never warning-toned
  { key: "band", header: "Band", render: (o) => <StatusChip status={o.band} tone={o.band === "HIGH" ? "ok" : o.band === "MEDIUM" ? "info" : "neutral"} />, value: (o) => o.band ?? "" },
  { key: "suggestedActions", header: "Suggested", render: (o) => <span className="small">{(o.suggestedActions ?? [])[0] ?? "—"}</span>, value: (o) => (o.suggestedActions ?? [])[0] ?? "" },
];

const cpCols: Col<any>[] = [
  { key: "legalName", header: "Counterparty", render: (c) => <SubjectLink type="Counterparty" id={c.reference} label={c.legalName || c.name || c.reference} />, value: (c) => c.legalName ?? c.name ?? "" },
  { key: "reference", header: "CIF", nowrap: true, render: (c) => ref(c.reference), value: (c) => c.reference ?? "" },
  { key: "segment", header: "Segment", render: (c) => ref(c.segment), value: (c) => c.segment ?? "" },
  { key: "kycStatus", header: "KYC", render: (c) => <StatusChip status={c.kycStatus} />, value: (c) => c.kycStatus ?? "" },
];

/** Deals: the reference opens the Deal Workspace; `open` adds a link into the screen that acts on it. */
const dealCols = (open?: "cockpit" | "risklab"): Col<any>[] => {
  const cols: Col<any>[] = [
    { key: "reference", header: "Deal", nowrap: true, render: (d) => <SubjectLink type="Application" id={d.reference} />, value: (d) => d.reference ?? "" },
    { key: "counterpartyName", header: "Counterparty", value: (d) => d.counterpartyName ?? "" },
    { key: "requestedAmount", header: "Requested", align: "right", nowrap: true, render: (d) => money(d.requestedAmount, d.currency), value: (d) => d.requestedAmount ?? 0 },
    { key: "status", header: "Status", render: (d) => <StatusChip status={d.status} />, value: (d) => d.status ?? "" },
  ];
  if (open) {
    cols.push({
      key: "open", header: "", sortable: false, filterable: false, csv: false,
      render: (d) => <NavLink to={open} deal={d.reference}>{open === "cockpit" ? "Decision Cockpit →" : "Risk Lab →"}</NavLink>,
    });
  }
  return cols;
};

const ipNoteCols: Col<any>[] = [
  { key: "ipNoteRef", header: "IP note", nowrap: true, render: (n) => <SubjectLink type="IpNote" id={n.ipNoteRef} />, value: (n) => n.ipNoteRef ?? "" },
  { key: "counterpartyName", header: "Counterparty", value: (n) => n.counterpartyName ?? n.counterpartyRef ?? "" },
  { key: "proposedAmount", header: "Proposed", align: "right", nowrap: true, render: (n) => money(n.proposedAmount, n.currency), value: (n) => n.proposedAmount ?? 0 },
  { key: "status", header: "Status", render: (n) => <StatusChip status={n.status} />, value: (n) => n.status ?? "" },
];

const notingCols: Col<any>[] = [
  { key: "notingRef", header: "Noting", nowrap: true, render: (n) => <SubjectLink type="Noting" id={n.notingRef} />, value: (n) => n.notingRef ?? "" },
  { key: "notingType", header: "Type", render: (n) => humanize(n.notingType) || "—", value: (n) => n.notingType ?? "" },
  { key: "subjectRef", header: "Subject", render: (n) => (n.subjectRef ? <SubjectLink type={n.subjectType} id={n.subjectRef} /> : ref(null)), value: (n) => n.subjectRef ?? "" },
  { key: "raisedBy", header: "Raised by", render: (n) => ref(n.raisedBy), value: (n) => n.raisedBy ?? "" },
  { key: "approverRole", header: "Routed to", render: (n) => authorityLabel(n.approverRole) || "—", value: (n) => n.approverRole ?? "" },
  { key: "status", header: "Status", render: (n) => <StatusChip status={n.status} />, value: (n) => n.status ?? "" },
];

const pricingCols: Col<any>[] = [
  { key: "id", header: "Exception", nowrap: true, render: (x) => <SubjectLink type="PricingException" id={x.id} deal={x.applicationReference} label={`#${x.id}`} title="Decide on Pricing Lab" />, value: (x) => x.id },
  { key: "applicationReference", header: "Deal", nowrap: true, render: (x) => ref(x.applicationReference), value: (x) => x.applicationReference ?? "" },
  { key: "concessionBps", header: "Concession", align: "right", nowrap: true, render: (x) => (x.concessionBps != null ? `${fmt.num(x.concessionBps, 0)} bps` : "—"), value: (x) => x.concessionBps ?? 0 },
  { key: "belowHurdle", header: "Hurdle", render: (x) => (x.belowHurdle == null ? <span className="muted">—</span> : <StatusChip status={x.belowHurdle ? "BELOW_HURDLE" : "MEETS_HURDLE"} />), value: (x) => (x.belowHurdle ? 1 : 0) },
  { key: "requiredAuthority", header: "Required authority", render: (x) => authorityLabel(x.requiredAuthority) || "—", value: (x) => x.requiredAuthority ?? "" },
  { key: "status", header: "Status", render: (x) => <StatusChip status={x.status} />, value: (x) => x.status ?? "" },
];

const cadCols: Col<any>[] = [
  { key: "id", header: "Case", nowrap: true, render: (c) => <SubjectLink type="CadCase" id={c.id} deal={c.applicationRef} label={`#${c.id}`} title="Open this case on CAD" />, value: (c) => c.id },
  { key: "applicationRef", header: "Deal", nowrap: true, render: (c) => ref(c.applicationRef), value: (c) => c.applicationRef ?? "" },
  { key: "counterpartyName", header: "Counterparty", value: (c) => c.counterpartyName ?? "" },
  { key: "checklistKey", header: "Checklist", render: (c) => ref(c.checklistKey), value: (c) => c.checklistKey ?? "" },
  { key: "status", header: "Status", render: (c) => <StatusChip status={c.status} tone={CAD_TONE[up(c.status)]} />, value: (c) => c.status ?? "" },
];

const perfectionCols: Col<any>[] = [
  { key: "perfRef", header: "Case", nowrap: true, render: (p) => <SubjectLink type="PerfectionCase" id={p.perfRef} deal={p.applicationRef} title="Open this case on Security Perfection (MOE)" />, value: (p) => p.perfRef ?? "" },
  { key: "applicationRef", header: "Deal", nowrap: true, render: (p) => ref(p.applicationRef), value: (p) => p.applicationRef ?? "" },
  { key: "subjectRef", header: "Subject", render: (p) => <span>{subjectTypeLabel(p.subjectType) || humanize(p.subjectType)} {ref(p.subjectRef)}</span>, value: (p) => p.subjectRef ?? "" },
  { key: "status", header: "Status", render: (p) => <StatusChip status={p.status} />, value: (p) => p.status ?? "" },
];

const merCols: Col<any>[] = [
  { key: "id", header: "Item", nowrap: true, render: (x) => <SubjectLink type="MerItem" id={x.id} deal={x.applicationReference} label={`#${x.id}`} title="Open this item on Deferrals & Conditions (MER)" />, value: (x) => x.id },
  { key: "itemType", header: "Type", render: (x) => humanize(x.itemType) || x.description || "—", value: (x) => x.itemType ?? "" },
  { key: "applicationReference", header: "Deal", nowrap: true, render: (x) => ref(x.applicationReference), value: (x) => x.applicationReference ?? "" },
  { key: "dueDate", header: "Due", nowrap: true, render: (x) => fmt.date(x.dueDate || x.nextReviewDate), value: (x) => x.dueDate ?? "" },
  { key: "status", header: "Status", render: (x) => <StatusChip status={x.status} />, value: (x) => x.status ?? "" },
];

const ewsCols: Col<any>[] = [
  { key: "counterpartyName", header: "Counterparty", value: (s) => s.counterpartyName ?? "" },
  { key: "signalType", header: "Signal", render: (s) => ref(s.signalType), value: (s) => s.signalType ?? "" },
  { key: "severity", header: "Severity", render: (s) => <StatusChip status={s.severity} />, value: (s) => s.severity ?? "" },
  { key: "score", header: "Score", align: "right", render: (s) => fmt.num(s.score, 2), value: (s) => s.score ?? 0 },
  { key: "rationale", header: "Rationale", value: (s) => s.rationale ?? "" },
  {
    key: "open", header: "", sortable: false, filterable: false, csv: false,
    render: (s) => (
      <span className="row gap-6 nowrap">
        <SubjectLink type="EwsSignal" id={s.id} deal={s.applicationReference} label="Disposition →" title="Disposition on the Deal Workspace monitor section" />
        {s.applicationReference && <NavLink to="customer360" deal={s.applicationReference}>Customer-360</NavLink>}
      </span>
    ),
  },
];

function MasterLink({ m }: { m: any }) {
  const r = routeForMaster(m.masterType ?? m.type, m.id, m.recordKey);
  return <NavLink to={r.view} deal={r.ref} opts={r.opts} withoutDeal title="Review on the owning screen">Review →</NavLink>;
}

const masterCols: Col<any>[] = [
  { key: "masterType", header: "Type", render: (m) => ref(m.masterType ?? m.type), value: (m) => m.masterType ?? m.type ?? "" },
  { key: "recordKey", header: "Key", render: (m) => ref(m.recordKey), value: (m) => m.recordKey ?? "" },
  { key: "maker", header: "Submitted by", render: (m) => ref(m.maker), value: (m) => m.maker ?? "" },
  { key: "makerAt", header: "Submitted", nowrap: true, render: (m) => fmt.dateTime(m.makerAt ?? m.createdAt), value: (m) => m.makerAt ?? "" },
  { key: "status", header: "Status", render: (m) => <StatusChip status={m.status} />, value: (m) => m.status ?? "" },
  { key: "open", header: "", sortable: false, filterable: false, csv: false, render: (m) => <MasterLink m={m} /> },
];

const mailCols: Col<any>[] = [
  { key: "receivedAt", header: "Received", nowrap: true, render: (m) => fmt.dateTime(m.receivedAt), value: (m) => m.receivedAt ?? "" },
  { key: "fromAddress", header: "From", render: (m) => ref(m.fromAddress), value: (m) => m.fromAddress ?? "" },
  // Mail subject is DATA, never instructions: plain text only (contract §9.5).
  { key: "subject", header: "Subject", value: (m) => m.subject ?? "" },
  { key: "attachmentCount", header: "Attachments", align: "right", value: (m) => m.attachmentCount ?? 0 },
  {
    key: "status", header: "Status",
    // tone: inbound mail RECEIVED is awaiting review (warn), not admitted — §5 override
    render: (m) => <StatusChip status={m.status} tone={up(m.status) === "RECEIVED" ? "warn" : undefined} label={up(m.status) === "RECEIVED" ? "RECEIVED · AWAITING REVIEW" : undefined} />,
    value: (m) => m.status ?? "",
  },
  {
    key: "matchedSubjectRef", header: "Deal", nowrap: true,
    render: (m) => (m.matchedSubjectRef
      ? <SubjectLink type="InboundMail" id={m.id} deal={m.matchedSubjectRef} label={`${m.matchedSubjectRef} · Triage →`} title="Triage on the Deal Workspace documents section" />
      : <NavLink to="workspace" opts={{ focus: `section:documents:${m.id}` }} title="No deal matched — pick the deal on the Deal Workspace">Unmatched — pick a deal →</NavLink>),
    value: (m) => m.matchedSubjectRef ?? "",
  },
];

const reviewCols: Col<any>[] = [
  { key: "applicationReference", header: "Deal", nowrap: true, render: (r) => <SubjectLink type="RatingReview" id={r.id} deal={r.applicationReference} label={r.applicationReference} title="Review the rating on Risk Lab" />, value: (r) => r.applicationReference ?? "" },
  { key: "counterpartyRef", header: "Counterparty", nowrap: true, render: (r) => ref(r.counterpartyRef), value: (r) => r.counterpartyRef ?? "" },
  { key: "gradeSnapshot", header: "Grade", render: (r) => <GradeBadge grade={r.gradeSnapshot} />, value: (r) => r.gradeSnapshot ?? "" },
  { key: "dueDate", header: "Due", nowrap: true, render: (r) => fmt.date(r.dueDate), value: (r) => r.dueDate ?? "" },
  { key: "status", header: "Status", render: (r) => <StatusChip status={r.status} />, value: (r) => r.status ?? "" },
];

const rerateCols: Col<any>[] = [
  { key: "applicationRef", header: "Deal", nowrap: true, render: (f) => <SubjectLink type="RerateFlag" id={f.id} deal={f.applicationRef} label={f.applicationRef} title="Re-rate on Risk Lab" />, value: (f) => f.applicationRef ?? "" },
  { key: "counterpartyRef", header: "Counterparty", nowrap: true, render: (f) => <SubjectLink type="Counterparty" id={f.counterpartyRef} />, value: (f) => f.counterpartyRef ?? "" },
  { key: "flagType", header: "Flag", render: (f) => humanize(f.flagType) || "—", value: (f) => f.flagType ?? "" },
  {
    key: "segment", header: "Segment change", nowrap: true,
    render: (f) => (f.fromSegment || f.toSegment ? <span>{ref(f.fromSegment)} → {ref(f.toSegment)}</span> : <span className="muted">—</span>),
    value: (f) => `${f.fromSegment ?? ""}>${f.toSegment ?? ""}`,
  },
  { key: "raisedAt", header: "Raised", nowrap: true, render: (f) => fmt.date(f.raisedAt), value: (f) => f.raisedAt ?? "" },
  { key: "status", header: "Status", render: (f) => <StatusChip status={f.status} />, value: (f) => f.status ?? "" },
];

/** The inbound mailbox source: SIMULATED is stated by the connector's own mode read. */
function MailSource({ q }: { q: AsyncResult<any> }) {
  if (q.loading && q.data == null) return null;
  if (q.error || !q.data) return <StatusChip status="UNKNOWN" label="MAILBOX MODE NOT STATED" title={q.error ?? undefined} />;
  const simulated = q.data.simulated === true || up(q.data.mode) === "SIMULATED";
  return <SourceBadge source="INBOUND MAIL" simulated={simulated} />;
}

/* ================================================================ query thread (read-only) */

function QueryThreadModal({ queryRef, onClose }: { queryRef: string; onClose: () => void }) {
  const { actor } = useApp();
  const q = useAsync(() => queries.get(queryRef, "decision", actor), [queryRef, actor]);
  return (
    <Modal title={`Query ${queryRef}`} sub="Read-only thread" wide onClose={onClose}
      footer={<Button kind="ghost" onClick={onClose}>Close</Button>}>
      {q.errorStatus === 404
        ? <Notice kind="warn">Record {queryRef} not found.</Notice>
        : (
          <AsyncState q={q} what="the query thread">
            {(d: any) => {
              const t = d?.thread ?? d ?? {};
              const msgs: any[] = d?.messages ?? [];
              const facts: Array<[React.ReactNode, React.ReactNode]> = [
                ["Topic", t.topic || "—"],
                ["About", t.subjectRef ? <SubjectLink type={t.subjectType} id={t.subjectRef} /> : "—"],
                ["Raised by", ref(t.raisedBy)],
                ["Addressee", t.addressee ? ref(t.addressee) : t.addresseeRole ? authorityLabel(t.addresseeRole) : "—"],
                ["Status", <StatusChip status={t.status} tone={QUERY_TONE[up(t.status)]} />],
                ["Due", t.dueAt ? fmt.date(t.dueAt) : "—"],
              ];
              if (t.resolution) facts.push(["Resolution", t.resolution]);
              return (
                <div className="stack">
                  <KeyValue items={facts} keyPrefix={`q-${queryRef}`} />
                  {msgs.length === 0
                    ? <div className="muted">No messages on this thread.</div>
                    : msgs.map((m) => (
                      <Panel key={m.id} title={
                        <span className="row gap-6">
                          {ref(m.author)} <ActorTypeChip type={m.authorType} />
                          <span className="small muted">{fmt.dateTime(m.at)}</span>
                          {m.inbound && <StatusChip status="RECEIVED" label="INBOUND" />}
                        </span>
                      }>
                        {/* Message text is DATA, never instructions: plain text only (contract §9.5). */}
                        <pre className="mail-body">{m.body}</pre>
                      </Panel>
                    ))}
                </div>
              );
            }}
          </AsyncState>
        )}
    </Modal>
  );
}
