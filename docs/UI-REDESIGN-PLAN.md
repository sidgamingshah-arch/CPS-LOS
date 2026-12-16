# UI redesign — implementation plan

Produced by a read-only audit of every screen (5 page-group audits, a backend-surface coverage map, a live browser sweep of 75 routes at desktop and phone width), then a design pass and an adversarial completeness critic. The contract every screen must meet is `docs/UI-CONTRACT.md`. **The critic's corrections at the end of this file override the plan above them where they conflict.**

## Navigation / information architecture

The nav is built from one screen registry (frontend/src/screens.ts, foundation-owned). It replaces the NAV_GROUPS literal, the five appended push-blocks (App.tsx:226-363) and the CRUMB map.

Display groups, in lifecycle order:
1. Overview: My Workspace, Portfolio Dashboard, Credit Intel.
2. Counterparties (new, split from Originate): Counterparties, Borrower Groups, Client Planning, Source Feeds, IP Notes.
3. Originate: Deal Workspace (newly a nav item; opens the active deal or a deal picker), Deals, Deal Structuring, Financial Spreading, Document Intelligence (renamed from 'Doc Intelligence'), Banking ASR, Collateral Journey, Supply-Chain Finance, Syndication, Syndication IM.
4. Assess (split from 'Assess & Decide'): Risk Lab, Rating Questionnaire, Rating Modifiers, Projections, Risk Notes, Pricing Lab, RAROC Cases. The three appended entries are now placed in lifecycle order.
5. Decide: Credit Proposal, Proposal Commentary (NEW nav entry; fixes the off-nav 'commentary' route whose topbar read 'Deal Workspace' and which ⌘K could not find), CAM Annexures, Document Compare, Decision Cockpit, Committee Room, Conflict of Interest, Notings.
6. Document & Disburse (new): CAD · Documentation, Doc Generation, Doc Versions (renamed from 'Doc Versions · Stages'; was appended), Document Execution, MOE Perfection, Disbursement · CPs, Drawing Power.
7. Limits: Limits, Country ICR Review.
8. Monitor (split from 'Portfolio & Monitoring'): Monitoring · MER, Covenants (moved from Assess & Decide; its work is testing and tracking), SRM · Renewals, Monitoring Artifacts, Escrow Monitoring, Exceptions · Ticklers, Customer-360, Exposures, Global Cash-flow.
9. Report: Book MIS (renamed from 'MIS · Reports'), Ad-hoc Reports, Rating Transitions, Company Rating, RAROC Roll-ups (was appended), Downstream Exports.
10. Workflow: Delegation · Casework, Workflow Tracker, TAT · Operations Reports (renamed from 'TAT · MIS Reports', so two 'MIS' entries no longer sit side by side).
11. Configure & Govern: unchanged membership.

Removed from the nav: 'Customer Portal'. It becomes the shell-free external route #/portal?token= and bypasses Login. There is also a NotFound route; unknown views no longer fall back to the 'Deal Workspace' title.

RBAC-shaped nav is preserved exactly. Each item carries scopeGroup, its legacy group title (Overview / Originate / Assess & Decide / Limits / Portfolio & Monitoring / Configure & Govern). isNavItemInScope is evaluated against scopeGroup, so role-scope.ts FALLBACK and the seeded ROLE_WORKSPACE master records keep working. New entries get scopeGroups too: workspace → Overview (always allowed, as today), commentary → Assess & Decide.

AI_BY_NAV gains 'commentary' (unchanged otherwise). Overview and the group containing the current view are expanded by default; all other groups start collapsed. The command palette's SCREENS list is derived from the same registry, and its counterparty/group/country/exposure results route with cp/focus/filter instead of dropping the target.

