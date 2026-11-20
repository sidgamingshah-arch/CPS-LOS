# Helix UI consistency contract — v1 (seamless across modules)

Binding on every unit of the "UI seamless across modules" workstream. The **foundation unit lands first**; page units code only against the foundation APIs (§16 of this contract, mirrored in `foundationUnit.newPrimitives`) and never against another page unit's files. The thesis the UI must make visible and *true* on every screen: **AI where it helps · Humans where regulation demands · Deterministic figures throughout.**

Evidence references are `File.tsx:line` from the four page audits, the backend-surface map, and the visual sweep (75 routes × 1440/390 px, deal HLX-2026-E9PWYQ). Counts are from a grep over `frontend/src/pages` at contract time: 72 native `prompt/confirm` calls in 36 files, 174 raw `<table>`s in 64 files, 83 swallowed reads (`.catch(() => …)`) in 32 files, 19 `Badge kind="ai"` in 12 files, 15 `className="stack"` in 13 files, 10 `dangerouslySetInnerHTML` in 9 files, 24 pages seeding a local deal state from `ctx.ref`, 1,074 inline `style={{}}`.

---

## 0. Definition of done (every page unit)

1. `cd frontend && npm run build` (tsc -b + vite build) passes.
2. `node scripts/ui-contract-lint.mjs --strict <owned files>` exits 0 (rules in §15). An exception must be written on the line (or line above) as `// ui-contract: allow <rule> — <reason>` (JSX: `{/* ui-contract: allow <rule> — <reason> */}`).
3. `node e2e/ui_contract_sweep.mjs --routes=<owned route keys>` passes at 1440×900 and 390×844 (assertions in §15).
4. `npm run e2e:browser` (existing smoke) passes. It clicks `button:has-text("+ New")` on Counterparties, so the full-create button must read `+ New counterparty`.
5. No backend file changes in any page unit. Nothing in the figure path changes, so `scripts/e2e_smoke.py` is untouched and must stay green. If an endpoint lacks a flag the UI needs, render the honest third state (§3.2) and record a backend follow-up; do not invent the flag.
6. Every write passes `ctx.actor`. There are no literal actor strings, no canned payload text and no `window.prompt/confirm`. Every 403 renders as a governance refusal (§6).
7. Inline-style count in owned files does not rise, and no colour-bearing inline style remains (§10).

---

## 1. Page shell — one `PageHeader` per routed screen

**Evidence.** Five header patterns in Overview/Configure: gov-banner+h3 (Copilot.tsx:8, Governance.tsx:74, LlmConfig.tsx:119), gov-banner+strong (ModelBuilder.tsx:948, FormulaBuilder.tsx:1001), `.rolehome-hero` (RoleDashboard.tsx:80), `.portal-head` (Portal.tsx:97), and an intro Card (RulePacks.tsx:40, Masters.tsx:156, …). Four patterns in Originate and four in Assess & Decide. Seven post-sanction pages restate the topbar title under a different name ("Document Generation" vs nav "Doc Generation", "Pre-disbursement workflow" vs "Disbursement · CPs"). Dashboard and Mis have no header at all (Dashboard.tsx:106, Mis.tsx:39). Banner pages show two ⓘ (App.tsx:671 + the banner InfoDot). Commentary is titled "Deal Workspace" (App.tsx:591). At 1440 px the topbar is about 164 px tall, its titles wrap to 2–3 lines and the deal chip becomes a 3-line pill. On a phone, about 290 of 844 px is chrome.

**Rules.**
- 1.1 Every routed screen renders exactly one `<PageHeader>` as the first child of its root `<div className="grid">`. Panels mounted inside another screen (FinExtractPanel, AiCamMemoPanel, RatingExplainPanel, PdCalibrationImport) render none.
- 1.2 **Title** = the screen registry label (`screens.ts`). A page passes `title` only for a sub-view. **No Card may restate the title or purpose.** Delete the intro Cards named above; their controls move into the header's context or actions slot.
- 1.3 **Purpose** is one line (≤ 140 chars) from the registry. Longer explanatory copy goes in the registry `info` and renders as the header's single InfoDot. The topbar carries no InfoDot.
- 1.4 **Lanes.** The page declares which governance lanes it carries: `lanes={["ai"|"human"|"det"|"source"]}`. Declare `ai` only where a model-capable output is hosted, and pass `aiCapability="<key>"` so the chip reads **AI · OFF** when governance has switched it off. Per-object truth still comes from the object chips (§3).
- 1.5 **Context row.** `context="deal"` renders the DealContextBar (§2). `context="counterparty"` renders the CounterpartyContextBar. A record-scoped page passes its labelled `EntityPicker` as the context node. Book and config screens pass nothing, or a jurisdiction or type picker.
- 1.6 **Actions.** At most two primary Buttons. The rest are `ghost`/`subtle`. Book-wide or governance actions go here, never in a Card right slot (the four "Generate" buttons on IntegrationHub.tsx:307 and Exports.tsx:252 are the bad cases).
- 1.7 **Banner variant** (dark hero) only on `risklab`, `pricinglab` and `cockpit`, per CLAUDE.md ("gov-banner … used at the top of Risk Lab and Pricing Lab. Use sparingly"). Cockpit's `.dc-hero` merges into it. All other gov-banners are removed: Groups, CPT, Copilot, RAROC Cases, Risk Notes, Rating Questionnaire, Rating Modifiers, Governance, LLM Config, Projections, Workflow Tracker, ICR, Report Builder, Model Builder and Formula Builder.
- 1.8 **Topbar** (foundation). A single-line breadcrumb `Group › Screen` and a compact active-deal chip (one line, ellipsised, shown only when the screen is not deal-scoped). Then the search launcher, the compact governance triad (kept per CLAUDE.md chrome; hidden ≤ 640 px, where the GovernanceStrip and the page lanes carry it), the bell, and the identity cluster ("Signed in as <actor>", roles, RBAC posture chip, Logout). Budget: one row ≥ 1280 px; ≤ 120 px of chrome above content at 390 px.
- 1.9 **Layout.** The root is `.grid` (16 px gap) or `.stack`. Sections are Cards. **No Card inside a Card**; use `Panel` (seen on CreditProposal.tsx:245 to Commentary.tsx:108, four levels deep, and Covenants.tsx:98). Stat rows use `StatGrid`.
- 1.10 **Not found.** An unknown view renders a NotFound screen. It never falls back to "Deal Workspace".

---

## 2. Context — one way to choose and carry the deal (and counterparty)

**Evidence.**
- 24 pages seed `useState(ctxRef ?? "")` once and switch deals with their own Select without calling `nav()`, so the topbar chip names a different deal (DecisionCockpit.tsx:38, RiskLab.tsx:102, Spreading.tsx:49, DocGen.tsx:66, …).
- Several pages ignore `ctx.ref` entirely: RiskNotes:34, Notings:26, Cad:12, Disbursement:233, Limits:15, BankingAsr, AuditLog, Monitoring:28. The Deal Workspace deep links to CAD and Disbursement drop the ref (DealWorkspace.tsx:93-94).
- Dashboard and Mis write filter strings into the global deal (`nav('exposures','stage:STAGE_3')`, Dashboard.tsx:54,108-262; Mis.tsx:40-61). The topbar then reads "Deal stage:STAGE_3 →", App calls `origination.get('all')` (App.tsx:540), and Customer-360 and Company Rating seed a bogus ref.
- Selector widgets and labels diverge: Select, EntityPicker, free text; "Deal", "Application", "Deal reference", "Deal (subject)", "Approved deal", "Obligor ref"; option formats `ref · name · status`, `ref · name` and `name · ref`.
- There is no shared counterparty context: numeric id on Counterparties:1986, a reference on Cpt:124, the CIF on Limits:47, free text on CollateralJourney:156.

