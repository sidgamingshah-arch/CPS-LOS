# Helix UI consistency contract — v1 (seamless across modules)

Binding on every unit of the "UI seamless across modules" workstream. The **foundation unit lands first**; page units code only against the foundation APIs (§16 of this contract — the APIs **as landed**, which supersede `foundationUnit.newPrimitives` in the plan where they differ) and never against another page unit's files. The thesis the UI must make visible and *true* on every screen: **AI where it helps · Humans where regulation demands · Deterministic figures throughout.**

> **Revision note (foundation landing).** This text incorporates the 35 critic corrections at the end of `docs/UI-REDESIGN-PLAN.md` wherever they change a rule here (they are marked "critic N"). Where the plan and this contract still disagree, **this contract wins**.

Evidence references are `File.tsx:line` from the four page audits, the backend-surface map, and the visual sweep (75 routes × 1440/390 px, deal HLX-2026-E9PWYQ). Counts are from a grep over `frontend/src/pages` at contract time: 72 native `prompt/confirm` calls in 36 files, 174 raw `<table>`s in 64 files, 83 swallowed reads (`.catch(() => …)`) in 32 files, 19 `Badge kind="ai"` in 12 files, 15 `className="stack"` in 13 files, 10 `dangerouslySetInnerHTML` in 9 files, 24 pages seeding a local deal state from `ctx.ref`, 1,074 inline `style={{}}`.

---

## 0. Definition of done (every page unit)

1. `cd frontend && npm run build` (tsc -b + vite build) passes.
2. `node scripts/ui-contract-lint.mjs --strict <owned files>` exits 0 (rules in §15). An exception must be written on the line (or line above) as `// ui-contract: allow <rule> — <reason>` (JSX: `{/* ui-contract: allow <rule> — <reason> */}`).
3. `node e2e/ui_contract_sweep.mjs --routes=<owned route keys>` passes at 1440×900 and 390×844 (assertions in §15). Run `node e2e/contract_fixtures.mjs` first when an acceptance item needs a fixture subject (critic 32).
4. `npm run e2e:browser` (existing smoke) passes. It navigates by URL hash and asserts every screenshot shows its own screen (critic 1). On Counterparties the full-create button must read `+ New counterparty` (until it does, the smoke reports a page-unit WARN).
5. No backend file changes in any page unit. Nothing in the figure path changes, so `scripts/e2e_smoke.py` is untouched and must stay green. If an endpoint lacks a flag the UI needs, render the honest third state (§3.2) and record a backend follow-up; do not invent the flag.
6. Every write passes `ctx.actor`. There are no literal actor strings, no canned payload text and no `window.prompt/confirm`. Every 403 renders as a governance refusal (§6).
7. Inline-style count in owned files does not rise above `frontend/scripts/inline-style-baseline.json` (`--strict` enforces it; `node scripts/ui-contract-lint.mjs --inline-styles <files>` reports before/after), and no colour-bearing inline style remains (§10, critic 30).
8. A new routed screen declares its `JOURNEY` place in `frontend/src/case-stages.ts` (lint `journey-place`, §12.1). The case-mode sweep checks C1–C8 pass on its route (`ui_contract_sweep.mjs --nav=case,modules`, §15).

---

## 1. Page shell — one `PageHeader` per routed screen

**Evidence.** Five header patterns in Overview/Configure: gov-banner+h3 (Copilot.tsx:8, Governance.tsx:74, LlmConfig.tsx:119), gov-banner+strong (ModelBuilder.tsx:948, FormulaBuilder.tsx:1001), `.rolehome-hero` (RoleDashboard.tsx:80), `.portal-head` (Portal.tsx:97), and an intro Card (RulePacks.tsx:40, Masters.tsx:156, …). Four patterns in Originate and four in Assess & Decide. Seven post-sanction pages restate the topbar title under a different name ("Document Generation" vs nav "Doc Generation", "Pre-disbursement workflow" vs "Disbursement · CPs"). Dashboard and Mis have no header at all (Dashboard.tsx:106, Mis.tsx:39). Banner pages show two ⓘ (App.tsx:671 + the banner InfoDot). Commentary is titled "Deal Workspace" (App.tsx:591). At 1440 px the topbar is about 164 px tall, its titles wrap to 2–3 lines and the deal chip becomes a 3-line pill. On a phone, about 290 of 844 px is chrome.

