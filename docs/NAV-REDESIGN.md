# Navigation and screen-flow redesign — a functional critique and the target

> **Superseded in part (2026-12-09) by the consolidated workbenches** (`docs/WORKBENCH-IA-PLAN.md`; UI-CONTRACT §12,
> §12.1). Two things changed:
>
> - **The index is no longer the nine display groups of §2.2.** All screens lists sixteen workbenches in five tiers.
>   Each workbench is a set of these screens shown as tabs, and in module mode a tab strip sits above the page. A tab
>   the reader cannot open is absent. Quick access now lists the workbenches of the role's daily screens.
> - **The five stage hub pages of §2.6 are retired.** A stage is its workbenches' tabs. Its status, readiness, tiles
>   and full record are the stage summary strip, above the page title on every framed screen of that stage. An old
>   `#/stage-*` link redirects to the stage's landing tab. `ctx.openCase` lands on that landing, or on the tab the
>   next action names. The case band's **Full case file →** became three case-wide links: **Deal file**,
>   **Workflow & SLA** and **Notings**.
>
> The rail, the screens panel, the slim topbar, the account menu, the labels of §2.2 (still the screens' names and
> page titles), the scope corrections, §2.4 and §2.7 stand. The text below is the redesign as built before then, with
> a dated note in italics wherever it no longer holds.

A wholesale-credit functional review of the left menu and the main screen flows. It was done by signing in as eight
personas (demo super-user in both modes, RM, analyst, credit officer, CAD ops, credit ops, portfolio manager,
compliance, CRO) on a populated book (713 deals), capturing each sidebar and each landing, and walking the flows that
person does every day. Route keys and URLs are unchanged by this redesign; what changes is what the menu offers, what it
is called, and where a click lands.

## 1. What a credit user actually meets today

| # | Finding | Evidence | Why it hurts |
|---|---|---|---|
| 1 | **The menu is the whole product, unsorted for the person.** 78 entries (5 stages, 73 modules in 11 groups) for the demo user and the CRO; 24–51 for the line roles. Nothing is promoted for the role: an RM's Pipeline and Counterparties sit inside "All modules ▸ Originate" at the same weight as Syndication IM and Banking ASR. | sidebar captures, every persona | A user scans 20–80 labels to find the two screens they use every day. |
| 2 | **Case mode lands with everything expanded.** On My Workspace (the landing) the "All modules" tree auto-expands, so the "simple" case-led sidebar actually shows My Workspace, five stages and the full module tree. My Workspace appears twice. | demo / RM / credit officer landings | The case-led promise (a short, purposeful menu) is broken on the very first screen. |
| 3 | **Dead links with no case open.** "Case · No deal open" lists the five stages; each opens a hub that only says "pick a deal". | RM / credit officer landings | Five of the first eight menu entries lead nowhere until a deal is chosen, and the menu does not offer the deals. |
| 4 | **No primary action.** There is no "New deal" anywhere in the menu; it lives on the Deals page, two levels down. | all case-mode landings | Starting work, the most common RM act, is hidden. |
| 5 | **Picking a deal lands on the wrong screen.** A Deals row (or a new deal) always opens the Deal Workspace module, even in case mode, instead of the case at its active stage. An approver opening a deal awaiting decision lands on a module list, not on Review & sanction. | Deals → row click | The case navigator's main idea — open a case where its work is — is bypassed by the main entry point. |
| 6 | **Stray single items in irrelevant groups.** A portfolio manager and a compliance officer see "Originate ▸ Deal Workspace" and "Decide ▸ Proposal Commentary": two screens that are always in scope surfacing in otherwise empty groups. | portfolio / compliance sidebars | Groups that are not the person's job, each holding one odd item. |
| 7 | **Jargon and punctuation labels.** Banking ASR, IP Notes, MOE Perfection, Monitoring · MER, SRM · Renewals, TAT · Operations Reports, Country ICR Review, Delegation · Casework, Exceptions · Ticklers, Doc Generation / Doc Versions, RAROC Cases, Book MIS. | registry | Acronyms a new analyst cannot decode; the "·" style reads like a breadcrumb. |
| 8 | **Too many groups for the lifecycle.** Eleven groups, including a two-item "Limits" and a three-item "Workflow", split work that belongs together (limit set-up is post-sanction operations; TAT is a report). | registry | More headings than decisions; related screens are far apart. |
| 9 | **Developer caveats on the landing.** My Workspace tells business users that "Field-level visibility per role … the screens do not apply it yet, and server enforcement is not yet wired" and that "who may act is a hint, like a gate's pre-check". | RM / credit officer landings | Implementation notes read as product defects to the people the product is for. |
| 10 | **Raw codes in the pipeline.** The Deals list shows `TERM_LOAN`, and its only row action is a repeated "Customer-360" link. | Deals | The pipeline reads like a database table, not a credit pipeline. |

