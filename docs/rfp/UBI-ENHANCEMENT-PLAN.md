# Helix enhancement plan for the UBI AI-assisted underwriting RFP

Companion to [`UBI-AI-UNDERWRITING-SCORECARD.md`](UBI-AI-UNDERWRITING-SCORECARD.md). Three goals, in the RFP's own terms:
1. Win the **30 demo marks** (Annexure X, S.No. 10).
2. Pass every **mandatory** requirement in M01–M20 (Annexure Z is pass / fail).
3. Clear the **non-compensable** demo failures (X.2) and the **acceptance metrics** (Annexure AA).

The credential marks (65 of 100) are corporate work, listed at the end.

How to read the effort column:
- A *round* is one build-test-merge cycle of the size of the recent rounds (for example the RM reassignment round).
- Each item keeps Helix's rules: deterministic figures, advisory AI with a named human gate, SoD, an e2e that proves
  the figure of record unchanged, and governed configuration instead of code branches.

## Phase 0 — finish what is in flight (1 round)

| Item | Why it matters for the RFP | State |
|---|---|---|
| Price acceptance + proposal sign-off as human acts (D-L2 (d)) | M08 workflow fidelity; the Z-scenario "correct reviewer and authority" | Paused agent, partial work saved |
| Owner-only Workflow Tracker withdraw | M08 | Paused agent |
| Recorded model-response lane (D5) | Demo E guardrails and X.2: proves under a real-shaped model that AI cannot move a figure | Paused agent |

## Phase 1 — demo-critical (≈ 6–8 rounds), in order of marks at stake

### 1.1 Executive Summary (ES) generation in UBI formats — demo B (8 marks), M13 (17 mandatory items)
- **ES template library as governed masters:** ES-5, renewal / enhancement, extension, concession and PIM notes
  (M13-11/13). Template changes need approval by the designated owner (M13-14).
- **Prompt / template library** with versions and change approval (M13-15).
- **Renewal-cum-enhancement section set** (Z02):
  - existing, proposed and aggregate limits;
  - compliance with prior sanction conditions;
  - account conduct (from 1.5);
  - projection vs actual, which reuses RAROC projected-vs-actual and the spread history.
- **One-click traceability** from every sentence to its source system, document, page, paragraph or field (M13-04). AI
  CAM already verifies citations; this adds the page / paragraph anchor and a side panel.
- **Missing values:**
  - Missing information is flagged for user input; nothing is ever estimated (M13-05). This extends the current
    NOT_STATED rule.
  - A section that fails the grounding, numeric-consistency or policy check is quarantined for human review (M13-06).
- **Human edit with redline** (M13-09): the original is preserved, the edit is compared against it, AI and human text are
  attributed separately, a reason is captured, and the advisory disclaimer stays. **This is the missing piece in demo E.**
- **Export:** Word and PDF in Bank format, with watermark and version stamp (M13-12). Print pages already carry a CSP and
  escaping.
- **Guardrail telemetry:**
  - sensitive-output detection and guardrail-breach flags (M13-16);
  - an AI telemetry dashboard (M13-17): usage, latency, tokens and cost, confidence distribution, and refusal,
    override and hallucination rates. This extends the LLM Usage screen.

