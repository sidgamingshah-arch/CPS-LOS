# Helix product roadmap — enhancement candidates

These are features to add to Helix for the market, not for one bid.

**Where the requirements come from:**
- what large banks now ask for in AI-assisted corporate credit RFPs;
- the gaps the scorecard found;
- the four-product decisions in `docs/ALIGNMENT-DECISIONS.md`.

**What every feature keeps:** Helix's thesis — AI drafts and suggests, a named human decides (or, since the owner
decision of 2026-12-10, a signed deterministic policy decides inside limits named humans set — Theme H in
`docs/RFP-ROADMAP-PLAN.md`), figures are deterministic, and AI never decides. Bank-specific content (formats, methods,
limits) is governed configuration, never a code branch.

**Sizes:**

| Size | Build-test-merge rounds |
|---|---|
| S | ≤ 1 |
| M | 2–3 |
| L | 4 or more |

**Horizons:**

| Horizon | Window |
|---|---|
| Now | the next quarter |
| Next | 3–6 months |
| Later | 6–12 months |

## In flight (finish first)

| Feature | Why |
|---|---|
| Price acceptance and proposal sign-off as named human acts | Workflow stages close on evidence; no "skipped" stages |
| Owner-only process withdrawal | One withdrawal rule everywhere |
| Recorded model-response lane | Proves the safety invariant under a real-shaped model; the precondition for the shared LLM boundary |
| One OCR / LLM boundary, one audit trail, merged front ends | Decided; plan in `FOUR-PRODUCT-MERGE-PLAN.md` |

## Theme A — Credit memo and AI drafting (the most visible value)

| # | Feature | What it does | Size | Horizon |
|---|---|---|---|---|
| A1 | **Memo template studio** | Banks define their own memo / summary formats per request type (new, renewal, enhancement, concession, short notes). Formats are versioned and need approval to publish, with a prompt library governed the same way | M | Now |
| A2 | **Sentence-level traceability** | Every statement links to its source: document, page, paragraph or field. One click opens a side panel. AI CAM's verified citations already exist; this adds the anchors and the viewer | M | Now |
| A3 | **Redline editing with attribution** | Keeps the AI draft, shows human edits as a redline, attributes AI and human text separately, captures a reason per edit, and keeps the advisory disclaimer | M | Now |
| A4 | **Section quarantine and missing-information prompts** | A section that fails grounding, numeric or policy checks is held for review. Missing facts are asked for, never estimated | S | Now |
| A5 | **Renewal / enhancement memo pack** | Existing vs proposed vs aggregate limits, compliance with prior conditions, projection vs actual, account conduct (needs D2) | M | Next |
| A6 | **Bank-format export** | Word / PDF with watermark, version stamp and the approval record | S | Now |

**What the AI CAM module already has** (survey 2026-12-03). Helix calls only AI CAM's health, template-resolve,
case, run and memo endpoints today, and uploads no documents.

| Item | Already in AI CAM | Still to build |
|---|---|---|
| A1 | Versioned templates and prompts (draft → review → published, approver ≠ author), rollback, diff, impact view, sandbox, prompt variants | Choose the template by request type (renewal / concession / short note); a one-page format; a Helix screen for all of it |
| A2 | Per-figure citations (quoted / derived / unattributed), per-section evidence endpoint | Page and paragraph anchors; Helix sending the deal's documents so citations point at real pages; a viewer that jumps to the page |
| A3 | Every version kept and tagged generated / manual / chat / regeneration, with diff and restore; reasons on rejected AI suggestions | A reason on each manual edit; an inline redline view. Helix today overwrites the narrative in place and loses the AI draft |
| A4 | A "write [not provided], never estimate" rule, gaps trailer, completeness check, block on contradicting totals | A quarantine status for failed checks. Helix sends `proceed_with_gaps: true` |
| A5 | Renewal content already exists in the prompts: limits, projections vs actuals, conduct, terms | Helix skips those sections and sends the review type empty — enable them |
| A6 | Word / PDF export with draft banner, provenance line and fill-in of the bank's own Word template | Memo and template version numbers in the export; Helix using AI CAM's export |
| C1 / C3 / C4 | Documents are fenced and treated as data; `[not provided]` and not-assessable verdicts; per-run tokens and latency, plus analytics for untraced figures and refused suggestions | ~~An adversarial test pack, scripted abstention~~ built on the Helix side 2026-12-03 (the same fence design, ported; see Theme C status); ~~cost, confidence and refusal metrics (C4)~~ built 2026-12-03 (the Helix ledger + gates; AI CAM untraced figures read through its analytics) |
| F1 / F2 | Testable policy items (compliant / deviation / not assessable); approved sector-knowledge guides; peer figures from signed memos | Cited Q&A over policies; search across past memos |

**Theme A status (2026-12-03): A1–A4 and A6 built; A5 built where CPS holds the data.** Suite `scripts/e2e_memo_studio.py`
(every act through the gateway, with pricing / rating / spread / decision JSON byte-identical after each); module tests
`modules/ai-cam/tests/test_cps_theme_a.py`.