Kept on purpose: the case frame (head, stage bar, next action, tabs), the provenance shown on each output and
the honest NOT STATED states. (The governance chips and the promise strip were kept in the first pass; §2.4 retires
them.)

## 2. The target

### 2.1 Sidebar (both modes)

```
Helix
[ + New deal ]                         ← holders of an originating role (RM, RM_HEAD, ANALYST, CREDIT_OPS)
My Workspace
QUICK ACCESS                           ← up to five daily screens for the roles the person holds
  Deal Pipeline · Counterparties …
CASE                                   ← case mode
  Counterparty name           ×        ← the open case; × closes it
  HLX-2026-… · stage 1–5 with status
  (no case open → "No case open", the last 3 cases opened, and "Find a deal in the pipeline →")
ALL SCREENS ▸                          ← collapsed; reveals itself only while the open screen lives there
  Overview · Counterparties · Origination · Credit Analysis · Credit Decision ·
  Documentation & Disbursement · Monitoring · Reports & Operations · Administration
Navigation: By case · By module
```

*Since 2026-12-09 the index lists workbenches by tier (Personal & Pipeline · Entity Hub · Deal Stages · Book &
Research · Administration), not these nine groups, and Quick access lists workbenches (UI-CONTRACT §12).*

**Quick access** is built from the held roles in landing precedence (the role that decides the landing leads); each
role contributes its own desk, then its lane's shortcuts; the list is filtered by `canOpen` exactly like the tree and
capped at five, so a shortcut never widens scope.

| Lane / role | Quick access (before the canOpen filter) |
|---|---|
| Relationship (RM, RM head) | Deal Pipeline, Counterparties |
| Credit (credit officer / head / committee / ops, legal) | Deal Pipeline, Notings |
| Risk (analyst) | Deal Pipeline |
| CAD & operations (CAD, loan / treasury ops, LIE) | Deal Pipeline, CAD Checklist, Limits |
| Portfolio (portfolio, collections, compliance) | Portfolio Dashboard, Exposures, Exceptions & Reminders, Portfolio MIS |
| Administration | Master Data, Jurisdictions & Rule Packs, Audit Trail |
| Own desks, ahead of the lane's | Compliance: Audit Trail, AI Governance · LIE: Visits & Monitoring Reports, Escrow Monitoring · Loan ops: Disbursement & CPs, Drawing Power · Treasury ops: Country FI Review (ICR) · Policy approver: Rule Packs · Model risk: Rule Packs, Calibration Impact Preview · Access admin: Master Data |

What eight personas now see (live, on the populated book):

| Persona | Quick access | + New deal |
|---|---|---|
| rm.user | Deal Pipeline, Counterparties | yes |
| analyst.user | Deal Pipeline | yes |
| credit.officer / credit.committee | Deal Pipeline, Notings | — |
| cad.maker | Deal Pipeline, CAD Checklist, Limits | — |
| loan.ops | Disbursement & CPs, Drawing Power, Limits | — |
| compliance.officer | Audit Trail, AI Governance, Portfolio Dashboard, Exposures, Exceptions & Reminders | — |
| portfolio.manager | Portfolio Dashboard, Exposures, Exceptions & Reminders, Portfolio MIS | — |
| demo.user | Deal Pipeline, Notings, Counterparties, CAD Checklist, Limits | yes |

*Since 2026-12-09 each screen above shows as its workbench, deduplicated, and the cap of five applies after that
(rm.user: Pipeline & RM Book, Counterparty & Group 360). A workbench opens at the tab last used there, else at the
role's own screen.*

