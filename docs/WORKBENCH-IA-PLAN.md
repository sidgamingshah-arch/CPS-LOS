# Consolidated workbenches — review and implementation plan

## Status (2026-12-09): BUILT

Built on `claude/amazing-mayer-kaCZy` up to `8308985`. The review below (§1–§8) is kept as written. Where the
build differs from it, this section is the record. The binding rules are UI-CONTRACT §1, §12, §12.1 and §17. The
code is in `frontend/src/workbenches.ts`, `case-stages.ts`, `workbench-tabs.tsx`, `workbench-split.tsx`,
`pane-context.ts`, `case-frame.tsx`, `pages/hub-strip.tsx`, `pages/coi-prompt.tsx` and `App.tsx`.

**§8 decisions 1–5 took the recommended answers:** the stage embeds, Quick price in Pipeline & RM Book, Country FI
Review beside the limit tree, Notings case-wide (a case-band link, not a drawer; it also stays a Decision & Committee
tab, see below), and W0 shipped first.

| Wave | What was built |
|---|---|
| W0 | Every routed page is `React.lazy`, each its own chunk, behind one Suspense around the page area. The shell stays in the entry chunk. Measured at W0: the entry chunk went from 2,508 kB (716 kB gzip) to 686 kB (206 kB gzip). |
| W1 | `workbenches.ts`: 16 workbenches in 5 tiers (Personal & Pipeline · Entity Hub · Deal Stages · Book & Research · Administration). Every tab is an existing screen key and keeps its `scopeGroup`. The screens panel lists the workbenches by tier. Quick access maps the role's screens to their workbenches. The command palette indexes every tab as "<Workbench> › <Tab>". The last tab used in each workbench is remembered (`helix.wb.lastTab`, cleared at logout). In module navigation the workbench tab strip sits above the page. Lint `workbench-place` and `npm run workbench:selftest` were added. Credit Intel leaves the tree: the dock is its home, and its route still works. |
| W2 | The five hub pages are gone; `#/stage-<x>[/<ref>]` redirects to that stage's landing. Each stage is made of its Deal Stages workbenches plus embeds, and has a landing tab. On every framed screen of a stage, the stage summary strip above the stage's tabs holds what the hub held. `ctx.openCase` opens the active stage's landing, or the tab its next action names. The Deal file, Workflow & SLA and Notings are case-wide links in the case band. |
| W3 (with W2) | Counterparty & Group 360 is the home of the borrower, its collateral, the source feeds, the limit tree and Customer-360. The stages embed them under their own labels: Borrower and Collateral at Request, Source feeds at Evidence, Limits tree at Release, Customer-360 at Monitoring. |
| W4 | Evidence & Financials (documents ↔ figures) and CAM Authoring Studio (memo ↔ Document Compare) can be shown side by side. |
| W5 | The remaining workbenches are tab groupings of existing screens (in the W1 registry). The pre-vote conflict-of-interest prompt was added to the decide / vote controls (Decision Cockpit, Committee Room, Deal Workspace), and Conflict of Interest stays a tab. |
| W6 | This docs pass covers UI-CONTRACT, NAV-REDESIGN, CASE-NAV-PLAN, CLAUDE.md, the demo manual and the click-through. Not done: the offline HTML copy, the `docs/demo-assets/` screenshots and the pitch deck. The browser suites follow the new routes and DOM, but their commits say they were checked with `node --check` only. The last full regression report (`regression-reports/20261209T161731`) predates the W2 merge. |

**Where the build differs from the plan text**

- **Routes stayed canonical.** The screen key is still the route (`#/<screenKey>[/<ref>][?…]`), so no old link
  needed a redirect. `#/wb-<key>[/<ref>]` is an alias. It resolves to the tab last used in that workbench when the
  reader can still open it, else to the first tab they can open. The shell then replaces it in the address bar, so an
  alias never enters the history. There is no `?tab=` parameter (§5, W1).
- **Side by side is opt-in.** It is off by default and remembered per workbench in the browser (`helix.wb.split`).
  It is offered only from 1280 px, when the page area holds two 520 px panes, and when the reader can open a tab on
  the other side. The second pane's tab is never in the URL (W4).