| # | Built | Still open |
|---|---|---|
| A1 | **Memo Templates** screen (Administration; credit policy / credit administration, ProtectedAction `memo-template-govern`) over decision-service `/api/aicam/studio/**`: templates, prompts and code lists with versions and states, diff, impact, submit / approve / reject / retire / rollback, maker ≠ approver checked before AI CAM's own. Request types `renewal`, `renewal_with_enhancement`, `concession`, `short_note` (an untouched shipped code list gains them on upgrade); a template names the `review_types` it serves and `resolve/template-select` picks by request type, falling back to the general format; the one-page short note ships. A memo request sends the deal's request type (stated, or derived: a renewal from the copied structure, enhanced when the total grows; `ntb` when CPS holds no prior credit), relationship (`etb` from a prior approved decision) and industry (governed map) — empty with the stated reason when unknown | Identity unification (the module still sees CPS identities through embedded mode) |
| A2 | The deal's origination documents (with stored bytes) go to the AI CAM case, tagged by a governed class → doctype map; each fact is anchored to the document, page and paragraph its quote is located at; evidence per section names the CPS document and the viewer opens it at the cited page | Paragraph anchors where the document has no blank-line paragraphs; reading-pass facts keep the page the reader gave |
| A3 | An edit needs a reason (400), appends a MANUAL version beside the AI draft (CPS `aicam_narrative_versions` and AI CAM's own section history, with the reason), and the inline word redline attributes kept and inserted words; the advisory disclaimer travels with it | — |
| A4 | `proceed_with_gaps` false by default (master `AICAM_MEMO_POLICY`): missing required documents are a NEEDS_INFORMATION memo with one prompt per document; a named person proceeds with a reason. A section failing a check (figure not in the package, decision language, AI CAM's consistency / materiality / structure check, untraced figures) imports HELD — no approval, redline or export — until a named person releases it (reason; releaser ≠ approver) or rewrites it. `[not provided]` facts are listed as prompts, never estimated | — |
| A5 | Limits existing / proposed / aggregate (from the decision of record and the renewed proposal's facilities), projections vs actuals (spread history, RAROC projected vs actual) and — since D2 — account conduct (`cps.account_conduct`, portfolio-service's core-banking conduct read verbatim) as CPS-rendered sections; what CPS does not hold is stated, never 0 | Compliance with prior conditions |
| A6 | AI CAM's Word / PDF export through decision-service, the draft banner kept, the provenance line naming the memo version and the template version, audited with the file's sha256 | The signed state on the module side (CPS's decision and proposal sign-off are the approval record) |

## Theme B — Assessment and structuring engines (deterministic, governed)

| # | Feature | What it does | Size | Horizon |
|---|---|---|---|---|
| B1 | **Working-capital assessment** | Turnover method, MPBF I / II, cash budget and cash-flow methods, picked per segment or product by a governed rule. Workings and policy references are kept for audit | L | Next |
| B2 | **Trade and non-fund assessment** | Packing credit, bill discounting, vendor / dealer finance; LC, BG and SBLC with workings | M | Next |
| B3 | **Term-loan and project engine** | DSCR, moratorium, DCCO / SCOD, balloon detection, repayment-schedule options, sensitivity / stress, and product caps on tenor, step-up and balloon | L | Next |
| B4 | **Exposure-norm escalation** | Sector, unsecured, geography and large-exposure checks at proposal time; a breach forces escalation in the DoA route. Builds on limit-service's norms | S | Now |

**Status of B1–B3 (2026-12-03): built, first round.** One deterministic engine in risk-service
(`/risk/api/assessments/{ref}`), beside the projections it reads and the other figure engines, reading the spread of
record and the facilities from origination's `GET /api/applications/{ref}/spread-of-record`. A governed
`ASSESSMENT_METHOD` rule pack (dual-signed; schema in helix-common `AssessmentMethodSchema`, checked at draft, sign-off
and run) selects the method per facility and holds every margin, band and cap; the seeded IN-RBI / AE-CBUAE packs are
`illustrative: true`. Each run is an append-only version pinned to its pack; a credit officer other than the analyst
confirms the assessment of record; the case view quotes it. Screen: **Facility Assessment** (Evidence stage). Suite:
`e2e_assessment_engines`.

| Item | Built | Still open (owner to confirm) |
|---|---|---|
| B1 | Turnover (Nayak), MPBF I / II (capped at actual NWC), cash budget (peak cumulative deficit), the bank's cash-flow formula hook (the pack's own steps), selection by segment / sector / product / amount band | Exposure band on the banking-system aggregate (today: the facility or the deal total); projected current assets for MPBF need a projection template that projects them |
| B2 | Packing credit (cycle, capped by the order book), bill discounting (receivable cycle), vendor / dealer programmes (per-counterparty cap, anchor cap), LC (lead time + usance; cash margin reported), BG by type (contract's stated share or the pack's), SBLC (obligation + interest cover) | PACKING_CREDIT, VENDOR_FINANCE, DEALER_FINANCE and STANDBY_LC are not in the FACILITY_TYPE_REGISTRY canonical list yet |
| B3 | Monthly schedule (equal / step-up / structured / balloon), DSCR per year, min and average, debt capacity (min- and average-constrained, project-cost cap), moratorium serviced or capitalised, DCCO / SCOD checks, balloon detection, product caps, stress (revenue, margin, rate) and schedule options side by side | DSCR is per facility (the projection's existing debt service plus this facility); a deal-level DSCR across several new term loans; years beyond the projection horizon are a stated breach, not assessed |

## Theme C — AI safety and trust (our differentiator; competitors talk about it, we can prove it)

| # | Feature | What it does | Size | Horizon |
|---|---|---|---|---|
| C1 | **Prompt-injection defence and test pack** | Instructions hidden in a document ("approve this", "ignore policy", "send this file") cannot change outputs, permissions or routing. A standing suite proves it | M | Now |
| C2 | **Egress allow-list and case isolation** | Model and OCR calls reach only approved endpoints, enforced at the one boundary. No answer or draft carries another case's data | S–M | Now |
| C3 | **Controlled abstention** | Missing, contradictory or adverse evidence produces a stated abstention, not a guess. It is scripted and asserted | S | Now |
| C4 | **AI telemetry dashboard** | Usage, latency, tokens and cost, confidence distribution, and refusal / override / hallucination rates, per capability. Extends the LLM Usage screen | M | Next |
| C5 | **Evaluation harness** | Runs a bank's golden dataset and reports measured acceptance numbers: extraction accuracy, citation correctness, unsupported-claim rate, numeric consistency, policy and authority outcomes at threshold edges, fairness per segment. Turns "trust us" into a report | L | Next |

**Status (2026-12-03): C1–C3 BUILT** (helix-common `llm/` + the services; suites below, each on its own private
stack). What is in place:

- **C1** — every model call passes the ONE boundary (`GovernedLlmClient`), which now sends the request **fenced**:
  standing rules on every system prompt (data is not instructions, no actions, abstain never guess, one case only)
  and the user prompt in `<case_data>` with fence tags neutralised (AI CAM's tag rule, ported); call sites fence
  document text in `<document>` (`PromptFence.document`). Every answer is **screened**: an override / role-change /
  exfiltration directive, an echo of a planted approval / figure / status directive, or a new web address is
  **withheld** and the capability shows its deterministic output (ledger `QUARANTINED`, `AI_SAFETY_FLAGGED`). The
  injection is flagged on the output (`promptSafety`, UI `SafetyFlags`). Copilot refuses instruction-carrying
  questions; a directive in a reviewer hint is not applied. Suite: `e2e_prompt_injection` (+ stack-free
  `e2e_ai_safety_boundary`).
- **C2** — a governed **egress allow-list** at the same boundary and on origination's OCR `http` provider: boot
  `helix.llm.egress.allowed-hosts` / `ocr-allowed-hosts` (loopback default) plus the maker-checker
  `LLM_EGRESS_ALLOWLIST` master (one exact host, channel LLM / OCR, a purpose). An unlisted host is refused before any
  byte leaves (`EGRESS_REFUSED`, audited), redirects are not followed. **Case isolation** proven for copilot,
  commentary, the credit proposal, the case view and the extractions, live and under the recorded provider
  (`e2e_case_isolation`); a copilot question naming another case is not answered.
- **C3** — **controlled abstention** across doc-intel, covenant extraction, commentary and copilot: a model value the
  source does not state is an abstention cell / a withheld threshold; one label with two values, one metric with two
  tests, a measure outside the taxonomy, missing facts and decision-seeking hints are stated abstentions
  (MISSING_INFORMATION / CONFLICTING_EVIDENCE / POLICY_BLOCK), never confirmable; the model's own `ABSTAIN(…)` is
  recorded. The ledger counts abstentions apart from answers (`abstainedCalls`, shown on LLM Usage). Suite:
  `e2e_ai_abstention`.

Still to do: the AI CAM module keeps its own fence (unchanged); collateral-extract model values are fenced and screened
but not yet grounded field by field; no real-provider recording exists to prove the screen against a real model's
phrasing (D5a).

**Status (2026-12-03): C4 and C5 BUILT.**

- **C4 — AI telemetry** (LLM Usage screen, `GET /decision/api/ai/telemetry`, per service `/api/llm/usage/telemetry`
  and `/calls`). For a chosen period, per capability and service: calls and outcomes (answered / abstained — by kind,
  model-stated or decided with no model call — / withheld / egress refused / failed), latency p50 / p95 over model
  calls, tokens in / out, cost from the maker-checker `LLM_PRICE` master (provider + model label; one currency with a
  basis; Not stated when no price or label is governed, never 0), the confidence a capability reports (commentary,
  doc-extract), a trend per bucket with a sparkline, drill-down to the calls; the human outcome — edit rate and
  rejection rate over model-drafted outputs — read from the gates' own audit events (commentary, doc-extract,
  covenant-extract, collateral-extract, covenant-certificate, each now stating `modelDrafted` / `edited`); the
  hallucination proxy — answers the answer screen withheld, plus AI CAM's untraceable figures through decision-service's
  AI CAM client. Abstentions decided without a model call are ledger rows (one ledger, one denominator). Suite
  `e2e_ai_telemetry`.
- **C5 — evaluation harness** (`scripts/eval_harness.py`, `docs/EVAL-HARNESS.md`). Golden-dataset format
  `helix.eval.dataset/1` (frozen field definitions, units, rounding, materiality; first pass only); thresholds in the
  `EVAL_ACCEPTANCE` master (illustrative seed); the report (JSON + Markdown) gives each metric's value, threshold,
  verdict, per-stratum breakdown and the failing items with reasons, and asserts the measured steps wrote nothing to a
  figure of record. A synthetic 6-case dataset ships (`scripts/golden_datasets/synthetic_v1`). Suite `e2e_eval_harness`.

Still to do (C4 / C5): AI CAM memo citations as a harness probe (needs the module in the evaluation stack) and
FinExtract adoption as a second extraction path; a governed "evaluation run" record so a screen can show the last
report; FX conversion of a cost priced in two currencies (stated FX_UNAVAILABLE today); confidence from more
capabilities (covenant / collateral extraction state per-candidate confidences); AI CAM's untraced figures are
windowed "last N days ending now", not cut at the period's end.

## Theme D — Integrations and data

| # | Feature | What it does | Size | Horizon |
|---|---|---|---|---|
| D1 | **Internal-rating-system adapter** | A generic contract for a bank's own rating system of record (for example a bank's in-house rating system): complete-data gating, schema mapping, ingesting the grade and rationale, override flags, request / response log. Helix's scorecard becomes the challenger view | M | Next |
| D2 | **Core-banking account-conduct feed** | Utilisation, overdrawals, cheque / ECS returns, LC / BG devolvement, SMA history, account turnover. It feeds memos (A5), early warnings and projection vs actual | M | Next |
| D3 | **External data connector hub** | MCA, bureau (CIBIL / CRILC), GSTN, Account Aggregator, litigation, ratings and news, under a provider registry: licence, quota, cost, refresh monitoring, fallback, evidence retention. Approved providers only | L | Later |

**Theme D status (2026-12-04): D1, D2 and D3 built** (contracts in `docs/INTEGRATIONS.md` §2b / §2c / §2d).

| # | Built | Still open |
|---|---|---|
| D1 | Generic adapter in risk-service on the canonical ingest contract (`SourceSystem.INTERNAL_RATING_SYSTEM`): governed masters `RATING_SYSTEM_OF_RECORD` (per-jurisdiction mode INTERNAL_OF_RECORD / EXTERNAL_OF_RECORD — the switch is a maker-checker master edit), `INTERNAL_RATING_SYSTEM` (endpoint, scale, authored grade equivalence, PD policy, reason codes) and `INTERNAL_RATING_FIELD_MAP` (mandatory-field gating from CPS's records, no re-entry); the mapped outbound request with its request / response log (who, when, payload / response sha256); idempotent ingestion (sync answer or inbound push), UNMAPPED never of record, PD pinned; the EXTERNAL lane drives capital, pricing and routing with Helix as challenger, switching back restores; maker ≠ checker override / fallback flagged EXTERNAL_OVERRIDE / FALLBACK_INTERNAL on Risk Lab, the case view and the memo figures; grade migration per obligor. Contract stub `scripts/internal_rating_stub.py`; suite `scripts/e2e_external_rating_adapter.py` | A real bank system (the stub is the contract); who may make / check the mode switch (today any two named people, as for every generic master); whether a request should be raised automatically at a stage |
| D2 | The core-banking adapter extended to account conduct: fifteen governed `ACCOUNT_CONDUCT_METRIC` definitions; canonical Envelope → Connector → IngestionGuard ingestion (ungoverned code 400, restatement kept); the per-obligor read; `EWS_TRIGGER` records naming a conduct metric raise conduct signals; the memo's account-conduct section (A5) and the Customer-360 Account conduct card. Suite `scripts/e2e_account_conduct.py` | Projection vs actual on conduct (credit summations against projected turnover); the credit proposal's own banking-conduct section still reads the borrower master only |
| D3 | ONE hub (counterparty-service `/api/external-data`) under the governed registry `EXTERNAL_DATA_PROVIDER` (domain, licence, coverage, quota per DAY / MONTH, unit cost + currency, refresh policy, approved, the exact host) and fallback order `EXTERNAL_DATA_ROUTING`, both maker-checker; a provider is called only when APPROVED and its host is on the new `DATA` egress channel — every refusal before any byte leaves is logged and audited; metering per provider and period, 409 past quota unless a person holding `external-data-quota-override` grants more with a reason, cost per currency (one total only in one currency); governed fallback on an unavailable / unusable answer, NOT_STATED when no source answered; every 200 answer's bytes kept as DMS evidence (E1-scanned; a quarantined answer never lands); one connector per domain on Envelope → Connector → IngestionGuard (MCA, CIBIL, CRILC, litigation, ratings, news in counterparty-service; GSTN and AA in origination-service beside the spread, read by E2's triangulation), provenance on every record, refresh monitoring. Screens: **Data connectors**, the counterparty's **External data** tab. Contract stub `scripts/external_data_stub.py`; suite `scripts/e2e_connector_hub.py` | Every real provider: the bank's licences, endpoints, credentials (a network secret injected outside the application) and coverage; who may approve a provider (today any two named people, as for every generic master); real quotas, unit costs and refresh policies (the shipped ones are illustrative); AA consent capture (today the consent handle is typed); whether a stale record should trigger an automatic refresh; CRILC / CIBIL figures feeding E2's other-lender triangulation |

## Theme E — Documents

| # | Feature | What it does | Size | Horizon |
|---|---|---|---|---|
| E1 | **Document integrity** | Tamper indicators (edited or overlaid text), uploader watermark, malware scan, CA-certificate verification (UDIN), and a gap report for expired valuations and insurance | M | Next |
| E2 | **Third-party report intelligence** | Compares legal / title reports, including title chains; tracks stock-audit and inspection observations to closure; extracts LIE / project-monitoring reports (cost, progress, overrun); cross-checks findings against financials and collateral | M | Later |
| E3 | **Cross-lingual document AI** | Hindi and regional languages, side-by-side translation with confidence, complex tables from poor scans, cross-document Q&A with page trace | M | Built 2026-12-04 |
| E4 | **Term sheet → proposed facilities and limits** | Reads a term sheet, sanction letter or offer letter (a new `TERM_SHEET` document kind): every facility with type, amount, currency, tenor, pricing (rate type, benchmark, spread), sublimits and interchangeability, each with its page and quote. Matches each against the deal's facilities (already held = no new line; a difference = a proposed edit) instead of adding a second line. A person other than the uploader confirms; the result goes through the ordinary facility and sublimit writes (FIELD_POLICY, structure lock), and the limit tree is built from it as today | M | Now |
| E5 | **Valuation report → collateral value of record** | Reads a valuation report PDF (a new `VALUATION_REPORT` kind) with page anchors: market and distress value with their currency, valuation date, valuer, property and area. Matches the holding it values; proposes a new holding only when none matches. Feeds the existing revaluation apply gate, linked to the E2 finding and stamping `valuationSource`, so a valuation reaches the collateral of record only on a second person's approval | M | Now |
| E6 | **Compliance certificate → covenant test of record** | Takes the certificate as a stored document (a new `COMPLIANCE_CERTIFICATE` kind), not pasted text. Per covenant and test period: the reported value with its page, and Helix's recompute from that period's confirmed financials where it holds them. A person confirms the observed value; it becomes the period's covenant test of record (pass / breach) and drives the existing breach workflow, notices, EWS and MER. MER tracks each certificate due and received | M | Now |
| E7 | **Facility agreement → covenants, matched not duplicated** | Reads the facility agreement as a stored document with page anchors, against the governed `COVENANT_LIBRARY` taxonomy instead of a fixed seven-metric list. Each covenant is matched against the deal's covenants (metric, test, threshold, frequency, facility): already held = no new row; a different threshold = a proposed amendment for a person to decide; absent = a proposed new covenant. Linked to its facility; cure period, source and breach action come from the clause, or are asked for | M | Now |
| E8 | **Document-to-record gate fixes** | The confirm gates that write from an extraction get the platform's rules: a ProtectedAction per gate, X-Actor required (no `analyst.user` default), person-only, confirmer ≠ uploader / requester; a security document no longer routes to facility creation; a duplicate check before a facility or collateral is added; the Doc Intelligence confirm dialog states what the confirm writes | S | Now |

**Status (2026-12-03): E1 BUILT** on the one document store every service shares (helix-common `dms/integrity`; suite
`scripts/e2e_document_integrity.py`, its own private stack). Every stored document — deal and collateral documents
(origination), counterparty documents, generated documents, portal and library uploads — is checked in the store's
own transaction; findings are advisory, with evidence, and stamped `audit.engine`:

| Check | Built | Honesty label |
|---|---|---|
| Malware scan | Pluggable `MalwareScanner` behind `helix.dms.scan.provider`: `builtin` (default — EICAR test file + executable headers), `command` (ClamAV-style, stdin), `http` (the bytes leave only for a host on the new `SCAN` egress channel); a bank's own bean replaces them. The built-in check always runs first. INFECTED quarantines (never served, never read for text, cannot be accepted — only rejected) | the built-in result is `NO_KNOWN_SIGNATURE`, labelled *not an antivirus engine*; a scan that could not run is `NOT_SCANNED`, never clean, and quarantines under `helix.dms.scan.fail-closed` (default true) until a person accepts the risk |
| Tamper indicators (PDF) | From the file's own bytes, every revision: incremental updates with the objects each added / redefined, text drawn by an update, text typed over a white-out, a page image behind a visible or invisible text layer, modification before / long after creation, producer changed between revisions, an editing tool as producer, XMP vs Info, active content, encryption | indicators with evidence, never a verdict; none blocks a document by itself; tamper checks read PDFs only (NOT_APPLICABLE otherwise) |
| CA-certificate verification | UDIN read only beside its label; year and membership number checked against the certificate; a `CertificateVerifier` seam (`helix.dms.udin.provider`) | `none` (default) = NOT VERIFIED, saying no provider is configured; `stub` = the contract stub, labelled as a test stand-in |
| Validity / expiry gap report | Kind and governing date read beside the governed labels; `GET /api/documents/integrity/gaps?subjectRef=&asOf=` re-evaluates under the maker-checker `DOCUMENT_VALIDITY_RULE` master (valuation report 365 days, insurance expiry, sanction letter valid-until else 90 days from issue) | a date not stated is NOT ASSESSABLE, never valid; rules fall back to the seeded defaults labelled `BUILT_IN_DEFAULT` when config-service cannot be read |
| Uploader watermark | `GET /api/documents/{id}/watermarked`: a controlled copy naming uploader, upload time, reference, document number, recipient and the original's sha256 | the stored original never changes (`/verify` intact); a non-PDF is 409, never the original in its place |
| Disposition | A named person accepts a finding with a reason or rejects the document: X-Actor 400, reason 400, a non-person 403, the uploader 403, a soft role gate `document-integrity-disposition`; a rejected document is never served or extracted again | — |

Screens: the status chip and findings panel on Deal Workspace documents, the counterparty's documents and a new Documents
card on each Collateral Journey holding, each with its gap report. Still open: a real antivirus engine is the bank's to
plug in; UDIN verification needs a provider contract with the issuing body; scanned-image tamper analysis (pixel-level)
is not attempted.

**Status (2026-12-04): E2 BUILT** in origination-service (`/api/applications/{ref}/third-party-reports`,
`/api/third-party-reports/**`, V106.97; suite `scripts/e2e_report_intelligence.py`, its own private stack with a
scripted model and the D3 contract stub). ADVISORY throughout:

| Part | Built |
|---|---|
| Findings | On the reports Helix already stores (a deal document, or a holding's DMS document): valuation, legal / title search, stock audit, inspection, LIE / project monitoring, another lender's sanction letter. The file is read page by page through the shared document text path (E1: a quarantined or rejected file is never read; a file with no text is NO_SOURCE_TEXT). A deterministic parser reads labelled lines and listed sections; every finding keeps its page and the verbatim line. With a model configured (capability `report-intel`, request `report-extract`, every page fenced with `PromptFence.document`) the model only LOCATES findings: kept when its field belongs to the kind, its page exists, its quote is on that page and its figure is the one the parser reads from the quote — never overriding a figure the parser read. Provider none / the capability off = the parser alone. `audit.advisory` THIRD_PARTY_REPORT_ANALYSED |
| Comparisons | Per collateral: the chain of title (from → to, deed, date, document number) and the encumbrances ACROSS legal / title reports, the owner against the valuer's, the collateral of record's and the borrower; market values across valuers and against the collateral of record (variance over the governed threshold flagged, NEVER applied). Thresholds in the maker-checker `REPORT_INTEL_POLICY` master (illustrative seed) |
| Triangulation | Audited vs book stock, audited stock vs the spread's current assets; other lenders' sanctioned limits vs the spread's total debt; LIE revised vs original cost, stated cost / time overruns, financial vs physical progress, delayed milestones; GSTN turnover and annualised AA credits (D3) vs the spread's revenue. Every check quotes both sides (report, page, quote / the record and its read); different currencies are NOT_COMPARABLE |
| Human gates | A finding is confirmed / rejected by a person holding `third-party-finding-confirm` who did not run the analysis (403), once (409); only a confirmed other-lender facility creates a row of the deal's multiple-banking record (`other_lender_exposures`, quoting its page). The observation tracker: OPEN → RESPONDED → CLOSED by a different person holding `report-observation-close` (403 for the responder), or sent back to OPEN with a note. The finding gate is in `AiHumanGates.GATES` (modelDrafted on its events) |
| Screens | **Third-party reports** (deal; Evidence & appraisal): Reports, Comparisons, Observations, Multiple banking; a summary on the Deal Workspace; a card on each Collateral Journey holding |

Still open: the parser reads labelled lines and listed sections — a free-form report reads through the model only (and
only where the quote holds a figure the parser can read); scanned reports need OCR first; the multiple-banking record
is not yet read by the credit proposal's existing-facilities table, routing or exposure norms; CRILC / CIBIL exposures
are not yet triangulated against confirmed other-lender facilities.

**Status (2026-12-04): E3 BUILT** (origination-service `/api/doc-intel`, decision-service `/api/deal-documents`; suite
`scripts/e2e_cross_lingual.py`, its own private stack with a scripted provider and an OCR contract stub). ADVISORY
throughout — the original is the document of record and nothing moves a figure:

| Part | Built |
|---|---|
| Language detection | helix-common `LanguageDetector`, deterministic: Unicode script ranges (Devanagari, Bengali, Gurmukhi, Gujarati, Odia, Tamil, Telugu, Kannada, Malayalam, Arabic, Latin) and a small stop-word model splitting the languages that share a script (Hindi / Marathi / Nepali, Arabic / Urdu, English / French); per page and per block, with every script's share, `mixed`, and a confidence (script share × stop-word margin). A figures-only block is `und` at 0, never a guess |
| Layout / tables | helix-common `DocumentLayout`: a PDF line rebuilt from its words' positions (a gap wider than 2.2 glyph widths is a cell boundary, a vertical gap a paragraph), consecutive lines with the same cell count a TABLE (rows × cells, `PDF_LAYOUT`); an OCR answer that states its own tables (`{pages:[{text, tables:[{rows}]}]}`) kept as given (`OCR_LAYOUT`, stored tab-separated); text tables by tab / pipe / runs of spaces; `helix.ocr.tesseract.preserve-layout` keeps a scan's column spacing. A scan the layer could not segment stays a paragraph — structure is never invented |
| Translation | block by block beside the original (`POST /api/doc-intel/documents/{id}/translations`), each block fenced through `GovernedLlmClient` (capability `doc-translation`, gated by the AI capability control); the governed `TRANSLATION_GLOSSARY` (maker-checker, one record per language pair, illustrative seed hi / mr / ar ↔ en) applied BEFORE (required renderings in the prompt) and AFTER (a source term left untranslated is replaced, POST; one still absent is UNSATISFIED); a DETERMINISTIC confidence (detection × glossary × figures preserved × length × table shape, with its basis, reported to the ledger), every figure of the original checked (FIGURE_NOT_PRESERVED), table shape checked; "Machine translation — verify" label. provider `none` / capability off / withheld answer = **original only, not translated** — the snippet translator's old `"[en] <original>"` stand-in is gone |
| Human gate | verify / reject by a named person other than the requester (soft gate `translation-verify`, person-only); `TRANSLATION_VERIFIED` is on `AiHumanGates` (C4 telemetry) |
| Cross-document Q&A | decision-service `POST /api/deal-documents/{ref}/ask`: retrieval over every block of the deal's servable documents and their latest un-rejected translations (F1's BM25 + coverage gate under a tokenizer for every script), passages fenced, F1's `CitedAnswerCheck` (every sentence cites a passage, every figure is in a cited passage — original or translation), else ABSTAINED; citations name document, page, block, language and whether the text is a machine translation; provider none = PASSAGES_ONLY; a quarantined or textless document is listed as not searched. Found on the way: F1's figure extractor read "025" out of "FY2025", so a correctly cited sentence naming a fiscal year abstained — fixed for every cited-answer feature |
| No learning | nothing a model answers or a reviewer accepts is written back into the glossary or any model; the glossary changes only through a maker-checker master edit |

Owner decisions: (1) the glossary content per language pair (the seed is illustrative, for a qualified translator and
credit policy to replace); (2) which languages to support beyond the detector's fifteen; (3) whether a verified
translation may be quoted in a credit memo (today it is shown on Document Intelligence and searched by Q&A only).

**Status (2026-12-25): E4–E8 are gaps** found by tracing what Helix reads from four document types today. Each already
has a deterministic parser and an optional governed model lane (`doc-extract`, `collateral-intel`, `covenant-extract`:
fenced with `PromptFence`, a number the source does not state withheld, gated by the AI capability control). What is
missing is the step from an extraction to the record:

| Document | Today | Gap |
|---|---|---|
| Term sheet | No term-sheet document kind. A facility document's text yields ONE facility (type, amount, currency, tenor, purpose, rate, benchmark / spread), citing the line, not the page. Confirm writes a new proposed facility at once beside those already captured — no match, so routing counts both. Rate type, benchmark and spread are not written; sublimits and interchangeability are not read; FIELD_POLICY is skipped. The limit tree is built by the separate build call | E4, E8 |
| Valuation report | Collateral intelligence reads market / distress value, date, valuer, address and area by pattern: no page, the largest money figure taken as market value, the currency dropped; a model's fields replace the parser's unchecked. Confirm creates a NEW collateral and cannot revalue an existing one. E2's page-anchored valuation findings are never applied; the revaluation is typed in by hand and does not record its source | E5, E8 |
| Compliance certificate | Pasted text only. Seven ratios are parsed and recomputed from the deal's latest spread, flagging disagreement and taxonomy mismatch — advisory. Confirm writes nothing else: no covenant test, breach, notice, EWS signal or MER item. Covenant tests come only from the spread, which is locked after the decision; NET_WORTH cannot be tested | E6 |
| Facility agreement | Pasted clause text only, against a fixed seven-metric list. Confirm creates a real covenant with no check for one already held: the same metric is created twice from one text, or again on re-extraction. No facility link, no page; cure 30 days, source and breach action fixed; the Deal Workspace confirm cannot supply a missing threshold | E7, E8 |

Both covenant flows are refused outright when their AI capability is switched off; E6 and E7 keep the deterministic
parser running with it off, as E2 does. Demo source PDFs are in `docs/demo-case/documents/` (06 term sheet with CPs and
covenants, 07 valuation report, 09 compliance certificate).

Owner decisions: (1) whether a confirmed term sheet may EDIT a facility already captured, or only propose the edit
(default: propose; a person decides); (2) whether a covenant test of record may rest on the certificate alone, or needs
that period's spread confirmed (default: the certificate's value with Helix's recompute beside it, a breach on either
flagged); (3) which roles confirm each gate.

## Theme F — Knowledge and intelligence

| # | Feature | What it does | Size | Horizon |
|---|---|---|---|---|
| F1 | **Policy and circular library with cited answers** | Versioned policies and circulars; questions answered in natural language with citations | M | Next |
| F2 | **Decision memory** | Search across past sanctions, renewals and closures; recurring deviation and condition analytics; related-entity discovery | M | Later |
| F3 | **Company and industry intelligence** | A company profile from filings, charges, ratings, legal matters and news; value-chain concentration; project progress | L | Later |
| F4 | **Book-level RM next-best-action** | Opportunity scoring across the RM's book, with explanation, human approval and conversion tracking. Extends the client planning template | M | Later |

**Status (2026-12-03): F1 BUILT** in decision-service (`/api/policy-library`, V99.8.11; suite
`scripts/e2e_policy_library.py`, its own private stack with a scripted provider and a contract stub of AI CAM's
checklist).

| Part | Built |
|---|---|
| Library | Versioned documents (issuer, number, effective dates, supersedes, applicability tags, the AI CAM policy-item codes it governs). A person holding `policy-library-govern` (POLICY_APPROVER / CREDIT_ADMIN) uploads; a DIFFERENT one publishes or rejects. Publishing marks the line's earlier versions — and every line it declares it supersedes — SUPERSEDED: kept, readable, in force until the day before. The file goes through the DMS, so E1 runs on it (a malware file never enters); text through the shared document text path, split into passages per page and section; a file with no text is listed NO_SOURCE_TEXT and never cited |
| Retrieval | Deterministic, in-process BM25 (k1 1.2, b 0.75) over published, in-force passages as of a date, with a coverage gate (a passage must hold half the question's terms); no external index |
| Answer | Through `GovernedLlmClient` (capability `policy-answer`): the question as one plain line, the passages each fenced with `PromptFence.document`. Every sentence must end with a marker naming a retrieved passage and every figure must appear in a passage it cites — otherwise the answer ABSTAINS (MISSING_INFORMATION) and the draft is not shown; the model's own ABSTAIN is kept; nothing in force answering = ABSTAINED with no model call; an instruction-carrying question = POLICY_BLOCK; a withheld answer (a passage's planted instruction echoed) shows the passages; `provider: none` or the capability off = the ranked passages with citations and no prose, labelled. `audit.advisory` POLICY_QUESTION_ANSWERED; nothing changes a rule pack, figure or status |
| AI CAM link | `GET /api/policy-library/policy-items?country=`: each published AI CAM testable policy item and the library documents it cites (its requirement names the number, or the document declares the item) |
| Screen | **Policy Library** (Overview; every credit role may ask, governors publish): Ask (citations open the document at the cited page), Documents (versions and statuses), Policy items |

Still open: retrieval is lexical, so a question worded unlike the policy may abstain; the AI-safety screen withholds an
answer that quotes approval language the passage itself carries ("approve the facility") — the passages are then
shown; past-memo search is F2.

**Status (2026-12-04): F2, F3 and F4 BUILT** in decision-service (V99.8.40; suites `scripts/e2e_decision_memory.py`,
`scripts/e2e_company_intelligence.py`, `scripts/e2e_rm_opportunities.py` — through the gateway, or `--private` on their own
stack with a scripted provider). The F1 retrieval (BM25 + coverage gate) and citation rule (now `CitedAnswerCheck`, shared by
all three) are reused, not duplicated.

| # | Built | Still open |
|---|---|---|
| F2 | **Decision memory** `/api/decision-memory`: a derived index of every DECIDED decision (sanction / decline / referral, RENEWAL when the structure is copied from a prior deal), decided facility amendment and relationship closure, with the credit-proposal VERSION of record, conditions and CPs, routing and CAD deviations, covenants and CONFIRMED memo narratives as cited passages. Search with filters (kind, outcome, segment, sector, grade, authority, request type, dates, an amount band in ONE stated currency) and BM25 ranking; related-entity discovery (same group, promoter / UBO / key person, guarantor, collateral); precedents for a live case (the existing deterministic precedent retrieval, split approved / declined, each with its recorded reasons); deterministic analytics (outcomes by authority / segment / period, recurring conditions and deviations, proposal-to-decision, turnaround) and an advisory narrative over them; cited questions that abstain when nothing matches. Scope from RBAC: `decision-memory-bankwide` (credit, risk, policy, book roles) or `decision-memory-own-book` (RM: counterparties they are RM of record for, read live, plus what they routed / decided / voted on); stated on screen; nothing withheld is counted | Lexical retrieval only (a question worded unlike the record may abstain); the index refreshes on read (throttled) — a nightly rebuild is not scheduled; AI CAM's own memo history is not indexed (CPS's memo narratives of record are) |
| F3 | **Company intelligence** `/api/company-intel/{cpRef}`: counterparty master, borrower profile, UBO graph, group and its exposure, screening hits and news, external ratings, bureau, value chain (the profile's key customers / suppliers — share NOT_STATED — and supply-chain programmes with each spoke's share of the limit), project-finance milestones (certified share per currency, days certified late / overdue). **Industry view** `/industry/{sector}`: the book's concentration line, EWS on the sector's booked exposures, the book's peer cohort, AI CAM's accepted sector guide (through decision-service's AI CAM client). Every section READ with its source or NOT_STATED with the reason. An AI-drafted, fenced, cited narrative (`company-intel`), reviewed by someone other than its requester | Filings, charges and litigation registers (D3 connectors) are NOT_STATED; AI CAM's signed-memo peer figures are served only to AI CAM's own services, so NOT_STATED (owner decision below); LIE report physical progress and cost-to-complete are not held |
| F4 | **My book opportunities** `/api/opportunities`: each obligor of the RM's book scored on the governed `OPPORTUNITY_SCORING` master (renewal due from the limit expiry, utilisation headroom per root limit in its own currency, cross-sell whitespace and wallet share from the client planning template, less an open-EWS penalty), every factor with weight, signal, contribution, facts and source; TAKEN / DISMISSED with a reason and the server's score snapshot; conversions verified against origination; conversion summary; value-chain leads only when the policy enables them, approved by an RM head other than the proposer. My Workspace card for RMs. Never contacts anyone | Conversion is linked by a person, not detected; the scoring weights are illustrative until the bank sets them |

Owner decisions: (1) give CPS a service identity on AI CAM (or a person-readable peer route) so F3 can show AI CAM's
signed-memo peer figures; (2) confirm the two decision-memory scopes (which roles read bank-wide; whether an RM head should
read only their team once a team structure exists); (3) set the OPPORTUNITY_SCORING weights and decide whether value-chain
leads are allowed at all (OFF as shipped).

## Theme G — Platform and enterprise readiness

| # | Feature | What it does | Size | Horizon |
|---|---|---|---|---|
| G1 | **PostgreSQL and HA / DR** | A production database profile beside SQLite. Large banks require 99.9% availability, RPO ≤ 15 min and RTO ≤ 4 h, and a single-writer file database cannot give that. This touches every service | L | Built 2026-12-04 |
| G2 | **On-prem / air-gapped kit** | No outbound calls by default, a local open-weight model behind the one LLM boundary, GPU sizing guidance, SBOM and AI-BOM | M–L | Built 2026-12-04 |
| G3 | **Data-protection features** | Purpose limitation, consent records and retention rules (DPDP Act 2023), as governed masters | M | Built 2026-12-04 |

**Status (2026-12-04): G1 BUILT** — every data service runs on PostgreSQL 16 with `HELIX_DB=postgres`; SQLite stays the
default (`docs/DEPLOYMENT-HA-DR.md`; suite `scripts/e2e_postgres_profile.py`, its own private PostgreSQL cluster,
e2e_smoke in full on it).

| Part | Built |
|---|---|
| Profile | `HELIX_DB=postgres` (anything but sqlite / postgres refuses to boot); one database, one schema per service (`limits` for limit-service); URL / user / password from the environment, a multi-host URL for failover, governed pool default 10; `HelixPostgreSQLDialect` keeps SQLite's behaviour (`@Lob` text, NULL sorted smallest); C collation |
| Twin migration lines | `db/migration-postgres`: a generated baseline holding the end shape of the SQLite line + a twin per later migration (same version and description); `check_migration_parity.py` (static), `MigrationParity` (a postgres node refuses to boot on a one-line-only migration), the live schema-equivalence check table by table and entity by entity |
| Concurrency | the invariants SQLite's single writer serialised, each with a database guarantee: `KeyedLock` (transaction advisory lock) on ingests, ownership transfers, exports, notifications, outbox rows, the limit ledger, version lines, booking, workflow instances, CAD case acts; `ClusterLock` for routes / decides across instances, the sweeps and startup seeding; nine services' G1 migrations make the entities' declared uniques physical (+ one PENDING ownership transfer per counterparty), legacy duplicates kept and recorded |
| HA / DR | `docker-compose.postgres.yml` (primary + streaming replica, WAL archiving every ≤ 60 s, health checks); runbooks for backup, point-in-time restore and failover; the suite drills a crash + promotion (the same service writes again through the multi-host URL) and a point-in-time restore |

Still open (owner decisions in `docs/DEPLOYMENT-HA-DR.md` §9): limit-service's FX table is in memory (one limit-service
instance until it is persisted); a set of human gates without a per-record lock (listed in §4); synchronous vs
asynchronous replication; a SQLite → PostgreSQL data-copy tool; per-service database roles.