URL hash deep links (#/<view>/<dealRef>?filter=&focus=&cp=) are added. The topbar shows a single-line breadcrumb 'Group › Screen' instead of a wrapping h2 title and its InfoDot.

## Foundation unit (lands first)

**Owns:** `frontend/src/ui.tsx`, `frontend/src/styles.css`, `frontend/src/App.tsx`, `frontend/src/app-context.tsx`, `frontend/src/api.ts`, `frontend/src/screens.ts`, `frontend/src/governed.tsx`, `frontend/src/role-scope.ts`, `frontend/src/authz.ts`, `frontend/src/xai.tsx`, `frontend/src/PeerBenchmark.tsx`, `frontend/src/CommandPalette.tsx`, `frontend/src/CopilotDock.tsx`, `frontend/src/CopilotPanel.tsx`, `frontend/src/notification-center.tsx`, `frontend/src/pages/PostureChip.tsx`, `frontend/scripts/ui-contract-lint.mjs`, `frontend/e2e/ui_contract_sweep.mjs`, `frontend/e2e/browser_smoke.mjs`, `frontend/package.json`, `docs/UI-CONTRACT.md`

**Scope:**

Lands FIRST and keeps the build green. Every change is additive or backward compatible for existing callers. The only deliberate behaviour changes are the three provenance defaults: GovFlow, GovSplit and ExplainCard now default to the honest NOT STATED state instead of AI. Foundation edits no page file except PostureChip.tsx.

(1) screens.ts (new) — the single screen registry. For every route: {key, label, group (display), scopeGroup (the legacy role-scope title the item had before: Overview / Originate / Assess & Decide / Limits / Portfolio & Monitoring / Configure & Govern), context: 'deal'|'counterparty'|'record'|'book'|'config'|'none', purpose (one line), info (the old CRUMB text, corrected: e.g. Master Data no longer says '22 master types'), aiCapability?, nav:boolean}.
- Include: workspace (nav, Originate, scopeGroup Overview); commentary (nav, label 'Proposal Commentary', Decide, aiCapability 'commentary'); portal and notfound (non-nav).
- Export: SCREENS, screenMeta(key), dealScreens() (deal-context screens grouped by display group, for the Deal Workspace module row), subjectTypeLabel(code).
- Labels per contract §12. Renames: Doc Intelligence → Document Intelligence, MIS · Reports → Book MIS, TAT · MIS Reports → TAT · Operations Reports, Doc Versions · Stages → Doc Versions. Customer Portal leaves the nav.

(2) App.tsx — build NAV_GROUPS from the registry; delete the appended push-blocks and the CRUMB map.
- Role scope: isNavItemInScope(workspace, item.scopeGroup, key), so ROLE_WORKSPACE masters keyed by legacy titles keep working.
- URL hash routing per contract §2.7: parse on boot (overrides localStorage); push on view change; replace on deal change within a view; listen to popstate/hashchange.
- nav(view, ref?, opts?) with opts {filter, focus, cp}. Permanent guard: a ref equal to 'all' or matching /^[a-z_]+:/i is rerouted to opts.filter with console.warn. A stored helix.ref of that shape is dropped on boot.
- ctx gains: view, filter, focus, cp, setDeal, setCounterparty, refreshAi, confirm host.
- Portal external shell: #/portal?token= or ?token= renders <Portal external/> with no Login, sidebar, topbar, dock or toast identity.
- Unknown views render NotFound.
- workspace without a ref renders <RequireDeal> with a PageHeader.
- Topbar redesign per §1.8: breadcrumb (no h2 title, no InfoDot); compact one-line deal chip, hidden when screenMeta(view).context==='deal' or 'record'; search launcher (icon-only ≤980px); compact triad (hidden ≤640px); bell; identity cluster with 'Signed in as', roles, posture chip and Logout.
- Hide CopilotDock on the copilot view.
- Mount <ConfirmHost/>.
- notify(text, kind?: boolean|'err'|'sod'|'ok'), backward compatible (true = err); 'sod' toasts render a HumanBadge 'SEGREGATION OF DUTIES' prefix and stay 7s.
- refreshAi() re-fetches governance.resolved().
- Record recent deals in localStorage helix.recentDeals (max 8).

(3) app-context.tsx — extended AppCtx (view, filter, focus, cp, setDeal, setCounterparty, refreshAi, notify kinds).
- Nav type (view, ref?, opts?: NavOpts).
- routeFor(type, id, extra?) and routeForMaster(type, id) per contract §13 (full subject-type table: APPLICATION/DEAL, COUNTERPARTY, GROUP, NOTING, CAD_CASE, PERFECTION_CASE, MER_ITEM, COVENANT, COVENANT_SCHEDULE, CERT_ASSESSMENT, LIMIT, LIMIT_NODE, COUNTRY_LIMIT, FI_TRANSACTION, EWS_SIGNAL, COLLECTIONS_CASE, WRITE_OFF, RATING, RATING_REVIEW, RERATE_FLAG, EXTERNAL_RATING, OWNERSHIP, MASTER_RECORD, RULE_PACK, PRICING_EXCEPTION, AMENDMENT, TASK, QUERY, DOCUMENT, GENERATED_DOC, DOC_CHAIN, EXECUTION_PACKAGE, COLLATERAL, CHARGE_FINDING, REVALUATION, INBOUND_MAIL, WORKFLOW_STAGE, EXPORT_BATCH, NOTIFICATION, RISK_NOTE, RAROC_CASE, IP_NOTE, SCF_PROGRAMME, ASR, ICR_REVIEW, ESCROW, ARTIFACT, SRM_REVIEW, COI, ANNEXURE, PROJECTION, SPREAD, LLM_CAPABILITY).
- canOpen(view, ctx), combining isNavEnabled with role scope.
- isNavEnabled/AI_BY_NAV kept; add commentary.

(4) ui.tsx — all primitives listed in newPrimitives. Extended statusTone vocabulary exactly per contract §5. GovFlow lanes human and source, default NOT STATED. GovSplit advisoryLane, authBadgeLabel and unchangedLabel, default NOT STATED; the left pane tint follows the lane. ProvenanceBadge unchanged. AiBadge/HumanBadge/DeterministicBadge accept data-lane attributes. Button gains size='sm' and type (default 'button'). Stat tone tokens. DataTable gains minimal, loading, error and Col.nowrap. InfoDot: closed popover is display:none; when opened it measures and flips/clamps to the viewport. useAsync gains errorStatus. EmptyState action spacing via class.

(5) styles.css:
- Tokens and aliases per §10.1.
- Classes: .page-header/.ph-*, .crumbs, .deal-chip, .deal-bar, .stat-grid (auto-fit minmax(170px,1fr); 2-up ≤640), .statgrid alias, .stack (flex column gap 16), .form-grid (auto-fit minmax(200px,1fr)), .panel, .notice + kinds, .doc-frame, .skeleton, .gate-reason, .navlink, .ref, tr.is-selected, .progress, .mail-body, .bbox-overlay, .table-scroll edge-shadow cue, utility classes (.mt-4/8/12/16 .gap-6 .row .nowrap .small .w-100 .grow), .badge.err alias of .badge.bad (defensive), .btn.sm, .btn.primary alias.
- Fixes: .btn and .badge nowrap; disabled buttons keep their variant shape and dim (no filled light-ocean pill); .kv .v min-width:0 + overflow-wrap:anywhere; topbar single row; ≤640 chrome ≤120px; Credit Intel FAB compact ≤980 with .content bottom padding; .dc-actionbar non-sticky ≤640; .rb-palette/.rb-zones max-width:100% ≤640; .info-dot-pop display:none until open. Keep the existing ≤980 table safety net.
- Leave page-specific legacy classes in place; dead-rule pruning is a later pass.

(6) api.ts additions (verify paths and DTO fields against the controllers named in the backend-surface map):
- inboundMail {mode, list(status?), forDeal(ref), attachments(id), accept(id, body, actor), reject(id, note, actor), poll(ref, actor)}
- collateralRegistry {mode, bindAssetId(collateralId, registryAssetId, actor), search(collateralId, actor), searches(collateralId), review(searchId, {acknowledge, ourRanking, note, supersedesSearchId}, actor), chargePosture(ref)}
- marketData {mode, pull(instrument, actor)}
- origination.colBindInstrument(collateralId, {instrumentRef, quantity}, actor)
- externalRatings {list, live, summary, equivalence, ecra(cpRef, exposureClass), pull(cpRef, agency, actor), accept(id, note, actor), reject(id, note, actor), refreshEquivalence(cpRef, actor)}
- collections {list(ref?), get, open, monitoringOpen, updateDpd, assign, cure, proposeRestructure, restructureApplied, legal, proposeWriteOff, approveWriteOff, rejectWriteOff}
- ratingReview {list({reference?, status?}), get, validity({reference, policyKey?, jurisdiction?, asOf?}), policy, sweep(params, actor), grantException(id, body, actor), complete(id, note, actor)}
- rationale {precedents(ref), candidate(ref, candidateRef), synthesise(ref, hint, actor), syntheses(ref), synthesis(id), review(id, {approve, note}, actor)}
- workflow + {gate(ref, key), gateHistory(ref, key), sendBack(ref, {toStageKey, note}, actor), withdraw(ref, {note}, actor), slaSweep(actor), autoMovementSweep(actor)}
- decision + {history(ref), doaLadder(jurisdiction?)}
- projections + {versions(ref), captureVersion(ref, reason, actor), scenarios(ref), ttm(ref), consolidated(ref), simulate(ref, iterations, actor)}
- cps + {nudge(ref, actor)}
- counterpartyLifecycle {history(id), newBusiness(id), proposeReclassify(id, body, actor), approveReclassify(id, reclassId, note, actor), rejectReclassify(id, reclassId, note, actor), reclassifications(id), relend(id, body, actor), rerateFlags(id), allRerateFlags(), clearRerateFlag(flagId, note, actor)}
- initiation + {requestOwnership(id, body, actor), decideOwnership(assignmentId, accept, note, actor), ownership(id)}
- cad + {verifyDoc(caseId, itemId, body, actor), docVerifications(caseId), docVerification(id), acceptVerification(id, note, actor), rejectVerification(id, note, actor)}
- portfolio.signals(ref) (GET /exposures/{ref}/ews)
- groups.byReference/exposureByReference are already present.
- fmt unchanged except a documented fmt.pct dp parameter use.

(7) governed.tsx (new) — cross-unit read-only governed chips. Each fetches once, renders StatusChip + lane badge + NavLink to the owning screen, and degrades to DegradedNotice: RatingValidityChip, ChargePostureChip, CommitteeGateChip, ReRateBanner (includes a human 'Clear' action via useAction + reason), CollectionsChip.

(8) Shared components, fixed in place:
- xai.tsx: ExplainCard gains modelDrafted, defaulting to ProvenanceBadge (no more hard-coded 'EXPLAINABLE AI' AiBadge, xai.tsx:261-282); factor rows get a DeterministicBadge.
- PeerBenchmark.tsx: one chip, DeterministicBadge 'PEER VIEW · DETERMINISTIC · ADVISORY' (replaces lowercase 'advisory peer view'); pages remove their duplicate.
- CopilotPanel.tsx: answer card carries ProvenanceBadge(undefined) → NOT STATED (CopilotPanel:63-80); persona chip Badge info, not ai (66); suggestedAction and citations become NavLink/SubjectLink via routeFor; reference defaults to ctx.ref with a 'This deal | Whole book' Tabs scope; placeholder HLX-2026-…; colours via tokens; prompt chips as Button subtle sm.
- CopilotDock.tsx: same GovFlow label as the page ('CREDIT INTEL ANSWERS → HUMAN ACTS', lane not stated); hidden on the copilot route.
- CommandPalette.tsx: counterparty → counterparties {cp}; group → groups {focus group:}; country → limits {focus country:}; exposure → exposures {filter name:}; deal → workspace; recents keep opts.
- notification-center.tsx: items route via routeFor(subjectType, subjectRef).
- PostureChip.tsx: neutral Badge 'RBAC · FAIL-CLOSED' (info) / 'RBAC · FAIL-OPEN' (warn) with title, placed in the identity cluster, not the triad (PostureChip:12-15).
- authz.ts: sameActor(a,b) (case-insensitive), sodReason(actor, {maker?, checker?, rule}).
- role-scope.ts: comment and constants stay keyed to the legacy titles; export LEGACY_SCOPE_GROUPS.

(9) Enforcement tooling (contract §15):
- ui-contract-lint.mjs: rules + allow-comment syntax + ROUTED file list derived from the App imports; prints file:line rule message; --strict exits 1.
- ui_contract_sweep.mjs: Playwright; reuses browser_smoke's chromium discovery and login; --routes filter; SAMPLE_REF env, or the first APPROVED deal from the gateway; asserts per §15; writes a JSON report.
- package.json scripts: 'ui:lint' and 'e2e:contract'.
- browser_smoke.mjs: keep all assertions; update VIEWS labels to the new nav labels.

(10) docs/UI-CONTRACT.md: commit the contract text verbatim. Do NOT edit CLAUDE.md (agents may not); the owner will update its 'Frontend: governance design system' section.

Acceptance:
- npm run build passes.
- Existing pages render unchanged apart from the topbar, the new provenance defaults, InfoDot and the CSS fixes.
- npm run e2e:browser passes.
- The lint script runs over all pages and reports, without failing in non-strict mode.
- The sweep runs and reports.
- Hash deep link #/risklab/HLX-… opens Risk Lab with that deal in ctx.
- nav('exposures','stage:STAGE_3') leaves ctx.ref unchanged and sets ctx.filter.
- #/portal?token=X renders without Login.
- The commentary route title reads 'Proposal Commentary'.
- Role-scoped nav for an RM persona shows the same item keys as before.

**New primitives:**

All of the following are exported from ui.tsx unless noted.

SHELL
- type Lane = 'ai'|'human'|'det'|'source'.
- PageHeader({lanes: Lane[]; laneLabels?: Partial<Record<Lane,string>>; aiCapability?: string; title?: string; purpose?: string; info?: ReactNode; context?: 'deal'|'counterparty'|'none'|ReactNode; dealFilter?: (d:any)=>boolean; dealFilterLabel?: string; cpFilter?: (c:any)=>boolean; actions?: ReactNode; status?: ReactNode; variant?: 'standard'|'banner'})
  - Renders <header className='page-header' data-view>.
  - h1.page-title defaults to screenMeta(view).label; purpose defaults to the registry; one InfoDot holds info (default: registry info).
  - Lane chips in canonical order with canonical labels: ai 'AI · ADVISORY' (or 'AI · OFF' when the aiCapability is disabled), human 'HUMAN-GATED', det 'DETERMINISTIC', source 'SOURCE FEEDS'.
  - Context row; actions right; status chips.
  - variant 'banner' is permitted only for risklab, pricinglab and cockpit; it logs a console.error elsewhere.
- DealContextBar({filter?, filterLabel?, label='Deal'}).
  - EntityPicker over useDeals(). Item id=reference; label=reference; sublabel=counterpartyName; meta=status. Recent deals first.
  - onChange → ctx.setDeal.
  - Facts: counterparty, StatusChip(status), fmt.money(amount,currency).
  - Links: NavLink workspace 'Deal Workspace →' (not shown on the workspace itself) and NavLink customer360.
  - Ineligible active deal → Notice; ctx.ref is not changed.
- CounterpartyContextBar({filter?, label='Counterparty'}). EntityPicker over useCounterparties() (label=legalName, sublabel=reference, meta=recordType/status). onChange → ctx.setCounterparty. Links: 'Counterparty profile →', and Customer-360 when a deal is active.
- RequireDeal({children:(ref:string, deal:any)=>ReactNode; title?; sub?; filter?}).
  - No ref → EmptyState 'Pick a deal' + recent-deal chips.
  - Deal 404 → 'Deal <ref> not found'.
  - Filtered out → explanation.
- RequireCounterparty({children:(cpRef, cp)=>ReactNode; title?; sub?}).
- Hooks:
  - useDeal() → {ref?, deal, loading, error, setRef}
  - useDeals() → {deals, loading, error, reload} (session-cached)
  - useCounterparty() → {cpRef?, cp, loading, error, setCp, derivedFromDeal}
  - useCounterparties()
  - useFilter() → [filter?: string, setFilter(f?)]
  - useFocus(kind) → string|undefined (consumed once)
  - useAiCapability(key) → boolean
  - useCanOpen(view) → boolean

LINKS
- NavLink({to, deal?, opts?, kind?: 'link'|'chip'|'button', title?, showDisabled?, children}). Renders <a className='navlink' href={hash}> with onClick → nav. Renders null when !canOpen(to), unless showDisabled, which renders muted text with the reason.
- SubjectLink({type, id, label?, deal?}). Uses routeFor; falls back to <span className='ref'>.
- routeFor, routeForMaster and canOpen are exported from app-context.tsx.

GOVERNANCE
- GovFlow({ai, human, note?, lane?: 'ai'|'deterministic'|'human'|'source', modelDrafted?, aiLabel?, engineLabel?}). With no lane and no modelDrafted, the left half is the NOT STATED chip.
- GovSplit({advisoryLabel, advisory, authLabel, auth, modelDrafted?, advisoryLane?: 'ai'|'deterministic'|'human'|'source', authBadgeLabel='AUTHORITATIVE', unchangedLabel='UNCHANGED'}). Precedence: modelDrafted → ProvenanceBadge; else advisoryLane → that lane's badge; else NOT STATED. The pane tint follows.
- ProvenanceBadge (unchanged API).
- provenanceFromActor(by?: string|null) → boolean|undefined. Parses 'ai:'/'engine:'/'llm'/'model' prefixes.
- SourceBadge({source, simulated?, asOf?}) → neutral '--source' chip 'SOURCE · <X>' + SimChip.
- ActorTypeChip({type:'HUMAN'|'AI'|'SYSTEM'|string}) → human lane / AI lane / neutral 'SYSTEM'.
- ModuleStatus({module:'FinExtract'|'Auto-scoring'|'AI CAM'; status: {available:boolean; message?:string}|null|undefined}). Online / offline-built-in-fallback / unknown chips per contract §4.2; nowrap; title carries the message.
- ModuleFlow({module, verb, modelCalled?: boolean|null, human, note?}) → GovFlow with '<MODULE> <VERB> · MODEL CALLED' / '· NO MODEL CALLED'. Renders only the status line when modelCalled is undefined.
- FallbackBadge() → DeterministicBadge 'BUILT-IN FALLBACK · NO MODEL'.
- AiBadge, HumanBadge, DeterministicBadge, Unchanged and SimChip are unchanged.

STATUS
- statusTone(status) extended to the full contract §5 table.
- StatusChip({status, label?, tone?}) → Badge with tone and the uppercased, space-separated label.
- GradeBadge unchanged.

STATES
- useAsync now returns {data, error, errorStatus, loading, reload}.
- LoadingState({label?, rows=3}): skeleton with aria-busy.
- ErrorState({what, error, status?, onRetry?}): 403 → RefusalNotice; 502 → 'service unreachable' copy.
- RefusalNotice({message, rule?}): HumanBadge 'SEGREGATION OF DUTIES' or 'NOT AUTHORISED' + message.
- DegradedNotice({source, error?, children?}).
- AsyncState<T>({q, what, isEmpty?, empty?: {title, sub?, action?}, notFoundIsEmpty?: boolean, children:(data:T)=>ReactNode}).
- EmptyState (unchanged).

ACTIONS
- useAction() → {run<T>(fn:()=>Promise<T>, opts?: {success?: string|((r:T)=>string); reload?: ()=>void; confirm?: AskSpec; onDone?: (r:T)=>void}) => Promise<T|undefined>; busy: boolean; refusal: string|null}.
  - 403 → notify(msg,'sod') + refusal.
  - 409 → conflict copy.
  - Other errors → notify(msg,'err').
- useConfirm() → (spec: AskSpec) => Promise<Record<string,string>|null>. null means cancelled; the caller must then do nothing.
  - AskSpec = {title; body?: ReactNode; confirmLabel?; tone?: 'primary'|'danger'; fields?: AskField[]}
  - AskField = {name; label; kind?: 'text'|'textarea'|'number'|'date'|'select'|'checkbox'; required?; options?: SelectOption[]; hint?; initial?; min?}
  - ConfirmHost is mounted once by App.
- GateButton({allowed: boolean; reason?: string; ...ButtonProps}). Disabled when !allowed, with a visible .gate-reason line and title.
- Button adds size?: 'sm' and type?: 'button'|'submit' (default 'button').

LAYOUT AND DATA
- StatGrid({children}) → div.stat-grid.
- Stat({label, value, delta?, tone?: 'ok'|'warn'|'bad'|string, onClick?, title?}). A token tone colours the value and the left rule; any other string keeps the legacy delta colour.
- KeyValue({items: Array<[ReactNode, ReactNode]>, keyPrefix?}) → keyed div.kv.
- Notice({kind?: 'gate'|'info'|'warn'|'err'|'ok'; lane?: Lane; title?; children}).
- Panel({title?, right?, children}): inset grouping inside a Card (no border shadow).
- Progress({value, max?, tone?, label?}).
- DocumentFrame({html, title, maxHeight=560}): <iframe sandbox='' srcDoc> with paper token; auto-height up to maxHeight.
- TableScroll({children}) → div.table-scroll with a scroll cue.
- DataTable adds props minimal?: boolean (no toolbar or pager), loading?: boolean, error?: string|null, and Col.nowrap?: boolean.
- PendingApprovals<T>({items: T[]; rowKey; title?: string; rule?: string; maker:(t)=>string; describe:(t)=>{title: ReactNode; subtitle?: ReactNode; submittedAt?: string; rationale?: string}; renderDiff:(t)=>ReactNode; onApprove:(t, note?: string)=>Promise<unknown>; onReject:(t, reason: string)=>Promise<unknown>; loading?; error?; empty?: string}).
  - HumanBadge 'MAKER-CHECKER' + StatusChip 'N PENDING'.
  - Each row expands to renderDiff; Approve stays disabled until the diff has been opened once.
  - Approve and Reject are GateButtons disabled for the maker, showing the SoD reason.
  - Approve takes an optional note via useConfirm; Reject requires a reason.
  - Busy states; 403 → refusal.
- Tabs, Modal, QuickCreate, Field, Select, CodeSelect, DatePicker, EntityPicker, Workspace, MultiFileInput, RichText, MarkdownView and InfoDot keep their APIs. InfoDot clamps to the viewport.

OTHER EXPORTS
- governed.tsx:
  - RatingValidityChip({reference})
  - ChargePostureChip({reference})
  - CommitteeGateChip({reference, stageKey?})
  - ReRateBanner({reference?, counterpartyId?})
  - CollectionsChip({reference})
- screens.ts: SCREENS, screenMeta, dealScreens, subjectTypeLabel.
- authz.ts: sameActor, sodReason (plus the existing differsFromCreator, authorityLabel, canRole).
- api.ts: the namespaces listed in the foundation scope.
- App: ctx.setDeal, ctx.setCounterparty, ctx.refreshAi; notify kinds; nav(view, ref?, {filter, focus, cp}).

## Page-group units (disjoint file ownership; each depends on the foundation)

### overview-book

**Owns:** `frontend/src/pages/RoleDashboard.tsx`, `frontend/src/pages/Dashboard.tsx`, `frontend/src/pages/Copilot.tsx`, `frontend/src/pages/Portal.tsx`, `frontend/src/pages/Login.tsx`, `frontend/src/pages/Exposures.tsx`, `frontend/src/pages/Customer360.tsx`, `frontend/src/pages/Mis.tsx`

**Backend surfaces given a screen:** Collections / NPA book (GET /decision/api/collections) on Portfolio Dashboard + monitoring-sweep escalation results; Collections assignee + write-off approver queues on My Workspace; Inbound e-mail RECEIVED queue (GET /origination/api/inbound-mail?status=RECEIVED) on My Workspace; Rating validity review queue (GET /risk/api/rating-review?status=) on My Workspace; Re-rate flags (GET /counterparty/api/rerate-flags) on My Workspace; Collections + rating-validity chips on Customer-360

**Scope:**

All pages: one PageHeader; AsyncState for every primary read; StatusChip; DataTable or DataTable minimal; fmt.money with the record's or the reporting currency; NavLink/SubjectLink everywhere copy names a screen or record.

DASHBOARD (book). Header: lanes det+human, purpose from the registry (Dashboard.tsx:106 has no header today).
- Drill-downs: nav('exposures', undefined, {filter}) instead of the ref (54, 108-110, 130, 151, 181-187, 201, 234-236, 246, 262).
- DeterministicBadge on every figure card. Today only 3 of 11 carry it (107-135, 145, 162, 183, 186, 192, 213, 253, 312).
- EWS watchlist (300): remove the 'Agentic' claim; severity and score DeterministicBadge; rationale prose ProvenanceBadge(undefined); rows → workspace section:monitor (the disposition), with Customer-360 as a secondary link (307).
- scanAll and monitorSweepAll through useAction with confirm (25-39, 138-139). The sweep result lists escalated deals with CollectionsChip links.
- NEW Collections book card: collections.list() grouped by npaStage, as a DataTable with npaStage StatusChip, DPD, overdue fmt.money, assignee, and a SubjectLink to workspace section:collections.
- Hard-coded IN-RBI and MID_CORPORATE (9, 12, 16) → jurisdiction Select from config.jurisdictions() and CodeSelect SEGMENT with 'All'.
- 'Pipeline ageing' → 'Days on book'. Drop the duplicate 'Exposures on book' (108, 127-129, 192).
- DistTable, CountTable and ConcTable (335-405) → DataTable minimal.
- Local stat div (166) → Stat.
- bandSummary maps warning to warn, not bad (99, 378-383).
- Remove 'Acting as' (141).
- Stress card → NavLink mis. Multi-dim rows pass the dimension as a filter (283).
- Show loading and error for all 9 sources (8-18, 159-327).

ROLE DASHBOARD (My Workspace).
- The .rolehome-hero (80-97) becomes a PageHeader; roles become Badge info in status; actions are NavLinks.
- Split the KPI 'Awaiting my decision' into 'Deals awaiting my decision' and 'Notings & pricing exceptions awaiting me' (105, 398 vs 211-213).
- Task rows route by subjectType via routeFor; no more blind workspace opens (153, 167).
- Query rows open a read-only thread Modal via queries.get with useFocus('query') (169-175).
- Every row deep-links with focus (188, 204, 230, 238, 246, 282, 290, 299, 317). Admin master approvals use routeForMaster(masterType) (328-335).
- QuickLinks and 'Ask Credit Intel' become NavLinks, so they hide with the AI switch and role scope. Point the 'AI Commentary' link at the registered commentary route (95, 249, 381-391).
- ListCard → DataTable minimal with a 'View all' NavLink (348-378). Statuses via StatusChip (143-297).
- HumanBadge on the pricing-exception and noting approval lanes (222, 231). EWS lane carries no 'Agentic' claim (309).
- Team toggle → Tabs (116-117). FIELD_ACCESS developer note → NavLink masters type:FIELD_ACCESS (124-127). Persona KPIs show loading, not 0.
- NEW ListCards (P0/P1): 'Inbound mail to triage' (inboundMail.list('RECEIVED'), rows → workspace section:documents, or 'Unmatched — pick a deal' via workspace when matchedSubjectRef is null); 'My collections cases' (collections.list() filtered to assignedTo == actor); 'Write-offs awaiting my authority' (write-off proposed, requiredAuthority within ctx.roles); 'Rating reviews due' (ratingReview.list({status: DUE|OVERDUE|ESCALATED})); 'Open re-rate flags' (counterpartyLifecycle.allRerateFlags()). Each row is a SubjectLink to its resolver.

COPILOT. PageHeader with lanes ai+human and aiCapability 'copilot'. Remove the three restatements of the governance copy (8-36) and the 'actor selector' copy (31). Render the foundation CopilotPanel with no free-text ref; its scope follows ctx.ref and the Tabs. Use the same GovFlow wording as the dock. The hard-coded '8 roles' chip (16) goes.

PORTAL.
- external prop: when rendered by the external shell, send NO X-Actor (the token is the credential), drop 'This session acts as' (196), and show 'Counterparty portal' branding via PageHeader-like .portal-head classes only.
- Raw file input → MultiFileInput (183). Status → StatusChip.
- Internal route reached without a token → EmptyState explaining RFIs are answered by the counterparty through their link, with a NavLink home focus to queries.
- Naming (2, 98-99).

LOGIN.
- Replace the inline-styled card (77-110) with .auth-card classes and tokens. Brand logo with the accent x. Tagline 'Governed AI for Wholesale Credit'.
- Errors in .alert.err role=alert (89, 103).
- Fluid width with a 16px gutter at 390px (78).
- Button type='submit' and a single submit handler (93, 105).
- GovernanceStrip under the card.

EXPOSURES.
- Read the filter from useFilter(), not ctx.ref (38-40, 69). 'Clear filter' calls setFilter(undefined).
- Show the error state (39, 79). Rows link to Customer-360 and to the deal via SubjectLink (78, 46).
- Stage tone via StatusChip (53). rowKey uses the exposure id (76). Keep the DeterministicBadge.

CUSTOMER-360.
- PageHeader context='deal'.
- DeterministicBadge on rating/EAD/RWA/DPD, RAROC and provisioning (55-61, 90-103, 125-131).
- Error state; a bogus ref no longer gives a blank page (15, 38-39).
- EBITDA_MARGIN and ROE as fmt.pct (121-123). Kvs → KeyValue (fixes the React duplicate-key warning, 143-154). Severity and stage tones via statusTone (70, 81, 128). Triggers table in TableScroll (75).
- Links: Deal Workspace, Limits {cp}, Exposures {filter name:}, Monitoring, Exceptions, Company Rating. Triggers → workspace section:monitor.
- NEW: CollectionsChip and RatingValidityChip in the header status.

BOOK MIS.
- PageHeader (none today, 39). Jurisdiction Select replaces the hard-wired 'IN-RBI' for concentration and stress (25, 251).
- DeterministicBadge on every card. Stress result: DeterministicBadge 'SCENARIO · NOT OF RECORD' (271-311).
- Stat tone tokens (276, 280). Show multi and ECL errors (117-118, 176-177).
- The six DistTable/DistCounts → DataTable minimal (203-233). Raw tables (93, 178) → DataTable minimal or TableScroll.
- EWS → NavLink monitoring/exceptions (47). The 25% material-miss threshold is labelled as a display threshold unless the API returns a policy value (65, 81).
- bandBadge: WARNING → warn (6-19). Inline repeat(4,1fr) grid → StatGrid (273). Row-click idiom → DataTable onRowClick (128). var(--surface-2) removed (140).

**Acceptance:**

1. Build, strict lint on the 8 files, and the sweep for routes home, dashboard, copilot, exposures, customer360, mis (plus portal with a token and login) all pass at 1440 and 390.
2. After any Dashboard or MIS drill, ctx.ref and the topbar deal chip are unchanged; Exposures shows the filter chip; Clear removes it.
3. Dashboard shows a DeterministicBadge on every figure card and has no 'Agentic' text. The book-wide scan and sweep ask for confirmation, and the sweep result links each escalated deal to its collections card.
4. The Collections book lists cases from GET /decision/api/collections grouped by NPA stage.
5. RoleDashboard: a Noting task opens Notings with that noting preselected; a pending AI_GOVERNANCE master opens AI Governance. With the commentary AI capability off, no QuickLink or button leads to Proposal Commentary or Credit Intel.
6. The five new RoleDashboard ListCards render loading, error and empty states.
7. Opening #/portal?token=<valid> without a session shows the portal with no sidebar or login; a reply request carries no X-Actor header.
8. Login submits once per click or Enter and has no horizontal overflow at 390px.
9. Customer-360 with a non-existent ref shows ErrorState, not a blank page, and the React key warning is gone.
10. MIS has a PageHeader and no 'IN-RBI' literal.

### counterparty-onboarding

**Owns:** `frontend/src/pages/Counterparties.tsx`, `frontend/src/pages/Groups.tsx`, `frontend/src/pages/IpNotes.tsx`, `frontend/src/pages/SourceFeeds.tsx`, `frontend/src/pages/CounterpartyExternalRatings.tsx`, `frontend/src/pages/CounterpartyLifecycle.tsx`

**Backend surfaces given a screen:** External ratings register + acceptance gate + equivalence refresh (/counterparty/api/external-ratings/*) — Counterparty 'External ratings' tab; Counterparty lifecycle: segment reclassification maker-checker, relend, re-rate flags (/counterparty/api/counterparties/{id}/lifecycle/*, /rerate-flags) — 'Lifecycle' tab; RM ownership assignment/claim (/counterparty/api/initiation/.../ownership) — counterparty header

**Scope:**

CONSTRAINT: keep the PROFILE_POLICY_FIELDS and PROFILE_TAB_DEFS exports of Counterparties.tsx byte-compatible, because BorrowerProfilePolicy imports them.

COUNTERPARTIES.
- PageHeader context='counterparty'. CounterpartyContextBar replaces the local EntityPicker/selId (1986, 2003-2014) and writes ctx.cp. Keep the numeric-id lookup internally.
- Actions: '+ New counterparty' (the label the smoke test needs, 2048), 'Quick create' (ASCII; was ＋ at 2023), 'Pull from CRM', and 'Run re-KYC sweep' (book-wide → useAction confirm).
- Autofill card: lane colour mismatch (1672-1680 uses --ai-soft with a deterministic GovFlow) → Panel with the det lane, same as the create form (559).
- Raw selects (1606, 1635-1643) → Select. Inline mini buttons → Button size sm (889, 894, 1486-1492). Screening table → DataTable or TableScroll (1474).
- Screening: match score and severity get SourceBadge/SimChip and a DeterministicBadge (1474-1500). Rationale ProvenanceBadge(rationaleSource==='AI').
- CDD tier DeterministicBadge (1424).
- window.prompt/confirm → useConfirm (861, 1450, 1490).
- Tab names: 'Profile & CDD' → 'KYC & CDD' (1407-1411). 'Apply' → 'Accept' (957). 'False+' → 'False positive'. Bureau verb aligned with Source Feeds.
- useAsync errors rendered (1071-1076, 1375). sizeLabel duplicate removed.
- Cross-links: deals for this counterparty (NavLink deals {filter counterparty:<ref>}); '+ New deal for this counterparty' (deals {filter, focus 'create'}); Customer-360 (when a deal exists); CPT {cp}; Borrower Groups {focus group:} (groupTag free text 652 → a group picker plus SubjectLink); IP Notes; Source Feeds {cp}; Limits {cp}; Audit trail {focus subject:COUNTERPARTY:<ref>}.
- Honours useFocus('tab').

NEW P0 tab 'External ratings' (CounterpartyExternalRatings.tsx).
- Summary StatGrid (live/total) and a warn Notice listing unmapped agency values.
- Register DataTable with Tabs Live | History (superseded rows): agency, scale value, ISSUER/ISSUE + identifier, outlook/watch, as-of fmt.date, ratingState StatusChip, internal equivalent GradeBadge + notch + equivalence master version, acceptance StatusChip.
- 'Pull from agency': agency Select from masters.list('EXTERNAL_RATING_AGENCY'); SourceBadge; SimChip when simulated.
- Accept and Reject: Reject needs a reason; GateButton disabled when sameActor(actor, createdBy), with reason 'You ingested this rating'; 409 shows 'already decided'. HumanBadge 'HUMAN ACCEPTANCE · SoD'.
- 'Re-apply equivalence master' (useAction confirm).
- Notice: 'Capital of record is unchanged — see Risk Lab · Capital', with a NavLink risklab {focus tab:capital}.
- Lanes: source, det, human.

NEW P0 tab 'Lifecycle' (CounterpartyLifecycle.tsx).
- History timeline (DataTable minimal). New-business eligibility StatusChip plus the blocked reason.
- 'Propose segment reclassification': CodeSelect SEGMENT + required reason. The pending reclassification card has Approve/Reject GateButtons (maker ≠ checker, HumanBadge 'MAKER-CHECKER'). After approval, list the deals flagged for re-rate (rerateFlags) as SubjectLinks to risklab tab:rating.
- 'Relend (reopen)' form, shown only when CLOSED: closure category and the RELEND_POLICY verdict; GateButton blocks the closer.
- Open re-rate flags with a human Clear (reason).

NEW P0 ownership.
- Owner chip in the header status ('RM · <toRm>').
- Action 'Transfer / claim ownership': useConfirm with fields target RM + note.
- Pending-transfer Notice: Accept/Reject visible only when sameActor(actor, toRm), under HumanBadge 'RECEIVING RM ACCEPTS'.
- Ownership history in the Lifecycle tab.

GROUPS.
- PageHeader. Banner text chips (122-133) → lanes det, human, ai (aiCapability per the governance key for group identification).
- Group picker in the context slot; default from ctx.cp's group. No auto-pick of the first group (42-46).
- Identification: GovFlow modelDrafted={llmDrafted}. Remove the contradictory banner claim (129 vs 165-172).
- Combined-proposal version Badge kind ai (403) → ProvenanceBadge.
- Remove the 'HUMAN SIGNS' and 'sign-off' claims (130, 388-395) → 'HUMAN REVIEWS', plus a NavLink to Credit Proposal/Committee. The sign flow is deferred.
- Hoist CreateGroupModal out of the render (442).
- Aggregates get DeterministicBadge; callouts and concentrations get ProvenanceBadge (269-319).
- Members table: SubjectLink to counterparty and deal (331-372).
- Errors rendered (32, 79-82). narrativeToHtml + dangerouslySetInnerHTML → MarkdownView (325, 528-534). Hex colours → tokens/Panel (218, 241, 407-418).
- Version history from groups.combinedVersions (DataTable minimal).
- Country and RM free text → CodeSelect COUNTRY and Select (499, 502). Stats live in StatGrid, not in btnrows (195, 227).
- Links: Global Cash-flow {focus group:}; Projections {focus tab:consolidated} for a member deal.

IP NOTES.
- PageHeader with a labelled record picker 'IP note'. HumanBadge label 'NAMED HUMAN DECIDES' (51).
- SEGMENTS, FACILITY_TYPES and JURISDICTIONS literals (16-18, 158-170) → CodeSelect SEGMENT/FACILITY_TYPE and the onboarding-filtered jurisdictions; AE-CBUAE is no longer offered.
- Approve: GateButton, raiser ≠ approver (240). Reject and withdraw: useConfirm (244-251).
- Converted applicationRef → SubjectLink, plus an 'Open the new deal' action that sets the deal (228, 256-260).
- .err, p.prov and table.kv → ErrorState/KeyValue (155, 204, 217, 231). Currency CodeSelect (177). Submit in the Modal footer (189). Counterparty Select defaults to ctx.cp (151).

SOURCE FEEDS.
- PageHeader context='counterparty' (206-214). Lanes source, det, human.
- Remove AiBadge and the AI-lane GovFlows (198-204, 230, 338-341) → SourceBadge + GovFlow lane='source' human='ACCEPT = AUTHORITATIVE WRITE'.
- Local Toast → notify (63, 193). .stack → grid (192). ih-stats/ih-note → StatGrid/Notice (255, 262).
- SimChip on simulated rows (108, 152). DOC_TYPES → CodeSelect DOC_KIND (23-29, 311). fieldTone/newsTone/categoryTone → StatusChip (37-55).
- Accepted fields link to Counterparties {focus tab:profile}. News 'refer to compliance' → {focus tab:screening} (337).

**Acceptance:**

1. Build, strict lint on owned files, and the sweep for counterparties, groups, sourcefeeds, ipnotes all pass at both widths.
2. The browser smoke 'create-modal' flow passes ('+ New counterparty' opens the New counterparty modal).
3. Selecting a counterparty here makes CPT, Limits and Source Feeds open on it (ctx.cp).
4. External ratings: pull (simulated) creates a PENDING row. Accept is disabled for the ingesting actor and shows the SoD reason; a different actor can accept; a second decision shows the 409 copy. No AiBadge appears anywhere in the tab.
5. Lifecycle: a reclassification proposed by A cannot be approved by A in the UI. After B approves, the flagged deals appear with links to Risk Lab. Relend shows the RELEND_POLICY verdict.
6. Ownership: only the receiving RM sees Accept/Reject.
7. Groups shows no 'HUMAN SIGNS'. Typed input in Create group survives an error toast. No dangerouslySetInnerHTML remains.
8. IP Notes does not offer AE-CBUAE.
9. Source Feeds shows no AI chip, and its toast appears only once.

### deal-workspace-collateral

**Owns:** `frontend/src/pages/DealWorkspace.tsx`, `frontend/src/pages/CollateralJourney.tsx`, `frontend/src/pages/DocIntel.tsx`, `frontend/src/pages/InboundMailCard.tsx`, `frontend/src/pages/ChargeRegistry.tsx`, `frontend/src/pages/CollectionsCard.tsx`

**Backend surfaces given a screen:** Inbound e-mail capture & review queue (/origination/api/inbound-mail/*) — Deal Workspace Documents; Collateral registry charge search, posture & prior-charge review (/origination/api/collateral-registry/*) — Deal Workspace collateral + Collateral Journey holding; Market-data revaluation pull + instrument binding (/origination/api/market-data/*, /collateral-intel/collaterals/{id}/instrument) — Deal Workspace collateral intel + Collateral Journey; Collections / NPA case workflow (/decision/api/collections/*) — Deal Workspace 'Book, provision & monitor'; Doc-intel deep link from documents and promoted mail (P2 link)

**Scope:**

CONSTRAINT: keep importing CalibrationChip from ./CalibrationPreview and CopilotPanel from ../CopilotPanel unchanged.

DEAL WORKSPACE.
- PageHeader context='deal'. The identity card's title and facts move to the header (196-235). Keep the workflow strip and the 'Next' CTA below it. 'Open in' chips → a 'Modules for this deal' row generated from dealScreens() (86-99, 230), which adds Covenants, Credit Proposal, Limits, Monitoring, Exceptions, Company Rating, RAROC Roll-ups, Collateral Journey, Risk Notes and Workflow Tracker. Honours useFocus('section').
- EWS scan no longer runs on mount: read portfolio.signals(ref); scanning is an explicit useAction button (124, 704).
- Figures of record get a DeterministicBadge: rating PD/LGD/EAD (358-368), capital (562-570), RAROC pricing retitled 'RAROC pricing of record' (404-413), ECL/IRAC (707-713).
- Capital explanation and WhyThisRating ExplainCard get modelDrafted={false} (572, 614-627).
- Document classification: 'AI classification' copy (267-279) → DeterministicBadge 'CLASSIFIED · RULES' + SimChip.
- Badge kind ai (817, 847, 1195, 1334) → Badge info or StatusChip.
- Covenant-intel block: per-row ProvenanceBadge via provenanceFromActor(extractedBy). The contradictory sub copy goes (1172-1173).
- Remove the duplicated covenant waiver/extension tracking (1089-1139) → a schedule summary plus NavLink covenants {focus schedule:} (the Covenants page owns the decision UI).
- 'Switch the actor selector' copy goes (295-297, 1400) → GateButtons for Confirm spread (maker), Confirm rating and Record decision, using known fields.
- DecideForm: the role field (676, 681) → read-only 'Required authority: <authorityLabel>'.
- Swallowed reads (122-135, 557, 603) → AsyncState, or DegradedNotice for optional ones. 14 raw tables → DataTable or DataTable minimal; the spread override grid stays raw in TableScroll.
- window.prompt/confirm (316, 787, 828, 988, 1122, 1127) → useConfirm.
- Committee note draft gets DeterministicBadge 'TEMPLATE · DETERMINISTIC' (639-640). EWS signal: severity det, prose ProvenanceBadge(undefined), link to Exceptions.
- 0.25 material-miss threshold (1074): label its basis.
- Hex colours (489-994) → Panel. Small buttons → size sm. AddFacility and AddCollateral fixed-width rows (737-743, 944-954) → Modal forms with .form-grid, so nothing is clipped at 390.
- Fix the React key warning.
- Governed chips: RatingValidityChip + ReRateBanner on the rating card; CommitteeGateChip on the approval card.

NEW P0 Inbound mail (InboundMailCard.tsx) in the Documents section.
- Rows from inboundMail.forDeal(ref), with Tabs RECEIVED / ACCEPTED / REJECTED.
- Columns: received fmt.dateTime; from; subject as plain text; matchBasis StatusChip; 'Sender suggests: X' as a neutral Badge that is never preselected; attachment count; per-attachment QUARANTINED chip with filename, size and short sha256.
- Row expander shows the body in pre.mail-body: plain text, no links, no HTML.
- Accept (Modal):
  - deal ref prefilled from matchedSubjectRef, editable, required when unmatched
  - promoteAttachments toggle, default on
  - documentKind CodeSelect DOC_KIND, defaulting EMPTY with the label 'Let the classifier decide from content'; the sender suggestion shows beside it
  - note field
  - HumanBadge 'NAMED-HUMAN ADMIT · SoD'
  - GateButton disabled when sameActor(actor, ingestedBy)
- Reject takes a note.
- After accept, list promotedDocuments (classifiedType, needsReview StatusChip) with NavLink docintel {focus doc:<documentId>} or collateral intelligence.
- GovFlow lane='deterministic' ai='QUARANTINED' human='HUMAN ADMITS → EXTRACT / CONFIRM'.
- 'Poll mailbox' with SimChip when mode is SIMULATED.

NEW P0 Charge posture strip at the top of the Collateral section (ChargeRegistry.tsx, shared with CollateralJourney).
- searchStatus StatusChip; Progress searched/registrable; pending, confirmed and dismissed counts.
- caveats render as an always-visible warn Notice whenever coverage < 1. There is never a 'clean' badge for an empty findings list.
- Unsearched holdings are named, each with a per-row 'Search now' (SimChip when simulated). DeterministicBadge.
- CollateralsTable gains columns: Registry ID (bind via useConfirm field), search status + as-of, and prior-charge reviewStatus/priorChargeStatus StatusChip. ASSUMED_REGISTRABLE shows as a warn chip.

NEW P1 Market data in the collateral intelligence block.
- Per-holding instrument bind (instrumentRef + quantity, audited) and 'Pull latest quote' (SimChip).
- Revaluation rows show trigger StatusChip MARKET_DATA + SourceBadge (vendor, as-of) + DeterministicBadge + LTV before/after.
- Current market value carries Unchanged until applied. Ingest warnings show inline as a Notice.

NEW P0 Collections (CollectionsCard.tsx) in 'Book, provision & monitor'.
- Case header: status and NPA stage StatusChips; DPD; overdue vs outstanding-at-open in fmt.money(ccy); assignee; trigger reason.
- Event timeline as DataTable minimal.
- Actions via useConfirm fields: Update DPD, Assign, Cure, Initiate legal.
- Propose restructure: creates an amendment, then NavLink structuring {focus amendment:<id>}, then 'Mark restructured'.
- Propose write-off: shows requiredAuthority + ruleApplied with a DeterministicBadge.
- Approve/Reject write-off under HumanBadge 'DoA-ROUTED · SoD'. GateButton disabled for the proposer, with a rank hint from ctx.roles. 409 limit-release failure gets its own copy.
- 'Open collections case' on a facility row when it is overdue.

COLLATERAL JOURNEY.
- PageHeader context='counterparty'. The free-text obligor ref that fetches on every keystroke goes (45-50, 156-161).
- Local Toast → notify (41, 147). .stack and .statgrid → grid/StatGrid (146, 168, 263, 372, 424, 452).
- Stat tone tokens, so breach signals actually render (174, 176, 182, 267, 429, 454).
- severityKind/statusKind → StatusChip (26-37). Free-text type/currency/jurisdiction/product/margin → CodeSelect (237-242, 411-415).
- 360 totals grouped per currency (169-181).
- Hard-coded notes (286, 319, 399, 505, 513) → useConfirm reason fields. Second-human confirm uses a GateButton (397).
- Revaluation apply-gate made reachable here: PENDING rows get Apply/Reject via origination.colReviewRevaluation, with HumanBadge and Unchanged on market value. Remove the redirect copy to the Deal Workspace (332-365).
- Allocation applicationReference → SubjectLink (309). 'Obligor ref' → Counterparty; 'Ack' → Acknowledge.
- Monitoring scan badge → DeterministicBadge 'DETERMINISTIC · ADVISORY' (450). Stop misusing .gov-chips (151, 448).
- NEW P0 charge registry card in the holding focus (from ChargeRegistry.tsx):
  - bind registryAssetId; 'Search registry'; append-only searches DataTable
  - finding panel: charges reported, holder, amount, date, ranking
  - Acknowledge (ourRanking input) or Dismiss, each with a note
  - when a CONFIRMED ruling exists on another search, require an explicit 'supersedes search #N' checkbox (supersedesSearchId), with friendly 409 copy
  - HumanBadge 'SOLE WRITER OF PRIOR-CHARGE STATUS · SoD'; GateButton disabled for ingestedBy
  - Unchanged on market value and haircut
- P1 market-data bind and pull on the holding.
- Link to the deal's inbound mail. Honours useFocus('holding').

DOCUMENT INTELLIGENCE.
- PageHeader context='deal' (116, 316-324). Lanes det, ai, human; aiCapability 'doc-intel'.
- Header GovFlow modelDrafted from the latest extraction's aiStatus (317). SUGGESTED Badge kind ai (91) → StatusChip. 'AI suggestion' chip (489) → ProvenanceBadge per extraction.
- AI copy (331, 340, 386, 481, 513) → 'parser extraction · model-enhanced when enabled'.
- Cancel on the confirm prompt no longer confirms (244-256): useConfirm returning null means no request.
- Language-tool headings follow their results (642, 703 vs 692, 745).
- After confirm, NavLink spreading (250). A confirmed KYC/constitution extraction → Counterparties {focus tab:suggestions}.
- FINANCIAL_STATEMENT docs get a Notice + NavLink spreading: 'FinExtract on Financial Spreading is the primary path for statements'.
- Errors rendered (117-120, 382-388). 'Quick add (name only)' gets SimChip 'NAME-ONLY · CLASSIFIED FROM FILENAME' (366-377).
- tr.rowlink.selected → is-selected (404). Dark pre and #fff → .trace/Panel (445-456, 671-680, 729-738). Raw select → Select (653). checks() passes the actor (274).
- Honours useFocus('doc') (from inbound mail and the Deal Workspace).

**Acceptance:**

1. Build, strict lint on owned files, and the sweep for workspace, collateraljourney, docintel all pass at both widths, with no clipped controls at 390.
2. Opening the Deal Workspace issues no POST /ews/scan.
3. Inbound mail: the documentKind select starts empty even when suggestedDocumentKind is set. Accept is disabled for the ingesting actor. An unmatched mail cannot be accepted without a deal ref. The body renders as text (no anchor elements). Promoted documents link to Document Intelligence with the document preselected.
4. Charge posture: with coverage < 1 the caveats Notice is visible and no 'clean' chip renders. Review by the ingesting actor is disabled. A conflicting CONFIRMED ruling requires the supersede checkbox.
5. Market data: after a pulled quote the PENDING revaluation shows MARKET_DATA, and market value shows Unchanged until Apply.
6. Collections: write-off approve is disabled for the proposer. Propose restructure deep-links to Structuring with the amendment focused.
7. CollateralJourney applies an obligor-level revaluation without leaving the page. Negative headroom renders in the bad tone.
8. DocIntel: Cancel on the confirm dialog sends no request. On provider=none no AI chip appears on parser-only extractions.
9. The duplicated covenant tracking UI is gone from DealWorkspace.

### origination-tools

**Owns:** `frontend/src/pages/Deals.tsx`, `frontend/src/pages/Spreading.tsx`, `frontend/src/pages/FinExtractPanel.tsx`, `frontend/src/pages/Structuring.tsx`, `frontend/src/pages/Scf.tsx`, `frontend/src/pages/Syndication.tsx`, `frontend/src/pages/SyndicationIm.tsx`, `frontend/src/pages/BankingAsr.tsx`

**Scope:**

DEALS.
- PageHeader. Actions '+ New deal' and 'Quick create', both with an ASCII + (46, 78).
- Hoist CreateDeal and move it into a Modal (91-157). Today it remounts on every toast and sits below the list.
- Honours useFilter() 'counterparty:<ref>' (filters the pipeline) and useFocus('create') (opens New deal prefilled with that counterparty).
- Load error → ErrorState (10, 81-87). Quick-create currency and purpose → CodeSelect CURRENCY/PURPOSE (56-59, 70).
- The empty-counterparty alert gets a NavLink to counterparties (123). Row click opens the workspace (keep).

FINANCIAL SPREADING.
- PageHeader context='deal' (49, 121). Lanes det, human, ai (FinExtract is two-branch).
- Spread cells become controlled inputs. Edits go through an explicit override dialog (useConfirm with a required reason for material overrides) instead of commit-on-blur. A refused or cancelled override restores the stored value (278-282, 92-108, 281).
- 'Load sample financials': SimChip 'DEMO DATA', provenance SIMULATED, never 'AuditedFS.pdf' at 0.93 or measured dots (14-30, 133-135).
- 'Switch the actor selector' copy (165-166) → GateButton on Confirm spread (maker/adopter ≠ confirmer) + RefusalNotice.
- Ratios and trends get DeterministicBadge (305-322). Benchmark flags become Notice warn, not alert err (321).
- Fallback per contract §4: button 'Use built-in extraction (offline fallback)' (130); GovFlow on that path lane='deterministic' (156-158); FallbackBadge on spread versions it created.
- Links: Document Intelligence (157); Risk Lab after confirm.
- Native/Presentation toggle → Tabs (184-187). The confidence dot becomes a class, not inline (272-277). Inline overflow → TableScroll (209). Errors rendered (53, 336).

FINEXTRACT PANEL (CPS module, never a separate product).
- ModuleStatus module='FinExtract' replaces 'MODULE ONLINE' / 'MODULE OFFLINE · BUILT-IN FALLBACK'.
- ModuleFlow module='FinExtract' verb='EXTRACTS' modelCalled={run.modelCalled} human='ANALYST ADOPTS ONE BATCH → CHECKER CONFIRMS'.
- Raw file input → MultiFileInput (single). Raw tables → DataTable minimal or TableScroll. .gate → Notice.
- window.prompt reject → useConfirm with a reason.
- Adopt: useAction confirm stating the batch size and that the adopter cannot confirm.
- Statuses via StatusChip. Money in the statement currency; when not stated, say so (no INR default).
- bbox overlay uses the .bbox-overlay class (neutral highlight, not --ai). Inline colours removed.
- Offline notice links to Document Intelligence and to the fallback action.

DEAL STRUCTURING.
- PageHeader context='deal' (33, 169).
- Currency from the deal everywhere: no INR literal, no '(INR)' labels (155, 259-260, 282, 497, 529, 563, 583, 613, 622, 643).
- Islamic Badge kind ai → Badge info (244).
- Amendment approve: useConfirm with a reason, never 'approved via UI'. GateButton proposer ≠ approver. Notice 'Approving moves the facility of record and the limit tree' (382-393, 446).
- Reject, decline and withdraw → useConfirm (386, 511, 542). Remove participant asks for confirmation (159).
- Structure GET: 404 = not set, other errors = ErrorState (36-39, 65, 196).
- Stats and findings get DeterministicBadge (258-283). Raw tables → DataTable (422, 574, 633). Fix the 'declineed/withdrawed' toast (516).
- Group reference → group picker + SubjectLink (207). Participants → SubjectLink.
- SYNDICATION type links Syndication and Syndication IM. Honours useFocus('amendment') (collections restructure deep link). Loading and empty placement fixed (343-344).

SUPPLY-CHAIN FINANCE.
- PageHeader record picker labelled 'SCF programme' (85).
- Anchor defaults to ctx.cp. The spoke counterparty uses a picker, not free text (126, 305).
- Eligibility and Σ rollups get DeterministicBadge (256-261, 275-295).
- Approve: useConfirm (no 'approved via UI') + GateButton raiser ≠ approver (203-213, 265). Reject and withdraw via useConfirm.
- Noting and limit-node refs → SubjectLink (251-252). PROGRAM_TYPES and currency → CodeSelect (18, 138, 143). The error shows its message (237). scf-note/scf-rollup → Notice/StatGrid. Modal footer.

SYNDICATION.
- PageHeader context='deal' with dealFilter=syndicated (21, 60). Remove the second clickable deal table (69-87).
- Prompt-driven drawdown allocation → Modal with validated fields (30-42).
- Errors no longer read 'Not a syndicated deal' (23-28, 93-96).
- Participant feed: real download, or a NavLink to Downstream Exports (44-50, 104).
- Links to Structuring, IM and Workspace (63-67, 90, 95). Book and ledger get DeterministicBadge (100, 148). 'Borrower' → 'Counterparty' (61, 72). Header buttons wrap.

SYNDICATION IM.
- PageHeader context='deal', syndicated filter (41, 75).
- GovFlow lane='human' ai='DESK AUTHORS' human='NAMED HUMAN FINALISES' (72). DRAFT → StatusChip (55).
- Hoist ImDetail and SectionEditor so unsaved section text survives saves and toasts (134-233).
- Finalise: GateButton finaliser ≠ creator + confirm (173-178). Withdraw via useConfirm (182). humanise → humanize (33). Link to Structuring (79-80).

BANKING ASR.
- PageHeader context='deal'. List filtered to ctx.ref with Tabs 'This deal | All'. Create defaults applicationRef to ctx.ref (35-47, 101, 228).
- Drop the summaryIsLlm model-name heuristic (221-223, 270-277): ProvenanceBadge from an API flag, else NOT STATED.
- Hide 'Redraft summary' once CONFIRMED (281-284).
- Confirm review via useConfirm (286). .err → ErrorState (217). Raw buttons → Button (176, 184).
- Period from/to → DatePicker (month start/end) (166-171). Currency CodeSelect (161). Label the picker (53). 'Application' → 'Deal' (148). Money columns .num (248-267). Submit in the Modal footer.

**Acceptance:**

1. Build, strict lint on the 8 files, and the sweep for deals, spreading, structuring, scf, syndication, syndicationim, bankingasr all pass at both widths.
2. Spreading: an override cancelled in the dialog leaves the stored figure on screen. Sample data shows SimChip and no measured-provenance dots. Confirm is disabled for the adopter with a visible reason.
3. FinExtract panel shows the ModuleStatus chip text exactly per contract §4.2. After a run the flow label reads 'FINEXTRACT EXTRACTS · MODEL CALLED' or '· NO MODEL CALLED' per run.modelCalled. Reject asks for a reason in a dialog.
4. The fallback button text is 'Use built-in extraction (offline fallback)', and the resulting spread version shows 'BUILT-IN FALLBACK · NO MODEL'.
5. Structuring on a USD deal shows no ₹ or INR literal, and amendment approve requires a reason. #/structuring/<ref>?focus=amendment:<id> opens that amendment.
6. SyndicationIm keeps unsaved text in section B after saving section A.
7. Deals: Deals?filter=counterparty:<ref> filters the list, and focus=create opens the modal prefilled.
8. BankingAsr: Redraft is not offered on a CONFIRMED review.

### risk-rating

**Owns:** `frontend/src/pages/RiskLab.tsx`, `frontend/src/pages/RatingExplain.tsx`, `frontend/src/pages/RatingQuestionnaire.tsx`, `frontend/src/pages/RatingModifiers.tsx`, `frontend/src/pages/CompanyRating.tsx`, `frontend/src/pages/RatingValidityPanel.tsx`, `frontend/src/pages/EcraReadout.tsx`

**Backend surfaces given a screen:** Rating validity / review-on-expiry: validity strip, exception grant, review complete (/risk/api/rating-review/*) — Risk Lab rating tab + Company Rating; External-rating ECRA resolution read-only projection (/counterparty/api/external-ratings/{ref}/ecra) — Risk Lab Capital tab + Company Rating Capital & RWA

**Scope:**

CONSTRAINT: keep importing CalibrationChip from ./CalibrationPreview unchanged. RatingExplainPanel stays exported for RiskLab.

RISK LAB.
- PageHeader variant='banner' context='deal' (313-337). The signature split stays, per CLAUDE.md. Lanes ai (aiCapability rag-overlay), human, det. Tab strip scrolls on phone. Honours useFocus('tab').
- RAG GovSplit (464-481): advisoryLane='deterministic' for band and score; the narrative uses ProvenanceBadge(llmDrafted), consistent with the RAG card (491-497).
- AiBadge 'ADVISORY CONTEXT' on the deterministic composite (1209) → DeterministicBadge 'DETERMINISTIC · ADVISORY'.
- Remove Unchanged beside 'Apply manual override' (1269) → Notice 'Applying moves the grade of record'.
- ModelCard and Auto-scoring (CPS module):
  - AiBadges 'ADVISORY · CONFIGURABLE' (1300, 1333) and the default GovFlow (1335) → ModuleStatus module='Auto-scoring' (replaces 1386-1387) + ModuleFlow module='Auto-scoring' verb='ANSWERS' modelCalled={suggestModelDrafted} human='NAMED HUMAN ADOPTS OR DISCARDS' (1393).
  - Per-row recommendation chip: Badge info 'AUTO-SCORING', or FallbackBadge for the built-in heuristic. Evidence via CitationList. 'Gate' column → StatusChip (1499-1575).
  - 'Confirm model' → 'Confirm model answers' (1376). NavLink to Rating Questionnaire ('Same model, guided view').
- Rating card carries DeterministicBadge 'OF RECORD' (386-397).
- Errors: risk.summary 404 = 'Rate the deal first' with a NavLink workspace; other errors → ErrorState. RAG/macro and apps errors are rendered (101, 113-122, 388-390, 611, 815).
- 'Approve as CREDIT_OFFICER' → authorityLabel (88). Dates via fmt.dateTime (536, 756). Tables → DataTable minimal or TableScroll (574, 1420, 1484).
- Discard reason via useConfirm (1357). Badge ok 'grade X · UNCHANGED' → Unchanged (1346). Badge det 'ADVISORY OVERLAY' → DeterministicBadge (497, 628).
- Local tone helpers → statusTone (38-54, 1190, 1281). --border, #e5e7eb and --bad fallbacks → tokens (76, 408, 1254, 1427). Tab 'Governance (RAG)' → 'RAG overlay' (372). Remove the page's own peer chip (788; PeerBenchmark carries it).
- ReRateBanner on the rating card.
- NEW P0 rating validity (RatingValidityPanel.tsx, also used by CompanyRating):
  - strip: 'Valid until <date> · N days', or the rung StatusChip DUE/OVERDUE/ESCALATED/EXPIRED
  - policy chip: 'RATING_VALIDITY_POLICY vX · rule Y', or 'NOT CONFIGURED · SKIPPED'
  - DeterministicBadge + Unchanged on grade and PD
  - review item: status chip; 'Record review complete' (note); 'Grant exception' (reason required; defer days ≤ maxExceptionDays; shows exceptions remaining)
  - GateButton disabled when sameActor(actor, rating.confirmedBy), under HumanBadge 'SoD · NOT THE RATING CONFIRMER'
- NEW P0 ECRA readout (EcraReadout.tsx) on the Capital tab:
  - GovSplit advisoryLane='deterministic', advisoryLabel 'External rating → ECRA (what the pack would consume)'
  - left: selected agency rating, internal equivalent, bucket, risk weight, selection rule, exposure-class Tabs CORPORATE/BANK, exclusion notes (pending, rejected, unmapped), NavLink counterparties {cp, focus tab:external-ratings}
  - right: RWA and RW of record with Unchanged (authoritativeCapitalUnchanged)
  - never an AiBadge

RATING EXPLAIN.
- GovSplit modelDrafted={aiDrafted} (348-361), so the deterministic narrative no longer wears AI.
- Grade-of-record delta via fmt.notchMovement; the legacy sign was inverted (185).
- DatePicker (400). Withdraw reason via useConfirm (143).
- className='table' → DataTable minimal or TableScroll, with .num on numeric columns (225, 281, 307, 420).
- ErrorState (175-177). Term 'Grade of record'.
- Links: Risk Lab {focus tab:override}, Rating Modifiers, Masters {focus type:RATING_REFERENCE_TYPE}.

RATING QUESTIONNAIRE.
- PageHeader context='deal' (323-353).
- Remove the AI claims (327-334, 518, 654): the evidence auto-fill is deterministic (440-447), so use 'EVIDENCE SUGGESTS'. The disabled state uses a neutral chip, not AiBadge. A response that ever carries a model flag → ProvenanceBadge.
- Progress bar → foundation Progress (108-124). confidenceTone → statusTone.
- className='table' and inline overflow → DataTable minimal or TableScroll (469-596).
- 'Confirm questionnaire' → 'Confirm model answers' (431). NavLink to the Risk Lab Model tab.
- Section and question scores get DeterministicBadge. Canonical HumanBadge label.

RATING MODIFIERS.
- PageHeader context='deal' (160-181).
- Hand-built gov-split (198-228) → GovSplit advisoryLane='deterministic'.
- Local statusTone, pct, signed, overrideText and toLocaleString (31-49, 208) → statusTone, fmt.* and fmt.notchMovement.
- Row Confirm/Reject no longer reuse the Propose note (143-155, 297-298): each row uses useConfirm, and reject needs a reason. GateButton confirmer ≠ proposer.
- HumanBadge on the Modifiers card (312). Policy table gets DeterministicBadge 'POLICY IN FORCE' (232-272).
- Unrated or failed board → state + NavLink risklab (114-119, 184-187). 'CONFIRMATION OPEN' → StatusChip PENDING_CONFIRMATION. TableScroll.

COMPANY RATING.
- PageHeader context='deal' (470-515); keep the deal-mismatch guard (369-370).
- Peer copy (744): 'DETERMINISTIC · ADVISORY'.
- Links: Customer-360 (763-781), Workspace, Risk Lab override, Pricing Lab, Rating Transitions.
- PD via fmt.pct(pd, 2) (sweep showed 12.0000%). Dates via fmt.dateTime (99). StatGrid (536-545).
- SectionNotice/DegradedBanner → DegradedNotice (44-90). Remove the redundant overflow wrappers.
- NEW P0: RatingValidityPanel (read-only mode) in the document.
- NEW P0: Capital & RWA card shows the EcraReadout read-only, with RWA of record Unchanged.

**Acceptance:**

1. Build, strict lint on owned files, and the sweep for risklab, ratingquestionnaire, ratingmodifiers, companyrating all pass at both widths.
2. On provider=none, Risk Lab shows no AI chip on the RAG band/score, the model composite or the Auto-scoring rows. The Auto-scoring flow label reads per suggestModelDrafted, and built-in rows carry 'BUILT-IN FALLBACK · NO MODEL'.
3. No Unchanged tag sits next to 'Apply manual override'.
4. RatingExplain shows a DETERMINISTIC head when aiDrafted is false, and its notch text matches fmt.notchMovement.
5. The Questionnaire contains no 'AI suggestion' text.
6. Validity strip: an unconfigured policy shows 'NOT CONFIGURED · SKIPPED'. Grant exception is disabled for the rating confirmer and caps defer days at maxExceptionDays.
7. Capital tab ECRA pane shows the RWA of record with Unchanged, and the readout carries no AiBadge.
8. Rating Modifiers reject requires its own reason.
9. Company Rating PD shows 2 dp.

### pricing-projections

**Owns:** `frontend/src/pages/PricingLab.tsx`, `frontend/src/pages/RarocCase.tsx`, `frontend/src/pages/Projections.tsx`, `frontend/src/pages/RiskNotes.tsx`, `frontend/src/pages/ProjectionVersions.tsx`, `frontend/src/pages/ProjectionDepth.tsx`

**Backend surfaces given a screen:** Projection version chain + governed supersede (/risk/api/risk/{ref}/projection/versions); Projection depth: three-scenario proforma, rolling TTM, group consolidation, Monte Carlo (/risk/api/risk/{ref}/projection/scenarios|ttm|consolidated|simulate)

**Scope:**

PRICING LAB.
- PageHeader variant='banner' context='deal' (232-249). Lanes det (optimiser), ai (narrative; aiCapability pricing-optimiser), human (concessions). The banner chip naming the optimiser as AI goes (238).
- Recommended scenario Badge kind ai (602-605, 641-644) → Badge info. Only the narrative gets ProvenanceBadge(result.llmDrafted).
- Concession card (474-583): HumanBadge 'MAKER-CHECKER' + GovFlow lane='deterministic' ai='OPTIMISER PROPOSES' human='L1 → L2 APPROVE'. Approve and Reject are GateButtons: proposer ≠ approver, L1 ≠ L2, using row fields.
- window.prompt (211) → useConfirm; reason required on reject.
- The optimisation result renders directly under the Optimise action (586).
- Errors: summary 404 vs ErrorState; exceptions error rendered (254-256, 507-511).
- Hurdle panel → NavLink rulepacks (418-421). The local statusTone shadow (528-534) → shared statusTone with PENDING_L1/L2.
- Five raw tables → DataTable minimal or TableScroll (347, 409, 512, 624, 675). Authority enums → authorityLabel (546). StatusChip MEETS_HURDLE/BELOW_HURDLE (266).
- Keep Unchanged 'PRICING OF RECORD · PRESERVED'. Remove the page's peer chip (326).
- Links: RAROC Cases, Committee and Cockpit after an approved concession. Honours useFocus('exception').

RAROC CASES.
- PageHeader with a labelled record picker (351-364). .stack and .statgrid → grid/StatGrid (350, 535).
- Attached and seeded deal refs → SubjectLink (652, 721-725). Seed-from-deal and attach pickers → DealContextBar-style pickers defaulting to ctx.ref (374-379, 667-672).
- Status via uppercase StatusChip (718-719). .num cells (727-734). List errors (137). btnrow-of-Fields → .form-grid (371-497).
- Links: Pricing Lab, RAROC Roll-ups.

PROJECTIONS.
- PageHeader context='deal' (52-67). GovFlow 'USER · ASSUMPTIONS' (59) → lane='human' ai='ANALYST SETS DRIVERS' human='NAMED HUMAN CONFIRMS'.
- Loading and error states; a missing spread → EmptyState with NavLink spreading (26-35, 70, 72).
- Badge ok UNCHANGED → Unchanged (78). Confirm projection: HumanBadge + useConfirm (91).
- Sensitivity gets DeterministicBadge 'DETERMINISTIC · ADVISORY' (116-132). fmtN → fmt.num (12). TableScroll (96).
- Template chip → NavLink masters {focus type:PROJECTION_TEMPLATE}. Honours useFocus('tab').
- NEW P0 Versions tab (ProjectionVersions.tsx):
  - timeline as DataTable minimal: versionNo, StatusChip status, basis, template, confirmedBy/at, superseded-by + reason
  - 'Capture as next version': when the current version is CONFIRMED, a useConfirm dialog with a required reason under HumanBadge 'SUPERSEDE · SoD (NOT THE CONFIRMER)'; GateButton disabled when sameActor(actor, confirmedBy); 409 copy 'a written reason is required'
  - compare two versions' drivers and years side by side
- NEW P1 depth tabs (ProjectionDepth.tsx): Base | Scenarios | Rolling TTM | Group consolidated | Monte Carlo. Each carries GovSplit with the right pane 'Rating of record' + Unchanged (authoritativeGrade/gradeUnchanged), and DeterministicBadge on the deterministic tabs.
  - Scenarios: three columns LIKELY/BEST/WORST (final DSCR, deltas, source chip, non-flexed drivers). 409 → EmptyState 'No scenario set configured' with NavLink masters {focus type:PROJECTION_SCENARIO_SET}. Never default a downside.
  - TTM: periods with annualisation factor. Refusals render as warn rows named INCOMPLETE_WINDOW / MIXED_CURRENCY / NO_FULL_COVERAGE_LINES.
  - Group consolidated: status, included and excluded members with reasons. Warn StatusChip 'UN-ELIMINATED AGGREGATION · intercompany NOT eliminated'. SOLO shown as a fact. 502 → ErrorState 'upstream unreadable'. 409 → 'no financials'.
  - Monte Carlo: P10/P50/P90/mean DSCR + breach probability. Hidden when its AI capability is off. ProvenanceBadge from the response flag, else DeterministicBadge 'DETERMINISTIC · SIMULATION (seed N)'.

RISK NOTES.
- PageHeader context='deal' with Tabs 'This deal | All notes' (34, 118). Today ctx.ref is ignored.
- The cols-2 list/detail (74) → list DataTable + full-width detail, matching Notings, so a phone shows the detail where it was tapped.
- GovSplit (198-217): advisoryLane='human' for the risk opinion; the right pane is the rating of record with Unchanged.
- Submitted narrative (325-343): ProvenanceBadge(undefined) 'PROVENANCE NOT STATED' unless the API flags sections.
- List loading and error (83-84). window.prompt/confirm → useConfirm (233-259). Raw buttons → Button (239-253). .err → ErrorState (169). table.kv → KeyValue (182). Raw selects → Select with humanised labels (144, 308).
- Grade at authoring gets a DeterministicBadge (190). Reviewer ≠ author GateButton.
- Subject → SubjectLink. Links: Committee, Credit Proposal.

**Acceptance:**

1. Build, strict lint on owned files, and the sweep for pricinglab, raroccase, projections, risknotes all pass at both widths.
2. Pricing Lab: on provider=none the recommended scenario shows no purple chip. Concession Approve is disabled for the proposer, and L2 is disabled for the L1 approver. The result appears under the Optimise button.
3. Projections versions: capturing a new version over a CONFIRMED one requires a reason and is disabled for the confirmer.
4. Scenarios with no configured set show the 'No scenario set configured' EmptyState, not a computed downside.
5. Consolidated shows the un-eliminated warning chip.
6. TTM refusals render the named buckets.
7. Every depth tab shows the rating of record with Unchanged.
8. Risk Notes opened with a deal shows that deal's notes, and the GovSplit head is not AI.
9. RAROC Cases shows a StatGrid, not ten stacked tiles.

### decision

**Owns:** `frontend/src/pages/DecisionCockpit.tsx`, `frontend/src/pages/Committee.tsx`, `frontend/src/pages/Coi.tsx`, `frontend/src/pages/Notings.tsx`, `frontend/src/pages/CreditProposal.tsx`, `frontend/src/pages/AiCamMemoPanel.tsx`, `frontend/src/pages/Commentary.tsx`, `frontend/src/pages/Annexures.tsx`, `frontend/src/pages/DocCompare.tsx`, `frontend/src/pages/PrecedentsCard.tsx`, `frontend/src/pages/DecisionOutcome.tsx`

**Backend surfaces given a screen:** Precedent retrieval + advisory rationale synthesis with maker≠checker review (/decision/api/rationale/*) — Decision Cockpit + Committee (read-only); Committee approval gate state + round history + DoA ladder (/workflow/api/workflow/instances/{ref}/approval-gates/{key}[/history], /decision/api/decisions/{ref}/history, /decisions/doa/ladder) — Committee Room + Cockpit chip; Rating-validity, charge-posture, re-rate and collections chips on the Decision Cockpit (P0 read parts)

**Scope:**

DECISION COCKPIT.
- PageHeader variant='banner' context='deal'. Merges the title card and .dc-hero (95-99, 128-157).
- GovSplit (164-180): modelDrafted={lead.llmDrafted}; the lead comment must be CONFIRMED, otherwise show its StatusChip and never a REJECTED narrative as advisory (81-84).
- Credit summary card: per-entry ProvenanceBadge; proposal in DocumentFrame (352-378, 365).
- 'Requested amount' loses its DeterministicBadge (144).
- Fail-soft reads → AsyncState/DegradedNotice (37-49, 197, 240, 397-401).
- Actionable links: route from Workspace {section:approval} (469); Pricing Lab exceptions from BELOW_HURDLE (254); Covenants from open breaches (328); Credit Proposal (357); Risk Lab from the rating card; COI on a COI 403.
- Outcome buttons move into DecisionOutcome.tsx, shared with Committee: Approve / Approve with conditions / Decline / Refer back. DECLINE is labelled 'Decline' (26-31).
- DoA via authorityLabel (150). statusTone (277, 321, 341). decide via useAction with an outcome-summary confirm; 403 → RefusalNotice (440-447, 522).
- Governed chips: RatingValidityChip (warn banner when expired), ChargePostureChip in collateral, CommitteeGateChip in the decision bar, ReRateBanner, CollectionsChip.
- NEW P0 PrecedentsCard.tsx (also rendered read-only in Committee):
  - header DeterministicBadge 'DETERMINISTIC · DECISION SUPPORT ONLY'; sufficiency StatusChip + note; warn Notice when criteriaRelaxed
  - selection-rule chips (criterion = subjectValue, excludedCount)
  - precedents DataTable: ref SubjectLink, obligor, outcome StatusChip, GradeBadge, fmt.money, decidedBy/role, fmt.date, matchedCriteria; rows expand to quotes via CitationList
  - 'Excluded (shown/total)' expander with failedCriteria
  - 'Why not <ref>?' lookup → candidate-verdict table
  - Synthesis panel: GovFlow modelDrafted={s.llmDrafted} ai='RATIONALE SYNTHESISED' human='DIFFERENT HUMAN CONFIRMS'; ProvenanceBadge; optional hint; Draft (useAction); history; Confirm/Reject GateButton disabled when sameActor(actor, draftedBy), with 403 copy

COMMITTEE ROOM.
- PageHeader context='deal' (65-71).
- Votes are cast as ctx.actor, shown read-only; the free-text 'Voter (X-Actor)' and its toast credit go (21, 41-42, 99). The sanction letter is generated as ctx.actor, not 'cad.officer' (54).
- Role comes from requiredAuthority or a Select limited to ctx.roles (23). No prefilled 'Within appetite' rationale (24).
- Outcomes via DecisionOutcome (101-103).
- Sanction letter (137, 147): DeterministicBadge 'TEMPLATE · DETERMINISTIC' + GovFlow lane deterministic + NavLink docgen {focus doc:<id>} to confirm it.
- Local Toast → notify (27, 66). .stack, .statgrid and .doc-preview → grid/StatGrid/DocumentFrame (65, 80, 161). HumanBadge on the votes card.
- Links: Cockpit and COI.
- NEW P1 gate state from workflow.gate(ref, key), replacing the client-side counts:
  - quorum Progress, dissents, satisfied/armed StatusChips
  - blockedReason with NavLink workflowtracker {focus stage:<key>}
  - SLA due/breached chip; 'Excluded: <router>' chip
  - vote form GateButton disabled when sameActor(actor, excludedActor) or the actor has already voted; vote rows show conditions
  - 'Previous rounds' from gateHistory grouped by entryStamp + decision.history
  - DoA ladder drawer from decision.doaLadder, with DeterministicBadge
  - 502 → ErrorState 'Workflow engine unreachable — committee state unknown'; never 'No votes yet'
- PrecedentsCard in read-only mode.

CONFLICT OF INTEREST.
- PageHeader context='deal' (57-67). declTone 'err' → StatusChip; CONFLICTED is bad (15-19, 123).
- The 'Role (claimed)' free text → Select over ctx.roles (25, 82-84). Local Toast and .stack removed (29, 57-58). Raw select → Select (86). The HumanBadge appears once.
- Links: Committee, Cockpit.

NOTINGS.
- PageHeader with a labelled record picker 'Noting'. When ctx.ref is set, the filter 'This deal' is on. A DataTable of notings by status is added (48-66).
- Subject: a type Select plus DealContextBar/SubjectLink instead of free text 'APP-000123' (131-134).
- window.prompt/confirm → useConfirm (199-219). Raw buttons → Button. table.kv → KeyValue (173). .err → ErrorState (160).
- 'CAD authorise' → 'CAD authorize' (197, 206). Noting types use humanised labels (129). Optional approve note. GateButton approver ≠ raiser. DeterministicBadge on the amount (138, 182).
- Links: subject SubjectLink, CAD, SRM/Monitoring for SRM_RENEWAL. Honours useFocus('noting').

CREDIT PROPOSAL.
- PageHeader context='deal' (185-208).
- CommentaryPanel shows per-entry ProvenanceBadge from llmDrafted, making the card's claim true (241-249). Preview panes get ProvenanceBadge(Preview.llmDrafted) (28, 350-371). The generate card shows the latest version's chip.
- Raw selects → Select (256, 311, 314). ProposalPane #fff → DocumentFrame (32-37). Local citations → CitationList (39-52). Badge ok 'default format' → Badge info (207).
- Fail-soft reads → AsyncState (88-95, 262-263). Card nesting → Panel (245-249).
- Version history: view an old version + NavLink doccompare (281-303). ChargePostureChip in the collateral section.
- Module order: AiCamMemoPanel first, then 'Advisory commentary · built-in drafter (offline fallback)'.

AI CAM MEMO PANEL (CPS module, never a separate product).
- ModuleStatus module='AI CAM' replaces the ONLINE/OFFLINE Badges (71). ModuleFlow module='AI CAM' verb='DRAFTS NARRATIVE' modelCalled={memo.modelCalled}, rendered only when READY.
- Raw memo select → Select. className='tbl' table and the inline-cursor rows → DataTable minimal with onRowClick + is-selected.
- Button kind='ok' → default. window.prompt reject → useConfirm with a required reason. Edit textarea → RichText. .gate → Notice. STALE → StatusChip.
- iRequested/iEdited become visible GateButton reasons. Fallback drafts carry FallbackBadge.

PROPOSAL COMMENTARY.
- PageHeader context='deal'; title from the registry (309-328).
- Header lane: ModuleFlow for AI CAM plus the fallback card. 'drafted by an AI assistant' goes (312-315).
- Add llmDrafted to the type → per-entry ProvenanceBadge, replacing DRAFT kind ai and 'AI · advisory' (18-32, 53-57, 142-146). advisory is typed boolean.
- Edit inline with RichText, not window.prompt (73). Confirm/Reject via useConfirm; reject reason required (85, 96).
- 'Approve' → 'Confirm' (152). Reviewer ≠ drafter GateButton.
- Hand-rolled #fbfaff card and nested Stat → Panel + KeyValue (108-113). entries.error rendered (265-276).
- humaniseSection → humanize (46-51). Raw select → Select (235). Copy 'the AI will draft' corrected (231).
- Keep the CommentaryPanel export for CreditProposal.

CAM ANNEXURES.
- PageHeader context='deal'. The create form uses ctx.ref, and Deal is enforced (30, 37, 180, 185).
- AI-DRAFTED chip (45, 68, 125, 228): ProvenanceBadge(true) for sections drafted this session; every other section gets ProvenanceBadge(undefined) NOT STATED (backend persistence deferred).
- The AI draft control is gated by useAiCapability (242-249). Double toast removed (49, 72-74, 170). .stack → grid (169, 221). textarea → RichText (230). confirm() → useConfirm (136).
- Reviewer/approver ≠ author GateButton (259-260). Unchanged 'DEAL FIGURES · UNCHANGED' (189). Inline minWidth → .form-grid (256, 263).
- Links: Credit Proposal, subject SubjectLink.

DOCUMENT COMPARE.
- PageHeader context='deal' (94-110). changeTone 'err' → StatusChip (REMOVED bad, ADDED ok, CHANGED warn, UNCHANGED neutral) (17-22).
- Label 'Two generated documents' (107). Local Toast → notify (33, 92). Raw select → Select (105). The href-less anchor → NavLink/button (173). .num (168-171).
- Unchanged 'SOURCE ARTIFACTS · UNCHANGED' (215). Links to Credit Proposal and Doc Generation (126-127).

**Acceptance:**

1. Build, strict lint on owned files, and the sweep for cockpit, committee, coi, notings, creditproposal, commentary, annexures, doccompare all pass at both widths.
2. Cockpit GovSplit head follows the lead commentary's llmDrafted and never shows a REJECTED entry. 'Decline' posts DECLINE.
3. Precedents card renders the published selection rule. Synthesis Confirm is disabled for the drafter.
4. Committee: no free-text voter field. The request carries ctx.actor. GateView quorum renders from the workflow engine. Stopping workflow-service shows the 'committee state unknown' error rather than 'No votes yet'. The vote form is disabled for the excluded router.
5. COI CONFLICTED renders red.
6. Notings opened with a deal lists that deal's notings.
7. Commentary and Credit Proposal on provider=none show DETERMINISTIC chips on built-in entries and no purple DRAFT.
8. AI CAM panel chips read exactly per contract §4.2, and reject asks for a reason in a dialog.
9. Annexure sections reopened after reload show 'PROVENANCE NOT STATED', not a blank.
10. DocCompare REMOVED rows are red.

### post-sanction

**Owns:** `frontend/src/pages/Cad.tsx`, `frontend/src/pages/Perfection.tsx`, `frontend/src/pages/DocGen.tsx`, `frontend/src/pages/DocVersions.tsx`, `frontend/src/pages/Execution.tsx`, `frontend/src/pages/Covenants.tsx`, `frontend/src/pages/Disbursement.tsx`, `frontend/src/pages/DrawingPower.tsx`, `frontend/src/pages/CadDocVerification.tsx`, `frontend/src/pages/CovenantTracking.tsx`

**Backend surfaces given a screen:** CAD AI document verification (/decision/api/cad/cases/{caseId}/items/{itemId}/verify-doc, /doc-verifications/*); Condition-precedent register governance: add/amend/withdraw/reject, config resolution trace, nudge (/decision/api/cps/*); Covenant compliance-certificate assessment review gate (/decision/api/covenants/intel/certificate/assessments/{id}/confirm|reject); Covenant tracking waiver/extension checker decision (tracking.decide/actions — existing API, no UI before); Charge-posture read on MOE Perfection title-search step

**Scope:**

CAD · DOCUMENTATION.
- PageHeader context='deal' with dealFilter approved. The active deal's case auto-selects, fixing the dropped deep link (12-15; DealWorkspace:94). Tabs 'This deal | CAD inbox' (inbox as DataTable).
- OpenCase raw select → deal picker defaulting to ctx.ref (74, 86-90).
- Failed view → AsyncState, no crash (104-106).
- Comply: the evidence ref is a required field, or picked from documents.list(ref); never 'DMS-1' (130).
- Trigger limit release: explicit checkboxes processingFeeAmortised / lienMarked / cashMarginCaptured that the human ticks, plus a required comment and a confirm; never auto-true or 'all set' (172-174).
- Deviation approve: optional note, not 'ok' (158). Deviation REJECT is added with a reason (157-159). GateButton raiser ≠ approver and L1 ≠ L2 (111).
- HumanBadge on the approval and release cards (145-182). DeterministicBadge on the master-derived checklist (118-142). .gate → Notice. statusTone (125, 155). Button sm. window.prompt → useConfirm (133).
- Links: applicationRef → workspace; 'see Monitoring · MER' → NavLink (178); Limits after release.
- NEW P0 CadDocVerification.tsx:
  - per-item 'Verify document' (cad.verifyDoc) opens a wide Modal: verdict StatusChip + confidence Progress; claimed vs specimen signatory; findings; missing fields; extracted fields as KeyValue; source excerpt in pre
  - ProvenanceBadge(llmDrafted); GovFlow modelDrafted ai='DOCUMENT CHECKED' human='HUMAN ACCEPTS'
  - Accept/Reject with a note; 409 once decided
  - Notice: 'Accepting this finding does not mark the item COMPLIED — set the item status yourself'
  - no SoD claimed (none server-side)
  - per-case verification history

MOE PERFECTION.
- PageHeader context='deal' + Tabs 'This deal | All cases'. The NewCase application defaults to ctx.ref (15, 72). Failed view → AsyncState (114-116).
- Evidence is a required field, not 'DMS-PERF' (142). The declared role is a Select over ctx.roles (141, 146).
- Subject type: Select with Counterparty/Facility/Collateral labels; the subject ref picker lists the deal's collaterals (84-93).
- .perf-gate → Notice (121). Vendor raw select → Select (151-161). statusTone (136). Waiver prompt → useConfirm (145).
- Links: applicationRef → workspace; vendorQueryRef → home {focus query:}; CAD.
- NEW P0: ChargePostureChip on the title-search step, linking to the Collateral Journey holding.

DOC GENERATION.
- PageHeader context='deal' (62-66, 224-227).
- DRAFT purple → StatusChip (54-58, 290, 315). DeterministicBadge 'TEMPLATE · DETERMINISTIC' replaces the hand-built det Badge (319).
- Per-clause ProvenanceBadge where source contains llm-polished (373-375). HumanBadge on Confirm and the 'Confirmed by' column. Locked docs get StatusChip CONFIRMED + HumanBadge 'CONFIRM-LOCKED'.
- .helix-doc-preview → DocumentFrame (459). Clause edit via inline RichText (142). Remove, confirm and withdraw → useConfirm (154, 165, 201, 206). Errors (65-83). Inline selected row → is-selected (286). Generator ≠ confirmer GateButton.
- Links: Document Execution, Doc Versions, Document Compare. Honours useFocus('doc') (the Committee sanction letter).

DOC VERSIONS.
- PageHeader context='deal' (181-212). GovFlow AI lane (186-190) → lane='deterministic'.
- Loading and error states (74-91, 145-153, 276-281).
- Links: the Doc Generation confirm-lock (24-25, 246-250); Notifications for NOT_ENQUEUED/FAILED (525-527).
- SnapshotPane #fff → DocumentFrame (50-60). tone() → statusTone (42-47). Row buttons subtle sm (305, 354-357). Jurisdiction → Select (449-455). Chain lock state → StatusChip UNLOCKED/CONFIRMED (301).

DOCUMENT EXECUTION.
- PageHeader context='deal'. Packages listed in the body; no second nested picker (90-130).
- SENT purple → statusTone (55-59, 204). Failed view → AsyncState (227-228). Literal '&nbsp;' fixed (140).
- Unchanged 'SOURCE DOCUMENT · UNCHANGED' (117-120). Labels 'Mark document signed' / 'Record signatory signature' (266, 305). Canonical HumanBadge.
- Raw inputs, selects and buttons → Field/Select/Button sm (304-305, 344-352). Prompts → useConfirm (272, 276).
- Links: docRef → docgen {focus doc:} (244); 'Generate documents first' → NavLink (191-192); forward to CAD and Disbursement on completion.

COVENANTS.
- PageHeader context='deal' (63-80).
- Extraction and assessment rows get ProvenanceBadge via provenanceFromActor(extractedBy/assessedBy); no hard-coded deterministic lane (66, 269, 284-302, 322-339). Extraction DRAFT → StatusChip (292).
- Covenant intelligence gated by useAiCapability('covenant-intel') (241-349).
- Errors via AsyncState (38-40, 175, 243-244). Library suggestions without a rating → Notice 'Rate the deal first' + NavLink; no silent 'BBB' (53).
- Testing gets DeterministicBadge (141-157). Breach banner → NavLink exceptions/monitoring (96-102). Reasons and dates via useConfirm + DatePicker, never 'extension'/'rejected' (218-224, 298).
- StatusChip casing (150, 336). Severity MINOR/MAJOR/CRITICAL (21). GradeBadge (77). Button sm and .hr (216-307). NavLink spreading when there is no confirmed spread.
- Honours useFocus('schedule'|'assessment').
- CovenantTracking.tsx is the single tracking component:
  - schedule DataTable + raise waiver/extension
  - NEW (audit HIGH, existing API): per-schedule actions expander from tracking.actions; Approve/Reject via tracking.decide; GateButton requester ≠ decider; HumanBadge 'MAKER-CHECKER'
- NEW P1 certificate assessment review:
  - status column + Confirm/Reject (decision.certConfirm/certReject) with a note under HumanBadge; 409 once decided
  - the disagreement alert scrolls to its row
  - recompute gets DeterministicBadge; the covenant test of record gets Unchanged

DISBURSEMENT · CPs.
- PageHeader context='deal' with dealFilter approved; the deep link now lands (233-235, 519-531). Facility Select stays in the body.
- Local InlinePanel/TextForm/AmountForm/RequestDrawForm/AmendForm/RecordRepaymentForm (43-230) → useConfirm field dialogs or .form-grid forms, keeping their validation.
- .label → KeyValue (550-558). The rgba blocker box → Notice warn, each blocker linked to its CP row or CAD item (565-574).
- Fabricated milestone percentages and the LIE_CERTIFIED var(--ai) → StatusChip only (631-636). The non-mandatory 'advisory' chip → StatusChip OPTIONAL (426).
- Amounts in the facility currency (833-836, 871-872). The repayment maker is shown next to the checker (880-882). Stat tone tokens (977, 983). Raw select → Select (803-807). The non-wrapping flex row → .form-grid (801).
- User-entered purpose and narrative; never 'drawdown', 'via UI' or 'ui authorise' (339, 346). After release, NavLink to the Limits ledger (354).
- NEW P1 CP register governance:
  - '+ Add condition' (cps.add): code, title, description, mandatory toggle default ON, targetDays
  - badges for mandatory, editable, TEMPLATE/CUSTOM source and populateMode; rows grouped by screen/section
  - Amend: locked with 'non-editable per CP_MASTER' when editable=false
  - Withdraw: reason; GateButton disabled for mandatory, non-editable or author rows, with the reason
  - Reject: reason
  - 'Why this register?' Modal from cps.config (resolution trace)
  - Nudge (cps.nudge)

DRAWING POWER.
- PageHeader context='deal'. ctx.actor replaces the hard-coded 'credit.ops' (53).
- Choosing a facility quotes sanctioned and outstanding from limit-service, read-only, with DeterministicBadge 'QUOTED FROM LIMITS'. Unchanged applies only to those quoted values; inputs are no longer prefilled with demo figures (22-27, 75-78, 88, 115).
- Currency from the facility (51). Local Toast, .stack and .statgrid removed (30, 65-66, 113). History .num (157-160). StatusChip SHORTFALL/WITHIN_DP (104, 161).
- Shortfall → NavLink exceptions/disbursement.

**Acceptance:**

1. Build, strict lint on owned files, and the sweep for cad, perfection, docgen, docversions, execution, covenants, disbursement, drawingpower all pass at both widths.
2. Deal Workspace → CAD and → Disbursement land on the active deal's case or facility.
3. CAD limit release cannot be submitted until the three checks are ticked and a comment typed. No request body contains 'DMS-1', 'DMS-PERF', 'all set', 'ok', 'ui authorise', 'via UI', 'extension' or 'rejected'.
4. CAD and Perfection with a failing view endpoint show ErrorState, not a crash.
5. CAD doc verification shows ProvenanceBadge per llmDrafted, and Accept does not change the item status.
6. Covenants: a waiver request raised by A can be approved by B from the schedule row and is disabled for A. A certificate assessment can be confirmed or rejected and its status is shown. On provider=none no extraction row shows AI.
7. Disbursement: add, amend, withdraw and reject conditions work, and withdraw on a mandatory CP is disabled with its reason. Milestones show no percentages.
8. Drawing Power: requests carry ctx.actor, and Unchanged appears only on values fetched from limit-service.
9. No DRAFT chip is purple on any owned page.

### limits-monitoring

**Owns:** `frontend/src/pages/Limits.tsx`, `frontend/src/pages/IcrCountryReview.tsx`, `frontend/src/pages/Monitoring.tsx`, `frontend/src/pages/Srm.tsx`, `frontend/src/pages/MonitoringArtifacts.tsx`, `frontend/src/pages/Escrow.tsx`, `frontend/src/pages/GlobalCashflow.tsx`, `frontend/src/pages/Exceptions.tsx`, `frontend/src/pages/LimitsCountryFi.tsx`, `frontend/src/pages/RatingReviewQueue.tsx`

**Backend surfaces given a screen:** Rating validity review queue + SYSTEM sweep (/risk/api/rating-review, /rating-review/sweep) — Exceptions 'Rating reviews' tab; Country limits, department limits and FI-transaction maker-checker (existing limits.countries/countryView/upsertCountry/upsertDept/pendingFi/submitFi/decideFi — no UI before)

**Scope:**

LIMITS.
- PageHeader context='counterparty'. The CIF defaults from the active deal's counterparty (13-17; the sweep showed '— select —' with a deal active).
- DeterministicBadge 'OF RECORD' on the tree, ledger and EOD figures (43-303). Fungibility and interchangeable Badge kind ai → Badge info (253, 284).
- UTILISE/RELEASE: useConfirm with an amount and a CodeSelect CURRENCY defaulting to the node currency; never an INR literal (312-316, HIGH).
- Freeze: the reason is a field, not 'manual' (331). FX refresh prompts → dialog (96-99). Build-from-deal raw select → deal picker (233).
- .rowlink.active → is-selected (148). Button sm (323, 336). Money in tree.baseCurrency (247, 269-271). TableScroll on variances (198). 'Line' column shows the code/reference (24). Tree reference → SubjectLink.
- Links: Disbursement, ICR.
- NEW (audit HIGH, existing API) LimitsCountryFi.tsx, as Tabs Tree | Country limits | Department limits | FI transactions:
  - country view: limits.countries/countryView; upsertCountry with confirm
  - department upsert
  - FI transactions pending: submitFi, then decideFi GateButton submitter ≠ decider under HumanBadge 'MAKER-CHECKER'
  - honours useFocus('country') (CommandPalette country search) and tab:fi

COUNTRY ICR REVIEW.
- PageHeader with a labelled record picker 'Country review' (57-66). The gov-banner below the picker is removed (75-89).
- GovSplit advisoryLane='deterministic', since the narrative is engine-assembled; this matches the GovFlow (423-461). 'ADVISORY ONLY' → 'DETERMINISTIC · ADVISORY' (449).
- GradeBadge and the term 'Weakest grade' (381-382, 458).
- FI rows: SubjectLink to deal and counterparty (274). An unconfirmed rating → NavLink risklab with the deal (297). Country limit → NavLink limits {focus country:} (401-404). Committee routing → NavLink committee (558, 563).
- Hand-rolled tiles → Stat/StatGrid (108-110, 362-384). Warnings → Notice (100-409). Free-text dates → DatePicker; jurisdiction → Select (182, 185, 525).
- Renewal draft: TableScroll + 100%-width inputs; no ~700px fixed widths (488-536). ReviewDetail fragment → grid (355-608). money() → fmt.money (38).

MONITORING · MER.
- PageHeader context='deal' + Tabs 'This deal | Whole book' (28, 57-60).
- SUBMITTED kind ai → statusTone (20, 87). Criticality HIGH maps to warn per the vocabulary (13).
- Verify and waive: GateButtons verifier ≠ submitter and waiver ≠ owner, + HumanBadge (128-151). The owner defaults to ctx.actor, not 'rm.user' (103, 119).
- Errors rendered (26-30, 68-69). Rows: SubjectLink to deal and CAD case, plus Customer-360 (66-95). Empty state → NavLink cad.
- Prompts → useConfirm with a DMS ref field and a waiver reason (143, 148). Raw select → Select (115).
- Links: SRM, Exceptions. Honours useFocus('item').

SRM · RENEWALS.
- PageHeader with a labelled record picker.
- NavLink notings {focus noting:<linkedRef>} and Monitoring (202-206). Subject labels via subjectTypeLabel (120); the subject defaults from ctx.
- Checkbox writes disable while saving (179-181). table.kv → KeyValue (159-168). Raw select → Select (119). kind primary removed (54).

MONITORING ARTIFACTS.
- PageHeader. Subject from context (deal → counterparty/facility/exposure picker), not free text (161-169).
- Local Toast double removed (72-78, 150). .stack (149). Review/approve/authorize GateButton ≠ owner (111-125). 'advisory records' → 'governed records' (175).
- Detail shown beside the list or in a drawer, scrolled into view (189). SubjectLink (137, 203). confirm() → useConfirm (107, 122). 'Authorize' (122-123, 234). .hr for the separator; var(--border) removed (240). Master fetch errors (31-32). Raw select → Select.

ESCROW MONITORING.
- PageHeader with an account record picker filtered by ctx. Local Toast, .stack and .statgrid removed (22, 132-133, 170). Errors (24-27, 163).
- 'RAG' → 'Budget variance band' (136, 203). .num money (191-195, 263). Subject links: deal, Customer-360, Disbursement (141, 155).
- Separate busy state per form (49). Amount validation via Field error. Currency and budget category via CodeSelect (157-158, 211-212, 229). Re-version via useConfirm (82). Remove the duplicate Overall RAG (168/173).

GLOBAL CASH-FLOW.
- PageHeader with a group picker as context; default from the active counterparty's group (78-81).
- One lane statement: DETERMINISTIC · CONSOLIDATED. Remove the 'Advisory consolidation' contradiction (76, 90, 123).
- DSCR tones from the response or pack, else neutral with the basis labelled (13-18). Local Toast, .stack and .statgrid removed (71-72, 93).
- The latest run auto-opens on group select. Consolidate via useAction confirm ('creates a new run') (33-46, 86).
- Member rows: SubjectLink to deal, Spreading, Customer-360; NavLink groups (115-121). Errors (26-30). .clickable → DataTable onRowClick (134). .num. Copy 'Members skipped (no confirmed spread)' (109).

EXCEPTIONS · TICKLERS.
- PageHeader context='deal' (optional) + Tabs This deal | Whole book | Ticklers | Rating reviews. The free-text subject filter goes (126-131).
- Every rollup row is a SubjectLink to its resolving screen (102-116, 149-155; HIGH).
- Resolve: GateButton resolver ≠ owner (95-96, 211-216). sevKind → statusTone; LOW priority is neutral (14-20, 196). Local Toast, .stack and .statgrid removed (119-120, 137).
- Errors (32-33, 136). Rollup status StatusChip (115). Owner/assignee default ctx.actor. Raw select → Select (167). Description field placement (164-175, 207). EWS rows: severity DeterministicBadge, prose NOT STATED (113-114).
- NEW P0 RatingReviewQueue.tsx ('Rating reviews' tab, book level):
  - ratingReview.list({status}) DataTable: ref SubjectLink risklab {tab:rating}, obligor, grade snapshot GradeBadge + Unchanged, due fmt.date, rung StatusChip, exception history
  - configured=false shown as 'NOT CONFIGURED · SKIPPED'
  - 'Run sweep (as of)' header action: DatePicker asOf, useAction confirm, shows returned counts
  - rating reviews also appear as a rollup source

**Acceptance:**

1. Build, strict lint on owned files, and the sweep for limits, icrcountry, monitoring, srm, monitoringartifacts, escrow, globalcashflow, exceptions all pass at both widths; the ICR renewal table does not overflow at 390.
2. Limits opened with a deal shows that deal's counterparty tree. UTILISE on a USD node posts USD. A CommandPalette country search lands on the Country limits tab with the country selected. An FI transaction submitted by A cannot be decided by A.
3. ICR shows no AI chip on the engine narrative.
4. Monitoring: verify is disabled for the submitter, and SUBMITTED is not purple.
5. Every Exceptions rollup row opens the resolving screen.
6. The rating-review sweep runs only after confirmation and shows counts.
7. No owned page mounts its own Toast.

### reports-workflow

**Owns:** `frontend/src/pages/RatingTransitions.tsx`, `frontend/src/pages/RarocRollup.tsx`, `frontend/src/pages/ReportBuilder.tsx`, `frontend/src/pages/TatReports.tsx`, `frontend/src/pages/Exports.tsx`, `frontend/src/pages/WorkflowTracker.tsx`, `frontend/src/pages/Casework.tsx`

**Backend surfaces given a screen:** Workflow governed transitions: send-back, withdraw, record stage outcome, SLA sweep, auto-movement sweep (/workflow/api/workflow/instances/{ref}/send-back|withdraw|stages/{key}/record, /sla-sweep, /auto-movement/sweep)

**Scope:**

RATING TRANSITIONS.
- PageHeader (book). Jurisdiction, segment and measure pickers in the context slot (127-184).
- Matrix cells and 'Largest migrations' drill to Exposures {filter grade:<g>} and to the deal (241-254, 284-294).
- The matrix stays a raw table under allow raw-table (matrix) inside TableScroll. Footnote → Notice (346-351). Population table gets a header row (300-339).

RAROC ROLL-UPS.
- PageHeader. Scope pickers (deal / counterparty / group) default from ctx; no free text (178-204).
- Glossary terms 'RAROC · at origination / granular / actual' (267, 289-290, 311-313, 357-360, 409-413).
- Ladder rows → SubjectLink to group, Customer-360, deal and Company Rating (369-436). bps sign via .up/.down (61-63).
- Unchanged 'LEVELS RECONCILE' → StatusChip RECONCILES/DOES_NOT_RECONCILE (234). The tree table stays raw under allow inside TableScroll (280, 348, 374).
- .cmdk-btn toggles → Button sm subtle (373-383). Footnote → Notice (561-566).

AD-HOC REPORTS.
- PageHeader; the banner goes (310-319). GovFlow lane='human' ai='ANALYST DEFINES' human='CHECKER APPROVES DEFINITION' (317).
- Result → DataTable with sort and CSV, measures right-aligned (616-641).
- Save → NavLink masters {focus type:REPORT_DEFINITION} for the pending approval (145-156).
- A datasets error is distinct from 'No datasets registered' (77, 95, 293-295).
- select/input classes → Select/Field (339-600). kind primary removed. Palette uses .form-grid, which with the foundation CSS fixes the 406px phone overflow. Honours useFocus('definition').

TAT · OPERATIONS REPORTS.
- PageHeader. Queue, task-type and assignee rows drill into Casework {focus queue:/task:} (157, 164, 185-197).
- Service picker uses humanised labels (16-18, 209-211). Pass ctx.actor for report-run consistency.
- tat-statgrid and tat-filters → StatGrid/.form-grid (108, 130, 252). Channel table → TableScroll (227-246).

DOWNSTREAM EXPORTS.
- PageHeader; the Card with an empty body goes (248-261).
- FINANCE_GL kind ai → Badge info per destination (32-38, 237). DeterministicBadge 'OF RECORD · OUTBOUND' on batches and records.
- Copy lists CRILC (2, 208, 250). gradeBadgeKind → GradeBadge; stage tone duplicates → statusTone (40-59).
- Record tables → DataTable (75-205). Generate actions in the header with copy 'returns the existing batch for the same as-of day'; no confirm needed (252-257).
- Obligor rows → SubjectLink. NavLink Integration Hub. Honours useFocus('batch').

WORKFLOW TRACKER.
- PageHeader context='deal': instances are per deal; no auto-select of the first instance; the picker no longer shows bare refs (66-68, 131-136, 154-166). Banner GovFlow 'AI · STAGES ADVISORY' goes (140-152).
- StageChip AiBadge for aiAllowed (39-43) → neutral Badge 'AI PERMITTED · <autonomy>'. HumanBadge on humanGate stages.
- View error → AsyncState (74, 201-205). SLA breach rows select the instance (ctx.setDeal) and link to workspace and casework (207-225).
- Block success no longer toasts as an error (111). StatusBadge → statusTone; SKIPPED neutral (13-22). StageChip → Panel (32). Prompt → useConfirm (105). Raw table → DataTable minimal (211).
- NEW P1 transitions:
  - stage-row 'Send back to…': stage Select + required note; warn Notice 'the open approval round will be superseded' via CommitteeGateChip
  - 'Withdraw case': confirm + note
  - 'Record stage outcome' (workflow.record) where the stage expects one
  - ops-only header actions 'Run SLA sweep' / 'Run auto-movement sweep', shown when ctx.roles include ADMIN/OPS, with returned counts
  - actorType HUMAN; honours useFocus('stage')

DELEGATION · CASEWORK.
- PageHeader. Segmented control → Tabs (146-155). actorType chips → ActorTypeChip; AI is no longer amber warn (51-57, 452).
- Task subject → SubjectLink via routeFor(subjectType/taskType) (74-99, 311-314). cols-2 → list + full-width detail (195).
- DeterministicBadge 'TASK MIRROR' → Badge info (143). Stat tones as tokens (430). window.confirm → useConfirm (412). kv spans → KeyValue (316-340). .cmdk-btn queue chips → Tabs/Badge (187).
- Raw buttons → Button (404-417). SoD GateButtons where the predicate is known. Fix the stray checkbox layout from the sweep.
- Links: TAT reports, Workflow Tracker. Honours useFocus('task'|'queue').

**Acceptance:**

1. Build, strict lint on owned files, and the sweep for ratingtransitions, rarocrollup, reportbuilder, tatreports, exports, workflowtracker, casework all pass at both widths; Report Builder has no 406px overflow at 390.
2. Workflow Tracker shows no AiBadge on any stage. Send back requires a note and warns when a committee round is open. Withdraw requires confirmation. SLA rows open the instance.
3. Exports: FINANCE_GL is not purple, and CRILC is named in the copy.
4. A matrix cell click on Rating Transitions opens Exposures filtered by grade without changing ctx.ref.
5. Casework: AI timeline rows use the AI lane colour, and a task row opens its subject screen.

### config-policy

**Owns:** `frontend/src/pages/RulePacks.tsx`, `frontend/src/pages/PdCalibrationImport.tsx`, `frontend/src/pages/CalibrationPreview.tsx`, `frontend/src/pages/Masters.tsx`, `frontend/src/pages/BorrowerProfilePolicy.tsx`, `frontend/src/pages/ApprovalRules.tsx`, `frontend/src/config-forms.tsx`, `frontend/src/pages/CpMasterEditor.tsx`

**Backend surfaces given a screen:** CP configuration authoring + checker findings review + resolved-screen preview (/config/api/cp-config/analyse|review/{id}|screens/{facilityType}); Master-data coverage for new governed policy masters + all-types pending queue (/config/api/masters/*)

**Scope:**

CONSTRAINTS:
- Keep the config-forms exports JsonDiff, NumberInput, PayloadView, PayloadEditor and RationaleBox signature-compatible; Model Builder and Formula Builder (another unit) import them.
- Keep CalibrationChip({rating, compact}), calibrationLabel and openCalibrationPreview exports unchanged; DealWorkspace and RiskLab import them.
- BorrowerProfilePolicy keeps importing PROFILE_POLICY_FIELDS and PROFILE_TAB_DEFS from Counterparties without changes.

JURISDICTIONS & RULE PACKS.
- PageHeader (40-48). Jurisdiction Select in the context slot, defaulting to the first configured jurisdiction, not 'IN-RBI' (15, 42-46). Pack-type toggles → Tabs (108-112).
- Dual sign-off card: HumanBadge 'DUAL SIGN-OFF'. Pack payload gets DeterministicBadge 'OF RECORD' (50-52, 106, 130).
- Sign-off buttons → GateButton (the author and a repeat signer are blocked, with reasons) + useConfirm on the activating second signature ('activates vN+1, supersedes vN') + busy (23-25, 70-73).
- Drafts DataTable with a 'Proposed by' column (51, 58). Errors rendered (20, 29, 34, 133). Validation via Field error slots (170-173). Status via StatusChip (119). Form/Raw toggle → Tabs (328-331).
- Links: WORKFLOW_DEFINITION → Workflow Tracker; DOA_MATRIX → Approval Rules; pack history → Audit Trail {focus subject:RULE_PACK:<id>}; RATING_PD_MAP drafts → Calibration Impact Preview.

PD CALIBRATION IMPORT (Auto-scoring as a CPS module).
- ModuleStatus module='Auto-scoring' from status.available. Offline Notice: 'the hand-authored RATING_PD_MAP remains in force (offline fallback)'; hand-authored packs created after an import get FallbackBadge.
- CALLOUT inline style → Notice (22-24). Inline-coloured error → ErrorState (124). Issues list colour → Notice warn (230).
- Hand-built gov-split → GovSplit advisoryLane='human' advisoryLabel 'Auto-scoring r<rev> · authored · inactive', right pane the active pack with Unchanged (254-266).
- ImpactPreviewModal's raw JSON pre (331-338) → render CalibrationPreviewPanel.

CALIBRATION IMPACT PREVIEW.
- PageHeader with jurisdiction and version pickers in the context slot (243-266). .grid2 → grid cols-2.
- className='table' → DataTable minimal or TableScroll, with .num and a 3-dp PD header note. Error .gate → ErrorState. EmptyState inside a Card. toLocaleString → fmt.num.
- Links: back to Rule Packs; Audit for the recorded preview.

MASTER DATA.
- PageHeader with the type picker in the context slot and a pending count StatusChip in status.
- Add the missing types under the right TYPE_FAMILY (21-57, 74-102): CP_MASTER, RATING_VALIDITY_POLICY, EXTERNAL_RATING_EQUIVALENCE, EXTERNAL_RATING_POLICY, FACILITY_TYPE_REGISTRY, PROJECTION_SCENARIO_SET, RELEND_POLICY, ROLE_WORKSPACE, FIELD_ACCESS, USER_HIERARCHY, RATING_MODIFIER_POLICY, VENDOR_MASTER, NOTING_TYPE, MONITORING_ARTIFACT_TYPE, ANNEXURE_TYPE, SRM_CHECKLIST, VALIDATION_PARAMETER, CREDIT_POLICY, RATING_REFERENCE_TYPE. Verify each against config seeds. Regroup ACTION_ROLE/ASSIGNMENT_POOL → RBAC, RISK_FLAG → Screening, PROPOSAL_FORMAT → CAM.
- Types with dedicated screens (MODEL_DEFINITION, FINANCIAL_TEMPLATE, SCORING_APPROVAL_POLICY, BORROWER_PROFILE_POLICY, AI_GOVERNANCE, REPORT_DEFINITION, EMAIL_TEMPLATE→Notifications preview) list a 'Managed on <screen> →' NavLink (routeForMaster) instead of the dead-end copy (186-192, 247).
- Pending queue: an 'All types' view (masters.pending()) independent of the selector, built on PendingApprovals with payload diff vs active and rationale (243-284). Approve with confirm; reject with a required reason; SoD reason visible on both (265-274).
- SearchBox, PagerBar and useSearchPaginate → DataTable (142-146, 214-251). Errors (126-127, 215-216). Field-error validation (315-317). Inline mini buttons → Button sm. gridColumn span 2 → .form-grid, fixing the phone overflow (173). Honours useFocus('type'|'record').
- NEW P1 CP_MASTER authoring (CpMasterEditor.tsx):
  - structured screen → section → item editor (item: code, title, mandatory, editable, populateMode, targetDays)
  - live 'Analyse' panel (cpConfig.analyse): tallies + findings by severity StatusChip
  - pending CP_MASTER rows expand to the checker findings view (cpConfig.review); Approve disabled when approvable=false or the actor is the maker
  - 'Preview resolved screens' by facilityType × counterpartyType (cpConfig.screens)
- NEW P1 form specs in config-forms.tsx: RATING_VALIDITY_POLICY rules, EXTERNAL_RATING_EQUIVALENCE ladder, EXTERNAL_RATING_POLICY, RELEND_POLICY categories, PROJECTION_SCENARIO_SET deltas. Other types keep the raw editor.

BORROWER PROFILE POLICY.
- PageHeader (158-173). The 'Open Master Data' dead end becomes a NavLink to the now-selectable type, or is removed (19, 220-221).
- PendingApprovals with a diff vs active + rationale (224-251). RationaleBox required when superseding (272-274).
- List errors are no longer masked as 'no policies' (40-41, 184). Make 'hidden wins' true in code, or fix the copy (60-68, 258).
- Raw badge span and inline prov-chip colours → Badge/StatusChip (288, 341, 370, 373). 'Propose policy (maker-checker)' → 'Submit for approval'. Link to Counterparties {focus tab:profile}.

APPROVAL RULES.
- PageHeader (402-424). 'Seed one via Master Data' → NavLink masters {focus type:SCORING_APPROVAL_POLICY} (429-430).
- PendingApprovals with the PENDING payload diffed against active; no longer draft vs active (462-466, 480-509). Every record, including jurisdiction overrides, is reachable via a record picker (325-332).
- Reject: confirm + required reason; SoD reason visible (499-501). RationaleBox (295). Simulate error → ErrorState (457-460).
- Grade ladder, authorities and ₹ (23-27, 35-36, 266) → read from the rating scale / decision.doaLadder and the jurisdiction currency, falling back to a labelled default. Term 'Grade of record'.
- Links: Decision Cockpit, Rating Modifiers.

**Acceptance:**

1. Build, strict lint on owned files, and the sweep for rulepacks, calibrationpreview, masters, borrowerprofilepolicy, approvalrules all pass at both widths.
2. The browser-smoke policy-editor check (Mandatory/Hidden grid) still passes.
3. Masters: every type listed in scope is selectable, or links to its dedicated screen. The All-types pending view approves a pending CP_MASTER or AI_GOVERNANCE record without changing the selector. Approve and reject are disabled for the maker with a visible reason.
4. CP_MASTER: Analyse shows findings, and Approve is disabled when approvable=false.
5. Rule Packs: the second sign-off asks for confirmation naming the version it supersedes, and the author cannot sign.
6. PD import shows the Auto-scoring ModuleStatus chip and no AI chip. Its impact preview renders as tables, not JSON.
7. Approval Rules: the checker sees the pending payload diff.
8. Model Builder and Formula Builder still compile against config-forms.

### config-platform

**Owns:** `frontend/src/pages/ModelBuilder.tsx`, `frontend/src/pages/FormulaBuilder.tsx`, `frontend/src/pages/Governance.tsx`, `frontend/src/pages/LlmConfig.tsx`, `frontend/src/pages/LlmUsage.tsx`, `frontend/src/pages/IntegrationHub.tsx`, `frontend/src/pages/Notifications.tsx`, `frontend/src/pages/AuditLog.tsx`

**Backend surfaces given a screen:** Integration Hub connector rows + mode for inbound mail, collateral registry and market-data feeds (/origination/api/inbound-mail/mode, /collateral-registry/mode, /market-data/mode)

**Scope:**

MODEL BUILDER.
- PageHeader; the strong-text banner goes (948-961). Unchanged misuse 'GATE · WOULD ACCEPT' / 'LIVE' → StatusChip (731, 1000). 'questions' → 'Parameters' (297-300, 644, 950).
- Pending lane with component diff → PendingApprovals: Approve GateButton pre-disabled for the maker, busy, confirm; reject reason required (1067-1094).
- Advisory-prompt field gets AiBadge with allow ai-badge 'configures the recommender prompt' (12-15, 359).
- Links: Rating Questionnaire, Risk Lab Model tab, Master Data (946-1198).
- className='table' → DataTable minimal or TableScroll (543, 583, 700, 970, 1032, 1146). The 8-column repository table moves into TableScroll, removing the 1515px desktop overflow.
- Form/Raw → Tabs (1104-1112). Resolve-tester defaults → Select of jurisdictions and CodeSelect SEGMENT, not IN-RBI/MID_CORPORATE (772, 1052-1056). Field-error validation (903-905). Hard-coded mono and inline styles reduced.

FORMULA BUILDER.
- PageHeader; banner removed (1001-1013). GovFlow lane='human' ai='ANALYST AUTHORS FORMULA' human='CHECKER APPROVES' (1010-1011).
- Checker no longer approves blind: PendingApprovals with payload, rationale and diff vs active; maker pre-disable (1047-1069).
- Links: Financial Spreading for the dry-run deal; Master Data FINANCIAL_TEMPLATE; Workspace (1090-1092). Rationale rule unified: required on supersede (1305-1306).
- window.confirm → useConfirm (980, 1059). className='table' and unwrapped tables → DataTable minimal or TableScroll (608-1284).
- Dry-run deal Select → picker defaulting to ctx.ref (778, 1076-1081). Field-error validation (976-978). RowCtrls kept, with classes.

AI GOVERNANCE.
- PageHeader with lanes human; banner removed (74-86). Stale 'switch actor' copy → GateButton reasons (37, 98). AiBadge scope label → Badge info 'SCOPE · DEFAULT' (147).
- After approve, call ctx.refreshAi() so nav and screens follow immediately (59).
- Capability rows show a pending-proposal StatusChip and block duplicate proposals (177-189). Proposing a disable uses useConfirm.
- Pending lane → PendingApprovals (96-143), inside TableScroll (100). Developer copy → user copy, with detail behind the header InfoDot (199-222).
- Each capability links to the screens it gates (registry aiCapability) and to LLM Configuration and LLM Usage. Honours useFocus('capability').

LLM CONFIGURATION.
- PageHeader; banner removed (119-134).
- DeterministicBadge 'PROVIDER ACTIVE' → Badge warn 'MODEL PROVIDER · <name> · ACTIVE'. provider none → DeterministicBadge 'PROVIDER NONE · FULLY DETERMINISTIC' (144).
- TLS 'INSECURE (dev-only)' → StatusChip INSECURE (bad) (235).
- Save via useConfirm with a diff summary; a none → live switch is called out explicitly (105-107, 269). The header no longer claims it 'mirrors the AI-Governance screen' (8); a second-human gate is deferred.
- Override key free text → Select of governance capability keys (192, 202-205). Links: AI Governance, LLM Usage. Override rows → .form-grid (200-212). Empty Card removed (262).

LLM USAGE.
- PageHeader. The AiBadge 'PER-AGENT USAGE' goes (52).
- One provenance chip per row: tokens > 0 → ProvenanceBadge(true) 'MODEL CALLED', else (false) 'NO MODEL CALLED' (77, 126).
- Recent calls → DataTable with search, CSV and a cap note (27, 101-131). Subject → SubjectLink; capability → NavLink governance. 'agent' → 'capability'. Loading rows (54-87).

INTEGRATION HUB.
- PageHeader. Remove the four export generate buttons: Downstream Exports is the only place to mint, which resolves the 'READ-ONLY CONSOLE' contradiction (246, 307-314).
- FINANCE_GL kind ai → Badge info (129-135, 213). The 'inspectable on the Downstream Exports screen' text → NavLink (329).
- Connector cards link to Source Feeds and Counterparties screening (268-300). Event rows → SubjectLink + NavLink audit (341-352). .ih-mode → SimChip (287). ActorTypeChip (231). Stream copy includes origination (338).
- NEW connector rows (P0/P1): INBOUND_MAIL (inboundMail.mode(): LIVE/SIMULATED + mailbox; contentIsData note), COLLATERAL_REGISTRY (collateralRegistry.mode()), MARKET_DATA (marketData.mode()), each with SimChip when SIMULATED. The origination audit fan-out includes INBOUND_MAIL_*, COLLATERAL_REGISTRY_* and MARKET_DATA_* event types; today it is narrowed to MARKET_DATA.

NOTIFICATIONS.
- PageHeader. renderedBody via DocumentFrame (sandboxed); no dangerouslySetInnerHTML (134, XSS).
- REJECTED kind err → StatusChip (76). Raw approve/reject → Buttons with busy + useConfirm (154-155).
- Subject → SubjectLink; templateKey → NavLink masters {focus type:EMAIL_TEMPLATE} (60-63).
- .stack root → grid (101). Service toggle → Tabs (106-108). Status options from data (113). Detail in a Modal (129). Service order matches Audit. 'Acting as' removed (158). Honours useFocus('message').

AUDIT TRAIL.
- PageHeader. Actor-type toggle → Tabs, so the selected state is visible (106-108). Service toggle → Tabs (74-76).
- Seeds the subject from ctx.ref and honours useFocus('subject') ('subject:<type>:<id>'), so deal pages can link 'Audit trail for this deal' (10-14). Rows → SubjectLink (122-130).
- Placeholders HLX-2026-… (88, 115). Subject mode states that it clears the server filters (42-45). ActorTypeChip legend replaces DeterministicBadge 'SYSTEM' (70-71). Copy 'all nine services' fixed.

**Acceptance:**

1. Build, strict lint on owned files, and the sweep for modelbuilder, formulabuilder, governance, llmconfig, llmusage, integrationhub, notifications, audit all pass at both widths, with no desktop overflow on Model Builder.
2. Formula Builder: the checker sees the payload diff and rationale before Approve, which is disabled for the maker.
3. After an AI Governance approval disables a capability, its nav item disappears without a reload.
4. LLM Config: no DeterministicBadge on provider-active, and saving a none → live switch asks for confirmation.
5. Integration Hub has no export generate buttons and shows the INBOUND_MAIL, COLLATERAL_REGISTRY and MARKET_DATA rows with mode chips.
6. Notifications renders bodies only in a sandboxed iframe (no dangerouslySetInnerHTML in the file).
7. Audit: the selected actor-type tab is visibly selected, and #/audit?focus=subject:APPLICATION:HLX-… opens that trail.

### cpt-alignment

**Owns:** `frontend/src/pages/Cpt.tsx`

**Scope:**

Runs LAST, after the other workstream currently editing Cpt.tsx has merged. Re-read the merged Cpt.tsx before editing and preserve that workstream's changes.
- PageHeader context='counterparty'; the gov-banner text chips go (96-107).
- CounterpartyContextBar replaces the local Select that auto-picks the first obligor (36-41, 124). It follows ctx.cp, or the active deal's counterparty.
- Fix the HIGH defect: Cancel on the approval-note prompt approves (70-75). Approve and reject go through useConfirm; null means no request; reject needs a reason.
- Lanes: GovFlow modelDrafted from generatedBy (112-121). DRAFT and version status kind ai → StatusChip (137, 297). 'Catalogue whitespace (heuristic)' kind ai → Badge info + DeterministicBadge 'HEURISTIC · DETERMINISTIC' (196).
- Wallet sizing, industry & region and peer cards get lane chips: DeterministicBadge, or ProvenanceBadge where the API flags narrative (201-255).
- Vocabulary: 'Approve' → 'Confirm' (status CONFIRMED, toast 'CPT confirmed') (75, 112, 142). 'MEMBER FIGURES UNCHANGED' → 'FIGURES OF RECORD · UNCHANGED' (165). 'Latest grade' → 'Grade of record' (167).
- Rendered CPT HTML → DocumentFrame; the #fff background goes (278-285). Version table → DataTable minimal (291). Loading and error for latest and versions (151-159).
- Links: Counterparties profile; Customer-360 / Deal Workspace for applications counted in the snapshot (170-171); cross-sell whitespace → Deals {filter counterparty:, focus create}.
- Exposure Stat with mixed currencies → KeyValue per currency (172-179).

**Acceptance:**

1. Build, strict lint on Cpt.tsx, and the sweep for the cpt route pass at both widths.
2. Cancelling the confirm dialog sends no review request.
3. On provider=none, DRAFT is not purple and no AI chip appears on engine-generated content.
4. Selecting a counterparty elsewhere opens CPT on it, and the CPT renders in a sandboxed frame.
5. The other workstream's Cpt.tsx changes are preserved: git diff shows only contract-alignment edits on top of the merged version.

## Deferred (deliberately out of scope)

- Backend: CopilotAnswer exposes no llmDrafted (copilot-service Dtos.java:19-29). The UI renders 'PROVENANCE NOT STATED' on Credit Intel answers until the backend adds the flag. No page unit may change backend code.
- Backend: Annexure section provenance is not persisted (AnnexureService.java:267 only stores content). The UI shows AI only for sections drafted in the current session and NOT STATED otherwise. Persisting a per-section source needs a decision-service migration above the V97 floor, so it is a separate backend task.
- Backend: BankingAsrService.summary has no status check, so a CONFIRMED review can be redrafted server-side (BankingAsrService.java:181-197). The UI hides Redraft on CONFIRMED; the server guard (and an e2e assertion that confirmed suggestions lock) is a backend follow-up.
- Backend: CadDocAiService.decide has no maker≠checker check. The UI deliberately implies no SoD on CAD doc-verification accept/reject; adding SoD is a backend decision.
- Backend: there is no combined-proposal sign endpoint for Borrower Groups (api.ts:1412-1426). The UI drops the false 'HUMAN SIGNS' claim and links to Credit Proposal / Committee. A real group sign-off flow is out of scope.
- Backend: there is no book-level list endpoint for prior-charge findings awaiting review, or for ownership transfers awaiting the current RM. Those My Workspace ListCards are omitted; the per-deal charge posture and the counterparty-header ownership banner cover the gates. Add list endpoints later.
- Backend: LLM provider save is single-actor. A second-human gate for none→live is not built; the UI adds a confirm and corrects the copy claiming it mirrors AI Governance.
- Backend: PostureChip reports only decision-service's RBAC posture. A platform-wide aggregate is out of scope; the chip is relabelled neutrally and moved to the identity cluster.
- Backend: DocCompare cannot diff Doc Versions chain versions (it compares GeneratedDocument rows only). The label is corrected to 'Two generated documents'; chain-version compare needs backend support.
- Backend: Login personas still come from the hard-coded ACTORS list. Reading ACTOR_ROLE before authentication would need an auth-exempt listing endpoint, a security decision outside this UI workstream.
- P2 backend surfaces deliberately left out: facility-type vocabulary and reconciliation panel (/config/api/facility-types); projection-template resolve preview (only a link to Masters PROJECTION_TEMPLATE is added); co-edit publish (/api/coedit); startup schema self-check health panel (/api/schema/health); limit-tree ops (override review queue, deal-scoped freeze/unfreeze, extend, revolving re-resolve, resync); AI group identification surfaced on the Counterparty header; group exposure on Customer-360 (groups.exposureByReference). All are low priority and none blocks a human gate.
- Internal RFI workspace for issuing and answering queries: the queries API is read-only for internal users (list/get). My Workspace gets a read-only thread view, and Portal leaves the internal nav; issuing tokens from the UI needs a backend surface.
- CLAUDE.md 'Frontend: governance design system' section: agents may not edit CLAUDE.md. The foundation commits the contract to docs/UI-CONTRACT.md. The repo owner should update CLAUDE.md to name PageHeader, DealContextBar, StatusChip, AsyncState, useAction/useConfirm, GateButton, ModuleStatus/ModuleFlow/FallbackBadge, SourceBadge and DocumentFrame, and the banner allow-list (risklab, pricinglab, cockpit).
- Dead-CSS pruning: page-specific legacy classes (ipnote-note, scf-note, asr-note, ih-note, srm-note, escrow-note, noting-note, perf-gate, exec-gate, dc-hero, rolehome-hero, gb-chip, tat-statgrid, gcf-stats, …) stay in styles.css until every unit has merged. Page units cannot edit styles.css, so a short follow-up foundation pass removes rules the lint shows are unreferenced.
- Dark theme: the app has only scattered prefers-color-scheme patches and no dark token set. A full dark theme is out of scope; pages must not add dark-mode blocks.
- Pitch and demo assets: docs/demo-assets screenshots, docs/helix-pitch-demo-standalone.html and docs/demo-script.md describe the current chrome. They must be re-shot and re-bundled after the redesign merges; this is separate from the implementation units.
- Cpt.tsx is excluded from every unit except 'cpt-alignment', which runs last because another workstream is editing it now.
- Full elimination of the roughly 1,074 inline styles: units must remove every colour-bearing inline style and convert spacing/typography on the elements they touch. A complete sweep of untouched elements is deferred, tracked by the per-file inline-style counts each unit reports.

## Critic corrections (override the plan above)

1. **Gap:** (a) Hash-first routing breaks the existing browser smoke without any visible failure. browser_smoke.mjs:89,104,126 navigates by localStorage.setItem('helix.view', key) and then page.reload(). A reload keeps the URL hash, and the contract (§2.7) makes the hash override localStorage. So once the first screen writes #/dashboard, every later iteration re-renders Dashboard and the sweep still counts 31/31. The create-modal and policy-editor checks then load whichever view was last in the hash. The foundation acceptance 'npm run e2e:browser passes' would therefore be a false pass.

   **Correction:** Add to the foundation scope (browser_smoke.mjs, ui_contract_sweep.mjs): navigate with page.goto(`${BASE}#/${key}`) and wait for '.page-header h1' to equal the registry label, instead of localStorage plus reload. Add a foundation acceptance item: each smoke screenshot shows its own h1, and the create-modal step asserts the Counterparties h1 before clicking '+ New counterparty'.

2. **Gap:** (a) A deep link is lost at login, and the previous user's URL survives logout. onLogin (App.tsx:508) does setView(ws.landing) for every role-scoped identity, which overrides a #/<view>/<ref> opened before signing in. onLogout hard-reloads with the hash intact, so the next person to sign in lands on the previous user's deal URL.

   **Correction:** Foundation App.tsx: on login, apply workspace.landing only when there is no hash route, or when the hash view is out of role scope. On logout, clear location.hash (history.replaceState) before the reload. Add a foundation acceptance item: opening #/risklab/HLX-… while logged out, then signing in as an in-scope role-scoped persona, lands on Risk Lab with that deal.

3. **Gap:** (a) The portal 'external shell' still leaks internal identity, and the new token URL is not parsed. App.tsx:408 calls setAuthToken(token) from localStorage on every render, so on a shared browser a portal request carries the internal user's Bearer token. The plan only strips X-Actor. Separately, Portal.tokenFromUrl (Portal.tsx:19-28) reads ?token= or #token=, but the new form #/portal?token=X parses to the key '/portal?token', so the token is never found.

   **Correction:** Foundation: the external shell never calls setAuthToken, and api.ts portal.* calls send neither Authorization nor X-Actor. The foundation hash parser passes the token to <Portal external token={…}/> as a prop; overview-book removes tokenFromUrl's hash parsing. Extend overview-book acceptance 7: a reply request carries no X-Actor AND no Authorization header, even when a helix.token exists in localStorage.

4. **Gap:** (a) Several files will fail the strict lint, but no unit is told to fix them. DealWorkspace.tsx:490 uses dangerouslySetInnerHTML for the proposal preview, and DealWorkspace.tsx:1295 has a raw <input type=file>; the deal-workspace scope names neither (the '489-994 hex' item is not the injection). config-forms.tsx:1082 has a raw hidden file input; it is owned by config-policy and not in its scope. ui.tsx:1242 uses window.prompt in RichText for the link URL; it is foundation-owned, and pages inherit it.

   **Correction:** deal-workspace scope: proposal preview → DocumentFrame (:490); document upload → MultiFileInput (:1295). config-policy scope: config-forms import picker → MultiFileInput, or `allow raw-file-input — hidden import picker`. Foundation scope: replace RichText's link prompt with an inline useConfirm field (url, required, https only), so 'no window.prompt' (DoD 6) holds for every page hosting RichText.

5. **Gap:** (a) Some unit acceptance items depend on files owned by other units, so they cannot pass in the unit's own worktree. counterparty-onboarding #3 needs CPT, which runs last in cpt-alignment, and Limits ctx.cp, which is limits-monitoring. overview-book #5 needs Notings to honour focus noting:, which is decision. reports-workflow #4 needs Exposures to read useFilter, which is overview-book. deal-workspace #6 needs Structuring's focus amendment:, which is origination-tools. limits-monitoring #5 needs every resolver screen's focus handling.

   **Correction:** Rewrite these items to assert only the emitted navigation in the owning unit, i.e. the resulting hash: view, ref, filter, focus, cp. Move the end-to-end chain checks into the verify step (task 10) as a named 'cross-module chains' sweep. It lists each chain from §13.3 and §13.2 and asserts the landing screen preselects the record, applies the filter, or shows the counterparty.

6. **Gap:** (a) CodeSelect domains are assumed, but some do not exist, and units may not add seeds (no backend changes). The CODE_VALUE seeds in MasterSeeder.java:1340ff cover ADDRESS_TYPE … CURRENCY, COUNTRY, SEGMENT, FACILITY_TYPE, PURPOSE, DOC_KIND, COLLATERAL_TYPE, PRODUCT …. There is no domain for SCF programme type (Scf:18 'PROGRAM_TYPES → CodeSelect'), escrow budget category (Escrow:211-212), jurisdiction (CollateralJourney:241, BankingAsr, ICR), collateral margin, Perfection subject type, or monitoring-artifact subject. code-values.ts, field-policy.ts, main.tsx and oidc.ts are not owned by any unit.

   **Correction:** Add a 'domains' list to newPrimitives naming the seeded domains units may use with CodeSelect. Jurisdiction always comes from config.jurisdictions() via Select. A vocabulary with no seeded domain stays a typed Select over a local constant with `// ui-contract: allow raw-vocab — no CODE_VALUE domain <X>`, plus a deferred backend item 'seed CODE_VALUE <X>'. Declare code-values.ts, field-policy.ts, main.tsx and oidc.ts frozen for every unit (foundation-owned).

7. **Gap:** (c)/(e) CodeSelect cannot honour the inbound-mail rule that documentKind 'DEFAULTS EMPTY'. CodeSelect (ui.tsx:1335-1370) applies the CODE_VALUE master default (isDefault) the first time options load, and the browser smoke proves admins can author defaults. Once anyone marks a DOC_KIND default, the human's declaration is pre-filled. The server treats a declared kind as ground truth at 0.99 and suppresses needsReview.

   **Correction:** Foundation: add CodeSelect props applyMasterDefault?: boolean (default true) and keep the autoSingle opt-out. deal-workspace: InboundMailCard documentKind uses <CodeSelect domain='DOC_KIND' applyMasterDefault={false} autoSingle={false} placeholder='Let the classifier decide from content'>. Extend deal-workspace acceptance 3: still empty after a DOC_KIND default is authored and approved.

8. **Gap:** (c) useAction cannot deliver dialog input to the request. run(fn: () => Promise<T>, {confirm?: AskSpec}) gives fn no parameter, so reasons, amounts, dates and attestations captured in the confirm dialog (§7.3) cannot reach the API call. Units will either call useConfirm and run separately (and get cancellation wrong) or reintroduce canned payloads.

   **Correction:** Change the signature to run<T>(fn: (input: AskResult | undefined) => Promise<T>, opts). When opts.confirm is set: open the dialog; on cancel return undefined and send no request; on confirm call fn(values). Add to useAction's spec: 'Cancel never issues a request; the confirm values are the only source of reason/note fields.'

9. **Gap:** (c) The useConfirm field contract is too loose to code against blind. Return is Record<string,string>, but checkbox, number and date types are not defined. It does not say whether required on a checkbox means 'must be ticked' (needed for the three CAD limit-release attestations), whether the confirm button disables until required fields and min are valid, or that 'date' renders DatePicker and 'select' renders Select without a master default.

   **Correction:** Specify AskResult = Record<string, string | boolean>, with checkbox → boolean, number → string as typed, and date → ISO 'YYYY-MM-DD' from DatePicker. required on a checkbox means it must be true. The confirm button stays disabled until every required field is valid and min/max hold, and errors render in Field error slots. 'select' uses Select (not CodeSelect) with the options given. Field order follows the array.

10. **Gap:** (c) DocumentFrame is internally contradictory. <iframe sandbox='' srcDoc> gives the frame an opaque origin, so the parent cannot read contentDocument.scrollHeight. 'Auto-height up to maxHeight' is therefore impossible, and so is calling print() on the frame, which DocGen, CreditProposal and Committee use for printing.

   **Correction:** Specify sandbox='allow-same-origin' with no allow-scripts: scripts stay inert, while the parent can measure height and call contentWindow.print(). Height = min(scrollHeight, maxHeight) with internal scroll, re-measured on load. Links inside get target=_blank rel=noopener and are inert. The lint allows only DocumentFrame to set srcDoc.

11. **Gap:** (c) routeFor and the audit deep link will not resolve real subjects. Audit, notifications and tasks store PascalCase entity names, and /api/audit/subject matches them exactly (findBySubjectTypeAndSubjectId). Examples: Application (120 call sites), Counterparty, Collateral, CollectionsCase, RatingReview, ScfProgram, MerItem, IpNote, Noting, ExecutionPackage, RulePack, WorkflowInstance. The plan's routeFor table uses UPPER_SNAKE (APPLICATION/DEAL, CAD_CASE, …) and gives no return type. config-platform acceptance 7 uses focus=subject:APPLICATION:HLX-…, which returns an empty trail.

   **Correction:** Specify routeFor(type, id, extra?: {deal?: string}) → {view, ref?, opts?: NavOpts} | null. Key it on the stored PascalCase types, with UPPER_SNAKE aliases, plus one table row per type: view, focus kind, and whether a deal ref is required. The audit focus format becomes subject:<StoredType>:<id> (e.g. subject:Application:HLX-…), and config-platform acceptance 7 is corrected to match. When a type needs a deal and none is supplied, return the view without ref and let the page resolve it.

12. **Gap:** (c) The precedence between a focused record and the active deal is undefined. CAD, Perfection, Disbursement, Covenants and similar must 'auto-select the active deal's case', but a focus case:<id> from a finding or inbox can belong to a different deal than ctx.ref. The format useFocus returns is also not stated, e.g. for 'subject:<type>:<id>'.

   **Correction:** Specify that useFocus(kind) returns the text after the first '<kind>:', once. A page that receives a focus for a record of another deal calls ctx.setDeal(record's deal) first, then selects the record. Focus wins over auto-select. An unknown id renders Notice warn 'Record <id> not found'.

13. **Gap:** (c) Hiding the topbar deal chip by registry context also hides the active deal on screens that show no deal bar. The chip is hidden when screenMeta(view).context is 'deal' or 'record', but the non-deal-owned record screens (IP notes, SCF, ICR, SRM, Escrow, RAROC case, Notings, Casework) render a labelled EntityPicker, not a DealContextBar. On those screens the active deal disappears from the page.

   **Correction:** Foundation: DealContextBar registers itself while mounted (ctx.dealBarMounted, or a context counter), and the topbar hides the chip only while one is mounted. The registry splits context into 'record-deal' (carries a DealContextBar) and 'record'. The sweep assertion 'topbar chip absent' applies only where .deal-bar exists.

14. **Gap:** (c) The status vocabulary misses the deal lifecycle and new-surface statuses, and the default tone is unspecified. DealContextBar renders StatusChip(status) for every deal, but ApplicationStatus INTAKE, SPREADING, RATING, CAPITAL, PRICING, CONDITIONALLY_APPROVED and DISBURSED (Enums.java:51-64) are absent. Also absent: collections LEGAL and RESTRUCTURED (CollectionsService:280,306); NOT_ENQUEUED (DocStageService); UNMAPPED (ExternalRating); ACKNOWLEDGED (CollateralRegistryService); SOLO (ProjectionDepthService). The table has a 'neutral' tone, but styles.css has no .badge.neutral (only ai, bad, det, grade, info, ok, warn).

   **Correction:** Add the missing statuses:
- ok: DISBURSED.
- warn: CONDITIONALLY_APPROVED, LEGAL, NOT_ENQUEUED, UNMAPPED.
- info: INTAKE, SPREADING, RATING, CAPITAL, PRICING, RESTRUCTURED, ACKNOWLEDGED, SOLO.
An unknown status → neutral, plus console.warn in dev, never 'info'. Foundation adds .badge.neutral (plain grey), and StatusChip's tone type is 'ok'|'warn'|'bad'|'info'|'neutral'.

15. **Gap:** (c) There is no shared definition of which deals count as approved or syndicated. CAD, Disbursement and Drawing Power use 'dealFilter approved', Syndication and Syndication IM use 'syndicated filter', and the sweep uses 'the first APPROVED deal'. Each unit will invent its own predicate, so the same deal can be eligible on one screen and refused on the next. Approved deals move on to CONDITIONALLY_APPROVED and DISBURSED and still need CAD and drawdowns.

   **Correction:** Foundation exports, from ui.tsx or screens.ts:
- isSanctionedDeal(d), true for status ∈ {APPROVED, CONDITIONALLY_APPROVED, DISBURSED}, with dealFilterLabel 'approved deals'.
- isSyndicatedDeal(d), from the structure type returned by the deal or structure API, with its label.
Units must use these, and the sweep's SAMPLE_REF selection uses isSanctionedDeal.

16. **Gap:** (c) The ModuleStatus and ModuleFlow specs drop information and are ambiguous. RiskLab.tsx:1388-1389 shows 'MODULE CLIENT: SCRIPTED · NO MODEL' when autoscoringAnswers.status().clientCallsAModel === false, but ModuleStatus's status type has no such field, so the honest chip is lost. ModuleFlow 'renders only the status line when modelCalled is undefined', yet ModuleFlow takes no status prop.

   **Correction:** ModuleStatus status: {available: boolean; message?: string; clientCallsAModel?: boolean}. clientCallsAModel === false adds a neutral 'MODULE CLIENT · SCRIPTED · NO MODEL' chip. ModuleFlow returns null when modelCalled is undefined, before a run is READY. null renders the NOT STATED left half.

17. **Gap:** (c) Lane names and button kinds are inconsistent across the primitives. Lane is 'det' in PageHeader and Notice, but GovFlow and GovSplit take 'deterministic'. Rule 1.6 says 'at most two primary Buttons', while 7.6 says primary is not a kind. AskSpec.tone offers 'primary', and the foundation adds a .btn.primary alias (Disbursement:72 uses kind='primary'). Units coding blind will mix these, and the button-kinds lint cannot enforce a 'primary' count.

   **Correction:** Use one Lane type ('ai'|'human'|'det'|'source') for every lane prop, with 'deterministic' accepted as a deprecated alias that the lint flags. Define 'primary button' as Button with no kind (default). AskSpec.tone becomes 'default'|'danger'. The .btn.primary alias exists for legacy CSS only, and the button-kinds lint rejects kind='primary'. Rule 1.6 is checked as 'at most 2 kind-default Buttons in the PageHeader actions slot'.

18. **Gap:** (e) The AI off-switch hides screens that host human gates and figures of record. isNavEnabled (app-context.tsx:57, applied at App.tsx:627) hides:
- Risk Lab when rag-overlay is off (rating of record, override, model-answer confirm)
- Pricing Lab when pricing-optimiser is off (concession L1/L2 maker-checker)
- Doc Intelligence when doc-intel is off (extraction confirm)
- CPT and Proposal Commentary (human Confirm/Reject on existing drafts)
The plan extends this through canOpen to every NavLink and SubjectLink, so resolver links such as re-rate → Risk Lab and expired rating → Risk Lab vanish. That contradicts 'a module being offline never hides or weakens a human gate' (§4.4).

   **Correction:** canOpen gates only screens that are wholly AI (copilot). For risklab, pricinglab, docintel, cpt and commentary, the screen and links stay, and only the AI controls inside are disabled through useAiCapability, with 'AI capability <key> is switched off — see AI Governance'. Revise overview-book acceptance 5: 'With commentary off, Credit Intel links hide; Proposal Commentary stays reachable with drafting disabled and review gates intact.'

19. **Gap:** (e) Capability keys are wrong or missing. The real keys (AiCapability.java) are doc-intel, collateral-intel, rag-overlay, macro-impact, pricing-optimiser, pricing-exception, commentary, covenant-intel, cpt, group-suggest, copilot, model-scoring, financial-extraction, monte-carlo-projection and cad-doc-ai. The plan gates the Annexures AI draft by 'useAiCapability', but AnnexureService enforces no capability. It never names the keys for FinExtract (financial-extraction), Auto-scoring (model-scoring), collateral extraction (collateral-intel), the Risk Lab macro overlay (macro-impact), Groups identification (group-suggest), Monte Carlo (monte-carlo-projection), CAD doc verification (cad-doc-ai), or precedent synthesis (commentary, RationaleSynthesisService:92).

   **Correction:** Foundation adds CAPABILITY_CONTROLS to screens.ts, mapping control → key from the list above, and each unit names its key explicitly. Annexures: either keep no UI gate claim, or gate on 'commentary' with a comment 'client-side only — server does not enforce'. Add a deferred backend item: an ANNEXURE capability enforced in AnnexureService. When financial-extraction or model-scoring is off, the module shows the built-in fallback and keeps the adopt/confirm gates.

20. **Gap:** (e) The PageHeader AI lane is false on the default deployment. lanes=['ai'] renders 'AI · ADVISORY' whenever the capability is on. On the shipped provider=none no model is ever called, so every AI-lane page claims AI. That contradicts the plan's own acceptance items ('on provider=none no AI chip …' in risk-rating, pricing-projections, decision, post-sanction and cpt-alignment). The shell does not know the provider today: App.tsx reads only governance.resolved().

   **Correction:** Foundation loads the provider once (llm config read) into ctx.llmProvider. The PageHeader ai chip renders:
- 'AI · ADVISORY' only when a provider is live
- 'MODEL-CAPABLE · NO PROVIDER' (neutral) when the provider is none
- 'AI · OFF' when the capability is disabled
Add a sweep assertion run with provider=none: zero .gov-badge.ai inside .content on every route, except allow-listed elements (the topbar triad and the Model Builder prompt-field badge).

21. **Gap:** (e) Two existing AI marks are not on any unit's list. RiskLab.tsx has four ExplainCards: :424 the quantitative scorecard ('Deliberately AI-free'), :535 the RAG factors, :754 the macro drivers and :1477 the model composite. All four flip to 'PROVENANCE NOT STATED' when the foundation changes the ExplainCard default, and the risk-rating scope never sets modelDrafted on them. CopilotDock.tsx:150 keeps a hard AiBadge header and :65 a role chip with Badge kind='ai' over answers that have no provenance flag. The foundation scope only fixes the dock's GovFlow and the CopilotPanel persona chip.

   **Correction:** risk-rating scope: pass modelDrafted={false} on all four RiskLab ExplainCards (deterministic factors); the RAG and macro narrative keep ProvenanceBadge(llmDrafted). Foundation CopilotDock: replace the header AiBadge with a neutral 'CREDIT INTEL' title plus a per-answer ProvenanceBadge(undefined), and change the role chip to Badge info.

22. **Gap:** (e) The screening-rationale mapping makes a false claim. The plan uses ProvenanceBadge(rationaleSource==='AI'), but ScreeningService and ScreeningIngestionService set rationaleSource to AI, EXTERNAL, HUMAN or NONE. ProvenanceBadge(false) would stamp human-written and vendor-supplied rationales 'DETERMINISTIC · advisory'.

   **Correction:** In contract §3.2 and the counterparty-onboarding scope, map:
- AI → ProvenanceBadge(true)
- EXTERNAL → SourceBadge source='SCREENING VENDOR'
- HUMAN → HumanBadge 'HUMAN RATIONALE'
- NONE → StatusChip 'AWAITING RATIONALE'
Remove the boolean form.

23. **Gap:** (e) The §3.2 flag table misses outputs whose flags the backend exposes. Collateral-intel extraction has extractedBy 'ai:collateral-extraction' vs 'engine:collateral-extraction' (CollateralIntelligenceService:250); the deal-workspace scope applies provenanceFromActor only to covenant rows. Doc-intel normalise and translate responses carry llmDrafted (DocIntelDtos:21-35). The UBO resolver records llmDrafted only in the audit detail (UboService:130-137).

   **Correction:** Add three rows to §3.2:
- Collateral extraction: provenanceFromActor(extractedBy); deal-workspace scope applies it to the CollateralIntelBlock and CollateralJourney extraction rows.
- Language normalise/translate: llmDrafted; DocIntel headings bind to it.
- UBO resolution: no response flag → NOT STATED, owned by counterparty-onboarding.
Record a deferred backend item to expose the UBO llmDrafted flag in the response.

24. **Gap:** (e) The revaluation apply gate is offered without its SoD pre-check. CollateralIntelligenceService.review (:625-650) refuses Apply with 403 when actor == triggeredBy, including the human who clicked 'Pull latest quote', and refuses with 409 a stale PENDING row once a newer one exists. CollateralJourney's new Apply/Reject and the deal-workspace market-data block specify neither. Market-data acceptance 5 ('Unchanged until Apply') will hit a 403 if one tester both pulls and applies.

   **Correction:** deal-workspace scope: Apply is a GateButton disabled when sameActor(actor, row.triggeredBy), with reason 'You captured or pulled this revaluation — a different person must apply it (SoD)'. Reject stays enabled, as the server permits it. 409 copy: 'A newer revaluation exists — apply that one'. Acceptance 5 uses actor A to pull and actor B to apply.

25. **Gap:** (f) 'Load sample financials' puts fabricated figures into the path that produces the figure of record. Spreading.tsx:14-30,134 POSTs hard-coded INR periods to origination.spread on a real deal. The resulting spread can be confirmed by a second human and then rated. The plan only relabels it (SimChip 'DEMO DATA', provenance SIMULATED), which still lets a grade of record derive from invented numbers.

   **Correction:** origination-tools: render the action only when a demo build flag is set (import.meta.env.VITE_HELIX_DEMO === 'true'). Write sourceDocument='SIMULATED' on every sample line. Make Confirm spread a GateButton disabled while any cell's sourceDocument === 'SIMULATED', with reason 'Demo data cannot become a spread of record'. Add a deferred backend item: refuse confirm of a spread containing SIMULATED provenance.

26. **Gap:** (f) The plan has the UI decide override materiality. Materiality is server policy: OriginationService:1377 throws 400 'A material override (> X%) requires a reason' against MATERIAL_THRESHOLD. The plan says 'useConfirm with a required reason for material overrides', which implies the UI evaluates materiality itself.

   **Correction:** Spreading: every override opens a dialog with an optional reason. If the server answers 400 with 'requires a reason', reopen the dialog with the reason required and show the server message. Never compute materiality client-side. A cancel at either step restores the stored value.

27. **Gap:** (f) 'Collateral 360 totals grouped per currency' would re-derive aggregates in the UI. Obligor360 (CollateralJourneyDtos.java:205) returns totalMarketValue, totalEffectiveValue, totalAllocated and allocationHeadroom with no currency or per-currency breakdown. Grouping by currency means re-summing holdingsDetail in the browser and presenting the result as a figure.

   **Correction:** Show the server totals verbatim, with fmt.money only when the API states a currency. When holdingsDetail contains more than one currency, add a warn Notice 'Mixed-currency total — not quoted; see holdings below' and show each holding in its own currency. Add a deferred backend item: per-currency totals on Obligor360. The same rule applies to Cpt exposureByCurrency: render the API's per-currency map as KeyValue and never sum across currencies.

28. **Gap:** (f) Hard-coded policy values and invented defaults stay in UI paths that write or flag credit figures. The 25% / 0.25 'material miss' threshold (Mis.tsx:65,81; DealWorkspace.tsx:1074) is kept as a 'labelled display threshold' that still classifies RAROC deals. Limits.tsx:311 prefills UTILISE/RELEASE with 10% of available (Math.round(available*0.1), or 100000), a fabricated amount on a ledger-of-record write; the plan only fixes the currency.

   **Correction:** Material miss: read the threshold from the RAROC pack or API response; when absent, show actual vs projected without a miss flag, never a UI constant. Limits: the amount field starts empty and is required, with the currency defaulting to the node currency. Add 'no prefilled amounts on writes to a record' to §7.3 and to the no-canned-payload lint (detect a default value on amount fields in useConfirm specs).

29. **Gap:** (d) The browser-side RAROC reconcile check would read like a server status. RarocRollup.tsx:145-152 computes the level-equality identity in the browser. Turning it into StatusChip RECONCILES / DOES_NOT_RECONCILE makes a client check look like a status the server reported.

   **Correction:** reports-workflow: label it StatusChip 'RECONCILES · CHECKED IN BROWSER' / 'LEVELS DISAGREE · DO NOT QUOTE', with a title naming the identity checked. Never use Unchanged or OF RECORD on it.

30. **Gap:** (d) The inline-style rule 'count does not rise' (DoD 7, §10.2) has no baseline, so it cannot be checked.

   **Correction:** Foundation: ui-contract-lint.mjs --inline-styles writes per-file counts, and the foundation commits frontend/scripts/inline-style-baseline.json at foundation time. --strict fails when an owned file's count exceeds its baseline or contains any colour-bearing style. Each unit reports before/after from this tool.

31. **Gap:** (d) The §14 responsive rules are only partly enforced by the sweep. §15 checks scrollWidth and console errors. It does not measure tap targets ≥40px, chrome ≤120px at 390, fixed or sticky elements covering content (FAB, Cockpit action bar), or fixed-px controls over 160px outside a scroll container. Yet units must 'pass §14'.

   **Correction:** Add four sweep assertions at 390×844:
- (i) offsetTop of .content ≤ 120.
- (ii) every visible button/a/[role=tab] in .content has a bounding box ≥ 40px tall, or sits in an allow-listed dense table.
- (iii) elementFromPoint at the centre of every visible button in .content returns that button or a descendant (nothing fixed covers it).
- (iv) no input/select wider than 160px with a fixed computed width outside .table-scroll or .data-table.

32. **Gap:** (d) Several acceptance items need fixtures nobody creates. The sweep's sample deal (HLX-2026-E9PWYQ) and most seeds are INR, so 'UTILISE on a USD node posts USD', 'Structuring on a USD deal shows no ₹' and 'Drawing Power currency from facility' have no USD subject. The same is true for a write-off proposed by A, a pending CP_MASTER and AI_GOVERNANCE record, a pending reclassification, a rating-review item, and a CONFIRMED projection.

   **Correction:** Foundation adds frontend/e2e/contract_fixtures.mjs. It creates through the gateway, as named actors: a USD deal with a USD facility and limit node, a collections case with a proposed write-off, a pending CP_MASTER and AI_GOVERNANCE master, a pending segment reclassification, a rating-review sweep, and a confirmed projection. It writes their refs to a JSON file the sweep and every unit acceptance reads.

33. **Gap:** (d) A role gate in the plan names a role that does not exist. Workflow Tracker sweeps are 'shown when ctx.roles include ADMIN/OPS', but there is no OPS role. The roles are CREDIT_OPS, CAD_OPS, LOAN_OPS, TREASURY_OPS and COLLECTIONS_OPS (role-scope.ts FALLBACK, MasterSeeder seedActor).

   **Correction:** Specify the set: ADMIN plus any role ending in _OPS. The server stays authoritative and a 403 renders a RefusalNotice. Add an acceptance item: the buttons are hidden for credit.officer and visible for credit.ops.

34. **Gap:** (d) The 'same nav keys' acceptance contradicts the plan, and moving commentary into the nav silently narrows access. 'commentary' is non-nav today, so the role-scope effect (App.tsx:580-586) never bounces anyone from it. Giving it scopeGroup 'Assess & Decide' blocks RM-scoped users (FALLBACK RM: Originate only). Adding workspace and commentary nav items also contradicts the foundation acceptance 'RM persona shows the same item keys as before'.

   **Correction:** State the decision explicitly. Either keep commentary always-allowed like workspace (scopeGroup Overview), or accept the narrowing and list it under the behaviour changes. Rewrite the acceptance as: 'RM nav keys = previous keys ∪ {workspace} (∪ {commentary} only if in scope)'.

35. **Gap:** (c) Some smaller integration points are left unspecified:
- CalibrationPreview.openCalibrationPreview dispatches CustomEvent 'helix:navigate' (CalibrationPreview.tsx:92, App.tsx:489-495), which is a protected shared export, but the new nav(view, ref?, opts?) design does not mention it.
- useDeals() is session-cached, with no rule for invalidating it after '+ New deal' or IP-note conversion creates a deal, so the new deal is missing from every DealContextBar until reload.
- The CollectionsCard 'event timeline' has no data source; CollectionsCase carries no events.
- 'Write-offs awaiting my authority' has no predicate; no WRITE_OFF_PROPOSED status exists.

   **Correction:** Foundation: keep the helix:navigate listener, accepting either a string or {view, ref?, opts?}. useDeals().reload() invalidates the shared cache, and setDeal(ref) for a ref not in the cache triggers a refetch. deal-workspace: the timeline = audit.subject('decision', 'CollectionsCase', id). overview-book and deal-workspace: 'awaiting write-off decision' = writeOffProposedBy set && writeOffDecidedBy null && status OPEN. 'within my authority' uses a foundation helper meetsAuthority(ctx.roles, requiredAuthority) over authz.AUTHORITY_RANK.

