# Helix — Curated Demo Click-Through (Presenter's Script)

This is the read-along script for a **live** client walkthrough of Helix (governed AI for
wholesale credit). It assumes the demo book has been seeded, so every screen — including the
~14 advanced ones — opens on **populated** data instead of an empty state.

> **The one-line story to keep repeating:** *AI where it helps, humans where regulation
> demands, deterministic figures throughout.* Every AI output on screen is advisory and sits
> next to an authoritative figure the AI never moved.

---

## 0. Before you present (one-time setup)

```bash
mvn -DskipTests package
bash scripts/run-all.sh                 # health-gated on :8080–8088
python3 scripts/seed_demo_data.py       # seeds the India book + advanced artifacts (~2 min)
cd frontend && npm install && npm run dev   # UI on http://localhost:5173
```

The seeder is **idempotent** — re-running skips existing obligors and prints a no-op notice for
the advanced phase. At the end of its run it prints, e.g.:

```
 seeding advanced demo artifacts on 5 showcase obligor(s):
   <Obligor A>, <Obligor B>, <Obligor C>, <Obligor D>, <Obligor E>
 ...
 advanced demo artifacts  :  (showcase obligors — advanced screens now populated)
   banking_asr              5
   cam_annexure             5
   ...
```

**Write down those five names** — this script calls them **Showcase-1 … Showcase-5**, with
**Showcase-1 = the "golden deal"** that also carries the full monitoring tail (limits, CP
drawdown, CAD, MER). They are real **already-BOOKED** India obligors from the seeded book;
every advanced artifact below is layered onto *these exact refs*, never throwaway data.

### The demo book at a glance
- **116 counterparties** across the 7-stage funnel: PROSPECT → ONBOARDED → SPREADING → RATING →
  PENDING → DECISIONED → **BOOKED** (a realistic pipeline, not just a booked book).
- All six wholesale segments, India / **IN-RBI**, INR / IND_AS, procedural CIN-shaped reg. nos.
- Booked exposures spread across **STANDARD / SMA / NPA** buckets; every credit figure
  (rating PD/LGD, RWA, RAROC, ECL) is **engine-computed** — the seeder never hardcodes a figure.

### Login personas (top-right actor picker)
Log in with the persona a given screen expects. Handy ones: **rm.user** (relationship manager),
**analyst.user** (credit analyst), **credit.officer** / **credit.committee** / **cro** (approvers),
**portfolio.manager** (monitoring), **demo.user** (sees everything). Use **demo.user** if you
want a single persona that can reach every screen: it is badged **DEMO SUPER-USER**, and its My
Workspace shows the lanes of the roles it holds. Every screen carries the **DEMO** pill in the top bar
(click it for the notice: fictional data, demo logins, the gateway's auth mode as reported; on a permissive
gateway the pill itself reads *No token required*).

