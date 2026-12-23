/**
 * case-frame.tsx — the case frame and the case navigator's sidebar section (docs/CASE-NAV-PLAN.md §2.2,
 * §2.3, §6.1; docs/WORKBENCH-IA-PLAN.md W2; UI contract §1.1, §2.2, §12.1, §17).
 *
 *   section.case-frame[data-stage][data-ref]
 *     .case-band
 *       .deal-bar.case-head[data-deal][data-locked]   the ONE deal context (registers as the deal bar)
 *         title row (… nav.case-wide[data-case-wide-links] > a.case-wide-link[data-case-wide=<key>], Switch deal)
 *         line 2 · details.case-cards > .case-facts[data-case-facts]
 *       ol.stage-bar > li > a.stage-seg[data-stage][data-status]   (each opens its stage's landing for this reader)
 *     .nba-strip[data-nba-step][data-nba-stance][data-nba-owner]
 *     section.stage-strip[data-stage-strip][data-expanded]     the stage summary strip (pages/hub-strip.tsx, lazy)
 *   <the routed page, unchanged: its own single PageHeader and h1, whose title row carries
 *     nav.stage-tabs[data-case-nav] > .stage-tab-group[data-workbench] > a.stage-tab[data-tab] (and a group's More)>
 *
 * The stage hub pages are retired: a stage is its workbenches' tabs (case-stages.ts), its status and readiness sit
 * in the strip on every framed screen of the stage, and the stepper, the screens panel, the rail chip and openCase
 * land on the stage's landing. The case-wide screens (the Deal file, Workflow & SLA, Notings) are links in the band.
 *
 * The wrapper is ALWAYS mounted by App (CaseFrame returns [head | null, page]), so turning the frame on or
 * off never remounts the page. Outside a frame it adds no DOM node at all: module mode is byte-identical.
 * The frame is not a page header: it carries no `.page-header` and no `h1` (contract §1.1).
 *
 * Status, readiness and the next action come only from the shell's single case state (case-state.ts →
 * case-rules.ts). The frame never writes: its controls are links, the Switch deal picker sets the active
 * deal, and the cards and strip disclosures are per-viewer preferences. Out-of-scope stages are status-only (§4).
 */