- **The workbench strip is hidden for a lone tab.** It renders only when the reader can open two or more of the
  workbench's tabs, and only in module navigation. In case navigation the case frame's stage tabs take its place,
  so an unframed screen there (an Administration screen, or a stage screen with no deal open) has no tab row; the
  palette reaches the workbench's other tabs (the screens panel opens its last-used or first tab only).
- **The page Suspense is keyed by view, and page chunks are warmed while the browser is idle.** A page whose chunk has
  not arrived shows an empty placeholder, never the previous page under the new title. After sign-in every page
  chunk is fetched in idle time, except under Save-Data.
- **No `manualChunks` by workbench** (W0). Pages import one another across workbenches, so each page is its own chunk
  (`vite.config.ts` says why).
- **No case-frame drawer** (corrections 6, 8). The Deal file, Workflow & SLA and Notings are links in the case band.
  Withdraw case stays the Workflow Tracker page's own `GateButton`. Notings also keeps its home tab in Decision &
  Committee, because every nav screen has one workbench home, so on Review & sanction it also sits in that group's
  More.
- **A workbench has no header of its own** (correction 3). The routed tab's page renders its own `PageHeader`, so the
  one header on screen is the active tab's, with that screen's context.
- **`JOURNEY` still names a stage** (or `mywork` / `modules` / `shell`), not a workbench and tab. The link from stage
  to workbench is `STAGES[n].groups`.
- **Two screens joined the stages beyond §4:** Company Rating (a Risk, Rating & Pricing tab, so Evidence & appraisal)
  and Workflow & SLA (case-wide; it was `modules`).

---

*Review of "CPS-LOS (Helix): Consolidated Workbench Information Architecture" (2026-12-09), checked against
`frontend/src/screens.ts`, `case-stages.ts`, `App.tsx` and the test suites at `fd495cc`. A plan only: no code has
changed.*

**Owner decision (2026-12-09):** retire the five stage hub pages. Each stage's status and readiness move into a strip
inside the case frame, and the old `#/stage-*` links redirect.

## 1. Verdict

Adopt the proposal, with nine corrections (§3), in seven waves (§7). It is right that the problem is route
fragmentation, not missing functionality. Its migration matrix covers every registry key. But taken literally, it
would take the borrower, the limit tree and Customer-360 out of the stages that need them. It would also hide two
lifecycle-wide records behind one stage, and put a pre-deal calculator inside a case. The biggest single win, lazy
loading, does not depend on the IA, so it goes first.

## 2. What the audit gets right (verified)

| Claim | Check |
|---|---|
| 89 registry entries: 87 in navigation plus `portal` and `notfound` | Confirmed: 84 screens + 5 hubs; `nav: false` on exactly those two. `journey-place` keeps the 89 JOURNEY places 1:1 with the registry |
| Display groups and their sizes | Confirmed (Administration 16, Credit Analysis 12, …) |
| One CAM spans `creditproposal` / `commentary` / `annexures` / `doccompare`; rating spans five routes | Confirmed: all are Review & sanction or Evidence & appraisal tabs in `STAGES` |
| `workspace` repeats as a case-wide tab in every stage | Confirmed: `caseWide: true` in all five stages |
| Counterparty views are scattered across four groups | Confirmed |
| `CopilotDock` and `CommandPalette` exist | Confirmed. The dock is already there; the proposal only removes the `copilot` nav page |
| No code splitting | Confirmed: `App.tsx` has 102 static imports and no `React.lazy`. The production build is **one 2.5 MB chunk (716 KB gzip)** |
| RBAC is per screen via `scopeGroup` | Confirmed. It survives the move if each TAB keeps its screen's `scopeGroup` (§5) |

## 3. Corrections

1. **Stage 1 would lose the borrower.** `counterparties` and `collateraljourney` are primary tabs of Request &
   structure today, and KYC / CDD is a stage-1 act. Making Counterparty & Group 360 their only home moves KYC out of
   the case. **Fix:** Counterparty & Group 360 is the canonical home. Request & Structuring carries a **Borrower** tab
   that renders the same workbench, scoped to the deal's counterparty (`carry: "cp"`, as today), not a second copy.
