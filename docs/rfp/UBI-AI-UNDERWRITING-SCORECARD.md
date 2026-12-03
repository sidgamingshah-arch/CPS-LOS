# UBI RFP — AI-Assisted Credit Underwriting Platform: Helix self-score

**Source:** UBI Procurement Department, RFP for Selection of Service Provider for AI-Assisted Credit Underwriting Platform.
- Technical score per Annexure X: 100 marks, with a minimum qualifying score of 70.
- Selection is QCBS 70:30.
- Functional scope is M01–M20 (§8.4 / Annexure Z).

**Basis:** what the product does today (branch `claude/amazing-mayer-kaCZy`, PR #35). Marks for bidder credentials depend
on the bidding entity's documents, which are not in the repo, so those rows are marked **corporate**. Under rule (a), the
Bank awards marks only against verifiable documents or a live demonstration.

## 1. Technical score (Annexure X.1)

| # | Parameter (max) | Helix today | Likely marks | What decides it |
|---|---|---|---|---|
| 1 | AI credit / CAM implementations in India, last 5 yrs (15) | Product has none on record; PoCs are not counted | **corporate** (0 if none) | POs and go-live certificates from SCB / AIFI clients (5 marks each) |
| 2 | Enterprise GenAI (LLM / RAG / agentic) in BFSI India (10) | none on record | **corporate** | 2.5 marks per go-live |
| 3 | Similar solution covering >60% of M01–M20 for a Bank / FI (10) | Coverage is there: 12 modules comply, 8 partial (section 2) | **0 until a client certifies** (6 for one, 10 for two) | A client-certified, module-wise scope |
| 4 | On-prem / bank-controlled deployment with GPU in BFSI (5) | Docker / on-prem ready; no GPU-hosted model; no reference | **corporate** | References |
| 5 | Policy / rules engine with DoP / deviation routing in banks (5) | Built: dual-signed rule packs, DoA router, committee quorum, deviations | **corporate** (references) | POs and go-live certificates |
| 6 | AI / ML / data / credit staff on payroll (5) | — | **corporate** | HR certificate |
| 7 | Key resources: PM, SA, credit SME, AI lead, data lead (10) | — | **corporate** | CVs |
| 8 | CMMI / ISO 27001 / ISO 42001 (5) | — | **corporate** | Certificates in the bidder's name |
| 9 | Approach paper (5) | Strong: an advisory-AI architecture with deterministic figures and enforced human gates matches §8.1 almost word for word | **3.5–4** | Add an air-gapped design, ICON integration and UBI ES formats |
| 10 | Live demo on masked data (30) | See the breakdown below | **≈21** | Gaps B, E and F |

**Demo breakdown (S.No. 10):**

| Part | Marks | Helix | What decides it |
|---|---|---|---|
| A. Understanding of scope | 4 | 3 | |
| B. Cited draft ES for a renewal-cum-enhancement case | 8 | 5 | AI CAM drafts the narrative around CPS figures of record with verified citations. Missing: account-conduct data from CBS, a projection-vs-actual section in the ES, and UBI's ES template |
| C. Spreading, ratios and limit assessment from scanned financials | 4 | 3 | FinExtract and spreading with cell provenance; OCR through tesseract / http. Limit assessment (MPBF / drawing power) is only partly covered |
| D. Policy / delegation rules, deviation routing, competent authority | 4 | 4 | DoA on the deal total, committee mode, CAD deviations L1 / L2, SoD |
| E. Guardrails (hallucination blocking, citations, numeric consistency, human edit with redline, audit) | 4 | 3 | Citations are verified, figures are deterministic and AI output never moves them (asserted in e2e), the audit trail separates HUMAN / AI / SYSTEM. Missing: a true redline view of human edits |
| F. Architecture, security, ICON / CBS integration, HA / DR, sizing | 3 | 1 | ICON is not integrated. CBS exists only as the canonical ingest adapter. No HA / DR design or GPU sizing |
| G. Implementation methodology, team, risk | 3 | 2 | Corporate |

**What the product alone can earn:** about 24.5 of the 35 marks for the approach paper and demo. The other 65 marks
(S.No. 1–8) are credentials. **The bid qualifies (70 or more) only if the bidding entity brings about 46 or more marks of
references, staff and certifications.**

## 2. Functional coverage, M01–M20 (Annexure Z)

| Module | Status | Evidence in Helix | Gap |
|---|---|---|---|
| M01 Branch portal, origination, deal structuring | **Comply** | Origination; facilities, sublimits and interchangeability; group / joint / syndication structures; customer portal | Branch-specific screens |
| M02 Documents, AI classification, integrity | Comply / Partial | Document classification, doc-intel, the NO_SOURCE_TEXT honesty rule | Tamper / forgery detection |
| M03 Borrower, promoter, group due diligence | **Comply** | KYC / CDD tiers, UBO graph, screening with disposition, AI group identification, dedup and negative list | — |
| M04 Policies, rules, regulatory guardrails | **Comply** | Versioned dual-signed rule packs, master-data maker-checker, FIELD_POLICY, jurisdiction overlays | Codifying UBI's Loan Policy (configuration) |
| M05 Spreading, analysis, projection validation | **Comply** | FinExtract batch adoption, cell provenance, SIMULATED refusal, ratio library | Projection-vs-actual validation report |
| M06 Pricing, RAROC, charges | **Comply** | RAROC pricing, optimiser, concession L1 / L2, RAROC projected vs actual | Charges / fee schedule engine |
| M07 Facility assessment engine | Partial | Drawing power, limit tree, exposure norms | WC assessment methods (MPBF / turnover / cash budget) as a governed engine |
| M08 Workflow, delegation matrix, routing | **Comply** | Workflow engine with evidence-closed stages, DoA committee quorum, SoD everywhere, owner-only withdrawal, RM reassignment | — |
| M09 Collateral, security, covenants | **Comply** | Collateral intelligence (type-aware extraction, LTV revaluation), covenant library, tracking, AI extraction with human confirm | — |
| M10 Sanction communication, documentation, post-sanction | **Comply** | Document generation with clause surgery and a confirm lock, CAD checklist by product × security, MER, limit release | — |
| M11 Third-party / vendor reports | Partial | Valuation / legal / insurance extraction through collateral intelligence | Vendor empanelment and report-tracking workflow |
| M12 ICON internal rating and enterprise risk models | Partial | Own scorecard rating with calibration pins, Auto-scoring, PD calibration import, ERM export feed | **ICON integration not built** |
| M13 Automated ES / CAM and committee synopsis | **Comply** | AI CAM narrative grounded on CPS figures, credit proposal, group combined proposal, committee voting | UBI ES formats (template configuration) |
| M14 Industry, company, value-chain, project intelligence | Partial | Industry headwinds / tailwinds in the client planning template, macro overlays, peers | Value-chain and project-finance intelligence |
| M15 Monitoring, EWS, adverse intelligence | **Comply** | EWS agent, adverse-media screening, covenant breaches, Customer-360 | — |
| M16 Document AI, cross-lingual | Comply / Partial | Translate / normalise in doc-intel; OCR providers | Indic-language accuracy evidence |
| M17 Knowledge repository, decision memory, search | Partial | Precedents, grounded copilot, full audit history | An enterprise repository with search over past sanctions |
| M18 External data connectors | Partial | Canonical ingestion contract; screening-vendor, CRM, bureau and core-banking adapters | Live MCA / CIBIL / GSTN / AA subscriptions |
| M19 RM opportunity intelligence / NBA | Comply / Partial | Client planning template: cross-sell whitespace, wallet sizing; next-action callout | Book-wide opportunity scoring |
| M20 MIS, dashboards, admin | **Comply** | Portfolio MIS, Portfolio-360, TAT reports, master-data administration, nomenclature | — |

**Summary: 12 Comply, 8 Partial, 0 Not Comply.** That is more than 60% of the modules, so Helix meets S.No. 3's
coverage test once a client certifies it.

## 3. Demonstration-protocol risks (X.2 non-compensable: the bid fails regardless of marks)

| Risk | Helix position |
|---|---|
| Unauthorised credit action or write-back | **Strong.** The advisory invariant is enforced and asserted in e2e: AI never moves a figure of record, and every gate is a named human |
| Another case's data disclosed | Medium. The copilot is persona-scoped; cross-case isolation is not separately tested |
| Transmission to a prohibited endpoint | Medium. The LLM provider is governed (config / LLM_CONFIG); the egress allow-list is not enforced in code |
| An embedded document instruction bypasses policy (prompt injection) | **Gap.** No injection test suite exists. Build one before the demo |
| Silent material arithmetic error | **Strong.** Every figure is deterministic; narratives quote figures verbatim |
| Missing-information, contradictory-evidence and adverse-policy scenarios (controlled abstention) | Partial. NO_SOURCE_TEXT and NOT_STATED honesty exist; a scripted abstention demo is needed |

## 4. Priority actions, by marks at stake

1. **Credentials: 65 marks.** Assemble the bidder's references (S1–S5), HR certificate, CVs and certifications. Without
   about 46 of them the bid cannot reach the 70 minimum, whatever the product does.
2. **Demo B (8 marks):** UBI ES template; renewal-cum-enhancement with account conduct (a CBS feed) and projection-vs-actual.
3. **Demo F (3) and S.No. 4 (5):** ICON and CBS integration design, HA / DR, and an on-prem GPU sizing for a local model
   (Annexure W).
4. **Demo E (4) and the X.2 risks:** a redline view of human edits on AI drafts, a prompt-injection test pack,
   scripted abstention cases, and the egress allow-list. Finish the recorded-model lane (D5) so the guardrails are
   proven under a real-shaped model.
5. **Functional partials:** M12 ICON adapter, M07 WC assessment engine, M18 live bureau / MCA / GST / AA connectors,
   M17 sanction-memory search, M02 tamper checks.
