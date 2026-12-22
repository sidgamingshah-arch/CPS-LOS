# UBI RFP — AI-Assisted Credit Underwriting Platform: Helix self-score

**Source:** UBI Procurement Department, RFP for Selection of Service Provider for AI-Assisted Credit Underwriting Platform.
- Technical score per Annexure X: 100 marks, with a minimum qualifying score of 70.
- Selection is QCBS 70:30.
- Functional scope is M01–M20 (§8.4 / Annexure Z).

**Basis (re-scored 2026-12-22):** what `main` does today (commit `95dccaf`, PR #50 merged), evidenced by the full
regression `regression-reports/20261221T165212` (194 suites, 14,760 assertions passed). Week-2 work (lanes a–e, not yet
merged to `main`) is listed in §5 and is **not counted**. Each row was scored by an assessor and then challenged by a
skeptic reading the code; the skeptic's verdict is the one shown. The previous score (PR #35) is kept beside it.

Marks for bidder credentials depend on the bidding entity's documents, which are not in the repo, so those rows are
marked **corporate**. Under rule (a), the Bank awards marks only against verifiable documents or a live demonstration,
and a part that depends on something not present (a live subscription, a model, a document) scores as partial.

## 0. The answer

| | Previous (PR #35) | Now (`main` 95dccaf) |
|---|---|---|
| Marks the product can earn (approach paper + demo, of 35) | ≈ 24.5 | **≈ 29** (range 27.5–30.5) |
| Credential marks the bidder must bring to reach 70 (of 65) | ≈ 46 | **≈ 41** (range 39.5–42.5) |
| Functional modules M01–M20 | 11 Comply · 3 C/P · 6 Partial | **10 Comply · 7 C/P · 3 Partial · 0 Not comply** |
| X.2 demonstration risks (non-compensable) | 2 Strong · 2 Medium · 1 Partial · 1 Gap | **4 Strong · 2 Medium · 0 Gap** |

The previous summary line said "12 Comply, 8 Partial"; its own table showed 11 / 3 / 6. Four rows that were Comply are
now read more strictly under rule (a) — M01 (no branch dimension), M03 (screening and bureaus are stand-ins), M05
(no projection validation), M06 (no charges engine). Those are corrections, not regressions: nothing was removed.

## 1. Technical score (Annexure X.1)

| # | Parameter (max) | Previous | Now | What decides it |
|---|---|---|---|---|
| 1 | AI credit / CAM implementations in India, last 5 yrs (15) | corporate | **corporate** (0 if none) | POs and go-live certificates (5 marks each). PoCs and demos do not count |
| 2 | Enterprise GenAI (LLM / RAG / agentic) in BFSI India (10) | corporate | **corporate** | 2.5 marks per go-live. Every regression lane runs on provider none, a scripted provider or a synthetic cassette |
| 3 | Similar solution covering >60% of M01–M20 for a Bank / FI (10) | 0 until certified | **0 until a client certifies** (6 for one, 10 for two) | Coverage is well past 60% (17 of 20 Comply or C/P), but the row scores a client-certified, module-wise scope |
| 4 | On-prem / bank-controlled deployment with GPU in BFSI (5) | corporate | **corporate** | References. The product side is now real: air-gapped posture with `airgap_check` (46/0), GPU sizing method, PostgreSQL HA / DR drills (116/0). No GPU run measured, no Helm / K8s, no load suite |
| 5 | Policy / rules engine with DoP / deviation routing in banks (5) | corporate | **corporate** | POs and go-live certificates. Built and asserted: dual-signed packs, DoA on the deal total, committee quorum, norm escalation, eligibility, decline-only automated lane |
| 6 | AI / ML / data / credit staff on payroll (5) | corporate | **corporate** | HR certificate |
| 7 | Key resources: PM, SA, credit SME, AI lead, data lead (10) | corporate | **corporate** | CVs |
| 8 | CMMI / ISO 27001 / ISO 42001 (5) | corporate | **corporate** | Certificates in the bidder's name. No pen-test report or ISO control mapping in `docs/` |
| 9 | Approach paper (5) | 3.5–4 | **4–4.5** (point 4.25) | Two of the three named additions now exist: the air-gapped design (`DEPLOYMENT-AIR-GAPPED.md`) and the ICON contract (D1, `INTEGRATIONS.md` §2c). Still open: UBI's ES formats, and no performance evidence at UBI volumes. **The paper itself is not written yet — the mark is 0 until it is** |
| 10 | Live demo on masked data (30) | ≈ 21 | **≈ 25** (range 23.5–26) | See the breakdown below |

**Demo breakdown (S.No. 10):**

| Part | Marks | Previous | Now | Why (and what stops the next half-mark) |
|---|---|---|---|---|
| A. Understanding of scope | 4 | 3 | **3.5** | Every module the RFP names has a screen and a suite on `main`. Not 4: external data runs only against the contract stub, and there is no UBI-specific demo script tying M01–M20 to the RFP's flow |
| B. Cited draft ES for a renewal-cum-enhancement case | 8 | 5 | **6** | Built: renewal request type, limits and CBS account-conduct sections, memo template studio, page-anchored citations, a word redline of human edits, HELD sections, Word / PDF export (`e2e_memo_studio` 115/0, `e2e_aicam_memo` 96/0). Missing: **no assessed-limits section in the ES** (the MPBF / turnover / DSCR assessment of record is not read into the memo); the "projections vs actuals" slot holds spread history plus RAROC, not last sanction's projections against today's actuals; no compliance-with-prior-conditions (A5); UBI's ES template not authored; AI CAM has run only on its offline mock provider; the demo case is a new term loan, not a renewal |
| C. Spreading, ratios and limit assessment from scanned financials | 4 | 3 | **3.5** | The limit-assessment gap is closed: twelve governed methods (turnover, MPBF I / II, cash budget, bank cash-flow, trade and non-fund, term-loan DSCR with stress; `e2e_assessment_engines` 87/0). Not 4: **nothing on the shipped stack reads a scanned statement** — origination's OCR default is none and FinExtract's OCR engine is the stub |
| D. Policy / delegation rules, deviation routing, competent authority | 4 | 4 | **4** | Unchanged at full marks; re-verified (`e2e_decisioning` 294/0, `doa_matrix_validation` 90/0, `exposure_norm_escalation` 95/0, `eligibility` 34/0, `auto_decisioning` 76/0) |
| E. Guardrails: hallucination blocking, citations, numeric consistency, human edit with redline, audit | 4 | 3 | **3.5** | The redline gap is closed, and C1–C5 are on `main`: prompt fence and answer screening (`e2e_prompt_injection` 87/0), egress allow-list, case isolation (151/0), controlled abstention (52/0), telemetry, the evaluation harness. Not 4: the numeric check confirms a figure is **present** in the package, not that it is **attributed** to the right metric; non-numeric grounding is AI CAM's model judge, which has only run on mock |
| F. Architecture, security, ICON / CBS integration, HA / DR, sizing | 3 | 1 | **2.25** | ICON adapter (D1, 61/0), CBS conduct (D2, 31/0), PostgreSQL HA / DR with failover and PITR drills, session / SSO / open-path hardening, GPU sizing method. Not more: ICON and CBS are reached only through contract stubs; no application sizing or load test; HA excludes the AI CAM, FinExtract and Auto-scoring modules that produce the ES and the spread |
| G. Implementation methodology, team, risk | 3 | 2 | **2** | Corporate: a UBI implementation plan, team CVs and a risk register are bidder documents |

**What the product alone can earn:** about **29** of the 35 marks for the approach paper and demo (4.25 + 25), up
from about 24.5. The other 65 marks (S.No. 1–8) are credentials. **The bid qualifies (70 or more) only if the bidding
entity brings about 41 or more marks of references, staff and certifications** — down from about 46.

## 2. Functional coverage, M01–M20 (Annexure Z)

| Module | Previous | Now | Evidence on `main` | Still missing |
|---|---|---|---|---|
| M01 Branch portal, origination, deal structuring | Comply | **Comply / Partial** (stricter read) | Origination, facilities / sublimits / interchangeability, group / joint / syndication / FI structures, eligibility, customer portal (RFIs and uploads) | No branch / RO / ZO organisation dimension: no branch code on the application, no branch-scoped pipeline or MIS. The portal answers RFIs; customers cannot submit applications through it |
| M02 Documents, AI classification, integrity | Comply / Partial | **Comply / Partial** | Classification and doc-intel; E1 integrity — malware check, PDF tamper indicators, UDIN format check, validity rules, quarantine (`e2e_document_integrity` 68/0) | Live UDIN verification (needs an ICAI provider); a real AV engine is the Bank's to plug in; no pixel-level forgery analysis of scanned images |
| M03 Borrower, promoter, group due diligence | Comply | **Comply / Partial** (stricter read) | KYC / CDD tiers, UBO graph, dedup and negative list, AI group identification, the D3 connector hub (98/0), company intelligence | Screening is a labelled self-screening stand-in; every MCA / CIBIL / CRILC / litigation provider is a contract stub; Company Intelligence does not yet read the hub's landed records; no individual promoter / guarantor subject |
| M04 Policies, rules, regulatory guardrails | Comply | **Comply** | Dual-signed rule packs, master-data maker-checker, FIELD_POLICY, jurisdiction overlays, policy & circular library with cited answers (41/0), eligibility policy (34/0), decline-only automated decisioning (76/0) | UBI's Loan Policy, DoP and eligibility norms to author (configuration over a governed path) |
| M05 Spreading, analysis, projection validation | Comply | **Comply / Partial** (stricter read) | FinExtract adoption, cell provenance, SIMULATED refusal, ratio library, projections engine and Monte Carlo (167/0, 17/0) | No validation of a prior sanction's projections against achieved audited figures (no achievement / variance computed anywhere); scanned spreading needs an OCR engine configured |
| M06 Pricing, RAROC, charges | Comply | **Comply / Partial** (stricter read) | RAROC pricing, optimiser, concession L1 / L2, price-of-record acceptance, RAROC projected vs actual (188/0, 227/0) | No charges / fee schedule: processing fees, commitment charges, LC / BG commission, penal charges are not computed, governed or carried into RAROC |
| M07 Facility assessment engine | Partial | **Comply** ↑ | Governed `ASSESSMENT_METHOD` engine with twelve methods, append-only pinned versions, maker ≠ confirmer (87/0); exposure-norm escalation (95/0); drawing power | The assessment is advisory and stops at the case view: the ES and credit proposal do not quote it; method parameters are illustrative until UBI sets them |
| M08 Workflow, delegation matrix, routing | Comply | **Comply** | Workflow engine with evidence-closed stages, DoA on the deal total, committee quorum, norm escalation, reason-code masters, scoped DoA, SLA notices, owner-only withdrawal, RM reassignment | Decide / send-back / amendment dialogs cannot pick a reason code yet (API only); four masters missing from the Master Data catalogue |
| M09 Collateral, security, covenants | Comply | **Comply** | Collateral intelligence and journey, perfection, market data, covenant library / tracking / AI extraction with human confirm (267/0, 126/0, 93/0) | CERSAI / ROC filing is a tracked step only |
| M10 Sanction communication, documentation, post-sanction | Comply | **Comply** | Document generation with clause surgery and confirm lock, CAD by product × security, MER, limit release, lifecycle notices to the applicant (68/0, 94/0) | E-sign / e-stamp is a facade; a screen decline cannot carry a reason code, so the applicant notice shows "[reason text not stated]" |
| M11 Third-party / vendor reports | Partial | **Partial** | E2 report intelligence: findings quoted on a page, cross-report triangulation, confirm by a second person, observation tracker, multiple-banking record (70/0) | Vendor empanelment is not built (onboarding, validity, panel, rotation, TAT / quality); a report's issuer is not checked against an empanelled vendor |
| M12 ICON internal rating and enterprise risk models | Partial | **Comply / Partial** ↑ | D1 adapter for the bank's own rating system as rating of record: readiness, mapped request with log, idempotent ingest, override / fallback maker-checker, grade migration (61/0); calibration pins (93/0); Auto-scoring; ERM export | Shown against the contract stub; ICON's endpoint, field map and grade equivalence are deployment configuration; the lane-switch masters are not in the Master Data catalogue |
| M13 Automated ES / CAM and committee synopsis | Comply | **Comply** | AI CAM narrative on CPS figures with page-anchored evidence, redline, HELD sections, Word / PDF export; memo template studio; group combined proposal; committee voting | UBI's ES format to author in the studio; no narrative run under a real model yet; no cross-deal committee agenda / minutes artefact |
| M14 Industry, company, value-chain, project intelligence | Partial | **Partial** | Project finance (waterfall, DSCR / DCCO, LIE triangulation); company and industry view from the Bank's own records (29/0) | Company view states filings / charges / litigation as not stated (does not read the D3 hub); value-chain concentration has no source; no external industry-research feed |
| M15 Monitoring, EWS, adverse intelligence | Comply | **Comply** | EWS on covenants, ratios, DPD, grade and CBS account conduct, escalation to collections, adverse-media review queue | Adverse intelligence (news, litigation, CRILC) is reviewed by people but does not raise an EWS signal; the news pull is simulated |
| M16 Document AI, cross-lingual | Comply / Partial | **Comply / Partial** | E3: detected language per block, tables kept as rows and cells, glossary-governed translation beside the original, verify by a second person, cited Q&A across the deal's documents (75/0) | No Indic accuracy evidence (suites use a scripted phrase table); translation needs a configured model; tesseract runs without a language argument |
| M17 Knowledge repository, decision memory, search | Partial | **Comply** ↑ | Decision memory over past decisions, amendments and closures with scoped search, related entities, precedents, analytics and cited answers (47/0); policy library (41/0) | Lexical (BM25) retrieval only; prose answers need a model; the library ships empty for UBI's policies |
| M18 External data connectors | Partial | **Partial** | D3 hub: governed provider registry and routing, approved-host egress, quota and cost, call log, DMS evidence before parsing, eight domain connectors (98/0) | No live MCA / CIBIL / CRILC / GSTN / AA / litigation / news subscription; each real source needs an adapter into the hub's contract; AA consent is a handle, not a consent flow |
| M19 RM opportunity intelligence / NBA | Comply / Partial | **Comply** ↑ | Book-wide next-best-action on the governed `OPPORTUNITY_SCORING` master, every factor explained, TAKEN / DISMISSED with a reason, verified conversions (47/0) | Weights are illustrative; deterministic rules, no propensity model; value-chain leads off as shipped |
| M20 MIS, dashboards, admin | Comply | **Comply** | Portfolio dashboard and MIS, ad-hoc reports, TAT, exports, branding, API usage, AI telemetry, data protection, nomenclature (66/0, 29/0, 95/0) | CSV export only on `main`; no dashboard designer; user administration through ACTOR_ROLE or the Bank's IdP |

**Summary: 10 Comply, 7 Comply / Partial, 3 Partial, 0 Not comply.** Seventeen of twenty modules comply in full or
in part, well above S.No. 3's 60% coverage test once a client certifies it.

## 3. Demonstration-protocol risks (X.2 non-compensable: the bid fails regardless of marks)

| Risk | Previous | Now | Position, and what to do before the demo |
|---|---|---|---|
| Unauthorised credit action or write-back | Strong | **Strong** | The advisory invariant is enforced and asserted (`e2e_smoke` 549/0, `prompt_injection` 87/0); person-only gates refuse SERVICE and AI principals by kind. **Run the demo on ENFORCED auth (or the Bank's IdP):** the shipped PERMISSIVE posture trusts a client `X-Actor`, so an evaluator could act as any persona |
| Another case's data disclosed | Medium | **Medium** | `e2e_case_isolation` (151/0) proves no AI prompt carries two cases. But AI CAM's named peer benchmark is ON as shipped and prints other borrowers' signed figures in the memo, and general case reads are not book-scoped. **Switch the peer benchmark off for the demo** and say in the narration that precedents show other decisions by design |
| Transmission to a prohibited endpoint | Medium | **Strong** ↑ | Egress allow-list on the LLM / OCR / SCAN / DATA channels, refused before any byte leaves; air-gapped default proven by `airgap_check` (46/0). Residual: AI CAM's own model host can be changed in one step inside the module |
| An embedded document instruction bypasses policy (prompt injection) | Gap | **Medium** ↑ | Fence and answer screening across eight capabilities with planted instructions; figures, status, permissions and routing byte-identical (87/0). Not Strong: the screen is pattern-based (a paraphrase is missed), Helix does not screen the imported AI CAM narrative, and no real model has been tested. **Screen the AI CAM import and rehearse an adversarial document pack** |
| Silent material arithmetic error | Strong | **Strong** | No GenAI in the figure path; assessment schedules derived by hand in the suite; ungrounded figures refused. Residual: correctness rests on e2e scenario values, not unit tests |
| Missing-information, contradictory-evidence and adverse-policy scenarios (controlled abstention) | Partial | **Strong** ↑ | Scripted MISSING / CONFLICT / POLICY abstentions across four capabilities on provider none and a live-shaped model (52/0); cited-or-abstain answers; AI CAM's NEEDS_INFORMATION. Activate an eligibility policy before the demo (the seed is inactive) and build a ready-made adversarial pack |

## 4. Priority actions, by marks at stake

1. **Credentials: 65 marks.** Assemble the bidder's references (S1–S5), HR certificate, CVs and certifications. Without
   about 41 of them the bid cannot reach the 70 minimum, whatever the product does.
2. **Write the approach paper (S.No. 9, up to 4.5).** The mark is 0 until it exists. It can cite the air-gapped design,
   the HA / DR drills, the ICON contract and the evaluation harness.
3. **Demo B (2 marks open of 8):** read the assessment of record into the ES; a true projection-vs-actual comparison;
   prior-condition compliance (A5); author UBI's ES template; a rehearsed renewal-cum-enhancement case on masked data;
   a run under the demo model (D5a).
4. **X.2 before the demo (pass / fail):** ENFORCED auth; peer benchmark off; PromptSafety on the imported AI CAM
   narrative; an adversarial document pack (missing, contradictory, hostile); an active eligibility policy.
5. **Demo C, E, F (about 2.25 open):** a real OCR engine on a scanned statement; figure attribution in the numeric check;
   application sizing and a load suite (Theme S); a live or rehearsed ICON / CBS connection.
6. **Functional partials:** M11 vendor empanelment; M14 company view reading the D3 hub; M18 live subscriptions;
   M06 charges schedule; M05 projection validation; M01 branch / RO / ZO dimension; reason-code pickers in the decide
   dialogs; the missing masters in the Master Data catalogue.

## 5. Week-2 work not yet counted

Built on branch `w2-integration`, under review, not yet on `main`. Each item lifts a row only once merged and green
in a full regression.

| Lane | What it adds | Rows it would touch |
|---|---|---|
| a | Automated-decline override, appeal and impact preview before activation | M04, M08, Demo D |
| b | Automated-lane monitoring: kill switch, QA sample, drift alerts | M04, M08 |
| c | Asset Quality Dashboard, Excel / Print export, governed report datasets, scheduled sends, BI read access | M20 |
| d | Configurable external-data domains (with a Bahrain pack), real-time screening landed through the hub | M03, M18 |
| e | Sign-in policy, lockout and step-up, OAuth2 client credentials, tokenised test-data export (masked-data demos), protected PDF export, SAST / dependency / ZAP jobs, User Access & Activity report | Demo F, M20, S.No. 8 |
