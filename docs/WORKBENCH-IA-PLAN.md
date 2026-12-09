# Consolidated workbenches — review and implementation plan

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