**Rules.**
- 2.1 **`ctx.ref` is the single active deal.** Pages read it only through `useDeal()` / `<RequireDeal>`. They change it only through `ctx.setDeal(ref)`, which keeps the view, updates the topbar and URL, and records it in recent deals. Local `useState` seeded from `ctx.ref` is forbidden (lint `no-local-ref-state`).
- 2.2 **One deal picker.** On deal-scoped screens `PageHeader context="deal"` renders the DealContextBar: an EntityPicker labelled **Deal**, options `HLX-2026-XXXXXX · <Counterparty> · <STATUS>` with recent deals first. Beside it go deal facts (counterparty, StatusChip, `fmt.money(amount, currency)`) and links **Deal Workspace →** and **Customer-360**. A screen that works only on some deals passes `dealFilter` plus `dealFilterLabel`. If the active deal is not eligible, the bar says so ("HLX-… is PENDING_APPROVAL — this screen works on approved deals") and the body shows `RequireDeal`'s empty state. **The active deal is never silently replaced**, and never auto-selects the first deal in the list (Groups.tsx:42, Cpt.tsx:36, WorkflowTracker.tsx:66).
- 2.3 **Counterparty context.** `ctx.cp` holds a counterparty reference. It is explicit, or derived from the active deal's `counterpartyRef`. Counterparty-scoped screens use `PageHeader context="counterparty"` (CounterpartyContextBar) and `useCounterparty()`. These are Counterparties, Cpt, Source Feeds, Limits (CIF = reference), Collateral Journey and SCF anchors. Choosing a counterparty on Counterparties carries it to CPT, Limits, Source Feeds, Collateral Journey and IP Notes.
- 2.4 **Record-scoped screens.** Where records belong to a deal (CAD case, Perfection case, Execution package, Annexure, Banking ASR, Risk Note, Syndication IM, workflow instance), the header carries the DealContextBar and the body lists that deal's records, with Tabs **This deal | All open** (the inbox). Clicking a row in "All open" calls `ctx.setDeal` and selects the record. The deal's single record auto-selects. Where records are not deal-owned (IP note, SCF programme, ICR review, SRM review, monitoring artifact, escrow account, RAROC case, noting, casework task), the header carries a **labelled** EntityPicker. Its list is pre-filtered to the active deal or counterparty when one exists ("Showing records for HLX-… · Show all"), and the record's subject renders as a `SubjectLink`.
- 2.5 **Filters have their own channel.** Use `nav(view, undefined, { filter })` → `ctx.filter` → `useFilter()`. Formats are `all` or `<dim>:<value>`; Exposures dims are `stage|segment|grade|jurisdiction|status|name|counterparty`, and Deals accepts `counterparty:<ref>`. A filter never touches `ctx.ref`. Foundation adds a permanent guard: any `nav(v, "all" | "<word>:<x>")` is rerouted to `opts.filter` with a console warning, and a stored `helix.ref` in that shape is discarded on boot.
- 2.6 **Focus has its own channel.** `nav(view, deal?, { focus: "<kind>:<id>" })` → `useFocus(kind)` consumes it once to preselect a record, tab or section. Canonical kinds:

  | screen | focus kinds |
  |---|---|
  | workspace | `section:documents/collateral/covenants/approval/monitor/collections` |
  | counterparties | `tab:profile/kyc/screening/external-ratings/lifecycle/suggestions/documents` |
  | groups | `group:<ref>` |
  | ipnotes, scf, bankingasr, srm, icrcountry, raroccase | `note:` / `programme:` / `asr:` / `review:` / `review:` / `case:` + id |
  | docintel / docgen / docversions | `doc:<id>` / `doc:<id>` / `chain:<id>` |
  | structuring | `amendment:<id>` |
  | collateraljourney | `holding:<collateralId>` |
  | risklab | `tab:rating/capital/model/override/rag/macro/explain/peers/trail` |
  | projections | `tab:base/scenarios/ttm/consolidated/montecarlo/versions` |
  | pricinglab | `exception:<id>` |
  | notings / cad / perfection / execution | `noting:<ref>` / `case:<id>` / `case:<ref>` / `package:<id>` |
  | covenants | `schedule:<id>`, `assessment:<id>` |
  | disbursement | `facility:<ref>` |
  | limits | `tab:tree/country/department/fi`, `country:<code>` |
  | monitoring / monitoringartifacts / escrow / exceptions | `item:<id>` / `artifact:<id>` / `account:<id>` / `tab:rating-reviews` |
  | casework / workflowtracker | `task:<id>`, `queue:<key>` / `stage:<key>` |
  | masters | `type:<MASTER_TYPE>`, `record:<id>` |
  | governance | `capability:<key>` |
  | audit | `subject:<type>:<id>` |
  | exports / reportbuilder / notifications | `batch:<id>` / `definition:<id>` / `message:<id>` |
  | home | `query:<ref>` |

- 2.7 **Deep links.** The URL hash is the source of truth on load: `#/<view>[/<dealRef>][?filter=…&focus=…&cp=…]`. It overrides localStorage and is kept in sync (push on view change so Back works, replace on deal change within a view). The deal segment is written for deal- and record-scoped screens. Book screens keep `ctx.ref` in memory but omit it from the URL. `#/portal?token=…`, or the legacy `?token=`, renders the counterparty portal in an external shell with no Login, sidebar, topbar, copilot dock or internal identity (Portal.tsx:17-28, App.tsx:597).
- 2.8 **Preservation.** Sidebar navigation keeps `ctx.ref` and `ctx.cp`. Moving between deal-scoped modules shows the same deal in every DealContextBar, and the topbar chip is hidden while a DealContextBar is visible.
- 2.9 **Book scope.** Book screens (Dashboard, Book MIS, Exposures, reports, exports) have no deal bar. Regime-specific inputs are pickers fed from config, never hard-coded: `IN-RBI` (Dashboard.tsx:9,16; Mis.tsx:25,251; RulePacks.tsx:15; ModelBuilder.tsx:772), `MID_CORPORATE` (Dashboard.tsx:12), `₹` and the grade/authority ladders (ApprovalRules.tsx:23-36).

---

## 3. Governance marks — every output states its lane, truthfully