**The Case section with no case open** names the way to a case: up to three recent cases (each opens at its active
stage) and **Find a deal in the pipeline →** — or, for a viewer whose scope does not hold the pipeline, **Pick a
deal →** to the Deal file (the Request hub until 2026-12-09), whose header carries the deal picker. Never a link the
shell would bounce.

**All screens** is the rail's last item (§2.5): it opens the screens panel beside the rail, closed by default; the item
is marked current while the open screen lives only in the index (not My Workspace, a Quick access workbench or a
framed case screen), so the rail always says where you are without the panel opening by itself.

In module mode the groups start collapsed except Overview and the one holding the open screen (a group the person
opened or closed keeps that choice), so the tree reads as nine headings, not 73 links. *Since 2026-12-09 these are
the five workbench tiers: Personal & Pipeline and the tier holding the open screen's workbench start expanded.*

### 2.2 Groups and names (the "All screens" index; registry `group` + `label`)

*Since 2026-12-09 these groups are the registry's display groups only: they order the Deal Workspace's "Modules for
this deal" row. The index lists the workbenches (UI-CONTRACT §12). The names and the scope corrections below
stand.*

| Group | Screens (renamed ones in bold) |
|---|---|
| Overview | My Workspace, Portfolio Dashboard, Deal Workspace, Credit Intel, **Queues & Delegation** |
| Counterparties | Counterparties, Borrower Groups, Client Planning, Source Feeds, **In-Principle Notes** |
| Origination | **Deal Pipeline**, Deal Structuring, Collateral Journey, Supply-Chain Finance, Syndication, Syndication IM |
| Credit Analysis | Financial Spreading, Document Intelligence, **Account Statement Review**, Risk Lab, Rating Questionnaire, Rating Modifiers, Projections, Pricing Lab, **RAROC Calculator**, Risk Notes |
| Credit Decision | Decision Cockpit, Committee Room, Credit Proposal, Proposal Commentary, CAM Annexures, Conflict of Interest, Document Compare, Notings |
| Documentation & Disbursement | **CAD Checklist**, **Document Generation**, **Document Versions**, Document Execution, **Security Perfection (MOE)**, **Disbursement & CPs**, Drawing Power, Limits, **Country FI Review (ICR)** |
| Monitoring | Covenants, **Deferrals & Conditions (MER)**, **Exceptions & Reminders**, **Reviews & Renewals (SRM)**, **Visits & Monitoring Reports**, Escrow Monitoring, Customer-360, Exposures, Global Cash-flow |
| Reports & Operations | **Portfolio MIS**, Ad-hoc Reports, Rating Transitions, Company Rating, RAROC Roll-ups, **Turnaround (TAT) Reports**, Workflow Tracker, Downstream Exports |
| Administration | Jurisdictions & Rule Packs, Calibration Impact Preview, Master Data, Borrower Profile Policy, Model Builder, Formula Builder, Approval Rules, AI Governance, LLM Configuration, LLM Usage, Integration Hub, Notifications, Audit Trail |

Role scope is unchanged except three stated corrections (owner defaults, reversible; each is a delta in
`frontend/e2e/fixtures/nav-baseline.json`):

1. **Proposal Commentary** moves from the always-in-scope set to the credit roles' scope (Assess & Decide), with the RM
   and RM head keeping it as an item. A portfolio, compliance, loan / treasury ops or LIE identity no longer sees a
   lone "Proposal Commentary".
2. **The Deal Pipeline** joins the CREDIT_OFFICER, CREDIT_COMMITTEE, CAD_OPS and LEGAL scopes. Before, a credit officer
   had no list of cases at all: the pipeline is how a case worker finds a case. It is a read; originating stays refused
   to these roles by the server (ProtectedAction.ORIGINATE), and on the pipeline **+ New deal** is a gate that says why
   (Quick create is not offered to them).
3. **Counterparties** joins the COMPLIANCE scope (and leads its quick access): screening dispositions and the CDD / KYC
   sign-off are compliance's own acts — creator ≠ signer is enforced server-side — and they live on that screen.

### 2.3 Flows