**Rules.**
- 1.1 Every routed screen renders exactly one `<PageHeader>` as the first child of its root `<div className="grid">`. Panels mounted inside another screen (FinExtractPanel, AiCamMemoPanel, RatingExplainPanel, PdCalibrationImport) render none. **The case frame is not a page header**: `.case-frame` is shell-owned, sits inside `.content` above the routed page, and never contains a `.page-header` or an `h1` (its counterparty name is a `p.case-head-title`).
- 1.2 **Title** = the screen registry label (`screens.ts`). A page passes `title` only for a sub-view. **No Card may restate the title or purpose.** Delete the intro Cards named above; their controls move into the header's context or actions slot.
- 1.3 **Purpose** is one line (≤ 140 chars) from the registry. Longer explanatory copy goes in the registry `info` and renders as the header's single InfoDot. The topbar carries no InfoDot.
- 1.4 **Lanes.** The page declares which governance lanes it carries: `lanes={["ai"|"human"|"det"|"source"]}`. Declare `ai` only where a model-capable output is hosted, and pass `aiCapability="<key>"` (defaults to the registry's). The lanes are recorded on the header as `data-lanes` and are **not drawn as chips** (docs/NAV-REDESIGN.md §2.4 — the provenance a user needs is on each output); the one page-level AI state shown is **AI suggestions off** (neutral status) when governance has switched the page's capability off. The shell reads the provider into `ctx.llmProvider` and **keeps it fresh** — `ctx.refreshAi()` / `ctx.refreshLlm()`, the `LLM_CHANGED_EVENT` that `llm.saveConfig` fires, and a throttled re-read on window focus — so a switch to `none` never leaves "AI · ADVISORY" on screen until a reload. Per-object truth still comes from the object chips (§3).
- 1.5 **Context row.** `context="deal"` renders the DealContextBar (§2). `context="counterparty"` renders the CounterpartyContextBar. A record-scoped page passes its labelled `EntityPicker` as the context node. Book and config screens pass nothing, or a jurisdiction or type picker.
- 1.6 **Actions.** At most two primary Buttons — a "primary" Button is a `Button` with **no `kind`** (critic 17); lint `header-actions` counts them in the `actions` slot. The rest are `ghost`/`subtle`. Book-wide or governance actions go here, never in a Card right slot (the four "Generate" buttons on IntegrationHub.tsx:307 and Exports.tsx:252 are the bad cases).
- 1.7 **No banner header.** The dark hero variant is retired with the rest of the pitch chrome (docs/NAV-REDESIGN.md §2.4); Risk Lab, Pricing Lab and the Decision Cockpit use the standard header, and lint `no-gov-banner` refuses the class anywhere. Earlier, every other gov-banner had already been removed: Groups, CPT, Copilot, RAROC Cases, Risk Notes, Rating Questionnaire, Rating Modifiers, Governance, LLM Config, Projections, Workflow Tracker, ICR, Report Builder, Model Builder and Formula Builder.
- 1.8 **Topbar** (foundation). No breadcrumb: the page title names the screen, and the shell names it in the browser tab (`document.title` = `<registry label> · Helix`, through the nomenclature) — the screen-identity check every browser suite uses. Left: the search launcher (⌘K) and a compact active-deal chip (one line, ellipsised, shown only while **no DealContextBar is mounted** — critic 13; in case navigation it opens the case's active stage hub). Right: the **DEMO pill** (the DEMO ENVIRONMENT notice; its gateway warning — No token required · Auth mode unread · IdP not confirmed — is on the pill in words, the full notice opens on a click; it renders nothing under the bank's identity provider), the RBAC posture chip **only while the posture is fail-open**, **Credit Intel** (the dock's launcher, rendered into the bar), the bell, and the **account menu** behind the avatar (who is signed in and their roles, By case / By module and Reset, Logout). No governance triad, no promise strip and no banner under the topbar: the shell carries no product slogans (docs/NAV-REDESIGN.md §2.4, §2.5). Budget: one row ≥ 1280 px; ≤ 120 px of chrome above content at 390 px (one row there too; the deal chip takes a second row only when shown).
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
- 2.2 **One deal picker.** On deal-scoped screens `PageHeader context="deal"` renders the DealContextBar: an EntityPicker labelled **Deal**, options `HLX-2026-XXXXXX · <Counterparty> · <STATUS>` with recent deals first. Beside it go deal facts (counterparty, StatusChip) and links **Deal Workspace →** and **Customer-360**; the case facts of §2.2a sit beneath them. A screen that works only on some deals passes `dealFilter` plus `dealFilterLabel` — and uses the **shared predicates only** (critic 15): `isSanctionedDeal` / `SANCTIONED_LABEL` ("approved deals": APPROVED, CONDITIONALLY_APPROVED, DISBURSED) for CAD, Disbursement and Drawing Power; `useSyndicatedDeals().filter` / `SYNDICATED_LABEL` for Syndication and Syndication IM. If the active deal is not eligible, the bar says so ("HLX-… is PENDING APPROVAL — this screen works on approved deals") and the body shows `RequireDeal`'s empty state. **The active deal is never silently replaced**, and never auto-selects the first deal in the list (Groups.tsx:42, Cpt.tsx:36, WorkflowTracker.tsx:66). The deal list is session-cached; `reloadDeals()` invalidates it after a create, and `setDeal(ref)` for an unknown ref refetches (critic 35). **Inside the case frame** the DealContextBar renders nothing — except `DealEligibilityNotice` for an ineligible deal on a filtered screen — and the case head `.deal-bar.case-head[data-deal][data-locked]` is the one deal context. A deal picker appears only behind its **Switch deal** (built with `dealPickerItems`, the same list as the bar's). The head keeps **Full case file →** (Deal Workspace) and **Customer-360**. `RequireDeal` inside a frame never says "pick one in the Deal picker above": an ineligible deal reads "<ref> reads <STATUS> — this screen works on approved deals; see Review & sanction for where the decision stands".
- 2.2a **Case facts** (REVIEW-ASSESSMENT 4A.5 / 4A.7, the interim client-side header; `case-header.ts`). Under the picker, one compact wrapping row (`.case-facts[data-case-facts]`, one `.case-fact[data-fact]` per fact, its basis as the title and all of them behind one InfoDot for touch):
  - **PROPOSED** — the deal total exactly as decision routing counts it. Routed: the decision's own `routingBasis.dealExposure` in `routingBasis.currency` (the DOA_MATRIX currency), with `dealExposureInDealCurrency` beside it when the deal currency differs. Not routed (or a legacy decision with no basis): the origination envelope's `totalProposedAmount` (main-line facilities only; sublimits and interchangeable groups are carved inside their parent and never added) in the deal currency; a deal with no proposed facility quotes its requested amount (what routing counts for it); `FX_UNAVAILABLE` or no stated basis reads **Not stated** with the reason and the per-currency totals. A decision read that fails reads Not stated — never a "not routed" guess.
  - **EXISTING** — `routingBasis.obligorAggregate.otherLiveExposure` (the obligor's other live credit decisions at routing) in its stated currency; otherwise **Not stated**. **INCREMENTAL** is not computed until the application records a request type and parent (4A.3); the InfoDot says so.
  - **GRADE** — the grade of record (risk summary), "unconfirmed" while it is; **AT SANCTION** — the approving decision's own `finalGrade` (pinned at routing), shown only where it differs from the grade of record, **NOT STATED** when an approving decision records none.
  - **RATING** validity from `RatingValidity` (`Valid to <date>`, the rung, expired, not configured, no confirmed rating), naming the confirmed rating it belongs to when that is not the grade of record.
  - **In the case frame** the same facts render as three cards — EXISTING → PROPOSED · CURRENT OWNER · TASK · RATING · VALIDITY — inside ONE `.case-facts[data-case-facts]` wrapper (a `<details>`, closed at ≤ 640 px, remembered under `helix.case.cards`), with exactly the same `.case-fact[data-fact]` / `data-state` / `data-source` / `data-amount` / `data-currency` / `data-value` attributes, sharing the header's reads. The owner card adds `data-fact="owner"`: an open queue item's assignee; else the Next-action owner role, labelled "(role, from the next action): no queue item names a person"; else **Owner not tracked yet**.
  - Figures are quoted, never re-derived, and never added together or across currencies. A failed read is a DegradedNotice naming the source. The Deal Workspace repeats the same derivations in its **Case header** card with each basis visible, plus **Current owner · task**: an owner only from an OPEN / ASSIGNED WorkItem on the deal (the rows My Workspace reads), never from a workflow-engine stage item (P0-1b) or from a decision / rating approval item whose act is already recorded; none left reads **Owner not tracked yet** with an InfoDot saying why.
- 2.3 **Counterparty context.** `ctx.cp` holds a counterparty reference. It is explicit, or derived from the active deal's `counterpartyRef`. Counterparty-scoped screens use `PageHeader context="counterparty"` (CounterpartyContextBar) and `useCounterparty()`. These are Counterparties, Cpt, Source Feeds, Limits (CIF = reference), Collateral Journey and SCF anchors. Choosing a counterparty on Counterparties carries it to CPT, Limits, Source Feeds, Collateral Journey and IP Notes. **Case framing:** a counterparty screen frames only when `ctx.cp` is unset or equals the deal's `counterpartyRef`; an explicit other counterparty renders it unframed, with today's picker and the mismatch Notice. Inside a frame the bar is read-only (name · CIF · "from deal <ref>") with **Another counterparty…** revealing the picker; picking one unframes the page without remounting it.
- 2.4 **Record-scoped screens.** Where records belong to a deal (CAD case, Perfection case, Execution package, Annexure, Banking ASR, Risk Note, Syndication IM, workflow instance), the header carries the DealContextBar and the body lists that deal's records, with Tabs **This deal | All open** (the inbox). Clicking a row in "All open" calls `ctx.setDeal` and selects the record. The deal's single record auto-selects. On a framed record-deal screen an "All open" row switches the case: the frame follows and says so in one polite status line ("Switched to <ref> (was <prev>)"). Where records are not deal-owned (IP note, SCF programme, ICR review, SRM review, monitoring artifact, escrow account, RAROC case, noting, casework task), the header carries a **labelled** EntityPicker. Its list is pre-filtered to the active deal or counterparty when one exists ("Showing records for HLX-… · Show all"), and the record's subject renders as a `SubjectLink`.
- 2.5 **Filters have their own channel.** Use `nav(view, undefined, { filter })` → `ctx.filter` → `useFilter()`. Formats are `all` or `<dim>:<value>`; Exposures dims are `stage|segment|grade|jurisdiction|status|name|counterparty`, and Deals accepts `counterparty:<ref>`. A filter never touches `ctx.ref`. Foundation adds a permanent guard: any `nav(v, "all" | "<word>:<x>")` is rerouted to `opts.filter` with a console warning, and a stored `helix.ref` in that shape is discarded on boot.
- 2.6 **Focus has its own channel.** `nav(view, deal?, { focus: "<kind>:<id>" })` → `useFocus(kind)` returns the text **after the first `<kind>:`** (so `subject:Application:HLX-…` yields `Application:HLX-…`) and consumes it once to preselect a record, tab or section (critic 12). A focused record that belongs to another deal: call `ctx.setDeal(record's deal)` first, then select it — **focus wins over auto-select**. An unknown id renders `Notice warn` "Record <id> not found". Canonical kinds:

  | screen | focus kinds |
  |---|---|
  | workspace | `section:facilities/collateral/documents/spreading/rating/capital/pricing/approval/covenants/proposal/booking/monitor/collections`; three carry a record id — `monitor:<EWS signal id>`, `collections:<case id>`, `documents:<inbound mail id>` (§13.2) |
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
  | audit | `subject:<StoredType>:<id>` — the stored PascalCase type, e.g. `subject:Application:HLX-…` (critic 11) |
  | exports / reportbuilder / notifications | `batch:<id>` / `definition:<id>` / `message:<id>` |
  | home | `query:<ref>` |
  | stage-request / -evidence / -review / -release / -monitoring | `row:<request\|evidence\|sanction\|release>` (expands and scrolls a Case readiness row) |

- 2.7 **Deep links.** The URL hash is the source of truth on load: `#/<view>[/<dealRef>][?filter=…&focus=…&cp=…]`. It overrides localStorage and is kept in sync (push on view change so Back works, replace on deal change within a view). The deal segment is written for deal-, record-deal- and record-scoped screens; `cp` only on counterparty screens. Book screens keep `ctx.ref` in memory but omit it from the URL. An unknown view renders NotFound and keeps its key in the URL. **Login and logout** (critic 2): signing in applies a role's landing only when no hash route was opened or the hash view is outside the role's scope; logout clears the hash (`history.replaceState`) before reloading, and drops recent deals and the active counterparty. `#/portal?token=…`, or the legacy `?token=`, renders the counterparty portal in an **external shell** with no Login, sidebar, topbar, copilot dock or internal identity (Portal.tsx:17-28). The external shell never installs the internal Bearer token, and `portal.*` API calls send **neither Authorization nor X-Actor**, even when a `helix.token` exists in localStorage (critic 3). The shell passes the parsed token as `<Portal external token=…>` and also keeps it in the legacy `?token=` form until the overview-book unit drops Portal's own URL parsing. **Case navigation:** five hub routes `#/stage-<request|evidence|review|release|monitoring>/<ref>`. The navigation mode is a **per-actor preference** — `helix.nav.mode` = `{[actor]: "case" | "modules"}`, deliberately not a session key (an actor's choice survives that actor's logout and never applies to another) — and never part of the URL. `?nav=case|modules` is a boot override: applied at once, saved as the signed-in actor's choice (on the Login screen, for the next actor who signs in), then stripped with `replaceState`. Every pre-existing route keeps its meaning in both modes. The frame wrapper is always mounted, so framing never remounts a page. Case-mode landing: the role's ROLE_WORKSPACE `caseLanding`, else My Workspace — see-all identities included; module mode lands as today.
- 2.8 **Preservation.** Sidebar navigation keeps `ctx.ref` and `ctx.cp`. Moving between deal-scoped modules shows the same deal in every DealContextBar, and the topbar chip is hidden **while a DealContextBar is mounted** (it registers itself; record screens without a deal bar keep the chip — critic 13).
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
| Screening rationale | `rationaleSource` (critic 22): `AI` → `ProvenanceBadge(true)`; `EXTERNAL` → `SourceBadge source="SCREENING VENDOR"`; `HUMAN` → `HumanBadge "HUMAN RATIONALE"`; `NONE` → `StatusChip "AWAITING RATIONALE"`. Never the boolean form. |
| Collateral extraction | `provenanceFromActor(extractedBy)` (`ai:collateral-extraction` vs `engine:collateral-extraction`) on the CollateralIntelBlock and Collateral Journey extraction rows (critic 23) |
| Language normalise / translate | `llmDrafted`; the Doc Intelligence headings bind to it (critic 23) |
| UBO resolution | no response flag → NOT STATED (backend follow-up: expose UboService's llmDrafted) (critic 23) |
| RAG / macro narrative | `llmDrafted` (band, score and PD deltas are deterministic) |
| Pricing optimiser | narrative `llmDrafted` (scenario choice is deterministic goal-seek) |
| Document version (Doc Versions) | `modelDrafted` on the version itself, persisted at commit from the producing GeneratedDocument (decision V99.7.47); NULL on versions committed before it → NOT STATED, never coerced to false |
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

**3.6 GovFlow** must pass `lane` or `modelDrafted`. Every lane prop uses ONE vocabulary — `"ai" | "human" | "det" | "source"` (critic 17); `"deterministic"` is accepted as a deprecated alias of `"det"` and flagged by the lint. The foundation default is NOT STATED: a bare call renders "<label> · PROVENANCE NOT STATED" on its left half and never asserts AI. `modelDrafted` (the run's own flag) wins over `lane`. Use one flow per capability across screens, so Copilot page and dock read the same: "CREDIT INTEL ANSWERS → HUMAN ACTS" (exported as `CREDIT_INTEL_FLOW` from CopilotPanel.tsx; lane not stated, because the copilot answer carries no provenance flag).

**3.7 AI off-switch.** Every AI control checks `useAiCapability(key)` and hides, or renders disabled with "AI capability <key> is switched off — see AI Governance", when the capability is off. This covers Covenants intelligence (`covenant-intel`), Doc-intel, Commentary, the Copilot links on RoleDashboard (95, 381) and QuickLinks. Capability keys come from `CAPABILITY_CONTROLS` in `screens.ts` (keys of AiCapability.java: doc-intel, collateral-intel, rag-overlay, macro-impact, pricing-optimiser, pricing-exception, commentary, covenant-intel, cpt, group-suggest, copilot, model-scoring, financial-extraction, monte-carlo-projection, cad-doc-ai); each unit names its key explicitly (critic 19). Annexures' draft is client-gated on `commentary` only with the comment "client-side only — server does not enforce" (backend follow-up: an ANNEXURE capability). When `financial-extraction` or `model-scoring` is off, the module shows its built-in fallback and keeps the adopt / confirm gates. **`canOpen` / `NavLink` hide only a WHOLLY-AI screen** (Credit Intel) when its capability is off, plus screens outside the role scope (critic 18): Risk Lab, Pricing Lab, Document Intelligence, CPT and Proposal Commentary host human gates and figures of record, so they and every link to them stay reachable with only their AI controls disabled. Approving a toggle on AI Governance calls `ctx.refreshAi()`, so the claim "live immediately" (Governance.tsx:59) becomes true; saving on LLM Configuration does the same for the provider (`ctx.refreshLlm()`, also signalled by `llm.saveConfig` itself). **The Credit Intel launcher follows the same gate as its nav entry** (foundation): the dock and its FAB are mounted only while `canOpen("copilot")`, so switching `copilot` off removes them from every screen; and the launcher and dock header wear the AI colour only while `providerIsLive(ctx.llmProvider)` — on provider `none` they are neutral, like the PageHeader AI lane chip.

---

## 4. Built-in modules: FinExtract, Auto-scoring and AI CAM are part of CPS

Owner instruction: FinExtract, Auto-scoring and AI CAM are inherent parts of CPS.
- 4.1 No screen may present a module as a separate product. A module has no nav entry, banner, logo, external-product copy or visual skin of its own. Each renders as a Card section of its host screen:
  - **FinExtract**: Financial Spreading (`FinExtractPanel`).
  - **Auto-scoring**: the Risk Lab Model tab (ModelCard evidence, source and gate columns, RiskLab.tsx:1299-1575), and RATING_PD_MAP import inside Rule Packs (`PdCalibrationImport`) feeding the Calibration Impact Preview screen.
  - **AI CAM**: Proposal Commentary is its **one** host (`AiCamMemoPanel` + the built-in drafter's `FallbackCommentaryCard`). Credit Proposal shows only a compact "Proposal narrative" summary (the AI CAM `ModuleStatus`, entry counts by review state) that links to Proposal Commentary, so the panels are never duplicated (finding #8).
- 4.2 **Status chip.** Use `ModuleStatus module="FinExtract" | "Auto-scoring" | "AI CAM"` in the Card's right slot:
  - online: `Badge ok` "<MODULE> · ONLINE"
  - offline: `Badge warn` "<MODULE> OFFLINE · BUILT-IN FALLBACK"
  - status unknown: neutral "<MODULE> STATUS UNKNOWN"
  - `status.clientCallsAModel === false` adds a neutral "MODULE CLIENT · SCRIPTED · NO MODEL" chip (critic 16; RiskLab.tsx:1388)

  This replaces "MODULE ONLINE" (FinExtractPanel:96), "AI CAM ONLINE" (AiCamMemoPanel:71) and "AUTO-SCORING ONLINE" (RiskLab:1386).
- 4.3 **Flow.** Use `ModuleFlow module verb modelCalled human note`, which renders GovFlow with "<MODULE> <VERB> · MODEL CALLED" or "<MODULE> <VERB> · NO MODEL CALLED" from the run's own flag. Before a run is READY (`modelCalled` undefined) ModuleFlow returns **null** and the status chip shows alone; `modelCalled === null` renders the NOT STATED left half (critic 16). This replaces the ad-hoc labels "· MODEL-MAPPED / RULE-MAPPED", "· MODEL / OFFLINE COMPOSER" and "· MODEL-ASSESSED".
- 4.4 **Offline fallback is labelled the same everywhere.**
  - Action label: "Use built-in <noun> (offline fallback)". Spreading.tsx:130 "Populate from built-in extraction (fallback)" becomes "Use built-in extraction (offline fallback)". AI CAM keeps "Use built-in drafter (offline fallback)".
  - Every object the fallback produced carries `FallbackBadge` ("BUILT-IN FALLBACK · NO MODEL") wherever it is shown: spread version, commentary entry, Auto-scoring row (the per-question built-in heuristic recommendation), and a hand-authored PD pack after an import.
  - The fallback card title (on Proposal Commentary) stays "Advisory commentary · built-in drafter (offline fallback)".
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
| ok | APPROVED, CONFIRMED, VERIFIED, DECIDED, AUTHORIZED, ACCEPTED, ADOPTED, APPLIED, COMPLIED, CLEARED, RELEASED, SIGNED, RECEIVED, COMPLETED, DONE, PASS, PASSED, AGREES, COMPLIANT, CURED, SETTLED, FINAL, FINALISED, CONVERTED, ACTIVE, LIVE, ENABLED, ONLINE, ELIGIBLE, SATISFIED, RECONCILES, FULLY_SEARCHED, MEETS_HURDLE, WITHIN_DP, STANDARD, STAGE_1, OK, STRONG, ADDED, DISBURSED |
| warn | PENDING, PENDING_APPROVAL, PENDING_L1, PENDING_L2, PENDING_CONFIRMATION, SUBMITTED, REVIEWED, PROPOSED, IN_REVIEW, AWAITING, OPEN, DUE, DUE_SOON, ESCALATED, RE_KYC_DUE, STAGE_2, CONDITIONAL_APPROVE, REFER, DEFERRED, WAIVED, EXCEPTION_GRANTED, PARTIAL, PARTIALLY_SEARCHED, NOT_SEARCHED, ASSUMED_REGISTRABLE, SENT, CIRCULATED, WARNING, WARN, WATCH, STALE, DISAGREES, DIFFERS, CHANGED, OFFLINE, HIGH, MAJOR, CONDITIONALLY_APPROVED, LEGAL, NOT_ENQUEUED, UNMAPPED |
| bad | REJECTED, DECLINED, DECLINE, FAILED, FAIL, BREACH, BREACHED, OVERDUE, EXPIRED, BLOCKED, FROZEN, SHORTFALL, BELOW_HURDLE, CONFLICTED, WRITTEN_OFF, NPA, STAGE_3, SEVERE, CRITICAL, LOSS, EXIT, REMOVED, INSECURE, NOT_ELIGIBLE, DOES_NOT_RECONCILE, UNREACHABLE |
| info | DRAFT, NEW, RUNNING, DRAFTING, READY, PRICED, RECORDED, IN_PROGRESS, SCHEDULED, SUGGESTED, EXTRACTED, PREVIEW, UNLOCKED, MEDIUM, MINOR, INFO, INTAKE, SPREADING, RATING, CAPITAL, PRICING, RESTRUCTURED, ACKNOWLEDGED, SOLO |
| neutral | WITHDRAWN, SUPERSEDED, CANCELLED, CLOSED, ARCHIVED, SKIPPED, NOT_APPLICABLE, NOT_CONFIGURED, NOT_IMPORTED, UNCHANGED, DISMISSED, OPTIONAL, DISABLED, UNKNOWN, NONE, DEFAULT, LOW |

Case navigator additions: **NOT_STARTED, NOT_STATED, NOT_REQUIRED** are neutral (nothing recorded yet / a read failed / a release posture — never a failure) and **SANCTIONED** is ok (a decision's approving outcome of record; a limit node's SANCTIONED state keeps its warn override at the call site).

The severity scale is CRITICAL/SEVERE → bad, HIGH/MAJOR → warn, MEDIUM/MINOR → info, LOW → neutral; a LOW priority is never green. An **unknown status renders neutral** (never info) and warns once in dev (critic 14); `.badge.neutral` is plain grey, and `StatusChip`'s `tone` is `"ok" | "warn" | "bad" | "info" | "neutral"`. **DRAFT is never purple.** Grades use `GradeBadge` only (Exports.tsx:47 duplicates it). `Badge kind="err"` and `Badge kind="ai"` are lint errors.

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
- 7.1 Every write runs through `useAction().run((input) => api.write(…, input?.reason, ctx.actor), {success, reload, confirm?})` and passes `ctx.actor`. With `confirm`, the dialog opens first; **Cancel never issues a request**, and the confirm values (`input`) are the only source of reason / note / amount fields (critic 8). No literal actor; never a typed voter or "claimed" role. Where an API needs a role, it comes from the server (`requiredAuthority`) or a Select limited to `ctx.roles`. Role gates use real roles: "ops" means ADMIN or any role ending in `_OPS` (`isOpsRole`, critic 33); "within my authority" uses `meetsAuthority(ctx.roles, requiredAuthority)` (critic 35).
- 7.2 **Confirm before:**
  - any decision, approval, sign-off or vote
  - any write that changes a figure, record or limit of record (amendment approve, limit release, utilise/release, freeze, drawdown authorise/release, write-off, revaluation apply)
  - any book-wide or multi-record sweep (EWS scan-all, monitoring sweep, re-KYC sweep, rating-review sweep, SLA/auto-movement sweeps)
  - any destructive act (remove, withdraw, reverse, cancel, reject)
  - any governance switch (AI toggle, LLM provider save)

  Use `useConfirm()` (dialog; Cancel → `null` → no request). Drafts, advisory generation, idempotent exports and reads need no confirm. `AskSpec.tone` is `"default" | "danger"` (critic 17).
- 7.2a **Named consequence.** A credit-consequential confirm states what it records and who acts next: `AskSpec.consequence` / `nextOwner` render as a Notice "**This records** … · **Next:** …" (`[data-consequence]`). A `GateButton` may carry the same two props; its click hands them to the confirm it opens when that spec states neither. Until each call site states its own, ui.tsx defaults cover today's credit-consequential confirms by their exact `confirmLabel` (plus title where a label is shared): Confirm spread, Confirm rating, Approve score, Re-route, Record: Approve / Approve with conditions / Decline / Refer back, Complete checklist, Trigger limit release, Authorize drawdown, Release drawdown. `nextOwner` names a role and step — never a person nothing tracks. Per-page sentences live in `pages/gate-consequence.tsx` (and DecisionOutcome's `consequenceFor`), each read off the server code it describes: the first route opens a confirm stating that a new pending decision is created on the deal total in the matrix currency, and a committee vote states that it records the committee's decision only when it meets the engine's quorum. Lint `gate-consequence` warns (never fails) on a credit-consequential GateButton that states none. **The Next-action panel** (case frame strip and hub card) restates a gate's consequence from `pages/gate-consequence.tsx` (or a NON_GATE sentence in `case-next-action.tsx`, each citing the server code it describes) and **never performs the act**: its one control is a `NavLink kind="action"` to the owning screen, where the GateButton and the server decide (lint `nba-no-write`).
- 7.3 **Reasons and inputs** are captured in the dialog's typed fields:
  - mandatory for reject, decline, reverse, withdraw, waive, override, supersede and exception
  - optional note for approve and confirm
  - dates use DatePicker; amounts carry an explicit currency (default = the record's currency)
  - **no prefilled amount on a write to a record** (critic 28): an amount field starts empty and is required; the lint flags an `initial` on a field named `*amount*`

  The field contract (critic 9): `AskResult = Record<string, string | boolean>`; checkbox → boolean, number → the string as typed, date → ISO `YYYY-MM-DD` from DatePicker; `required` on a checkbox means it must be **ticked**; the confirm button stays disabled until every required field is valid and `min` / `max` hold, with errors in Field error slots; `select` renders `Select` (never CodeSelect, so no master default) with the options given; field order follows the array. Attestations (CAD limit release) are explicit checkboxes the human ticks. Evidence references are typed, or picked from the deal's DMS documents. No canned text (lint `no-canned-payload`).
- 7.4 **SoD pre-check.** When the client knows the maker, creator, proposer, drafter, ingesting actor, confirmer, owner or router, the action renders as `GateButton allowed={…} reason="You submitted this — a different person must approve (SoD)"`. The reason is visible text, not only a tooltip. The server stays authoritative.
- 7.5 **403 is a governance message — of the right kind.** A 403 is not always segregation of duties, and calling a role or capability refusal "SoD" is a false governance claim. `useAction` classifies every 403 with `classifyRefusal(message)` and notifies that kind (7 s): **`sod`** — HumanBadge "SEGREGATION OF DUTIES" — only when the server's message says maker ≠ checker ("must differ from", "cannot be the proposer", "a different named human", "≠", …); **`authority`** — neutral "NOT AUTHORISED" — for a role / rank / posture refusal ("does not hold a role permitted to …", "(insufficient)", "governance posture is FAIL-CLOSED"), for an ownership rule that merely names the checker's route ("Only the raiser …", "can only be cancelled by its authoriser", "… a checker should use /reject", "amend the template through maker-checker"), and for anything unrecognised; **`capability`** — neutral "AI CAPABILITY OFF" — for "AI capability 'x' is disabled", with a link to AI Governance `capability:x`. It exposes `refusal` + `refusalKind` for an inline `RefusalNotice` at the action, which shows its `rule` chip (`SoD · <rule>`) **only for an SoD refusal** (PendingApprovals passes `rule` only then). 409 reads "Already decided / changed since you loaded it — reload". No copy mentions an actor selector: identity is the verified login (App.tsx:700).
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
- 8.2 Key/value facts use `KeyValue` (div.kv), never `table.kv` (RiskNotes:182, Notings:173, Srm:159, IpNotes:217). Stat tiles hold numbers, grades or ≤ 10-char codes and sit in `StatGrid`; text facts go in KeyValue. Stat `tone` is `ok|warn|bad`: it draws the tile's thin top rule, and colours the figure only for `warn` / `bad` (a breach never reads as healthy; a healthy figure stays ink). One tile style everywhere: a white tile, the figure in the sans face — no tinted fill, no monospace figure (docs/NAV-REDESIGN.md §2.7).
- 8.2a **Secondary sections fold** (`Fold`, ui.tsx): history, method and basis notes, long explanations, previous versions and detail tables that support a headline figure sit behind one "Show …" line, closed by default and kept in the DOM — never removed. A `?focus=` target inside a fold opens it (`forceOpen`). The page's primary human gate, its SoD reason, a refusal / NOT STATED notice and a provenance badge's own output are never folded away from each other. A card is a surface (no hover shadow); a panel inside a card is a white section, not a second grey box.
- 8.3 References render with `.ref` (mono, nowrap). Numeric columns are right-aligned (`align:"right"` / `.num`). The selected row uses `rowClassName → "is-selected"`, not `.rowlink.active`, `.rowlink.selected` or an inline style.
- 8.4 **Numbers.** Money always uses `fmt.money(v, ccy)` with the record's currency. The book uses the reporting currency the API returns, never a bare number and never the implicit INR default (Structuring:155-643, CollateralJourney:169-181, Disbursement:833-872, DrawingPower:51). PD uses `fmt.pct(pd, 2)`; calibration and PD-delta tables may use 3 dp, stated in the column header. Notch movement uses `fmt.notchMovement` only (RatingExplain.tsx:185 prints the legacy inverted sign). Dates use `fmt.date`/`fmt.dateTime`, never `toLocaleString` (RiskLab:536, CompanyRating:99, DocIntel:528).
- 8.5 No fabricated figures. Milestone % by status (Disbursement:631-633), sample financials with invented provenance (Spreading:14-30) and demo-prefilled inputs (DrawingPower:22-27) are removed, or shown with `SimChip "DEMO DATA"`. A figure never gets the measured-provenance styling. Demo sample data that could reach a figure of record renders only under `import.meta.env.VITE_HELIX_DEMO === "true"`, is written with `sourceDocument = "SIMULATED"`, and blocks Confirm with a visible reason (critic 25).
- 8.6 **The UI never re-derives a figure or a policy** (critics 26–29):
  - Materiality, thresholds and hurdles are server policy. Never compute override materiality client-side; when the server answers 400 "requires a reason", reopen the dialog with the reason required. A "material miss" flag needs the threshold from the pack / API; without it show actual vs projected and no flag — never a UI constant.
  - Aggregates are quoted verbatim, with `fmt.money` only when the API states the currency. A mixed-currency set gets `Notice warn` "Mixed-currency total — not quoted; see holdings below" and per-row currencies — never a browser re-sum (Collateral 360, CPT `exposureByCurrency` as KeyValue per currency).
  - A check computed in the browser never looks like a server status: label it as such ("RECONCILES · CHECKED IN BROWSER" / "LEVELS DISAGREE · DO NOT QUOTE") and never wear `Unchanged` or OF RECORD.

---

## 8A. No raw JSON on screen

**Evidence.** Screens printed serialised data where a person reads values: `<pre>{JSON.stringify(payload, null, 2)}</pre>` for master payloads, rule-pack parameters and RAROC traces; a diff whose cells were `[{"id":"large-exposure","when":{…}}]`; citations reading `packageSha256s: ["b1225e…"]` and `EBITDA_MARGIN: 0.18 · NET_MARGIN: …`; a Credit Proposal card printing `[object Object]`; DataTable's default cell `String(row[key])`, which prints `[object Object]` for any object value.

**Rules.**
- 8A.1 **The policy.** No raw JSON — and no serialised object dump of any kind — is visible to a user in any READ view: lists, cards, detail panes, diffs, pending approvals, previews, tooltips, toasts and error messages. "Dump" means `{"k": …}` / `[{…}]` text, a Java `Map` / `List` `toString` (`{a=1, b=2}`, `[A, B]` inside prose), `[object Object]`, and a raw camelCase / SCREAMING_SNAKE `key: value · key: value` dump of a whole object.
- 8A.2 **Render values for humans.** Humanised labels (`humanizeKey`), formatted numbers and dates (`formatScalar`), chips for lists of scalars, a small table for a list of objects, a nested key/value section for an object, short mono ids for hashes and UUIDs (full value in a title). `ValueView` does all of this for any value; `plainText` is the one flattening for sort / filter / CSV / tooltips. **Never lose information**: every field a dump showed must still be readable after the replacement (behind a "Show N more" / "N more fields" disclosure is fine).
- 8A.3 **The one exception.** JSON text may remain only (a) in an admin configuration EDITOR's explicit, **non-default** "Advanced · raw JSON" tab — its container carries `data-raw-json-editor` — and (b) in a labelled file download ("Download … (JSON)"). A Form ↔ Raw JSON editor opens in Form whenever a schema exists.
- 8A.4 **Shared renderers, not page-local formatters.** A page never hand-rolls `typeof v === "object" ? JSON.stringify(v) : String(v)`; it calls `ValueView` / `plainText` / `formatScalar`. DataTable's default cell already renders an object / array through `ValueView compact`, and its sort / filter / CSV basis through `plainText`. `PayloadView` and `JsonDiff` (config-forms) render through ValueView; JsonDiff diffs at leaf-path level (§16.3).
- 8A.5 **Lint `no-raw-json`** (`ui-contract-lint.mjs`, reports by default, fails under `--strict`). `JSON.stringify(` in `src/**/*.ts(x)` is a violation unless its line, or the line above, is plainly not a read view: a request body / `headers:`, `localStorage` / `sessionStorage` / an `lsSet`-style wrapper, a `Blob` / download / `application/json`, a hook dependency or cache key (an identifier ending in `Key`, a `[deps]` array, a `useEffect` / `useMemo` / `useCallback` / `useAsync` line), a deep clone `JSON.parse(JSON.stringify(…))`, a deep-equality comparison (`JSON.stringify(a) === JSON.stringify(b)`), or a raw-JSON editor's own state (a `set*Raw*(` setter, a `[raw…, setRaw…] = useState(…)` initialiser). A `<pre>` is a violation when a child expression is anything but literal text or a plain prose-named string variable (`draft`, `body`, `commentary`, `excerpt`, `narrative`, `preview`, `…Text`, `…Body`, … — optionally `?? ""`, `|| ""` or `.join("\n")`). Any other legitimate use carries `// ui-contract-allow no-raw-json: <reason>` (or the usual `// ui-contract: allow raw-json — <reason>`); the reason is mandatory.
- 8A.6 **Sweep `P10 no-raw-json`** (`ui_contract_sweep.mjs`, page-owned, **failing**). Per route and width, every visible text run (an element's own text nodes, and a `<pre>` / `<code>`'s whole text) and every `title` attribute inside `.content`, open `[role=dialog]`s and toasts is tested against `/[{[]\s*"[^"\n]{1,60}"\s*:/`, `/"\w+"\s*:\s*("|\d|\{|\[|true|false|null)/`, `/\[object Object\]/`, `/\{\w+=[^}]+,\s*\w+=/`, a JSON string array (`["…", "…"]`) and a raw key dump (two camelCase / SCREAMING_SNAKE `key: value` pairs in a row). Anything inside `[data-raw-json-editor]` and iframes is skipped. The detail names the element, its card heading and the offending snippet. `--report-only` runs it as a work list (exit 0).
- 8A.7 **Java List / Set `toString` in prose** is a P10 shape too: two or more bare tokens in brackets, `/\[[A-Za-z][\w.\-]*(?:,\s*[A-Za-z][\w.\-]*)+\](?!\()/` (`[CCC, D]`, `[BOARD_COMMITTEE, CAD_OPS]`; a markdown link `[a, b](url)` excepted), and a one-element list after the phrases a server sentence puts it behind, `/\b(?:one of|has|of|to)\s\[[A-Z][A-Z0-9_\-]*\]/` (`needs one of [POLICY_APPROVER]`) — a single bracketed tag elsewhere in prose (`on FAC-1 [FUND_BASED]`) is not flagged. Server text is written with `HumanText.list` / `HumanText.sorted`, never a collection's `toString`.

---

## 9. Forms, inputs and rich content

- 9.1 Use `Select`/`CodeSelect`, never a raw `<select>` (64 in 32 files). Master-driven vocabularies come from CodeSelect or config. This covers IpNotes:16-18 (offers AE-CBUAE, which onboarding excludes), Scf:18, SourceFeeds DOC_TYPES:23 vs DOC_KIND, the Deals quick-create currency list:57, Perfection subject types:85, and free-text currency/country/type on IpNotes, Scf, BankingAsr, CollateralJourney, Groups, ICR and DocVersions. **Only the seeded CODE_VALUE domains** exist (critic 6; `CODE_DOMAINS` in `screens.ts`): ADDRESS_TYPE, BANKING_ARRANGEMENT, BUREAU_NAME, COLLATERAL_TYPE, COUNTRY, CRS_STATUS, CURRENCY, CUSTOMER_RISK_CATEGORY, DECISION_OUTCOME, DEFAULTER_STATUS, DOC_KIND, FACILITY_TYPE, FATCA_STATUS, GRADE_SCALE, HOLDER_CATEGORY, INDUSTRY_CODE_TYPE, LEGAL_FORM, LIABILITY_TYPE, LISTING_STATUS, MSME_CATEGORY, OVERRIDE_REASON, OVERRIDE_ROLE, OWNERSHIP_TYPE, PARTICIPANT_ROLE, PERSON_TYPE, PRIORITY_SECTOR_CATEGORY, PRODUCT, PURPOSE, RATING_AGENCY, RATING_OUTLOOK, RELATIONSHIP_TYPE, SECTOR, SECTOR_OUTLOOK, SEGMENT, SORT_DIRECTION, STRUCTURE_TYPE, TRANSLATION_LANGUAGE. **Jurisdiction always comes from `config.jurisdictions()` via Select.** A vocabulary with no seeded domain (SCF programme type, escrow budget category, collateral margin, Perfection subject type, monitoring-artifact subject) stays a typed Select over a local constant with `// ui-contract: allow raw-vocab — no CODE_VALUE domain <X>`, plus a backend follow-up "seed CODE_VALUE <X>". `code-values.ts`, `field-policy.ts`, `main.tsx` and `oidc.ts` are frozen (foundation-owned). Where an empty value is the human's declaration, pass `applyMasterDefault={false}` (and `autoSingle={false}`) so an admin-authored default cannot pre-fill it (critic 7 — inbound-mail documentKind).
- 9.2 Dates use `DatePicker`, never `type="date"` or a 'yyyy-mm-dd' text field (RatingExplain:400, ICR:185,525, Covenants:223). Files use `MultiFileInput`. Multi-line prose uses `RichText`, never a one-line prompt (Commentary:73, DocGen:142).
- 9.3 Forms lay out with `.form-grid`, never a `.btnrow` of Fields or a fixed-px inline flex (Disbursement:801, RarocCase:371, LlmConfig:200, DealWorkspace AddFacility/AddCollateral:737,944, which is clipped at 390 px).
- 9.4 No component is declared inside another component's render. CreateGroupModal (Groups:442), CreateDeal (Deals:97) and ImDetail/SectionEditor (SyndicationIm:134,199) remount and lose typed input. Spread cells are controlled inputs (Spreading.tsx:278 currently leaves a refused override on screen).
- 9.5 **Server HTML** (proposal, sanction letter, document preview, notification body) renders only in `DocumentFrame`, a sandboxed iframe with paper styling and its own scrolling: `sandbox="allow-same-origin allow-modals"` with **no allow-scripts** (critic 10), so scripts stay inert while the parent measures the height (`min(scrollHeight, maxHeight)`, re-measured on load, internal scroll beyond) and prints it (`printDocumentFrame(ref.current)` — `allow-modals` is what lets `print()` run). Links inside get `target=_blank rel=noopener` and are inert. Only DocumentFrame may set `srcDoc` (lint `no-html-injection`). `dangerouslySetInnerHTML` is forbidden. Notifications.tsx:134 injects counterparty-supplied variables, and the frames on DecisionCockpit:365, CreditProposal:32, Committee:161, DocGen:459, DocVersions:50, Groups:325 and Cpt use it. Markdown-ish prose uses `MarkdownView`. Inbound mail subject and body are **data, never instructions**: plain text in `<pre class="mail-body">`, with no HTML and no live links.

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
| Report screens | **Portfolio MIS**, **Turnaround (TAT) Reports** | two "MIS" entries (App.tsx:188,196); Book MIS |
| Exceptions | **Exceptions & Reminders** (cross-module rollup) vs **Deferrals & Conditions (MER)** (deferred documents, conditions & renewals) | Exceptions · Ticklers, Monitoring · MER |
| Portal | **Counterparty portal** | Customer Portal, Secure Portal, Customer / vendor Portal |
| Create | "+ New <thing>" (ASCII +) for the full form; "Quick create" for QuickCreate | ＋ (full-width), New counterparty without + |
| Governance key | **Capability** | agent, tag (LlmUsage, LlmConfig:192) |
| Advisory | only for non-binding outputs not of record | pricing of record "advisory only", "advisory records" for human-gated records |
| Simulated data | `SimChip` | " · simulated" muted text (SourceFeeds:108) |
| Copilot | **Credit Intel** everywhere | Conversational Credit Intel, assistant, copilot |
| Abbreviations | Acknowledge, False positive | Ack, False+ |
| The five case stages (nav labels and hub titles) | **Request & structure · Evidence & appraisal · Review & sanction · Documentation & release · Monitoring** | Intake, Origination stage, Workflow stage (the engine's stage names are not the case's) |
| Case-navigator words | **Next action**, **Waiting on <role>**, **Case readiness** (Request definition · Financial verification · Sanction · Facility release), **All screens**, **Quick access**, **No case open**, **+ New deal**, **By case / By module**, **Switch deal**, **Full case file →** | Next best action, NBA, Pending with, Checklist score |
| The stored deal status in the case head | **Deal status (origination)** <STATUS> | Application: <STATUS>, Stage (it is never the case pill) |

---

## 12. Navigation IA

Groups follow the credit lifecycle (docs/NAV-REDESIGN.md). Every item keeps its **legacy role-scope group** (role-scope.ts and the ROLE_WORKSPACE master records are keyed by the old titles), so the RBAC-shaped nav does not change while the display moves. The registry is one literal (`frontend/src/screens.ts`); its `DISPLAY_GROUPS` order is the sidebar's.

**Access decisions.** Deal Workspace is always allowed (legacy scopeGroup `Overview`). Proposal Commentary is scoped to the credit roles (`Assess & Decide`) with the RM and RM head keeping it as an item, so a portfolio, compliance, loan / treasury ops or LIE identity no longer meets a lone "Proposal Commentary". The Deal Pipeline joins the CREDIT_OFFICER, CREDIT_COMMITTEE, CAD_OPS and LEGAL scopes (owner default, reversible): the list is how a case worker finds a case; it is a read, originating stays refused to those roles, and the pipeline's **+ New deal** is a `GateButton` stating why. Each change is stated in `e2e/fixtures/nav-baseline.json` deltas (`add` / `remove`), which the sweep's M1 applies.

1. **Overview**: My Workspace · Portfolio Dashboard · Deal Workspace · Credit Intel · Queues & Delegation
2. **Counterparties**: Counterparties · Borrower Groups · Client Planning · Source Feeds · In-Principle Notes
3. **Origination**: Deal Pipeline · Deal Structuring · Collateral Journey · Supply-Chain Finance · Syndication · Syndication IM
4. **Credit Analysis**: Financial Spreading · Document Intelligence · Account Statement Review · Risk Lab · Rating Questionnaire · Rating Modifiers · Projections · Pricing Lab · RAROC Calculator · Risk Notes
5. **Credit Decision**: Decision Cockpit · Committee Room · Credit Proposal · Proposal Commentary · CAM Annexures · Conflict of Interest · Document Compare · Notings
6. **Documentation & Disbursement**: CAD Checklist · Document Generation · Document Versions · Document Execution · Security Perfection (MOE) · Disbursement & CPs · Drawing Power · Limits · Country FI Review (ICR)
7. **Monitoring**: Covenants · Deferrals & Conditions (MER) · Exceptions & Reminders · Reviews & Renewals (SRM) · Visits & Monitoring Reports · Escrow Monitoring · Customer-360 · Exposures · Global Cash-flow
8. **Reports & Operations**: Portfolio MIS · Ad-hoc Reports · Rating Transitions · Company Rating · RAROC Roll-ups · Turnaround (TAT) Reports · Workflow Tracker · Downstream Exports
9. **Administration**: Jurisdictions & Rule Packs · Calibration Impact Preview · Master Data · Borrower Profile Policy · Model Builder · Formula Builder · Approval Rules · AI Governance · LLM Configuration · LLM Usage · Integration Hub · Notifications · Audit Trail

Non-nav routes: `portal` (token link, external shell) and `notfound`. Overview and the active group are expanded by default; the rest are collapsed (a group the person opened or closed keeps that choice). Nav labels are the page titles; card titles never restate them. A label is a plain name a new analyst can read: an acronym only in parentheses after the words it stands for, never a "·" breadcrumb.

**Above the tree, in both modes:**
- **+ New deal** (`button.nav-new-deal`, `nav("deals", …, { focus: "create" })`) for the holders of an originating role — `mayOriginate` mirrors helix-common `ProtectedAction.ORIGINATE` (RM, RM_HEAD, ANALYST, CREDIT_OPS); a hint, the server decides.
- **Quick access** (`div.nav-quick[role=group]`, its links `a.nav-item.nav-quick-item[data-view]`, OUTSIDE every `.nav-group`): `quickAccessKeys` — the held roles in landing precedence, each contributing its own desk (`ROLE_QUICK`) then its lane's shortcuts (`LANE_QUICK`) — filtered by `canOpen` exactly like the tree, at most five. A shortcut never widens scope.

### 12.1 Case navigator (two navigation modes)

- **Case mode** (the default for anyone working a deal: RELATIONSHIP / CREDIT / RISK / CAD lanes, and COLLECTIONS_OPS / COLLECTIONS_HEAD) — the **rail** is **+ New deal** (when shown) · **My Workspace** · **Quick access** · **All screens**, and All screens opens the **screens panel**: the **Case** section, then the module tree. The mode toggle **By case / By module** (`.nav-mode`, `aria-pressed`) with **Reset to my role's default** while an explicit choice is stored lives in the account menu (§1.8). **Module mode** is the same rail; its panel holds the tree only. The panel is a flyout (closes on a choice, Escape, a click outside) unless pinned open (`helix.nav.panelPinned`).
- **The Case section.** With a case open: `.nav-case-head` names it (counterparty, mono ref, `title` holding the ref) with a close button `button.nav-case-close` (× — on a deal screen it returns to My Workspace with no case open; elsewhere it only clears the deal), then the five stage items `a.nav-item.nav-stage[data-view=stage-*][data-stage-status]` with status dots that never rely on colour alone. With **no case open** it never lists the stages (five links to a "pick a deal" screen): `.nav-case.nav-case-none` says **No case open**, lists up to three recent cases (`a.nav-item.nav-recent[data-recent]`, no `data-view`) and offers the way to one — **Find a deal in the pipeline →** (`a.nav-case-find[data-view-link=deals]`) when the viewer can open the pipeline, else **Pick a deal →** to the Request hub, whose header carries the deal picker. Never a link the shell would bounce.
- **All screens** (`button.nav-all-modules`, `aria-controls="nav-panel"`; the panel's `#nav-all-modules-tree` is today's module tree, unchanged — same canOpen filter, per-group collapse, hrefs) is **closed** until the person opens it or pins the panel. The rail item is marked current while the open screen lives only in the index — not My Workspace, a quick-access item or a stage hub — so the rail always shows where you are without the panel opening by itself.
- **Opening a case lands where its work is.** `ctx.openCase(ref)` (a Deals row, a new or quick-created deal, a recent case) opens, in case mode, the stage hub of the case's ACTIVE stage as the case rules derive it (`caseState.state.active`, never guessed from the deal status): the shell opens the Request hub, waits for the case state to settle (`!loading`), and jumps with `nav(hub, ref, { replace: true })` — the jump REPLACES the history entry, so Back returns to the list. The jump is dropped when the person moved on first (another screen, deal or stage). Module mode opens the Deal Workspace.
- **`JOURNEY` (`frontend/src/case-stages.ts`) is binding**: every registry key has exactly one place — a stage, `mywork` (home, deals, casework), `modules` (book, analytics, configuration, administration) or `shell` (portal, notfound) — and every stage tab's place is its stage (Deal Workspace is case-wide, the last tab of every stage). Lint `journey-place` enforces it. The 39 stage-mapped screens render inside the case frame in case mode; the five hubs are always framed; nothing else is.
- **No screen becomes unreachable**: All screens is today's tree; a stage's tabs are filtered by `canOpen`; hubs use scopeGroup Overview (always openable). No role gains a screen through the case navigator; the owner-default scope changes (Disbursement & CPs for CREDIT_OFFICER / CREDIT_OPS; the Deal Pipeline for the credit, CAD and legal roles) are role-scope changes, stated in `e2e/fixtures/nav-baseline.json` deltas.
- **Out-of-scope stages are status-only**: a stage none of whose tabs the viewer can open shows the status word and "Waiting on <role>" only — counts, amounts, item names and record ids are withheld with "Details are on <screens>, outside your workspace scope" (`data-withheld="true"`), and the hub's stage summary renders one Notice.
- **The landing carries no implementation notes.** A statement of how far a control is applied lives where it is configured (FIELD_ACCESS's configuration-only note is on its Master Data type), never on every user's My Workspace.

---

## 13. Cross-module links — every finding links to the screen that resolves it

**Evidence.** Only DealWorkspace's Open-in chips, Deals, DecisionCockpit (Customer-360, Committee), CreditProposal (workspace), Exposures→Customer-360 and Mis→Exposures navigate anywhere. None of the 12 post-sanction pages calls `nav`. Copy names screens without linking them ("see Doc Intelligence", "review & confirm it on Spreading", "in Deal Structuring", "confirm in Doc Generation", "see Monitoring · MER"). Converted, linked or referenced records are dead text (IpNotes:228, Scf:251, Groups:349, BankingAsr:228, CollateralJourney:309, RarocCase:652).

**Rules.**
- 13.1 Any copy that names another screen is a `NavLink`. Any reference to another record is a `SubjectLink` via `routeFor(type, id, {deal?})` → `{view, ref?, opts?} | null`, keyed on the **stored PascalCase types** audit / notifications / tasks use (Application, Counterparty, CadCase, IpNote, CollectionsCase, …) with UPPER_SNAKE aliases (critic 11). **A link never inherits the active deal or counterparty** (a record of another deal would open the active deal's section): pass the row's own `deal` / `cp` (`SubjectLink deal=… cp=…`). When a deal- or counterparty-scoped type has none, `routeFor` returns the route **only when its focus alone names the record** (`case:<id>`, `doc:<id>` …) — marked `dealFromFocus`, its href carries no deal and the landing page resolves the record's deal (§2.6) — and otherwise returns **null**, so SubjectLink renders the plain `.ref`. A type whose landing page has no by-id read to resolve the deal (`dealRequired`: DOCUMENT `doc:`, AMENDMENT / FACILITY_AMENDMENT `amendment:`, CERT_ASSESSMENT / CERTIFICATE_ASSESSMENT `assessment:`) always needs `deal` and is plain text without it; STORED_DOCUMENT (a per-service DMS id space) is not routed at all. A fixed section / tab focus carries the id (`section:collections:7`, `tab:external-ratings:12`); the landing page splits it with `focusTarget()`. Master records use `routeForMaster(type, id, recordKey?)`: MODEL_DEFINITION→Model Builder, FINANCIAL_TEMPLATE→Formula Builder, SCORING_APPROVAL_POLICY→Approval Rules, BORROWER_PROFILE_POLICY→Borrower Profile Policy, AI_GOVERNANCE→AI Governance (`capability:<recordKey>`), REPORT_DEFINITION→Ad-hoc Reports (`definition:<id>`); otherwise Master Data `type:<TYPE>`.
- 13.2 **Finding → resolver** (required). Next-action steps and Case-readiness reasons link through the same resolvers as this table (the step's screen + focus, e.g. CAD `case:<id>`, Pricing Lab `exception:<id>`, Covenants `schedule:<id>`, Workspace `section:collections:<id>`):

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
  | Not rated (Rating Modifiers, Capital, covenant library) | Risk Lab (read / govern); rating itself runs on Workspace `section:rating` — Risk Lab's Rate-first state and Spreading link there |
  | No capital projection (ECRA readout) | Workspace `section:capital` |
  | Confirmed doc extraction | Financial Spreading (drafted spread) or Counterparty `tab:suggestions` |
  | Inbound-mail promoted document | Document Intelligence `doc:` |
  | Prior-charge finding, pending revaluation | Collateral Journey `holding:` |
  | Pending master approval | owning screen (`routeForMaster`) |
  | Pending noting / pricing exception | Notings / Pricing Lab focus |
  | Sanction letter draft | Document Generation `doc:` |
  | MER item | Monitoring `item:` |
  | SLA breach / committee gate blocked | Workflow Tracker `stage:` |
  | Stage notification failed | Notifications |
  | External rating pending acceptance | Counterparty `tab:external-ratings` |
  | Ownership transfer | Counterparty header |
  | Drawing-power shortfall | Exceptions / Disbursement |
  | AI capability off | AI Governance `capability:` |
  | Calibration draft | Calibration Impact Preview |
  | Query / RFI | read-only thread on My Workspace (`query:`) |

  Workspace section focus names (`section:<name>`, honoured by DealWorkspace's FOCUS_SECTION): `facilities`, `collateral`, `documents`, `spreading`, `rating`, `capital`, `pricing`, `approval`, `covenants`, `proposal`, `booking`, `monitor` (the EWS disposition inside Book & monitor), `collections`. The `:<id>` forms select a record inside the section: `monitor:<EWS signal id>`, `collections:<case id>`, `documents:<inbound mail id>`.

- 13.3 **Chains that must link both ways:**
  - Counterparty ↔ Deals (`counterparty:` filter, "+ New deal for this counterparty") ↔ Customer-360 ↔ Limits
  - Groups ↔ Global Cash-flow ↔ Projections `tab:consolidated`
  - Spreading → Risk Lab → Pricing Lab → Credit Proposal → Decision Cockpit ↔ Committee Room ↔ Conflict of Interest
  - Structuring ↔ Syndication ↔ Syndication IM
  - Document Generation → Document Execution → Document Versions → Document Compare
  - CAD → Disbursement → Limits
  - Monitoring ↔ SRM ↔ Notings
  - Risk Lab Model tab ↔ Rating Questionnaire
  - Rule Packs ↔ Calibration Impact Preview

  The Deal Workspace "Modules for this deal" row is generated from the registry (`dealScreens()`), so it cannot drift. It adds the missing Covenants, Credit Proposal, Limits, Monitoring, Exceptions, Company Rating, RAROC Roll-ups, Collateral Journey, Risk Notes and Workflow Tracker (DealWorkspace.tsx:86-99). `dealScreens()` lists every deal- and record-deal-scoped nav screen **plus the screens flagged `dealModule`** whose own context is not the deal — Limits and Collateral Journey (counterparty) and RAROC Roll-ups (book); each entry opens through `dealModuleRoute(screen, deal)`, which gives a counterparty-scoped module the deal's own `counterpartyRef` as `cp`.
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

**Lint** (`frontend/scripts/ui-contract-lint.mjs`, foundation-owned).

```bash
cd frontend
node scripts/ui-contract-lint.mjs                        # report over every file in src/ (exit 0)
node scripts/ui-contract-lint.mjs --strict <owned files> # exit 1 on any violation in those files
node scripts/ui-contract-lint.mjs --inline-styles <files> # per-file inline-style counts vs the baseline
node scripts/ui-contract-lint.mjs --rule=no-raw-table    # narrow the report; --json for machine output
npm run ui:lint / npm run ui:lint:strict -- <files> / npm run ui:inline-styles
```

Output is `file:line  rule  message`, then a per-rule summary. Exceptions sit **on the line, or the line above**: `// ui-contract: allow <rule> — <reason>` (JSX: `{/* ui-contract: allow <rule> — <reason> */}`). `<rule>` is the rule id, the id without `no-` (`raw-table`), or an alias (`optional-read` = `no-swallowed-read`, `ai-badge` = `ai-badge-needs-reason`, `raw-vocab` for §9.1). **A reason is mandatory** — an allow without one is itself a violation (`allow-needs-reason`). Inside a multi-line JSX tag, put the comment directly above the offending attribute line. Rules:
- `no-native-dialog` (window.prompt / confirm / alert, and a bare `confirm(` in a file that declares no `confirm`), `no-ai-tint` (Badge / Button / GateButton `kind="ai"` **or any `"ai"` a `kind={…}` expression can resolve to** — `kind={x ? "ok" : "ai"}` is the conditional DRAFT-purple defect; `var(--ai`), `ai-badge-needs-reason` (**every AI mark needs a stated reason**: `<AiBadge>`, `lane="ai"` / `advisoryLane="ai"` on any component — with or without `laneLabel` —, a **conditional** lane that can resolve to `"ai"` (it re-derives a flag the object carries: pass `modelDrafted={flag}`), and a literal `modelDrafted={true}` / bare `modelDrafted`)
- `govflow-lane` (no `lane` / `modelDrafted`, or the deprecated `lane="deterministic"`), `govsplit-lane`
- `no-badge-err`, `no-inline-colour` (hex / rgb / hsl / `var(--…)` in a `style={{…}}`, **in a style object passed by name** — `style={S}`, `style={S.box}`, `style={c ? A : B}` — **or spread** into one — `style={{...S}}`), `no-undefined-class` (§10.3, incl. `.gate` outside Notice, `.rowlink.active|selected`, `p|td|div.prov`, a bare `.label`)
- `no-raw-select`, `no-native-date`, `no-raw-file-input`, `no-raw-table`
- `no-html-injection` (`dangerouslySetInnerHTML`, `srcDoc` outside DocumentFrame), `no-swallowed-read` (`.catch(() => null | [] | ({}) | {})`)
- `no-fabricated-actor` (any ACTORS / persona literal outside Login and app-context), `no-canned-payload` (§7 strings, keyed canned notes such as `note: "ok"`, attestations hard-coded `true`, a prefilled `initial` on an `*amount*` confirm field)
- `no-raw-json` (§8A.5: `JSON.stringify(` outside a request body / storage / download / dependency key / clone / equality / raw-editor state, and a `<pre>` whose child is not a prose string; the colon allow form `// ui-contract-allow no-raw-json: <reason>` is accepted for every rule)
- `no-filter-in-ref`, `no-local-toast`, `no-local-ref-state` (`useState(…)` seeded from the active deal under **any** name it is read by: `ctx.ref`, `useApp().ref`, `ctxRef`, a destructured `const { ref } = useApp()` / `{ ref: alias }`, or `x.ref` for `const x = useApp()`)
- `one-page-header` (routed files — derived from App.tsx's `ROUTES` map plus DealWorkspace; Portal excluded), `no-gov-banner`
- `button-kinds` (kind ∈ default · ghost · subtle · danger — **every string a `kind={…}` expression can resolve to** is checked, so `kind={c ? "primary" : "ghost"}` fails; comparison operands such as `x === "NOTED"` are not results), `header-actions` (≤ 2 default-kind Buttons in the PageHeader `actions` slot)
- `gate-consequence` — a **warning**, never counted and never failing `--strict`: a GateButton that posts a credit-consequential write (decision route / decide, confirm spread / rating, CAD complete / limit release, drawdown authorize / release) or whose plain label names one, with neither `consequence=` nor `nextOwner=` (§7.2a).
- `inline-style-count` (`--strict` only): an owned file's `style={…}` count exceeds `frontend/scripts/inline-style-baseline.json` (critic 30). The baseline was written at foundation time (`--inline-styles --write-baseline`); a unit may LOWER its entries, never raise them.

Violations are reported on the offending attribute's line (an allow comment there, on the line above it, or on the tag's first line applies). `--json` output is written synchronously, so piping it never truncates. At foundation time the non-strict report over all of `src/` lists ~950 violations in 81 of 99 files; that is the page units' work list.

**Fixtures** (`frontend/e2e/contract_fixtures.mjs`, critic 32): creates, through the gateway as named actors, a USD counterparty + deal taken through the whole pre-sanction path **in order** — spread confirmed, rated + confirmed, capital, pricing, routed per DoA (`credit.ops`), **APPROVED by a second human** holding the routed authority (`cro`; a committee tier takes distinct votes) and marked APPROVED — so it satisfies `isSanctionedDeal` and the approved-deal screens (CAD, Disbursement, Drawing Power) have a USD subject (`usd.status`, `usd.sanctioned`, `usd.decision` record it); then its facility + USD limit node, a CONFIRMED projection, a released drawdown + OPEN collections case + PROPOSED write-off (proposer `collections.head`) — post-sanction steps run only on the sanctioned deal —, a PENDING segment reclassification (proposer `rm.user`), a PENDING CP_MASTER (`UICONTRACTFX`) and a PENDING AI_GOVERNANCE record that proposes `enabled:true` (approving it changes nothing), and the first sanctioned deal as `sampleRef`. The **rating-review sweep is opt-in (`--sweep`)**: it is book-wide and state-changing on a shared stack (`--no-sweep` is accepted and is the default). Writes `$E2E_FIXTURES` (default `<tmp>/helix-contract-fixtures.json`); reuses a previous set while its deal still exists — a reused deal that is not sanctioned is repaired in place (priced, routed, approved), never duplicated — and `--force` rebuilds.

**Sweep** (`frontend/e2e/ui_contract_sweep.mjs`, needs the stack + a Vite). `E2E_BASE_URL=<vite> node e2e/ui_contract_sweep.mjs [--routes=a,b] [--widths=1440,390] [--report=x.json] [--foundation-only]`. SAMPLE_REF is the env, else the fixtures' `sampleRef`, else the first `isSanctionedDeal` on the gateway. It seeds the active deal once through `#/risklab/<SAMPLE_REF>` and then opens every other route **without** the ref, so the deal must be carried by the shell. Per route, at both widths:
- foundation-owned: **F1** the browser tab (the shell's screen name) is the registry label; **F2** the URL hash is `#/<view>[/<SAMPLE_REF>]`; **F3** (390) `.content` starts ≤ 120 px down; **F4** (≥ 1280) the topbar is one row; **F5** the topbar and the DEMO banner fit the viewport; **F6** no `.badge.err` / `.badge.ai` / `.gov-badge.ai` in the chrome (no slogans in the shell), and on provider=none no AI-purple Credit Intel launcher / dock header (a class-based tint no badge check can see); **F7** no topbar deal chip while a `.deal-bar` is mounted (critic 13 — only where one exists); **F8** no console / page error **attributed** to a foundation file — a React warning by the component it names ("Check the render method of `X`", "… while rendering a different component (`X`)") resolved through `X`'s component-stack frame or the file that defines `X`; any other error by its `/src/` frames and location — only foundation frames → foundation, innermost frame in a page → page, innermost in a primitive a page composed → "unknown", booked under P3 with both files named (the console location of a React warning is react-dom's bundle, never a `/src/` file); a deliberate `[ui-contract] …` misuse diagnostic logged by a primitive is the calling page's fault and goes to P3; **F9** (390) no shell element (FAB, dock, topbar, toast) covers a visible button
- page-owned: **P1** exactly one `.page-header`, whose `h1` equals the registry label; **P2** the §14 overflow check with the clip disabled and the header InfoDot opened; **P3** no console or page errors other than those F8 attributes to the foundation; **P4** no `.badge.err` / `.badge.ai` in `.content`; **P5** deal-scoped routes: `.deal-bar` shows the sample deal; **P6** (390) visible buttons / links / tabs ≥ 40 px tall, dense tables exempt (critic 31 ii), and a link **inside a sentence** (display inline, real words beside it in its parent — the WCAG 2.5.8 inline exception) exempt; every foundation control (InfoDot, EntityPicker / DatePicker triggers, Tabs, NavLink chips / buttons, the deal / counterparty bar links, header actions, empty-state actions, governed chips) is a ≥ 40 px target on touch widths, so a unit's P6 failures are its own; **P7** (390) nothing fixed covers a visible button (31 iii); **P8** (390) no fixed-width input / select over 160 px outside a scroll container (31 iv); **P9** provider=none: no `.gov-badge.ai` in `.content` (ActorTypeChip "AI" audit rows — identified by `data-chip="actor-type"`, **never by their text**, so a bare `<AiBadge label="AI"/>` still fails — and at most one Model Builder prompt-field badge are allow-listed — critic 20); **P10** no raw JSON visible in `.content`, open dialogs or toasts — text runs and titles against the §8A.6 shapes, `[data-raw-json-editor]` and iframes skipped (failing)

It writes a JSON report and exits 1 on any failure (`--foundation-only`: on a foundation failure; `--report-only`: never — a work-list run). A unit's DoD is its own routes passing.
- **`--nav=modules` (default) | `case` | `case,modules`** (case navigator). Module mode adds **M1** (once) each persona's sidebar `[data-view]` list and landing equal `e2e/fixtures/nav-baseline.json` (captured before the case navigator) plus its stated deltas, and **M2** a non-hub route mounts no case state and, on a book / config / record screen, issues no case-only read. Case mode adds (foundation-owned) **C1** stage routes render `.case-frame[data-stage=stageOf(key)]`, hubs too, others none; **C2** exactly one `.deal-bar` in `.content` (the case head, `data-deal` = SAMPLE) and no visible `.deal-bar-picker` outside `.case-head` (an in-body "Deal" picker is a WARN); **C3** five `.stage-seg[data-status]` in the case-rules vocabulary; **C4** a `.nba-strip` (the one next-action callout) or `[data-nba-card]` whose control (`.nba-control > a`), if any, is an `a.navlink-btn` to a registry key; **C5** the rail has home + `.nav-all-modules`, and the screens panel the Case section (5 `.nav-stage` with a case open); **C6** at ≥ 1280 with the cards closed the page h1 starts ≤ 380 px (390: P2); **C7** zero non-GET requests during the case pass (the only exemptions are a page's own stateless read POSTs that it sends in both modes, each named in the sweep's `PAGE_READ_POSTS` — today Model Builder's live `models/validate`); **C8** `#/<counterparty screen>?cp=<another counterparty>` is unframed with the picker and the mismatch Notice — on Limits when the viewer can open it, else on the first other stage-mapped counterparty screen in their scope (Counterparties, Collateral Journey, Source Feeds); with none in scope it reads SKIP with the reason, never a timeout. The sweep follows the signed-in viewer (`E2E_ACTOR`): **S0** a route outside the viewer's workspace scope (a nav screen their sidebar does not list; hubs are always openable) is not swept as a page — it must bounce to the landing, and reads SKIP; the deal is seeded through Risk Lab when in scope, else Deal Workspace; a fixtures `sampleRef` the stack no longer holds is replaced by the first sanctioned deal (a WARN), so no deal-dependent check tests a "Deal not found" head.

**Case navigator suites.** `node frontend/scripts/case-rules-selftest.mjs` (`npm run case:selftest`, plain node 22): the pure rules table-driven (≥ 60 cases; it fails on a runtime import in case-rules.ts / case-stages.ts). `e2e/case_nav.mjs` (read-only, the case-navigation unit). `python3 scripts/case_nav_needles.py [--src=…] [--unit=…] [--expect-fail]`: per-unit label needles in `scripts/case_nav_needles/*.json` (a missing file is a failed needle); `scripts/e2e_frontend_labels.py` section 4l runs them all plus the selftest. Lints `journey-place` and `nba-no-write` (above).

**Case header** (`E2E_BASE_URL=<vite> node e2e/case_header.mjs [--widths=1460,390] [--views=workspace,cockpit,spreading]`, read-only): picks one deal per shape from the gateway (routed multi-facility, routed in a deal currency that is not the matrix's, unrouted single-facility, unrouted FX-converted, FX_UNAVAILABLE, routed on the obligor aggregate, legacy no-basis) and asserts the §2.2a facts' `data-amount` / `data-currency` / `data-value` equal routingBasis / the envelope / the risk summary / RatingValidity, the owner card's state, no overflow, a 40 px InfoDot on touch, and that the one confirm it opens (and cancels — no write may leave the browser) states its §7.2a consequence.

**Browser smoke** (`npm run e2e:browser`): hash navigation; every screenshot must show its own screen (the browser tab's screen name, and the h1 once migrated); the create-modal step asserts it is on Counterparties before clicking (critic 1).

**Cross-module chains** (verify step, critic 5): each chain of §13.2 / §13.3 is checked end-to-end after all units merge — the landing screen preselects the record, applies the filter, or shows the counterparty. A unit's own acceptance asserts only the navigation it EMITS (the resulting hash: view, ref, filter, focus, cp).

**Review checklist** (contract review step): lanes truthful per §3.2; every human gate reachable and marked; every finding linked (§13.2); module chips and fallback labels per §4; glossary per §11.

---

## 16. Foundation API (what page units code against)

This is the API **as landed** by the foundation unit (it supersedes `foundationUnit.newPrimitives` in the plan where they differ). Everything is backward compatible for existing callers except these deliberate behaviour changes, which units fix on their own pages:
- GovFlow without `lane` or `modelDrafted` renders "<label> · PROVENANCE NOT STATED" on its left half; GovSplit without `modelDrafted` / `advisoryLane` renders NOT STATED; ExplainCard without `modelDrafted` renders NOT STATED (pass `modelDrafted={false}` on deterministic factor cards — critic 21).
- `statusTone` of an unknown status is `"neutral"` (it was `"info"`).
- Navigation is built from the registry with the new labels and groups; navigation hides only a wholly-AI screen when its capability is off (Risk Lab / Pricing Lab / Document Intelligence / CPT / Proposal Commentary no longer vanish).
- `nav(view, "<filter-shaped>")` reroutes to `opts.filter` (Exposures still reads `ctx.ref` until overview-book moves it to `useFilter()`, so its drill-down filter shows unfiltered in between).
- `Button` defaults to `type="button"`; disabled buttons keep their variant and dim.
- `portal.*` calls never send Authorization / X-Actor; the portal is not in the nav.
- `InfoDot`'s closed popover is `display:none` and its open one is viewport-clamped (fixed position).
- A 403 toast / RefusalNotice reads SEGREGATION OF DUTIES only for an SoD refusal; role / posture refusals read NOT AUTHORISED and capability refusals AI CAPABILITY OFF (§7.5).
- `SubjectLink` / `routeFor` never fall back to the active deal / counterparty (§13.1): a scoped record without its own deal / cp renders the plain reference unless its focus names it.
- The Credit Intel launcher disappears with the `copilot` capability and is neutral on provider `none`.

### 16.1 `screens.ts` — the registry

| Export | Shape |
|---|---|
| `ScreenContext` | `"deal" \| "record-deal" \| "record" \| "counterparty" \| "book" \| "config" \| "none"` (critic 13 split `record-deal` / `record`) |
| `ScreenMeta` | `{key, label, group, scopeGroup, context, purpose, info, aiCapability?, wholeAi?, dealModule?, nav}` — `dealModule`: works on a deal although its own context is not `deal` (Limits, Collateral Journey, RAROC Roll-ups) |
| `SCREENS`, `DISPLAY_GROUPS` | every route incl. `workspace` (Originate, scopeGroup Overview), `commentary` ("Proposal Commentary", Decide, scopeGroup Overview), and non-nav `portal` / `notfound` |
| `screenMeta(key)`, `isScreen(key)`, `navGroups()`, `groupOf(key)` | lookups |
| `isDealScoped(key)` / `writesDealToUrl(key)` | deal / record-deal; deal / record-deal / record |
| `dealScreens()` | `{group, items: ScreenMeta[]}[]` — the Workspace "Modules for this deal" row (§13.3): deal- and record-deal-scoped nav screens **plus every `dealModule` screen** (Limits, Collateral Journey, RAROC Roll-ups), not the workspace; `isDealModule(s)` is the predicate |
| `dealModuleRoute(s, deal)` | `{to, deal, opts?: {cp}}` NavLink props for one deal: a counterparty-scoped module gets `cp = deal.counterpartyRef`; a book module keeps the deal in memory only |
| `subjectTypeLabel(code)` | stored PascalCase or UPPER_SNAKE → "Deal", "Counterparty", "Facility", "Collateral", "Exposure", … |
| `CAPABILITY_CONTROLS` | control → capability key (e.g. `"risklab.macro": "macro-impact"`, `"cad.docVerify": "cad-doc-ai"`) |
| `isSanctionedDeal(d)`, `SANCTIONED_STATUSES`, `SANCTIONED_LABEL` | APPROVED / CONDITIONALLY_APPROVED / DISBURSED — "approved deals" |
| `isSyndicatedDeal(d, refs?)`, `SYNDICATED_LABEL` | `structureType === "SYNDICATION"` on the object, else membership of `refs` (see `useSyndicatedDeals`) |
| `CODE_DOMAINS`, `CodeDomain` | the seeded CODE_VALUE domains (§9.1) |

Renames: Doc Intelligence → **Document Intelligence**, MIS · Reports → **Book MIS**, TAT · MIS Reports → **TAT · Operations Reports**, Doc Versions · Stages → **Doc Versions**; Customer Portal leaves the nav; `commentary` is the nav item **Proposal Commentary**. Then (docs/NAV-REDESIGN.md §2.2): Deals → **Deal Pipeline**, IP Notes → **In-Principle Notes**, Banking ASR → **Account Statement Review**, RAROC Cases → **RAROC Calculator**, CAD · Documentation → **CAD Checklist**, Doc Generation → **Document Generation**, Doc Versions → **Document Versions**, MOE Perfection → **Security Perfection (MOE)**, Disbursement · CPs → **Disbursement & CPs**, Monitoring · MER → **Deferrals & Conditions (MER)**, SRM · Renewals → **Reviews & Renewals (SRM)**, Monitoring Artifacts → **Visits & Monitoring Reports**, Exceptions · Ticklers → **Exceptions & Reminders**, Delegation · Casework → **Queues & Delegation**, TAT · Operations Reports → **Turnaround (TAT) Reports**, Country ICR Review → **Country FI Review (ICR)**, Book MIS → **Portfolio MIS**.

### 16.2 `app-context.tsx` — the context

```ts
type NavOpts = { filter?: string; focus?: string; cp?: string };
type Nav = (view: string, ref?: string, opts?: NavOpts) => void;   // ref undefined keeps the deal; "" clears it
type NotifyKind = boolean | "err" | "sod" | "authority" | "capability" | "ok"; // true = "err" (legacy); refusal kinds per §7.5
interface AppCtx {
  actor: string; roles: string[]; notify(text, kind?: NotifyKind): void; nav: Nav;
  ref?: string; aiEnabled: Record<string, boolean>;
  view: string; filter?: string; focus?: string; focusSeq: number; cp?: string;
  setDeal(ref?: string): void; setCounterparty(cp?: string): void; setFilter(f?: string): void;
  consumeFocus(): void;
  refreshAi(): Promise<void>;             // re-reads BOTH governance.resolved() and the LLM provider
  refreshLlm?(): Promise<void>;           // the provider only — LLM Configuration calls it after a save
  llmProvider?: string | null;            // "none" | provider | null (unreadable) | undefined (loading);
                                          // refreshed by refreshAi/refreshLlm, LLM_CHANGED_EVENT and window focus
  recentDeals: string[];                  // most recent first, max 8 (localStorage helix.recentDeals)
  workspace?: Workspace;                  // resolved role scope
  registerDealBar(): () => void; dealBarMounted: boolean;
}
canOpen(view, {aiEnabled, workspace}) / cannotOpenReason(view, ctx)   // wholly-AI gate + role scope on scopeGroup
routeFor(type, id, extra?: {deal?, cp?}) => {view, ref?, opts?, dealFromFocus?} | null
                       // stored PascalCase types + UPPER_SNAKE aliases; NEVER falls back to the active
                       // deal / counterparty: a scoped type without extra.deal / extra.cp routes only when
                       // its focus names the record (dealFromFocus — the href carries no deal), else null;
                       // a fixed section / tab focus carries the id (`section:collections:7`)
focusTarget(value) => {name?, id?}       // "collections:7" → {name: "collections", id: "7"}
routeForMaster(type, id?, recordKey?) => Route
parseHash(hash) / buildHash(view, ref?, opts?) / isFilterShaped(ref) / normaliseType(type)
isNavEnabled, AI_BY_NAV (kept for existing callers), ACTORS (Login only)
```
`helix:navigate` (CustomEvent) still works and now accepts a view string **or** `{view, ref?, opts?}` — CalibrationPreview's `openCalibrationPreview` keeps working unchanged (critic 35). `api.ts` exports `LLM_CHANGED_EVENT` (`"helix:llm-changed"`, detail `{provider}`), which `llm.saveConfig` dispatches after a successful save; the shell answers it by refreshing `ctx.llmProvider`. **LLM Configuration must still call `ctx.refreshLlm()` (or `ctx.refreshAi()`) after a save** — the event is the safety net, not the contract.

### 16.3 `ui.tsx` — primitives

**Shell and context**
- `PageHeader({lanes: Lane[], laneLabels?, aiCapability?, title?, purpose?, info?, context?: "deal" | "counterparty" | "none" | ReactNode, dealFilter?, dealFilterLabel?, cpFilter?, actions?, status?})` → `<header class="page-header" data-view data-lanes>` with `h1.page-title` (registry label), one InfoDot (registry info), `.ph-purpose`, the lanes recorded as `data-lanes` in canonical order (no lane chips — docs/NAV-REDESIGN.md §2.4; `laneLabels` is kept for the call sites and not drawn), an **AI suggestions off** status when the page's AI capability is switched off, the `status` slot, then the context row. No banner variant.
- `DealContextBar({filter?, filterLabel?, label = "Deal"})` (`.deal-bar[data-deal]`; registers itself; renders `DealCaseFacts({reference, deal})`, §2.2a — reads via `case-header.ts`: `useCaseHeader(ref, version?)`, `useCaseTasks(ref, version?)`, `invalidateCaseHeader(ref)`, and the pure `proposedExposure` / `existingExposure` / `caseRating` / `validityText` / `caseTasks`), `CounterpartyContextBar({filter?, label = "Counterparty"})` (`.cp-bar[data-cp]`).
- `RequireDeal({children: (ref, deal) => ReactNode, title?, sub?, filter?, filterLabel?})`, `RequireCounterparty({children: (cpRef, cp) => ReactNode, title?, sub?})`.
- Hooks: `useDeal() → {ref?, deal, loading, error, errorStatus?, setRef}` · `useDeals() → {deals, loading, error, errorStatus?, reload}` (session-cached; `reloadDeals()`, `ensureDealInCache(ref)`) · `useCounterparty() → {cpRef?, cp, loading, error, setCp, derivedFromDeal}` · `useCounterparties()` (`reloadCounterparties()`) · `useSyndicatedDeals() → {refs, loading, error, filter, label}` · `useFilter() → [filter?, setFilter]` · `useFocus(kind, onFocus?) → string | undefined` · `useAiCapability(key) → boolean` · `useCanOpen(view) → boolean`.

**Links**
- `NavLink({to, deal?, opts?, kind?: "link" | "chip" | "button", title?, showDisabled?, withoutDeal?, className?, children})` → `<a class="navlink" href="#/…">` (new-tab safe; plain click navigates in place); null when `!canOpen` unless `showDisabled`. `deal` undefined carries the active deal unless `withoutDeal`.
- `SubjectLink({type, id, label?, deal?, cp?, title?})` → NavLink via `routeFor(type, id, {deal, cp})`, else `<span class="ref">`. Pass the record's own `deal` / `cp` whenever the row carries them; a record the route cannot place renders the plain reference and **never inherits the active deal / counterparty**.

**Governance**
- `type Lane = "ai" | "human" | "det" | "source"`; `type LaneProp = Lane | "deterministic"` (deprecated alias).
- `GovFlow({ai, human, note?, lane?: "ai" | "deterministic" | "det" | "human" | "source", modelDrafted?, aiLabel?, engineLabel?})`.
- `GovSplit({advisoryLabel, advisory, authLabel, auth, modelDrafted?, advisoryLane?: LaneProp, authBadgeLabel = "AUTHORITATIVE", unchangedLabel = "UNCHANGED"})` — the left pane's class and tint follow the resolved lane.
- `ProvenanceBadge({modelDrafted?, aiLabel?, engineLabel?})` (unchanged), `provenanceFromActor(by) → boolean | undefined` (`ai:` / `llm…` / `model…` → true; `engine:` / `system…` → false).
- `SourceBadge({source, simulated?, asOf?, label?})`, `ActorTypeChip({type})` (every chip carries `data-chip="actor-type"`; the sweep's P9 allow-lists the AI one by that marker), `FallbackBadge({label?})` ("BUILT-IN FALLBACK · NO MODEL").
- `providerIsLive(ctx.llmProvider) → boolean` — the one test every AI-coloured shell element uses (PageHeader AI lane chip, Credit Intel launcher).
- `ModuleStatus({module: "FinExtract" | "Auto-scoring" | "AI CAM", status: {available, message?, clientCallsAModel?} | null | undefined})`, `ModuleFlow({module, verb, modelCalled?: boolean | null, human, note?})`.
- `AiBadge`, `HumanBadge`, `DeterministicBadge`, `Unchanged`, `SimChip` keep their APIs (they now carry `data-lane`).

**Status**
- `statusTone(status) → "ok" | "warn" | "bad" | "info" | "neutral" | ""`, `type Tone`, `StatusChip({status?, label?, tone?: Tone, title?})` → `span.badge.status-chip[data-status]`, uppercased with spaces. `GradeBadge` unchanged.

**States**
- `useAsync` returns `AsyncResult<T> = {data, error, errorStatus?, loading, reload}`.
- `LoadingState({label?, rows = 3})`, `ErrorState({what, error, status?, onRetry?})` (403 → RefusalNotice; 502/503/504 → unreachable copy), `RefusalNotice({message, rule?, kind?: RefusalKind})` (`RefusalKind = "sod" | "authority" | "capability"`, default `classifyRefusal(message)`; the `rule` chip shows only for `sod`; `capability` links to AI Governance), `classifyRefusal(message) → RefusalKind` (§7.5), `DegradedNotice({source, error?, children?})`, `AsyncState<T>({q, what, isEmpty?, empty?: {title, sub?, action?, glyph?}, notFoundIsEmpty?, children: (data) => ReactNode})`, `EmptyState` (unchanged).

**Actions**
- `useAction() → {run, busy, refusal, refusalKind, clearRefusal}`; `run<T>(fn: (input?: AskResult) => Promise<T>, opts?: {success?: string | ((r) => string), reload?, confirm?: AskSpec, onDone?, onError?, conflict?: string | ((msg) => string)}) → Promise<T | undefined>`. Cancel → undefined, no request; 403 → `notify(msg, classifyRefusal(msg))` + `refusal` / `refusalKind` (§7.5 — SoD only for an SoD message); 409 → conflict copy (overridable); other → `notify(msg, "err")`.
- `useConfirm() → (spec: AskSpec) => Promise<AskResult | null>`; `AskSpec = {title, body?, confirmLabel?, cancelLabel?, tone?: "default" | "danger", fields?: AskField[], wide?, consequence?, nextOwner?}` (§7.2a); `AskField = {name, label, kind?: "text" | "textarea" | "number" | "date" | "select" | "checkbox", required?, options?: SelectOption[], hint?, initial?, min?, max?, placeholder?, validate?: (value, all) => string | null}`; `AskResult = Record<string, string | boolean>` (semantics §7.3). `ConfirmHost` is mounted once by App (and by the portal shell).
- `GateButton({allowed, reason?, consequence?, nextOwner?, ...ButtonProps})` — disabled with a visible `.gate-reason`; `consequence` / `nextOwner` go to the confirm its click opens (§7.2a).
- `Button({children, onClick?, kind?, disabled?, busy?, title?, size?: "sm", type?: "button" | "submit" = "button", ariaLabel?, className?})`; `ButtonProps` exported.
- `Toast({msg: {text, err?, kind?: "ok" | "err" | "sod" | "authority" | "capability"} | null, onClose})` — shell-only (pages call `ctx.notify`); the three refusal kinds stay 7 s with their prefix: `sod` HumanBadge SEGREGATION OF DUTIES, `authority` neutral NOT AUTHORISED, `capability` neutral AI CAPABILITY OFF.

**Layout and data**
- `StatGrid`, `Stat({label, value, delta?, tone?: "ok" | "warn" | "bad" | string, onClick?, title?})` (token tones draw the top rule; warn / bad also colour the value), `KeyValue({items: [ReactNode, ReactNode][], keyPrefix?})`, `Notice({kind?: "gate" | "info" | "warn" | "err" | "ok", lane?: LaneProp, laneLabel?, title?, role?, children})`, `Panel({title?, right?, className?, children})`, `Fold({label, children, defaultOpen?, forceOpen?, count?, id?, className?})`, `Progress({value, max = 1, tone?, label?})`, `TableScroll`, `DocumentFrame` (`forwardRef<HTMLIFrameElement>`; `{html, title, maxHeight = 560, className?}`) + `printDocumentFrame(el)`.
- `DealInboxTabs<K = "all">({active, onChange, count?, inboxKey?: K})` — the §2.4 pair "This deal" | "All open (n)" (`count` null / undefined → no number); every record-scoped screen uses it instead of hand-rolling the labels.
- `DataTable` adds `minimal?`, `loading?`, `error?`, `Col.nowrap?` and `Col.title?` (header tooltip). Its default cell renders an object / array / serialised structure through `ValueView compact` (scalars stay `String(v)`), and its default sort / filter / CSV basis flattens one through `plainText(v, {full: true})` — never `[object Object]`.
- **Human value rendering (§8A)** — `humanizeKey(key: string): string` (camelCase / snake_case / SCREAMING_CASE / kebab / dotted paths → sentence-case words joined, a path's segments by " · "; acronyms PD, LGD, EAD, FX, CCF, RAROC, RWA, ECL, DoA, ID(s), CIF, KYC, CDD, UBO, PAN, DIN, GST, SHA-256, LTV, DSCR, ICR, EBITDA, MER, CAD, CAP, EWS, ERM, GL, CPR, INR, USD, AED, SLA, TAT, SoD, AI, API, URL, JSON, AI CAM, LLM, CSV, PDF, RM, CFO, FCF; `gte`/`lte`/`pct` → ≥ / ≤ / %; DATA-code keys stay as written: `AAA`, `BBB+`, `IN-RBI`, `USD/INR`, `1Y`) · `formatScalar(value: unknown, key?: string): string` (null / undefined / "" → —; booleans Yes / No; finite numbers en-US grouped, ≤ 6 dp, no unit added, a year-like integer or a key naming a year / code / version / id ungrouped; ISO date → `fmt.date`, ISO date-time → `fmt.dateTime`; ≥ 24-hex hashes and UUIDs → `abcd12…ef90`; a serialised JSON / Java Map / List string → its plainText; other strings verbatim) · `ValueView({value, depth? = 0, maxRows? = 10, compact? = false, k?})` (scalar → formatScalar, a hash / UUID mono-short with the full value in a title; array of scalars → neutral chips; array of objects → a compact table with humanised union-of-keys headers and ValueView cells, "Show N more" past `maxRows`; object → an indented key/value list, a nested object or table drops under its label; depth > 3 → an "N more fields" disclosure; `compact` renders an object as inline "Key value" runs; a serialised string is parsed first; never JSON.stringify) · `plainText(value: unknown, opts?: {full?: boolean}): string` ("Key: value · Key: value", nested objects in parentheses, arrays joined ", " / lists of objects "; "; empty → ""; `full` keeps scalars exactly as stored — the sort / filter / CSV basis) · `isOpaqueId(v): v is string`, `shortId(v: string): string`.
- `GateButton`'s reason carries `data-action` (its label); inside `.row` / `.btnrow` a blocked gate's box dissolves (`display: contents`) so its button aligns with its neighbours and the reason takes its own full-width line beneath the row, prefixed with the action.
- `xai.tsx`: `normalizeCitations` never JSON — a map key is a humanised source label (`XaiCitation.labelled?: boolean` drops the mono style), leftover nested values read via plainText (full value in a title when shortened), and an object made only of id / hash lists reads as a sentence (`{narrativeIds:[19], memoIds:[1], packageSha256s:[…]}` → "Narrative 19 · Memo 1 · Package b1225e…ef90").
- `config-forms.tsx` (read side): `PayloadView({payload, defaultOpen?})` keeps its "▸ N fields" toggle over a `ValueView`; `JsonDiff({before, after})` diffs LEAF paths — nested objects flattened, arrays of objects matched on `id` / `code` / `key` / `name` / `field` (unique on both sides) else by index, arrays of scalars as multisets (`+` / `−` chips, a pure re-order is CHANGED "Same items, new order") — one row per path labelled with humanised segments joined by " · " (the technical path in the row's title), statuses ADDED / REMOVED / CHANGED / UNCHANGED, before / after through ValueView; the BulkUpload parse preview shows one column per payload key (ValueView compact, raw key in the header title) and marks its JSON paste box `data-raw-json-editor`.
- `PendingApprovals<T>({items, rowKey, title?, rule?, maker, describe, renderDiff, onApprove: (t, note?) => Promise, onReject: (t, reason) => Promise, loading?, error?, empty?, reload?})`.
- `CodeSelect` adds `applyMasterDefault?: boolean` (default true). `RichText`'s link button now asks through the confirm dialog (https only) — no `window.prompt`. `InfoDot` clamps to the viewport. `Tabs`, `Modal`, `QuickCreate`, `Field`, `Select`, `DatePicker`, `EntityPicker`, `Workspace`, `MultiFileInput`, `MarkdownView` keep their APIs.

### 16.4 `governed.tsx` — read-only governed chips
`RatingValidityChip({reference})` · `ChargePostureChip({reference})` · `CommitteeGateChip({reference, stageKey = "APPROVAL"})` · `ReRateBanner({reference?, counterpartyId?})` (Clear via useAction + required reason; a GateButton **blocked for the approver of the reclassification behind the flag** — falling back to its `raisedBy`, as the server does — with the visible SoD reason; lane label `SoD · CLEARER ≠ RECLASSIFICATION APPROVER`, a StatusChip per flag) · `CollectionsChip({reference})`. Each fetches once, renders a StatusChip + lane badge + a NavLink to the resolving screen, and degrades to DegradedNotice.

### 16.5 `authz.ts`, `role-scope.ts`, shared components
- `sameActor(a, b)` (case-insensitive; blank is never "same"), `sodReason(actor, {maker?, checker?, rule, makerRole?}) → string | null`, `meetsAuthority(roles, requiredAuthority)`, `isOpsRole(roles)`, plus `canRole`, `can`, `authorityLabel`, `differsFromCreator`, `AUTHORITY_RANK`.
- `LEGACY_SCOPE_GROUPS` (= `ALL_GROUPS`, frozen).
- `xai.tsx` `ExplainCard` adds `modelDrafted?`, `engineBadgeLabel?`, `factorsDeterministic = true` (factor tables carry DeterministicBadge "FACTORS · DETERMINISTIC").
- `PeerBenchmark` carries the one peer chip "PEER VIEW · DETERMINISTIC · ADVISORY" — pages remove theirs.
- `CopilotPanel({reference?, compact?})` (scope follows `ctx.ref` with Tabs This deal | Whole book; answers PROVENANCE NOT STATED), `CREDIT_INTEL_FLOW`; `CopilotDock` (neutral "CREDIT INTEL" title, per-answer NOT STATED, hidden on the copilot route, **mounted only while `canOpen("copilot")`** — so switched off with the capability — and AI-tinted (FAB, header) **only while `providerIsLive(ctx.llmProvider)`**, neutral on provider `none`).
- `CommandPalette` routes hits by identity: counterparty `{cp}`, group `{focus group:}`, country `limits {focus country:}`, exposure `exposures {filter name:}`, deal → workspace; recents keep their opts.
- `notification-center` routes by eventType, then `routeFor(subjectType, subjectRef)`, then the outbox row.
- `pages/PostureChip` is a neutral Badge "RBAC · FAIL-CLOSED" (info) / "RBAC · FAIL-OPEN" (warn) in the identity cluster.

### 16.5a Case navigator API (foundation-owned)
- `case-stages.ts` (no imports; re-exported by `screens.ts`): `StageKey`, `JourneyPlace`, `StageTab {key, primary, carry: "deal"|"cp", appliesTo?: "syndicated"|"committee"|"coi", caseWide?}`, `StageDef {key, n, label, hubKey, tabs}`, `STAGES`, `STAGE_KEYS`, `JOURNEY`, `CASE_GROUP = "Case"`, `CASE_WIDE = {"workspace"}`, `journeyOf`, `stageOf`, `isHubKey`, `isStageKey`, `stageDef`, `stageHubKey`, `stageLabel`, `StageTabFlags {syndicated, committeeMode, coiRequired}: boolean|null`, `UNKNOWN_TAB_FLAGS`, `tabApplies`, `stageTabs(stage, flags)` (a tab is hidden only on a STATED flag), `stageMappedKeys()` (39).
- `case-rules.ts` (`import type` only): `Fact<T>`, `CaseFacts` (shaped for a future server CaseView), `CaseSource` + `SOURCE_LABEL`, `deriveCase(facts) → CaseState {stages[5], active, pill, readiness[4], derivedFrom, failed, contradiction}`, `nextSteps(facts, state) → NbaStep[]` (primary + ≤ 3 also), `viewerStance(step, viewer) → {stance: YOU|YOU_SCOPE|WAITING|UNKNOWN|CLOSED|NONE, text, sod?, convention, control}`, `holdsRule`, `stageInScope(tabKeys, canOpen)`, `waitingOnFor`, `isRouted` / `isSanctioned` / `isPostSanction`, `STAGE_STATUSES`, `STAGE_TONE`, `READINESS_LABELS`, `ROLE_SETS`, `Viewer {actor, roles, lanes, canOpen, labelOf?, holdsAny, meets, atLeast, same}`.
- `case-rules.ts` (owner rules, as the server checks them): `codeLead(code, text)` — the code a renderer leads a quoted reason with, or null when the text already quotes it (every place that shows a stage `code` beside its `detail`, or a readiness `code` beside its `reason`, goes through it: never "X: … — X: …"); `CadMakerFact {actor, act: COMPLIED | RAISED_APPROVED_WAIVER, item}` and `CadFact.makers` (CadService.requireNotAMaker: whoever complied an item or raised an approved waiver — never the case opener `createdBy`; absent = the read names no complier, so no SoD hint and the owner text says the server checks); `cadMakerExcludes(cad, what)`; `COMMITTEE_CLASS` (decision `Authorities.COMMITTEE_CLASS`: a single-signatory decide on one is LEGACY_SINGLE_SIGNATORY_COMMITTEE). The router is excluded only from a committee round — a single-signatory decide has no router exclusion.
- `case-state.ts`: `useCaseState(ref, {active}) → CaseStateResult {ref, facts, state, steps, loading, failed, deal, decisionRow, raw, source, reload}`; `StageSummaryProps {reference, deal, cs, viewer, inScope}`.
- `case-view-facts.ts` (pure): `factsFromCaseView` maps GET /decision/api/case/{ref} into CaseFacts (NOT_STATED → failed with the server's reason, NONE → none, counts instead of rows, origination's lock verdict); `useCaseState` reads it once and falls back to the per-endpoint reads only when that read fails or 404s, naming the path in `CaseStateResult.source` (`CaseStateSource {via: CASE_VIEW | FAN_OUT, read, text, …}`). On the fallback path the case head's "Case facts" line says "· read per endpoint (fallback)" (`data-case-source="FAN_OUT"`, the reason in its title; it rides on that line so the frame grows no line, C6); the hub's "Derived from" line names the path on both.
- `case-next-action.tsx`: `buildViewer(ctx)`, `NON_GATE`, `describeStep(step, cs, viewer) → {headline, owner, stance, consequence, link, blockedBy}`, `firstClause`, `viewerOpenItems`, `RULE_DERIVED_LABEL`.
- `case-frame-context.ts`: `CaseFrameContext`, `useCaseFrame() → {ref, stage, view, state} | null`.
- `case-frame.tsx`: `CaseFrame` (the always-mounted wrapper), `CaseNavSection`, `StageDot`, `stageTabFlags(cs)`, `useStageScope()`, `withheldLine(stage)`, `StageSummaryPlaceholder`.
- `case-header.ts` (additive): `shared`, `maybe`, `useRead`, `useBump`, `useInboxEpoch`, `caseKey(kind, ref, version, bump)`; `invalidateCaseHeader` also evicts the book-wide `cad-inbox` key.
- `app-context.tsx`: `navMode`, `navModeSource`, `setNavMode`, `resetNavMode` (default context: `"modules"`). `role-scope.ts`: `NavMode`, `isNavMode`, `RoleScope.navMode` / `caseLanding` (validated), `Workspace.caseLanding`, `resolveNavMode(actor, roles, overrides?, explicit?)`, `DEAL_LANES`, `CASE_MODE_ROLES`.
- `ui.tsx`: `dealPickerItems`, `DealEligibilityNotice`, frame-aware `DealContextBar` / `CounterpartyContextBar` / `RequireDeal`, `NavLink kind="action"`, `Badge chip=`, `Button ariaPressed`, `useDeals({passive})` / `useCounterparties({passive})`, exported `CaseFact` / `figureNode` / `figureTitle`.
- `pages/StageHub.tsx` (routed `stage-*`) and the summaries `pages/hub-<stage>.tsx` (default export, `StageSummaryProps`).

### 16.6 `api.ts` additions (paths verified against the controllers)
- `inboundMail {mode, list(status?), forDeal(ref), attachments(id), accept(id, {reference?, promoteAttachments?, documentKind?, note?}, actor), reject(id, note, actor), poll(ref, actor)}`
- `collateralRegistry {mode, bindAssetId(collateralId, registryAssetId, actor), search(collateralId, actor), searches(collateralId), review(searchId, {acknowledge, ourRanking?, note?, supersedesSearchId?}, actor), chargePosture(ref)}` + `type ChargePosture`
- `tracking.breaches()` → `GET /decision/api/covenants/tracking/breaches` (book-wide BREACHED / OVERDUE schedules; Covenants uses it to place a focused schedule of another deal)
- `marketData {mode, pull(instrument, actor)}`; `origination.colBindInstrument(collateralId, {instrumentRef, quantity?}, actor)`
- `externalRatings {list(cpRef), live, summary, equivalence, ecra(cpRef, exposureClass = "CORPORATE"), pull(cpRef, agency?, actor), accept(id, note, actor), reject(id, note, actor), refreshEquivalence(cpRef, actor)}`
- `collections {list(ref?), get, open(ref, {facilityRef, daysPastDue, overdueAmount}, actor), monitoringOpen(ref, {daysPastDue, overdueAmount, trigger?}), updateDpd(id, {daysPastDue, overdueAmount, note?}, actor), assign(id, assignee, actor), cure(id, note, actor), proposeRestructure(id, {newAmount?, newTenorMonths?, reason}, actor), restructureApplied(id, actor), legal(id, {legalRef, note?}, actor), proposeWriteOff(id, {amount, reason}, actor), approveWriteOff(id, comment, actor), rejectWriteOff(id, comment, actor)}`
- `ratingReview {list({reference?, status?}), get, validity({reference, policyKey?, jurisdiction?, asOf?}), policy({policyKey?, jurisdiction?}), sweep({asOf?, policyKey?, jurisdiction?}, actor), grantException(id, {reason, deferDays?, deferUntil?, asOf?}, actor), complete(id, note, actor)}` + `type RatingValidity`
- `rationale {precedents(ref), candidate(ref, candidateRef), synthesise(ref, hint, actor), syntheses(ref), synthesis(id), review(id, {approve, note?}, actor)}`
- `workflow + {gate(ref, stageKey = "APPROVAL"), gateHistory(ref, stageKey), sendBack(ref, {toStageKey, note}, actor), withdraw(ref, {note?}, actor), slaSweep(actor) → {flagged}, autoMovementSweep(actor) → {moved}}` + `WorkflowGateView`, `WorkflowApproval`
- `decision + {history(ref), doaLadder(jurisdiction?)}`
- `projections + {versions(ref), captureVersion(ref, reason, actor), scenarios(ref), ttm(ref), consolidated(ref), simulate(ref, iterations?, actor)}`
- `cps + {nudge(ref, actor) → {nudged}}`
- `counterpartyLifecycle {history(id), newBusiness(id), proposeReclassify(id, {toSegment, reason}, actor), approveReclassify(id, reclassId, note, actor), rejectReclassify(id, reclassId, note, actor), reclassifications(id), relend(id, {reason, note?, overrideClosureBlock?, overrideJustification?}, actor), rerateFlags(id), allRerateFlags({applicationRef?, status?}), clearRerateFlag(flagId, note, actor)}`
- `initiation + {requestOwnership(id, {toRm, mode?, note?}, actor), decideOwnership(assignmentId, accept, actor), ownership(id)}` — **the server takes no note on the ownership decision** (the plan's `note` argument does not exist)
- `cad + {verifyDoc(caseId, itemId, {verificationType?, docText?, claimedSignatory?, specimenSignatory?, mandatoryFields?}, actor), docVerifications(caseId), docVerification(id), acceptVerification(id, note, actor), rejectVerification(id, note, actor)}`
- `portfolio.signals(ref)` (GET …/exposures/{ref}/ews — a read, never a scan); `cpt.latestRaw / versionsRaw` (errors propagate)
- `fmt` unchanged (`fmt.pct(v, dp = 2)`; calibration tables may pass 3, stated in the header).

**Shared exports units must keep stable** (cross-unit imports):
- `CalibrationChip({rating, compact})`, `calibrationLabel` and `openCalibrationPreview` from CalibrationPreview.tsx (used by DealWorkspace and RiskLab)
- `PROFILE_POLICY_FIELDS` and `PROFILE_TAB_DEFS` from Counterparties.tsx (used by BorrowerProfilePolicy)
- `JsonDiff`, `NumberInput`, `PayloadView`, `PayloadEditor` and `RationaleBox` from config-forms.tsx (used by Model Builder and Formula Builder). `NumberInput` forwards `id` / `aria-label` / `aria-describedby` / `aria-invalid`, so a wrapping `Field` labels it.
- `CommentaryPanel` from Commentary.tsx (Proposal Commentary is its one host since §4.1 names one AI CAM host; Credit Proposal no longer imports it)
- `RatingExplainPanel` (used by RiskLab, same unit)

---

## 17. Case navigator rules

The case-led navigation (docs/CASE-NAV-PLAN.md) layers stage hubs, a case frame, a Next action and Case readiness over the same screens. It changes no gate, no governance chrome and no backend.

- 17.a **The stage vocabulary.** A stage reads DONE (DONE · LOCKED, SANCTIONED), IN PROGRESS (· WAITING ON <ROLE>), BLOCKED (Monitoring: ATTENTION · n <WHAT>), NOT STARTED (OPENS AFTER SANCTION), CLOSED (DECLINED, WITHDRAWN), NOT APPLICABLE or NOT STATED — and READING while its reads are in flight. Readiness rows read MET · NOT MET · BLOCKED · NOT APPLICABLE · NOT STATED. The case pill follows the first matching state (Case status not stated · Withdrawn / Declined · Referred back · Drawn · Facility released · not drawn · Release recorded · nodes awaiting release / no limit tree · Sanctioned · release pending · Sanctioned · documentation pending · Awaiting decision · <authority> · Credit review in progress · Appraisal complete · review not started · Financial review in progress · Request in preparation).
- 17.b **One source.** Status, readiness and the Next action come only from the case state's reads (`case-state.ts`, plan §5.2) through the pure `case-rules.ts`. Never the workflow-engine stage (P0-1b; engine stage items are only counted), never `application.status` alone: the stored deal status is a fact quoted on the head ("Deal status (origination)"), never the pill. Gating of the post-sanction reads is on sanction, never on release.
- 17.c **Honest states.** Every BLOCKED quotes the server's own refusal code (FX_UNAVAILABLE, SIMULATED_SPREAD, REFER, REQUIRED_AWAITING, CP_GATE, …) — once: a renderer leads the text with the code only when the text does not already quote it (`codeLead`). Every NOT STATED names the source that could not be read. A 404 is "none yet"; any other failure is NOT STATED — a failed decision read never reads as "not routed". A field a controller does not return is never inferred. When the stored status reads sanctioned but the latest decision row is not a sanction, the case rules quote origination's lifecycle verdict (`GET /origination/api/applications/{ref}/lifecycle`; the case view's `lifecycle` section), read on both paths only in that case: when it states derivation `DERIVED`, `inSync` true and a sanctioned `derivedStatus`, the review reads SANCTIONED quoting its `derivedBasisDecisionId`, the latest row reads as a later round (pending / referred back) on top of the sanction of record, and the next action stays the later round's (limit release needs the latest decision approving). Otherwise (no verdict, a failed read, `inSync` false, no approving decision derived, a derivation refusal) it is CR-01: stages 3–5 and the pill read NOT STATED and name the verdict's reason; the UI never resolves the contradiction itself.
- 17.d **The Next action never writes.** It names an owner: a server rule where one exists (a ProtectedAction role set, the CAD checker roles, the DoA authority, a minimum rank, a named owner), otherwise "by convention; the server does not gate this role". The viewer's stance is evaluated authority first, then scope: YOU (one `NavLink kind="action"`), YOU_SCOPE ("You hold the authority (<role>); your workspace scope does not include <screen>", no control), WAITING (including SoD, exactly as the server checks it: the router may not vote in a committee round — a single-signatory decision has no router exclusion; a maker of the CAD case — whoever complied a checklist item or raised an approved waiver, never merely its opener — may not complete it or release its limits; a requester may not authorise), UNKNOWN (no roles known), CLOSED / NONE. See-all is not a role. An owner sentence names what the server checks at that act and no other: opening a CAD case needs a named actor only — the sanction is checked at limit release.
- 17.e **Five separate facts.** Sanctioned · documentation complete · release recorded · available to draw · drawn are never merged into one state or one figure. Drawdown amounts are quoted per currency, never summed across currencies.
- 17.f **The badge.** The Next-action card carries `Badge kind="info"` **RULE-DERIVED · NOT A RECORD** (`data-chip="rule-derived"`): it is the rules' reading of the records — not AI, not of record.
- 17.g **Out-of-scope stages are status-only** (§12.1): the status word and "Waiting on <role>", with counts, amounts, item names and record ids withheld (`data-withheld="true"`).
- 17.h **The rules modules stay dependency-free.** `case-rules.ts` imports types only and `case-stages.ts` imports nothing, so node runs their selftest directly; React-module helpers (release posture, SIMULATED_SOURCE, added / changed after sanction, sanctionOf) are applied by `case-state.ts` before the rules see the facts, and the viewer's authority helpers are injected.