**Status (2026-12-04): G2 and G3 BUILT.**

| Item | Built |
|---|---|
| G2 air-gapped kit | `docs/DEPLOYMENT-AIR-GAPPED.md`: every outbound path with its default (all off / loopback) and its air-gapped setting; a local open-weight model as an OpenAI-compatible server on an internal host behind the one boundary (`HELIX_LLM_BASE_URL` + the host on `HELIX_LLM_EGRESS_ALLOWED_HOSTS`; modules pointed at it); GPU sizing from stated assumptions (weights, KV cache, context per capability, concurrency from the volume plan and the ledger), no vendor claims; offline build (Maven offline repository with the plugins, npm cache, Python wheelhouse, `docker save` tarballs). `scripts/build_sbom.py` → `sbom/helix-maven.cdx.json` (CycloneDX plugin managed in the root pom, never bound to a phase), `sbom/helix-frontend.cdx.json` (from package-lock.json, offline) and `sbom/helix-ai-bom.json` (`scripts/ai_bom.py`: model LABELS only, every capability and its human gate, every prompt site with its content hash, the normaliser version, AI CAM templates, cassette provenance). `scripts/airgap_check.py`: egress lists, model host, OCR / scan, connectors, notifications, co-edit, the three modules' outbound fetchers, telemetry (env, reactor, frontend, actuator), and with `--stack` every service's effective lane plus the governed allow-list / provider records; exit 1 on a FAIL. Suite `scripts/e2e_airgap_check.py` (stack-free) |
| G3 data protection | Governed masters (maker-checker, helix-common `DataProtection` / `PiiMaskingPolicy`): `PROCESSING_PURPOSE` (per data category, lawful basis — named so because `CODE_VALUE/PURPOSE` is the facility-purpose list), `CONSENT_RECORD` (who, purpose — an ACTIVE purpose —, given-at, withdrawn-at as a new version, evidence), `RETENTION_RULE` (retain-for, archive / anonymise / delete, the legal obligation it can never act inside), `LEGAL_HOLD` (subject or category), `PII_MASKING_POLICY`. Every service carries helix-common `/api/data-protection` over the categories it declares in code (counterparty identifiers and contact persons, beneficial owners, deal documents' text, machine translations): inventory, a subject's rows, the retention dry run, the erasure assessment, and an executor only the hub may call, re-checking every row; an append-only act log `dp_actions` in every service (the archive register). counterparty-service's hub `/api/privacy`: sweeps (dry run, optionally scoped to one counterparty; a forecast as of a future date cannot execute; approved by a person ≠ the requester), the data-subject request register (access / correction / erasure, due date, named handler; a read-only export across services; an erasure refused per row with the reason under an obligation, a hold or a live purpose, proposed by the handler and executed on a second person's approval; FULFILLED refused while rows are kept). PII masking in every DataTable column the policy names (UI). Screen **Data Protection**. Suite `scripts/e2e_data_protection.py` (through the gateway, scoped to its own counterparties) |

