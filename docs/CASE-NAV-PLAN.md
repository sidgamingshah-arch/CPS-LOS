# Case-led navigation — implementation plan

> **Superseded in part by `docs/NAV-REDESIGN.md`** (the sidebar and flow redesign): the case-mode index is now **All screens** (collapsed unless the open screen lives there), the Case section with no case open lists recent cases and the way to one instead of five stage links, **+ New deal** and **Quick access** sit above it, opening a case lands on its active stage (`ctx.openCase`), and the groups / labels follow the credit lifecycle. Where this plan says *All modules* or names an older group or label, read the current one from `frontend/src/screens.ts` and UI-CONTRACT §12 / §12.1.

> **Superseded in part (2026-12-09) by the consolidated workbenches** (`docs/WORKBENCH-IA-PLAN.md`; UI-CONTRACT
> §12, §12.1, §17). The case frame, the stepper, the Next action, Case readiness, the case rules (§5, §7, §8), the
> framing rule (§2.3, less its hub clause) and My Workspace (§9) stand. What changed:
>
> - **The stage hub pages are retired** (§2.1, §2.4, §3, §6.3). No `stage-*` key is a registry key any more; there
>   are 84 screens. An old `#/stage-<x>[/<ref>]` redirects to that stage's landing tab. A hub's summary, tiles and
>   readiness are now the **stage summary strip** above the page title, on every framed screen of the stage
>   (`pages/hub-strip.tsx`, reusing the `pages/hub-<stage>.tsx` summaries).
> - **A stage is made of workbenches** (§3). Each stage lists the tabs of its Deal Stages workbenches, plus embeds
>   whose home is Counterparty & Group 360 (Borrower, Collateral, Source feeds, Limits tree, Customer-360). There is
>   no Overview tab, and each stage has a landing tab: Deal Structuring, Document Intelligence, Decision Cockpit, CAD
>   Checklist, Covenants. Company Rating joined Evidence & appraisal.
> - **Case-wide screens are links in the case band, not tabs** (§3, §6.1). The Deal file (Deal Workspace), Workflow
>   & SLA and Notings are links; **Full case file →** is gone. Notings is also a Decision & Committee tab.
> - **The module tree is not the display groups** (§2.1, §2.2). All screens lists sixteen workbenches by tier. In
>   module mode a workbench tab strip sits above the page. `ctx.openCase` and the deal chip open the active stage's
>   landing, or the tab the next action names there; the stepper and the Case section open each stage's landing. None
>   of them opens a hub (§2.6).
>
> The sections named above are kept as the plan that was built, each with a short dated note pointing here.


Built from the winning design (`design-reuse-first.md`). The judge's grafts from `design-prototype-faithful.md` are folded in, and every judge correction is applied. The planner re-read the backend and frontend at HEAD `374ef8e` and found a few more facts; they are applied in place and listed in §15. The contract every screen must meet stays `docs/UI-CONTRACT.md`, and the foundation extends it (§10). **§15 overrides the text above it wherever they conflict.**

The gateway was down while this plan was written, so every backend fact below was read from source and is cited as `File:line`.

Owner direction (decided, not re-opened here):
- Build case-led navigation. It becomes the **default for anyone working a deal**.
- Module navigation stays reachable under **All modules**. Admin, configuration and analytics live there too.
- **No screen becomes unreachable.**
- Governance chrome and the gate posture are **not** changed in this round.

---

## 0. Goals

1. A deal worker's day reads like the prototype:
   - one landing (**My Workspace**), with a queue that answers "What needs my attention?";
   - one **case context** per deal, as a case head on every case screen;
   - a **5-stage bar**: Request & structure · Evidence & appraisal · Review & sanction · Documentation & release · Monitoring;
   - a **Next action** on every case screen;
   - a **Case readiness** checklist with four rows: Request definition · Financial verification · Sanction · Facility release.
2. **One authoritative case context.** A framed screen never shows a second deal picker. The deal is never re-asked in CAD or in the limit build.
3. **Stage status, readiness and Next action come from ONE pure, tested module.** It reads only records that already exist. It never uses the workflow-engine stage (P0-1b), and never uses `application.status` alone (CR-01).
4. **Sanction ≠ documentation complete ≠ release recorded ≠ available to draw ≠ drawn.** These are five separate facts and are never merged (CR-01 / CR-05).
5. **Backward compatible.**
   - Every `#/<key>[/<ref>][?filter=&focus=&cp=]` keeps its meaning.
   - Module mode is today's shell, plus a mode toggle and nothing else.
   - The existing browser suites run unchanged.
6. **The decision surface comes before the memo.** The Review hub opens with a Decision brief (request, changes, risks, deviations, conditions, routing record). Monitoring obligations are listed from the approved terms of record.

## 1. Non-goals (out of scope this round — say so in every PR)

- **Governance chrome**: the topbar triad, GovernanceStrip, PageHeader lanes, GovSplit / GovFlow and the AI-lane wording. This is the audit CONFLICT "AI badges competing with the work", which is a separate owner decision. The only new mark is a neutral `RULE-DERIVED · NOT A RECORD` info badge on the Next-action card.
- **Gate defaults**: `release_required_for_utilisation`, the MOE perfection gate (`perfectionRequired`, off in every seeded pack, CadService.java:810-812), a KYC routing gate, and SoD rules (audit CR-01 / CR-05 / CR-07). The UI states each posture. It changes none of them.
- **The backend workflow engine (P0-1b).** Domain acts do not advance engine stages. Engine stage items are counted and folded away. They are never a status source.
- **No backend file changes at all.** `scripts/e2e_smoke.py` and the full regression must stay green untouched. Every gap is shown as **NOT STATED** and listed in §13.
- CRO / BOARD see-all scope (UX-02). A "Preview as role" overlay. Renaming My Workspace (owner question). A selected-facility context (UX-03 `facilityRef`). Changing `routeFor("Application")` to a case router (that is an extra async hop per link). In-body Deal fields on Annexures / BankingAsr / Notings / Srm / Exceptions / monitor-subject (a sweep WARN list). AI assistance embedded in tasks.

---

## 2. Shell and routing (backward compatible)

### 2.1 Navigation modes

*Since 2026-12-09: no hub routes, and the module index lists workbenches, not display groups (see the note at the top;
UI-CONTRACT §12, §12.1).*

| | `case` (default for deal workers, §4) | `modules` (today) |
|---|---|---|
| Sidebar | My Workspace · **Case** section (active deal, then 5 stage items with status dots) · **All modules ▸** (today's 11-group tree, collapsed) · mode toggle | today's `navGroups()` tree, unchanged · mode toggle |
| Stage-mapped screens (39) | rendered inside the case frame | bare (today) |
| Stage hubs `#/stage-*` (5 new) | framed | framed: a hub is always its frame, and its tab links open bare module screens |
| Off-journey screens (config / analytics / book / admin), My-work screens | bare | bare |
| Breadcrumb | `<Stage label> › <Screen>`; hubs read `Case › <Stage label>`; others as today | today |
| Topbar deal chip (only while no deal bar is mounted) | links to the case's active stage hub | links to Deal Workspace (today) |

**Mode resolution** (`role-scope.ts resolveNavMode`, pure):
1. The actor's explicit choice. This is per actor, from `localStorage["helix.nav.mode"]` = JSON `{[actor]: "case"|"modules"}`. The key is **not** in `SESSION_KEYS`, so a choice survives logout for that actor and never applies to another actor. Every read and write is wrapped in try/catch.
2. Otherwise, ROLE_WORKSPACE `navMode` for the first held role in `LANDING_PRIORITY`.
3. Otherwise, the default: `case` when `personasFor(actor, roles)` ∩ {RELATIONSHIP, CREDIT, RISK, CAD} ≠ ∅, **or** the roles include COLLECTIONS_OPS / COLLECTIONS_HEAD. Those roles work a deal's collections case even though their lane is PORTFOLIO. Otherwise `modules`.

**Boot override** `?nav=case|modules` in `location.search` (like the legacy `?token=`):
- It applies at once.
- It is saved as the signed-in actor's choice. When the login screen is showing, it is saved for the next actor who signs in.
- It is then stripped with `replaceState`. It exists for e2e and demos.

**Toggle.** At the sidebar foot, above the identity block, sits `<div className="nav-mode" role="group" aria-label="Navigation">`. It holds two `Button size="sm" kind="subtle"` with `aria-pressed`: **By case** and **By module**. While an explicit choice is stored, a subtle **Reset to my role's default** button also shows. The rail-collapsed glyphs are `C` / `M`.

### 2.2 Sidebar in case mode

*Since 2026-12-09 each stage item opens that stage's landing, else its first tab the viewer can open (`data-view`
names that screen, not `stage-*`). A stage with no screen in the viewer's scope is status-only. The index below the Case section lists
workbenches.*

```
● My Workspace                                   data-view="home"
CASE                                             .nav-case
  HLX-2026-3XMSBZ · Meridian Steel Pvt Ltd        .nav-case-head  ("No deal open" when ctx.ref is unset)
  1 Request & structure        ✓ DONE            a.nav-item.nav-stage[data-view=stage-request][data-stage-status=DONE]
  2 Evidence & appraisal       ✓ DONE
  3 Review & sanction          ✓ SANCTIONED
  4 Documentation & release    ● IN PROGRESS     aria-current="page" when the frame's stage is this one
  5 Monitoring                 ○ NOT STARTED
ALL MODULES ▸                                    button.nav-group-title.nav-all-modules[aria-expanded]
  (today's tree: same canOpen filter, same per-group collapse state, same NavLink hrefs)
[By case] [By module]   Reset to my role's default   .nav-mode
Signed in as …                                   .nav-identity (unchanged)
```

- **Stage items always render**, with or without a deal. With no deal they open the hub, which shows `RequireDeal`.
- **Dots** come from the shell's single `useCaseState`. A dot is `<span className="stage-dot" data-status>` with the status word in `title` and in `.sr-only` text, so it never relies on colour alone. While reading, the dot is neutral, titled "Reading the case". A failed read gives a neutral dot titled "Status not stated — <source> could not be read".
- **All modules** starts collapsed. It auto-expands with the current group when `journeyOf(view)` ∈ {`modules`, `mywork`}. Its disclosure state is stored under `helix.nav.allModules`. Group states keep using `NAV_COLLAPSE_KEY`.
- The drawer, the rail and focus trapping behave as today (App.tsx:657-666). Stage glyphs are `1`–`5`.

### 2.3 The framing rule — always-mounted wrapper

`App.renderView()` (App.tsx:716-738) **always** returns the same wrapper. The page element keeps one tree position, so switching between framed and unframed never remounts the page (judge correction):

```tsx
const page = /* today's body: workspace special case, notfound, portal, ROUTES[view]() */;
return (
  <CaseFrameContext.Provider value={framed ? frameValue : null}>
    <CaseFrame framed={framed} stage={stage} view={view} state={caseState}>{page}</CaseFrame>
  </CaseFrameContext.Provider>
);
// CaseFrame returns <>{framed ? <section className="case-frame">…</section> : null}{children}</> :
// slot 0 is null or the head, and slot 1 is always the page, so the page is never remounted.
// When not framed, the wrapper adds no DOM node, so module mode is byte-identical.
```

`framed` is computed as follows:

```
framed = !!ref && view ∉ {notfound, portal} && (
           isHubKey(view)
           || (navMode === "case" && isStageKey(journeyOf(view)) && cpMatches) )
cpMatches = screenMeta(view).context !== "counterparty"
           || !ctx.cp                                        // cp derived from the deal (setDeal clears cp, App.tsx:501)
           || ctx.cp === caseDeal?.counterpartyRef           // explicit cp equals this deal's counterparty
```

- **The counterparty rule (graft).** counterparties, sourcefeeds, collateraljourney and limits frame only when `ctx.cp` is unset or equals the deal's `counterpartyRef`. An explicit other counterparty renders the screen unframed, with today's picker and today's mismatch Notice (ui.tsx:3754-3759). While the deal row is still loading and `ctx.cp` is explicit, the head stays empty until the comparison can be made.
- **Stage of a framed screen**: `stageOf(view)`. The case-wide `workspace` uses `caseStageRef.current` instead (the last concrete stage framed, written in a `useEffect` on `[view]`, never during render), then `caseState.active`, then `request`.
- `ctx.view` stays the screen's own key. Each page's `PageHeader`, `useFocus`, `canOpen`, banner check and URL sync therefore behave exactly as today.

### 2.4 Routes and deep links

*Since 2026-12-09 `#/stage-<x>[/<ref>][?focus=row:…]` redirects (replaceState) to that stage's landing, keeping the
focus, which the stage summary strip reads. `#/wb-<key>` is a workbench alias resolved the same way (UI-CONTRACT
§2.7).*