* **Open a case where its work is.** In case mode, a Deals row, a new deal, a quick-created deal and a recent case go
  through `ctx.openCase`, which opens the case at its ACTIVE stage hub — read from the case state (the case rules),
  never guessed from the deal status. The shell opens the Request hub, waits for the case state to settle, then jumps
  with a history REPLACE, so Back returns to the list. If the person moves on first (another screen, deal or stage),
  the jump is dropped. Module mode keeps the Deal Workspace. *Since 2026-12-09 it lands on the active stage's
  landing tab, or on the tab its next action names there; until the case state loads, on the first stage's entry.*
* **Pipeline reads as a pipeline.** Facility types show the bank's CODE_VALUE label (`TERM_LOAN` → its label; a code
  the list does not hold is humanised); the code stays the sort and CSV value. The row opens the case.
* **Close a case.** The × on the case head in the sidebar returns a deal screen to My Workspace with no case open; the
  case is then under Recent.
* **No developer caveats on the landing.** The "who may act is a hint" note is gone from My Workspace, and the
  FIELD_ACCESS configuration-only statement moved to where it is configured — the FIELD_ACCESS type on Master Data —
  so the honest statement stays, for the person it concerns.

### 2.4 No product slogans in the chrome

The application runs inside a bank; it is not a pitch. A bank user does not need the product's promise on every
screen, so the shell drops it:

* **Topbar**: no AI · ADVISORY / HUMAN-GATED / DETERMINISTIC FIGURES triad. What remains is search, the active-deal
  chip, the DEMO pill, the RBAC posture chip (only while the posture is fail-open — the shipped, fail-closed posture is
  the normal state and needs no chip), Credit Intel, notifications and the account menu (§2.5).
* **Under the topbar**: no "AI where it helps · Humans where regulation demands · Deterministic figures throughout"
  strip, and no banner at all: the DEMO ENVIRONMENT notice is a pill in the topbar (§2.5); under the bank's identity
  provider it renders nothing.
* **Sidebar and sign-in**: no "Governed AI for Wholesale Credit" tagline.
* **Page headers**: no AI / HUMAN / DETERMINISTIC lane chips under the title (the lanes stay as `data-lanes` on the
  header); the one page-level AI state shown is "AI suggestions off" when governance has switched the capability
  off. Risk Lab, Pricing Lab and the Decision Cockpit lose their dark banner header.

What stays is the governance a user acts on, where it applies: an AI-drafted output says so (ProvenanceBadge /
GovFlow), an authoritative figure an overlay left alone is tagged UNCHANGED / PRESERVED, and every human gate shows
its reason before the click.

### 2.5 The shell: a rail, a screens panel and a slim topbar

```
┌────┬──────────────────────────────────────────────────────────────────────────────────────────────┐
│ H  │ [⌕ Search screens, counterparties, deals…  ⌘K] (deal chip)   DEMO|No token required  ✦ Credit Intel  🔔  (CO) credit.officer ▾ │
│ +  ├──────────────────────────────────────────────────────────────────────────────────────────────┤
│New │  the page (a framed case: the case band §2.6, then the page)                                  │
│ ⌂  │                                                                                              │
│ My │                                                                                              │
│ …  │                                                                                              │
│ ▦  │                                                                                              │
│All │                                                                                              │
└────┴──────────────────────────────────────────────────────────────────────────────────────────────┘
```

* **The rail** (80 px, both modes): + New deal (originating roles), My Workspace, the held roles' Quick access (§2.1)
  as icon-over-label items, and at the foot **All screens**. A rail item is an ordinary nav item outside every
  `.nav-group`, so the module index stays exactly the role's module list.
* **The screens panel** opens from All screens beside the rail: the Case section (case mode) and the full module tree
  (the workbench index since 2026-12-09).
  It is a flyout — it closes on a choice, Escape or a click outside — unless the person pins it open
  (`helix.nav.panelPinned`, a per-viewer convenience); pinned, it sits beside the page in both modes, which is the old
  sidebar for anyone who wants it. On a phone the drawer holds the rail and the panel side by side.
* **No breadcrumb.** The page title names the screen, the stepper names the stage, and the browser tab names the
  screen too (`document.title` = `<label> · Helix`, through the nomenclature) — the screen-identity check of the
  browser suites reads it.