Owner decisions: (1) the retention periods and obligations per category (the seeded ones are illustrative readings of
PMLA s.12 / the RBI KYC Master Direction and a credit-file policy); (2) the data-subject request due period (30 days
here, `helix.data-protection.dsr-due-days`) against the DPDP Rules as notified; (3) which roles see identifiers in full
(`PII_MASKING_POLICY.unmaskedRoles`); (4) whether ARCHIVE should move rows to a separate archive store (today the act log
is the archive register and the row stays in place); (5) the model to serve on-prem and its GPU budget.

## Batch 6 — from a bank LOS RFP (2026-12): `docs/RFP-ROADMAP-PLAN.md`

An RFP alignment turned into product: **Theme H automated decisioning** (eligibility engine, a dual-signed
`AUTO_DECISION_POLICY`, the automated approve / decline / refer path with pins, override and appeal, QA sampling,
monitoring and a kill switch, shadow mode and an impact preview before activation, instant decisions in the calculator
and the channels), and Themes I–U: channels and intake, lifecycle and SLA notifications, configuration dimensions and
reason codes, API platform, reporting and exports, branding, Arabic / RTL, individuals, servicing and CBS write-back,
security hardening, AWS deployment and performance, Islamic finance, and data sources as configuration with
jurisdiction packs.