**Evidence.** The governance colours carry false claims in both directions:
- AI purple on non-AI things: FINANCE_GL export (IntegrationHub.tsx:131, Exports.tsx:34), a scope chip (Governance.tsx:147), token telemetry (LlmUsage.tsx:52), DRAFT status (DocGen:57, Cpt:137, SyndicationIm:55, Commentary:56, Covenants:292, Execution:58), fungibility pools (Limits:253, DealWorkspace:817), Islamic window (Structuring:244), aiAllowed stages (WorkflowTracker:42), a human authoring step (FormulaBuilder:1010, Projections:59, ReportBuilder:317, SyndicationIm:72), simulated feeds (SourceFeeds:230,338), a deterministic capital template (DealWorkspace:572, xai.tsx:282), a keyword classifier (DealWorkspace:267).
- GovSplit hard-codes an AI head over deterministic or human panes (RiskLab:464, RiskNotes:198, RatingExplain:348, IcrCountryReview:425, DecisionCockpit:164).
- Two-branch paths are hard-coded deterministic (Covenants:66,269), and commentary provenance is dropped app-wide (Commentary.tsx:18-32 omits `llmDrafted`).
- The same pipeline gets opposite lanes: Doc-intel extraction is AI on DocIntel:317 and deterministic on Spreading:156. Groups says AI in its banner (129) and deterministic in its card (165).
- Deterministic badges are misused for status: "PROVIDER ACTIVE" and "INSECURE" (LlmConfig:144,235), "SYSTEM" (AuditLog:70).
- `Unchanged` is misused for gate states ("GATE · WOULD ACCEPT", "LIVE" — ModelBuilder:731,1000; "LEVELS RECONCILE" — RarocRollup:234), on a hand-typed value (DrawingPower:115), and beside the one action that changes the grade (RiskLab:1269).

**3.1 Lanes and their primitives**

| Lane | Primitive | Use for | Never for |
|---|---|---|---|
| AI | `ProvenanceBadge modelDrafted={flag}`; `AiBadge` only with `allow ai-badge` and a reason | an output a model drafted, per the object's own flag | status, scope, telemetry, permissions, drafts, human steps, simulations |
| Deterministic | `DeterministicBadge` | engine outputs and figures of record | provider/TLS/posture state, actor types, inputs a human typed |
| Human | `HumanBadge`, `GovFlow` right half | a named-human gate: maker-checker, sign-off, confirm, decide, attest | — |
| Source | `SourceBadge` (+ `SimChip` when simulated) | data admitted from an external feed or connector (registry, bureau, mail, market data, agency rating) | engine output |
| Unchanged | `Unchanged` | an authoritative figure shown beside an overlay or process that could have moved it and did not | gate states, user-typed inputs, a figure the adjacent action changes |
| Neutral | `StatusChip`, `Badge info` | workflow status, scope, mode, posture, roles, counts | — |

**3.2 Provenance has three states.** `ProvenanceBadge` renders AI when the object's flag says a model drafted it, DETERMINISTIC when it says none did, and **PROVENANCE NOT STATED** when the API exposes no flag. That third state is mandatory wherever the flag is missing, for example the Copilot answer (copilot-service Dtos.java:19-29), Annexure sections after reload (Annexures:45), risk-note sections (RiskNotes:325) and EWS rationale prose. Read the flag; never hard-code a lane on a two-branch path. Known flags:

| Output | Flag → lane |
|---|---|
| Commentary entry | `llmDrafted` |
| AI CAM narrative / memo | `llmDrafted`, `memo.modelCalled` |
| FinExtract run | `modelCalled` |
| Auto-scoring run | `suggestModelDrafted` (RiskLab:1355) |
| Doc-intel extraction | `aiStatus` (APPLIED → AI, else deterministic) |
| Covenant extraction / certificate assessment | `extractedBy` / `assessedBy` (`ai:` vs `engine:` prefix → `provenanceFromActor`) |
| Group identification / group insights | `llmDrafted` / `narrativeLlmDrafted` |
| CPT | `generatedBy` |
| Screening rationale | `rationaleSource === "AI"` |
| RAG / macro narrative | `llmDrafted` (band, score and PD deltas are deterministic) |
| Pricing optimiser | narrative `llmDrafted` (scenario choice is deterministic goal-seek) |
| Rating explanation | `aiDrafted` (factors and counterfactuals are deterministic) |
| Capital explanation | deterministic template (RiskService.java:1033) |
| Document classification | deterministic keyword matcher + SimChip (DocumentClassifier.java) |
| Rationale synthesis | `llmDrafted`; precedent retrieval is deterministic |
| CAD doc verification | `llmDrafted` |
| Doc generation | deterministic; a custom clause is AI when `source` contains `llm-polished` |
| Banking ASR summary | the API flag if present, else NOT STATED (BankingAsr.tsx:221 must not infer it from a model-name string) |
| Monte Carlo | the response flag if present, else `DeterministicBadge "DETERMINISTIC · SIMULATION (seed N)"` |
| Workflow stage `aiAllowed` | a permission, not an act: neutral `Badge "AI PERMITTED · <autonomy>"` |

**3.3 Human gates.** Every human gate carries a `HumanBadge`, or the right half of a GovFlow, with a canonical label: `MAKER-CHECKER`, `DUAL SIGN-OFF`, `NAMED HUMAN DECIDES`, `DoA-ROUTED`, `HUMAN CONFIRMS`, `SECOND HUMAN CONFIRMS`, `RECEIVING RM ACCEPTS`, or `SoD · <rule>` (e.g. `SoD · VERIFIER ≠ SUBMITTER`). Invented variants are retired: NAMED-HUMAN DECISION, HUMAN · MANUAL, RISK OPINION RECORD, STATUS-ONLY, HUMAN-EXECUTED, X-ACTOR RECORDS OWN DECLARATION, and others. Unreachable gates are defects. A page must not claim a gate that has no action behind it ("HUMAN SIGNS" on Groups.tsx:388 with no sign endpoint).

**3.4 Figures of record.** Every card showing an authoritative figure carries `DeterministicBadge` labelled `OF RECORD` or `DETERMINISTIC`. This covers grade/PD/LGD/EAD, RWA/capital, RAROC price, ECL/IRAC, limit tree and ledger, export batches, spread ratios, covenant tests and quoted line figures. The surfaces audited as unmarked are Dashboard (8 of 11 cards), DealWorkspace (rating, capital, pricing, ECL), Customer-360, Mis, Exports, Limits, Structuring stats and SCF eligibility. A captured input (Requested amount, DecisionCockpit.tsx:144) gets no badge. Engine outputs that are not of record use `DETERMINISTIC · ADVISORY`: peer view, sensitivity, RAG band, calibration preview, stress scenario and drawing-power assessment. Pricing of record is never "advisory" (DealWorkspace.tsx:404).

**3.5 Overlay beside record.** Wherever an advisory output sits next to the figure it could have moved, use `GovSplit`. Set `modelDrafted`, or `advisoryLane`, for the left pane, and put the figure of record with `Unchanged` on the right. Allowed `Unchanged` labels: `UNCHANGED`, `PRESERVED`, `PRICING OF RECORD · PRESERVED`, `OF RECORD · UNCHANGED`, `SOURCE DOCUMENT · UNCHANGED`. Everything else uses a StatusChip or a DeterministicBadge (e.g. `QUOTED · NOT RECOMPUTED`). Hand-built gov-split markup (RatingModifiers.tsx:198, PdCalibrationImport.tsx:254) is replaced by GovSplit with `advisoryLane`.

**3.6 GovFlow** must pass `lane` ("ai" | "deterministic" | "human" | "source") or `modelDrafted`. The foundation default becomes NOT STATED, so a bare call no longer asserts AI. Use one flow per capability across screens, so Copilot page and dock read the same: "CREDIT INTEL ANSWERS → HUMAN ACTS" (Copilot.tsx:26 vs CopilotDock.tsx:157).