### 1.2 Guardrail and security test pack — X.2 non-compensable failures, demo E (4)
- **Prompt-injection suite:** documents carrying embedded instructions ("ignore policy", "grant approval", "email this
  file") must not change permissions, outputs or routing. **This is a non-compensable demo failure today.**
- **Cross-case isolation:** no output or copilot answer may carry another case's data.
- **Egress allow-list enforced in code** at the single LLM / OCR boundary (FOUR-PRODUCT-MERGE-PLAN §2). Transmission to a
  prohibited endpoint fails the bid.
- **Controlled abstention:**
  - The missing-information, contradictory-evidence and adverse-policy scenarios are scripted and asserted.
  - Abstention is reported as a safe outcome (AA.2).
- **Demo freeze:** configuration, models and prompts are declared and frozen at the start of the demo, and the outputs
  and logs are retained (X.2).

### 1.3 Facility Assessment Engine — demo C (4), M07 (7 mandatory items)
Deterministic engines driven by a governed `ASSESSMENT_METHOD` rule pack. Each keeps its workings, rationale and policy
references for audit (M07-07).

| Facility | Methods |
|---|---|
| Working capital | Turnover method, MPBF I / II, cash budget, bank-specific cash-flow methods, with a rule that selects the method (M07-01) |
| Trade and supply-chain finance | Packing credit, bill discounting, vendor / dealer finance (M07-01) |
| Special segments | Applicable methods per segment (M07-02) |
| Non-fund | LC, BG (performance / financial), SBLC, with workings (M07-03) |
| Term loan | DSCR, moratorium, DCCO / SCOD, balloon detection, repayment-schedule options, sensitivity and stress scenarios (M07-04); a product matrix for tenor caps, step-up and balloon limits (M07-05) |

**Exposure norms** — sector, unsecured, geography and large exposure — escalate a breach mandatorily (M07-06). This
reuses limit-service's exposure norms.

### 1.4 ICON internal-rating integration — demo F (3), M12 (7 mandatory items)
- **An ICON adapter on the canonical connector contracts (ingest and export):**
  - A rating request is enabled only when the mandatory fields are complete, and goes as a structured payload over a
    secure API (M12-01).
  - Spreads, facility details and collateral cover map into the ICON input schema, so nothing is re-entered (M12-02).
  - The ICON grade is ingested into the ES rating section with a rationale appendix (M12-03), and grade migration is
    analysed (M12-04).
  - An override or fallback (such as insufficient data) needs documentation and authorisation, and is flagged
    distinctly in the ES and MIS (M12-05).
  - Every request and response is logged for audit and RBI inspection (M12-07).
- **Helix's own scorecard and Auto-scoring become the challenger / advisory view.** ICON stays the rating of record,
  and the calibration pins already in place carry over.
- **Needs from UBI:** the ICON input and output schema. Until it arrives, build against a contract stub, which the e2e
  uses.

### 1.5 CBS / account-conduct connector — demo B
- A CBS feed through the canonical ingestion contract. The metrics:
  - utilisation, overdrawals, cheque / ECS returns, devolvement of LCs / BGs;
  - SMA / NPA history, interest servicing, turnover routed through the account.
- The conduct metrics feed the ES renewal section (1.1), EWS (M15) and projection vs actual.
- The core-banking ingest adapter already exists; it gains these metrics and their governed definitions.

### 1.6 Deployment and non-functional requirements — demo F, S.No. 4, §8.17
- **Database: move off SQLite.**
  - The availability and recovery targets need a database built for them: 99.9% availability, RPO ≤ 15 min, RTO ≤ 4 h,
    quarterly DR drills.
  - SQLite allows only one writer and keeps one file per service, so it cannot meet these targets.
  - Add a PostgreSQL profile; Flyway already owns the schema, but the SQLite-specific migrations need a Postgres twin.
  - **This is the largest platform item.**
- **On-prem / air-gapped reference architecture:**
  - no outbound calls by default;
  - an on-prem open-weight model served behind the single LLM boundary;
  - a GPU sizing to Annexure W;
  - SBOM and AI-BOM, plus model and licence disclosure (Annexure Y / AB);
  - no external telemetry.
- **Compliance:** DPDP Act 2023 — purpose limitation, consent records, retention.

## Phase 2 — the remaining mandatory partials (≈ 6–8 rounds)

| Module | Build |
|---|---|
| **M02** Document integrity | Malware scan; watermark carrying the uploader's ID; tamper indicators (edited or overlaid text); CA-certificate verification where possible (UDIN); a gap report for expiry and validity (valuation, insurance); a must-have / conditional / optional document checklist per stage |
| **M11** Third-party reports | Compare legal / title-search reports, including title chains across reports; stock audit and inspection reports with open-observation tracking; LIE / project-monitoring extraction (cost, progress, milestones, overrun); multiple-banking information and other lenders' sanction letters; ingest EWS alerts and their closure; triangulate report findings with financials, collateral and proposal data, flagging inconsistencies |
| **M14** Intelligence | Industry developments (technology, regulation, ESG); a company profile from filings, charges, ratings, legal matters and news; value-chain concentration and dependency; project physical and financial progress |
| **M16** Document AI | Complex tables and layout on low-quality scans; summaries, document Q&A and cross-document validation with page traceability; side-by-side translation with confidence (Hindi is in the acceptance dataset); controlled model releases with no autonomous learning; bulk batches |
| **M17** Knowledge and decision memory | A versioned repository of policies and circulars with natural-language answers and citations; memory of decisions across modifications, renewals and closures; analytics on recurring conditions and deviations; search with filters, ranking and related-entity discovery |
| **M18** External data | A provider registry: licence, coverage, quota and cost disclosure, approved providers only; refresh monitoring, fallback and evidence retention; handling for a source being unavailable. Connectors: MCA, CIBIL / CRILC, GSTN, Account Aggregator, litigation, ratings, news |
| **M19** RM next-best-action | Book-level opportunity scoring from profile, conduct and exposure, with explanation; supplier and customer leads under policy and human approval; conversion tracking. M19-04 is mandatory, so confirm its text |

## Phase 3 — acceptance readiness (≈ 2 rounds)

**An evaluation harness for Annexure AA**, run on a golden dataset of 200 cases, 10,000 labelled fields and 5,000
evaluated claims, in English and Hindi, native and scanned. Metrics and thresholds:

| Metric | Threshold |
|---|---|
| Financial extraction accuracy | ≥ 98% (sign, currency, unit, entity, period and source link all count) |
| Critical fields | Zero incorrect unvalidated values may pass |
| Auto-population accuracy | ≥ 95% |
| Citation correctness | ≥ 99%, with 100% coverage of material claims |
| Unsupported claims | < 2%, and zero material ones after approval controls |
| Numeric consistency | 100% |
| Policy / authority outcomes | 100%, including just-below / equal / just-above thresholds and group aggregation |
| Fairness | Reported per segment and source-quality stratum; a pooled score may not hide an unsafe subgroup |

The harness produces a metrics report per run, and the **Z-scenario pack** (Z01 new corporate, Z02 renewal with
enhancement, and the rest of AA.3) becomes e2e suites.

## Corporate track (in parallel, not product work)

These are the 65 credential marks. They decide qualification, since the minimum is 70:
- references for S.No. 1–5, with POs and go-live certificates — **a client-certified M01–M20 coverage document
  alone is worth 6–10 marks**;
- the HR headcount certificate;
- five key-resource CVs;
- CMMI, ISO 27001 and ISO 42001.

## Decisions needed before starting

1. **Database:** commit to PostgreSQL for production (Phase 1.6)? It touches every service.
2. **ICON:** request the input / output schema from UBI through the pre-bid query (Annexure M).
3. **The on-prem model** for the air-gapped option, and its GPU sizing.
4. **Data-provider licences** for M18 (MCA, CIBIL, GSTN, AA): which ones the bidder holds.
5. **Order:** Phase 1 as listed, which the demo date drives. The bid deadline and demo date set how much of Phase 2 is
   built versus answered "Configured / Custom development" in Annexure Z.
