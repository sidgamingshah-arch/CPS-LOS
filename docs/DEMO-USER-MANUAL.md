# Helix — demo user manual

**One live case, start to finish: Kestrel Auto Forgings Pvt Ltd, a ₹150 Cr term loan.**
You onboard the borrower, read its documents, spread and rate it, price it, take it to committee, document
it, release the limit, disburse the first tranche and monitor it — each step as the person who does it in
a bank.

The same manual works in two places:

| | Offline copy (`helix-demo-app.html`) | Live stack |
|---|---|---|
| What it is | The real app in one HTML file. It replays this case as it ran on a live stack. | The full platform on your machine. Everything is computed live. |
| AI | Stub AI: the built-in parsers and drafters, each labelled on screen (no model is called) | Stub AI by default; switch on a live model if you want one (§0.3) |
| Your actions | Each action in this manual works and the screens move on as they did live. Anything else says it is not part of the offline case | Everything works; nothing is scripted |
| Figures | The figures the live run produced (the same as the "Expect" lines below) | Computed by the engines. With stub AI they match the "Expect" lines exactly |

Every step was checked by running it, in both places: `docs/demo-case/manual_walkthrough.mjs` walks this
manual through the real UI (§9).

> **Navigation changed on 2026-12-09** (the consolidated workbenches, `docs/WORKBENCH-IA-PLAN.md`). The steps
> below name where each screen is now: a workbench and its tab, the stage tabs, and the stage summary line where the
> stage pages used to be. The offline copy and `manual_walkthrough.mjs` date from 2026-12-01 and have not been
> re-run since. The offline copy still shows the earlier menu groups and stage pages, and the walkthrough still
> expects a new deal to open on the old stage page. The actions and the figures are unchanged.

---

## 0. Before you start

### 0.1 Offline copy

1. Open `helix-demo-app.html` in Chrome, Edge, Firefox or Safari (a desktop browser; nothing to install,
   no internet needed).
2. The ribbon at the bottom left says **Offline copy · demo case recorded … · stub AI**. Its **restart the
   case** link takes the case back to the beginning.
3. Keep the documents to hand: they are in `docs/demo-case/documents/` and `docs/demo-case/paste/` of the
   repository (the same files the live case uses). In the offline copy the extraction you see is the one the
   live run recorded, so pick the file the step names.
4. Do the steps in order. If you try an action from a later step first, the copy tells you which step it
   belongs to.

### 0.2 Live stack

```bash
mvn -DskipTests package                       # once
bash scripts/run-all.sh                       # every service; waits until healthy
python3 scripts/seed_demo_data.py             # the demo book: 116 obligors across every stage (≈ 10 min)
cd frontend && npm install && npm run dev     # the UI on http://localhost:5173
```

To start again from a clean book: `bash scripts/stop-all.sh && rm -rf data && bash scripts/run-all.sh &&
python3 scripts/seed_demo_data.py`.

### 0.3 Stub AI or a live model

The platform ships with **stub AI** (model provider `none`): every AI-assisted step runs its built-in,
deterministic path (a parser, a template, a rules engine) and the screen labels it as such — for example
**PARSER · DETERMINISTIC** or **TEMPLATE RENDERS**. To use a live model on the live stack, sign in as
`demo.user` and set the provider on **LLM Configuration**: press ⌘K and pick *AI Governance & Telemetry › LLM
Configuration*, or open **All screens → Administration → AI Governance & Telemetry** and use the **LLM
Configuration** link in its header. The steps are the same; the drafted text and the extracted values then come
from the model. The figures of record (spread, ratios, grade, price, capital, ECL) do not change, because no model
is ever in the figure path.

### 0.4 Signing in and getting around

- **Sign in:** pick the persona in the list; the demo password `Helix@2026` is filled in. To change person,
  open your account menu (your initials, top right) → **Logout**, and sign in again. Each step names its persona.