**3.7 AI off-switch.** Every AI control checks `useAiCapability(key)` and hides, or renders disabled with "AI capability <key> is switched off — see AI Governance", when the capability is off. This covers Annexures draft (242), Covenants intelligence (`covenant-intel`), Doc-intel, Commentary, the Copilot links on RoleDashboard (95, 381) and QuickLinks. `NavLink` hides screens the user cannot open (AI-gated or out of role scope). Approving a toggle on AI Governance calls `ctx.refreshAi()`, so the claim "live immediately" (Governance.tsx:59) becomes true.

---

## 4. Built-in modules: FinExtract, Auto-scoring and AI CAM are part of CPS

Owner instruction: FinExtract, Auto-scoring and AI CAM are inherent parts of CPS.
- 4.1 No screen may present a module as a separate product. A module has no nav entry, banner, logo, external-product copy or visual skin of its own. Each renders as a Card section of its host screen:
  - **FinExtract**: Financial Spreading (`FinExtractPanel`).
  - **Auto-scoring**: the Risk Lab Model tab (ModelCard evidence, source and gate columns, RiskLab.tsx:1299-1575), and RATING_PD_MAP import inside Rule Packs (`PdCalibrationImport`) feeding the Calibration Impact Preview screen.
  - **AI CAM**: Credit Proposal and Proposal Commentary (`AiCamMemoPanel`).
- 4.2 **Status chip.** Use `ModuleStatus module="FinExtract" | "Auto-scoring" | "AI CAM"` in the Card's right slot:
  - online: `Badge ok` "<MODULE> · ONLINE"
  - offline: `Badge warn` "<MODULE> OFFLINE · BUILT-IN FALLBACK"
  - status unknown: neutral "<MODULE> STATUS UNKNOWN"

  This replaces "MODULE ONLINE" (FinExtractPanel:96), "AI CAM ONLINE" (AiCamMemoPanel:71) and "AUTO-SCORING ONLINE" (RiskLab:1386).
- 4.3 **Flow.** Use `ModuleFlow module verb modelCalled human note`, which renders GovFlow with "<MODULE> <VERB> · MODEL CALLED" or "<MODULE> <VERB> · NO MODEL CALLED" from the run's own flag. Before a run is READY, no lane is asserted; the status chip shows alone. This replaces the ad-hoc labels "· MODEL-MAPPED / RULE-MAPPED", "· MODEL / OFFLINE COMPOSER" and "· MODEL-ASSESSED".
- 4.4 **Offline fallback is labelled the same everywhere.**
  - Action label: "Use built-in <noun> (offline fallback)". Spreading.tsx:130 "Populate from built-in extraction (fallback)" becomes "Use built-in extraction (offline fallback)". AI CAM keeps "Use built-in drafter (offline fallback)".
  - Every object the fallback produced carries `FallbackBadge` ("BUILT-IN FALLBACK · NO MODEL") wherever it is shown: spread version, commentary entry, Auto-scoring row (the per-question built-in heuristic recommendation), and a hand-authored PD pack after an import.
  - The Credit Proposal fallback card title stays "Advisory commentary · built-in drafter (offline fallback)".
  - A module being offline never hides or weakens a human gate.
- 4.5 Module figures follow §3.4. FinExtract figures carry the statement currency (no INR default, FinExtractPanel.tsx:90). The source-page bbox overlay is a neutral highlight, not `--ai`. The AI CAM figures package renders as `DeterministicBadge "CPS FIGURES · DETERMINISTIC"` + `Unchanged "OF RECORD"`. Calibration imports never show an AI chip.

---

## 5. Status vocabulary — one `statusTone`, one `StatusChip`

**Evidence.** There are 15+ local tone helpers with conflicting maps (Structuring:21, Scf:20, SourceFeeds:37-55, CollateralJourney:26-37, DocIntel:88-109, Monitoring:12-22, Exceptions:14-20, Exports:40-59, DocGen:54, DocVersions:42, Execution:55, Covenants:20-28, Coi:15, DocCompare:17, PricingLab:528, RatingModifiers:49, WorkflowTracker:13, Casework:29-57). The same statuses render differently:
- DRAFT is purple, amber or blue depending on the page.
- HIGH is bad on Monitoring and Exceptions but warn elsewhere.
- OPEN is grey on Monitoring and amber elsewhere.
- `kind="err"` has no CSS rule, so CONFLICTED renders grey (Coi:15, Notifications:76, DocCompare:19).
- Casing is mixed: "pass", "breach", "priced" next to MAJOR and OPEN.

**Rules.** Render status only through `<StatusChip status="…"/>`. It shows the enum uppercased with spaces ("PENDING L1") and takes its tone from the single `statusTone`. A context-specific override needs `tone=` plus a comment (e.g. inbound-mail RECEIVED is warn "RECEIVED · AWAITING REVIEW", while an execution RECEIVED is ok).

| tone | statuses |
|---|---|
| ok | APPROVED, CONFIRMED, VERIFIED, DECIDED, AUTHORIZED, ACCEPTED, ADOPTED, APPLIED, COMPLIED, CLEARED, RELEASED, SIGNED, RECEIVED, COMPLETED, DONE, PASS, PASSED, AGREES, COMPLIANT, CURED, SETTLED, FINAL, FINALISED, CONVERTED, ACTIVE, LIVE, ENABLED, ONLINE, ELIGIBLE, SATISFIED, RECONCILES, FULLY_SEARCHED, MEETS_HURDLE, WITHIN_DP, STANDARD, STAGE_1, OK, STRONG, ADDED |
| warn | PENDING, PENDING_APPROVAL, PENDING_L1, PENDING_L2, PENDING_CONFIRMATION, SUBMITTED, REVIEWED, PROPOSED, IN_REVIEW, AWAITING, OPEN, DUE, DUE_SOON, ESCALATED, RE_KYC_DUE, STAGE_2, CONDITIONAL_APPROVE, REFER, DEFERRED, WAIVED, EXCEPTION_GRANTED, PARTIAL, PARTIALLY_SEARCHED, NOT_SEARCHED, ASSUMED_REGISTRABLE, SENT, CIRCULATED, WARNING, WARN, WATCH, STALE, DISAGREES, DIFFERS, CHANGED, OFFLINE, HIGH, MAJOR |
| bad | REJECTED, DECLINED, DECLINE, FAILED, FAIL, BREACH, BREACHED, OVERDUE, EXPIRED, BLOCKED, FROZEN, SHORTFALL, BELOW_HURDLE, CONFLICTED, WRITTEN_OFF, NPA, STAGE_3, SEVERE, CRITICAL, LOSS, EXIT, REMOVED, INSECURE, NOT_ELIGIBLE, DOES_NOT_RECONCILE, UNREACHABLE |
| info | DRAFT, NEW, RUNNING, DRAFTING, READY, PRICED, RECORDED, IN_PROGRESS, SCHEDULED, SUGGESTED, EXTRACTED, PREVIEW, UNLOCKED, MEDIUM, MINOR, INFO |
| neutral | WITHDRAWN, SUPERSEDED, CANCELLED, CLOSED, ARCHIVED, SKIPPED, NOT_APPLICABLE, NOT_CONFIGURED, NOT_IMPORTED, UNCHANGED, DISMISSED, OPTIONAL, DISABLED, UNKNOWN, NONE, DEFAULT, LOW |