* **The DEMO pill** replaces the yellow strip. Its gateway warning is never only behind the click: while the gateway
  does not require a token (PERMISSIVE), cannot be read, or names an identity provider it does not confirm, the pill
  says so in words (No token required · Auth mode unread · IdP not confirmed); the full notice opens on a click. It
  renders nothing under the bank's enforced identity provider (unchanged rule).
* **The account menu** (the avatar): who is signed in and their roles, the navigation mode (By case / By module, and
  Reset to my role's default while an explicit choice is stored) and Logout.
* **Credit Intel** is a topbar control (the dock renders its launcher into the bar and drops from it); the floating
  corner button remains only where no bar exists (a test harness).

### 2.6 A case screen reads in three lines

*Since 2026-12-09 there are no hub pages. The tiles, the status | readiness strip and the full-record fold below are
the **stage summary strip**, above the page title on every framed screen of the stage. It is collapsed by default to
the status | readiness line, and **Stage summary** opens the tiles and the fold. The stage tabs are grouped by
workbench and there is no Overview tab. **Full case file** became the case-wide links **Deal file · Workflow & SLA ·
Notings**. The layout file `pages/hub-layout.tsx` now renders the strip.*

```
Kestrel Auto Forgings Pvt Ltd  (Drawn · monitoring)                          Full case file   Switch deal ▾
HLX-2026-X57L2W   Term loan · requested ₹150 Cr   84 months   Mid corporate   Case facts ▸
 ✓ Request & structure   ✓ Evidence & appraisal   ✓ Review & sanction   ✓ Documentation & release   ⑤ Monitoring
───────────────────────────────────────────────────────────────────────────────────────────────────────
⚑ NEXT ON THIS CASE  MER item #6 (VALUATION) is OPEN · waiting on demo.user        1 more open   Go to Monitoring →
Evidence & appraisal                                   [Overview | Financial Spreading | Risk Lab | Pricing Lab | More ▾]
[ Documents 4 ] [ Spread Confirmed ] [ Rating AA ] [ Pricing 15.0% ]
[ Status: Locked for the credit decision …        | Case readiness ✓ Request ✓ Financials ✓ Sanction ✓ Release ]
› Show the full appraisal record
```

* **The case band** (white, full width): the borrower, ONE status (the case state's pill), one line of facts quoted
  from the deal row (reference, product and requested amount, tenor, segment) — the line is the Case facts fold's
  summary, so the other facts (deal status, proposal, group, structure, KYC, Customer-360, the three fact cards) are one
  click away — and the five stages as a stepper, which is the stage navigation (the panel's stage list is the way back
  from an unframed screen).
* **The next action** is one callout on every framed screen, hubs included: the step, its stance, `N more open`, the
  rule details behind ⓘ, and its control — the step's own screen, else a link to the stage it belongs to. The hub's own
  Next-action card is retired.
* **The stage's screens** are tabs on the page's own title row (PageHeader reads them from the frame), so a framed page
  is title + tabs in one line; a hub's header carries no description line and no stage chip (the stepper says it).
* **Every hub** uses one layout (`pages/hub-layout.tsx`): four tiles quoted from the case state, each opening the
  screen that owns it; one strip with the stage's status in plain words beside the Case readiness ticks (a tick opens
  its reason; `?focus=row:<key>` opens one); the stage's full record — unchanged — behind one fold; and the
  "Derived from" line. Locks are quoted from origination's own verdict (the case view's structure / financials lock).

| Stage | Tiles |
|---|---|
| Request & structure | Facilities · Proposed total · Security · KYC |
| Evidence & appraisal | Documents · Spread · Rating · Pricing |
| Review & sanction | Decision · Grade · Conditions · Covenants |
| Documentation & release | Documentation · Limits · CP gate · Drawn (one currency only; never added across currencies) |
| Monitoring | Covenants · MER items · Rating reviews · Collections |

At 1460 × 950 every hub of the demo case fits on one screen (it scrolled to 2,200–2,800 px before).

### 2.7 Every other screen: clean surfaces, the summary first, the rest folded