2. **The same applies to `limits` and `customer360`.** `limits` is a primary tab of Documentation & release (the
   limit tree is read at release), and `customer360` is a primary tab of Monitoring. **Fix:** embed the Counterparty
   360 *Limits Tree* tab in Docs, CAD & Release, and its *Overview / 360* tab in Covenants & Monitoring, scoped to the
   case.
3. **A workbench mixes contexts.** The page header's context bar comes from the screen's `context`, and the proposed
   workbenches mix them:
   - Pipeline & RM Book: `deals` book, `opportunities` none, `cpt` counterparty, `ipnotes` / `scf` / `icrcountry` record.
   - Counterparty & Group 360: counterparty, record (`groups`, `globalcashflow`), and deal (`customer360`).
   - Portfolio Analytics: `dashboard`, unlike the rest, is in the Overview scope.

   **Fix:** a workbench renders ONE `PageHeader` whose context is the ACTIVE tab's `context`. The contract (§1, §12)
   changes from "one PageHeader per routed screen" to "one per workbench, context per tab".
4. **`raroccase` is a pre-deal calculator** (context `record`, no case needed). Inside a deal-stage workbench it
   would require a case. **Fix:** a *Quick price* tab in Pipeline & RM Book, with a link to it from Risk, Rating &
   Pricing.
5. **`icrcountry` is an FI / country limit review** (scope `Limits`), not RM pipeline work. **Fix:** put it in
   Counterparty & Group 360 next to *Limits Tree*; its scope group stays `Limits`, so RM roles still don't see it.
6. **`notings` is lifecycle-wide** (context `record`: submit / approve / CAD-authorise / reverse / withdraw).
   Putting it only in Decision & Committee hides it at release. **Fix:** make it case-wide, in the case-frame drawer
   next to Deal Overview and Workflow & SLA.
7. **`coi` as a modal only.** The server already gates the vote: `DecisionService` sets `requireCoiAttestation` from
   the DoA pack. A pre-vote modal is good UX, but it must stay a front for the server's refusal, never the gate
   itself. Keep a *Conflict of interest* tab (`appliesTo: "coi"`) so declarations stay visible after the vote.
8. **`workflowtracker` in a drawer.** It holds **Withdraw case**, which is owner-only (the RM of record, 2026-12-03).
   The drawer must render it as a `GateButton` with its reason shown before the click. RM / RM_HEAD must keep the
   access the role-scope fix gave them (`role-scope.ts`, needle `nav_redesign.json`).
9. **"82 % fewer screens" counts the top level only.** About 85 sub-tabs remain, one level deeper. The command
   palette and Quick access must index TABS (today they index `SCREENS`), or depth becomes the new sprawl.

## 4. Corrected mapping (only the rows that differ from the proposal's appendix)

| Key | Proposal | Corrected |
|---|---|---|
| `counterparties` | 3. Counterparty 360 only | 3. Counterparty 360 (home) **+ embedded as Borrower in 4. Request & Structuring** |
| `collateraljourney` | 3. Counterparty 360 only | 3. Counterparty 360 (home) **+ Borrower → Collateral in 4** |
| `limits` | 3. Counterparty 360 only | 3. Counterparty 360 (home) **+ embedded in 9. Docs, CAD & Release** |
| `customer360` | 3. Counterparty 360 only | 3. Counterparty 360 (home) **+ embedded in 10. Covenants & Monitoring** |
| `raroccase` | 6. Risk, Rating & Pricing | **2. Pipeline & RM Book → Quick price** (linked from 6) |
| `icrcountry` | 2. Pipeline & RM Book | **3. Counterparty 360 → Limits → Country FI review** |
| `notings` | 8. Decision & Committee | **Case-frame drawer (case-wide)** |
| `coi` | modal only | **pre-vote modal + a Conflict of interest tab** |

## 5. RBAC and routing

- **Per-tab scope.** Each tab keeps its screen's `scopeGroup`. A workbench is visible when ANY of its tabs is
  openable (`canOpen`), and a tab the reader cannot open is absent, never shown disabled. The `ROLE_WORKSPACE` seeds
  are keyed by the legacy titles, so they keep working unchanged.
