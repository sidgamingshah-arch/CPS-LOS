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

Open the UI, click **Sign in**, and pick a persona. **demo.user** sees every screen. Use other personas (`credit.officer`, `cro`, `credit.committee`, `rm.user`) when you want to show segregation of duties.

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
| 0 | **Counterparties → + New**, then **Originate → Deals → new application** | Upload the incorporation/KYC document to pre-fill the borrower; create it; run screening and verify KYC (`compliance.officer`); then create the application | Reads legal name, CIN and address from the document | Reviews the pre-filled form and creates the borrower; signs off KYC | AI pre-fills, a human creates. Full field values are in `docs/demo-case/README.md` steps 1–2 |
| 1 | **Originate → Financial Spreading → FinExtract** | Pick a deal, choose the audited statements, **Send to FinExtract** | FinExtract reads every statement line; CPS keeps a snapshot of the figures it maps, each with its page and position | **Adopt as one batch** (pick standalone or consolidated), which drafts an *unconfirmed* spread. A **different person** confirms it | Click a "read from" link: the source page opens with the figure highlighted. The adopter's own confirm is refused. Offline? The panel says so, and Document Intelligence's built-in extraction is the labelled fallback |
| 1b | **Originate → Document Intelligence** | Upload the GST, bank statement, bureau and term-sheet documents, click Extract | Classifies each document; extracts fields with confidence and the source line | **Confirm** or **Reject** each extraction | "Advisory until an analyst confirms" |
| 2 | **Counterparties → Borrower Groups** | Ask for a group suggestion on an obligor | Proposes a parent group and fuzzy-matched siblings | Tags the group (or doesn't) | AI suggests; only a human creates the link |
| 3 | **Assess → Risk Lab** | Pick a deal → **Governance (RAG)** tab, then **Macro** tab | Statistical RAG band and a macro-stress PD overlay | — | The **GovSplit**: AI advisory on the left, authoritative grade on the right, marked **● GRADE / PD PRESERVED** |
| 4 | **Assess → Pricing Lab** | Set a target RAROC and run the optimiser; raise a concession | Goal-seeks rate / fee / collateral scenarios | Concession approved at **L1, then L2** by two different people | Pricing of record **PRESERVED**. Try approving your own concession and it is refused (SoD) |
| 5 | **Decide → Proposal Commentary** (also reachable from the Deal Workspace) | Choose a section, add a hint, **Draft section** | Drafts narrative grounded on the deal's figures, with sources cited | **Approve / Edit / Reject** as a reviewer who is not the drafter | Each entry states whether a model drafted it; only approved text reaches the proposal |
| 6 | **Decide → Credit Proposal** | **Generate proposal** | Narrative sections | Committee reviews it | Deterministic figures are quoted verbatim |
| 7 | **Document & Disburse → Doc Generation** | Pick a template, **Generate document** (e.g. sanction letter) | Drafts from the template and the T&C clause library | **Confirm** locks it to the deal | Every generation is a new version; nothing reaches the deal until confirmed |
| 8 | **Monitor → Covenants** | Use covenant intelligence on CP free text | Extracts covenant definitions and thresholds | **Confirm** each one, which creates a real covenant | It flags disagreement with the deterministic spread recompute |
| 9 | **Counterparties → Client Planning** | **Generate CPT** for an obligor | Drafts client overview, cross-sell and wallet scenarios | RM **Approves** | Rating, capital and pricing are never mutated |
| 10 | **Credit Intel** (purple button, bottom-right) | "Ask about a deal…" | Grounded, persona-scoped answer | — | Non-binding; it cannot act |
| 11 | **Configure & Govern → Audit Trail** and **LLM Usage** | Filter to the deal | — | — | Every act is stamped **AI / HUMAN / SYSTEM**, and AI events carry `modelCall=true`. Tokens are shown per capability |

**Closing beat (1 min).** Go to **AI Governance** and switch a capability off, then repeat that step. The platform still works and the badge now reads *not model-drafted*. That is the thesis in one click: the AI is additive, never load-bearing for a figure.

## 4. If something goes wrong mid-demo

- **The AI output looks generic, or the badge says not model-drafted.** The model call failed or timed out (default 20 s), and Helix fell back to its deterministic output on purpose. Check **LLM Usage** and the key / URL / CA on **LLM Configuration**.
- **"Actor … cannot approve" / 403.** That is segregation of duties working. **Logout** and sign in as a different persona: `credit.officer`, `cro` or `credit.committee` for approvals, `credit.ops` for routing.
- **A screen is empty.** Pick the deal in its *Deal* picker, or open it from **Originate → Deal Workspace**; the active deal then carries into every deal screen (and into the URL).
- **Reset the demo data.** Run `bash scripts/stop-all.sh && rm -rf data && bash scripts/run-all.sh && python3 scripts/seed_demo_data.py`.
