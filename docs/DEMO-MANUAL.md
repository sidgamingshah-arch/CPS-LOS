# Helix — quick demo manual (live AI)

> For a step-by-step **user** manual of one live case — which also runs in the offline HTML copy of the app —
> see [`DEMO-USER-MANUAL.md`](DEMO-USER-MANUAL.md).

**Helix is governed AI for wholesale credit: AI where it helps, humans where regulation demands, deterministic figures throughout.**
The screens carry no product slogans: governance shows on the outputs themselves — an AI-drafted output is badged as such, a figure of record an overlay left alone is tagged **UNCHANGED** / **PRESERVED**, and every human gate shows its reason before the click. The demo's job is to show all three working together, with a live model. Navigation follows the credit lifecycle, in nine groups: Overview · Counterparties · Origination · Credit Analysis · Credit Decision · Documentation & Disbursement · Monitoring · Reports & Operations · Administration. The deal you pick stays active on every deal screen, and the URL (`#/<screen>/<deal>`) can be shared.

**Screen names changed in the redesign**, if you know the older build:
- **Document Intelligence** was *Doc Intelligence*.
- **Doc Versions** was *Doc Versions · Stages*.
- **Book MIS** was *MIS · Reports*.
- **TAT · Operations Reports** was *TAT · MIS Reports*.
- **Proposal Commentary** is now a nav entry under Credit Decision.
- The Customer Portal is no longer in the nav: it is the external `#/portal?token=` route.

