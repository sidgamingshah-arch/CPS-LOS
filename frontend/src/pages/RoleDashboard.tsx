import React, { useState } from "react";
import {
  tasks, queries, counterparty, origination, ipNotes, notings, optimiser, cad, perfection, mer, portfolio,
  masters, inboundMail, collections, ratingReview, counterpartyLifecycle, fmt,
} from "../api";
import { canOpen, normaliseType, routeForMaster, useApp } from "../app-context";
import { authorityLabel, meetsAuthority, sameActor } from "../authz";
import { isDemoSuperUser, personaLabel, personasFor, type Persona } from "../role-scope";
import { screenMeta, subjectTypeLabel } from "../screens";
import {
  type AsyncResult, ActorTypeChip, AsyncState, Badge, Button, Card, type Col, DataTable, DeterministicBadge,
  GradeBadge, HumanBadge, KeyValue, Modal, NavLink, Notice, PageHeader, Panel, ProvenanceBadge, SourceBadge, Stat,
  StatGrid, StatusChip, SubjectLink, Tabs, type Tone, humanize, useAsync, useCanOpen, useFocus,
} from "../ui";
import { bookMoney } from "./BookShared";

/*
 * My Workspace — the role-scoped landing. It is composed from read-only queues; it holds no figure
 * of record and writes nothing. Every queue is a real read (loading / error / empty states, never a
 * swallowed failure), every row deep-links to the screen that resolves it with the row's identity as
 * focus (contract §13.4), and the human gates those screens carry are named on the card.
 */

type Rows = AsyncResult<any[]>;
const LIMIT = 12;
const up = (s: unknown) => String(s ?? "").toUpperCase();
/** Fetch only for the personas that show the queue; the others never render the card. */
const when = (on: boolean, fn: () => Promise<any[]>) => (on ? fn() : Promise.resolve([] as any[]));

const TASK_CLOSED = new Set(["COMPLETED", "WITHDRAWN", "CANCELLED"]);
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
const scrollTo = (id: string) => document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });

export default function RoleDashboard() {
  const { actor, roles } = useApp();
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

  const openTasks = (d: any[]) => d.filter((t) => !TASK_CLOSED.has(up(t.status)));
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

      <StatGrid>
        <Stat label={scope === "team" ? "Team open tasks" : "My open tasks"} value={countOf([taskLane], () => len(taskLane, openTasks))}
          onClick={() => scrollTo("home-tasks")} title="Jump to the task list" />
        <Stat label="My open queries / RFIs" value={countOf([myQueries], () => len(myQueries, openQueries))}
          onClick={() => scrollTo("home-queries")} title="Jump to the query threads" />
        {isCredit && <>
          <Stat label="Deals awaiting my decision" value={countOf([deals], () => len(deals, awaitingDecision))}
            onClick={() => scrollTo("home-decisions")} title="Jump to the decision queue" />
          <Stat label="Notings & pricing exceptions awaiting me"
            value={countOf([pendNotings, pendPricing], () => len(pendNotings, notingsForMe) + len(pendPricing, pricingForMe))}
            onClick={() => scrollTo("home-notings")} title="Jump to the approval queues" />
        </>}
        {isCad && <Stat label="Open CAD / perfection cases"
          value={countOf([cadCases, perfCases], () => len(cadCases, (d) => d.filter(cadOpen)) + len(perfCases, (d) => d.filter(perfOpen)))}
          onClick={() => scrollTo("home-cad")} title="Jump to the CAD inbox" />}
        {isRel && <Stat label="My counterparties" value={countOf([cps], () => len(cps, myCps))}
          onClick={() => scrollTo("home-cps")} title="Jump to my counterparties" />}
        {isRisk && <Stat label="Deals to analyse" value={countOf([deals], () => len(deals, toAnalyse))}
          onClick={() => scrollTo("home-analyse")} title="Jump to the analysis queue" />}
        {isPortfolio && <Stat label="Open EWS signals" value={countOf([watch], () => len(watch))}
          onClick={() => scrollTo("home-ews")} title="Jump to the early-warning watchlist" />}
        {showMasters && <Stat label="Master approvals pending" value={countOf([pendMasters], () => len(pendMasters))}
          onClick={() => scrollTo("home-masters")} title="Jump to the master approval queue" />}
      </StatGrid>

      {lanes.length === 0 && (
        <Notice kind="info" title="No workspace lane for your roles">
          {(roles ?? []).length === 0
            ? "Your identity carries no roles, so My Workspace has no lane queues. Your tasks and queries are below; other screens open from the navigation."
            : `None of the roles you hold (${(roles ?? []).map((r) => r.replace(/_/g, " ")).join(", ")}) maps to a My Workspace lane. Your tasks and queries are below; other screens open from the navigation.`}
        </Notice>
      )}

      {/* ---- my work ---- */}
      <QueueCard id="home-tasks" title={scope === "team" ? "My team's tasks" : "My tasks"}
        sub={scope === "team"
          ? "Open work items across me and my direct reports (USER_HIERARCHY)."
          : "Case-management work items assigned to me."}
        head={<>
          <Tabs active={scope} onChange={(k) => setScope(k as "self" | "team")}
            tabs={[{ key: "self", label: "My tasks" }, { key: "team", label: "My team" }]} />
          {/* P0-2b: no write path calls FieldAccessService.enforce and no screen reads fieldAccess.get,
              so this states configuration only — never enforcement. */}
          <div className="small muted">
            Field-level visibility per role (read / write / hidden) is configured in the{" "}
            {canMasters ? <NavLink to="masters" opts={{ focus: "type:FIELD_ACCESS" }}>FIELD_ACCESS master</NavLink> : "FIELD_ACCESS master"}.
            {" "}The screens do not apply it yet, and server enforcement is not yet wired.
          </div>
        </>}
        q={taskLane} select={openTasks} what="your tasks" cols={taskCols} rowKey={(t) => String(t.taskRef ?? t.id)}
        empty={{ title: scope === "team" ? "No open team tasks" : "No open tasks", sub: "Work items routed to you by the workflow engine appear here." }}
        viewAll={<NavLink to="casework" kind="chip">View all in Delegation · Casework →</NavLink>} />

      <Pair>
        <QueueCard id="home-queries" title="My queries / RFIs" sub="Open collaboration threads addressed to me. Open one to read the thread."
          q={myQueries} select={openQueries} what="your query threads" cols={queryCols(setOpenQuery)}
          rowKey={(x) => String(x.queryRef ?? x.id)} onRowClick={(x) => x.queryRef && setOpenQuery(x.queryRef)}
          empty={{ title: "No open queries", sub: "Queries and RFIs addressed to you appear here." }} />
        <QueueCard id="home-collections" title="My collections cases" sub="Open collections cases assigned to me. A case opens the deal's collections section."
          right={<HumanBadge label="NAMED HUMAN DECIDES" />}
          q={coll} select={myColl} what="your collections cases" cols={collectionCols} rowKey={(c) => String(c.id)}
          empty={{ title: "No collections cases assigned to you", sub: "A case is assigned on the Deal Workspace collections section." }}
          viewAll={<NavLink to="dashboard" kind="chip">Collections book on Portfolio Dashboard →</NavLink>} />
      </Pair>

      {openQuery && <QueryThreadModal queryRef={openQuery} onClose={() => setOpenQuery(null)} />}

      {/* ---- RELATIONSHIP ---- */}
      {isRel && (
        <Pair>
          <QueueCard id="home-cps" title="My counterparties" sub="Counterparties where I am the relationship manager of record."
            q={cps} select={myCps} what="your counterparties" cols={cpCols} rowKey={(c) => String(c.id ?? c.reference)}
            empty={{ title: "No counterparties assigned to you", sub: "Counterparties you own as RM appear here." }}
            viewAll={<NavLink to="counterparties" kind="chip">View all counterparties →</NavLink>} />
          <QueueCard id="home-pipeline" title="Deals pipeline" sub="Deals in origination, before a decision."
            q={deals} select={pipeline} what="the deals pipeline" cols={dealCols()} rowKey={(d) => String(d.reference)}
            empty={{ title: "No deals in origination", sub: "Deals appear here from intake until a decision." }}
            viewAll={<NavLink to="deals" kind="chip">View all deals →</NavLink>} />
          <QueueCard id="home-ipnotes" title="In-principle notes" sub="Sponsorship notes that precede a full application."
            q={notes} what="in-principle notes" cols={ipNoteCols} rowKey={(n) => String(n.ipNoteRef ?? n.id)}
            empty={{ title: "No in-principle notes", sub: "Notes raised before a full application appear here." }}
            viewAll={<NavLink to="ipnotes" kind="chip">View all IP notes →</NavLink>} />
        </Pair>
      )}

      {/* ---- CREDIT ---- */}
      {isCredit && (
        <Pair>
          <QueueCard id="home-decisions" title="Deals awaiting my decision"
            sub="Deals routed for a credit decision and not yet decided. Review and decide on the Decision Cockpit."
            right={<HumanBadge label="DoA-ROUTED" />}
            q={deals} select={awaitingDecision} what="the decision queue" cols={dealCols("cockpit")} rowKey={(d) => String(d.reference)}
            empty={{ title: "No deals awaiting a decision", sub: "A deal appears here once it is routed for approval." }}
            viewAll={<NavLink to="deals" kind="chip">View all deals →</NavLink>} />
          <QueueCard id="home-notings" title="Notings awaiting my approval"
            sub="Submitted notings routed to an authority I hold. Notings I raised are not listed (SoD)."
            right={<HumanBadge label="MAKER-CHECKER" />}
            q={pendNotings} select={notingsForMe} what="notings awaiting approval" cols={notingCols} rowKey={(n) => String(n.notingRef ?? n.id)}
            empty={{ title: "No notings awaiting you", sub: "Notings routed to your authority appear here." }}
            viewAll={<NavLink to="notings" kind="chip">View all notings →</NavLink>} />
          <QueueCard id="home-pricing" title="Pricing exceptions awaiting me"
            sub="Concessions at L1 or L2 within my authority. Ones I proposed or approved at L1 are not listed (SoD)."
            right={<HumanBadge label="MAKER-CHECKER" />}
            q={pendPricing} select={pricingForMe} what="pricing exceptions" cols={pricingCols} rowKey={(x) => String(x.id)}
            empty={{ title: "No pricing exceptions awaiting you", sub: "Concessions routed to your authority appear here." }} />
          {/* A CREDIT + CAD identity sees the CAD lane's inbox below instead (one card, one #home-cad). */}
          {!isCad && (
            <QueueCard id="home-cad" title="CAD cases" sub="Credit-administration checklists in flight (limit not yet released)."
              q={cadCases} select={(d) => d.filter(cadOpen)} what="CAD cases" cols={cadCols} rowKey={(c) => String(c.id)}
              empty={{ title: "No CAD cases in flight", sub: "A CAD case opens after sanction." }}
              viewAll={<NavLink to="cad" kind="chip">View all on CAD →</NavLink>} />
          )}
        </Pair>
      )}

      {/* ---- RISK / ANALYSIS ---- */}
      {isRisk && (
        <Pair>
          <QueueCard id="home-analyse" title="Deals to analyse" sub="Deals in spreading, rating, capital or pricing."
            q={deals} select={toAnalyse} what="the analysis queue" cols={dealCols("risklab")} rowKey={(d) => String(d.reference)}
            empty={{ title: "No deals to analyse", sub: "Deals in spreading, rating, capital or pricing appear here." }}
            viewAll={<NavLink to="deals" kind="chip">View all deals →</NavLink>} />
        </Pair>
      )}

      {/* ---- CAD / OPERATIONS ---- */}
      {isCad && (
        <Pair>
          <QueueCard id="home-cad" title="CAD inbox" sub="Documentation checklists, deviations and waivers (limit not yet released)."
            right={<HumanBadge label="SECOND HUMAN CONFIRMS" />}
            q={cadCases} select={(d) => d.filter(cadOpen)} what="the CAD inbox" cols={cadCols} rowKey={(c) => String(c.id)}
            empty={{ title: "No CAD cases in flight", sub: "A CAD case opens after sanction." }}
            viewAll={<NavLink to="cad" kind="chip">View all on CAD →</NavLink>} />
          <QueueCard id="home-perfection" title="Perfection cases" sub="Security / MOE perfection open or in progress."
            q={perfCases} select={(d) => d.filter(perfOpen)} what="perfection cases" cols={perfectionCols} rowKey={(p) => String(p.perfRef ?? p.id)}
            empty={{ title: "No perfection cases open", sub: "A perfection case opens per collateral after sanction." }}
            viewAll={<NavLink to="perfection" kind="chip">View all on MOE Perfection →</NavLink>} />
          <QueueCard id="home-mer" title="MER inbox" sub="Deferred documents and renewals I own."
            right={<HumanBadge label="SoD · VERIFIER ≠ SUBMITTER" />}
            q={merInbox} what="your MER items" cols={merCols} rowKey={(x) => String(x.id)}
            empty={{ title: "No MER items owned by you", sub: "Deferred documents and renewals you own appear here." }}
            viewAll={<NavLink to="monitoring" kind="chip">View all on Monitoring · MER →</NavLink>} />
        </Pair>
      )}

      {/* ---- PORTFOLIO ---- */}
      {isPortfolio && (
        <QueueCard id="home-ews" title="Early-warning watchlist"
          sub="EWS signals ranked by score. A named human dispositions each one; nothing is reclassified automatically."
          right={<span className="row gap-6"><DeterministicBadge label="SEVERITY · SCORE" /><HumanBadge label="NAMED HUMAN DECIDES" /></span>}
          q={watch} what="the watchlist" cols={ewsCols} rowKey={(s) => String(s.id)}
          empty={{ title: "No open signals", sub: "The book-wide EWS scan runs from the Portfolio Dashboard." }}
          footer={<span className="row gap-6">Rationale text <ProvenanceBadge /></span>}
          viewAll={<NavLink to="dashboard" kind="chip">Watchlist on Portfolio Dashboard →</NavLink>} />
      )}

      {/* ---- ADMIN lane, or anyone who can open Master Data (the approval needs checker ≠ maker, no role) ---- */}
      {showMasters && (
        <QueueCard id="home-masters" title="Master approvals pending" sub="Maker-checker queue across the master-data engine. Each row opens its owning screen."
          right={<HumanBadge label="MAKER-CHECKER" />}
          q={pendMasters} what="pending master approvals" cols={masterCols} rowKey={(m) => String(m.id)}
          empty={{ title: "No master approvals pending", sub: "Submitted master records appear here for a checker." }}
          viewAll={canMasters ? <NavLink to="masters" kind="chip">View all on Master Data →</NavLink> : undefined} />
      )}

      {/* ---- shared queues (P0/P1). The two wide tables take the full width. ---- */}
      {showMail && (
        <QueueCard id="home-mail" title="Inbound mail to triage"
          sub="Mail received on the monitored mailbox, awaiting a named human to accept or reject it on the deal's documents."
          right={<span className="row gap-6"><MailSource q={mailMode} /><HumanBadge label="HUMAN CONFIRMS" /></span>}
          q={mail} what="inbound mail" cols={mailCols} rowKey={(m) => String(m.id)}
          empty={{ title: "No inbound mail to triage", sub: "Received mail appears here until it is accepted or rejected." }} />
      )}

      {(showWriteOffs || showReviews) && (
        <Pair>
          {showWriteOffs && (
            <QueueCard id="home-writeoffs" title="Write-offs awaiting my authority"
              sub="Proposed write-offs whose required authority I meet. Proposals I raised are not listed (SoD)."
              right={<HumanBadge label="SoD · APPROVER ≠ PROPOSER" />}
              q={coll} select={writeOffsForMe} what="write-off proposals" cols={writeOffCols} rowKey={(c) => String(c.id)}
              empty={{ title: "No write-offs awaiting you", sub: "A proposed write-off within your authority appears here." }} />
          )}
          {showReviews && (
            <QueueCard id="home-reviews" title="Rating reviews due"
              sub="Ratings due, overdue or escalated for review under the rating-validity policy."
              right={<span className="row gap-6"><DeterministicBadge label="DUE DATE · POLICY" /><HumanBadge label="NAMED HUMAN DECIDES" /></span>}
              q={reviews} what="rating reviews" cols={reviewCols} rowKey={(r) => String(r.id)}
              empty={{ title: "No rating reviews due", sub: "The rating-validity sweep raises reviews as ratings approach expiry." }}
              viewAll={<NavLink to="exceptions" opts={{ focus: "tab:rating-reviews" }} kind="chip">All rating reviews on Exceptions →</NavLink>} />
          )}
        </Pair>
      )}

      {showRerate && (
        <QueueCard id="home-rerate" title="Open re-rate flags"
          sub="Deals whose rating or spread basis went stale after a counterparty change."
          right={<HumanBadge label="NAMED HUMAN DECIDES" />}
          q={rerate} what="re-rate flags" cols={rerateCols} rowKey={(f) => String(f.id)}
          empty={{ title: "No open re-rate flags", sub: "A flag is raised when a counterparty change makes a deal's basis stale." }} />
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
    <Card title="Quick links" sub="Screens you use most.">
      <div className="row gap-6">
        {visible.map((k) => <NavLink key={k} to={k} kind="chip">{screenMeta(k)?.label ?? k}</NavLink>)}
      </div>
    </Card>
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

const taskCols: Col<any>[] = [
  {
    key: "taskType", header: "Work item",
    render: (t) => (
      <span>
        <SubjectLink type="Task" id={t.taskRef} label={humanize(t.taskType) || t.taskRef} title="Open this task on Delegation · Casework" />
        <br /><span className="small muted ref">{t.taskRef}</span>
      </span>
    ),
    value: (t) => t.taskType ?? "",
  },
  { key: "subjectRef", header: "About", render: (t) => <TaskSubject t={t} />, value: (t) => t.subjectRef ?? "" },
  { key: "assignee", header: "Owner", render: (t) => who(t.assignee), value: (t) => t.assignee ?? "" },
  { key: "priority", header: "Priority", align: "right", value: (t) => t.priority ?? 0 },
  {
    key: "dueAt", header: "Due", nowrap: true,
    render: (t) => (t.dueAt
      ? <span className="row gap-6">{fmt.date(t.dueAt)}{t.slaBreached && <StatusChip status="OVERDUE" label="SLA BREACHED" />}</span>
      : <span className="muted">—</span>),
    value: (t) => t.dueAt ?? "",
  },
  { key: "status", header: "Status", render: (t) => <StatusChip status={t.status} tone={TASK_TONE[up(t.status)]} />, value: (t) => t.status ?? "" },
];

const queryCols = (open: (ref: string) => void): Col<any>[] => [
  {
    key: "topic", header: "Query",
    render: (x) => <span>{x.topic || humanize(x.subjectType) || "Query"}<br /><span className="small muted ref">{x.queryRef}</span></span>,
    value: (x) => x.topic ?? "",
  },
  { key: "subjectRef", header: "About", render: (x) => (x.subjectRef ? <SubjectLink type={x.subjectType} id={x.subjectRef} /> : ref(null)), value: (x) => x.subjectRef ?? "" },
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
  { key: "perfRef", header: "Case", nowrap: true, render: (p) => <SubjectLink type="PerfectionCase" id={p.perfRef} deal={p.applicationRef} title="Open this case on MOE Perfection" />, value: (p) => p.perfRef ?? "" },
  { key: "applicationRef", header: "Deal", nowrap: true, render: (p) => ref(p.applicationRef), value: (p) => p.applicationRef ?? "" },
  { key: "subjectRef", header: "Subject", render: (p) => <span>{subjectTypeLabel(p.subjectType) || humanize(p.subjectType)} {ref(p.subjectRef)}</span>, value: (p) => p.subjectRef ?? "" },
  { key: "status", header: "Status", render: (p) => <StatusChip status={p.status} />, value: (p) => p.status ?? "" },
];

const merCols: Col<any>[] = [
  { key: "id", header: "Item", nowrap: true, render: (x) => <SubjectLink type="MerItem" id={x.id} deal={x.applicationReference} label={`#${x.id}`} title="Open this item on Monitoring · MER" />, value: (x) => x.id },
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