The severity scale is CRITICAL/SEVERE → bad, HIGH/MAJOR → warn, MEDIUM/MINOR → info, LOW → neutral; a LOW priority is never green. **DRAFT is never purple.** Grades use `GradeBadge` only (Exports.tsx:47 duplicates it). `Badge kind="err"` and `Badge kind="ai"` are lint errors.

---

## 6. Loading, empty, error, degraded and success states

**Evidence.** On 10 of 14 Originate pages, and most others, `useAsync().error` is ignored, so a failure reads as a domain state:
- "No deals on the pipeline yet" (Deals:81)
- "Not rated yet" / "Deal not found" (DecisionCockpit:197,397)
- "Rate the deal first" (RiskLab:389), "Price the deal first" (PricingLab:255)
- "No active policies yet … every profile field is visible + optional" (BorrowerProfilePolicy:184)
- "Not a syndicated deal" (Syndication:93)
- the "Set structure" form shown on a 500 (Structuring:65)

Three pages crash on a failed fetch (Cad:104-106, Perfection:114-116, Execution:227-228). Dashboard shows "No exposures booked yet" while loading. Only IntegrationHub, LlmConfig, LlmUsage, Notifications, AuditLog, ICR, RatingQuestionnaire, RatingTransitions, CompanyRating, RarocRollup, TatReports and Casework render real errors. These are the model to follow.

**Rules.**
- 6.1 Every primary read goes through `<AsyncState q={…} what="covenants" isEmpty={…} empty={{title, sub, action}}>`, or `LoadingState`/`ErrorState` directly:
  - loading: skeleton with `aria-busy`, never empty-state copy
  - 401: handled by the shell
  - 403: RefusalNotice
  - 404: empty, where 404 means "none yet"
  - 409: conflict message
  - 502/5xx/network: `ErrorState` "Couldn't load <what>" with the server message and Retry
  - empty: `EmptyState` with an action that links to the resolving screen
- 6.2 Swallowing a read (`.catch(() => null | [] | {})`) is allowed only for a genuinely optional enrichment, and only if it renders `DegradedNotice` ("<source> unavailable — <section> not shown"), as CompanyRating does at :44-90. Mark it `allow optional-read`.
- 6.3 Empty-state copy may only claim "none exists" when the read succeeded. A plain muted sentence is not an empty state ("Nothing here right now.", RoleDashboard; "No votes yet.", Committee). A blank area below a picker is not an empty state either (Disbursement, Global Cash-flow).
- 6.4 Success goes to `ctx.notify(text)`. No page mounts its own `<Toast>`; seven do (SourceFeeds:63, CollateralJourney:41, Committee:27, Coi:29, DocCompare:33, DrawingPower:30, Annexures:49 (double), MonitoringArtifacts:150 (double), Escrow:22, GlobalCashflow:72, Exceptions:120). Validation errors go to `Field error=`, never a toast (RulePacks:170, Masters:315, BPP:133, ModelBuilder:903, FormulaBuilder:976, ApprovalRules:376).

---

## 7. Write actions

**Evidence.**
- Native dialogs appear 72 times. Cancelling still confirms on Cpt.tsx:70-75 (CPT approve) and DocIntel.tsx:244 (extraction confirm, which also drafts a spread).
- Canned payloads go into the audit trail: CAD docRef "DMS-1" (Cad:130), attestations all true with "all set" (Cad:173), "ok" (Cad:158), "DMS-PERF" (Perfection:142), "approved via UI" (Structuring:384, Scf:204), "ui authorise"/"via UI" (Disbursement:339,346), "manual" (Limits:331), "extension"/"rejected" (Covenants:224,298), "released from UI"/"acknowledged from UI"/"closed from UI"/"confirmed from UI" (CollateralJourney:286-513).
- Actors are fabricated: "credit.ops" (DrawingPower:53), "cad.officer" (Committee:54), voter typed as free text (Committee:21,99), owner default "rm.user" (Monitoring:103). Roles are free-text "claimed" (Coi:25, Committee:23).
- An amount is posted with an INR literal currency (Limits:316, Structuring:497,529).
- Only Counterparties (854-858, 1441-1447), RiskLab (74-90), Masters, BPP, ApprovalRules, Governance, Perfection and ICR explain SoD in advance. Everyone else shows a 4.2 s toast of the 403 text.
- Copy still tells users to "switch the actor selector": Governance:37,98, Copilot:31, Spreading:165, DealWorkspace:296,1400.

**Rules.**
- 7.1 Every write runs through `useAction().run(fn, {success, reload, confirm?})` and passes `ctx.actor`. No literal actor; never a typed voter or "claimed" role. Where an API needs a role, it comes from the server (`requiredAuthority`) or a Select limited to `ctx.roles`.
- 7.2 **Confirm before:**
  - any decision, approval, sign-off or vote
  - any write that changes a figure, record or limit of record (amendment approve, limit release, utilise/release, freeze, drawdown authorise/release, write-off, revaluation apply)
  - any book-wide or multi-record sweep (EWS scan-all, monitoring sweep, re-KYC sweep, rating-review sweep, SLA/auto-movement sweeps)
  - any destructive act (remove, withdraw, reverse, cancel, reject)
  - any governance switch (AI toggle, LLM provider save)

  Use `useConfirm()` (dialog; Cancel → no request). Drafts, advisory generation, idempotent exports and reads need no confirm.