import { Suspense, lazy, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import "./case-frame.css";
import { buildHash, useApp, type NavOpts } from "./app-context";
import { fmt } from "./api";
import {
  CASE_WIDE_LINKS, screenMeta, stageDef, stageEntry, stageGroups, stageTabs, STAGES, workbenchMeta,
  type StageKey, type StageTab, type StageTabFlags,
} from "./screens";
import { term, useNomenclature } from "./nomenclature";
import { CaseTabsContext, useCaseFrame, type CaseFrameValue } from "./case-frame-context";
import {
  INCREMENTAL_NOT_STATED, caseRating, caseTasks, existingExposure, proposedExposure, useCaseHeader,
  useCaseTasks, validityText,
} from "./case-header";
import { ownerNotTrackedText, stageSlaView, trackedOwner } from "./case-view-facts";
import {
  SOURCE_LABEL, STAGE_LABELS, STAGE_TONE, codeLead, stageInScope, waitingOnFor, type StageState,
} from "./case-rules";
import type { CaseStateResult } from "./case-state";
import { buildViewer, describeStep, firstClause, RULE_DERIVED_LABEL } from "./case-next-action";
import {
  Badge, Button, Card, CaseFact, DegradedNotice, EntityPicker, Fwd, GradeBadge, InfoDot, NavLink, Notice, StatusChip,
  dealPickerItems, dirGlyph, figureNode, figureTitle, humanize, useCanOpen, useDeal, useDeals,
} from "./ui";

/* ------------------------------------------------------------------ shared helpers */

const lsGet = (k: string): string | null => { try { return localStorage.getItem(k); } catch { return null; } };
const lsSet = (k: string, v: string) => { try { localStorage.setItem(k, v); } catch { /* ignore */ } };
const CARDS_KEY = "helix.case.cards";

/** The conditional-tab flags (§3), each true / false only when a record states it. */
export function stageTabFlags(cs: CaseStateResult | null): StageTabFlags {
  const f = cs?.facts;
  const st = f?.structure;
  const d = f?.decision;
  return {
    syndicated: st?.s === "ok" ? String(st.v.structureType ?? "").toUpperCase() === "SYNDICATION" : st?.s === "none" ? false : null,
    committeeMode: d?.s === "ok" ? d.v.committeeMode : null,
    coiRequired: d?.s === "ok" ? d.v.requireCoiAttestation : null,
  };
}

/** True when at least one of the stage's tabs (its workbenches' and its embeds') passes canOpen (§4). */
export function useStageScope(): (stage: StageKey) => boolean {
  const ctx = useApp();
  const viewer = useMemo(() => buildViewer(ctx), [ctx]);
  return (stage) => stageInScope(stageDef(stage).tabs.map((t) => t.key), viewer.canOpen);
}

/**
 * A stage tab's label before nomenclature: its own on the stage (an embed's, case-stages.ts: "Limits tree"), else the
 * one its workbench gives it, else its screen's registry label.
 */
export function stageTabLabel(tab: StageTab): string {
  return tab.label ?? workbenchMeta(tab.workbench)?.tabs.find((t) => t.key === tab.key)?.label ?? screenMeta(tab.key)?.label ?? tab.key;
}

/** The screens an out-of-scope stage's details are on ("Details are on X, Y, outside your workspace scope"). */
export function withheldLine(stage: StageKey): string {
  const names = stageDef(stage).tabs.filter((t) => t.primary).map((t) => term(stageTabLabel(t)));
  return `Details are on ${names.join(", ")}, outside your workspace scope`;
}

/** What a stage tab's link carries besides the deal: the deal's counterparty, for a counterparty-carrying tab. */
function tabOpts(tab: StageTab, deal: any | null): NavOpts | undefined {
  return tab.carry === "cp" && deal?.counterpartyRef ? { cp: String(deal.counterpartyRef) } : undefined;
}

/**
 * Where a case opens (ctx.openCase, the rail's deal chip; docs/WORKBENCH-IA-PLAN.md §5): its ACTIVE stage — the case
 * rules' — on the tab the next action targets when that is one of the active stage's tabs the reader can open, else
 * on the stage's landing (or its first tab the reader can open). A stage the reader can open nothing in opens the
 * case-wide Deal file, framed in that stage. With no case state yet (`cs` null or still loading) it is the first
 * stage's entry; the shell jumps once the state arrives. A counterparty-carrying tab carries the deal's counterparty.
 */
export function caseOpenTarget(cs: CaseStateResult | null, canOpen: (key: string) => boolean): { view: string; stage: StageKey; opts?: NavOpts } {
  const ready = !!cs && !cs.loading;
  const stage: StageKey = ready ? cs!.state.active : "request";
  const flags = stageTabFlags(ready ? cs : null);
  const tabs = stageTabs(stage, flags).filter((t) => canOpen(t.key));
  const step = ready ? cs!.steps[0] : undefined;
  const entry = stageEntry(stage, canOpen, flags);
  const tab = (step && !step.terminal && step.screen ? tabs.find((t) => t.key === step.screen) : undefined)
    ?? tabs.find((t) => t.key === entry);
  if (!tab) return { view: "workspace", stage };
  return { view: tab.key, stage, opts: tabOpts(tab, ready ? cs!.deal : null) };
}

/** A link that navigates in place (push) and carries arbitrary data-* attributes (the stage bar, tabs). */
function CaseLink({ to, opts, className, current, title, children, attrs }: {
  to: string; opts?: NavOpts; className: string; current?: "page" | "step"; title?: string; children: ReactNode;
  attrs?: Record<string, string | undefined>;
}) {
  const ctx = useApp();
  return (
    <a className={className} href={buildHash(to, ctx.ref, opts)} title={title} aria-current={current} {...attrs}
      onClick={(e) => {
        if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
        e.preventDefault();
        ctx.nav(to, undefined, opts);
      }}>
      {children}
    </a>
  );
}

/** The stage dot: never colour alone — the status word is in the title and in .sr-only text. */
export function StageDot({ s, withheld }: { s: StageState | undefined; withheld?: boolean }) {
  const status = s?.status ?? "LOADING";
  const title = !s || status === "LOADING" ? "Reading the case"
    : status === "NOT_STATED" ? `Status not stated — ${s.sources.map((x) => SOURCE_LABEL[x]).join(", ")} could not be read`
    : withheld ? s.label.split(" · ")[0] : s.label;
  return (
    <span className={`stage-dot tone-${STAGE_TONE[status]}`} data-status={status} title={title} aria-hidden={false}>
      <span className="sr-only">{title}</span>
    </span>
  );
}

/* ------------------------------------------------------------------ the wrapper */

/**
 * Always mounted around the routed page. Slot 0 is the frame head (or null), slot 1 is always the page,
 * so framing never remounts it; unframed it adds no DOM node.
 */
export function CaseFrame({ children }: { children: ReactNode }) {
  const frame = useCaseFrame();
  // The stage's screens ride on the page's own title row (PageHeader reads CaseTabsContext), so a framed page reads
  // "title · its stage's tabs" in one line. The provider is always mounted: framing never moves the page in the tree.
  const tabs = frame ? <StageTabs frame={frame} /> : null;
  return (
    <>
      {frame ? <CaseFrameHead frame={frame} /> : null}
      <CaseTabsContext.Provider value={tabs}>{children}</CaseTabsContext.Provider>
    </>
  );
}

function CaseFrameHead({ frame }: { frame: CaseFrameValue }) {
  const cs = frame.state;
  const { deal } = useDeal();
  const label = `Case ${frame.ref}${deal?.counterpartyName ? ` · ${deal.counterpartyName}` : ""}`;
  return (
    <section className="case-frame" data-stage={frame.stage} data-ref={frame.ref} aria-label={label}>
      {/* The case band: who the case is, its one status, one line of facts and the five stages. */}
      <div className="case-band">
        <CaseHead frame={frame} />
        <StageBar frame={frame} />
      </div>
      <NextActionStrip frame={frame} />
      {cs && cs.state.failed.length > 0 && (
        <DegradedNotice source="Case state" error={cs.state.failed.map((x) => SOURCE_LABEL[x.source]).join(", ")}>
          {cs.state.failed.map((x) => SOURCE_LABEL[x.source]).join(", ")} could not be read; the stages that need them read NOT STATED
        </DegradedNotice>
      )}
      {/* The stage summary strip (the retired hub's content), directly above the page's title row and its stage tabs.
          Its chunk loads with the first framed screen; until then an empty line holds its place. */}
      <Suspense fallback={<section className="stage-strip stage-strip-loading" data-stage-strip={frame.stage} aria-busy="true" />}>
        <StageSummaryStrip stage={frame.stage} reference={frame.ref} cs={cs} />
      </Suspense>
    </section>
  );
}

/** The stage summary strip (pages/hub-strip.tsx): the five stage summaries load with it, on the first framed screen. */
const StageSummaryStrip = lazy(() => import("./pages/hub-strip"));

/* ------------------------------------------------------------------ the case-wide links (§2.2; plan correction 6) */

/**
 * The screens that belong to every stage — the Deal file, Workflow & SLA and Notings — as links in the case band,
 * never stage tabs. Each is listed only when the reader can open it; the open one is marked current. Workflow & SLA's
 * owner-only Withdraw case stays the page's own gate (its reason shown before the click); this is only a link.
 */
function CaseWideLinks({ view }: { view: string }) {
  const ctx = useApp();
  useNomenclature();
  const viewer = useMemo(() => buildViewer(ctx), [ctx]);
  const links = CASE_WIDE_LINKS.filter((l) => viewer.canOpen(l.key));
  if (links.length === 0) return null;
  return (
    <nav className="case-wide" data-case-wide-links="" aria-label="Case-wide screens">
      {links.map((l) => (
        <CaseLink key={l.key} to={l.key} className={`case-wide-link${l.key === view ? " current" : ""}`}
          current={l.key === view ? "page" : undefined} attrs={{ "data-case-wide": l.key }}>
          {term(l.label)}
        </CaseLink>
      ))}
    </nav>
  );
}

/* ------------------------------------------------------------------ the case head */

function CaseHead({ frame }: { frame: CaseFrameValue }) {
  const ctx = useApp();
  const { registerDealBar } = ctx;
  useEffect(() => registerDealBar(), [registerDealBar]);
  const { deal, loading, errorStatus } = useDeal();
  const { deals, loading: dealsLoading } = useDeals();
  const cs = frame.state;
  const [switching, setSwitching] = useState(errorStatus === 404);
  useEffect(() => { if (errorStatus === 404) setSwitching(true); }, [errorStatus]);
  // "Switched to <ref> (was <prev>)" when the case changed by any route other than Switch deal (an "All open" row).
  const prev = useRef(frame.ref);
  const bySwitch = useRef(false);
  const [switched, setSwitched] = useState<string | null>(null);
  useEffect(() => {
    if (prev.current !== frame.ref) {
      setSwitched(bySwitch.current ? null : `Switched to ${frame.ref} (was ${prev.current})`);
      bySwitch.current = false;
      prev.current = frame.ref;
    }
  }, [frame.ref]);
  const items = useMemo(() => dealPickerItems(deals, deal), [deals, deal]);
  const pill = cs?.state.pill;
  const notFound = !deal && errorStatus === 404;
  const cp = cs?.facts.counterparty;
  const group = cp?.s === "ok" ? (cp.v.groupId != null && cp.v.groupId !== "" ? `tagged #${cp.v.groupId}` : "not tagged") : cp?.s === "loading" ? "…" : "NOT STATED";
  const kyc = cp?.s === "ok" ? (cp.v.kycStatus ?? "NOT STATED") : cp?.s === "loading" ? "…" : "NOT STATED";
  const props = cs?.facts.proposals;
  const proposal = props?.s === "ok" ? (props.v.count ? `v${props.v.latestVersion ?? props.v.count} (latest; the decision records no version)` : "none yet") : props?.s === "failed" ? "NOT STATED" : "…";
  const struct = cs?.facts.structure;
  const structure = struct?.s === "ok" ? String(struct.v.structureType ?? "STANDARD").replace(/_/g, " ") : struct?.s === "none" ? "STANDARD" : struct?.s === "failed" ? "NOT STATED" : "…";
  // The one line of facts under the name: the reference, the request as originated (product · amount · tenor) and the
  // segment — each quoted from the deal row, nothing derived. The rest of the case's facts are one click away.
  const amount = deal && typeof deal.requestedAmount === "number" ? fmt.money(deal.requestedAmount, deal.currency || "INR") : null;
  const factsLine = (
    <span className="case-facts-line">
      <span className="ref mono">{frame.ref}</span>
      {deal?.facilityType && <span>{humanize(String(deal.facilityType))}{amount && <> · requested <b>{amount}</b></>}</span>}
      {deal?.tenorMonths != null && <span>{deal.tenorMonths} months</span>}
      {deal?.segment && <span>{humanize(String(deal.segment))}</span>}
    </span>
  );
  return (
    <div className="deal-bar case-head" data-deal={frame.ref} data-locked="true">
      <div className="case-head-row">
        <p className="case-head-title">{deal?.counterpartyName ?? (notFound ? `Deal ${frame.ref} not found` : loading ? "Loading the case…" : "Counterparty not stated")}</p>
        {pill && <span data-pill={pill.state}>{/* tone override: the pill's tone is the case state's, not the label's */}<StatusChip status={pill.state} label={pill.label} tone={pill.tone} title={pill.title} /></span>}
        <div className="case-head-links">
          {ctx.view !== "customer360" && <NavLink to="customer360">Customer-360</NavLink>}
          {/* The case-wide screens (once the case-file link and a stage tab): links on every stage. */}
          <CaseWideLinks view={ctx.view} />
          <Button kind="ghost" size="sm" onClick={() => setSwitching((s) => !s)} ariaLabel="Switch deal">{switching ? "Close" : "Switch deal ▾"}</Button>
        </div>
      </div>
      {switching && (
        <div className="case-switch">
          <EntityPicker label="Deal" items={items} value={ctx.ref ?? null} loading={dealsLoading && deals.length === 0}
            recentIds={ctx.recentDeals} placeholder="Select a deal" className="deal-bar-picker"
            onChange={(id) => { if (id && id !== ctx.ref) { bySwitch.current = true; ctx.setDeal(id); } setSwitching(false); }} />
        </div>
      )}
      {switched && <div className="case-switched small" role="status">{switched}</div>}
      {/* The deal's secondary facts live inside the Case facts fold (closed by default), opened from the facts line. */}
      {deal ? <CaseCards reference={frame.ref} deal={deal} cs={cs} summaryLine={factsLine} line2={(
        <div className="case-head-line2 small">
          <span>Deal status (origination) <StatusChip status={deal?.status ?? null} /></span>
          <span>Proposal {proposal}</span>
          <span>Group: {group}</span>
          <span>Structure {structure}</span>
          <span>KYC {String(kyc).replace(/_/g, " ")}</span>
        </div>
      )} /> : <div className="case-facts-line-wrap">{factsLine}</div>}
    </div>
  );
}

/* ------------------------------------------------------------------ the three cards (§2.2a) */

function initialCardsOpen(): boolean {
  // Closed unless this viewer opened it before: the head stays short, the facts are one click away.
  return lsGet(CARDS_KEY) === "open";
}

function CaseCards({ reference, deal, cs, line2, summaryLine }: {
  reference: string; deal: any; cs: CaseStateResult | null; line2?: ReactNode; summaryLine?: ReactNode;
}) {
  const [open, setOpen] = useState(initialCardsOpen);
  // The same reads (and keys) as the DealContextBar's DealCaseFacts — shared with the case state.
  const h = useCaseHeader(reference, deal?.status);
  const t = useCaseTasks(reference, deal?.status);
  const dec = h.decision.data;
  const rating = caseRating(h.summary.data, dec);
  const proposedLoading = h.decision.loading || (!dec?.routingBasis && h.envelope.loading);
  const proposed = proposedLoading ? null : proposedExposure(dec, h.envelope.data, deal, { decision: h.decision.error, envelope: h.envelope.error });
  const existing = h.decision.loading ? null : existingExposure(dec, h.decision.error);
  const validity = h.validity.loading ? null : validityText(h.validity.data, rating.ratingId);
  const tasks = t.loading ? null : caseTasks(t.data, dec, rating);
  // LIFECYCLE-PLAN §6.2: the tracker's owner verdict (workflow-service's, quoted by the case view) is used only
  // while the tracker follows the deal's evidence; otherwise the open-queue-item display below, unchanged.
  const tracker = cs?.raw.tracker ?? null;
  // The case view (and its tracker) still in flight: owner and stage SLA read as loading, never NOT STATED.
  const trackerLoading = !cs || cs.loading;
  const tracked = trackerLoading ? null : trackedOwner(tracker);
  const notTracked = ownerNotTrackedText(tracker);
  const sla = stageSlaView(tracker);
  const owner = tracked ? null : tasks?.owners[0]?.item ?? null;
  const nba = cs?.steps[0];
  const ownerText = trackerLoading ? "…" : tracked ? tracked.text
    : t.loading ? "…"
    : owner ? `${owner.assignee ?? `Unclaimed · ${owner.queueKey ?? "queue"}`} · ${String(owner.taskType ?? "item").replace(/_/g, " ")} · from an open queue item`
    : nba && !nba.terminal ? `${nba.owner.label} (role, from the next action): no queue item names a person`
    : "Owner not tracked yet";
  const ownerTitle = tracked ? tracked.title : owner ? `Open queue item ${owner.taskRef} on this deal.` : notTracked;
  return (
    <details className="case-cards" open={open}
      onToggle={(e) => { const o = (e.currentTarget as HTMLDetailsElement).open; setOpen(o); lsSet(CARDS_KEY, o ? "open" : "closed"); }}>
      <summary>
        {summaryLine}
        <span className="case-facts-toggle">Case facts</span>
        {/* The read path, said on the head when the case state could not use its ONE case-view read (the stage summary
            strip's "Derived from" line, expanded, names the path either way; the one-read path adds nothing here).
            It rides on the cards' summary line, which has the room, so the frame grows no line (C6). */}
        {cs && cs.source.via === "FAN_OUT" && (
          <span className="case-source muted" data-case-source="FAN_OUT" title={cs.source.reason}>{" · read per endpoint (fallback)"}</span>
        )}
      </summary>
      {line2}
      <div className="case-facts" data-case-facts={reference}>
        <div className="case-card">
          <div className="case-card-k">Existing → proposed</div>
          <div className="case-card-v">
            <CaseFact fact="existing" k="Existing" title={existing ? figureTitle(existing) : "Loading"} figure={existing}>
              {existing ? figureNode(existing) : <span className="case-fact-v not-stated">…</span>}
            </CaseFact>
            <span aria-hidden="true" className={dirGlyph("muted")}>→</span>
            <CaseFact fact="proposed" k="Proposed" title={proposed ? figureTitle(proposed) : "Loading"} figure={proposed}>
              {proposed ? figureNode(proposed) : <span className="case-fact-v not-stated">…</span>}
            </CaseFact>
            <InfoDot title="Existing and proposed exposure" align="right" text={
              <div className="stack">
                <div><b>Proposed.</b> {proposed ? figureTitle(proposed) : "Loading…"}</div>
                <div><b>Existing.</b> {existing ? figureTitle(existing) : "Loading…"}</div>
                <div><b>Incremental.</b> {INCREMENTAL_NOT_STATED}</div>
              </div>} />
          </div>
        </div>
        <div className="case-card">
          <div className="case-card-k">Current owner · task</div>
          <div className="case-card-v">
            <CaseFact fact="owner" k="Owner" title={ownerTitle}
              value={trackerLoading ? null : tracked ? tracked.value : t.loading ? null : owner ? (owner.assignee ?? "UNCLAIMED") : nba && !nba.terminal ? "ROLE" : "NOT_TRACKED"}>
              <span className={`case-fact-v${tracked || owner ? "" : " not-stated"}`} data-owner-basis={trackerLoading ? undefined : tracked ? tracked.basis : owner ? "QUEUE_ITEM" : "NOT_TRACKED"}>{ownerText}</span>
            </CaseFact>
            <CaseFact fact="stage-sla" k="Stage SLA" title={trackerLoading ? "Loading" : sla.title} tone={trackerLoading ? undefined : sla.tone ?? undefined} value={trackerLoading ? null : sla.value}>
              <span className={`case-fact-v${!trackerLoading && sla.tone ? "" : " not-stated"}`}>{trackerLoading ? "…" : sla.dueAt ? `${sla.label} ${fmt.dateTime(sla.dueAt)}` : sla.label}</span>
            </CaseFact>
            <InfoDot title="Who holds this deal" align="right" text={<div className="stack">
              {tracked
                ? <div>The workflow tracker follows this deal's evidence and states the owner: {tracked.text}.</div>
                : <>
                  <div>{owner ? `An open queue item on this deal names ${owner.assignee ?? "no assignee (unclaimed)"}.` : "No open queue item on this deal names a person."}</div>
                  <div>{notTracked}</div>
                  {tasks && tasks.engineStageItems > 0 && <div>{tasks.engineStageItems} workflow-engine stage item(s) are not used: the tracker does not follow this deal's evidence.</div>}
                </>}
              <div>{sla.title}</div>
            </div>} />
          </div>
        </div>
        <div className="case-card">
          <div className="case-card-k">Rating · validity</div>
          <div className="case-card-v">
            <CaseFact fact="grade" k="Grade" title={rating.grade ? `Grade ${rating.grade} — ${rating.confirmed ? "confirmed (of record)" : "Proposed (pending approval)"}` : "Not rated yet"}
              value={h.summary.loading ? null : rating.grade ?? "NONE"}>
              {h.summary.loading ? <span className="case-fact-v not-stated">…</span>
                : rating.grade ? <><GradeBadge grade={rating.grade} /><span className="case-fact-alt">{rating.confirmed ? "of record" : "proposed (pending approval)"}</span></>
                : <span className="case-fact-v not-stated">Not rated</span>}
            </CaseFact>
            {rating.sanctionDiffers && (
              <CaseFact fact="sanction-grade" k="At sanction" title="The grade the sanction was decided on (the decision's own grade, pinned when it was routed)." value={rating.sanctionGrade ?? "NOT_STATED"}>
                {rating.sanctionGrade ? <GradeBadge grade={rating.sanctionGrade} /> : <span className="case-fact-v not-stated">NOT STATED</span>}
              </CaseFact>
            )}
            <CaseFact fact="validity" k="Validity" title={validity?.title ?? "Loading"} tone={validity?.tone === "neutral" ? undefined : validity?.tone}
              value={h.validity.loading ? null : h.validity.data?.dueDate ?? "NONE"}>
              <span className={`case-fact-v${validity && validity.tone === "neutral" ? " not-stated" : ""}`}>{validity?.label ?? "…"}</span>
            </CaseFact>
            <InfoDot title="Rating and validity" align="right" text={<div className="stack">
              <div>The grade of record is shown only once confirmed; otherwise it is the proposed grade, pending approval.{rating.sanctioned ? ` The sanction was decided on ${rating.sanctionGrade ?? "a grade the decision does not state"}.` : ""}</div>
              <div>{validity ? validity.title || validity.label : "Loading…"}</div>
              {rating.pd != null && <div>PD {fmt.pct(rating.pd, 2)}</div>}
            </div>} />
          </div>
        </div>
      </div>
    </details>
  );
}

/* ------------------------------------------------------------------ stage bar */

/** A status word in sentence case for the stepper ("DONE · LOCKED" → "Done · locked"); the record's word is unchanged. */
function sentence(w: string): string {
  const t = w.toLowerCase();
  return t.charAt(0).toUpperCase() + t.slice(1);
}

function CheckMark() {
  return (
    <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round"
      strokeLinejoin="round" aria-hidden="true" focusable="false"><path d="m5 12.5 4.5 4.5L19 7.5" /></svg>
  );
}

function StageBar({ frame }: { frame: CaseFrameValue }) {
  const ctx = useApp();
  const viewer = useMemo(() => buildViewer(ctx), [ctx]);
  const cs = frame.state;
  const inScope = useStageScope();
  const flags = stageTabFlags(cs);
  const by = (k: StageKey) => cs?.state.stages.find((s) => s.key === k);
  return (
    <ol className="stage-bar" aria-label="Case stages">
      {STAGES.map((st) => {
        const s = by(st.key);
        const scoped = inScope(st.key);
        const status = s?.status ?? "LOADING";
        const word = !s ? "READING" : scoped ? s.label : s.label.split(" · ")[0];
        const waiting = !scoped && cs && s && !["DONE", "CLOSED", "NOT_APPLICABLE"].includes(status) ? ` · Waiting on ${waitingOnFor(st.key, cs.state, cs.steps)}` : "";
        const title = scoped ? `${st.label} — ${s?.detail ?? "Reading the case"}` : `${st.label} — ${word}${waiting}. ${withheldLine(st.key)}`;
        // A segment opens its stage's landing (else the stage's first tab the reader can open). A stage whose screens
        // are all outside the reader's scope opens nowhere: its segment is status only, never a link the shell bounces.
        const to = stageEntry(st.key, viewer.canOpen, flags);
        const entry = st.tabs.find((t) => t.key === to);
        const attrs = { "data-stage": st.key, "data-status": status, "data-withheld": scoped ? undefined : "true", "data-to": to };
        const body = (
          <>
            <span className="stage-seg-n" aria-hidden="true">{STAGE_TONE[status] === "ok" ? <CheckMark /> : st.n}</span>
            <span className="stage-seg-text">
              <span className="stage-seg-label">{st.label}</span>
              <span className="stage-seg-status">{sentence(word)}</span>
            </span>
          </>
        );
        return (
          <li key={st.key} className={st.key === frame.stage ? "current" : undefined}>
            {to ? (
              <CaseLink to={to} opts={entry ? tabOpts(entry, cs?.deal) : undefined} className={`stage-seg tone-${STAGE_TONE[status]}`}
                current={st.key === frame.stage ? "step" : undefined} title={title} attrs={attrs}>{body}</CaseLink>
            ) : (
              <span className={`stage-seg stage-seg-static tone-${STAGE_TONE[status]}`} aria-current={st.key === frame.stage ? "step" : undefined}
                title={title} {...attrs}>{body}</span>
            )}
          </li>
        );
      })}
    </ol>
  );
}

/* ------------------------------------------------------------------ next-action strip (§7.3) */

function NextActionStrip({ frame }: { frame: CaseFrameValue }) {
  const ctx = useApp();
  const cs = frame.state;
  const viewer = useMemo(() => buildViewer(ctx), [ctx]);
  const inScope = useStageScope();
  if (!cs) return null;
  const step = cs.steps[0];
  if (!step) return null;
  const scoped = inScope(step.stage);
  const t = describeStep(step, cs, viewer);
  const here = !!step.screen && step.screen === frame.view;
  const headline = scoped ? (t.stance.stance === "YOU" ? t.stance.text : step.headline) : `${STAGE_LABELS[step.stage]}: waiting on ${step.owner.label}`;
  const stanceText = t.stance.stance === "YOU" ? null : t.stance.text;
  // Where the next act happens, when the step names no screen the viewer can open: its stage's landing (or the stage's
  // first tab the viewer can open), offered only from another stage.
  const stageTo = stageEntry(step.stage, viewer.canOpen, stageTabFlags(cs));
  const stageToTab = stageDef(step.stage).tabs.find((x) => x.key === stageTo);
  const also = cs.steps.slice(1);
  return (
    <div className="nba-strip" data-nba-step={step.key} data-nba-stance={t.stance.stance} data-nba-owner={step.owner.label}
      data-withheld={scoped ? undefined : "true"} role="note" aria-label="Next action">
      <span className="nba-ic" aria-hidden="true">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M5 21V4M5 4h11l-2 4 2 4H5" /></svg>
      </span>
      <span className="nba-body">
        <span className="nba-k">{step.terminal ? "This case" : "Next on this case"}</span>
        <span className="nba-text">
          <b>{headline}</b>
          {scoped && stanceText && <span className="nba-stance"> · {stanceText}</span>}
          {scoped && t.blockedBy && <span className="nba-blocked"> · BLOCKED {t.blockedBy.code}</span>}
          {!scoped && <span className="muted"> · {withheldLine(step.stage)}</span>}
        </span>
      </span>
      {scoped && !step.terminal && (
        <InfoDot title="Next action" align="right" text={<div className="stack">
          <div><b>This records</b> {t.consequence.consequence}</div>
          {t.consequence.nextOwner && <div><b>Then:</b> {t.consequence.nextOwner}</div>}
          {t.blockedBy && <div><b>Blocked:</b> {t.blockedBy.code} — {t.blockedBy.text}</div>}
          <div><b>Owner rule:</b> {step.owner.basis}</div>
          <div><Badge kind="info" chip="rule-derived">{RULE_DERIVED_LABEL}</Badge> The next action is the rules' reading of the records; the server stays the gate.</div>
        </div>} />
      )}
      <span className="nba-control">
        {also.length > 0 && (
          <details className="nba-more" data-nba-more={also.length}>
            <summary>{also.length} more open</summary>
            <ul className="nba-more-list">
              {also.map((a) => {
                const ok = inScope(a.stage);
                const at = describeStep(a, cs, viewer);
                return (
                  <li key={`${a.key}-${a.focus ?? ""}`} data-nba-also={a.key}>
                    {ok ? <>{a.headline} · <span className="muted">{at.stance.text}</span>{at.link && <> · <NavLink to={at.link.to} opts={{ focus: at.link.focus, cp: at.link.cp }}>{at.link.label}</NavLink></>}</>
                      : <>{STAGE_LABELS[a.stage]}: waiting on {a.owner.label}</>}
                  </li>
                );
              })}
            </ul>
          </details>
        )}
        {here && scoped && !step.terminal ? <span className="muted small">You are on the screen for this action</span>
          : scoped && t.link && t.stance.control === "action"
            ? <NavLink to={t.link.to} kind="action" opts={{ focus: t.link.focus, cp: t.link.cp }}>Open {t.link.label} <Fwd /></NavLink>
            : scoped && t.link && t.stance.control === "view"
              ? <NavLink to={t.link.to} kind="button" opts={{ focus: t.link.focus, cp: t.link.cp }}>View on {t.link.label}</NavLink>
              : !step.terminal && stageTo && frame.stage !== step.stage
                ? <NavLink to={stageTo} kind="button" opts={stageToTab ? tabOpts(stageToTab, cs.deal) : undefined}>Go to {STAGE_LABELS[step.stage]} <Fwd /></NavLink>
                : null}
      </span>
    </div>
  );
}

/* ------------------------------------------------------------------ stage tabs */

/**
 * The stage's screens, grouped by workbench (case-stages.ts): with two workbenches in the stage each group opens with
 * its workbench's name, then its tabs; the stage's embeds close their group. In a group the primary tabs are inline
 * and the rest under that group's "More (n)". Only the tabs the reader can open appear (a group with none is absent),
 * each conditional tab only while it applies; every label goes through the bank's nomenclature.
 */
function StageTabs({ frame }: { frame: CaseFrameValue }) {
  const ctx = useApp();
  useNomenclature();
  const viewer = useMemo(() => buildViewer(ctx), [ctx]);
  const cs = frame.state;
  const def = stageDef(frame.stage);
  const groups = stageGroups(frame.stage, stageTabFlags(cs), viewer.canOpen);
  const grouped = groups.length > 1;
  const tab = (t: StageTab, cls = "stage-tab") => (
    <CaseLink key={t.key} to={t.key} opts={tabOpts(t, cs?.deal)} className={`${cls}${t.key === frame.view ? " current" : ""}`}
      current={t.key === frame.view ? "page" : undefined} attrs={{ "data-tab": t.key, "data-embed": t.embed ? "true" : undefined }}>
      {term(stageTabLabel(t))}
    </CaseLink>
  );
  return (
    <nav className={`stage-tabs${grouped ? " stage-tabs-grouped" : ""}`} data-case-nav="" data-stage={frame.stage} aria-label={`${term(def.label)} screens`}>
      {groups.map((g) => {
        const name = term(workbenchMeta(g.workbench)?.label ?? g.workbench);
        const prim = g.tabs.filter((t) => t.primary);
        const more = g.tabs.filter((t) => !t.primary);
        const moreCurrent = more.some((t) => t.key === frame.view);
        return (
          <div key={g.workbench} className="stage-tab-group" data-workbench={g.workbench} role="group" aria-label={name}>
            {grouped && <span className="stage-tab-group-label" aria-hidden="true">{name}</span>}
            {prim.map((t) => tab(t))}
            {more.length > 0 && (
              <details className={`stage-more${moreCurrent ? " current" : ""}`}>
                <summary>More ({more.length})</summary>
                <div className="stage-more-menu">{more.map((t) => tab(t, "stage-tab stage-more-item"))}</div>
              </details>
            )}
          </div>
        );
      })}
    </nav>
  );
}

/* ------------------------------------------------------------------ the sidebar's Case section (§2.2) */

/**
 * The case-mode sidebar block (docs/NAV-REDESIGN.md §2.1).
 *  - A case is open: the case's name (the counterparty, then the reference), a control that closes it, and the five
 *    stage items with their status dots.
 *  - No case is open: the last cases this person opened (at most three, each opening at its ACTIVE stage through
 *    ctx.openCase) and a link to the Deal Pipeline — never five stage links that lead to a "pick a deal" screen.
 */
export function CaseNavSection({ state, activeStage }: { state: CaseStateResult | null; activeStage: StageKey | null }) {
  const ctx = useApp();
  const inScope = useStageScope();
  const { deal } = useDeal();
  // passive: names for the recent cases when the deal list is already cached; the reference stands in otherwise.
  const { deals } = useDeals({ passive: true });
  const viewer = useMemo(() => buildViewer(ctx), [ctx]);
  // The way to a case: the pipeline when the viewer's scope holds it, else the Deal file (case-wide, in every
  // reader's scope), whose header carries the deal picker — never a link the shell would bounce.
  const pipeline = useCanOpen("deals");
  const nameOf = (r: string) => deals.find((d) => d?.reference === r)?.counterpartyName as string | undefined;
  const open = (r: string) => (ctx.openCase ? ctx.openCase(r) : ctx.nav("workspace", r));
  const close = () => {
    // On a screen that needs the deal, closing the case returns to My Workspace; elsewhere the screen stays.
    const c = screenMeta(ctx.view)?.context;
    if (c === "deal" || c === "record-deal") ctx.nav("home", "");
    else ctx.setDeal(undefined);
  };
  if (!ctx.ref) {
    const recent = (ctx.recentDeals ?? []).slice(0, 3);
    return (
      <div className="nav-case nav-case-none" role="group" aria-label="Case">
        <div className="nav-case-title">Case</div>
        <div className="nav-case-head" title="No case is open">No case open</div>
        {recent.length > 0 && <div className="nav-case-sub">Recent</div>}
        {recent.map((r) => (
          <a key={r} className="nav-item nav-recent" href={buildHash("workspace", r)} data-recent={r} title={`Open ${nameOf(r) ?? r} at its current stage`}
            onClick={(e) => { if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return; e.preventDefault(); open(r); }}>
            <span className="dot" aria-hidden="true" />{" "}
            <span className="nav-label">{nameOf(r) ?? <span className="mono">{r}</span>}</span>
          </a>
        ))}
        {pipeline ? (
          <a className="nav-case-find" href={buildHash("deals")} data-view-link="deals"
            onClick={(e) => { if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return; e.preventDefault(); ctx.nav("deals"); }}>
            Find a deal in the pipeline <Fwd />
          </a>
        ) : (
          <a className="nav-case-find" href={buildHash("workspace")} data-view-link="workspace"
            onClick={(e) => { if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return; e.preventDefault(); ctx.nav("workspace"); }}>
            Pick a deal <Fwd />
          </a>
        )}
      </div>
    );
  }
  const name = deal?.counterpartyName as string | undefined;
  return (
    <div className="nav-case" role="group" aria-label="Case">
      <div className="nav-case-title">Case</div>
      <div className="nav-case-head" title={`${name ? `${name} · ` : ""}${ctx.ref}`}>
        <span className="nav-case-name">{name ?? <span className="mono">{ctx.ref}</span>}</span>
        {name && <span className="nav-case-ref mono">{ctx.ref}</span>}
        <button type="button" className="nav-case-close" aria-label={`Close the case ${ctx.ref}`} title="Close this case" onClick={close}>×</button>
      </div>
      {STAGES.map((st) => {
        const s = state?.state.stages.find((x) => x.key === st.key);
        const scoped = inScope(st.key);
        const current = activeStage === st.key && ctx.view !== "home";
        // Each stage opens its landing for this reader (stageEntry); a stage with no screen in their scope is listed
        // with its status only, never as a link the shell would bounce.
        const to = stageEntry(st.key, viewer.canOpen, stageTabFlags(state));
        const entry = st.tabs.find((t) => t.key === to);
        const attrs = { "data-view": to, "data-stage": st.key, "data-glyph": String(st.n), "data-stage-status": s?.status ?? "LOADING" };
        const body = (
          <>
            <span className="nav-stage-n" aria-hidden="true">{st.n}</span>
            <span className="nav-label">{st.label}</span>
            <StageDot s={s} withheld={!scoped} />
          </>
        );
        return to ? (
          <CaseLink key={st.key} to={to} opts={entry ? tabOpts(entry, state?.deal) : undefined} className={`nav-item nav-stage${current ? " active" : ""}`}
            current={current ? "page" : undefined} title={`${st.n} ${st.label}`} attrs={attrs}>{body}</CaseLink>
        ) : (
          <span key={st.key} className={`nav-item nav-stage nav-stage-static${current ? " active" : ""}`} aria-current={current ? "page" : undefined}
            title={`${st.n} ${st.label} — ${withheldLine(st.key)}`} {...attrs}>{body}</span>
        );
      })}
    </div>
  );
}

/* ------------------------------------------------------------------ the minimal stage summary */

/**
 * The minimal, honest stage summary: the stage's status and its one-sentence detail, quoted from the case rules,
 * and nothing else. Out of scope it is ONE Notice (status word, who it waits on, where the details are) and nothing
 * else (§4). The stage summaries (pages/hub-<stage>.tsx) render it for an out-of-scope stage, which the stage
 * summary strip (pages/hub-strip.tsx) then shows; it began as the foundation's stub for those summaries.
 */
export function StageSummaryPlaceholder({ stage, cs, inScope }: { stage: StageKey; cs: CaseStateResult; inScope: boolean }) {
  const s = cs.state.stages.find((x) => x.key === stage);
  if (!s) return null;
  if (!inScope) {
    const waiting = ["DONE", "CLOSED", "NOT_APPLICABLE"].includes(s.status) ? "" : ` Waiting on ${waitingOnFor(stage, cs.state, cs.steps)}.`;
    return (
      <div data-stage-summary={stage} data-withheld="true">
        <Notice kind="info">{STAGE_LABELS[stage]}: {s.label.split(" · ")[0]}.{waiting} {withheldLine(stage)}.</Notice>
      </div>
    );
  }
  return (
    <Card title={`${STAGE_LABELS[stage]} — where it stands`}>
      <div className="stack" data-stage-summary={stage}>
        <div>
          {/* tone override: the stage status tone is the case rules' (STAGE_TONE) */}
          <StatusChip status={s.status} tone={STAGE_TONE[s.status]} label={s.label} />
        </div>
        {/* codeLead: the code leads the detail only when the detail does not already quote it (never "X: … — X: …") */}
        <div className="small">{codeLead(s.code, s.detail) ? <b>{codeLead(s.code, s.detail)}: </b> : null}{s.detail}</div>
        <div className="small muted">Derived from: {cs.state.derivedFrom.filter((x) => x.stage === stage).map((x) => x.text).join(" · ") || "the records named above"}</div>
      </div>
    </Card>
  );
}
