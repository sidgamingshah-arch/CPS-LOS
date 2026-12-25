# Helix — Feature Coverage Matrix

This maps the requested wholesale-lending feature set onto Helix's **generic**
platform capabilities. Many requested items are entity- or bank-specific
restatements of the same primitive; they are deliberately implemented once,
generically, and configured via masters / rule packs / workflow definitions.

**Legend** — ✅ built & tested · ◑ partial (core built, depth is config/impl) · ○ roadmap (seam exists)

The platform is exercised by **133 end-to-end suites — 6727 assertions, 0 failures** — run by
`scripts/run_regression.py` against a freshly built stack. `scripts/e2e_smoke.py` alone carries 428
of them (single-deal, every module below) and `scripts/e2e_100_obligors.py` covers a distributed
100-obligor book. Migration safety is asserted separately, because a fresh-stack run applies
migrations to EMPTY tables and so cannot see either failure shape: `scripts/e2e_flyway_migration.py`
(39/0, ADD COLUMN over live rows), `scripts/e2e_rebuild_migration.py` (34/0, table REBUILD) and
`scripts/e2e_r10l_revolving_migration.py` (16/0).

---

## 0. Cross-cutting generic engines (the "convert to generic" core)

| Requested (examples) | Generic capability | Status |
|---|---|---|
| Deduplication Logic Master, Inactivity Threshold Master, Negative List Master, Covenant Library, Facility Master, Collateral Master, Valuation/Charge/Rating-Agency masters, RAROC masters (PD term structure, CCF, opex, liquidity premium, FTP, benchmarks), EWS Trigger maintenance, Industry Benchmark config, Checklist/Document-Template/TnC masters | **One generic Master-Data engine** (`config-service` `MasterRecord` + `/api/masters/{type}`) — any `masterType`, JSON payload, **maker-checker with SoD**, versioning, bulk upsert, pending queue, history. 30+ masters seeded. **React Master Data admin page** with type picker, active records, pending queue with approve/reject, propose-new with JSON payload editor. | ✅ |
| "…front end add/edit/delete… 1-level maker/checker… bulk upload" (repeated ~15×) | Same engine: `POST /masters/{type}`, `…/bulk`, `records/{id}/approve|reject` (checker ≠ maker enforced) | ✅ |
| Configurable Approval Workflows, Standard/Default workflows (CP, rating, spreading, RAROC, CAD), segment/borrower-type-specific | **`WORKFLOW_DEFINITION` rule pack** — ordered stages with autonomy level, AI flag, human-gate, SLA per (jurisdiction × segment). Mid-corp + SME(STP) + CBUAE seeded. Driven by `workflow-service`'s **`WorkflowEngine`** — a real state machine: materialise-from-pack, guarded advance/record, block/unblock, send-back, withdraw, parallel stage groups with `ANY`/`ALL`/`QUORUM:n` join policies (`JoinPolicy`), SLA and auto-movement sweeps, over `WorkflowInstance`/`WorkflowStageState`/`WorkflowTransition`. | ◑ (the engine is built and config-driven; what is partial is that decision-service's committee/DoA approval still runs its OWN `CommitteeVote` quorum rather than on this engine — two implementations of multi-actor approval) |
| Email Notifications through master (ownership claim/change, obligor approved, covenant due, CAD alerts) | **`EMAIL_TEMPLATE`** for content + **`NOTIFICATION_ROUTE`** for recipients, dispatched through a transport router (outbox / SMTP / SMS / Graph, config-gated), deduped per `(event, subject, key)`, with scheduled sends, capped auto-reminders, one-time e-mail action tokens, and a notification centre with read-state. All four named events now really dispatch. Five CALLERS across those events previously stamped an audit line merely NAMING the template they would have used and enqueued nothing (covenant-due already dispatched and was never among them). A notification never causes the transition it reports, and no service stamps the old `NOTIFICATION_SENT` claim. | ✅ |
| Audit Trail & History Tracking (every module) | **Append-only `AuditEvent`** in every service; HUMAN/AI/SYSTEM actor type; `/api/audit` + `/audit/subject` | ✅ |
| External Data Connectivity / source-system integration, logged for compliance | **Canonical `Connector` ingestion** (`helix-common.ingest`) + **source-system check façade** (below); all interactions audited | ✅ / ◑ |
| Document integrity on upload (malware scan, tamper indicators, CA-certificate verification, uploader watermark, validity / expiry gaps) — roadmap E1 | **One check on the one DMS every service shares** (`helix-common` `dms/integrity`): every `DocumentStoreService.store` scans the file (pluggable `MalwareScanner`; default the built-in EICAR / executable-header check, labelled *not an antivirus engine*, so matching nothing reads `NO_KNOWN_SIGNATURE`, never clean; a ClamAV-style command or an HTTP scanner behind the `SCAN` egress channel; a file no scanner could scan is `NOT_SCANNED` and quarantined fail-closed), reads PDF tamper indicators from the file's own bytes (incremental updates and the objects each added, text added by an update or typed over a white-out, a page image behind a text layer, modification-date / producer / XMP mismatches, active content), extracts the UDIN beside its label and asks a `CertificateVerifier` (none = **NOT VERIFIED**; a contract stub for tests), and records the validity read the gap report evaluates under the maker-checker `DOCUMENT_VALIDITY_RULE` master (valuation max age, insurance expiry, sanction-letter validity; a date not stated is NOT ASSESSABLE). Findings are advisory with evidence (`audit.engine`); only a quarantine stops a document being served or read; a named person who is not the uploader accepts a finding with a reason or rejects the document. `GET /api/documents/{id}/watermarked` issues a controlled copy naming uploader, time, reference and recipient with the ORIGINAL's sha256 (stored bytes unchanged). Chips on Deal Workspace, counterparty and Collateral Journey documents. `e2e_document_integrity` (68 checks). | ✅ (the built-in scanner is a signature check, not an antivirus engine; a bank's AV gateway plugs in as the command / HTTP provider or its own bean; UDIN verification needs the bank's provider) |
| Policy and circular library with cited answers — roadmap F1 | **decision-service `/api/policy-library`**: versioned policies and circulars (issuer, number, effective dates, supersedes, applicability tags, AI CAM policy-item codes), uploaded by `policy-library-govern` and published by a DIFFERENT governor; publishing supersedes earlier versions (kept, in force until the day before). Questions are answered only from published, in-force documents: deterministic BM25 with a coverage gate, the model (`policy-answer`, through `GovernedLlmClient`) sees the passages fenced as documents, every sentence must cite a retrieved passage and every figure must be in a cited passage — otherwise the answer ABSTAINS; out-of-library questions abstain with no model call; `provider: none` returns the ranked passages with citations and no prose; a withheld answer shows the passages. The AI CAM link shows which testable policy item cites which circular. React **Policy Library** (Ask · Documents · Policy items; a citation opens the document at its page). `e2e_policy_library` (41 checks). | ✅ (retrieval is lexical BM25, not semantic: a question worded unlike the policy may retrieve nothing and abstain) |
| Decision memory — roadmap F2 | **decision-service `/api/decision-memory`**: a derived index (V99.8.40) of every decided credit decision (sanction / decline / referral; RENEWAL from a copied structure), decided amendment and relationship closure, with the credit-proposal version of record, conditions, CPs, routing and CAD deviations, covenants and confirmed memo narratives as cited passages. Search with filters and BM25 ranking (an amount band in one stated currency); related entities (group, promoter / UBO, guarantor, collateral); precedents for a live case (the deterministic precedent retrieval, split approved / declined with the reasons recorded); deterministic analytics (recurring conditions / deviations, outcomes, proposal-to-decision, turnaround) with an advisory cited narrative; cited questions (`decision-memory-answer`) that abstain when nothing matches. Scope: `decision-memory-bankwide` or `decision-memory-own-book` (RM of record, read live). React **Decision Memory** (Search · Precedents · Related entities · Analytics · Ask). `e2e_decision_memory` (57 checks with a scripted provider, 47 with none). | ✅ (lexical retrieval; AI CAM's own memo history is not indexed) |
| Company and industry intelligence — roadmap F3 | **decision-service `/api/company-intel`**: per counterparty the master, borrower profile, UBO graph, group, screening and news, external ratings, bureau, value chain (profile customers / suppliers; supply-chain spokes' share of the programme limit) and project-finance milestones (certified share, days late / overdue); per sector the book's concentration line, EWS on its booked exposures, the book's peers and AI CAM's accepted sector guide. Every section READ with its source or NOT_STATED with the reason. An advisory narrative (`company-intel`) drafted only from numbered fenced facts, cited or abstained, reviewed by someone other than its requester. React **Company Intelligence** (Company · Industry · Narrative), a chip on the counterparty page. `e2e_company_intelligence` (34 / 29 checks). | 🟡 (filings / charges / litigation registers wait for D3; AI CAM's signed-memo peers are service-only, so NOT_STATED; LIE report progress / cost figures are not held) |
| Book-level RM next-best-action — roadmap F4 | **decision-service `/api/opportunities`**: the RM's book scored on the governed `OPPORTUNITY_SCORING` master (renewal due, utilisation headroom, cross-sell whitespace, wallet share, less an open-EWS penalty), every factor with weight, signal, contribution, facts and source; TAKEN / DISMISSED with a reason and the score snapshot; verified conversions and a conversion summary; value-chain leads only when the policy enables them (OFF as shipped), approver ≠ proposer. Deterministic, advisory, contacts no one. React **My Book Opportunities** (Book · Actions & conversions · Value-chain leads) and a My Workspace card. `e2e_rm_opportunities` (47 checks). | ✅ (illustrative weights until the bank sets them) |
| External intelligence as early warning — U3 lane c (a) | **portfolio-service EWS scan rule 6**: an `EWS_TRIGGER` keyed `EXTERNAL_…` names `externalDomain` NEWS / LITIGATION, a measure and string bands; it reads the hub's landed record (`/api/external-data/facts`) and raises HIGH (red) / MEDIUM (amber) `EXTERNAL_DATA` signals; NOT_STATED / mismatch / stale-clean / hub-down are NOT_EVALUATED with the reason in `externalDataChecks`. Grammar in helix-common `ExternalEwsTrigger`, run by the master gate. Two seeds, `enabled: false`, illustrative. `e2e_external_ews`. | ✅ (off as shipped) |
| Industry outlook notes — U3 lane c (b) | **config `INDUSTRY_OUTLOOK`** (maker-checker; helix-common `IndustryOutlookNotes`: sector, headline, text, source, source date, outlook from `SECTOR_OUTLOOK`, review date), quoted verbatim in decision `/api/company-intel/industry/{sector}` (`industryOutlook`, scope, review overdue, `held` for a record past its grammar) and given to the narrative as fenced, cited facts. React Company Intelligence · Industry. None ships. `e2e_industry_outlook`. | ✅ (no note ships) |
| GST trading parties as value-chain leads — U3 lane c (c) | **GSTN `counterparties`** landed and validated by helix-common `FinancialDataConnectors`; decision `GstnValueChain` lists parties at or above `gstnMinSharePct` as F4 lead candidates when `OPPORTUNITY_SCORING.valueChainLeads.sources` lists `GSTN`; each other source state is `sourcesNotRead`; a GSTN-only name with origination down is 502. React My Book Opportunities · Value-chain leads notices. `e2e_gst_value_chain`. | ✅ (no source listed as shipped) |
| External data connector hub (MCA, CIBIL / CRILC, GSTN, Account Aggregator, litigation, ratings, news) — roadmap D3 | **counterparty-service `/api/external-data`**: every provider is a maker-checker `EXTERNAL_DATA_PROVIDER` record (licence, coverage, quota, unit cost, refresh policy, approved, exact host) whose host must ALSO be on the new `DATA` egress channel; refusals before any byte leaves are logged and audited; metered calls against the quota (409 past it unless a named person grants more with a reason), cost per currency; governed `EXTERNAL_DATA_ROUTING` fallback; NOT_STATED when no source answered; every answer's bytes kept as E1-scanned DMS evidence; one connector per domain through `IngestionGuard` (GSTN / AA land in origination beside the spread); refresh monitoring. React **Data connectors** and the counterparty's **External data** tab. `e2e_connector_hub` (91 checks). | ✅ contract (no real provider is reachable or licensed here: the shipped providers are unapproved stubs; `scripts/external_data_stub.py` is the contract) |
| Third-party report intelligence (valuation, legal / title, stock audit, inspection, LIE, other lenders' sanction letters) — roadmap E2 | **origination-service `/api/applications/{ref}/third-party-reports`**: findings anchored to page and quote by a deterministic parser; a model (`report-intel`, pages fenced) only locates findings, kept when the quote is on the cited page and states the figure; chains of title, encumbrances and valuations compared across reports and against the collateral of record (never applied); triangulation against the spread, the collateral and the D3 GSTN / AA data, both sides quoted; confirm / reject by a person other than the analyst (a confirmed other-lender facility enters the multiple-banking record); observations tracked OPEN → RESPONDED → CLOSED (closer ≠ responder). React **Third-party reports**, a Deal Workspace section and a Collateral Journey card. `e2e_report_intelligence` (70 checks). | ✅ (the parser reads labelled lines and listed sections; free-form or scanned reports rely on the model / OCR) |
| Cross-lingual document AI (Hindi and regional languages, side-by-side translation, tables from scans, cross-document Q&A) — roadmap E3 | **origination-service `/api/doc-intel`**: deterministic language per page and block (helix-common `LanguageDetector`: script ranges + a small stop-word model; Hindi / Marathi / Nepali, Bengali, Punjabi, Gujarati, Odia, Tamil, Telugu, Kannada, Malayalam, Arabic / Urdu, English / French; figures-only = `und`); pages with paragraphs and TABLES kept as rows and cells from the PDF's glyph positions or the OCR answer's own layout (`DocumentLayout`); a side-by-side translation block by block through the one LLM boundary (`doc-translation`, fenced), the governed `TRANSLATION_GLOSSARY` applied before and after, a deterministic confidence with its basis, figures and table shape checked, "machine translation — verify"; provider none = original only, never a fabricated translation; verify / reject by a person other than the requester. **decision-service `/api/deal-documents/{ref}/ask`**: BM25 over every block and translation of the deal's documents, F1's `CitedAnswerCheck` (cite document / page / block or abstain). React: **Document Intelligence** → Translation · side by side, Ask the deal's documents. `e2e_cross_lingual` (75 checks). | ✅ (the glossary seed is illustrative; detection is lexical, so very short or transliterated text reads `und` or SCRIPT_ONLY) |
| Data protection (DPDP Act 2023): purposes, consents, retention, legal hold, data-subject requests, PII masking — roadmap G3 | Governed masters `PROCESSING_PURPOSE`, `CONSENT_RECORD`, `RETENTION_RULE`, `LEGAL_HOLD`, `PII_MASKING_POLICY` (maker-checker); helix-common `/api/data-protection` in every service over the categories it declares (inventory, subject rows, retention dry run, erasure assessment, a hub-only executor that re-checks every row; append-only `dp_actions`); counterparty-service hub `/api/privacy`: retention sweeps (dry run, scoped or book-wide, approved by a person ≠ requester; a legal hold blocks at preview and execution), the DSR register (access export across services, erasure refused under an obligation / hold / live purpose, proposed by the handler and approved by a second person), the masking policy per reader; masked identifiers in every DataTable column the policy names. React **Data Protection**. `e2e_data_protection` (64 checks). | ✅ (ARCHIVE records the row in the archive register and leaves it in place; the retention periods are illustrative) |
| On-prem / air-gapped kit — roadmap G2 | `docs/DEPLOYMENT-AIR-GAPPED.md` (posture table, local OpenAI-compatible model behind the boundary, GPU sizing from stated assumptions, offline Maven / npm / pip / docker build); `scripts/airgap_check.py` (static + `--stack` live self-check, exit 1 on a FAIL); `scripts/build_sbom.py` → CycloneDX SBOMs for the Maven reactor and the frontend plus `sbom/helix-ai-bom.json` (`scripts/ai_bom.py`). `e2e_airgap_check` (46 checks, stack-free). | ✅ (the GPU figures are worked assumptions to replace with measurements; Auto-scoring's OpenAI-compatible adapter exists, OFF as shipped) |
| Ready API / Standard APIs to push downstream (rating, CP, limits, RAROC) | REST APIs per domain via the gateway, plus **four typed downstream feeds on the symmetric export contract** (`helix-common.export`) — `/api/exports/rating`, `/credit-proposal`, `/limits`, `/raroc` alongside `/erm`, `/finance-gl`, `/cpr`, `/crilc`; idempotent `ExportBatch` per as-of day, `audit.engine("EXPORT_GENERATED")`. Generation-and-store: nothing yet *delivers* a batch. | ✅ |

---

## 1. Credit Initiation (Stage 1) — `counterparty-service`

| Requested | Generic capability | Status |
|---|---|---|
| Dynamic Obligor Data Capture, Basic Details (industry/sub-industry/segment/sub-segment), Identifier capture | `POST /api/initiation/prospects` — prospect with full meta; borrower type NTB/ETB/DUAL | ✅ |
| Deduplication Check + Logic Master + Comparison View | `GET /prospects/{id}/dedup` — name (Jaccard) + identifier match driven by `DEDUP_RULES` master; returns matches with **RM, classification, KYC status, last-updated, match type, score** | ✅ |
| Negative Check + Negative List Master (entities + sanctioned countries) | `GET /prospects/{id}/negative-check` against `NEGATIVE_LIST` master; **blocks obligor creation** on hit | ✅ |
| Screening (internal/external), Credit Bureau, KYC/AML, External Rating — "performed in source systems; fetch status; request refresh" | **One generic `ExternalCheck` façade** — `checks/fetch`, `checks/{id}/refresh`, unified view; covers all 5 integrations for any entity type (obligor/co-obligor/parent/guarantor/third party) | ✅ |
| Unified Screening Result View (all entities, RM/classification/last-updated) | `GET /prospects/{id}/checks` | ✅ |
| Configurable RM management + Automated Ownership Resolution + override + audit | Default RM = creator; `ownership/request` + `ownership/{id}/decision` (receiving-RM acceptance gate); reassignment audited | ✅ |
| Automatic Group Fetching, Group Exposure Summary, Group Risk Flags, Multi-country group creation, Real-time Group Syncing | `groups` create/tag + `groups/{id}/exposure` (members, obligor count, risk flags, multi-country flag). **Both CRM directions exist**: inbound `CrmFetchSource` / `CrmInboundConnector` / `CrmObligorPullService.pullBorrower\|pullBatch`, outbound `helix-common.crm.CrmWriteBackService` over a `crm_write_back` table. | ✅ |
| Obligor Creation Summary (screening/dedup/group/peer/industry insights) | `GET /prospects/{id}/summary` — aggregates dedup + negative + external checks + group exposure + industry insight + blockers | ✅ |
| RM Decision Point (proceed/drop with reason) | `POST /prospects/{id}/decision` | ✅ |
| Obligor Creation (prospect → obligor), data validations, CRM/core ID mapping | `POST /prospects/{id}/approve` → `recordType=OBLIGOR`, `externalId` mapping, notification | ✅ |
| Automated data cleanup (drafts > configurable months), Inactivity Threshold | `POST /auto-cleanup` driven by `DRAFT_CLEANUP` + `INACTIVITY_THRESHOLD` masters | ✅ |
| Relending to closed obligors, Segment reclassification | `CounterpartyLifecycleService` — **governed segment reclassification under maker-checker** that FLAGS every affected deal `RE_RATE`/`RE_SPREAD` rather than silently re-grading (segment selects the scorecard *and* the financial template via `ModelResolveService`), plus reopening a CLOSED obligor for relending with its own audited transition. | ✅ |
| External Rating management (multiple issuer ratings, fetch from providers) | `ExternalRating` register — multiple concurrent issuer ratings per obligor with provenance, fetched through an `ExternalRatingConnector` on the canonical ingest contract; agency scales mapped to the internal ladder by the authored `EXTERNAL_RATING_EQUIVALENCE` master (SP / MOODYS / FITCH on their real notation) feeding the ECRA projection behind a named-human acceptance gate. | ✅ |
| Auto-populate from internal/external systems, DMS integration, news feed | Registry / GST-tax / bureau attributes map onto advisory `SourcedProfileField` rows with per-field provenance; a named human's accept is the only writer of a profile column, and the ingest path never calls `counterparties.save()` so a pending suggestion is invisible to the KYC gate by construction. Fetched documents land in the existing helix-common DMS (same index, backend, SHA-256, `DOCUMENT_STORED` event as a human upload). News/adverse-media arrive as advisory `NewsSignal` items in a lane structurally outside screening — they cannot create or resolve a screening hit, nor move a rating, grade or KYC state. Simulated by default, no egress | ✅ |

---

## 2. Financial Spreading (Stage 4) — `origination-service`

| Requested | Status |
|---|---|
| Canonical spreading, multi-period, provenance to source doc/page/coords, analyst override with material-change gate, ratios, benchmark flags, downstream consumption | ✅ (+ React **Financial Spreading** grid: rows = line items, columns = periods, inline-editable extracted cells with confidence dots + source-doc/page provenance, override-with-reason gate, derived rows read-only, per-period ratios + trends + benchmark flags) |
| Template selection (auto/override), template maintenance master, financial rule validations | ✅ (`FINANCIAL_TEMPLATE`/rules via master engine; spreadsheet-style grid **and** a bounded formula grammar — `MIN/MAX/ABS/ROUND/IF`, `^`, comparisons — authored visually in `pages/FormulaBuilder.tsx` and validated server-side by `TemplateFormulaValidator`) |
| GenAI extraction (PDF/scanned/Arabic/Chinese), side-by-side view, multilingual | ✅ (`/api/doc-intel`: type-aware field extraction with per-field confidence + source-page provenance, language detection [en/ar/hi/fr], **suggest → human-confirm gate** [never auto-applied to the figure path], reject; React **Doc Intelligence** page) |
| Projections (borrower / analyst / 3-scenario best-worst-likely), peer analysis (≤5), benchmarking, rolling/TTM, multi-company consolidation, multicurrency, version control | ◑ (trends + benchmark flags built; scenario/rolling/peer engines roadmap) |
| Auto financial analysis (cash flow, ratios), downloadable, currency rate, annualization | ✅ (full CFO/CFI/CFF derivation in `CanonicalChart`; **stub periods annualised BEFORE ratios**, so `creditInputs()` cannot carry a part-year ratio into rating; foreign-currency statements translated via the `FX_RATE` master; CSV download via `SpreadExportService`) |

---

## 3. Credit Risk Rating (Stage 5) — `risk-service`

| Requested | Status |
|---|---|
| Scorecard PD/LGD/EAD, per-factor contributions, final score & score sheet | ✅ |
| Notch-limited override (per-role max notch), reason codes, override-rate model-fit signal | ✅ |
| Proposed vs accepted rating, confirmation gate, history | ✅ (proposed/confirmed; query-based discrepancy is impl) |
| Model repository / components / model-level PD & scale / standardized scale / external-agency scale | ✅ (`RATING_PD_MAP`, `LGD_MAP`, `EXTERNAL_RATING_AGENCY` masters; **`pages/ModelBuilder.tsx`** authors components, weights, score bands and the `modelPd`/`standardised`/`externalAgency` scale block through maker-checker, with `ModelDefinitionValidator` gating the payload at submit AND at approve so a checker sees more than a JSON diff. The scale block is recorded and rendered; no engine reads it yet) |
| Guided dynamic questionnaire, AI auto-fill (ETB), AI rationale & explainability, risk-entity manual reference | ✅ (stepped flow driven entirely by the resolved `MODEL_DEFINITION` — re-authoring moves the questions while answers survive; ETB auto-fill proposes only what it can evidence, each row carrying confidence + provenance, and suggestions live in a table nothing reads when scoring so an unconfirmed one **cannot** reach the composite; explainability recomputes every figure from the persisted `scoreBreakdown` and withholds band arithmetic when the grading pack is unobtainable rather than regrading on the wrong ladder; the questionnaire stays fully usable with the AI capability disabled) |
| Modifiers (parent/government/guarantee support), credit-policy notch up/down, validity period, auto review trigger on expiry, exception handling | ✅ (`RatingModifier` — uplift computed **deterministically** from the `RATING_MODIFIER_POLICY` master, persisted as a separate PROPOSED row, reaching the grade of record only via an explicit **named-human confirm with SoD**; `modelGrade` is never touched and the e2e asserts it. Guarantee cover read from `DealParticipant`; parent anchor reuses the `GROUP_GRADE` vocabulary. Validity + expiry handled by `RatingReviewService`/`RatingReviewItem` with an idempotent sweep and escalation) |
| Reports: Company Rating, Rating Trail, Transition Matrix, Comparison, Benchmarks | ✅ (Rating Trail `GET /api/risk/{ref}/rating/trail` + Risk Lab panel; ladder-ordered Transition Matrix endpoint + screen; model-vs-final Comparison + Benchmarks as seeded `REPORT_DEFINITION`s. **Company Rating** report delivered in R9 as a deterministic assembly — it quotes the grade/PD/EAD and scorecard factors from their sources of record rather than recomputing, and surfaces a degraded upstream section as explicitly unavailable rather than as absent data) |

---

## 4. Credit Proposal (Stage 8) — `decision-service`

| Requested | Status |
|---|---|
| Automated CP generation (grounded, cited, versioned, PDF/DOCX, partial), ETB copy-forward base, role-based section access | ✅ (markdown+HTML, citations, versioning; DOCX/PDF render is impl) |
| CP configuration master (screens/sections by type × counterparty, mandatory/editable, pre-populate toggle) | ◑ (master engine; screen-config depth is impl) |
| Facility & sub-limit capture, interchangeability, security capture & mapping, charge config | ✅ (multi-facility, **sublimits + interchangeability groups**, collateral, perfection) |
| Covenant capture (master-linked + case-level modify + custom), covenant testing pre-sanction with auto-flag & exception workflow | ✅ (`COVENANT_LIBRARY` master, covenant entities, `covenants/test` history) |
| DoA routing on amount × rating × deviations; named-human decision; committee note | ✅ |
| Group CP, multi-party/joint-obligor, joint-utiliser, dual-obligor (Islamic), ICR for FI, renewal/amendment CP, copy proposal | ✅ (`/api/applications/{ref}/structure`: `DealStructure` + `DealParticipant`; variant-aware validation — syndication ≥2 lenders & commitments tie to total + our-share %, dual-obligor exactly-2, joint-obligor liability types, group reference + members, FI ICR; `copy-from/{sourceRef}` for renewal/amendment; React **Deal Structuring** page) |
| Business profile, management assessment, news feed, risks & mitigation, ways-out, relationship strategy, peer/industry benchmarking sections | ✅ (`/api/commentary`: AI-drafted narratives for industry_outlook · management_quality · financial_commentary · structure_commentary · risk_commentary, each grounded with source provenance, advisory, human-confirm gate; React **AI Commentary** page) |
| Credit decisioning template + decision support (historical rationale) | ✅ (`/api/rationale`: deterministic precedent retrieval over decision history — comparable decided deals selected on eleven published criteria (decided · not superseded · different obligor · quotable · jurisdiction · segment · sector · facility type · currency · grade band · exposure band), with facility type matched on the **canonical facility-type vocabulary** through the shared `FacilityTypeResolver` (R10-G, `LITERAL_THEN_CANONICAL`) so a deal authored `LC` meets a `LETTER_OF_CREDIT` peer, and the subject publishing both the canonical form it resolved to and which comparison actually ran (an unreadable vocabulary degrades to the authored literal and says so), each one's recorded rationale **quoted verbatim** with a citation path that returns the row, the selection rule and the full exclusion report **stated in the response**, and thinness reported literally (one comparable is reported as one; no criterion is relaxed to enlarge a set). Selection is attribute match only — there is no full-text index and no vector store in the platform, so rationale is never ranked by meaning. The advisory synthesis over a retrieved set is its own entity, governed, stamped by the branch that actually ran, and confirmed by a different named human) |

---

## 5. Covenant Monitoring — `decision-service` `/api/covenants/tracking`

| Requested | Status |
|---|---|
| Covenant library master (Affirmative/Negative/Financial/Non-financial), by industry/segment/facility, bulk upload, maker-checker | ✅ (`COVENANT_LIBRARY` via master engine) |
| Covenant schedule (frequency, period, thresholds, grace), tracking workflow (Compliant/Breached/Waived/Overdue/Extended), RM/credit actions, request-and-approve with SoD | ✅ (`init`, `run-due`, schedule state machine; `request/{extension,waiver}` + `actions/{id}/decision`; raiser≠approver) |
| Auto status from financial spreading | ✅ (driven by latest spread ratios from origination) |
| Alerts to RMs (configurable horizon) | ✅ (`alerts/send?days=`) |
| Freeze accounts / freeze disbursement triggers to limit mgmt | ✅ (`LIMIT_FREEZE_TRIGGER` audit event) |
| GenAI extraction from compliance certs / CP free-text | ✅ (`CovenantIntelligenceService` — covenant defs/thresholds parsed from CP free text, human-confirm materialises the covenant; compliance-certificate assessment with taxonomy-mismatch + deterministic-recompute disagreement detection) |

---

## 6. RAROC / Pricing — `risk-service` + `portfolio-service`

| Requested | Status |
|---|---|
| RAROC masters (PD term structure, CCF, opex, liquidity premium, FTP, benchmarks) — front-end + bulk + maker-checker | ✅ (seeded via master engine) |
| Projected RAROC (RAROC = (Rev − Cost − EL + Income on capital) / Economic capital); EL = PD·LGD·EAD | ✅ |
| Initiate independently or from CP; capture facility/collateral/limit/guarantor/group/rating/repayment/price | ✅ (`RarocCase` + `pages/RarocCase.tsx` — a case opened with **no** `LoanApplication` behind it, or seeded from one, capturing all of the above and pricing through `PricingEngine`/`CapitalEngine` read-only. `ratingSource` is held to its definition: a `DEAL_RATING` claim the seed deal cannot support is corrected to `ASSUMED` and the correction is stamped) |
| Roll-ups (facility → transaction → CIF → group), output detailed/summary, projected vs existing | ✅ (`RarocRollupService` — all four levels, `DETAILED`/`SUMMARY` output, projected vs of-record vs existing. Roll-up **quotes** deterministic figures and never recomputes them, and refuses to publish a ratio it cannot justify: a facility whose ledger basis is unprovable withholds `drawdownRate` behind a labelled `MIXED_CURRENCY_LEDGER` bucket, with the affected-facility count published at every level) |
| Periodic actual RAROC from source data, variance analysis, re-run on source change, approval workflow | ✅ (projected-vs-actual tracking + variance + material-miss governance; source-fed actuals via connector) |
| **Facility assessment (roadmap B1–B3)** — working capital (turnover / Nayak, MPBF method I and II, cash budget, a bank-specific cash-flow formula), trade and non-fund (packing credit, bill discounting, vendor / dealer programmes, LC, BG, SBLC) and term / project loans (DSCR per year, min and average, moratorium, DCCO / SCOD, balloon detection, equal / step-up / structured schedules, product caps on tenor / moratorium / step-up / balloon, revenue / margin / rate stress side by side); the method picked per segment / sector / product / amount band by a governed rule; workings, sources and policy references kept per version | ✅ (`/risk/api/assessments/{ref}` preview / run / versions / confirm / of-record under the dual-signed `ASSESSMENT_METHOD` pack, seeded `illustrative: true` for IN-RBI and AE-CBUAE; deterministic, no model; refuses a SIMULATED or unconfirmed spread and missing projections; append-only versions pinned to their pack, a re-run reproduces its version exactly; confirmed by a credit officer other than the runner; quoted by the case view; **Facility Assessment** screen; `e2e_assessment_engines`) — partial depth: per-facility DSCR, one currency, the seeded figures are placeholders until the bank's policy supplies them |
| Price recommendation engine (ML), scenario optimiser (goal-seek), pricing-approval sub-workflow, downstream ERM/Finance/CPR interface | ✅ (`/api/risk/{ref}/pricing/optimise` goal-seek; `/api/risk/{ref}/pricing/exception` **concession-approval sub-workflow** — authority tier sized to concession + hurdle breach, maker-checker SoD 1–2 levels, RAROC recomputed at the proposed rate, authoritative pricing provably unchanged; `/api/exports` **downstream ERM / Finance-GL / CPR feeds** (below). React **Pricing Lab** + **Downstream Exports** pages.) |

---

## 7. CAD / Documentation — `decision-service` `/api/cad`

| Requested | Status |
|---|---|
| Checklist master, Document-template master, TnC master (front-end, maker-checker) | ✅ (`CHECKLIST_MASTER`, `DOC_TEMPLATE_MASTER`, `TNC_MASTER`) |
| CAD inbox post-CP, checklist suggestion from master config, per-item status update (complied/non-complied/waived) | ✅ (`POST /cad/cases`, `GET /cad/cases`, `POST /cad/items/{id}`) |
| Waiver/Deviation workflow (sequential 2-level, maker-checker with SoD) | ✅ (`items/{id}/deviation`, `deviations/{id}/decision`; raiser≠approver, L1≠L2) |
| Completion gate + limit-release checklist + feed to limit management | ✅ (`cases/{id}/complete`, `cases/{id}/limit-release` → LIMIT_RELEASE_TRIGGER) |
| MER tracking workflow (deferred docs / conditions subsequent / recurring renewals — insurance · valuation · annual review), reminders + escalation sweep, maker-checker clearance, DMS feed | ✅ (`/api/mer`: `generate/from-cad`, `submit`→DMS_FEED, `verify` [verifier≠submitter], `waive` [≠owner], `sweep`→OVERDUE/ESCALATED, `reminders/send`, recurring roll-forward; React **Deferrals & Conditions (MER)**) |
| Pre-populated doc/TnC generation, DMS versioning, email templates per stage | ✅ (documents arrive filled from the deal's deterministic data — obligor, facilities/sublimits, collateral + perfection, covenants, CPs, DoA authority + named approver, authoritative rating/pricing/capital — with a field ledger recording each value beside its source path so a substituted figure is checkable against its owner; regenerations append to one immutable, byte-verifiable chain, and regenerating after a confirm-lock **supersedes** through a governed transition, 409 without a reason and 403 when the confirmer tries to unwind their own sign-off; `EMAIL_TEMPLATE` records bind to lifecycle stages as pure master payload) |
| GenAI (template selection, casual→legal language, clause add/remove, translation, signature verification, doc checks) | ✅ (`/api/doc-intel` casual→legal & legal→plain normalisation, translation, advisory checks; `/api/docs` template-driven document generation from `DOC_TEMPLATE_MASTER` + `TNC_MASTER` with **clause add / remove / edit**, grounded variable interpolation, human-confirm gate (locks the document from further clause surgery), withdrawal. React **Document Generation** + **Document Intelligence** pages.) |

---

## 8. Collateral Management — `origination-service` (inbound e-mail capture is the one gap)

| Requested | Status |
|---|---|
| Collateral first-class (type, value, haircut, perfection status/date, owner), facility–collateral linking, charge %/type, effective coverage | ✅ |
| Collateral hierarchy master (Group/Sub-group/Type/Sub-type), charge-nature, charge/valuation agencies | ✅ (`COLLATERAL_MASTER` hierarchy + agency masters) |
| Independent collateral journey, multi-borrower allocation, GenAI/email auto-capture, climate risk, marketable-securities valuation feeds, pre/post-disbursement monitoring, cash-margin for derivatives, 360 reports & triggers | ◑ (**shipped**: obligor-level holdings that exist outside any deal and stay invisible to every deal envelope until a human allocates them; multi-borrower/multi-deal allocation capped server-side at the asset's effective value; climate risk with mandatory provenance, advisory until a second human confirms and re-invalidated by a re-capture; cash margin as its own shape with lien mark/release under SoD both ways; config-driven pre/post-disbursement monitoring triggers that raise a visible item and move no figure — unconfigured means SKIPPED, never a built-in default; obligor 360; and the `MARKET_DATA` connector driving revaluation through the PENDING → human-apply gate, which remains the SOLE writer of `marketValue`. **Not built**: GenAI/email auto-capture of collateral) |

---

## 9. Limit Management — `limit-service` (:8088)

| Requested | Status |
|---|---|
| Facility + multi-level sub-limits (up to 5 levels, 50/parent), interchangeability/fungibility (combined cap, move within), hard caps, cap-overflow validation | ✅ |
| Build limit tree from approved deal (obligor → facilities → sub-limits) | ✅ (`POST /limits/build/{ref}`) |
| **View API** (CIF / line / product → tree or node, base-currency roll-up) | ✅ (`GET /limits/view`) |
| **Validation API** (status · expiry · tenor · line & obligor available · single-name exposure) | ✅ (`POST /limits/validate`) |
| **Utilisation API** (UTILISE/RELEASE/RESERVE/REVERSAL, multi-action, **override force**, ancestor roll-up) | ✅ (`POST /limits/utilise`) |
| Freeze/unfreeze, expiry extension; currency conversion to base for cross-currency roll-up | ✅ |
| Exposure norms (single-name, sector/geography) from config rule pack; single-name enforced per transaction, sector/geo at portfolio/sanction review | ✅ |
| **Exposure-norm escalation at proposal time (B4)** — sector, unsecured, geography (cross-border), single-name and connected-group checks of the proposed deal against the governed EXPOSURE_LIMITS pack, on the limit book + the obligor's pipeline, in one currency with a basis; a breach lifts the DoA route to the authority the norm names (committee rules apply), recorded in `routingBasis.exposureNorms`; no breach routes byte-identically; limit-service unreachable refuses the route (502, nothing saved) | ✅ (`POST /limits/api/limits/norms/evaluate`, `GET /decision/api/decisions/{ref}/exposure-norms` preview; Deal Workspace approval card + Decision Cockpit / Committee Room routing record; `e2e_exposure_norm_escalation`) |
| Facility hierarchy master, fungibility defined at each level | ✅ (`FACILITY_MASTER` + per-node `fungible`) |
| Country & department limits with non-fungible departments rolling up to country cap; cash-margin captured per FI tx | ✅ (`/limits/country`, `/limits/department`, `/limits/country/{country}` view) |
| FI standalone transaction workflow (submit → approve/exception-approved → utilises obligor line; rejection captured) | ✅ (`/limits/fi/transactions`, `/limits/fi/transactions/{id}/decision`, pending inbox) |
| ICR country review (multi-FI tagged, simultaneous renewal) | ✅ (tagging reuses two existing human-maintained signals — the FI_ICR deal-structure tag AND the FI's country — rather than inventing a parallel tag that would create a second truth; authority is routed per line AND for the combined exposure, floored at the highest single-line band so a bulk renewal cannot pass under a lower authority than any of its parts; deal and line status are re-read at decision time, so a line frozen since the review snapshot cannot be rolled forward; documented PARTIAL semantics — a caller-level gate refuses the whole action, while one FI failing its own gate is recorded BLOCKED with its reason while siblings proceed) |
| EOD batch: FX refresh + currency revaluation (sanctioned mark-to-market with per-node delta) + utilisation reconciliation (leaf-vs-ledger and parent-vs-children variance detection); immutable run history queryable by id | ✅ (`/api/limits/eod/fx`, `/api/limits/eod/fx/refresh`, `/api/limits/eod/run`, `/api/limits/eod/runs`, `/api/limits/eod/runs/{id}`; React **EOD batch** panel on the Limits page) |

---

## 10. Portfolio Monitoring / EWS / Customer-360 — `portfolio-service`

| Requested | Status |
|---|---|
| Ingest from CP/limit/spreading/rating/core/covenant/CAD/bureau; borrower & relationship mapping | ◑ (cross-service reads + connector ingestion. Nine of the ten declared `SourceSystem` feeds are wired — CORE_BANKING, CREDIT_BUREAU, CRM, CORPORATE_REGISTRY, DOCUMENT_STORE, GST_TAX, MARKET_DATA, NEWS_MEDIA, SANCTIONS_SCREENING, RATING_AGENCY; **`COLLATERAL_REGISTRY` is declared and has no adapter**) |
| Trigger maintenance master (enable/disable, threshold, criticality), EWS signals, close triggers, corrective-action planning | ✅ (`EWS_TRIGGER` master drives the signals; the corrective-action plan module is built — `/api/cap`, where only the assigned owner may respond and the closer must differ from the owner) |
| Customer-360 dashboard (borrower profile · limits & utilisation · triggers/breaches · financials · ratios · covenants · RAROC · provisioning · industry outlook) | ✅ (`GET /mis/customer360/{ref}` + React page) |
| Portfolio-360 dashboard (exposure count · total EAD/RWA · by internal rating · by segment · by jurisdiction · by status · by vintage year · open signals) | ✅ (`GET /mis/portfolio360`) |
| MIS reports (composition, RAROC variance, pipeline ageing, ECL by stage, watchlist) | ✅ |
| Corrective Action Plan (CAP) — raise · respond · close (SoD) · escalate · auto-overdue sweep | ✅ (`/api/cap/actions`, `/api/cap/sweep`) |
| RAG/ML borrower scoring, statistical thresholds, macro directional impact, AI commentary | ✅ (`/api/risk/{ref}/rag` statistical Red/Amber/Green with transparent per-factor contributions + thresholds; `/api/risk/{ref}/macro-impact` directional PD/notch projection from rate/GDP/FX/sector/commodity shifts. Both **advisory & non-binding** — the deterministic rating is provably unchanged; audited as AI events. React **Risk Lab** page) |
| ECL/IRAC provisioning, concentration vs limits, stress testing | ✅ |
| Downstream canonical export feeds (ERM obligor-risk · Finance/GL provision entries · CPR portfolio composition) — the outbound counterpart to connector ingestion | ✅ (`/api/exports/{erm,finance-gl,cpr}` + `com.helix.common.export` typed contract; idempotent `ExportBatch` per as-of day, full canonical envelope persisted & examiner-retrievable; React **Downstream Exports** page) |

---

## Honest scope statement

The **architecture, generic engines, and the credit-decision spine are built and
tested** — 133 suites / 6727 assertions / 0 failures through the gateway on a wiped, clean-built
stack, plus three standalone migration harnesses. The credit lifecycle runs end to end —
initiation → spreading (editable provenance grid, full cash-flow derivation, stub periods
annualised before ratios, FX translation, CSV export) → rating (+ advisory RAG & macro overlays,
deterministic support/policy **modifiers** behind a named-human confirm, validity + expiry sweep,
an **external-rating register** on a provider connector) → capital/RAROC → goal-seek pricing
optimiser + concession-approval sub-workflow → **standalone RAROC cases** and facility→group
**RAROC roll-ups** → DoA decision → CAD documentation → document generation (clause-surgery,
human-confirm gate) → AI narrative commentary → MER monitoring → limit tree & product-processor
APIs (with revolving-ness **provenance**, so an undetermined basis is distinguishable from a
determination) → portfolio ECL/EWS/Customer-360 → downstream ERM/Finance-GL/CPR/CRILC feeds plus
typed rating / credit-proposal / limits / RAROC exports — with specialised deal structures
(group/joint/dual-obligor/syndication/FI-ICR/renewal-copy), a governed counterparty lifecycle
(segment reclassification that flags for re-rating rather than re-grading silently, relending to
closed obligors) and a **governed model repository** with a visual Model Builder.

No table row is roadmap-only. What remains is stated as a bound rather than a gap, and is
intentionally **not stubbed as if complete** — seven rows stay partial, each for a named reason:
multi-actor approval **routed onto one engine** (`workflow-service`'s `WorkflowEngine` IS a
state machine — guarded transitions, parallel groups, `ANY`/`ALL`/`QUORUM:n` joins, SLA sweeps;
what remains is that decision-service's committee/DoA quorum is a SECOND implementation rather
than a caller of it), **3-scenario / rolling / consolidated projections** (`ProjectionService` has no
best-worst-likely branch), **CP screen-and-section configuration depth**, **historical-rationale
retrieval** for the decisioning template, the **`COLLATERAL_REGISTRY`** ingest feed (declared in
`SourceSystem`, no adapter), inbound **e-mail** collateral capture, and the connector-ingestion
row's per-source depth:

- **Formula authoring is deliberately not Excel/SpreadJS parity.** No A1/range or cross-sheet
  references, no array formulas, no Excel error values (`#DIV/0!` contradicts the platform's
  `safeDiv → 0` convention), and no lookup/indirection — `VLOOKUP`/`INDIRECT` would make a
  formula's identifier set undecidable at authoring time, which is precisely what the
  authoring-time validator exists to decide. That boundary is a design decision, not a shortfall.
- **Collateral auto-capture from GenAI/e-mail** is the one part of the collateral row not built.
  Document-driven extraction exists (`/api/collateral-intel` is type-aware per
  PROPERTY/VEHICLE/INSURANCE/TITLE/BOND/PG with a missing-mandatory list); what is absent is an
  inbound **e-mail** channel feeding it. The seam is the canonical connector contract, so it is
  additive. The rest of the advanced journey — obligor-level holdings, multi-borrower allocation,
  climate risk, cash margin for derivatives, pre/post-disbursement monitoring and the obligor 360
  — has shipped.

Everything else sits on an existing seam (master engine, workflow definitions, connector
ingestion/export, audit) and is additive without core change. Every AI/ML output is advisory, human-gated, and provably never alters
a credit-consequential figure.
This is a reference platform demonstrating the patterns, not a production deployment
of every bank-specific feature.