- **The rail (left edge):** **+ New deal**, **My Workspace**, **Quick access** (the workbenches of your daily
  screens) and, at the foot, **All screens** — it opens a panel with the **Case** you have open (its five stages) and
  every workbench, by tier; the pin keeps that panel open. A workbench groups related screens as tabs; **By module**
  they are a strip above the page, and ⌘K finds any tab by its screen's name. People who do not work deals
  (compliance, portfolio) see the screens by module; **By case / By module** is in the account menu.
- **The top bar:** search (⌘K), the **DEMO** pill (click it for the demo notice; on this stack it also reads
  *No token required*), **Credit Intel**, the bell and your account menu.
- **A case** has five stages — *Request & structure · Evidence & appraisal · Review & sanction ·
  Documentation & release · Monitoring*, shown as the stepper under the borrower's name; the stage's screens
  are the tabs beside the page title, grouped by workbench, the rest under **More**. The **Next on this case**
  callout tells you what the case needs next and opens the screen for it. Above the page title, the stage summary
  line gives the stage's status and the case-readiness ticks; **Stage summary** opens its four figures and the full
  record. **Deal file**, **Workflow & SLA** and **Notings** are links beside the borrower's name on every stage.
- **Segregation of duties is real:** where a step needs a different person, the button is disabled for
  the first person and says why. That is the point of switching personas.

---

## 1. Onboarding

### Step 1 — Onboard the borrower · `rm.user`
1. **Quick access → Counterparty & Group 360** (it opens on **Counterparties**), then **+ New counterparty**.
2. Under *Autofill from a document*, **Choose documents** → `02_Certificate_of_Incorporation_and_KYC.pdf`.
   - Expect: the **legal name** (Kestrel Auto Forgings Pvt Ltd) and **CIN** (`U29300MH2011PTC219877`) fill
     in from the document — PARSER EXTRACTS → HUMAN CONFIRMS; nothing is saved yet.
3. Choose **Jurisdiction** IN-RBI, **Segment** Mid corporate, **Sector** Manufacturing, **Country** India and
   **Relationship Manager** rm.user. Click **Onboard**.
   - Expect: *Onboarded Kestrel Auto Forgings Pvt Ltd · CDD STANDARD*; the profile opens, KYC **IN PROGRESS**.

### Step 2 — Complete the borrower profile · `rm.user`
1. On the counterparty, open the **Borrower profile** tab (the dot means a mandatory section is missing).
2. Under *Autofill profile from a document*, **Choose documents** → the same `02_…KYC.pdf`.
   - Expect: **Constitution → Incorporation date** reads 14 Mar 2011, from the document.
3. **Constitution → Ownership type:** Private. **Compliance → Customer risk category:** Medium.
4. Click **Save Compliance** (it saves the whole profile).
   - Expect: *Borrower profile saved*; **Constitution ✓** and **Compliance ✓**.

### Step 3 — Due diligence: screening and KYC sign-off · `compliance.officer`
1. **Quick access → Counterparty & Group 360** (it opens on **Counterparties**), pick Kestrel in the *Counterparty*
   picker.