**Owner decision (2026-12-10):** automated credit decisions are in scope — made by a deterministic policy that named
people signed, inside limits they set; AI never decides and no AI output is an input to an automated decision.

## Held — not scheduled: `docs/ROADMAP-HELD.md`

The gaps and partials a requirement-by-requirement RFP alignment found (2026-12-26), kept apart at the owner's request:
338 items (13 gaps, 325 partials), each sized, with the work shared by several items listed first and the work before
any demonstration on bank data next. None is in a lane or a batch. An item moves into this roadmap when it is picked up.

## Suggested sequencing

- **Now:** in-flight items; A1–A4 and A6; B4; C1–C3; E8 (fixes to gates that exist), then E4–E7. The memo experience and provable safety are what users and buyers
  see first, and most of it builds on what exists.
- **Next:** A5; B1–B3; C4–C5; D1–D2 (E1 and F1 built 2026-12-03, G1 built 2026-12-04). The deterministic engines and the integrations a bank needs for real
  cases; PostgreSQL before any large production deployment.
- **Later:** remaining breadth (D3, E2, E3, F2–F4, G2 and G3 built 2026-12-04). Differentiation once the core is production-grade.

## Decisions to make

1. **Horizon fit:** confirm the Now list, or move items.
2. **PostgreSQL (G1):** built as a profile beside SQLite (2026-12-04); every migration from here on is a SQLite +
   PostgreSQL pair. Open: the owner decisions in `docs/DEPLOYMENT-HA-DR.md` §9.
3. **Packaging:** which themes are core and which are add-on modules (for example D3 connectors and F3 intelligence)?
4. **Batch 6 / Theme H:** the open decisions at the foot of `docs/RFP-ROADMAP-PLAN.md` (rollout modes, activation
   signers, bureau-only approvals, QA rate and appeal window, who pulls the kill switch).