| URL | Case mode | Module mode |
|---|---|---|
| `#/cad/HLX-…` (any stage-mapped key with a ref) | the page inside its stage frame, with its tab current | bare (today) |
| `#/cad` (no ref) | the ref from memory / localStorage gives a framed page; with none, the bare page and its own picker. Picking a deal frames it **without remounting** | today |
| `#/workspace/HLX-…` | framed under the last framed stage, then the active stage | today |
| `#/limits?cp=CP-X` (CP-X is not the deal's counterparty) | **unframed**: normal picker plus mismatch Notice | today |
| `#/stage-release/HLX-…[?focus=row:release]` | hub Overview, framed; `row:` expands and scrolls a readiness row | same |
| `#/dashboard`, `#/masters`, … | bare; All modules expanded on that group | today |
| `#/portal?token=…`, `#/nonsense` | external shell / NotFound, never framed | same |

- `buildHash` / `parseHash` / `writesDealToUrl` / `lastUrlView` / `hashSeq` are unchanged. The hub keys are `context:"deal"`.
- A tab or stage-bar click is `nav(key)` (push), so Back and Forward walk tabs and stages.
- `helix:navigate`, `SubjectLink` and `routeFor` are unchanged. A link into a stage-mapped screen lands framed in case mode, because framing is a function of (mode, view, ref, cp) and not of the link.

### 2.5 Landing per role

`onLogin` (App.tsx:583-597) keeps critic 2: a deep link opened before sign-in is honoured when it is in scope. Otherwise:
- **Case mode** lands on `resolveWorkspace(...).caseLanding`: ROLE_WORKSPACE `caseLanding` for the first held role, else `home`. This now applies to see-all identities as well. Today `if (ws.seeAll) return;` (App.tsx:592) leaves them on the boot default `dashboard`. In case mode they land on `home` when no hash route was opened. This affects demo.user and CRO (§14 Q4).
- **Module mode** lands on `workspace.landing`, as today.
- A reload never re-runs `onLogin`, so the hash or the stored `helix.view` wins, as today.

### 2.6 Topbar, breadcrumb, palette

*Since 2026-12-09 the deal chip opens the case where `ctx.openCase` would (the active stage's landing, or the next
action's tab), and the palette has no Case rows: it indexes workbenches and tabs (UI-CONTRACT §12.f).*

- `crumb-group` shows the stage label on a framed screen and `Case` on a hub. `crumb-screen` stays the registry label, so sweep F1 is unchanged.
- The deal chip is hidden while `CaseHead` is mounted (it calls `registerDealBar()`, F7). Elsewhere in case mode it targets `stageHubKey(state.active)`.
- `PALETTE_SCREENS` derives from `SCREENS.filter(nav)`. The hubs (group `"Case"`) appear as a **Case** section. Picking any screen calls `nav(key)`.

---

## 3. Final stage map — all 75 registry keys (+ 5 hubs)

*Superseded 2026-12-09: the stage map is now stages made of workbenches, with embeds, landings and case-wide links
(`frontend/src/case-stages.ts`; UI-CONTRACT §12.1). The table below is the map as first built.*

The map is declared once in the dependency-free `frontend/src/case-stages.ts` and re-exported by `screens.ts`:
- `JOURNEY[key]` ∈ `request | evidence | review | release | monitoring | mywork | modules | shell`.
- `STAGES[n].tabs` gives the tab order: **P** = an inline tab, **S** = a tab under "More (n)".
- Carry `deal` is `NavLink to=key` (ctx.ref). Carry `cp` is `dealModuleRoute(meta, deal)`, with `opts.cp = deal.counterpartyRef`.
- **Deal Workspace** is the last tab of every stage (case-wide).

| Stage (hub key · label) | Tabs in order (P/S · carry · condition) |
|---|---|
| **1 · `stage-request` · Request & structure** | Overview · `counterparties` P cp · `structuring` P · `collateraljourney` P cp · `syndication` S (when syndicated) · `syndicationim` S (when syndicated) · `workspace` (home stage; case-wide) |
| **2 · `stage-evidence` · Evidence & appraisal** | Overview · `spreading` P · `docintel` P · `risklab` P · `pricinglab` P · `ratingquestionnaire` S · `ratingmodifiers` S · `projections` S · `risknotes` S · `bankingasr` S · `sourcefeeds` S cp · workspace |
| **3 · `stage-review` · Review & sanction** | Overview · `cockpit` P (first: decision surface before memo) · `committee` P (shown unless `decision.committeeMode === false`) · `creditproposal` P · `commentary` P · `coi` S (shown unless the decision states both `requireCoiAttestation === false` and `committeeMode === false`) · `annexures` S · `doccompare` S · `notings` S (record picker pre-filtered, contract §2.4) · workspace |
| **4 · `stage-release` · Documentation & release** | Overview · `cad` P (first) · `docgen` P · `limits` P cp · `disbursement` P · `docversions` S · `execution` S · `perfection` S · `drawingpower` S · workspace |
| **5 · `stage-monitoring` · Monitoring** | Overview · `covenants` P (first) · `monitoring` P · `exceptions` P · `customer360` P · `srm` S (record) · `monitoringartifacts` S (record) · `escrow` S (record) · workspace |
| **mywork** (not framed) | `home` (the sidebar's first item) · `deals` (pipeline) · `casework` (the full inbox behind My Workspace) |
| **modules** (All modules only; not framed) | `dashboard` · `copilot` (the dock is unchanged) · `groups` · `cpt` · `ipnotes` · `scf` · `raroccase` · `icrcountry` · `exposures` · `globalcashflow` · `mis` · `reportbuilder` · `ratingtransitions` · `companyrating` (a printable report, linked from the Evidence hub) · `rarocrollup` · `exports` · `workflowtracker` (engine view, P0-1b) · `tatreports` · `rulepacks` · `calibrationpreview` · `masters` · `borrowerprofilepolicy` · `modelbuilder` · `formulabuilder` · `approvalrules` · `governance` · `llmconfig` · `llmusage` · `integrationhub` · `notifications` · `audit` |
| **shell** | `portal` (external shell) · `notfound` |

**Counts:** request 6 (with workspace) · evidence 10 · review 8 · release 8 · monitoring 7 · mywork 3 · modules 31 · shell 2 = **75**. The 39 stage-mapped keys plus 5 hubs are framed. Every nav key also stays in the All-modules tree, which *is* today's tree, so nothing becomes unreachable.

**Conditional tabs** follow one rule: a tab is hidden only on a **stated** flag, and an unknown flag shows the tab. "Unknown" covers no decision yet, a failed read, and a legacy row.
- Syndication tabs: `isSyndicatedDeal(structure)`.
- `committee`: hidden only when the decision states `committeeMode === false`.
- `coi`: hidden only when the decision states both `requireCoiAttestation === false` and `committeeMode === false` (CreditDecision.java:69,117).

**Registry additions** (`screens.ts`):
- Five `S("stage-request", "Request & structure", "Case", GROUP_OVERVIEW, "deal", purpose, info)` lines, and likewise for the other four. The group is the **string literal `"Case"`**, because the e2e_common.mjs:28 regex requires a literal in that position. `CASE_GROUP = "Case"` is asserted equal by the selftest.
- Hub purposes (≤ 140 chars):
  - request: "The deal's request: facilities, structure, collateral and counterparty, and what is still missing before appraisal."
  - evidence: "Documents, the spread of record, rating, capital and pricing: each step's status from the record, and the next act."
  - review: "What is being decided, by whom, and where the decision stands: the decision surface first, then the proposal."
  - release: "Sanction, documentation, limit release and first drawdown as separate facts, and who acts next."
  - monitoring: "Obligations from the sanction (covenants, MER items, reviews, collections) and anything that needs attention."
- `isDealModule(s)` gains `&& s.group !== "Case"`, so the "Modules for this deal" row never lists a hub.
- A dev self-check at module load `console.error`s any key missing from `JOURNEY`, or any tab whose `JOURNEY` disagrees with its stage. Lint `journey-place` enforces the same in CI.

`case-stages.ts` exports: `StageKey`, `JourneyPlace`, `StageTab {key, primary, appliesTo?: "syndicated"|"committee"|"coi"}`, `StageDef {key, n, label, hubKey, tabs}`, `STAGES`, `JOURNEY`, `CASE_GROUP`, `CASE_WIDE = {"workspace"}`, `journeyOf`, `stageOf`, `isHubKey`, `isStageKey`, `stageDef`, `stageHubKey`, and `stageTabs(stage, flags: {syndicated, committeeMode, coiRequired}: boolean|null)`. **It has no import statement at all.**

---

## 4. Role scoping

`RoleScope` / `Workspace` gain `navMode?` and `caseLanding?`. `parseRoleWorkspaceMaster` accepts them only when valid and skips a bad value without throwing (role-scope.ts:128-143). ROLE_WORKSPACE is unseeded free JSON, so no backend change is needed.

**Unchanged:** `seesAll`, `isNavItemInScope`, the legacy scope groups, `FALLBACK`, the bounce guard (App.tsx:687-698) and `canOpen`. Hubs use scopeGroup Overview, so they are always openable, like workspace and commentary (contract §12 critic 34). Stage tabs are filtered by `canOpen`. **No role gains a screen it could not open yesterday.**

Tab counts below are tabs visible / tabs in the stage, with Deal Workspace not counted. All-modules counts equal today's live sidebar.

| Identity (roles) | Default | Request | Evidence | Review | Release | Monitoring | All modules | Case landing |
|---|---|---|---|---|---|---|---|---|
| rm.user (RM) | case | 5/5 | 4/10 | 1/8 (Commentary) | 0/8 | 0/7 | 19 | home |
| analyst.user (ANALYST) | case | 5/5 | 10/10 | 8/8 | 5/8 | 1/7 | 39 | home |
| credit.officer | case | 0/5 | 7/10 | 8/8 | 5/8 | 1/7 | 26 | home |
| credit.committee | case | 0/5 | 6/10 | 8/8 | 5/8 | 1/7 | 25 | home |
| credit.ops (CREDIT_OPS) | case | 5/5 | 10/10 | 8/8 | 5/8 | 1/7 | 39 | home |
| cad.maker (CAD_OPS) | case | 0/5 | 6/10 | 8/8 | 8/8 | 7/7 | 46 | home |
| loan.ops / treasury.ops / lie (CAD lane) | case | 0/5 | 0/10 | 1/8 | 3/8 (LIE 0/8) | 6/7 | 26 (LIE 22) | home |
| COLLECTIONS_OPS / COLLECTIONS_HEAD | **case** (correction) | derived by `canOpen`; asserted by case_nav | | | | | as today | home |
| portfolio.manager (PORTFOLIO) | modules | — | | | | | 26 | dashboard |
| compliance.officer (COMPLIANCE) | modules | — | | | | | 25 | home |
| cro (CRO, see-all) / demo.user | case | all | all | all | all | all | 73 | home (was dashboard) |
| policy / model-risk officer, ADMIN, no roles | modules | — | | | | | as today | as today |

**Out-of-scope stages are status-only (judge correction: information widening).** A stage is *in scope* for the viewer when at least one of its tabs (not counting Deal Workspace) passes `canOpen`. For a stage that is out of scope:
- the sidebar dot, the stage-bar segment and the readiness row show the **status word only** (DONE / IN PROGRESS / BLOCKED / NOT STARTED / NOT STATED) and "Waiting on <role>";
- counts, amounts, item names and record ids are left out, with the line "Details are on <screens>, outside your workspace scope" (`data-withheld="true"`);
- the hub's stage summary is not rendered.

GETs are not a server boundary. This default keeps today's information scope until the owner widens it (§14 Q1).

---

## 5. The derived case state — one pure module, tested

### 5.1 Modules

| File | Kind | Role |
|---|---|---|
| `case-stages.ts` | pure, **no imports** | the registry map (§3) |
| `case-rules.ts` | pure, **`import type` only** | `deriveCase(facts)`, `nextSteps(facts, cs)`, `viewerStance(step, viewer)`, `stageInScope`. Also `isRouted` / `isSanctioned`, moved here from case-header.ts:45-48, which re-exports them so no import site changes. |
| `case-state.ts` | React hook | `useCaseState(ref, {active})`. Does the reads, narrows the `any` rows to typed `CaseFacts`, calls the rules. |
| `case-next-action.tsx` | React | step → headline / owner label / consequence / link. Uses `pages/gate-consequence.tsx`, imported and **not edited**. Builds the `Viewer` from authz.ts / role-scope.ts. |

**Dependency-free by construction (judge correction).** Node 22.23 strips types, but an extensionless runtime import (`./authz`) fails with `ERR_MODULE_NOT_FOUND`. Type-only imports are erased, which the planner checked under node 22.23.4.

Helpers that live in React modules are therefore turned into plain facts by `case-state.ts` *before* the rules see them:
- `releasePosture` (LimitReleaseStatus.tsx:29)
- `addedAfterSanction` / `changedAfterSanction` (covenant-sanction.tsx)
- `SIMULATED_SOURCE` (spread-confirm.ts:35)
- `sanctionOf` (rating-grades.tsx:35)

Authz helpers are **injected** through `Viewer`. `case-rules-selftest.mjs` fails if `case-rules.ts` or `case-stages.ts` contains `^import (?!type )`.

```ts
export type Fact<T> = { s: "ok"; v: T } | { s: "none" } /* 404 = none yet */ | { s: "failed"; error: string }
                    | { s: "loading" } | { s: "skipped"; why: "PRE_SANCTION" | "NOT_COMMITTEE" | "NOT_PENDING" };
export type Viewer = { actor: string; roles: string[]; lanes: string[]; canOpen(key: string): boolean;
  holdsAny(roles: readonly string[]): boolean; meets(authority?: string | null): boolean;   // meetsAuthority
  atLeast(minRole: string): boolean /* canRole */; same(a?: string | null, b?: string | null): boolean /* sameActor */ };
export function deriveCase(f: CaseFacts): CaseState;      // {stages[5], active, pill, readiness[4], derivedFrom[], failed[]}
export function nextSteps(f: CaseFacts, cs: CaseState): NbaStep[];   // [primary, ...also ≤ 3]
export function viewerStance(step: NbaStep, v: Viewer): Stance;
export function useCaseState(ref: string | undefined, o: { active: boolean }): CaseStateResult | null;
// CaseStateResult = { ref, facts, state, steps, loading, failed: CaseSource[], reload() }
```

**One instance lives in App**, active only when `ref && (navMode === "case" || isHubKey(view))`. In module mode on a non-hub route it reads nothing, so module-mode network traffic is unchanged. The sidebar, frame and hub read the instance through context.

**Re-reads:**
- `invalidateCaseHeader(ref)` (after any `useAction` write) re-reads everything.
- On window focus, the shell calls `invalidateCaseHeader(ref)` when the last read is ≥ 15 s old (graft). The header and the case state then re-read together through shared keys, which narrows the staleness window of "You · Record the decision".

### 5.2 Reads — exact, gated, shared

All reads go through case-header.ts `shared()` (a 5 s de-dup, now exported along with `maybe`, `useRead`, `useBump` and a `caseKey(kind, ref, version, bump)` builder). `version = deal.status` is the same value DealContextBar passes (ui.tsx:3651), so the frame cards and the case state share one read.

A 404 means "none yet". Any other failure lands in `failed[]`, and every rule that needs that fact yields NOT_STATED, naming the source. **No `api.ts` change: every read below already exists.**

| # | Fact | Read (api.ts) | When | Cache key / sharing |
|---|---|---|---|---|
| 1 | deal | `useDeal()` (deals cache / `origination.get`) | always | the deal cache |
| 2 | decision | `decision.latest(ref)` :809 | always | `dec\|…` — shared with the header |
| 3 | summary | `risk.summary(ref)` :605 | always | `sum\|…` — shared |
| 4 | validity | `ratingReview.validity({reference})` :3610 | always | `val\|…` — shared |
| 5 | tasks | `tasks.subject(ref)` :2144 | always | `tasks\|…` — shared with `useCaseTasks` |
| 6 | envelope | `origination.envelope(ref)` :523 | unrouted or legacy (shared with the header's `needEnv`, case-header.ts:319) **and** post-sanction (CP-gate facility refs: one extra read, stated) | `env\|…` |
| 7 | structure | `structure.get(ref)` :693 (404 = standard) | always | `struct\|…` |
| 8 | counterparty | `useCounterparties()` cache: `kycStatus`, `groupId`, `verifiedAt` (Counterparty.java:88,109,124) | always | no extra read |
| 9 | documents | `origination.docs(ref)` :511 | always | `docs\|…` |
| 10 | analysis | `origination.analysis(ref)` :522 → `periods.length`, SIMULATED cell count | always | `ana\|…` |
| 11 | proposals | `decision.proposalVersions(ref)` :840 → max `version`, count | always | `prop\|…` |
| 12 | commentary | `commentary.list(ref)` :747 → counts by status | always | `comm\|…` |
| 13 | pricingExceptions | **`optimiser.listExceptions(ref)`** :761 (per deal; judge correction) | always | `pex\|…` |
| 14 | round | `workflow.gate(ref, approvalGateStageKey ?? "APPROVAL")` :1764 | only when committee and PENDING_APPROVAL | `gate\|…` |
| 15 | scoringApproval | `risk.scoringApproval(ref)` :621 | only when `rating.approvalStatus === "PENDING_APPROVAL"` and no open RATING_APPROVAL item states `payload.requiredAuthority` | `sap\|…` |
| 16 | cadInbox | `cad.inbox()` :1242 → the latest case with `applicationRef === ref` | post-sanction | **one book-wide key `cad-inbox`** for every case; `invalidateCaseHeader` evicts it |
| 17 | cadView | `cad.view(id)` :1243 → `cadCase.status`, `createdBy`, `items[]{mandatory,status}`, `deviations[]{id,status}` | post, when a case exists | `cadv\|id\|…` |
| 18 | release | `limits.releaseStatus(ref)` :1355 → `releasePosture()`, `totalNodes`, `byStatus.ACTIVE`, `awaitingRelease`, `releasedBy` | post | `rel\|…` |
| 19 | drawdowns | `disbursement.history(ref)` :1534 | post | `dd\|…` |
| 20 | perfection | `perfection.list(ref)` :1268 → cases by status (graft) | post | `perf\|…` |
| 21 | cpGates | `cps.gate(ref, facilityRef)` :1451 per main-line facility, capped at 6 ("n more not read") → `CpGateResult{facilityRef, canDrawdown, mandatoryOpen, mandatoryTotal, blockers}` (CpDtos.java:38) (graft) | post | `cpg\|ref\|fac\|…` |
| 22 | covenants | `decision.covenants(ref)` :811 → count, added / changed after sanction | post | `cov\|…` |
| 23 | schedules | `tracking.list(ref)` :1384 | post | `sched\|…` |
| 24 | mer | `mer.forApp(ref)` :1306 | post | `mer\|…` |
| 25 | collections | `collections.list(ref)` :3569 | post | `coll\|…` |
| 26 | ratingReviews | `ratingReview.list({reference})` :3601 | post | `rrev\|…` |

- **"Post"** means the decision is DECIDED with APPROVE / CONDITIONAL_APPROVE, **or** the stored deal status is in `SANCTIONED_STATUSES`. Under the CR-01 contradiction the facts are still read and shown. Gating is on **sanction**, never on release, so covenant breaches and MER items on a sanctioned but unreleased deal are never hidden (judge correction).
- **Fan-out.** A pre-sanction case issues 12 reads plus up to 2 conditional ones (the round and scoring approval), of which 4 (decision, summary, validity, tasks) are shared with the case header; an unrouted or legacy case also shares the envelope read with it. A post-sanction case adds up to 11 reads plus one per main-line facility. The server **CaseView** (§13) replaces all of this 1:1. The `CaseFacts` type is shaped so that endpoint can fill it.
- **Field rule.** A field the controller does not return is never inferred. It reads NOT STATED, and a backend follow-up is recorded.

### 5.3 Server vocabularies the rules use (verified)

| Record | Statuses (source) | Rule use |
|---|---|---|
| Application | DRAFT … PRICING, PENDING_APPROVAL, APPROVED, CONDITIONALLY_APPROVED, DECLINED, DISBURSED, WITHDRAWN (Enums.java:51-64; **no CANCELLED**) | WITHDRAWN is terminal; the stored status is a fact, never the pill |
| CreditDecision | PENDING_APPROVAL · DECIDED; outcome APPROVE · CONDITIONAL_APPROVE · DECLINE · REFER; `routedBy`, `committeeMode`, `quorumRequired`, `requireCoiAttestation`, `deviations[]`, `conditions[]`, `doaPackCode` / `doaPackVersion`, `ruleApplied`, `decisionMode`, `committeeLabel` (CreditDecision.java) | stage 3; the router ≠ voter pre-check is **unconditional** (`routedBy` :74 is returned) |
| CadCase | CHECKLIST · **IN_PROGRESS** · DEVIATION · COMPLETED · LIMIT_RELEASED (CadCase.java:44); maker = `createdBy` | stage 4 |
| ChecklistItem | PENDING · SUBMITTED · COMPLIED · NON_COMPLIED · WAIVED · DEVIATION; `mandatory` (ChecklistItem.java:39-42) | resolved = COMPLIED \| WAIVED |
| Deviation | PENDING_L1 · PENDING_L2 · APPROVED · REJECTED (Deviation.java:46) | pending = L1 / L2 |
| Release posture | UNKNOWN · NO_TREE · REQUIRED_AWAITING · REQUIRED_RELEASED · NOT_REQUIRED (LimitReleaseStatus.tsx:20-35) | stage 4 |
| Disbursement | DRAFT · AUTHORIZED · RELEASED · REJECTED · CANCELLED · REVERSED; `requestedBy`, `authorizedBy`, `milestoneSequence` (Disbursement.java:59-103) | NBA 24-26 |
| CovenantSchedule | SCHEDULED · COMPLIANT · BREACHED · OVERDUE · WAIVED · EXTENDED (CovenantSchedule.java:61) | stage 5 |
| MerItem | OPEN · SUBMITTED · **CLEARED** · OVERDUE · ESCALATED · WAIVED; `owner`, `itemType`, `dueDate` (MerItem.java:56-89) | stage 5 |
| CollectionsCase | OPEN · RESTRUCTURED · WRITTEN_OFF · LEGAL · CURED · CLOSED; `assignedTo` | open = OPEN \| RESTRUCTURED \| LEGAL |
| RatingReview | DUE · OVERDUE · ESCALATED · COMPLETED · EXCEPTION_GRANTED | stage 5 / NBA 30 |
| PricingException | PENDING_L1 · PENDING_L2 · APPROVED · REJECTED; `requiredAuthority`, `proposedBy`, `approverL1` (PricingException.java:62-73) | NBA 12 |
| WorkItem | OPEN · ASSIGNED · COMPLETED · SENT_BACK · WITHDRAWN · CANCELLED · LAPSED; the inbox is OPEN / ASSIGNED; `payload`, `createdBy`, `reworkCycle`, `dueAt`, `slaBreached` (WorkItem.java:66-111; WorkItemService.java:57-60) | owner card, My Workspace |

### 5.4 Stage rules (`deriveCase`)

- `routed` = a decision exists.
- `sanctioned` = `isSanctioned(decision)`.
- Status derives **from the decision, never from `deal.status`**.

| `StageStatus` | Tone | Meaning |
|---|---|---|
| `DONE` | ok | the stage's records are complete. Labels: `DONE` / `DONE · LOCKED` / `SANCTIONED` (`SANCTIONED` is added to statusTone ok) |
| `IN_PROGRESS` | info | work recorded, not complete; may be annotated `· WAITING ON <ROLE>` |
| `BLOCKED` | bad | the next act **is refused** until something else changes; the server's refusal code is quoted. Monitoring uses the label `ATTENTION · n <WHAT>` |
| `NOT_STARTED` | neutral (add) | nothing recorded; `OPENS AFTER SANCTION` |
| `CLOSED` | neutral | `DECLINED` / `WITHDRAWN` |
| `NOT_APPLICABLE` | neutral | the case cannot reach this stage |
| `NOT_STATED` | neutral (add) | a read failed or the records contradict each other; `detail` names which |

**Pre-checks for every stage.**
- When `deal.status === WITHDRAWN`, every stage not yet DONE is `CLOSED · WITHDRAWN`.
- When `deal.status` ∈ SANCTIONED_STATUSES but no approving DECIDED decision exists, stages 3–5 are NOT_STATED with the detail "The deal's recorded status reads <STATUS> but no approving credit decision of record exists", and the pill reads NOT_STATED (CR-01).

| Stage | NOT_STARTED | IN_PROGRESS | BLOCKED | DONE | Other |
|---|---|---|---|---|---|
| 1 Request & structure | never | not routed and no main-line facility ("routing would count the requested amount") | `totalProposedBasis === "FX_UNAVAILABLE"` → "a conversion rate is unknown: routing refuses it (409)" + `totalProposedReason` | ≥ 1 main-line facility and PROPOSED stated; once routed `DONE · LOCKED` ("STRUCTURE_LOCKED after routing"; the facility count comes from `routingBasis.facilityCount`) | NOT_STATED: envelope failed (unrouted) |
| 2 Evidence & appraisal | no document, no spread period, no rating | anything short of DONE; the detail names the first missing item: documents → spread → confirmed → rated → confirmed → capital → priced | SIMULATED cells and `!spreadConfirmed` → "SIMULATED_SPREAD: a spread holding a SIMULATED cell can never be confirmed" | `spreadConfirmed && rating.confirmed && pricing`; or routed → `DONE · LOCKED` ("FINANCIALS_LOCKED once past PRICING or routed"); routed without a price → detail "pricing is not a routing precondition" | NOT_STATED: analysis or summary failed. RATING_STALE is **not computed** (DecisionService checks it at routing) |
| 3 Review & sanction | no decision, no proposal, no commentary | proposal or commentary, not routed; PENDING_APPROVAL → `IN PROGRESS · WAITING ON <authorityLabel>` ("n of q approving" when `round` was read); a re-route over a prior sanction adds "Decision #n (Approve) stays on record" | DECIDED REFER → "Referred back on <date> — rework, then re-route (a new credit decision)" | `sanctioned` → `SANCTIONED`, detail "<authority> · <mode> · <date> · grade <finalGrade>" | CLOSED: DECLINE. NOT_STATED: decision failed, or CR-01 |
| 4 Documentation & release | not sanctioned → `OPENS AFTER SANCTION`; sanctioned with no CAD case | CAD CHECKLIST / IN_PROGRESS / DEVIATION ("n of m mandatory resolved"; "waiver #id awaiting level 1/2"); COMPLETED, not released; LIMIT_RELEASED with NO_TREE ("no limit tree: build it before a drawdown") | LIMIT_RELEASED with REQUIRED_AWAITING → "release recorded, yet n of m nodes are still SANCTIONED: utilisation is refused" | LIMIT_RELEASED and posture ∈ {REQUIRED_RELEASED, NOT_REQUIRED}; NOT_REQUIRED detail "release recorded for the audit trail; utilisation was not gated (nodes built ACTIVE)" | NOT_APPLICABLE: declined. NOT_STATED: CAD / release read failed or posture UNKNOWN (quoting `releaseMeaning()`). Drawdowns, perfection and the CP gate are **facts, not DONE conditions** |
| 5 Monitoring | not released and no schedule / MER item / collections case | released, or any obligation exists, with nothing overdue | any schedule BREACHED / OVERDUE, MER OVERDUE / ESCALATED, open collections case, rating review OVERDUE / ESCALATED → `ATTENTION · <n> <WHAT>` | **never** while exposure is live ("Monitoring continues while the facility is live") | NOT_APPLICABLE: declined. NOT_STATED: schedules / MER / collections failed |

**Active stage**: the first stage not in {DONE, CLOSED, NOT_APPLICABLE}; else `monitoring`; on a declined case, `review`.

### 5.5 Case status pill (header)

`StatusChip` with a commented tone override. Labels follow the prototype's examples where they are truthful. **First match wins:**

| state | label | when |
|---|---|---|
| NOT_STATED | Case status not stated (title: failed sources) | a needed read failed, or CR-01 |
| WITHDRAWN / DECLINED | Withdrawn / Declined | |
| REFERRED_BACK | Referred back · rework | REFER |
| DRAWN | Drawn · monitoring | ≥ 1 RELEASED drawdown |
| RELEASED_NOT_DRAWN | Facility released · not drawn | stage 4 DONE |
| RELEASE_AWAITING | Release recorded · nodes awaiting release | REQUIRED_AWAITING |
| DOCS_COMPLETE | Sanctioned · release pending | CAD COMPLETED |
| SANCTIONED_DOCS_PENDING | Sanctioned · documentation pending | sanctioned; CAD absent / CHECKLIST / IN_PROGRESS / DEVIATION |
| AWAITING_DECISION | Awaiting decision · <authority> | PENDING_APPROVAL |
| REVIEW | Credit review in progress | stage 3 IN_PROGRESS, not routed |
| APPRAISAL | Financial review in progress | stage 2 not DONE |
| PREPARATION | Request in preparation | stage 1 not DONE |

The stored `deal.status` sits on line 2 as "Deal status (origination) <STATUS>". It is a fact, never the pill.

### 5.6 Honest states

- A read failure is named per source in the frame's `DegradedNotice` and in the stage `detail`. A failed decision read never reads as "not routed".
- A 404 means none yet. A legacy decision with no `routingBasis` reads LEGACY.
- Business-day SLA and the escalation owner have no server field, so both read **NOT STATED**.
- "Grade of record" is shown only when confirmed; otherwise "Proposed (pending approval)". The grade at sanction is `decision.finalGrade`.
- The workflow-engine stage is never used. Engine items are only counted (case-header.ts:228-241).

---

## 6. Frame and stage hub anatomy

### 6.1 The frame (`case-frame.tsx`; inside `.content`, above the routed page)

*Since 2026-12-09 the title row carries Customer-360 and the case-wide links (Deal file · Workflow & SLA · Notings)
in place of Full case file →. The stage tabs sit on the page header's title row, grouped by workbench, with no Overview
or Deal Workspace tab. The stage summary strip sits between the Next action and the page.*

```
section.case-frame[data-stage=release][data-ref=HLX-…] aria-label="Case HLX-… · Meridian Steel Pvt Ltd"
 .deal-bar.case-head[data-deal][data-locked=true]                    (registers as the deal bar → F7, P5 hold)
  Meridian Steel Pvt Ltd  HLX-2026-3XMSBZ  [Sanctioned · documentation pending]  Full case file →  Customer-360  [Switch deal]
  Deal status (origination) APPROVED · Proposal v3 (latest; the decision records no version) · Group: tagged #14 · Structure STANDARD · KYC VERIFIED
  details.case-cards[open]  >  div.case-facts[data-case-facts]       (ONE wrapper: case_header.mjs queries .case-facts → [data-fact])
   ┌ EXISTING → PROPOSED ─────┐ ┌ CURRENT OWNER · TASK ───────────┐ ┌ RATING · VALIDITY ──────────────┐
   │ Not stated → ₹95.00 Cr ⓘ │ │ cad.maker · CAD documentation ⓘ │ │ A (confirmed) · AA at sanction ⓘ │
 ol.stage-bar  ①✓ ─ ②✓ ─ ③ SANCTIONED ─ [④ IN PROGRESS] ─ ⑤ ○      (li > NavLink.stage-seg[data-stage][data-status], aria-current="step")
 .nba-strip[data-nba-step][data-nba-stance][data-nba-owner]
  NEXT ACTION  Complete the checklist · CAD checker, not a maker of the case · This records…   [Open CAD · Documentation →]
 nav.stage-tabs[data-case-nav] aria-label="Documentation & release screens"
  Overview | CAD · Documentation | Doc Generation | Limits | Disbursement · CPs | More (4) ▾ | Deal Workspace
<div class="grid">   ← the routed page, unchanged; its own single PageHeader and h1
```

**Title row**
- Counterparty name (`<p className="case-head-title">`, never an `h1`), the ref, and the pill.
- **Full case file →** (`workspace`, hidden on workspace) and **Customer-360** (hidden on customer360). Both are kept, per contract §2.2 (graft).
- **Switch deal** toggles an inline `EntityPicker label="Deal"` built with `dealPickerItems(deals, deal)`, newly exported from ui.tsx (the builder at :3574-3578). It is the only deal picker in a framed view.
- A 404 head reads "Deal <ref> not found" with Switch deal open.
- When `ctx.ref` changes and Switch deal was not the cause (an "All open" row), one polite `role="status"` line reads "Switched to <ref> (was <prev>)".

**Line 2**: deal status · proposal version · **Group: tagged #id | not tagged | NOT STATED** (`Counterparty.groupId`, graft) · structure · KYC. Contract §11 holds: no "Application", no "Borrower".

**Cards** reuse case-header.ts: `proposedExposure` / `existingExposure` / `caseRating` / `validityText` / `caseTasks`, `INCREMENTAL_NOT_STATED`, `OWNER_NOT_TRACKED`.
- Each card renders `.case-fact[data-fact=proposed|existing|owner|grade|sanction-grade|validity]` with exactly the `data-state` / `data-source` / `data-amount` / `data-currency` / `data-value` attributes of `DealCaseFacts` (ui.tsx:3610-3629).
- Each basis sits behind one InfoDot per card.
- **Owner precedence**:
  1. an open, non-stale WorkItem on the deal (`caseTasks().owners[0]`);
  2. else the Next-action owner role, labelled "role, from <source>: no queue item names a person";
  3. else **Owner not tracked yet**.
- **At ≤ 640 px** the cards block (a `<details>`) starts closed. Its state is remembered under `helix.case.cards`. The strip is one line, and the bar and tabs are scroll containers with an edge cue. At 1460 with the cards closed, the page `h1` top must be ≤ 380 px (reported, not failed, with them open).

**Frame-aware ui.tsx primitives** (they read `useCaseFrame()` from `case-frame-context.ts`, a no-JSX module, so there is no import cycle):
- `DealContextBar` (ui.tsx:3565) renders **nothing** inside a frame. The one exception: a page that passes `dealFilter` with an ineligible active deal renders only the extracted `DealEligibilityNotice` (graft; all 5 dealFilter pages also filter in `RequireDeal`, so this is hardening).
- `CounterpartyContextBar` (ui.tsx:3717): a frame only exists when the cp matches the deal (§2.3). Inside it, the bar shows the counterparty read-only (name · CIF · "from deal <ref>") and an **Another counterparty…** button that reveals today's picker. Picking one sets `ctx.cp`, the frame condition fails, the head disappears, and the page is **not remounted** (§2.3).
- `RequireDeal` framed copy: "<ref> reads <STATUS> — this screen works on approved deals; see Review & sanction for where the decision stands" (with a NavLink to `stage-review`). It never says "pick one in the Deal picker above".
- `NavLink` gains `kind="action"`, which renders `btn sm navlink-btn navlink-action`: the primary-looking link (judge correction: today `kind="button"` is ghost, ui.tsx:2462). Lint `button-kinds` checks only Button / GateButton (ui-contract-lint.mjs:455), so `action` is allowed on NavLink alone.
- `statusTone` adds NOT_STARTED, NOT_STATED, NOT_REQUIRED (neutral) and SANCTIONED (ok).

### 6.2 Concerns checked against today's code

| Concern | Inside a frame | Change |
|---|---|---|
| PageHeader title / purpose / lanes / banner check (ui.tsx:3888-3934) | unchanged (reads `ctx.view`) | none |
| One `.page-header` per route (lint, sweep P1) | the frame uses `.case-frame` / `.case-head` and has no `h1` | none |
| `useFocus` / `focusSeq` | unchanged; the frame consumes only `row:` on hubs | none |
| Banner pages (risklab, pricinglab, cockpit) | the banner renders below the frame | none |
| Record-deal "This deal \| All open" | kept; an All-open row switches the case and the frame follows, with a status line | none |
| `useAction` → `invalidateCaseHeader` (d0e9584) | case state re-reads after any write | case-header.ts exports |
| Topbar deal chip | hidden (CaseHead registers) | case-frame.tsx |

### 6.3 Stage hub (`pages/StageHub.tsx`, routed as `stage-*`)

*Retired 2026-12-09: `pages/StageHub.tsx` is removed. The summaries below render in the case frame's stage summary
strip (`pages/hub-strip.tsx`, through the strip variant of `pages/hub-layout.tsx`).*

```tsx
export default function StageHub({ stage }: { stage: StageKey }) {
  return (
    <div className="grid">
      <PageHeader lanes={["human", "det"]} context="deal" status={<StageStatusChip stage={stage} />} />
      <RequireDeal sub="Pick a deal to see where its case stands.">{(ref, deal) => <HubBody stage={stage} reference={ref} deal={deal} />}</RequireDeal>
    </div>
  );
}
```

`StageHub.tsx` is imported in App.tsx as `import StageHub from "./pages/StageHub"`, so lint `routedFiles()` (ui-contract-lint.mjs:260-272) picks it up for `one-page-header`.

**HubBody layout**: two columns at ≥ 1280 px. Narrower, one column with the side column first.
- **Main column, decision content first:**
  1. `<StageSummary/>` from `pages/hub-<stage>.tsx`. Each file exports one component with the props `{ reference, deal, cs: CaseStateResult, viewer: Viewer, inScope: boolean }`. When `inScope` is false, it renders one Notice and nothing else (§4).
  2. `StageScreensCard` ("In this stage"): one Panel per tab with its label, registry purpose, a one-line status from the facts, and "Open →". A tab the viewer cannot open shows `NavLink showDisabled` with `cannotOpenReason` and the role that works it.
- **Side column:** `NextActionCard` (§7), then `ReadinessCard` (§8; this stage's row expanded; `useFocus("row")`).

**Summaries** (filled by the parallel units; the foundation lands stubs with these exact signatures):

| File | Content (all quoted from records; nothing computed or summed across currencies) |
|---|---|
| `hub-request.tsx` (hubs-pre) | **Request definition**: facilities DataTable minimal (envelope: product, amount + currency, tenor, sublimit / parent, interchangeable group); the proposed total with its basis (`proposedExposure`); structure type; security offered (hub-only read `origination.collaterals(ref)`: count and types. Offered vs assessed vs perfected cover is *not* computed, CR-08). **Counterparty**: KYC status, `verifiedAt` or NOT STATED, group tag, the line "KYC is not a routing precondition in this deployment (audit CR-07)" |
| `hub-evidence.tsx` (hubs-pre) | **Financial verification**: spread periods, confirmed / draft, SIMULATED cells; the grade of record vs the model grade vs the grade at sanction, approval status, calibration pins, validity; capital present (RWA, capital charge); pricing of record `raroc` vs `hurdleRaroc` with a MEETS_HURDLE / BELOW_HURDLE chip; pending concessions n; the routing preconditions as the server states them. A link to Company Rating (All modules) |
| `hub-review.tsx` + **`DecisionBrief.tsx`** (hubs-pre; exported so the Cockpit can host it later) | (1) **Request** as routed (`routingBasis.facilityCount`, `dealExposure`, basis), else the envelope main line, existing → proposed. (2) **What changed**: proposal versions; covenants added / changed after sanction (chips); "The decision pins no proposal version (CR-04); figures are read live." (3) **Key risks**: grade of record vs at sanction, below hurdle, a pending rating override, pending concessions. (4) **Deviations**: `decision.deviations[]` as routed, else "computed at routing — not routed yet". (5) **Conditions**: `decision.conditions[]` verbatim, plus "free-text conditions do not create CP register items". (6) **Routing record**: authority, `decisionMode` (LEGACY · SINGLE SIGNATORY when null), quorum, `committeeLabel`, `ruleApplied`, `doaPackCode` v`doaPackVersion`, `routedBy`, routed exposure, votes (`decision.votes(ref)`, committee only), decided by / at / `deciderRole`. (7) **Memo** links: Credit Proposal latest vN · commentary counts by status. Hub-only reads: votes, `decision.history` (`sanctionOf`), pre-sanction `decision.covenants` |
| `hub-release.tsx` (hubs-post) | **SanctionToDrawCard**, with the facts on separate lines that are never merged: **Sanctioned** (decision # · outcome · date · authority) · **Documentation complete** (CAD #id status; n of m mandatory resolved; deviations L1 / L2) · **Security perfection** (cases by status; "the perfection gate is off unless the DOA_MATRIX pack sets perfectionRequired — no seeded pack does") · **Release recorded** (`ReleasePostureChip`, `releasedBy`; the read carries no release time) · **Available to draw** (**ACTIVE n of m nodes**; NOT_REQUIRED "built ACTIVE — drawable before release"; REQUIRED_AWAITING "n nodes still SANCTIONED: utilisation refused") · **CP gate per facility** (`mandatoryOpen` of `mandatoryTotal`, `canDrawdown` chip, the top 3 blockers) · **First drawdown** (the latest drawdown's # · status; amounts per currency) |
| `hub-monitoring.tsx` (hubs-post) | **ObligationsCard**: covenants of record with `AddedAfterSanctionChip` / `ChangedAfterSanctionChip` against `sanctionOf(history)`; schedules BREACHED / OVERDUE and the next test date; MER items by status with owner and due date; conditions of sanction (free text, "not materialised as monitoring items — CR-06"); open collections cases; rating reviews due; EWS signals (hub-only `portfolio.signals(ref)`, DegradedNotice on failure); a link to RAROC Roll-ups (All modules) |

---

## 7. Next best action

### 7.1 Ordered steps (`nextSteps`; the first applicable step is primary, "also" holds ≤ 3)

| # | key | applies when | owner rule | consequence | screen · focus |
|---|---|---|---|---|---|
| 0 | withdrawn | deal WITHDRAWN | — | — | no control |
| 1 | addFacility | no main-line facility, not routed | CONVENTION RELATIONSHIP+RISK ("POST /facilities has no role gate (OriginationController.java:200); ORIGINATE gates only deal create :86") | NON_GATE.addFacility | workspace `section:facilities` |
| 2 | fxUnknown | FX_UNAVAILABLE | CONVENTION CAD+PORTFOLIO (verify the EOD FX gate) | NON_GATE.fxUnknown | limits (cp) |
| 3 | attachDocuments | no document, no period | CONVENTION RELATIONSHIP+RISK | NON_GATE | docintel |
| 4 | spread | no period | CONVENTION RISK | NON_GATE | spreading |
| 5 | simulatedSpread | SIMULATED cells, unconfirmed | CONVENTION RISK; `blockedBy SIMULATED_SPREAD` | NON_GATE | spreading |
| 6 | confirmSpread | periods, `!spreadConfirmed` | CONVENTION CREDIT ("maker ≠ checker, adopter ≠ confirmer") | `spreadConfirmConsequence()` | spreading |
| 7 | rate | confirmed spread, no rating | CONVENTION RISK | NON_GATE | workspace `section:rating` |
| 8 | approveOverride | `approvalStatus === PENDING_APPROVAL` | DOA_AUTHORITY from the RATING_APPROVAL `payload.requiredAuthority` (RiskService.java:701-706), else `scoringApproval`, else "the routed authority" | ui.tsx "Approve score" default | risklab `tab:rating` |
| 9 | confirmRating | rating, `!confirmed` | MIN_RANK CREDIT_OFFICER (`ACTION_MIN_ROLE["rating.confirm"]`) | `ratingConfirmConsequence(rating, latest)` (latest is undefined while loading / failed) | risklab `tab:rating` |
| 10 | capital | confirmed rating, no capital | CONVENTION RISK | NON_GATE | workspace `section:capital` |
| 11 | price | capital, no pricing | CONVENTION RISK | NON_GATE | pricinglab |
| 12 | pricingException (also) | a PENDING_L1 / L2 exception | DOA_AUTHORITY `x.requiredAuthority`; proposer ≠ approver, L1 ≠ L2 | NON_GATE | pricinglab `exception:<id>` |
| 13 | proposal | no version, not routed | CONVENTION RISK+CREDIT ("routing does not require it") | NON_GATE.proposal | creditproposal |
| 14 | route | `spreadConfirmed && rating.confirmed`, and no decision or REFER | CONVENTION RISK+CREDIT ("the router cannot vote") | `routeConsequence(rating, existing)` | workspace `section:approval` |
| 15 | decide | PENDING, `!committeeMode` | DOA_AUTHORITY; router excluded | `decideConsequence("APPROVE", d)` + "Decline / Refer back close the decision" | cockpit |
| 16 | committeeVote | PENDING, `committeeMode` | DOA_AUTHORITY committee ∧ PROTECTED_ACTION COMMITTEE_VOTE (ProtectedAction.java:67-69); `sameActor(routedBy, actor)` → SoD (unconditional) | `decideConsequence("APPROVE", d, round)` only when `round` was read, else NON_GATE.committeeVote | committee |
| 17 | declined | DECIDED DECLINE | — | `decideConsequence("DECLINE", d).nextOwner` | cockpit (read) |
| 18 | openCad | sanctioned, no CAD case | CONVENTION CAD ("CadService.initiate requires a named actor and an approved decision") | NON_GATE.openCad | cad |
| 19 | deviationApproval (also) | a deviation PENDING_L1 / L2 | CONVENTION CREDIT+CAD (raiser ≠ approver, L1 ≠ L2; verify a role gate) | NON_GATE | cad `case:<id>` |
| 20 | workChecklist | CAD CHECKLIST / **IN_PROGRESS** / DEVIATION with mandatory items unresolved | PROTECTED_ACTION CAD_ITEM_UPDATE {CAD_OPS, CAD_HEAD, CREDIT_ADMIN, CREDIT_OPS}, a soft gate (CadService.java:577-586) | NON_GATE | cad `case:<id>` |
| 21 | completeCad | the same statuses, none unresolved, no pending deviation | CAD_CHECKER {CAD_OPS, CAD_HEAD, CREDIT_ADMIN} (CadService.java:84) and not `cadCase.createdBy` | `cadCompleteConsequence()` | cad `case:<id>` |
| 22 | buildLimitTree | CAD COMPLETED / LIMIT_RELEASED, posture NO_TREE | CONVENTION CAD (verify the limit-service gate) | NON_GATE | limits (cp) |
| 23 | limitRelease | CAD COMPLETED, not released | CAD_CHECKER, not a maker, under an approved sanction | `limitReleaseConsequence(release, failed)` | cad `case:<id>` |
| 24 | requestDrawdown | LIMIT_RELEASED, no drawdown | PROTECTED_ACTION DISBURSEMENT_REQUEST {CREDIT_OPS} (ProtectedAction.java:18); `blockedBy` REQUIRED_AWAITING | NON_GATE.requestDrawdown | disbursement |
| 25 | authorizeDrawdown | a DRAFT drawdown | DISBURSEMENT_AUTHORIZE {CREDIT_OFFICER} (:21); ≠ requester; `blockedBy CP_GATE` when that facility's `cpGates.canDrawdown === false` (the server's own gate read, quoted, not predicted) | `drawdownAuthorizeConsequence(d, fmt.money(d.amount, d.currency), d.facilityRef, d.milestoneSequence != null)` | disbursement `facility:<ref>` |
| 26 | releaseDrawdown | an AUTHORIZED drawdown | DISBURSEMENT_RELEASE {TREASURY_OPS} (:22); ≠ requester, ≠ authoriser | `drawdownReleaseConsequence(d, amount, facilityRef, release)` | disbursement `facility:<ref>` |
| 27 | covenantBreach | a schedule BREACHED / OVERDUE | CONVENTION RELATIONSHIP+CREDIT | NON_GATE | covenants `schedule:<id>` |
| 28 | merItem | MER OVERDUE / ESCALATED (OPEN items go to "also") | NAMED `item.owner` (verifier ≠ submitter, waiver ≠ owner) | NON_GATE | monitoring `item:<id>` |
| 29 | collectionsCase | an open case | COLLECTIONS_UPDATE {COLLECTIONS_OPS, CREDIT_OPS} (:36); NAMED `assignedTo` when set | NON_GATE | workspace `section:collections:<id>` |
| 30 | ratingReview | DUE / OVERDUE / ESCALATED | CONVENTION RISK+CREDIT | NON_GATE | risklab `tab:rating` |
| 31 | none | — | — | "No action is open on this deal; monitoring continues" | no control |

- **"Also open"** lists the concurrent steps among #12, #19, #27–#30, plus the viewer's own open WorkItems on the deal ("Your open item: <type> · <taskRef>" → casework `task:<ref>`).
- **Process order vs system gates.** In the default posture, limits are usable before release. Steps #18–#24 are the bank's documentation sequence, not system refusals, and the NBA never claims a gate the server does not hold.
- **NON_GATE sentences** live in `case-next-action.tsx`. Each is read off the server code it describes, and the file's header comment cites that code (the gate-consequence.tsx:1-29 discipline). Three, from the design: addFacility, proposal, requestDrawdown.

### 7.2 Viewer stance (`viewerStance`; a hint exactly like the GateButton pre-checks; the server stays the gate)

Authority is evaluated **first**, then scope (judge correction):

| `data-nba-stance` | when | text | control |
|---|---|---|---|
| `YOU` | the rule holds, `canOpen(screen)`, no known SoD hit | "You · <headline>" | **one** `NavLink kind="action"` "Open <screen> →" with the step's focus / cp |
| `YOU_SCOPE` | the rule holds and `!canOpen(screen)`, e.g. credit.officer holds DISBURSEMENT_AUTHORIZE but Disbursement is out of scope | "You hold the authority (<role>); your workspace scope does not include <screen label>" | none (§14 Q2) |
| `WAITING` | the rule does not hold, or SoD (router vote, maker complete, requester authorize) | "Waiting on <owner label>"; CONVENTION adds "(by convention; the server does not gate this role)"; SoD reads "You routed this decision; the router may not vote (SoD)" | a ghost `NavLink` "View on <screen>" when `canOpen`, else none |
| `UNKNOWN` | no roles known | "Your roles are not known; the server decides" | ghost view link |
| `CLOSED` / `NONE` | terminal / nothing open | the terminal sentence | none |

How each rule is evaluated:
- PROTECTED_ACTION / CAD_CHECKER: `holdsAny`.
- DOA_AUTHORITY: `meets`, plus the router exclusion.
- MIN_RANK: `atLeast`.
- NAMED: `same`.
- CONVENTION: `lanes` ∩ rule lanes.
- **See-all is not a role.** demo.user may truthfully read "Waiting on Treasury operations".

### 7.3 Rendering

- **The strip** appears on every framed tab: headline · owner · the first clause of the consequence (the full text behind an InfoDot) · one control. On the screen it points to, it reads "You are on the screen for this action" and shows no control.
- **The card** (`[data-nba-card]`, hub Overview) shows:
  - headline, owner, stance, "This records …" and "Then: …" (`nextOwner`), `blockedBy` with its code;
  - "Also open";
  - **Derived from** ("credit decision #12 PENDING_APPROVAL · rating #7 CONFIRMED · CAD case #3 CHECKLIST");
  - `Badge kind="info"` **RULE-DERIVED · NOT A RECORD** (`data-chip="rule-derived"`). It is not AI and not of record.
- **It never writes.** Lint `nba-no-write` (§10) covers case-frame.tsx, case-next-action.tsx, case-state.ts, case-rules.ts, pages/StageHub.tsx, pages/hub-*.tsx and pages/DecisionBrief.tsx. Sweep C7 intercepts requests and proves no non-GET leaves the browser.

---

## 8. Case readiness checklist (4 rows)

Each row is `<div className="readiness-row" data-row data-state [data-withheld]>`: a StatusChip plus labelled facts (`KeyValue`), each with its source and the reason / code. `data-state` ∈ MET · NOT_MET · BLOCKED · NOT_APPLICABLE · NOT_STATED · LOADING.

| Row (`data-row`) | Facts (source) | MET when | NOT_MET / BLOCKED reasons (quoted) |
|---|---|---|---|
| **Request definition** (`request`) | main-line facilities n (envelope, or `routingBasis.facilityCount` once routed); PROPOSED with basis; structure; counterparty KYC + "KYC is not a routing precondition in this deployment"; group; locked since routing | ≥ 1 main-line facility, PROPOSED STATED | "No proposed facility; routing counts the requested amount"; BLOCKED "FX_UNAVAILABLE: <reason>" |
| **Financial verification** (`evidence`) | spread periods, CONFIRMED / DRAFT, SIMULATED n; grade, confirmed, approval status, pins; capital; pricing + hurdle; pending concessions n | `spreadConfirmed && rating.confirmed` (what routing requires) | "SPREAD_NOT_CONFIRMED: routing refuses an unconfirmed spread"; "routing refuses an unconfirmed rating"; BLOCKED "SIMULATED_SPREAD"; note "RATING_STALE is checked by routing, not here" |
| **Sanction** (`sanction`) | decision # status + outcome; authority, mode, quorum (LEGACY · SINGLE SIGNATORY); decided by / at; grade at sanction vs of record; conditions n ("free text — not structured conditions precedent"); proposal latest vN ("the decision records no proposal version"); commentary confirmed / draft | DECIDED APPROVE / CONDITIONAL_APPROVE | "Not routed yet"; "Pending approval: waiting on <authority>"; BLOCKED "Referred back <date>"; NOT_MET "Declined <date>"; NOT_STATED for CR-01 |
| **Facility release** (`release`) | separate lines, never merged: **Sanctioned** · **Documentation complete** (CAD status, n of m mandatory, deviations pending) · **Security perfection** (cases by status; gate off by default) · **Release recorded** (posture chip, `releasedBy`) · **Available to draw** (ACTIVE n of m nodes, with `releaseMeaning()`) · **CP gate per facility** (mandatoryOpen / total, canDrawdown) · **Drawn** (RELEASED drawdowns n, per currency) | CAD LIMIT_RELEASED and posture ∈ {REQUIRED_RELEASED, NOT_REQUIRED} | NOT_APPLICABLE "opens after sanction"; "No CAD case opened"; "n mandatory items not complied or waived: CAD complete refuses until every one is"; "Checklist complete: limit release not yet triggered"; BLOCKED "release recorded but n nodes still SANCTIONED" |

The Monitoring hub adds no fifth row. Its ObligationsCard carries the obligations.

---

## 9. My Workspace ("My work")

`pages/RoleDashboard.tsx` keeps its title (§14 Q3), lanes, cards and data sources, and still writes nothing. A new pure helper `pages/work-items.ts` holds the rules.

1. **The queue card** is retitled **What needs my attention?** (id `home-tasks` kept; no test pins "My tasks").
   - Tabs (graft): **Needs my action (n) · Waiting on others (n) · Blocked (n) · All open (n)**. They are computed per row by `classifyTask(t, viewer, cadView?)` from the WorkItem's own `taskType`, `payload`, `assignee` and `createdBy`. **There is never a full per-row case state.** The only per-row read is `cad.view(payload.cadCaseId)` for **visible** CAD rows.
   - **Columns:**
     - Work item
     - **Case**: deal ref + counterparty + Stage chip
     - Owner: assignee / "Unclaimed · <queue>"
     - **Blocked by**
     - **Next action**: a NavLink with the row's own deal (contract §13.1); it lands framed in case mode
     - **Age**: "open N days", calendar days since `createdAt`, labelled "calendar days · checked in browser; business-day SLA not stated"
     - Due · SLA: `SLA BREACHED` only from the server flag; `PAST DUE · CHECKED IN BROWSER` when `dueAt < now`
     - Status
   - **Stage tiles** (graft): a StatGrid of Request & structure · Evidence & appraisal · Review & sanction · Documentation & release · Monitoring · Other. A tile filters the queue, and the choice is remembered per viewer.
   - Default sort: SLA breached, then stage order, then due date.

2. **`taskPlace` / `classifyTask`** (payload keys verified):

   | taskType | stage | next action → screen · focus | stance |
   |---|---|---|---|
   | CREDIT_DECISION_APPROVAL | review | "Record the credit decision" → cockpit, or "Vote in the committee" → committee when `payload.committeeMode` (DecisionQueueMirror.java:121-126) | `meets(payload.requiredAuthority)`; `createdBy === me` → WAITING SoD "You routed this decision" |
   | RATING_APPROVAL | evidence | "Approve or reject the rating override" → risklab `tab:rating` | `meets(payload.requiredAuthority)` |
   | PRICING_EXCEPTION_APPROVAL | evidence | "Decide the pricing concession" → pricinglab `exception:<payload.pricingExceptionId>` | `meets(payload.authority)` (**not** `requiredAuthority`; PricingExceptionService.java:183-187); `createdBy === me` → SoD |
   | CAD_DOCUMENTATION | release | "Work the CAD checklist" → cad `case:<payload.cadCaseId>` (:149) | holds CAD_ITEM_UPDATE roles; Blocked by "n of m mandatory unresolved", or BLOCKED "waiver #id awaiting level N" |
   | CAD_DEVIATION_APPROVAL | release | "Decide the waiver / deviation" → cad `case:<payload.cadCaseId>` (CadService.java:646-648) | CONVENTION CREDIT+CAD; `createdBy === me` → SoD "raiser ≠ approver" |
   | NOTING_APPROVAL | Other | "Approve or reject the noting" → notings `noting:<payload.notingRef>` | holds `payload.approverRole` |
   | IP_NOTE_APPROVAL | Other | → ipnotes `note:<subjectRef>` | — |
   | STAGE_<KEY> (engine) | `ENGINE_STAGE_TO_CASE[payload.stageKey]` | → workflowtracker `stage:<key>` | **folded**, see item 3 |
   | other | Other | `routeFor(subjectType, subjectRef)` | — |

3. **Engine stage items** go into a collapsed Panel titled "Workflow-engine stage items (n): the engine is not driven by domain events yet (P0-1b)". A STALE chip shows when `ENGINE_STAGE_TO_CASE[key]` sorts before `DEAL_STATUS_TO_CASE[deal.status]`. The mapping (RulePackSeeder.java:641-655):
   - INTAKE, KYC_CDD → request
   - SPREADING, SPREAD_CONFIRM, RATING, CAPITAL_PROJECTION, PRICING → evidence
   - CREDIT_PROPOSAL, APPROVAL → review
   - DOCUMENTATION, LIMIT_SETUP_BOOKING → release
   - MONITORING, ECL_PROVISIONING, RAROC_TRACKING → monitoring
   - anything else → "Not stated"
4. **Cases I am working** (new): the distinct deals among my open items, plus deals of counterparties I own as RM, at most 12. Each row shows a stage chip from `DEAL_STATUS_TO_CASE`, labelled "from the deal's recorded status", and "Open case →" (`stageHubKey(stage)`). The real status is computed only on the hub.
5. **Queries & returns**:
   - the existing queries card gains a **Case** column (SubjectLink + stage chip);
   - **Returns** lists open items with `reworkCycle ≥ 1`, which are the rework items a send-back opens (WorkItemService.java:537). A `SENT_BACK` row is terminal and never in the inbox (§15 P2).
   - "Linked to the proposal section" is **NOT STATED**, because QueryThread carries no section key.
6. **Ageing & blockers** (a StatGrid, no new reads):
   - past due (server SLA) n
   - past due (checked in browser) n
   - blocked n
   - oldest open (calendar days)
   - escalation owner: NOT STATED
7. **All domain queue cards stay visible** ("Deals awaiting my decision", "Notings…", "Pricing exceptions…", the CAD inbox). The WorkItem mirror is best-effort. When the domain count and the queue-row count of the same type differ, a `Notice info` says so: "The decision queue shows n rows; the decision records show m awaiting you — the queue mirror is best-effort".

---

## 10. UI-CONTRACT additions (the foundation writes them)

*What the foundation wrote. The contract has since moved on (hubs retired, workbenches added, 2026-12-09): read
UI-CONTRACT itself, not this list.*

- **§0 DoD item 8**: "A new routed screen declares its `JOURNEY` place (lint `journey-place`). Case-mode sweep checks C1–C8 pass on its route."
- **§1.1**: the case frame (`.case-frame`, shell-owned) is not a page header. It never contains `.page-header` or an `h1`.
- **§1.8**: the case-mode breadcrumb, and the chip target (the active stage hub).
- **§2.2**: inside a frame the DealContextBar renders nothing, except `DealEligibilityNotice` for an ineligible deal on a filtered screen. The case head `.deal-bar.case-head[data-deal][data-locked]` is the one deal context. A deal picker appears only behind **Switch deal**. The head keeps **Full case file →** and **Customer-360**. **§2.2a**: the case facts also render as the frame's three cards inside one `.case-facts[data-case-facts]`, with the same `data-*`.
- **§2.3**: counterparty screens frame only when `ctx.cp` is unset or equals the deal's `counterpartyRef`. Otherwise they render unframed with today's picker and mismatch Notice. Inside a frame the bar is read-only, with **Another counterparty…**.
- **§2.4**: on a framed record-deal screen, an "All open" row switches the case, and the frame follows and says so.
- **§2.6**: hub focus `row:<request|evidence|sanction|release>`.
- **§2.7**:
  - five hub routes `#/stage-<key>/<ref>`;
  - the mode is a per-actor preference (`helix.nav.mode` `{[actor]: mode}`, not a session key) and never part of the URL;
  - `?nav=` is a boot override;
  - every pre-existing route keeps its meaning in both modes;
  - the frame wrapper is always mounted, so framing never remounts a page.
- **§5**: NOT_STARTED, NOT_STATED, NOT_REQUIRED neutral; SANCTIONED ok.
- **§7.2a**: the Next-action panel restates a gate's consequence from gate-consequence.tsx and never performs the act. Its one control is a `NavLink kind="action"` to the owning screen.
- **§11 glossary**:
  - the 5 stage labels are nav labels and hub titles;
  - Next action, Waiting on <role>, Case readiness, All modules, By case / By module;
  - "Deal status" (never "Application:"), "Counterparty" (never "Borrower").
- **§12.1 Case navigator**:
  - the sidebar items;
  - `JOURNEY` (case-stages.ts) is binding;
  - All modules is today's tree, unchanged; no screen becomes unreachable;
  - out-of-scope stages are status-only.
- **§13.2**: Next-action steps and readiness reasons link through the same resolvers as this table.
- **§15**: sweep `--nav=case,modules` and C1–C8; `e2e/case_nav.mjs`; `scripts/case-rules-selftest.mjs`; lints `journey-place` and `nba-no-write`; `scripts/case_nav_needles.py`.
- **§16**: the API additions (case-stages.ts; screens.ts re-exports; app-context `navMode` / `setNavMode` / `resetNavMode`; role-scope `resolveNavMode`; ui.tsx `dealPickerItems`, `DealEligibilityNotice`, `NavLink kind="action"`, frame-aware bars; case-frame-context.ts; case-rules.ts; case-state.ts; case-next-action.tsx; case-frame.tsx; the StageHub summary props).
- **New §17 Case navigator rules**:
  - (a) the stage vocabulary (§5.4);
  - (b) status, readiness and NBA come only from §5.2 reads; never the engine stage, never `application.status` alone;
  - (c) every BLOCKED quotes the server's code, and every NOT STATED names its source;
  - (d) the NBA never writes; an owner is a server rule where one exists, else "by convention";
  - (e) sanction · documentation complete · release recorded · available to draw · drawn are never merged;
  - (f) the RULE-DERIVED · NOT A RECORD badge;
  - (g) out-of-scope stages are status-only;
  - (h) rules modules stay dependency-free.
- CLAUDE.md is not edited by agents. The owner adds one line under "Frontend" naming the case navigator.

## 11. Tests

| Layer | What | How |
|---|---|---|
| Pure rules | `deriveCase`, pill, readiness, `nextSteps`, `viewerStance`, `resolveNavMode`, the stage map | `node frontend/scripts/case-rules-selftest.mjs` (`npm run case:selftest`, plain node 22, no flags). It imports `../src/case-rules.ts`, `case-stages.ts`, `role-scope.ts` and `authz.ts` (the last two have no imports) and builds a real Viewer. It is table-driven with **≥ 60 cases**: every §5.4 cell, every §7.1 row, CR-01, read failures, declined / referred / withdrawn, NOT_REQUIRED vs REQUIRED_*, committee with and without a round, router self-vote, YOU_SCOPE (credit.officer + DRAFT drawdown), no roles → UNKNOWN, see-all without the role → WAITING, collections → case mode, per-actor mode precedence. The partition check uses `registry({hubs:true})`: 75 + 5, each key exactly once, CASE_GROUP === "Case". It also fails on a runtime import in the two pure files |
| Build / lint | tsc + vite; `--strict` on owned files; `journey-place`; `nba-no-write`; `gate-consequence` warnings must not rise | each unit's DoD |
| Contract sweep | `ui_contract_sweep.mjs --nav=case,modules` | **Modules**: today's F1–F11 / P1–P10 unchanged, plus sidebar equality with `e2e/fixtures/nav-baseline.json` (captured on 374ef8e). **Case** adds: **C1** stage routes render `.case-frame[data-stage=stageOf(key)]`, hubs too, others none; **C2** exactly one `.deal-bar` in `.content` with `data-deal=SAMPLE`, and no visible `.deal-bar-picker` outside `.case-head` (in-body "Deal" pickers are a WARN list); **C3** 5 `.stage-seg[data-status]` in vocabulary; **C4** a `.nba-strip` or `[data-nba-card]` whose control, if any, is `a.navlink-btn` to a registry key; **C5** the sidebar has home + 5 `.nav-stage` + `.nav-all-modules`; **C6** §14 overflow with the frame at 390, and the h1 top ≤ 380 at 1460 with the cards closed; **C7** **zero non-GET requests** during the case pass; **C8** `#/limits?cp=<other>` is unframed and shows the picker + mismatch Notice |
| Case navigator | `e2e/case_nav.mjs` (read-only) | 14 deal shapes from the gateway, SKIP with a reason when absent. An **independent re-derivation** in the test asserts `data-status` / `data-state` / `data-pill` / `data-nba-step`. A persona × stance matrix covers rm, analyst, credit.officer (YOU_SCOPE), committee, cad.maker, credit.ops, treasury.ops, demo.user. All 75 `#/<key>/<ref>` show the same h1 in both modes. The All-modules tree equals the modules sidebar. Also: Back / Forward, Switch deal (URL replace), per-persona defaults and landing, `?nav=`, per-actor storage with Reset, **no remount** on framing toggle (a probe on the page root survives), and the **GET-count**: across ≥ 4 tab changes, (case GETs − modules-baseline GETs) ≤ 1 per case-state endpoint, plus at most one burst per focus re-read |
| Case header | `e2e/case_header.mjs --nav=case` | the frame's `.case-head .case-facts .case-fact` against the same oracle; modules unchanged |
| Chains | `e2e/ui_chains.mjs` | the default (modules) is unchanged. A `--nav=case` pass re-runs §13.2 / §13.3 and asserts the landing is framed in `stageOf(view)` with its focus selection kept. Link finders exclude `[data-case-nav] a` |
| Smoke | `npm run e2e:browser` | both modes; each screenshot shows its own h1 |
| Labels | `scripts/e2e_frontend_labels.py` + `scripts/case_nav_needles.py` | per-unit JSON needles. Each REQUIRED needle **fails on the unit's base** (checked mechanically with `--expect-fail`). The labels section also runs the selftest under node and asserts exit 0 |
| Backend | `scripts/e2e_smoke.py`, full regression | untouched and green (no backend change) |

---

## 12. Units

Waves:
- **Wave A**: the foundation lands alone and keeps the build green, with stubs carrying the final signatures.
- **Wave B**: four units in parallel with **disjoint file ownership**. Each rebases on the foundation merge (`$F` = its merge commit).
- **Wave C**: the integrator (not a unit) merges, then runs: clean build, stack, sweep both modes on all routes at 1460 / 390, chains both modes, case_nav, case_header, smoke, selftest, labels (raising `MIN_ASSERTIONS` by the merged unit needle counts), `scripts/e2e_smoke.py` and `scripts/run_regression.py`.

**Common verification recipe** (each unit fills in `<port>`, `<files>`, `<routes>`, `<unit>`, `<base>`):

```bash
cd <worktree>/frontend
[ -e node_modules ] || ln -s /home/user/CPS-LOS/frontend/node_modules node_modules   # Playwright via createRequire
npm run build
node scripts/ui-contract-lint.mjs --strict <files>
node scripts/case-rules-selftest.mjs
python3 ../scripts/e2e_frontend_labels.py                                            # green on the branch
T=$(mktemp -d); git -C <worktree> archive <base> frontend/src | tar -x -C "$T"
python3 ../scripts/case_nav_needles.py --src="$T/frontend/src" --unit=<unit> --expect-fail   # every needle fails on base
npx vite --port <port> --strictPort --host 127.0.0.1 &                               # own Vite; gateway :8080 must be up
E2E_BASE_URL=http://127.0.0.1:<port> node e2e/ui_contract_sweep.mjs --nav=case,modules --widths=1460,390 --routes=<routes>
E2E_BASE_URL=http://127.0.0.1:<port> node e2e/ui_chains.mjs
```

The stack is shared and used read-only. The integrator runs `node e2e/contract_fixtures.mjs` once before Wave B, and units reuse that fixture set (`SAMPLE_REF`).

### U1 · `case-nav-foundation` (Wave A · Vite :5191 · base `374ef8e`)

**Owns:**
- `frontend/src/case-stages.ts` (new), `screens.ts`, `App.tsx`, `app-context.tsx`, `role-scope.ts`, `ui.tsx`, `styles.css`, `CommandPalette.tsx`
- `case-frame-context.ts` (new), `case-rules.ts` (new), `case-state.ts` (new), `case-next-action.tsx` (new), `case-frame.tsx` (new), `case-frame.css` (new), `case-header.ts` (additive)
- `pages/StageHub.tsx` (new)
- **stubs handed over at merge**: `pages/hub-request.tsx`, `pages/hub-evidence.tsx`, `pages/hub-review.tsx`, `pages/hub-release.tsx`, `pages/hub-monitoring.tsx`
- `frontend/scripts/case-rules-selftest.mjs` (new), `frontend/scripts/ui-contract-lint.mjs`, `frontend/package.json`
- `frontend/e2e/e2e_common.mjs`, `frontend/e2e/ui_contract_sweep.mjs`, `frontend/e2e/browser_smoke.mjs`, `frontend/e2e/fixtures/nav-baseline.json` (new)
- `scripts/case_nav_needles.py` (new), `scripts/case_nav_needles/foundation.json` (new), **stubs handed over**: `scripts/case_nav_needles/{mywork,hubs_pre,hubs_post}.json` (`min: 0`)
- `scripts/e2e_frontend_labels.py`, `docs/UI-CONTRACT.md`

**Scope** (build order):
1. Capture `e2e/fixtures/nav-baseline.json` on 374ef8e **before any change**: the sidebar `[data-view]` lists for rm.user, analyst.user, credit.officer, credit.committee, cad.maker, demo.user and portfolio.manager.
2. Registry and partition: `case-stages.ts` (§3); `screens.ts` re-exports it and adds the 5 hub `S()` lines (literal `"Case"`); `isDealModule` excludes Case; the dev self-check.
3. Pure rules: `case-rules.ts` (§5.1, §5.4–5.5, §7.1–7.2, §8 row derivation), moving `isRouted` / `isSanctioned` there with the case-header.ts re-export. Then `case-rules-selftest.mjs` (≥ 60 cases) and `npm run case:selftest`.
4. `case-header.ts` (additive only): export `shared`, `maybe`, `useRead`, `useBump`, `caseKey`; `invalidateCaseHeader` also evicts `cad-inbox`. No behaviour change.
5. `case-state.ts` (§5.2): gated reads, narrowing, the throttled focus re-read. `case-next-action.tsx`: the Viewer builder, NON_GATE sentences (each citing its server code), and the step → text / link mapping using gate-consequence.tsx (imported, not edited).
6. `role-scope.ts`: `navMode` / `caseLanding` parsing, `resolveNavMode` (§2.1 incl. collections), `DEAL_LANES`. `app-context.tsx`: `navMode`, `setNavMode`, `resetNavMode` (default `"modules"` in the default context).
7. `App.tsx`:
   - per-actor mode storage, not in SESSION_KEYS, with the `?nav=` boot override;
   - the case-mode sidebar (§2.2), with today's tree extracted into a local `ModuleTree` used by both modes;
   - the mode toggle and Reset;
   - one `useCaseState`;
   - the always-mounted `CaseFrame` wrapper and the framing predicate with the cp rule (§2.3); `caseStageRef` in an effect;
   - the breadcrumb and chip target (§2.6) and mode-aware landing (§2.5);
   - `ROUTES` `stage-*` → `<StageHub stage=… />`.
8. `ui.tsx`: frame-aware `DealContextBar` / `CounterpartyContextBar` / `RequireDeal` (§6.1); extract `DealEligibilityNotice`; export `dealPickerItems`; `NavLink kind="action"`; the statusTone additions. `styles.css`: the `.nav-case` / `.nav-stage` / `.stage-dot` / `.nav-all-modules` / `.nav-mode` / `.navlink-action` tokens. `CommandPalette.tsx`: a Case section.
9. `case-frame.tsx` + `case-frame.css`: CaseHead (title row, line 2, Switch deal, the switched-status line, the 404 head), CaseCards (`<details>`, one `.case-facts` wrapper), StageBar, NextActionStrip, StageTabs (P inline, S under More, conditional tabs per §3, Deal Workspace last, `data-case-nav`), CaseNavSection, the phone layout, the out-of-scope redaction (§4). `pages/StageHub.tsx`: HubBody, NextActionCard, ReadinessCard, StageScreensCard. The 5 summary stubs return `null`.
10. Lint: `journey-place` (every `S()` key in `JOURNEY` and vice versa; tabs agree; hubs map to their stage) and `nba-no-write` (in the §7.3 files: `useAction(`, `useConfirm(`, `<GateButton`, a call argument `ctx.actor` / an actor from `useApp()`, or a `"POST"|"PUT"|"PATCH"|"DELETE"` literal → violation).
11. e2e:
    - `e2e_common.registry({hubs = false} = {})` excludes group "Case" by default, so ui_chains' `S.modules` (ui_chains.mjs:925-929) and case_header are unaffected;
    - `login(page, actor, {nav = "modules"} = {})` boots with `?nav=<nav>`, so every existing suite keeps today's shell;
    - the sweep gets `--nav` and C1–C8, with route lists from `registry({hubs:true})`;
    - the smoke runs in both modes.
12. Labels:
    - `case_nav_needles.py`: a loader for `scripts/case_nav_needles/*.json` (`{min, required:[[rel, needle, name]], banned:[…]}`), with `--src`, `--unit`, `--expect-fail`. A missing file counts as a failed needle, never a crash.
    - `foundation.json` with ≥ 16 required needles, e.g. the 5 hub `S(` lines, `"helix.nav.mode"`, "Reset to my role's default", "All modules", `useCaseFrame()` in DealContextBar, `export function DealEligibilityNotice`, "RULE-DERIVED · NOT A RECORD", "by convention; the server does not gate this role", "your workspace scope does not include", the 4 readiness row labels, "Switch deal". Banned in the case files: "Application:", "Borrower", `useAction(`.
    - The new section in `e2e_frontend_labels.py`: loads every JSON, asserts each file's `min`, runs `node frontend/scripts/case-rules-selftest.mjs` (exit 0), and raises `MIN_ASSERTIONS` by its own count.
13. `docs/UI-CONTRACT.md`: all of §10.

**Acceptance:**
1. Build passes; `--strict` is clean on every owned `src` file; `journey-place` and `nba-no-write` pass; the selftest reports ≥ 60 cases, all passing; the labels suite is green; `case_nav_needles.py --src=<374ef8e> --unit=foundation --expect-fail` exits 0.
2. **Module mode:**
   - every pre-existing sweep check passes on all 73 nav routes at 1460 and 390;
   - the sidebar lists equal `nav-baseline.json` for all 7 personas;
   - the network log shows **no case-state read** on a non-hub route.
3. **Case mode**, with the stubs: C1–C8 pass on the 5 hubs and the 39 stage-mapped routes at 1460 / 390; each page's h1 is unchanged; exactly one `.page-header`; RM sees the release and monitoring hubs status-only with zero tabs but Deal Workspace.
4. All 75 `#/<key>/<ref>` open the same h1 in both modes; NotFound and portal are unframed; `#/limits?cp=<other>` is unframed.
5. Defaults and landing:
   - rm.user, credit.officer, cad.maker, a COLLECTIONS_OPS identity and demo.user → case, landing `home`;
   - portfolio.manager → modules + dashboard; compliance.officer → modules;
   - a deep link opened before login is honoured in both modes.
6. Mode storage: A's toggle does not apply to B; A's choice survives A's logout; Reset restores the role default; `?nav=` applies, is saved and is stripped.
7. No remount: on `#/cad` with no ref, picking a deal frames the page and the root probe survives.
8. Unchanged: `npm run e2e:browser` (modules), `ui_chains.mjs` and `case_header.mjs` all pass; `e2e_smoke.py` is untouched.

**Verification:**
- the recipe with `<port>=5191`, `<base>=374ef8e`, `<unit>=foundation`, `<files>` = the owned `src` files, `--routes=` every route;
- `E2E_BASE_URL=http://127.0.0.1:5191 node e2e/case_header.mjs --widths=1460,390`;
- `npm run e2e:browser`.

### U2 · `case-nav-my-work` (Wave B · Vite :5192 · base `$F`)

**Owns:** `frontend/src/pages/RoleDashboard.tsx`, `frontend/src/pages/work-items.ts` (new, pure), `scripts/case_nav_needles/mywork.json`.

**Scope:** §9 in full:
- the retitled queue with its four tabs, the new columns and the Age column;
- the stage tiles;
- `taskPlace` / `classifyTask` / `ENGINE_STAGE_TO_CASE` / `DEAL_STATUS_TO_CASE` in work-items.ts, with the verified payload keys;
- the visible-row `cad.view` only;
- the folded engine panel with STALE chips;
- Cases I am working;
- Queries & returns (Case column, Returns from `reworkCycle ≥ 1`);
- the Ageing & blockers StatGrid;
- the domain-vs-queue mismatch Notice.

work-items.ts imports types only, with authz injected through the same `Viewer` (`case-rules.ts` type). Nothing writes.

**Acceptance:**
1. Build; `--strict` on the 2 files; labels green; `--unit=mywork --expect-fail` against `$F` exits 0, with ≥ 10 needles (e.g. "What needs my attention?", "Needs my action", "Waiting on others", "calendar days · checked in browser", "business-day SLA not stated", "Returned for rework", `payload.pricingExceptionId`, `payload.authority`, `ENGINE_STAGE_TO_CASE`, `CAPITAL_PROJECTION`); `min` is set in mywork.json.
2. Sweep `home` passes in both modes at 1460 / 390.
3. For credit.officer, every queue row has a Stage, Blocked by, Next action and Age. A CREDIT_DECISION_APPROVAL row opens the Cockpit / Committee for **its own** deal. A PRICING_EXCEPTION row's hash carries `exception:<pricingExceptionId>`. A CAD row's hash carries `case:<cadCaseId>`.
4. The tabs' counts sum to All open. A row the viewer routed sits under Waiting on others with the SoD reason.
5. Engine rows are folded, with STALE chips where due. No business-day or escalation figure is invented.
6. The ui_chains §13.2 My Workspace chains still pass, and every domain queue card is still rendered.

**Verification:** the recipe with `<port>=5192`, `<routes>=home`, `<unit>=mywork`, `<files>=src/pages/RoleDashboard.tsx src/pages/work-items.ts`.

### U3 · `case-nav-hubs-pre-sanction` (Wave B · Vite :5193 · base `$F`)

**Owns:** `frontend/src/pages/hub-request.tsx`, `frontend/src/pages/hub-evidence.tsx`, `frontend/src/pages/hub-review.tsx` (from the stubs), `frontend/src/pages/DecisionBrief.tsx` (new), `frontend/src/pages/DealWorkspace.tsx`, optional `frontend/src/pages/hub-pre.css` (new, tokens only), `scripts/case_nav_needles/hubs_pre.json`.

**Scope:**
- The Request, Evidence and Review summaries (§6.3), including the hub-only reads (collaterals, votes, history, pre-sanction covenants), each through `AsyncState` or a `DegradedNotice`.
- `DecisionBrief` exported as `DecisionBrief({ reference, cs })`, so the Cockpit can host it later.
- `inScope=false` → one Notice and nothing else.
- DealWorkspace touch-up, **guarded by `useCaseFrame()`**: skip `CaseHeaderCard` (:241); in `LifecycleCard` (:459-506) skip the 8-pill strip and its "Next: … ↓" button; **keep** `.ws-links` (:494) and the engine-view link. Module mode is byte-identical.

**Acceptance:**
1. Build; `--strict` on the owned tsx; `nba-no-write` clean on the hub files and DecisionBrief; labels green; `--unit=hubs_pre --expect-fail` against `$F` exits 0, with ≥ 10 needles (e.g. "The decision pins no proposal version", "Routing record", "free-text conditions do not create CP register items", "KYC is not a routing precondition", "LEGACY · SINGLE SIGNATORY", `export function DecisionBrief`, "MEETS_HURDLE", `useCaseFrame()` in DealWorkspace).
2. The sweep passes C1–C8 + P1–P10 on `stage-request`, `stage-evidence`, `stage-review`, `workspace` and `cockpit` at 1460 / 390 in both modes.
3. The Review hub shows the routing record fields of a routed deal verbatim (`authorityLabel`, `doaPackCode` v`doaPackVersion`, quorum), and "not routed yet" on an unrouted deal. The brief never sums across currencies.
4. Module mode: the Deal Workspace DOM is unchanged and ui_chains §13.3 (`.content .ws-links`) passes. In case mode, Workspace shows no CaseHeaderCard and no pill strip but keeps `.ws-links`.
5. No GateButton or write appears on any hub.

**Verification:** the recipe with `<port>=5193`, `<routes>=stage-request,stage-evidence,stage-review,workspace,cockpit`, `<unit>=hubs_pre`.

### U4 · `case-nav-hubs-post-sanction` (Wave B · Vite :5194 · base `$F`)

**Owns:** `frontend/src/pages/hub-release.tsx`, `frontend/src/pages/hub-monitoring.tsx` (from the stubs), `frontend/src/pages/Cad.tsx`, `frontend/src/pages/Limits.tsx`, optional `frontend/src/pages/hub-post.css` (new, tokens only), `scripts/case_nav_needles/hubs_post.json`.

**Scope:**
- SanctionToDrawCard and ObligationsCard (§6.3), with the perfection and CP-gate facts coming from the case state and the hub-only reads (`decision.history`, `portfolio.signals`).
- Page touch-ups, **guarded by `useCaseFrame()`**:
  - Cad "+ Open case" (:48-64) drops its `deal` select and reads "Opens a CAD case for <ref> · <counterparty>". When the case state says the deal is not sanctioned, it is a `GateButton allowed={false}` with the reason "A CAD case opens only on an approved deal (the server checks the sanction)". An unknown decision leaves the button allowed.
  - Limits `BuildFromDeal` (:216-256) replaces its Deal picker with the read-only "Builds the limit tree from <ref> (this case)", keeping the eligibility check.
- Module mode is byte-identical.

**Acceptance:**
1. Build; `--strict` on the owned tsx; `nba-no-write` clean on the hub files; labels green; `--unit=hubs_post --expect-fail` against `$F` exits 0, with ≥ 10 needles (e.g. "Security perfection", "the perfection gate is off unless the DOA_MATRIX pack sets perfectionRequired", "CP gate", "Available to draw", "ACTIVE", "drawable before release", "not materialised as monitoring items", "Opens a CAD case for", "Builds the limit tree from").
2. The sweep passes C1–C8 + P1–P10 on `stage-release`, `stage-monitoring`, `cad`, `limits` and `disbursement` at 1460 / 390 in both modes.
3. On a released NOT_REQUIRED deal the card shows Release recorded and Available to draw as **separate** lines with ACTIVE n of m. On REQUIRED_AWAITING it shows the refusal line. Drawdown amounts are never summed across currencies.
4. In module mode the Cad / Limits DOM is unchanged and ui_chains §13.3 CAD → Disbursement → Limits passes. In case mode the open-case dialog has no Deal field and Build has no Deal picker.
5. No write appears on any hub.

**Verification:** the recipe with `<port>=5194`, `<routes>=stage-release,stage-monitoring,cad,limits,disbursement`, `<unit>=hubs_post`.

### U5 · `case-nav-e2e` (Wave B · Vite :5195 · base `$F`)

**Owns:** `frontend/e2e/case_nav.mjs` (new), `frontend/e2e/ui_chains.mjs`, `frontend/e2e/case_header.mjs`, `docs/demo-click-through.md`.

**Scope:**
- `case_nav.mjs` per §11, with its own re-derivation (not importing case-rules) and every assertion listed there (shapes, personas, legacy URLs, All-modules equality, history, defaults, storage, no remount, GET-count, zero non-GET).
- ui_chains: a `--nav=case` pass, link finders excluding `[data-case-nav] a`, and its `S.modules` discovery also excluding group "Case" (belt and braces with registry's default).
- case_header: `--nav=case` asserts on the frame cards.
- demo-click-through.md: a case-mode walkthrough (modules remain reproducible with `?nav=modules`).

Hub-summary assertions are limited to the foundation's `data-*` contract. Where a summary stub renders null before U3 / U4 merge, the suite records a SKIP with the reason; the integrator re-runs it in Wave C.

**Acceptance:**
1. Against `$F` on :5195: `case_nav.mjs` passes, or SKIPs with a reason for each absent deal shape (at least 8 of the 14 shapes present on the fixture stack); `ui_chains.mjs` passes in both modes; `case_header.mjs --nav=case,modules` passes; **zero non-GET requests** are recorded.
2. **Not vacuous**: `case_nav.mjs` against a Vite serving 374ef8e (:5196) exits 1.
3. The GET-count assertion holds across ≥ 4 tab changes.
4. YOU_SCOPE is asserted for credit.officer on a deal with a DRAFT drawdown, or SKIPs with a reason.

**Verification:**
- `E2E_BASE_URL=http://127.0.0.1:5195 node e2e/case_nav.mjs --widths=1460,390`
- `node e2e/ui_chains.mjs` (plus `--nav=case`)
- `node e2e/case_header.mjs --nav=case,modules --widths=1460,390`
- the base run on :5196, which must fail.

---

## 13. Deferred and backend follow-ups (no backend change this round)

- A `GET` **CaseView** endpoint that fills `CaseFacts` 1:1 and replaces the §5.2 fan-out.
- `GET /decision/api/cad/cases?applicationRef=`. Today the book-wide inbox is filtered client-side.
- WorkItem business-day SLA, `slaBreached` from the sweep, an escalation owner, and a query thread → proposal-section key.
- A WORKFLOW_DEFINITION stage `caseStage` (replaces the `ENGINE_STAGE_TO_CASE` literal), and P0-1b itself.
- Decision `proposalVersion` pin and typed conditions (CR-04 / CR-06), after which readiness facts upgrade from "not recorded".
- Verified role gates for limit build, EOD FX and CAD deviation approval, after which the matching CONVENTION owners become enforced rules.
- UI follow-ups:
  - the Cockpit hosts `DecisionBrief` (optional unit);
  - the `facilityRef` case context;
  - `routeFor("Application")` → active hub;
  - in-body Deal fields (sweep C2 WARN list).

## 14. Owner questions (only what the build cannot settle)

1. **Out-of-scope stage detail.** The build defaults to status-only for stages whose screens the viewer's scope excludes (e.g. RM on Release / Monitoring). Should everyone see the full facts instead? GETs are not a server boundary, so this is a disclosure choice.
2. **A holder without the screen.** credit.officer holds DISBURSEMENT_AUTHORIZE and CREDIT_OPS holds DISBURSEMENT_REQUEST, but neither role's scope includes Disbursement · CPs. Should `disbursement` be added to their ROLE_WORKSPACE `items`? This is master data, not code. Until then the Next action says "You hold the authority; your workspace scope does not include Disbursement · CPs".
3. **Rename "My Workspace" → "My work"** (the prototype label: one registry line plus a copy sweep)?
4. **Demo and pitch assets.** demo.user and CRO now land on My Workspace in case mode. Should the demo assets be re-shot in case mode, or should the module-mode set stay (reproducible with `?nav=modules`)?
5. **Backend follow-up round.** Should the CaseView + CAD-by-application + WorkItem SLA / escalation round be scheduled next? It turns the remaining NOT STATED facts into records.

## 15. Planner corrections (verified at 374ef8e; these override the text above)

Every judge correction has been applied in place. The table shows where:

| Correction | Where |
|---|---|
| hub `S()` group as a literal | §3 |
| CAD IN_PROGRESS | §5.3, §5.4, §7.1 #20-21 |
| counterparty framing rule (replaces the locked bar) | §2.3, §6.1 |
| YOU_SCOPE stance + owner decision | §7.2, §14 Q2 |
| dependency-free selftests | §5.1, §11 |
| `routedBy` unconditional | §5.3, §7.1 #16 |
| per-deal `listExceptions` | §5.2 #13 |
| collections roles default to case | §2.1, §4 |
| always-mounted wrapper | §2.3 |
| envelope is an extra read; one book-wide `cad-inbox` key | §5.2 |
| information widening (status-only default) | §4, §14 Q1 |
| prototype-faithful corrections (facility add has no role gate, CAD_ITEM_UPDATE soft gate, convention lanes, `cadCaseId` / `pricingExceptionId`, seeded engine keys, §11 words, domain queues stay visible, framing tied to mode, the lint regex, no WorkspaceSections, no routeFor change, gate on sanction, REQUIRED_AWAITING is BLOCKED) | §3, §5, §7.1, §9 |
| primary NavLink → `kind="action"` | §6.1 |

Planner findings beyond the judge's list:

- **P1.** The MER status vocabulary is OPEN · SUBMITTED · **CLEARED** · OVERDUE · ESCALATED · WAIVED (MerItem.java:89). There is no VERIFIED.
- **P2.** Returns: `SENT_BACK` is terminal (WorkItemService.java:60) and never in the inbox. A return is the fresh open rework item with `reworkCycle ≥ 1` (:537). The graft's "WorkItems in SENT_BACK" is corrected accordingly.
- **P3.** The pricing-exception WorkItem names its authority `payload.authority` (PricingExceptionService.java:183-187). The decision and rating items use `requiredAuthority`.
- **P4.** Applications have no CANCELLED status (Enums.java:51-64). The terminal states are WITHDRAWN and DECLINED.
- **P5.** A checklist item is resolved when COMPLIED or WAIVED, and the flag is `mandatory` (ChecklistItem.java:39-42). The CAD maker is `CadCase.createdBy`.
- **P6.** `e2e_common.registry()` gets a `{hubs}` option that excludes "Case" by default. Otherwise the foundation would break ui_chains' `S.modules` (ui_chains.mjs:925-929) and force a shared edit. `login()` defaults to `?nav=modules`, so every existing browser suite is untouched by the new default.
- **P7.** The per-actor mode is **not** a session key (graft). This overrides the design's `SESSION_KEYS` addition.
- **P8.** `releasePosture`, `addedAfterSanction`, `SIMULATED_SOURCE` and `sanctionOf` live in React modules. `case-state.ts` turns them into plain facts, so `case-rules.ts` stays importable by node.
- **P9.** Label needles live in per-unit JSON files, so file ownership stays disjoint. "Fails on base" is checked mechanically (`--expect-fail`). A missing file is a failed needle, not a crash.
- **P10.** `cps.gate` returns the server's own gate (`CpGateResult.canDrawdown`, CpDtos.java:38). Quoting it as `blockedBy CP_GATE` is a stated fact, not a prediction.
- **P11.** Routed deals take stage-1 facts from `routingBasis.facilityCount`. The envelope is then read again only post-sanction, for the CP-gate facility refs. This keeps the pre-sanction case state and the header on shared keys.
- **P12.** `covenants` and `ratingReviews` are read post-sanction in the case state. The pre-sanction proposed covenants are a hub-only DecisionBrief read. Gating stays on sanction, never on release.
- **P13.** `RequireDeal` / CAD eligibility stays status-based (`isSanctionedDeal`). Under CR-01 the frame's pill and the stage-3 NOT_STATED state the contradiction. The UI does not resolve it.