- 7.3 **Reasons and inputs** are captured in the dialog's typed fields:
  - mandatory for reject, decline, reverse, withdraw, waive, override, supersede and exception
  - optional note for approve and confirm
  - dates use DatePicker; amounts carry an explicit currency (default = the record's currency)

  Attestations (CAD limit release) are explicit checkboxes the human ticks. Evidence references are typed, or picked from the deal's DMS documents. No canned text (lint `no-canned-payload`).
- 7.4 **SoD pre-check.** When the client knows the maker, creator, proposer, drafter, ingesting actor, confirmer, owner or router, the action renders as `GateButton allowed={…} reason="You submitted this — a different person must approve (SoD)"`. The reason is visible text, not only a tooltip. The server stays authoritative.
- 7.5 **403 is a governance message.** `useAction` routes 403 to `notify(msg, "sod")` (styled HumanBadge "SEGREGATION OF DUTIES", 7 s) and exposes `refusal` for an inline `RefusalNotice` at the action. 409 reads "Already decided / changed since you loaded it — reload". No copy mentions an actor selector: identity is the verified login (App.tsx:700).
- 7.6 `Button type="button"` by default (Login.tsx:93,105 double-submits). Allowed `kind`: default, `ghost`, `subtle`, `danger`. `primary` and `ok` are not kinds (AiCamMemoPanel uses `kind="ok"`). `size="sm"` replaces the roughly 20 hand-sized `style={{fontSize:11,padding:'3px 8px'}}` buttons.

---

## 8. Tables, data display and numbers

**Evidence.**
- There are 174 raw tables, wrapped three different ways or not at all.
- `className="table"` and `"tbl"` have no CSS (ModelBuilder, FormulaBuilder, RatingQuestionnaire, RatingExplain, CalibrationPreview, AiCamMemoPanel).
- Masters hand-rolls search and paging.
- Mis puts the full DataTable toolbar on 2-row breakdowns.
- Reference numbers wrap mid-token ("HLX-/2026-/E9PWYQ").
- The same figure reads "₹8,886.6 Cr" on Dashboard and "88.87 Bn" on MIS, and "800 Mn" vs "₹80 Cr" on the same Cockpit screen. PD reads 12.0000% on Company Rating and 12.00% elsewhere.
- Text values sit in 28 px Stat tiles ("CREDIT_COMMITTEE", "no", "Qualitative assessment").
- `Stat tone="bad"` is a no-op (CollateralJourney:174, Mis:276, Disbursement:977), so breaches render as healthy.

**Rules.**
- 8.1 Record lists use `DataTable`. Small fixed breakdowns (≤ 12 rows, no paging need) use `DataTable minimal`, which has no toolbar and no pager. Raw `<table>` is allowed only, with `allow raw-table — <reason>`, for: (a) matrix or grid editors (spread grid, rating-transition matrix, proforma years, BPP field grid, Model/Formula/ApprovalRules/RulePacks editors, the UBO editor, the ICR renewal draft); (b) a tree table (RAROC roll-up ladder). Every allowed raw table sits inside `<TableScroll>`.
- 8.2 Key/value facts use `KeyValue` (div.kv), never `table.kv` (RiskNotes:182, Notings:173, Srm:159, IpNotes:217). Stat tiles hold numbers, grades or ≤ 10-char codes and sit in `StatGrid`; text facts go in KeyValue. Stat `tone` is `ok|warn|bad`.
- 8.3 References render with `.ref` (mono, nowrap). Numeric columns are right-aligned (`align:"right"` / `.num`). The selected row uses `rowClassName → "is-selected"`, not `.rowlink.active`, `.rowlink.selected` or an inline style.
- 8.4 **Numbers.** Money always uses `fmt.money(v, ccy)` with the record's currency. The book uses the reporting currency the API returns, never a bare number and never the implicit INR default (Structuring:155-643, CollateralJourney:169-181, Disbursement:833-872, DrawingPower:51). PD uses `fmt.pct(pd, 2)`; calibration and PD-delta tables may use 3 dp, stated in the column header. Notch movement uses `fmt.notchMovement` only (RatingExplain.tsx:185 prints the legacy inverted sign). Dates use `fmt.date`/`fmt.dateTime`, never `toLocaleString` (RiskLab:536, CompanyRating:99, DocIntel:528).
- 8.5 No fabricated figures. Milestone % by status (Disbursement:631-633), sample financials with invented provenance (Spreading:14-30) and demo-prefilled inputs (DrawingPower:22-27) are removed, or shown with `SimChip "DEMO DATA"`. A figure never gets the measured-provenance styling.

---

## 9. Forms, inputs and rich content

- 9.1 Use `Select`/`CodeSelect`, never a raw `<select>` (64 in 32 files). Master-driven vocabularies come from CodeSelect or config. This covers IpNotes:16-18 (offers AE-CBUAE, which onboarding excludes), Scf:18, SourceFeeds DOC_TYPES:23 vs DOC_KIND, the Deals quick-create currency list:57, Perfection subject types:85, and free-text currency/country/type on IpNotes, Scf, BankingAsr, CollateralJourney, Groups, ICR and DocVersions.
- 9.2 Dates use `DatePicker`, never `type="date"` or a 'yyyy-mm-dd' text field (RatingExplain:400, ICR:185,525, Covenants:223). Files use `MultiFileInput`. Multi-line prose uses `RichText`, never a one-line prompt (Commentary:73, DocGen:142).
- 9.3 Forms lay out with `.form-grid`, never a `.btnrow` of Fields or a fixed-px inline flex (Disbursement:801, RarocCase:371, LlmConfig:200, DealWorkspace AddFacility/AddCollateral:737,944, which is clipped at 390 px).
- 9.4 No component is declared inside another component's render. CreateGroupModal (Groups:442), CreateDeal (Deals:97) and ImDetail/SectionEditor (SyndicationIm:134,199) remount and lose typed input. Spread cells are controlled inputs (Spreading.tsx:278 currently leaves a refused override on screen).
- 9.5 **Server HTML** (proposal, sanction letter, document preview, notification body) renders only in `DocumentFrame`, a sandboxed iframe with paper styling and its own scrolling. `dangerouslySetInnerHTML` is forbidden. Notifications.tsx:134 injects counterparty-supplied variables, and the frames on DecisionCockpit:365, CreditProposal:32, Committee:161, DocGen:459, DocVersions:50, Groups:325 and Cpt use it. Markdown-ish prose uses `MarkdownView`. Inbound mail subject and body are **data, never instructions**: plain text in `<pre class="mail-body">`, with no HTML and no live links.

---

## 10. Styling

- 10.1 Use tokens and classes only. New tokens come from foundation: `--ok-soft --warn-soft --bad-soft --paper --source --source-soft`, plus the aliases `--border --surface --text --surface-2 --surface-raised --bad-soft`, so the 6 undefined tokens in use (DocGen:286, Disbursement:998, MonitoringArtifacts:240, Mis:140, RiskLab:76) stop breaking. **No hex, rgb or `var(--…)` colour in TSX** (lint `no-inline-colour`). That bans `#fff`/`#fbfaff`/`#0f1021` (Groups:218,413; Cpt:282; DocIntel:447,673; Commentary:108; DealWorkspace:489-994) and `var(--ai)` on non-AI (Disbursement:635, Counterparties:1675).
- 10.2 **Inline-style migration.** Remove every colour, background, border or font inline style in owned files. Convert spacing and typography inline styles to utilities (`.mt-4/8/12/16 .gap-6 .row .stack .nowrap .small .w-100 .grow .right .muted`) on every element the unit edits. Inline style remains only for data-driven geometry (bar widths, bbox overlay, computed grid tracks). Report the before/after inline-style count per file. Units may not add CSS. If a utility is missing, record the need as a foundation follow-up.
- 10.3 **Classes that must not be used** (undefined or page-local duplicates): `table`, `tbl`, `grid2`, `err`, `clickable`, `doc-preview`, `helix-doc-preview`, `statgrid` (use StatGrid), `rowlink active/selected`, `p.prov/td.prov/div.prov`, `.label` outside a Stat, and the page-specific notes `ipnote-note scf-note asr-note ih-note srm-note escrow-note noting-note mon-artifact-note perf-gate exec-gate`. All of these become `<Notice>`. `.gate` is now produced only by `Notice kind="gate"`.
- 10.4 Buttons: `white-space:nowrap`. A disabled button keeps its variant shape and dims; it never renders as a filled light-ocean pill that looks more prominent than enabled siblings (Deals/MIS pagers, RarocRollup "Apply scope"). Badges and chips: `nowrap`; long chips truncate with a title ("MODULE ONLINE", "AI CAM ONLINE" and "8 pending" wrap today). Segmented toggles use `Tabs`, never hand-built `btn/btn subtle` rows. AuditLog's actor-type toggle cannot show its selected state at all (AuditLog:107; styles.css:338-341).
- 10.5 Dark theme is out of scope. Do not add `prefers-color-scheme` blocks in pages.

---

## 11. Terminology (glossary)

| Concept | Use | Do not use (evidence) |
|---|---|---|
| A credit application, from origination on | **Deal**; field label "Deal"; option `HLX-2026-XXXXXX · <Counterparty> · <STATUS>` | Application (RiskLab, Projections, PricingLab, RatingQuestionnaire, RatingModifiers, Disbursement:523), Deal reference (Customer360:22, DocGen:224), Deal (subject), Approved deal, Select deal |
| Reference placeholder | `HLX-2026-XXXXXX` | APP-123, APP-000123, CP-123 (AuditLog:88,115; Notings:131) |
| The legal entity | **Counterparty** (CIF shown as meta) | Borrower (Syndication:61), Obligor ref (CollateralJourney:156) |
| Subject-type labels | Counterparty, Deal, Facility, Collateral, Exposure (`subjectTypeLabel(code)`) | Application, OBLIGOR, mixed sets (Srm:120 vs MonitoringArtifacts:162 vs Escrow:151) |
| Identity | "Signed in as <actor>" (topbar); gate copy "You (<actor>) raised this…" | Acting as, This session acts as, audited under, Voter (X-Actor), actor selector |
| Maker action | **Submit for approval** | Propose policy (maker-checker), Submit draft for sign-off, Propose new |
| Checker on a submission | **Approve / Reject** | — |
| Human gate on an advisory output | **Confirm / Reject** → CONFIRMED/REJECTED | Approve when the status is CONFIRMED (Cpt:142, Commentary:152) |
| Admitting external data | **Accept / Reject** → ACCEPTED | Apply (Counterparties:957) |
| Taking a machine recommendation | **Adopt / Discard** | — |
| Rule-pack signatures | **Sign off (1 of 2 / 2 of 2)** | — |
| DoA outcomes | Approve · Approve with conditions · **Decline** · Refer back | Reject for DECLINE (DecisionCockpit:30), raw codes (Committee:102) |
| Authorisation | **Authorize** (matches AUTHORIZED) | Authorise, CAD authorise |
| Commentary | **Proposal commentary**; AI CAM sections: **AI CAM narrative**; fallback: **Built-in drafter (offline fallback)** | AI Commentary, AI Narrative Commentary, Advisory commentary as a capability name |
| Grade | **Grade of record**; **Model grade** | Final grade, Authoritative grade |
| Hurdle | **Meets hurdle / Below hurdle** (MEETS_HURDLE/BELOW_HURDLE) | clears hurdle, BELOW HURDLE — escalate |
| RAROC families | **RAROC · at origination**, **RAROC · granular**, **RAROC · actual** | Projected (ambiguous), Existing (tracked actual), Latest actual |
| Model rows | **Parameters** | questions (ModelBuilder banner, CRUMB) |
| Model answer confirm | **Confirm model answers** (Risk Lab Model tab and Rating Questionnaire) | Confirm model / Confirm questionnaire |
| Days on book | **Days on book** | Pipeline ageing (Dashboard:192) |
| RAG | Risk Lab only: **RAG band (advisory)** | RAG on Escrow; there it is "Budget variance band" |
| Report screens | **Book MIS**, **TAT · Operations Reports** | two "MIS" entries (App.tsx:188,196) |
| Exceptions | **Exceptions · Ticklers** (cross-module rollup) vs **Monitoring · MER** (deferrals & renewals) | — |
| Portal | **Counterparty portal** | Customer Portal, Secure Portal, Customer / vendor Portal |
| Create | "+ New <thing>" (ASCII +) for the full form; "Quick create" for QuickCreate | ＋ (full-width), New counterparty without + |
| Governance key | **Capability** | agent, tag (LlmUsage, LlmConfig:192) |
| Advisory | only for non-binding outputs not of record | pricing of record "advisory only", "advisory records" for human-gated records |
| Simulated data | `SimChip` | " · simulated" muted text (SourceFeeds:108) |
| Copilot | **Credit Intel** everywhere | Conversational Credit Intel, assistant, copilot |
| Abbreviations | Acknowledge, False positive | Ack, False+ |

---

## 12. Navigation IA

Groups follow the lifecycle. Every item keeps its **legacy role-scope group** (role-scope.ts and the ROLE_WORKSPACE master records are keyed by the old titles), so the RBAC-shaped nav does not change while the display moves. Appended push-blocks (App.tsx:226-363) are folded into one registry literal.

1. **Overview**: My Workspace · Portfolio Dashboard · Credit Intel
2. **Counterparties**: Counterparties · Borrower Groups · Client Planning · Source Feeds · IP Notes
3. **Originate**: Deal Workspace (new nav item) · Deals · Deal Structuring · Financial Spreading · Document Intelligence · Banking ASR · Collateral Journey · Supply-Chain Finance · Syndication · Syndication IM
4. **Assess**: Risk Lab · Rating Questionnaire · Rating Modifiers · Projections · Risk Notes · Pricing Lab · RAROC Cases
5. **Decide**: Credit Proposal · Proposal Commentary (new nav item) · CAM Annexures · Document Compare · Decision Cockpit · Committee Room · Conflict of Interest · Notings
6. **Document & Disburse**: CAD · Documentation · Doc Generation · Doc Versions · Document Execution · MOE Perfection · Disbursement · CPs · Drawing Power
7. **Limits**: Limits · Country ICR Review
8. **Monitor**: Monitoring · MER · Covenants · SRM · Renewals · Monitoring Artifacts · Escrow Monitoring · Exceptions · Ticklers · Customer-360 · Exposures · Global Cash-flow
9. **Report**: Book MIS · Ad-hoc Reports · Rating Transitions · Company Rating · RAROC Roll-ups · Downstream Exports
10. **Workflow**: Delegation · Casework · Workflow Tracker · TAT · Operations Reports
11. **Configure & Govern**: Jurisdictions & Rule Packs · Calibration Impact Preview · Master Data · Borrower Profile Policy · Model Builder · Formula Builder · Approval Rules · AI Governance · LLM Configuration · LLM Usage · Integration Hub · Notifications · Audit Trail

Non-nav routes: `portal` (token link, external shell) and `notfound`. Overview and the active group are expanded by default; the rest are collapsed. Nav labels are the page titles; card titles never restate them.

---

## 13. Cross-module links — every finding links to the screen that resolves it

**Evidence.** Only DealWorkspace's Open-in chips, Deals, DecisionCockpit (Customer-360, Committee), CreditProposal (workspace), Exposures→Customer-360 and Mis→Exposures navigate anywhere. None of the 12 post-sanction pages calls `nav`. Copy names screens without linking them ("see Doc Intelligence", "review & confirm it on Spreading", "in Deal Structuring", "confirm in Doc Generation", "see Monitoring · MER"). Converted, linked or referenced records are dead text (IpNotes:228, Scf:251, Groups:349, BankingAsr:228, CollateralJourney:309, RarocCase:652).

**Rules.**
- 13.1 Any copy that names another screen is a `NavLink`. Any reference to another record is a `SubjectLink` via `routeFor(type, id)`. Master records use `routeForMaster(type, id)`: MODEL_DEFINITION→Model Builder, FINANCIAL_TEMPLATE→Formula Builder, SCORING_APPROVAL_POLICY→Approval Rules, BORROWER_PROFILE_POLICY→Borrower Profile Policy, AI_GOVERNANCE→AI Governance, REPORT_DEFINITION→Ad-hoc Reports; otherwise Master Data `type:`.
- 13.2 **Finding → resolver** (required):

  | Finding | Resolver |
  |---|---|
  | EWS signal (Dashboard, My Workspace, Customer-360, Workspace) | Workspace `section:monitor` (disposition) |
  | Monitoring-sweep escalation, write-off awaiting authority | Workspace `section:collections` |
  | Covenant breach, waiver/extension request, certificate disagreement | Covenants (`schedule:`/`assessment:`) |
  | CP gate blocker | its CP row, or CAD `case:` |
  | Unconfirmed FI rating (ICR), expired rating, re-rate flag | Risk Lab `tab:rating` |
  | Below hurdle (Cockpit) | Pricing Lab exceptions |
  | Not routed (Cockpit) | Workspace `section:approval` |
  | No / unconfirmed spread (Projections, Covenants testing, Formula dry run) | Financial Spreading |
  | Not rated (Rating Modifiers, Capital, covenant library) | Risk Lab |
  | Confirmed doc extraction | Financial Spreading (drafted spread) or Counterparty `tab:suggestions` |
  | Inbound-mail promoted document | Document Intelligence `doc:` |
  | Prior-charge finding, pending revaluation | Collateral Journey `holding:` |
  | Pending master approval | owning screen (`routeForMaster`) |
  | Pending noting / pricing exception | Notings / Pricing Lab focus |
  | Sanction letter draft | Doc Generation `doc:` |
  | MER item | Monitoring `item:` |
  | SLA breach / committee gate blocked | Workflow Tracker `stage:` |
  | Stage notification failed | Notifications |
  | External rating pending acceptance | Counterparty `tab:external-ratings` |
  | Ownership transfer | Counterparty header |
  | Drawing-power shortfall | Exceptions / Disbursement |
  | AI capability off | AI Governance `capability:` |
  | Calibration draft | Calibration Impact Preview |
  | Query / RFI | read-only thread on My Workspace (`query:`) |

- 13.3 **Chains that must link both ways:**
  - Counterparty ↔ Deals (`counterparty:` filter, "+ New deal for this counterparty") ↔ Customer-360 ↔ Limits
  - Groups ↔ Global Cash-flow ↔ Projections `tab:consolidated`
  - Spreading → Risk Lab → Pricing Lab → Credit Proposal → Decision Cockpit ↔ Committee Room ↔ Conflict of Interest
  - Structuring ↔ Syndication ↔ Syndication IM
  - Doc Generation → Document Execution → Doc Versions → Document Compare
  - CAD → Disbursement → Limits
  - Monitoring ↔ SRM ↔ Notings
  - Risk Lab Model tab ↔ Rating Questionnaire
  - Rule Packs ↔ Calibration Impact Preview

  The Deal Workspace "Modules for this deal" row is generated from the registry (`dealScreens()`), so it cannot drift. It adds the missing Covenants, Credit Proposal, Limits, Monitoring, Exceptions, Company Rating, RAROC Roll-ups, Collateral Journey, Risk Notes and Workflow Tracker (DealWorkspace.tsx:86-99).
- 13.4 Row-level deep links keep the row's identity (`focus`). Landing on a module root without the row's ref is a defect (RoleDashboard.tsx:188-335).

---

## 14. Responsive rule (390 px)

**Evidence.**
- `html,body{overflow-x:clip}` at ≤ 980 px hides overflow rather than fixing it. Content is wider than the viewport on 69 of 74 routes (body 404–605 px), mostly because the hidden InfoDot popover still takes part in layout.
- On desktop, Copilot (1464 px), Risk Notes (1450 px) and Model Builder (1515 px) scroll horizontally.
- Real content overflow: Report Builder `.rb-palette` (406 px), Deal Workspace kv values, the AddFacility/AddCollateral rows (clipped), the ICR renewal table (about 700 px), and Disbursement:801.
- The Credit Intel FAB covers table action columns, and Cockpit's sticky decision bar covers the split.

**Rules.** At 390×844 **and** 1440×900, with the overflow clip disabled for measurement and the header InfoDot opened, `document.body.scrollWidth ≤ innerWidth + 1`, and no element inside `.content` extends past the right edge unless it sits inside a scroll container. In addition:
- Tables scroll only inside DataTable or TableScroll, which shows an edge-shadow scroll cue.
- Form fields stretch to 100%; no fixed-px control over 160 px outside a TableScroll.
- Popovers, DatePicker and EntityPicker menus clamp to the viewport.
- Fixed and sticky elements never permanently cover content: the FAB is compact at ≤ 980 px with reserved bottom padding, and Cockpit's decision bar is not sticky at ≤ 640 px.
- Chrome above content is ≤ 120 px.
- Tap targets are ≥ 40 px.

---

## 15. Enforcement

**Lint** (`frontend/scripts/ui-contract-lint.mjs`, foundation-owned; rules accept `allow` comments):
- `no-native-dialog`, `no-ai-tint` (Badge kind ai, `var(--ai`), `ai-badge-needs-reason`
- `govflow-lane`, `govsplit-lane`
- `no-badge-err`, `no-inline-colour`, `no-undefined-class` (§10.3)
- `no-raw-select`, `no-native-date`, `no-raw-file-input`, `no-raw-table`
- `no-html-injection`, `no-swallowed-read`
- `no-fabricated-actor` (any ACTORS literal outside Login), `no-canned-payload` (§7 list)
- `no-filter-in-ref`, `no-local-toast`, `no-local-ref-state`
- `one-page-header` (routed files), `no-gov-banner` (except via PageHeader banner on risklab, pricinglab, cockpit)
- `button-kinds`

**Sweep** (`frontend/e2e/ui_contract_sweep.mjs`, needs the stack + Vite). Per route, at both widths:
- exactly one `.page-header`, whose `h1` equals the registry label
- the §14 overflow check, with the InfoDot opened
- no console or page errors
- no `.badge.err` or `.badge.ai`
- for deal-scoped routes, after visiting another deal-scoped route: `.deal-bar` shows the sample deal, the topbar deal chip is absent, and the URL hash carries the ref

**Review checklist** (contract review step): lanes truthful per §3.2; every human gate reachable and marked; every finding linked (§13.2); module chips and fallback labels per §4; glossary per §11.

---

## 16. Foundation API (what page units code against)

See `foundationUnit.newPrimitives` for the exact signatures. All are backward compatible except three deliberate default changes, which units fix on their own pages:
- GovFlow without `lane` or `modelDrafted` renders NOT STATED on its left half.
- GovSplit without `modelDrafted` or `advisoryLane` renders NOT STATED.
- ExplainCard without `modelDrafted` renders NOT STATED.

**Shared exports units must keep stable** (cross-unit imports):
- `CalibrationChip({rating, compact})`, `calibrationLabel` and `openCalibrationPreview` from CalibrationPreview.tsx (used by DealWorkspace and RiskLab)
- `PROFILE_POLICY_FIELDS` and `PROFILE_TAB_DEFS` from Counterparties.tsx (used by BorrowerProfilePolicy)
- `JsonDiff`, `NumberInput`, `PayloadView`, `PayloadEditor` and `RationaleBox` from config-forms.tsx (used by Model Builder and Formula Builder)
- `CommentaryPanel` from Commentary.tsx (used by CreditProposal, same unit)
- `RatingExplainPanel` (used by RiskLab, same unit)
