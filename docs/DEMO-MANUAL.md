# Helix — quick demo manual (live AI)

**Helix is governed AI for wholesale credit: AI where it helps, humans where regulation demands, deterministic figures throughout.**
Every screen carries three chips top-right (purple **AI · ADVISORY**, green **HUMAN-GATED**, blue **DETERMINISTIC FIGURES** — shortened to AI / HUMAN / DETERMINISTIC on narrower screens). The demo's job is to show all three working together, with a live model. Navigation follows the lifecycle (Overview · Counterparties · Originate · Assess · Decide · Document & Disburse · Limits · Monitor · Report · Workflow · Configure & Govern); the deal you pick stays active on every deal screen, and the URL (`#/<screen>/<deal>`) can be shared.

---

## 1. Start the platform (≈5 min)

```bash
mvn -DskipTests package                   # build the services (first time / after code changes)
bash scripts/run-all.sh                   # start all services; gateway on :8080
python3 scripts/seed_demo_data.py         # demo book: 116 obligors across every lifecycle stage (safe to re-run)
cd frontend && npm install && npm run dev # UI on http://localhost:5173
```
Or run everything in one go: `docker compose up --build`, then open http://localhost:5173.

Open the UI, click **Sign in**, and pick a persona. Every screen carries a **DEMO ENVIRONMENT** banner: the data is fictional, the logins are demo logins, and it quotes the gateway's auth mode (PERMISSIVE on this stack, which accepts requests without a token). **demo.user** is a demo super-user, badged **DEMO SUPER-USER** on My Workspace: it sees every screen, and My Workspace shows the lanes of the roles it holds. Use other personas (`credit.officer`, `cro`, `credit.committee`, `rm.user`) when you want to show segregation of duties.

## 2. Turn on live AI (≈2 min)

The default is `provider: none`. That is fully offline and deterministic: every AI capability falls back to its built-in output, and the badges say so. To use a real model, pick **one** of the two options below.

**A. From the UI (no restart).** Go to **Configure & Govern → LLM Configuration** and set:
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

| # | Screen (nav) | Do this | AI does | Human does | Point to |
|---|---|---|---|---|---|
The order follows the lifecycle: onboard the borrower, run due diligence on it, open the application, then extract its documents.