* **One tile style** (styles.css "Clean surfaces"): a white tile, the figure in the sans face, the tone as a thin top
  rule; the figure itself turns amber / red only for a warning or a breach. No tinted fill, no monospace figures.
* **No box in a box.** A card is a surface (no hover shadow); a panel inside a card is a white section with a hairline.
* **The summary first.** A module screen opens with what the person acts on — its headline figures as one row of
  tiles, then its working section (the form, the table, the gate) — and folds the rest behind `Fold` ("Show …",
  closed by default, kept in the DOM, opened by a `?focus=` deep link to something inside). Nothing is removed:
  history, method notes, explanations and supporting tables move into folds; duplicated captions go.

The 25 longest screens, at 1460 × 950 on the demo book (page height, everything folded that the screen folds):

| Screen | Before | After |
|---|---:|---:|
| Deal Workspace | 10,723 px | 7,614 px |
| My Workspace | 6,149 px | 2,314 px |
| Portfolio Dashboard | 4,196 px | 3,011 px |
| Financial Spreading | 5,616 px | 3,888 px |
| Pricing Lab | 2,378 px | 1,664 px |
| Company Rating | 4,094 px | 2,293 px |
| Decision Cockpit | 4,220 px | 2,552 px |
| Committee Room | 3,735 px | 2,319 px |
| Credit Proposal | 3,150 px | 1,811 px |
| Disbursement & CPs | 3,186 px | 2,042 px |
| CAD Checklist | 2,031 px | 1,396 px |
| Limits | 2,348 px | 1,812 px |
| Covenants | 2,876 px | 2,008 px |
| Source Feeds | 2,238 px | 1,478 px |
| Portfolio MIS | 2,518 px | 1,583 px |
| TAT Reports | 2,843 px | 1,521 px |
| Model Builder | 6,330 px | 5,635 px |
| Formula Builder | 3,140 px | 2,725 px |
| Approval Rules | 2,790 px | 2,441 px |
| Rule Packs | 2,310 px | 1,051 px |
| Borrower Profile Policy | 2,727 px | 2,319 px |
| Integration Hub | 3,313 px | 1,185 px |
| Workflow Tracker | 2,984 px | 1,373 px |
| LLM Usage | 2,891 px | 1,540 px |
| Audit Trail | 4,657 px | 2,514 px |
| **25 screens** | **93,443 px** | **60,089 px** (36% shorter) |

Every fold's content stays in the DOM, so every `data-*` reader, deep link and suite still reaches it; a suite that
reads a section's `innerText` opens its folds first (`openFolds`, e2e_common.mjs).

## 3. What this does not change

Route keys, URLs, deep links, role scope (apart from the two corrections above), the case frame, the case rules, the
governance chrome and every server rule. The command palette (⌘K) remains the fast path to any screen by name.

## 4. How it is verified

| Check | What it asserts |
|---|---|
| `frontend/e2e/case_nav.mjs` · personas | per persona: the All-screens tree equals the module sidebar; with no case open, "No case open" + Find a deal and no stage links; on My Workspace, the screens panel closed; with a case open, the head names it, × is offered, and the five stages are listed |
| `frontend/e2e/case_nav.mjs` · opencase | a Deal Pipeline row opens the case at the oracle's active stage, the jump replacing the history entry (home → pipeline → case), Back returns to the pipeline, × lands on My Workspace with the case under Recent, a Recent case opens at its stage; module mode opens the Deal Workspace |
| `frontend/e2e/ui_contract_sweep.mjs` · M1 / C5 | each baseline persona's module sidebar equals the baseline + its stated `add` / `remove` deltas; the case sidebar has home, All screens and a well-formed Case section on every route |
| `frontend/e2e/ui_chains.mjs` | Deals row → the deal (Deal Workspace; case mode: its stage hub, framed — since 2026-12-09 a screen of its active stage, framed) |
| `frontend/scripts/case-rules-selftest.mjs` | Quick access per role and for multi-role identities, + New deal ⇔ ProtectedAction.ORIGINATE, the two scope corrections |
| `scripts/case_nav_needles/nav_redesign.json` | 24 required needles (each absent on the base commit) and 8 banned ones — the old labels, the old row action, the caveats |