**And in the navigation redesign** (`docs/NAV-REDESIGN.md`): the groups follow the credit lifecycle — *Overview ·
Counterparties · Origination · Credit Analysis · Credit Decision · Documentation & Disbursement · Monitoring · Reports &
Operations · Administration* — and plain names replace the acronyms: **Deal Pipeline** (Deals), **In-Principle Notes**
(IP Notes), **Account Statement Review** (Banking ASR), **RAROC Calculator** (RAROC Cases), **CAD Checklist**
(CAD · Documentation), **Document Generation / Document Versions** (Doc Generation / Doc Versions), **Security Perfection
(MOE)** (MOE Perfection), **Disbursement & CPs**, **Deferrals & Conditions (MER)** (Monitoring · MER), **Reviews &
Renewals (SRM)**, **Visits & Monitoring Reports** (Monitoring Artifacts), **Exceptions & Reminders**, **Queues &
Delegation**, **Turnaround (TAT) Reports**, **Country FI Review (ICR)**, **Portfolio MIS** (Book MIS). In case
navigation the module tree is in the screens panel behind **All screens** (the rail's last item); **+ New deal** and **Quick access** sit at the top of the rail.

Risk Lab and Pricing Lab keep their names; renaming them is an open owner decision.

---

## 1. Start the platform (≈5 min)

```bash
mvn -DskipTests package                   # build the services (first time / after code changes)
bash scripts/run-all.sh                   # start all services; gateway on :8080
python3 scripts/seed_demo_data.py         # demo book: 116 obligors across every lifecycle stage (safe to re-run)
cd frontend && npm install && npm run dev # UI on http://localhost:5173
```
Or run everything in one go: `docker compose up --build`, then open http://localhost:5173.

Open the UI, click **Sign in**, and pick a persona. Every screen of the signed-in app carries a **DEMO** pill in the top bar; on this stack it also reads *No token required*. Click it for the notice: the data is fictional, the logins are demo logins, and the gateway's auth mode as reported (PERMISSIVE on this stack, which accepts requests without a token). The pill is not on the Login screen or the external portal. It disappears only when the gateway states that the bank's identity provider is configured and enforced; setting `oidc` / `ldap` without one keeps it, and the pill then reads *IdP not confirmed*. **demo.user** is a demo super-user, badged **DEMO SUPER-USER** on My Workspace: it sees every screen, and My Workspace shows the lanes of the roles it holds. Use other personas (`credit.officer`, `cro`, `credit.committee`, `rm.user`) when you want to show segregation of duties.

## 2. Turn on live AI (≈2 min)

The default is `provider: none`. That is fully offline and deterministic: every AI capability falls back to its built-in output, and the badges say so. To use a real model, pick **one** of the two options below.

**A. From the UI (no restart).** Go to **AI Governance & Telemetry → LLM Configuration** and set:
- Provider: `anthropic`, `openai` or `azure-openai`
- Base URL, for example `https://api.anthropic.com` or `https://api.openai.com/v1`
- Model: your provider's model id
- API key: write-only, so it is never displayed again

Click **Save LLM configuration**. Every service picks it up within ~10 seconds.

**B. Environment variables (set before `run-all.sh`).**
```bash
export HELIX_LLM_PROVIDER=anthropic HELIX_LLM_BASE_URL=https://api.anthropic.com
export HELIX_LLM_MODEL=<your-model-id> HELIX_LLM_API_KEY=<your-key>
```

**Check it is live:**
- **AI Governance:** each AI capability is switched on.
- After your first AI action, **LLM Usage** shows a row with tokens for that capability.

**Behind a corporate proxy** with its own CA? Put the CA in the *CA bundle* field on the LLM Configuration screen. It takes effect at runtime.

## 3. The 15-minute demo path

For a live call, act on a **fresh** subject: a new deal or a new document, or click draft / extract / run. Simply *viewing* a stored draft makes no model call.

The order follows the lifecycle: onboard the borrower, run due diligence on it, open the application, then extract its documents.

| # | Screen (nav) | Do this | AI does | Human does | Point to |
|---|---|---|---|---|---|
| 0 | **Counterparty & Group 360 → Counterparties → + New** | Upload the incorporation/KYC document to pre-fill the borrower, then create it | The document parser (no model) reads legal name, CIN and address from the document | Reviews the pre-filled form and creates the borrower | The parser pre-fills, a human creates. Full field values are in `docs/demo-case/README.md` step 1 |
| 1 | **Counterparty & Group 360 → Counterparties** (the *KYC & CDD* and *Screening* tabs), then **Counterparty & Group 360 → Borrower Groups** | Run screening and verify KYC (`compliance.officer`); ask for a group suggestion on the obligor | Screening rationale, model-drafted only when a provider answered (the chip says which). A deterministic matcher proposes a parent group and fuzzy-matched siblings; a configured model adds rationale prose | Compliance signs off KYC; a human tags the group (or doesn't) | Only a human clears screening or creates the group link |
| 2 | **Pipeline & RM Book → Deal Pipeline → + New deal** (or **+ New deal** on the rail) | Create the application for the onboarded borrower | — | The RM creates it and proposes the facilities | Full field values are in `docs/demo-case/README.md` step 2 |
| 3 | **Evidence & Financials → Financial Spreading → FinExtract** | Pick the deal, choose the audited statements, **Send to FinExtract** | FinExtract reads every statement line; CPS keeps a snapshot of the figures it maps, each with its page and position | **Adopt as one batch** (pick standalone or consolidated), which drafts an *unconfirmed* spread. A **different person** confirms it | Click a "read from" link: the source page opens with the figure highlighted. The adopter's own confirm is refused. Offline? The panel says so, and Document Intelligence's built-in extraction is the labelled fallback |
| 3b | **Evidence & Financials → Document Intelligence** | Upload the GST, bank statement, bureau and term-sheet documents, click Extract | Classifies each document; extracts fields with confidence and the source line | **Confirm** or **Reject** each extraction | "Advisory until an analyst confirms". A document with no text yields a **SYNTHETIC** placeholder marked **NO SOURCE TEXT**: nothing was read, so it drafts no spread |
| 4 | **Risk, Rating & Pricing → Risk Lab** | Pick a deal → **Governance (RAG)** tab, then **Macro** tab | Statistical RAG band and a macro-stress PD overlay | — | The **GovSplit**: AI advisory on the left, authoritative grade on the right, marked **● GRADE / PD PRESERVED** |
| 5 | **Risk, Rating & Pricing → Pricing Lab** | Set a target RAROC and run the optimiser; raise a concession | Goal-seeks rate / fee / collateral scenarios | Concession approved at **L1, then L2** by two different people | Pricing of record **PRESERVED**. Try approving your own concession and it is refused (SoD) |
| 6 | **CAM Authoring Studio → Proposal Commentary** (also reachable from the Deal Workspace) | Choose a section, add a hint, **Draft section** | Drafts narrative grounded on the deal's figures, with sources cited | **Approve / Edit / Reject** as a reviewer who is not the drafter | Each entry states whether a model drafted it; only approved text reaches the proposal |
| 7 | **CAM Authoring Studio → Credit Proposal** | **Generate proposal** | Narrative sections | Committee reviews it | Deterministic figures are quoted verbatim |
| 8 | **Decision & Committee → Decision Cockpit**, then **Committee Room** | **Route** as `credit.ops`; on a committee tier, two members vote | — | A committee tier takes **two distinct members** holding the routed authority (on BOARD_COMMITTEE: `cro`, then `demo.user`). The router cannot vote and no member votes twice | The routing record names the decision mode, the DoA pack and version, the rule applied, the routed exposure, and per facility the amount and the FX rate used. The deal routes on its **total**, not one facility (see below) |
| 9 | **Docs, CAD & Release → Document Generation** | Pick a template, **Generate document** (e.g. sanction letter) | Drafts from the template and the T&C clause library | **Confirm** locks it to the deal | Every generation is a new version; nothing reaches the deal until confirmed |
| 10 | **Covenants & Monitoring → Covenants** | Use covenant intelligence on CP free text | Extracts covenant definitions and thresholds | **Confirm** each one, which creates a real covenant | It flags disagreement with the deterministic spread recompute |
| 11 | **Pipeline & RM Book → Client Planning** | **Generate CPT** for an obligor | Drafts client overview, cross-sell and wallet scenarios | RM **Approves** | Rating, capital and pricing are never mutated |
| 12 | **Credit Intel** (purple button, bottom-right) | "Ask about a deal…" | Grounded, persona-scoped answer | — | Non-binding; it cannot act |
| 13 | **Audit & Data Protection → Audit Trail** and **AI Governance & Telemetry → LLM Usage** | Filter to the deal | — | — | Every act is stamped **AI / HUMAN / SYSTEM**, and AI events carry `modelCall=true`. Tokens are shown per capability |

**How step 8 routes (deal-total DoA).** The router adds up every main-line facility of record at
its current amount. Sublimits and interchangeable groups count once, inside their parent. Each
amount is converted into the DOA_MATRIX's currency at the limit-service FX table, and the same
borrower's other live decisions (pending, or approved) are added. A route is refused (409) when:
- the spread is not confirmed (`SPREAD_NOT_CONFIRMED`);
- a spread version is newer than the rating of record (`RATING_STALE`) — rate again first;
- no governed DOA_MATRIX is in force (`NO_GOVERNED_DOA`).

Once a deal is routed, its facilities, sublimits and collateral are locked (`STRUCTURE_LOCKED`), and
so are its financials (`FINANCIALS_LOCKED`). Make every structure change before you route.

**Kestrel Auto Forgings** (`docs/demo-case/`) is one INR 150 Cr term loan. ₹150 Cr is above the
₹100 Cr CREDIT_COMMITTEE ceiling, so it routes to **BOARD_COMMITTEE · committee · quorum 2**.
`credit.ops` routes it and cannot vote. Vote **APPROVE** as `cro`, then as `demo.user`: after the
first vote the decision is still pending, and the second distinct member's vote decides it ("decided
by COMMITTEE"). Committee-class authority is always a committee of at least two distinct members.
A tier below committee class is decided by one signatory, and the Committee Room shows "Pack tier
label: … · decided by one signatory". `demo.user` as a committee voter is a demo convenience, pending an
owner decision.

**If you continue past the 15 minutes into CAD** (**Docs, CAD & Release → CAD Checklist**):
- `cad.maker` complies the checklist items.
- **Complete** and **limit-release** need a different named CAD role holder: `demo.user` also holds
  CAD_OPS. Whoever complied an item, or raised the waiver that waived it, is refused (403).
- Limits release only under a DECIDED APPROVE / CONDITIONAL_APPROVE (409 `NO_APPROVED_DECISION`).
- The checklist is the union of the facility product's list and one list per security. The seeded
  lists are illustrative.

The audit trail (13) is the closing beat. The earlier "switch a capability off on AI Governance" beat is pulled from this script: the off-switch acts on a whole capability, and the capabilities it covers sit on screens that also host human decisions (Risk Lab's rating override, Pricing Lab's concession decision). It comes back once the per-action gate (`isAiActionEnabled`, Phase 1) hides only the AI action.

## 4. If something goes wrong mid-demo

- **The AI output looks generic, or the badge says not model-drafted.** The model call failed or timed out (default 20 s), and Helix fell back to its deterministic output on purpose. Check **LLM Usage** and the key / URL / CA on **LLM Configuration**.
- **"Actor … cannot approve" / 403.** That is segregation of duties working. **Logout** (in the account menu, top right) and sign in as a different persona: `credit.officer`, `cro` or `credit.committee` for approvals, `credit.ops` for routing. A committee tier needs two distinct members, neither of them the router.
- **409 when routing, or when editing a deal.** Read the code in the message:
  - `SPREAD_NOT_CONFIRMED` — have a second person confirm the spread.
  - `RATING_STALE` — re-rate after the latest spread.
  - `STRUCTURE_LOCKED` / `FINANCIALS_LOCKED` — the deal is already routed or decided; use a fresh
    deal.
  - `SIMULATED_SPREAD` — a spread holding sample (SIMULATED) cells can never be confirmed.
  - `COMMITTEE_CLASS_AMENDMENT` — a committee-class amendment cannot be approved by one signature
    yet.
- **A screen is empty.** Pick the deal in its *Deal* picker, or open it from **Pipeline & RM Book → Deal file** (in a case, the case band's **Deal file** link); the active deal then carries into every deal screen (and into the URL).
- **Reset the demo data.** Run `bash scripts/stop-all.sh && rm -rf data && bash scripts/run-all.sh && python3 scripts/seed_demo_data.py`.