2. **Run screening.** Expect one **LOW** advisory hit (self-screening on the borrower's own name); LOW does
   not block sign-off.
3. Back on **KYC & CDD**, click **Sign off CDD / Verify KYC** → **Sign off**.
   - Expect: *KYC verified — CDD tier signed off*; KYC **VERIFIED**. (The creator, rm.user, could not have
     signed it: CREATOR ≠ SIGNER.)

## 2. Request & structure

### Step 4 — Open the credit application · `rm.user`
1. Click **+ New deal** (top of the rail).
2. **Counterparty** Kestrel Auto Forgings · **Facility type** Term loan · **Facility amount** 1500000000 ·
   **Currency** Indian Rupee · **Tenor (months)** 84 · **Collateral type** Property · **Collateral value**
   2250000000 · **Purpose** Term loan / capex. Click **Create & open**.
   - Expect: the deal opens **as a case** at **Evidence & appraisal**, on its **Document Intelligence** tab
     (Request & structure is already DONE: the facility and the collateral are captured). **Next action:**
     *Attach the financial documents*.

## 3. Evidence & appraisal

### Step 5 — Attach and read the supporting documents · `analyst.user`
1. Open the case (**All screens** → **Case**, or **Deal Pipeline** → the Kestrel row) → tab **Document Intelligence**
   (or **Next action → Open Document Intelligence**).
2. **Choose files** → `03_GST…`, `04_Bank_Statement…`, `05_Commercial_Credit_Bureau…`, `06_Facility_Term_Sheet…`
   (all four at once). Click **Upload & extract text**. Expect *Uploaded 4 of 4*, each document classified.
3. Click each document row and **Extract fields**.
   - Expect: each field with a confidence and the source line it came from. The fields are advisory until a
     human confirms them.

### Step 6 — Spread the audited statements with FinExtract · `analyst.user`
1. Tab **Financial Spreading**. Under *FinExtract*, **Choose statement** →
   `01_Audited_Financial_Statements_FY2025.pdf`, then **Send to FinExtract**.
   - Expect: the snapshot lists **14 figures** (31 March 2025, standalone), each with a **read from** link that
     opens the source page with the figure highlighted; lines the spread has no place for are "held back",
     each with its reason.
2. Click **Adopt as one batch of 14 figures**; choose **Basis** Standalone; add a note; **Adopt 14 figures**.
   - Expect: a **draft, unconfirmed** spread. **Confirm spread** is disabled for you: the person who adopted
     the batch cannot release it.

### Step 7 — Confirm the spread of record · `credit.officer`
1. Open the case → **Financial Spreading** → **Confirm spread**.
   - Expect: *Spread confirmed*. Ratios of record: **DSCR 4.57x · net leverage 1.22x · current ratio 1.65x ·
     interest cover 5.0x**.

### Step 8 — Rate the deal · `analyst.user`
1. Open the case → **Deal file** (a link beside the borrower's name; the page is titled Deal Workspace) → the
   **Rating** section → **Rate**.
   - Expect: *Rating produced* — proposed grade **AA**, **PD 0.05%**, LGD 15%, EAD ₹150 Cr (a deterministic
     scorecard; no model).

### Step 9 — Confirm the rating and compute capital · `credit.officer`
1. **Deal file → Rating → Confirm rating → Confirm rating.** Expect *Rating confirmed*: AA is the grade
   of record.
2. **Capital → Compute capital.** Expect *Capital computed*.

### Step 10 — Price the deal · `rm.user`
1. **Deal file → Pricing → Compute price.**
   - Expect: *Pricing computed* — recommended rate **8.61%**, **RAROC 15.0%** at the 15% hurdle. (Pricing Lab
     can now goal-seek a higher RAROC; the price of record stays **PRESERVED**.)

## 4. Review & sanction

### Step 11 — Extract the covenants from the term sheet · `credit.officer`
1. Open the case → the **Monitoring** stage, which opens on **Covenants** (covenants are set before sanction and
   tested after).
2. Paste `paste/covenants.txt` into **Covenant clauses (free text from the CP)** → **Extract covenants**.
   - Expect four candidates: **DSCR ≥ 1.30 · net leverage ≤ 3.0 · current ratio ≥ 1.25 · interest cover ≥ 3.0**.
3. **Confirm…** each → **Confirm covenant**. Each becomes a covenant of record.

### Step 12 — Route for approval · `credit.ops`
1. Open the case → **Deal file → Approval → Route for approval → Route for approval.**
   - Expect: routed to the **BOARD COMMITTEE**, a committee with a **quorum of 2**: ₹150 Cr is above the
     ₹100 Cr credit-committee ceiling. The person who routed it (credit.ops) cannot vote.

### Step 13 — Committee: first vote · `cro`
1. Open the case → **Review & sanction** (it opens on the Decision Cockpit) → tab **Committee Room** → **Approve
   with conditions**.
2. **Rationale:** *Strong coverage (DSCR 4.57x) and low leverage; secured on the Chakan plant.*
   **Conditions** (one per line): *First pari passu charge on the Chakan plant* · *DSCR to be maintained at
   or above 1.30x*. Click **Cast vote: Approve with conditions**.
   - Expect: *Vote recorded*; the gate reads **1 of 2 approving** — the decision is still pending.

### Step 14 — Committee: the second vote decides · `demo.user`
1. Same screen, same vote and conditions.
   - Expect: **2 of 2 approving · quorum satisfied**; the deal is **CONDITIONALLY APPROVED**, decided by the
     committee. (`demo.user` is the demo super-user standing in for a second committee member.)

## 5. Documentation & release

### Step 15 — Draft the sanction letter · `credit.officer`
1. Open the case → **Documentation & release** (it opens on the CAD Checklist) → tab **Document Generation** →
   **Template** SANCTION_LETTER → **Generate draft**. Expect a draft rendered from the template and the T&C library
   (TEMPLATE RENDERS → HUMAN CONFIRMS; no model).

### Step 16 — Confirm and lock the sanction letter · `cad.maker`
1. **Document Generation** → select the sanction letter → **Confirm…** → **Confirm and lock**.
   - Expect: the letter is locked to the deal (GENERATOR ≠ CONFIRMER).

### Step 17 — Work the CAD checklist · `cad.maker`
1. **CAD Checklist** → **+ Open case** → **Case type** New sanction → **Open case**. Expect the documentation
   checklist for a term loan secured on property — eight items (sanction letter, mortgage, title search,
   valuation, CERSAI, insurance assignment, …).
2. **Comply…** each item with its DMS evidence reference (e.g. `DMS/KESTREL/2026/001`) → **Mark complied**.
3. Try **Complete checklist**: it is refused — *cad.maker complied checklist items and cannot also complete the
   case (maker-checker)*.

### Step 18 — Complete CAD and release the limit · `demo.user`
1. **CAD Checklist → Complete checklist → Complete checklist.** Expect *Checklist completed* (a second CAD
   officer; `demo.user` holds CAD_OPS for the demo).
2. Tab **Limits tree** (the Limits screen) **→ Build tree → Build tree.** Expect the limit tree built from the deal's
   facilities.
3. **CAD Checklist → Trigger limit release…** — tick *Processing fee amortised*, *Lien marked*, *Cash margin
   captured*, add a comment → **Trigger limit release**.
4. **Build monitoring register.** Expect the deferred documents and renewals (insurance, valuation, annual
   review) to appear under Deferrals & Conditions (MER).

### Step 19 — Clear the conditions precedent and request the first drawdown · `credit.ops`
1. **Disbursement & CPs** → **Seed from CP_MASTER** (the drawdown gate is closed until the register exists).
2. **Clear…** each condition with its evidence → **Clear condition**. Expect the gate to read **GATE OPEN**.
3. **Request drawdown…** — amount **500000000** (₹50 Cr), purpose *First tranche: forging line equipment* →
   **Request drawdown**. Expect a draft: *a different person must authorize it*.

### Step 20 — Authorize the drawdown · `credit.officer`
1. **Disbursement & CPs → Authorize… → Authorize.** Expect *Drawdown authorized — a third person releases it*.

### Step 21 — Release the drawdown · `treasury.ops`
1. **Disbursement & CPs → Release… → Release.**
   - Expect: *Drawdown released — utilisation booked on the limit ledger*. Request, authorize and release were
     three different people.

## 6. Monitoring

### Step 22 — Assess the Q1 compliance certificate · `credit.officer`
1. Open the case → **Monitoring → Covenants**. Paste `paste/compliance_certificate.txt` into **Compliance
   certificate (borrower-submitted)** → **Assess certificate**.
   - Expect: each reported ratio matched to its covenant and checked against the engine's **own recompute
     from the spread of record**: DSCR, net leverage, current ratio and interest cover all **AGREE**. Net
     leverage also shows **TAXONOMY MISMATCH** — the certificate calls it "debt to EBITDA", a hint for the
     reviewer, not a breach.
2. **Confirm…** each assessment → **Confirm**.

## 7. Close

### Step 23 — The audit trail · `compliance.officer`
1. **Quick access → Audit & Data Protection** (it opens on **Audit Trail**; tab **All services**). Type the deal's
   reference (`HLX-2026-…`, in the case head) into **Counterparty / text** → **Apply filters**. Expect every act on
   the case, across the services, each stamped **HUMAN**, **AI** or **SYSTEM** with the person's name — from the
   onboarding to the release.

### Then explore
Sign in as `demo.user` and open anything: **Deal Pipeline**, **Portfolio Dashboard**, **Portfolio MIS**,
**Exposures**, **Customer-360**, the case's **Risk Lab**, **Pricing Lab**, **Decision Cockpit**, **Credit
Proposal**. In the offline copy these show the book as it was when the case finished; a further action there
is refused in words rather than faked.

### Who may withdraw a deal, and reassigning an RM (live stack)
Only the deal's own RM may withdraw it. That is the borrower's **Owning RM** on **Counterparties**.
- **Deal Workspace → Withdraw deal…** is open to the owning RM. Anyone else sees the gate naming the owner, and that
  includes an RM head.
- **Workflow Tracker → Withdraw case** follows the same rule. It ends the case's workflow only; the deal's own status
  does not change.
- When the owning RM is unavailable or has left, sign in as `rm.head` and use one of two actions on **Counterparties**:
  - **Reassign…** on the borrower's profile moves one borrower. You pick a receiving RM and a reason; you cannot pick
    yourself.
  - **Reassign an RM's book…** in the page header moves every borrower the RM owns, as one batch.
- The receiving RM sees the transfer under **Ownership transfers awaiting you** and accepts it. They can accept a
  whole book in one click. From then on, they are the one who may withdraw.
- An RM can also **Hand over…** a borrower they own. Another RM can **Claim ownership…** of one; the owner or an RM
  head decides the claim, never the claimer.

---

## 8. What to expect, in one table

| Step | Figure | Value |
|---|---|---|
| 1 | CDD tier | STANDARD |
| 3 | KYC | VERIFIED (signed by compliance.officer) |
| 6 | FinExtract | 14 figures adopted as one batch, standalone |
| 7 | DSCR · net leverage · current · interest cover | 4.57x · 1.22x · 1.65x · 5.0x |
| 8–9 | Grade · PD · LGD · EAD | AA · 0.05% · 15% · ₹150 Cr |
| 10 | Rate · RAROC · hurdle | 8.61% · 15.0% · 15.0% |
| 11 | Covenants of record | DSCR ≥ 1.30 · net leverage ≤ 3.0 · current ≥ 1.25 · interest cover ≥ 3.0 |
| 12 | DoA routing | BOARD COMMITTEE · committee · quorum 2 (router excluded) |
| 14 | Decision | Approve with conditions · 2 of 2 · decided by the committee |
| 19–21 | First drawdown | ₹50 Cr · requested, authorized, released by three people |
| 22 | Certificate | four ratios, all agree with the recompute |

## 9. How this manual is verified

`docs/demo-case/manual_walkthrough.mjs` signs in as each persona and clicks through steps 1–23 exactly as
written, checking every "Expect". It was written for the navigation before 2026-12-09 (see the note at the top). Run it against the live stack (it creates the case) or against the
offline copy (it writes nothing):

```bash
node docs/demo-case/manual_walkthrough.mjs                              # live, http://127.0.0.1:5173
node docs/demo-case/manual_walkthrough.mjs --app=helix-demo-app.html    # the offline copy
```

The offline copy is rebuilt from a live run: `--record=recording.json` on the live stack, then
`docs/demo-case/offline/build_offline_app.sh` (a production build of the UI plus the recording, in one file).

## 10. If something does not look right

- **Offline: an action says it is not part of the case.** It is outside this manual, or from a later step —
  the message names the step. Use **restart the case** on the ribbon to begin again.
- **Offline: a screen says "not part of this offline copy".** That screen or record was not opened during the
  recorded run. Use the live stack for it.
- **Live: FinExtract is offline** (step 6). The panel says so. Extract file 01 on Document Intelligence,
  confirm it, then use **Use built-in extraction (offline fallback)**; complete the few lines it does not
  take by hand.
- **Live: a second Kestrel appears.** Onboarding by **+ New counterparty** does not dedup; reset the book
  (§0.2) for a clean run.
- **A button is disabled.** Hover it: it says why — usually that a different person must do it (switch
  persona) or that an earlier step is missing.