| # | Screen (nav) | Do this | AI does | Human does | Point to |
|---|---|---|---|---|---|
| 0 | **Counterparties → + New** | Upload the incorporation/KYC document to pre-fill the borrower, then create it | The document parser (no model) reads legal name, CIN and address from the document | Reviews the pre-filled form and creates the borrower | The parser pre-fills, a human creates. Full field values are in `docs/demo-case/README.md` step 1 |
| 1 | **Counterparties → KYC / Screening**, then **Counterparties → Borrower Groups** | Run screening and verify KYC (`compliance.officer`); ask for a group suggestion on the obligor | Screening rationale, model-drafted only when a provider answered (the chip says which). A deterministic matcher proposes a parent group and fuzzy-matched siblings; a configured model adds rationale prose | Compliance signs off KYC; a human tags the group (or doesn't) | Only a human clears screening or creates the group link |
| 2 | **Originate → Deals → new application** | Create the application for the onboarded borrower | — | The RM creates it and proposes the facilities | Full field values are in `docs/demo-case/README.md` step 2 |
| 3 | **Originate → Financial Spreading → FinExtract** | Pick the deal, choose the audited statements, **Send to FinExtract** | FinExtract reads every statement line; CPS keeps a snapshot of the figures it maps, each with its page and position | **Adopt as one batch** (pick standalone or consolidated), which drafts an *unconfirmed* spread. A **different person** confirms it | Click a "read from" link: the source page opens with the figure highlighted. The adopter's own confirm is refused. Offline? The panel says so, and Document Intelligence's built-in extraction is the labelled fallback |
| 3b | **Originate → Document Intelligence** | Upload the GST, bank statement, bureau and term-sheet documents, click Extract | Classifies each document; extracts fields with confidence and the source line | **Confirm** or **Reject** each extraction | "Advisory until an analyst confirms". A document with no text yields a **SYNTHETIC** placeholder marked **NO SOURCE TEXT**: nothing was read, so it drafts no spread |
| 4 | **Assess → Risk Lab** | Pick a deal → **Governance (RAG)** tab, then **Macro** tab | Statistical RAG band and a macro-stress PD overlay | — | The **GovSplit**: AI advisory on the left, authoritative grade on the right, marked **● GRADE / PD PRESERVED** |
| 5 | **Assess → Pricing Lab** | Set a target RAROC and run the optimiser; raise a concession | Goal-seeks rate / fee / collateral scenarios | Concession approved at **L1, then L2** by two different people | Pricing of record **PRESERVED**. Try approving your own concession and it is refused (SoD) |
| 6 | **Decide → Proposal Commentary** (also reachable from the Deal Workspace) | Choose a section, add a hint, **Draft section** | Drafts narrative grounded on the deal's figures, with sources cited | **Approve / Edit / Reject** as a reviewer who is not the drafter | Each entry states whether a model drafted it; only approved text reaches the proposal |
| 7 | **Decide → Credit Proposal** | **Generate proposal** | Narrative sections | Committee reviews it | Deterministic figures are quoted verbatim |
| 8 | **Decide → Decision Cockpit**, then **Committee Room** | **Route** as `credit.ops`; on a committee tier, two members vote | — | A committee tier takes **two distinct members** holding the routed authority (on BOARD_COMMITTEE: `cro`, then `demo.user`). The router cannot vote and no member votes twice | The routing record names the decision mode, the DoA pack and version, the rule applied and the routed exposure |
| 9 | **Document & Disburse → Doc Generation** | Pick a template, **Generate document** (e.g. sanction letter) | Drafts from the template and the T&C clause library | **Confirm** locks it to the deal | Every generation is a new version; nothing reaches the deal until confirmed |
| 10 | **Monitor → Covenants** | Use covenant intelligence on CP free text | Extracts covenant definitions and thresholds | **Confirm** each one, which creates a real covenant | It flags disagreement with the deterministic spread recompute |
| 11 | **Counterparties → Client Planning** | **Generate CPT** for an obligor | Drafts client overview, cross-sell and wallet scenarios | RM **Approves** | Rating, capital and pricing are never mutated |
| 12 | **Credit Intel** (purple button, bottom-right) | "Ask about a deal…" | Grounded, persona-scoped answer | — | Non-binding; it cannot act |
| 13 | **Configure & Govern → Audit Trail** and **LLM Usage** | Filter to the deal | — | — | Every act is stamped **AI / HUMAN / SYSTEM**, and AI events carry `modelCall=true`. Tokens are shown per capability |

The audit trail (13) is the closing beat. The earlier "switch a capability off on AI Governance" beat is pulled from this script: the off-switch acts on a whole capability, and the capabilities it covers sit on screens that also host human decisions (Risk Lab's rating override, Pricing Lab's concession decision). It comes back once the per-action gate (`isAiActionEnabled`, Phase 1) hides only the AI action.

## 4. If something goes wrong mid-demo

- **The AI output looks generic, or the badge says not model-drafted.** The model call failed or timed out (default 20 s), and Helix fell back to its deterministic output on purpose. Check **LLM Usage** and the key / URL / CA on **LLM Configuration**.
- **"Actor … cannot approve" / 403.** That is segregation of duties working. **Logout** and sign in as a different persona: `credit.officer`, `cro` or `credit.committee` for approvals, `credit.ops` for routing. A committee tier needs two distinct members, neither of them the router.
- **A screen is empty.** Pick the deal in its *Deal* picker, or open it from **Originate → Deal Workspace**; the active deal then carries into every deal screen (and into the URL).
- **Reset the demo data.** Run `bash scripts/stop-all.sh && rm -rf data && bash scripts/run-all.sh && python3 scripts/seed_demo_data.py`.