### Two ways to navigate: By case (default for deal workers) and By module
- **Anyone who works a deal** — rm.user, analyst.user, credit.officer, credit.committee, credit.ops,
  cad.maker, loan.ops, treasury.ops, lie.engineer, demo.user, cro, and the collections roles — signs
  in **By case** and lands on **My Workspace**. The rail reads *+ New deal* (originating roles) *· My
  Workspace · Quick access* (up to five workbenches holding the screens that role uses daily) *· All screens*, which opens the
  screens panel: *Case* (the open deal and its five stages; with none open, the last cases opened and *Find a
  deal in the pipeline →*), then the workbenches by tier. The pin keeps the panel open.
  **portfolio.manager**, **compliance.officer**, the rule-pack signers and administrators sign in
  **By module** (Quick access, then the workbenches; a workbench's screens are a tab strip above the page).
- **Every screen path in this script** (*Workbench → Tab*) names a workbench under **All screens** (since
  2026-12-09 the screens are grouped into sixteen workbenches, not the old menu groups) and one of its tabs. By
  module, the tabs are the strip above the page; in either mode ⌘K finds *<Workbench> › <Tab>*. Or switch with the
  **By case / By module** buttons in the account menu (your initials, top right). The choice is remembered **per login**
  (not shared with the next presenter) until **Reset to my role's default**.
- **To present by module** (module navigation), open the UI with `?nav=modules`, e.g.
  `http://localhost:5173/?nav=modules` — on the Login screen it applies to whoever signs in next;
  `?nav=case` does the reverse. The parameter is removed from the address bar once applied.
- Every deep link (`#/<screen>/<deal>`) keeps its meaning in both modes; in case mode a deal screen
  simply opens inside its case.

---

## Case-mode walkthrough (By case — what a deal worker sees first)

Sign in as **demo.user** (or **credit.officer**) without `?nav=`. Use **Showcase-1** (the golden
deal) for stages 3–5 and any SPREADING-stage deal from the seeded funnel for stages 1–2.

1. **My Workspace → "What needs my attention?"** — the queue with its tabs **Needs my action ·
   Waiting on others · Blocked · All open**, each row naming its *Case* (deal + stage), *Blocked by*,
   *Next action* and *Age* ("calendar days · checked in browser; business-day SLA not stated").
   The stage tiles filter the queue; **Cases I am working** lists the deals behind it; **Returned
   for rework** and **Ageing & blockers** follow. Click a row's next action: it opens the screen
   that owns the act, **on that row's own deal**, inside its case.
2. **The case frame** (on every case screen, above the page):
   - the **case head** — counterparty, deal ref and the **case status** pill (e.g. *Sanctioned ·
     documentation pending*, *Facility released · not drawn*), then *Deal status (origination)*,
     proposal version, group, structure and KYC as facts on line 2; **Customer-360**, the case-wide links
     **Deal file · Workflow & SLA · Notings** (on every stage) and **Switch deal** (the only deal picker in a
     case);
   - the **case facts** cards — *Existing → proposed*, *Current owner · task*, *Rating · validity*;
   - the **stage bar** — *1 Request & structure · 2 Evidence & appraisal · 3 Review & sanction ·
     4 Documentation & release · 5 Monitoring*, each with its status (DONE, IN PROGRESS, BLOCKED,
     SANCTIONED, NOT STARTED, NOT STATED …) read from the records;
   - the **Next action** strip — who acts next and what it records. *Talking point:* it is badged
     **RULE-DERIVED · NOT A RECORD**; it never acts. Its one button opens the owning screen, where the
     human gate and the server decide. A role the server does not gate reads *(by convention; the
     server does not gate this role)*.
   - the **stage summary strip** — one line above the page title: the stage's **Status** beside **Case
     readiness** (four ticks: *Request definition · Financial verification · Sanction · Facility release*,
     each opening its facts and sources);
   - the **stage tabs** on the page title's row — the stage's screens the viewer may open, grouped by
     workbench (each group named when the stage has two), *More (n)* for the rest of each group. *Borrower*,
     *Collateral*, *Source feeds*, *Limits tree* and *Customer-360* are Counterparty & Group 360 screens shown
     in their stage.
3. **Stage summaries** (since 2026-12-09 there are no stage hub pages). Click a stage on the stepper, or in
   the screens panel: it opens the stage's landing — *Deal Structuring · Document Intelligence · Decision
   Cockpit · CAD Checklist · Covenants*. Click **Stage summary** on the strip: four figures (each opens its
   screen) and **Show the full … record**, which holds the summary below.
   - **Request & structure** — *Request definition*, *Proposed total and structure*, *Security offered*,
     *Counterparty* ("KYC is not a routing precondition in this deployment").
   - **Evidence & appraisal** — *Documents and spread*, *Rating* (grade of record vs model grade),
     *Capital and pricing of record* (MEETS_HURDLE / BELOW_HURDLE), *What routing requires*.
   - **Review & sanction** — the **Decision brief** comes before the memo: *What changed*, *Key risks*,
     *Deviations*, *Conditions*, the **Routing record** (authority, decision mode, quorum, DoA pack and
     rule, routed exposure) and the *Memo* links.
   - **Documentation & release** — **Sanction to draw**: *Sanctioned · Documentation complete ·
     Security perfection · Release recorded · Available to draw · CP gate · First drawdown* on
     separate lines. *Talking point:* sanction, documentation complete, release recorded, available
     to draw and drawn are five different facts, and the screen never merges them.
   - **Monitoring** — *Obligations*: covenants of record and their tests, MER items, conditions of
     sanction, collections, rating reviews, early-warning signals.
4. **Scope is honest.** Sign in as **rm.user** and open Showcase-1. rm.user can open none of the
   *Documentation & release* screens, so that stage on the stepper (hover it) and the *Facility release*
   readiness row show the status, not the details — "Details are on …, outside your workspace scope". As
   **treasury.ops** on a sanctioned deal with no CAD case the next action reads "You hold the
   authority …; your workspace scope does not include CAD Checklist".
5. **Nothing is lost.** Open **All screens**: every workbench the viewer can open is there, by tier, and
   any screen opened from it that belongs to a stage opens inside the case.
6. **A case opens where its work is.** From **Deal Pipeline**, click a sanctioned deal: the case opens
   on its active stage (e.g. *Documentation & release*, on the CAD Checklist or the screen its next action
   names), not on a generic workspace, and **Back** returns to the pipeline. Close it with **×** in the
   screens panel's *Case* section; it is then listed under *Recent*.

*Verified, read-only, by* `node frontend/e2e/case_nav.mjs` (every stage status, pill, readiness row and
next action against the suite's own re-derivation from the records, per persona), `node frontend/e2e/ui_chains.mjs --nav=case`
and `node frontend/e2e/case_header.mjs --nav=case,modules`.

---

## The 10 client capabilities

Each capability below gives the **screen path** (*Workbench → Tab*, under **All screens** or ⌘K), **what to click**,
**what the client sees**, and **what seeded data backs it**.

---

### 1. Customer Onboarding & Auto Data Fetch

- **Screen:** *Counterparty & Group 360 → Counterparties* (then *→ Borrower Groups*).
- **Click:** Open the counterparties list; pick **Showcase-1**. Show the KYC status, CDD tier and
  dispositioned screening hits. Then open the **Auto Data Fetch** panel on the obligor and show
  the **credit-bureau** and **CRM** cards.
- **Client sees:** A fully onboarded obligor with KYC verified and screening hits dispositioned
  by a named human; a **CIBIL-style bureau score** and a **CRM relationship profile** that were
  *pulled* into Helix, each stamped **advisory INPUT** with source-system provenance (vendor
  marked *simulated* — no external system is called in the demo).
- **Backed by:** onboarding + screening + KYC for every obligor; **bureau + CRM pulls** seeded on
  two showcase obligors (`ingest/bureau/pull`, `ingest/crm/pull`); one **Borrower Group** with
  2–3 tagged members.

### 2. Configurable Workflow & Delegation

- **Screen:** *My Workspace → My Workspace* (Role Dashboard), plus *Pipeline & RM Book → Workflow & SLA*
  (the Workflow Tracker), *Portfolio Analytics & MIS → Turnaround (TAT) Reports*, and *Credit Policy & Rules
  Studio → Master Data*.
- **Click:** Log in as **rm.user** (then **analyst.user**) and open **My Workspace** → *My Tasks*.
  Then open *Master Data* and filter to **ASSIGNMENT_POOL** and **OOO_CALENDAR** to show routing
  is **config-as-data**, not code.
- **Client sees:** Each demo login lands on a populated **My Tasks** inbox — a mix of
  round-robin auto-assigned reviews and directly-assigned work items on real deals, plus
  OPEN queue tasks. The **delegation** story: a pool member is Out-of-Office (`vacation.rm`) so
  their tasks route to their **delegate (rm.user)** automatically. Round-robin, queues, OOO
  skip + delegate — all driven by editable master rows.
- **Backed by:** 3 **ASSIGNMENT_POOL** masters (2 round-robin, 1 manual queue), 1 **OOO_CALENDAR**
  delegate entry, and a handful of **WorkItems** assigned to the demo login identities
  (rm.user / analyst.user / credit.head) — never to seed bots.

### 3. Intelligent Document Capture

- **Screen:** *Evidence & Financials → Document Intelligence*.
- **Click:** Select **Showcase-1** (or -2/-3). Show the **extraction** with suggested fields, per-field
  **confidence** and the page or line each was read from, then the flow badge: **PARSER EXTRACTS →
  HUMAN CONFIRMS** on the shipped no-model default, **MODEL-ENHANCED EXTRACTION** when a provider
  answered that run.
- **Client sees:** The document-intelligence surface pre-populated with a **SUGGESTED**
  extraction from an uploaded financial statement — advisory, confidence-scored, and **gated on a
  human confirm** before anything is trusted. It never auto-writes a figure. A document with no
  text yields a **SYNTHETIC** placeholder marked **NO SOURCE TEXT** (no values, no confidence), which
  drafts no spread.
- **Backed by:** a document + **doc-intel extraction** seeded on 2–3 showcase deals.

### 4. Integration Hub

- **Screen:** *Portfolio Analytics & MIS → Downstream Exports* (outbound) and the *Auto Data Fetch*
  panel from capability 1 (inbound).
- **Click:** Open **Downstream Exports** and show the batches for **ERM**, **Finance-GL**, **CPR**
  and **CRILC**. Re-run one to show it returns the **same batch** (idempotent per as-of day).
- **Client sees:** Symmetric integration — canonical **inbound** connectors (bureau/CRM) and
  canonical **outbound** feeds to risk (ERM), finance (GL provisioning), portfolio (CPR) and the
  RBI regulatory feed (CRILC), each a typed, versioned, idempotent envelope.
- **Backed by:** one export batch generated per feed after exposures + ECL are booked; bureau/CRM
  pulls from capability 1.

### 5. AI-Powered Financial Spreading

- **Screen:** *Evidence & Financials → Financial Spreading* (and *→ Account Statement Review*).
- **Click:** Open **Financial Spreading** for **Showcase-1**; show the two-period **IND_AS / INR**
  spread with **cell-level provenance** (source document / page) and the engine-computed
  **ratios and trends**. Then open **Account Statement Review** to show the account-conduct review.
- **Client sees:** Financials captured with provenance and turned into deterministic ratios,
  leverage, coverage and DSCR — plus an **Account Statement Review** whose conduct metrics (average balance,
  utilisation, cheque returns) are hand-computable, with an **advisory AI summary** that leaves
  every metric byte-identical and a human **CONFIRMED** sign-off.
- **Backed by:** confirmed spreads on every obligor from the SPREADING stage upward; a **Banking
  ASR** (computed → AI-summarised → confirmed) on each of the 5 showcase obligors.

### 6. Security / Compliance / Audit

- **Screen:** *Audit & Data Protection → Audit Trail*, *AI Governance & Telemetry → AI Governance*, and
  *Decision & Committee → Conflict of Interest*.
- **Click:** In **Audit Trail**, filter by **actorType = AI**, then **HUMAN**, then **SYSTEM**.
  In **AI Governance**, show the capability toggles. In **Conflict of Interest**, show the
  attestation on **Showcase-1**.
- **Client sees:** Every write is attributed to a named actor with an actorType. The **AI** filter
  lights up with rows from RAG scoring, macro overlays, doc-intel, commentary and the ASR summary
  — provably advisory. **HUMAN** rows show maker-checker / SoD gates (reviewer ≠ author,
  L1 ≠ L2, approver ≠ raiser). A **COI attestation** demonstrates the recuse/declare control.
- **Backed by:** append-only audit across services; the AI-capability calls in capability 7–8
  stamp `audit.ai`; a **DECLARED_MANAGED COI** attestation.

### 7. GenAI Borrower Summarization

- **Screen:** *CAM Authoring Studio → Proposal Commentary* and *→ Credit Proposal*; *Counterparty & Group
  360 → Global Cash-flow* and *→ Borrower Groups* → group decisioning.
- **Click:** Open **AI Commentary** for **Showcase-1** and show the drafted *financial commentary*
  section with the **AI drafts → human reviews/confirms** gate. Open **Credit Proposal** to show
  the generated proposal. Then open **Global Cash-flow** for the borrower group and the
  **combined group proposal**.
- **Client sees:** GenAI drafts the narrative — commentary, the credit proposal, and a
  relationship-level combined proposal — all **grounded** in the deal's real figures, all
  **advisory** and **human-gated**. The deterministic figures are quoted verbatim; the AI writes
  the prose, not the numbers.
- **Backed by:** a generated **Credit Proposal** + a drafted **Commentary** section on 2–3
  showcase deals; a **Borrower Group** with **Global Cash-flow** consolidation, **group
  insights** and a **combined proposal**.

### 8. Explainable AI

- **Screen:** *Risk, Rating & Pricing → Risk Lab* (the signature screen).
- **Click:** Open **Risk Lab** for **Showcase-1**. Show the **GovSplit**: on the left the AI
  **ADVISORY** statistical **RAG band** with its factor **breakdown**; on the right the
  **AUTHORITATIVE grade** carrying the green **● UNCHANGED** tag. Run/inspect the **macro-impact**
  scenario (adverse → PD pressure, notch estimate) and the resolved **scoring model**.
- **Client sees:** The explainability centrepiece — an AI risk signal that *explains itself*
  (factor contributions, macro sensitivity, model answers) sitting **beside** the source-of-record
  grade it is provably **not allowed to move**. This is the visual proof of the governance thesis.
- **Backed by:** an **advisory RAG assessment**, a **macro-impact scenario**, and a
  **resolved + auto-answered scoring model** on 2–3 showcase deals (all advisory; the authoritative
  rating is byte-identical before/after).

### 9. Approver Decision Cockpit

- **Screen:** *Decision & Committee* (Committee Room, Notings), *CAM Authoring Studio* (CAM Annexures),
  *Risk, Rating & Pricing* (Risk Notes), *Docs, CAD & Release* (CAD Checklist, Security Perfection (MOE),
  Disbursement & CPs), *Covenants & Monitoring* (Deferrals & Conditions (MER), Visits & Monitoring Reports,
  Escrow Monitoring, Exceptions & Reminders) and *Pipeline & RM Book* (Supply-Chain Finance, In-Principle Notes).
- **Click:** Walk the approver's world:
  - *Deal Pipeline* / *Committee Room* — the **DECISIONED** cohort shows a mix of APPROVE / CONDITIONAL /
    REFER / DECLINE outcomes with named-human decisions. A committee tier takes **two distinct
    members** (the router cannot vote), and the routing record names the decision mode, the DoA
    pack and rule, and the routed exposure (a decision routed before that record existed says
    *not recorded*).
  - *Risk Notes*, *CAM Annexures*, *Notings* — governed records driven to **APPROVED** on each
    showcase obligor (DRAFT → SUBMITTED → REVIEWED → APPROVED, SoD at each gate).
  - *Supply-Chain Finance* — an approved anchor programme with eligible/ineligible spokes.
  - *In-Principle Notes* — an approved in-principle note.
  - *Security Perfection (MOE)* — a security-perfection case driven to **COMPLETED** through role-gated steps.
  - *CAD Checklist* + *Disbursement & CPs* — the golden deal's CAD case (with a 2-level
    waiver), CP register cleared, and a **drawdown released** by three distinct humans.
  - *Deferrals & Conditions (MER)*, *Visits & Monitoring Reports*, *Escrow Monitoring*, *Exceptions & Reminders* — a materialised MER
    register, approved call memos, an escrow budget-vs-actual RAG, and an open exception/tickler.
- **Client sees:** A complete approver cockpit where nothing dead-ends on an empty state — every
  governed artifact is mid-flight or approved, with SoD, DoA routing and maker-checker visible.
- **Backed by:** Risk Note / CAM Annexure / Monitoring Artifact / Noting driven to APPROVED on all
  5 showcase obligors; SCF, IP Note, MOE Perfection, Escrow, COI, Exception singletons; the golden
  deal's limits + CP drawdown + CAD + MER tail.

### 10. Demo-Ready Data

- **Screen:** *Portfolio Analytics & MIS → Portfolio Dashboard* and *→ Portfolio MIS*, and
  *Counterparty & Group 360 → Customer-360*.
- **Click:** Open the **Portfolio Dashboard** and **MIS** to show the aggregate book; open
  **Customer-360** for **Showcase-1** to show one obligor's full 360 (exposure, rating, artifacts).
- **Client sees:** A believable, fully-populated India wholesale book — 100+ obligors across every
  stage, booked exposures across STANDARD/SMA/NPA, RWA / ECL / RAROC aggregates, segment and grade
  distributions — so every downstream screen has real data behind it.
- **Backed by:** the full seeded funnel (116 counterparties) plus the advanced-artifact phase that
  makes the ~14 advanced screens open populated.

---

## Suggested 5-minute happy path

The order follows the lifecycle, as in `DEMO-MANUAL.md` §3: onboard the borrower, run its due
diligence, open the application, then extract and spread its documents.

1. **Portfolio Dashboard** — "here's a real book" (cap. 10).
2. **Counterparties → Showcase-1 → Auto Data Fetch** — onboarding + bureau/CRM pull (cap. 1, 4-in).
3. **Counterparties → KYC / screening**, then **Borrower Groups** — due diligence and the group
   suggestion a human tags (cap. 1).
4. **Deal Pipeline → Showcase-1's application** — the case the documents attach to (By module: the Deal Workspace).
5. **Document Intelligence** (and FinExtract on Financial Spreading) — the extraction a human confirms (cap. 3).
6. **Financial Spreading** + **Account Statement Review** — provenance + deterministic ratios (cap. 5).
7. **Risk Lab** — the AI-ADVISORY ↔ AUTHORITATIVE-UNCHANGED split (cap. 8). *This is the money shot.*
8. **Proposal Commentary → Credit Proposal** — GenAI writes the prose, not the numbers (cap. 7).
9. **My Workspace** (as rm.user) → **Workflow Tracker** — tasks + delegation (cap. 2). The engine
   view is not yet driven by domain events, so the Deal Workspace shows no engine stage or SLA.
10. **Committee Room / CAD / Disbursement / Monitoring** — the approver cockpit (cap. 9).
11. **Downstream Exports** — ERM / Finance-GL / CPR / CRILC feeds (cap. 4-out).
12. **Audit Trail** (filter AI vs HUMAN vs SYSTEM) — the governance proof (cap. 6).

## Talking points that always land
- On **Risk Lab**: *"The AI has an opinion. It is not allowed to change the grade. Watch the
  `● UNCHANGED` tag — the e2e suite asserts this figure is byte-identical before and after the AI
  runs."*
- On any **suggest → confirm** screen: *"The engine or a model drafts — the badge says which — a
  named human confirms, and only then does it lock. Segregation of duties is enforced server-side — the drafter cannot confirm their own work."*
- On **Master Data / Rule Packs**: *"A new jurisdiction or a new routing rule is overlay data, not
  a code change. Everything you see routing, checking and computing is config we can edit live."*
- On **Audit Trail**: *"Every row has an actor and an actorType. Filter to AI and you can see
  exactly where the AI touched the file — and prove it never touched a figure."*