- **Routes.** `#/<workbench>?tab=<legacyKey>`, with the legacy screen key kept as the tab key. Every old
  `#/<key>[?deal=…]` redirects with `replaceState` to its workbench and tab, keeping `deal` / `cp`. Tests and
  bookmarks therefore translate mechanically, and nothing 404s.
- **`openCase`** lands on the active stage's FIRST workbench (not a hub) and replaces the history entry, as today.
  `case-rules.ts` aims its next action at a tab.

## 6. What it touches

| Area | Change |
|---|---|
| `screens.ts` | Add a `WORKBENCHES` registry (key, label, tier, tabs → legacy keys); `SCREENS` stays the tab metadata |
| `case-stages.ts` | Each stage declares one or two workbenches and their tabs; hubs removed; JOURNEY places now name a workbench and tab |
| Lint `journey-place` | Rewritten: registry ↔ JOURNEY 1:1 at tab level; every workbench reachable |
| Case rules | Selftest counts ("84 screens + 5 hubs") rewritten; hub readiness moves to the strip |
| Shell | Sidebar, Quick access, command palette (index tabs), case-frame drawer (Deal Overview, Workflow & SLA, Notings), readiness strip |
| Contract | UI-CONTRACT §1 / §12 / §17: one PageHeader per workbench, context per tab, tab-level RBAC |
| Browser suites | `ui_contract_sweep` iterates tabs; `case_nav` oracle lands on workbenches; `browser_smoke`, `case_header`, `ui_chains` use `stage-*` routes today; `nomenclature_ui`, `ownership_ui` |
| Needles / labels | `e2e_frontend_labels`, `scripts/case_nav_needles/*`. For scale: `risklab` is named in 37 files and `workspace` in 49 |
| Docs and demo | `NAV-REDESIGN`, `CASE-NAV-PLAN`, `DEMO-USER-MANUAL`, `demo-click-through`, the offline HTML copy, `docs/demo-assets/` screenshots, the pitch deck |

## 7. Waves

Each wave is green on its own: `tsc`, strict lint, the selftests, the browser suites and the labels / needles
before the next one starts.

| Wave | Scope | Notes |
|---|---|---|
| W0 | **Code-split now.** `React.lazy` per screen, grouped into chunks by future workbench (`manualChunks`); measure the initial chunk | No IA change and no test change. The cheapest, safest win; a target under ~500 KB initial is plausible |
| W1 | **Workbench shell.** `WORKBENCHES` registry, `?tab=` routing, legacy redirects, per-tab context and RBAC, palette over tabs, lint rewrite. Every workbench first hosts the existing screens unchanged as its tabs | Makes the IA real with no page rewritten; mechanical test translation through the redirects |
| W2 | **Retire the hubs** (decided). Readiness strip in the case frame; `openCase` → workbench; the drawer gets Deal Overview, Workflow & SLA (with the owner-only Withdraw gate) and Notings | Rewrite `case_nav` oracle and the case-rules selftest |
| W3 | **Counterparty & Group 360** plus its stage embeds (Borrower, Limits Tree, Overview / 360) | Corrections 1, 2, 5 |
| W4 | **Split-pane workbenches:** Evidence & Financials (source left, spread / projections / assessment right) and CAM Authoring Studio (sections + commentary + annexures left, diff + citations right) | The only real layout work; keep each tab's provenance badges and GovFlow / GovSplit |
| W5 | Risk, Rating & Pricing; Decision & Committee (pre-vote COI modal + tab); Docs, CAD & Release; Covenants & Monitoring; Portfolio Analytics; Knowledge; the four Administration consoles | Mostly tab grouping |
| W6 | Docs, demo manual, offline copy, screenshots; full browser sweep and full regression | Close on a green report |

## 8. Decisions still open

1. Stage embeds of Counterparty 360's Borrower, Limits Tree and Overview / 360 tabs (corrections 1, 2). Recommended: yes.
2. The home of `raroccase`: Pipeline & RM Book → Quick price (correction 4). Recommended.
3. The home of `icrcountry`: Counterparty 360 → Limits (correction 5). Recommended.
4. Notings in the case-frame drawer (correction 6) rather than a Decision tab. Recommended.
5. Whether W0 (lazy loading) ships on its own ahead of the IA. Recommended: yes.
