# Held roadmap — requirement gaps from an AI-assisted credit underwriting RFP (2026-12)

**Status: HELD — not scheduled.** The owner asked (2026-12-26) to keep these items in a separate roadmap and come back
to them later. Nothing here is in a lane, a brief or a batch; `docs/PRODUCT-ROADMAP.md` and `docs/RFP-ROADMAP-PLAN.md`
stay the scheduled roadmap. When an item is picked up, move it there (or into a lane brief) and delete it here.

**Source.** A requirement-by-requirement alignment of a bank's AI-assisted credit underwriting RFP against product/base
after integration batch 4 (regression at a64e9488, 281 of 281 suites green), each row rated with its evidence, then
checked against the code. This file holds only what the product does not yet do, in our own words; the RFP is the bank's
confidential document and is not reproduced. Each item keeps its row reference in backticks so it can be traced back to
the alignment.

**Where the product stood** (for scale): of 155 functional rows (one of them answered as a bidder obligation), 37 were
met (as shipped, once the bank's content is configured, or once its systems are connected), 114 partial and 3 gaps; of
411 technical, AI, security and non-functional rows, 126 met, 64 built but to be proven on the bank's data or
infrastructure, 211 partial and 10 gaps. A partial usually misses one named sub-clause, not the capability. 394 bidder
obligations (forms, eligibility, services, contract) are not product and are not held here.

**Sizes** are the ones in `docs/PRODUCT-ROADMAP.md` (S ≤ 1 build-test-merge round, M 2–3, L 4 or more). Items are one
per requirement row, so one piece of work often closes several rows and the sizes do not add up: the shared work is
listed first. The thesis holds for every item: AI drafts and suggests, a named human (or a signed deterministic policy)
decides, figures are deterministic, bank-specific content is governed configuration.

**Count:** 338 rows — 13 gaps and 325 partials; 19 sized L, 220 M, 99 S.

## Shared work

Each line is one piece of work and the rows it would close (rows listed in full below).

- Maker-checker on the model configuration (LLM_CONFIG saves in one step today), with a passing-evaluation gate and a
  one-step rollback: 8.16-CHG, 8.16-RB, 8.19-cab-control, 8.23-1.2, 9.3-9, 9.4-4, 9.9.3-change, AA-GATE-1, Z23, Z29.
- Borrower-, book- and unit-scoped reads on case, document and export paths, the copilot carrying the user's
  entitlements, and the peer benchmark OFF by default: X.2-NC2, Z24, Z13, 8.23-7.2, 9.3-7, 8.15-L2.
- A tamper-evident (hash-chained) core audit trail: M08-11, 8.1.6, 8.17-NFR-AUD, 9.8-6.
- Concession authority tiers as configuration, not code: M06-06, M06-07, 8.13-7, 9.6-1, 9.6-2, W.1-policy-rules.
- The built-in modules' Python dependencies and container images in the SBOM, a CBOM and the CERT-In xBOM set:
  8.18-SDLC, 8.23-16.0, 8.23-16.1, 8.23-16.3, 8.23-16.4, 8.23-16.5, 8.23-16.11, 8.23-16.15, 8.23-15.7, 21-sbom, 51.1,
  78-Y.2, 9.8-4.
- A governed tool layer (MCP-compatible catalogue, schema validation, RBAC, invocation log, revocation): 8.15-MCP0,
  8.15-MCP1, 8.15-MCP2, 8.15-MCP3, 8.15-MCP4, 9.3-7, 9.3-8, 8.15-L5.
- Historical import into the decision memory (legacy CAMs, sanctions, resolutions), with mapping, reconciliation and a
  migration tool: 8.8-HM-1, 8.8-HM-2, 8.8-HM-3, 8.9-M11, M17-02, 8.3-ingest-history, 8.5-1, 8.6-UC1-2, 8.7-3, X.2-DATA,
  W.1-migration, Z18.
- Built-in module failover across sites with a stated RTO / RPO (section 4): Z17, 8.17-NFR-DR, 9.1-6, 9.1-8,
  W.II-note4i, W.1-availability, W.1-rto-rpo, 22.2-uptime, 22.8-rto-rpo, 50.4.1-iv-cia-resilience, 8.22-bcp,
  16.1-dc-dr-sites, 23.1-m4-dr-drill.
- A complete, re-importable exit / case export bundle: Z20, 34-data-export, 8.22-exit-export.
- AI-drafted replies to risk and committee observations: M13-10, 8.14-15.

## 1. Before any demonstration on bank data (6)

No case may see another case's data, no environment holding bank data may run on shipped demonstration logins, and a
renewal shown on the bank's own cases needs its earlier sanction note, written outside Helix, to feed the renewal pack.
Two settings also matter: run under ENFORCED authentication or the bank's identity provider (the shipped default is
PERMISSIVE), and switch the AI CAM peer benchmark OFF. See also 9.3-7 (the copilot's upstream reads), 8.15-L2 and
AA-GATE-1.

- `X.2-NC2` (M) The AI CAM peer benchmark ships ON (`peer_benchmark_enabled` true) and prints other borrowers' names and
  signed figures in the memo; it should ship OFF. Case and document reads are not scoped by borrower (see Z24).
- `Z24` (L) Case and document reads are not scoped by borrower. The AI CAM peer benchmark is ON as shipped.
- `Z13` (L) General case, document and export reads are not scoped by book or unit.
- `8.23-7.2` (M) Borrower and proposal entitlements are not checked on every read before retrieval and generation.
- `78-Y.4` (S) UserSeeder creates 26 demo logins sharing a published password on every fresh install; no production
  switch omits them, so the bank must disable each.
- `X.2-DATA` (M) A previous sanction note authored outside Helix cannot feed the renewal pack's prior conditions and
  projections.

## 2. Gaps — not built (13)

Functional:

- `M11-02` (M) Report kinds, field maps and observation extraction for the bank's end-use verification and
  credit-monitoring report formats; the bank's templates are needed.
- `M13-10` (M) An AI drafter for observation replies grounded in proposal data, with a credit-officer confirm gate.
- `M15-03` (M) Stress-transmission alerting from linked value-chain parties is not built.

Technical:

- `8.9-M11` (L) Import of historical resolutions, mapping to proposals and borrowers, and a measured mapping metric.
- `8.15-MCP0` (L) A governed MCP-compatible tool layer for agentic orchestration.
- `8.20-oracle-db` (L) No Oracle dialect or migration line (PostgreSQL 16 and SQLite only).
- `Z20` (L) A complete, re-importable case export bundle (sources, citations, rules, versions, audit) and its importer.
- `8.8-HM-3` (M) Build the migration reconciliation report, exception queue, sign-off workflow and sampling
  certification.
- `8.15-MCP3` (M) A tool catalogue with these attributes and per-tool approve, suspend and revoke.
- `8.23-15.3` (M) Hybrid key-exchange and signature support.
- `9.3-8` (M) MCP layer with tool catalogue, schema validation, RBAC, immutable invocation log and revocation.
- `8.23-15.7` (S) Cryptographic inventory and the CERT-In v2.0 xBOM set.
- `8.23-16.5` (S) CBOM covering AES-GCM, HMAC-SHA256, PBKDF2, Fernet, TLS policies and key references.

## 3. Large partials (L, 13)

- `8.3-integrate` (L) No adapters for the legacy loan, LOS and loan automation systems, the bank's DMS / inward
  register, trade-finance / treasury, ITSM, SIEM / DLP; no messaging or event-streaming interface; built adapters only
  stub-proven.
- `8.8-HM-1` (L) No bulk historical import. Legacy CAMs, sanction letters, resolutions, minutes and deviations cannot
  enter decision memory, which indexes only Helix's own decisions.
- `8.8-HM-2` (L) No mapping of resolutions to proposals. No persistent vector index. Relationships are queries, not a
  knowledge graph.
- `8.17-D4` (L) No Kafka or event-bus adapter; no distributed tracing/OpenTelemetry.
- `8.17-NFR-SCL` (L) Helix ships the built-in modules single-writer on SQLite and runs one copy each. AI CAM
  (CAM_DB_URL, SKIP LOCKED claims) and FinExtract (FINEX_DATABASE_URL) already run on PostgreSQL upstream, but this is
  neither packaged (no postgres extra in the AI CAM image, single-writer CMD) nor proven in Helix; Auto-scoring is
  SQLite-only (the larger part). Headroom unmeasured.
- `8.23-9.1` (L) No data, concept or model drift detection and no calibration monitoring for AI capabilities. Partial
  today: AI CAM's findings dashboard (untraced figures, refused suggestions) and the C4 telemetry groundedness proxy.
- `8.23-11.1` (L) No comparison of appraisal-identified risks or overrides against later conduct and SMA/NPA by vertical
  or segment.
- `8.23-11.2` (L) No back-testing or out-of-sample harness for AI outputs; no label selection-bias assessment.
- `9.1-4` (L) Entity model is JPA code with Flyway schema, not metadata-driven; field-level lineage covers spreads,
  extractions and ingests, not every party, covenant or decision field.
- `9.3-4` (L) No knowledge graph or proposal-to-resolution graph; no on-premise enterprise vector database; Azure AI
  Search is cloud, unproven live, outside the egress allowlist and airgap_check.
- `9.3-7` (L) No registered, narrowly scoped tool catalogue for agents; AI CAM's four-agent pipeline calls only the
  model; copilot upstream reads do not carry the user's entitlements.
- `M12-06` (L) No ingest of RWA, IRAC, provisioning or ECL from bank engines as of record; no spread, covenant or EWS
  export feeds.
- `W.1-migration` (L) No bulk historical document migration tool; throughput unmeasured; no SQLite-to-PostgreSQL data
  copy tool.

## 4. Built-in module DR and availability (13)

The database has a streaming standby and a drilled failover; the three built-in modules (AI CAM, FinExtract,
Auto-scoring) state no RTO / RPO, run one copy on AWS / Kubernetes, and reach the DR site only by a volume restore. The
hot standby is proven on one host for FinExtract and Auto-scoring only.

- `8.17-NFR-DR` (M) Module RPO/RTO Not stated.
- `8.22-bcp` (M) Built-in modules' SQLite stores are not replicated (volume backup / restore only, RTO / RPO not
  stated); AI CAM takeover not proven by a drill.
- `9.1-6` (M) The database has a streaming standby, but the built-in modules (AI CAM, FinExtract, Auto-scoring) reach DR
  only by restoring a backup of their volume: no module replica at the DR site.
- `9.1-8` (M) Module hot standby proven on one host for FinExtract and Auto-scoring only; AI CAM takeover and cross-host
  lock unproven; module stores single-writer; protected-export and CAPTCHA state per instance.
- `16.1-dc-dr-sites` (M) Built-in modules (AI CAM, FinExtract, Auto-scoring) reach the DR site only by volume backup /
  restore, with RTO / RPO not stated.
- `22.2-uptime` (M) No measured production uptime. AI CAM standby takeover not drilled; each module has one writer.
- `22.8-rto-rpo` (M) Module (AI CAM, FinExtract, Auto-scoring) RTO/RPO stated as Not stated.
- `23.1-m4-dr-drill` (M) Switch-back to DC (pg_rewind) and a cross-site drill not proven; AI CAM takeover unproven;
  modules recover by volume restore with RTO/RPO not stated.
- `50.4.1-iv-cia-resilience` (M) Module hot standby only on the compose override (AWS / K8s run one cold-restarted
  copy); AI CAM takeover not drilled; module RTO / RPO Not stated.
- `W.1-availability` (M) Not demonstrated in production; module HA partial (see 9.1-8).
- `W.1-rto-rpo` (M) Built-in modules' RTO / RPO Not stated; no cross-site DR drill.
- `W.II-note4i` (M) The database has a streaming standby, but the built-in modules (AI CAM, FinExtract, Auto-scoring)
  reach DR only by restoring a backup of their volume: no module replica at the DR site.
- `Z17` (M) Failback (the old primary rejoined by pg_rewind) is documented, not drilled. Module RTO/RPO not stated; AI
  CAM standby takeover not drilled.

## 5. Evaluation metrics the harness does not yet measure (18)

These capabilities are built, but `scripts/eval_harness.py` has no metric for them, so they cannot be proven on the
bank's golden dataset until one is added (thresholds stay in `EVAL_ACCEPTANCE`).

- `8.9-GOLDEN` (M) The harness does not drive AI CAM memos or FinExtract. No metrics for entity matching, search
  relevance or resolution mapping.
- `8.9-M02` (M) The harness does not drive the FinExtract or covenant paths.
- `8.9-M03` (M) The harness does not score ES (AI CAM memo) fields.
- `8.9-M10` (S) No harness metric for matching accuracy.
- `8.9-M12` (S) No relevance metric in the harness.
- `8.23-4.1` (M) No false-positive/false-negative rates, confidence calibration or proxy-variable analysis.
- `9.9.2-validation` (M) Harness has no calibration, robustness, bias or stability metric; independent validation on
  representative bank data not performed.
- `9.10-entity-matching` (S) Matching accuracy not measured.
- `9.10-es-autopop` (M) No harness metric measures ES structured-field auto-population.
- `9.10-groundedness` (S) No dedicated groundedness metric.
- `9.10-search-relevance` (S) No relevance metric; bank query set needed.
- `22.5-citation` (M) AI CAM memo citations not yet measured by the harness.
- `22.5-es-autopopulation` (M) Harness measures spread-line auto-population, not ES structured fields.
- `22.5-fin-extraction` (M) FinExtract extraction path not in the harness.
- `AA.2-AUTOPOP` (M) The harness does not score ES/memo fields.
- `AA.2-CIT` (M) The harness does not measure citation accuracy, the AI CAM memo narrative included.
- `Z21` (S) No fairness metric beyond the strata.
- `Z28` (S) No calibration analysis comparing confidence bands with observed accuracy.

## 6. Other functional partials, by module (113)

### M01 — Origination and deal structuring (12)

- `M01-05` (M) No pull of an ETB customer's legacy facilities, prior covenants or terms from CBS / the legacy loan
  system / DWH / sanction repository; existing facilities are entered manually.
- `M01-09` (M) No per-borrower view of actual fee income, ancillary business or renewal pricing history.
- `M01-10` (M) Customer-360 is per deal; no group view, fund / non-fund / derivative split, open conditions, opportunity
  flags or last-interaction history on the one screen.
- `M01-02` (S) No LLPIN field and no Customer ID / Prospect ID key; no identifier search endpoint; a dedup match only
  reports and does not block prospect creation.
- `M01-03` (S) No BSR code, typed LLPIN or administrative address type; DCCO / COD not on the profile (only a term-loan
  assessment input).
- `M01-04` (S) CounterpartyGroup holds no nature-of-group-support field; the IP note has no group profile section.
- `M01-06` (S) Moratorium and repayment structure are not captured on the requirement; they are entered later at
  assessment or in the post-sanction schedule.
- `M01-07` (S) Repayment structure and moratorium are captured but not priced; margin is no lever; no
  delegated-authority effect shown; RAROC calculator and fee optimiser are separate tools.
- `M01-08` (S) No structured competitor lender, rate and fee fields; no supporting-document link on the concession
  request.
- `M01-11` (S) Login queues show only the person's own items; branch / region scoping exists only on report datasets,
  dashboards and the deal list (no role as shipped).
- `M01-12` (S) No routing of the hand-off to a CPU / credit unit by originating branch or region; the acknowledgement is
  only the claim act.
- `M01-13` (S) Live use needs a licensed Account Aggregator; inbound AA consent-status notifications are not built.

### M02 — Document collection and integrity (7)

- `M02-01` (M) No pre-sanction recommended-document master by facility, segment, NTB / ETB and scheme with must-have /
  conditional / optional classes.
- `M02-02` (M) No drag-and-drop, no server file-type allow-list, no versioning of uploaded documents; watermark only on
  downloaded PDF copies.
- `M02-04` (M) Threshold is a code constant; the fixed type enum lacks ITR, MCA filing, board resolution, sanction
  letter, legal opinion and separate BS / P&L / CF.
- `M02-06` (M) No cryptographic DSC verification; flagged documents are not routed to a risk-control unit queue; no
  bank-wide exception report.
- `M02-08` (M) No generic link from a document to the ES fields or policy requirements it supports.
- `M02-03` (S) With tesseract a scanned PDF yields no text (no page rendering); Word / PowerPoint text is never read;
  OCR is off as shipped. e2e_doc_office covers output only.
- `M02-05` (S) Completeness is checked only against AI CAM's memo-format required documents (NEEDS_INFORMATION) or a
  channel's requiredDocuments; there is no branch gap report against a recommended list.

### M03 — Borrower, promoter and group due diligence (5)

- `M03-02` (M) A wilful-defaulter / suit-filed flag lands from the bureau and CRILC domains, for the borrower only. No
  standalone CIC wilful-defaulter list, ECGC SAL / cover or CFR domain is authored, and none is checked against every
  party; NEGATIVE_LIST matches only the borrower's name and country.
- `M03-06` (M) No due-diligence section in the figures package or proposal quoting screening, bureau and report findings
  with a source per observation.
- `M03-01` (S) No CEIB domain (it can be added as an EXTERNAL_DATA_DOMAIN record, but none is authored); no Company
  Secretary diligence-report kind in E2's closed list; every provider is a contract stub.
- `M03-03` (S) No branch credit report or pre-sanction visit report kinds; confirmed observations do not flow into an ES
  section.
- `M03-05` (S) The closure note on a disposition is optional; no escalation routing or queue for adverse bureau or
  litigation findings.

### M04 — Policy, rules and guardrail engine (10)

- `M04-03` (M) Deviation identification is hard-coded (below-hurdle RAROC, rating override); ELIGIBILITY_POLICY masters
  have versions but no effective dates.
- `M04-04` (M) Eligibility has HARD (blocking) and SOFT (overridable) rules, but nothing marks a rule as regulatory
  rather than bank policy, and exposure-norm breaches only escalate authority, never block.
- `M04-06` (M) Authority is determined per deal, not per facility or waiver; concession tier bands and roles are partly
  hard-coded.
- `M04-07` (M) No consolidated per-proposal matrix joining each item to clause, requirement, provision, variance,
  authority and resolution.
- `M04-08` (M) No deviation-category master with its own route; the highest-authority rule is not applied across
  multiple concessions.
- `M04-09` (M) Simulation for three pack types only (not eligibility, DOA or norms); no one-step rollback; masters have
  no scheduled activation.
- `M04-11` (M) No impact analysis of a policy-library circular, or of an eligibility / DOA change, on in-pipeline
  proposals.
- `M04-01` (S) Applicability is free-text document tags, not structured segment / sector / facility / band / scheme; no
  clause-level tags linking passages to rules.
- `M04-02` (S) Retrieval is question-driven only; no lookup of applicable circulars from a proposal's facts.
- `M04-10` (S) No plain-language explanation is generated: the record holds per-rule codes, values and outcomes.

### M05 — Financial spreading and projections (10)

- `M05-01` (M) No audited / provisional / MIS status on a period; borrower projections are not ingested (projections are
  driver-built).
- `M05-02` (M) No CMA data output in the bank's form layout; trading, services, infra / SPV, NBFC / HFC, InvIT / REIT
  and real-estate templates not seeded.
- `M05-06` (M) Projection validation compares the prior confirmed projection with actuals per line, with tolerance flags
  (PROJECTION_VALIDATION_POLICY, shipped inactive). Not built: the reasonableness of a NEW projection against history
  trends, capacity, order book, sector benchmarks or the operating cycle.
- `M05-08` (M) No cross-statement conflict rules (sales vs cash flow, diversion, revaluation-masked TNW); findings do
  not feed the figures package or ES.
- `M05-04` (S) Narration is required only for material overrides; no analytics on recurring spread adjustments.
- `M05-05` (S) Average DSCR is the mean of yearly DSCRs, not the aggregate method; TOL/TNW, FACR, ISCR and
  operating-cycle definitions are not shipped.
- `M05-07` (S) No capture of the analyst's reason for each variance.
- `M05-09` (S) Benchmarks are keyed by sector only; the peer cohort does not compare financial ratios; no segment
  threshold bands on trends.
- `M05-10` (S) No intercompany elimination; no group financial section in the ES or figures package.
- `M05-11` (S) Dependent sections are not re-populated automatically; a person must regenerate the memo or proposal.

### M06 — Pricing, RAROC and charges (7)

- `M06-01` (M) No card-rate matrix: benchmark-linked rate, external rating, exposure band, term-loan / sector premium
  and collateral concession are not pricing inputs, and there is no scheme-precedence rule. A PEER_PRICING grid (segment
  x grade x product) is shown beside the price, never applied, and the BENCHMARK master feeds only servicing.
- `M06-02` (M) ONE_TIME charges only: recurring (commitment, periodic LC/BG commission) and event charges (prepayment,
  forex) refused; no effective dating; no charges screen.
- `M06-04` (M) Charge ranking is not a pricing input; ancillary business / cross-sell income is not considered in the
  recommendation.
- `M06-06` (M) A concession is detected only when a person proposes a rate, against the recommended rate (no card rate);
  free-text reason, no reason-code master; tier names and the 50 bps band hardcoded.
- `M06-08` (M) No hedge/forward premium component and no FCTL/FCNR-specific simulation.
- `M06-05` (S) No rating rationale field; proven only against simulated provider/stub; pull on request, no push feed;
  live agency contract needed.
- `M06-07` (S) No risk-premia tables; no concession ceiling or rate floor; concession tier names and the 50 bps
  relationship-head band are code, not configuration.

### M07 — Facility assessment (3)

- `M07-02` (M) No segment-specific limit methods for NBFC/HFC (e.g. drawing power on book debts, leverage caps), InvIT
  or REIT.
- `M07-04` (M) No means-of-finance table, promoter contribution, project DER or IRR (only a debt cap as a share of
  project cost); no implementation-delay or cost-overrun stress.
- `M07-01` (S) Flexible Bank Finance not built; Operating Cycle exists only as the single BANK_CASH_FLOW formula hook
  (seeded, proven), so it cannot sit beside another bank-specific method.

### M08 — Workflow, delegation and routing (6)

- `M08-01` (M) No drag-and-drop designer; ordered stages plus send-back, not arbitrary directed-graph transitions.
- `M08-02` (M) No governed field catalogue mapping canonical fields to every ES template field.
- `M08-03` (M) Deviation is a boolean, not a count; concession and override authority are not routing inputs; no
  recommending-authority chain.
- `M08-04` (M) No ES/synopsis circulation and no observation-and-reply register; minutes narrative and corrections not
  built.
- `M08-11` (M) Platform audit_events carry no hash chain or chain-verification endpoint; append-only is by application,
  not DB-enforced.
- `M08-07` (S) No ticket/work item created automatically on SLA breach; tickler tickets are manual only.

### M09 — Collateral, security and covenants (6)

- `M09-02` (M) No primary vs collateral classification; no facility-wise security cover or FACR (only the deal-level
  effective cover total and LTV); no group-level apportionment.
- `M09-03` (M) One flat haircut per type: no liquidity or volatility methodology; monitoring items are advisory, with no
  escalation route.
- `M09-04` (M) Revaluation is triggered by valuation age (valuationMaxAgeDays) or by a market-price LTV breach
  (MARKET_DATA feed, human apply gate); there is no due-date diary, no dilution-risk monitoring and no security-type /
  provider concentration metric (the COLLATERAL_VALIDITY dataset lists the rows only).
- `M09-05` (M) Conditions are not derived from ES sections (security, deviations, assessment, rating); no single
  pre/post segregated list.
- `M09-01` (S) No charge type (mortgage/hypothecation/pledge) or charged amount fields; valuer not separate; no sum
  insured.
- `M09-06` (S) No insurance-adequacy check (sum insured vs value not held).

### M10 — Sanction communication and documentation (4)

- `M10-04` (M) No tracker screen; modification and satisfaction filings not built; delivery OFF; live CERSAI/ROC
  connection needed.
- `M10-07` (M) Limit lines only (no pricing, tenor, repayment or conditions); reconciliation by count only; delivery
  OFF; live CBS / loan automation system needed.
- `M10-05` (S) No sum insured (only extracted, advisory, by collateral intelligence) and no bank-clause field on the
  register; one warning threshold, not 60- and 30-day stages.
- `M10-08` (S) Review frequency has no exposure-size dimension.

### M11 — Third-party reports (5)

- `M11-04` (M) TEV and ASM report kinds; LIA naming; extraction of the engineer's recommendations.
- `M11-05` (M) Consortium / JLF minutes and exchange-of-information report kinds, with their decisions and observations.
- `M11-06` (M) No connector ingesting the bank's EWS-system alerts and their closure status.
- `M11-03` (S) Internal, concurrent and credit audit report kinds and their field maps.
- `M11-07` (S) No comparison with proposal data (proposed facilities, project cost); the discrepancy summary does not
  reach the memo.

### M12 — Internal rating system and risk-model integration (3)

- `M12-01` (S) The request is a person's act, not triggered by spread/assessment completion; no outbound authentication
  credential to the internal rating system.
- `M12-03` (S) Score and key drivers are not in the contract; no rationale appendix in the ES.
- `M12-05` (S) No supporting-document attachment; MIS / report datasets do not carry the rating-of-record flag.

### M13 — Executive summary / CAM and committee synopsis (10)

- `M13-01` (M) Shipped memo lacks due-diligence (KYC / screening / site visit), SWOT and ancillary-business sections,
  and the package carries no such data; recommendation is human-only by design.
- `M13-02` (M) Modification, concession, reduction, substitution and restructuring notes get no amendment terms in the
  package; no unhedged foreign-currency exposure workings or takeover-norm checks exist; bank templates per type to
  author.
- `M13-04` (M) Narrative statements are not each cited; citation is figure-level and section-level, not per statement.
- `M13-07` (M) No cross-check of rating vs assessment vs collateral adequacy vs due diligence vs recommendation.
- `M13-11` (M) No EOI note format; the one-pager is a separate memo request drafted from the package, not a synopsis of
  the deal's full ES; bank formats to author.
- `M13-12` (M) No cover page, contents, proposal-flow page, bank headers / footers or Word page numbers.
- `M13-13` (M) Figures package carries no amendment, extension or concession terms; modification, extension and
  process-note formats not shipped.
- `M13-14` (M) Published ES not WORM-locked; post-publication change not gated by a designated authority; watermark only
  on drafts.
- `M13-08` (S) Memo narratives store confidence 0.0 and state no assumptions or uncertainty.
- `M13-16` (S) No detector for PII or other sensitive content in model outputs.

### M14 — Industry, company and value-chain intelligence (5)

- `M14-01` (M) No industry research or market data feed; market size, demand-supply, key players, raw-material price
  trends, technology and ESG are not structured content; refresh is manual authoring.
- `M14-02` (M) No financials or peer-comparison section in the dossier; NTB depth depends on live MCA/litigation
  provider mappings, shipped only as synthetic reference wires.
- `M14-03` (M) Revenue/purchase shares NOT_STATED (no concentration line in spread); no per-party receivable/payable
  exposure or credit-impact assessment; GST parties in dossier were cut.
- `M14-04` (M) No structured project record (cost, capacity, technology, location, contractors, funding structure,
  approvals); LIE-extracted progress and overrun are not carried into the company-intel project view.
- `M14-05` (S) No bank-template note or presentation export (Word/PPT) for dossiers and industry notes; no dossier
  dashboard.

### M15 — Monitoring and early warning (4)

- `M15-01` (M) Scan is on demand (bank scheduler), not continuous; external triggers only news and litigation; no market
  or commodity sources; rating actions and filings do not alert.
- `M15-02` (M) No composite borrower score; the named events (diversion, auditor/management change, statutory default,
  rating action, insolvency, plant closure) are not distinct correlated signal types.
- `M15-04` (M) No CAP screen in the UI; no RBI red-flagged-account (RFA) workflow; severity escalation matrix not
  governed.
- `M15-05` (S) EWS signal history, CAP actions and monitoring-visit history are not carried into the renewal ES.

### M16 — Document AI and cross-lingual (5)

- `M16-04` (M) Document types and classification/extraction rules are code (DocumentClassifier); LLM_CONFIG change is a
  one-step save, not a maker-checker model release.
- `M16-05` (M) Origination text extraction is synchronous, capped at 40,000 characters and 60 pages; no bulk batch
  queue; 1,000-page processing unproven.
- `M16-01` (S) Built-in tesseract cannot render scanned-PDF pages (cut); low-quality scan accuracy NOT_ASSESSED
  (synthetic NOISY CER high); complex tables unproven on bank samples.
- `M16-02` (S) No per-document summarisation capability.
- `M16-03` (S) Built-in tesseract OCR cannot read scanned PDFs (needs the http OCR service); ambiguity is flagged only
  for glossary-listed terms; Indic translation quality on bank samples is unmeasured.

### M17 — Knowledge repository and decision memory (4)

- `M17-02` (M) No ingestion of the bank's historical pre-platform appraisal notes, sanction letters and committee
  resolutions at section level.
- `M17-04` (M) No single search across all documents and companies; no Boolean syntax; semantic layer is a bundled
  64-concept hash embedder, no production embedding model.
- `M17-05` (M) No knowledge-graph store or graph view linking borrowers, groups, promoters, facilities, securities and
  decisions.
- `M17-01` (S) Types limited to POLICY, CIRCULAR, MASTER_DIRECTION, GUIDELINE (no manual, SOP, ES format, external
  content); reads not role-scoped per document.

### M18 — External data connectors (1)

- `M18-01` (M) Wire mappings are synthetic (each real provider format needs a code mapping); no stock-exchange,
  industry/market or macro-data connector; no live licensed source proven.

### M19 — RM opportunities (1)

- `M19-01` (S) Product list is hard-coded (ClientPlanningTemplateService.PRODUCT_CATALOGUE); no governed segment/product
  eligibility rule pack.

### M20 — MIS, dashboards and administration (5)

- `M20-04` (M) Report runs are not archived (re-run live; scheduled sends carry no rows); no bank-configured retention
  period for reports and documents (RETENTION_RULE covers personal data).
- `M20-05` (M) Master records take effect on approval; no future effective-from dating outside rule packs.
- `M20-06` (M) Periodic access-review (recertification) campaign was cut from U4 lane d; AD/IdP integration proven only
  with a locally signed token.
- `M20-02` (S) No book-wide dataset of pricing concessions or rate variance against pricing of record; pricing variance
  shown only as projected-vs-actual RAROC.
- `M20-03` (S) BRD reports are authored as definitions; any needing a field outside the datasets needs a new DatasetSpec
  (code).

## 7. Other technical partials, by product area (162)

### Appraisal content, methods and request types (30)

- `8.5-1` (M) Sanction history only for deals decided in Helix; no legacy sanction-repository import.
- `8.5-5` (M) No evidence-based explanation or credit-implication field; seeded lines only REVENUE / EBITDA / DEBT;
  same-counterparty SOLO basis only.
- `8.5-6` (M) No TEV report kind: E2 reads valuation, legal-title, stock-audit, inspection, LIE and other-lender
  sanction only. A TEV reaches AI CAM only as a document. Bank methods and margins still to author.
- `8.5-9` (M) SWOT exists only in the risk note, not as an ES section. Risk-review observations and replies are not
  structured. E2 findings and their dispositions are not carried into the ES.
- `8.6-UC1-2` (M) No sanction-repository adapter: a sanction decided outside Helix feeds no prior conditions, covenants
  or accepted projections. Documents pulled from a DMS stay documents.
- `8.6-UC1-5` (M) Lines compare spread values only, so current ratio, TOL / TNW, DSCR, operating cycle and capacity
  utilisation cannot be compared. No PAT or cash-accrual line is seeded.
- `8.6-UC1-ORCH` (M) No orchestrator runs steps 1-9 from a single request; people or a script drive the chain step by
  step. Human gates (spread confirm) stay by design.
- `8.6-UC1-VAR` (M) No structured reason, temporary-vs-structural reading, impact, mitigants, data gaps or follow-up per
  variance.
- `8.6-UC2-2` (M) No DPR, TEV or PPA report kind and no extraction for them. No import of a financial model into
  projections.
- `8.6-UC2-3` (M) No means of finance, promoter contribution, DER, project IRR, or delay / cost-overrun sensitivity.
- `8.6-UC2-4` (M) Eligibility facts include spread ratios (ratio.DSCR, ratio.GEARING) but no external-rating, DSRA,
  project-DER or DCCO facts. DCCO / SCOD breaches come from the assessment, not the policy.
- `8.13-6` (M) No covenant or DCCO modification request type; no note generated; committee-class amendments refused 409.
- `8.13-7` (M) No note bound to the concession, waiver or deviation record. Concession tiers are partly hard-coded (50
  bps, fixed roles). Charge waivers and CAD deviations use no DoA matrix. No margin-deviation flow.
- `8.13-9` (M) No substitution, NOC, pari-passu or ceding-of-charge request type or note.
- `8.13-10` (M) No change-of-constitution / management request type; no restructuring detailed-note template.
- `8.13-11` (M) No unhedged foreign-currency exposure workings, derivative or CEL limit computation.
- `8.13-13` (M) No takeover-norm checks; eligibility FACTS hold no takeover facts.
- `8.13-GEN` (M) No request-type key in DealSelector for workflow / DoA / variants; post-sanction amendment flows
  generate no note.
- `8.14-15` (M) No AI-drafted reply to a risk or committee observation (QueryService makes no model call). Observations
  and their replies are not an ES section.
- `Z03` (M) No original-vs-revised restatement detection. Unit and scope flags exist only on the FinExtract path, not in
  Doc Intelligence extraction.
- `Z06` (M) No sources-and-uses or means-of-finance statement; only projectCost × maxDebtShareOfProjectCost is checked.
- `8.6-UC1-3` (S) No stock-statement extraction: drawing power is computed from a borrowing base someone enters, and
  only a stock-audit report's figures are parsed (E2).
- `8.13-4` (S) Ca-short-note selects only review_type short_note, so an ad_hoc request drafts the full template unless
  the bank maps one. Temporary-limit lapse not separately proven.
- `8.13-5` (S) Extension amendments generate no note; interim review is not a request type.
- `8.13-8` (S) No note generated; post-sanction interchangeability change is not a request flow.
- `8.13-14` (S) Workflow and DoA cannot select on request type.
- `8.14-8` (S) Ancillary business (fee, float, forex income) is captured neither from CBS nor in RAROC. The charges
  section (secCharges) exists but is in no shipped format.
- `8.14-12` (S) Findings and observations are not read into the figures package or any proposal section.
- `Z04` (S) A reviewer's correction records a reason but no link to an evidence document or page.
- `Z05` (S) No sensitivity or stress analysis for working-capital methods; stress scenarios exist for term loans only.

### Integrations, data and migration (19)

- `2.6-ecosystem` (M) No loan automation system adapter; no adapter to the bank's DMS (own filesystem / S3 store; the
  MER 'DMS feed' is only an audit event).
- `8.3-ingest-history` (M) No bulk back-load of legacy sanction notes, resolutions or credit records (decision memory
  indexes only Helix decisions); policy upload is one text-layer file at a time, no OCR.
- `8.7-1` (M) No CBS customer-master (CIF) read. No transaction feed beyond repayments. The bank's IRAC is not read as
  of record. The core-banking wire mapping still has to be built.
- `8.7-2` (M) No inbound read of existing sanctions, terms and covenants from the legacy loan, LOS and LMS systems. The
  legacy-system mapping still has to be built.
- `8.7-3` (M) No warehouse read adapter. Historical sanction data cannot be imported into decision memory.
- `8.7-4` (M) No write-back to the bank's DMS or inward register. A connector to its API still has to be built.
- `8.7-5` (M) RWA and ECL are not read from the bank's risk engines; Helix computes its own. The internal-rating-system
  mapping still has to be configured and proven live.
- `8.7-6` (M) No adapter for the bank's EWS/FRMS alerts or red-flag status. externalDomain accepts only NEWS and
  LITIGATION.
- `8.7-7` (M) Interactions and opportunities are not exchanged with the CRM. Leads arrive only as channel-intake
  applications or borrower pulls. Write-back carries case status and the proposal only.
- `8.7-8` (M) No feed for derivative or treasury exposure; MARKET_DATA for SA-CCR exists as a contract only. Forex deal
  positions are not read.
- `8.7-13` (M) No SIEM log forwarder and no PAM, DLP or DAM integration. ISO-CONTROLS.md leaves SIEM and DLP to the
  bank.
- `8.7-STD` (M) No circuit-breaker library. No uniform dead-letter queue across feeds. Reconciliation reports exist per
  feed, not as one consolidated report.
- `8.8-DM-1` (M) No published data dictionary or metadata catalogue. Lineage with transformation and quality status is
  not held for every element.
- `8.8-DM-2` (M) The tokenised non-production extract covers counterparties only, not full cases or documents.
  Encryption covers curated columns only.
- `8.8-DM-3` (M) Archival only registers rows, which stay in place. DMS document bytes are outside retention and secure
  destruction. Backup RTO/RPO for the module stores is not stated.
- `8.23-6.1` (M) No systematic reconciliation of MCA and bureau values against financial statements and bank records.
- `Z18` (M) No migration reconciliation of counts, hashes and metadata.
- `8.7-14` (S) No ITSM (ticketing) connector.
- `22.6-feed-failure-alert` (S) No alert on inbound feed failure or absence (core-banking exposure / conduct, the
  internal rating system, hub provider calls); no 1-hour detection timer.

### AI platform, retrieval and orchestration (17)

- `2.3` (M) Core knowledge retrieval is BM25 plus a deterministic lexicon embedder (off as shipped); only AI CAM's
  document ranking uses a model embedder; no on-premise vector store.
- `8.3-supply` (M) No on-premise vector database: AI CAM stores JSON vectors (brute-force cosine) or uses cloud Azure AI
  Search; core stores none. No AI model bundled.
- `8.15-L1` (M) No legacy loan, LOS and LMS systems or data-warehouse connector; bank CBS adapter mapping to be built
  per deployment.
- `8.15-L2` (M) No re-ranker and no clause-level tags; the Helix model embedder is not built (http refuses to boot);
  entitlement scoping covers only decision memory and reports.
- `8.15-L3` (M) No separate guardrail/critic model; AI CAM pipeline roles share one chat model (genai_model).
- `8.15-L5` (M) No governed tool / API-calling agent layer: the model calls no tools, and the multi-step pipeline is
  fixed code. Human confirmation and the kill switch are met.
- `8.15-MCP1` (M) Those reads are not exposed as named, model-invocable business tools.
- `8.15-MCP2` (M) Per-invocation tool log, input schema validation and server-side masking for a tool layer.
- `9.3-1` (M) One provider at a time; a capability can be pinned to a different model of the same provider
  (capability-models), but there is no dynamic routing by sensitivity, latency or cost, and fallback goes to the
  deterministic path, never another model.
- `9.3-2` (M) No reranker and no VLM; Helix-side embedding is the bundled deterministic hash (http embedder not built);
  AI CAM embedders unproven against a live model.
- `9.3-3` (M) No reranker; Helix semantic lane is a deterministic hash, not a learned embedding; chunking at 1,000-page
  scale not measured.
- `9.3-5` (M) Helix's own prompts live in code, not a governed library; no A/B evaluation of prompts or templates.
- `9.3-6` (M) No toxicity / HAP filter; no PII detection on generated output beyond AI CAM knowledge notes; no kill
  switch per model.
- `9.3-9` (M) No LLM model cards (licence, risk class, intended / prohibited use, validation, status); no refresh
  evaluation; LLM_CONFIG model change is a one-step save.
- `9.3-10` (M) Confidence not calibrated against outcomes; review thresholds configurable only in FinExtract
  (auto_accept_confidence) and AI CAM tagging, not in Helix doc-intel or generation.
- `9.3-11` (M) Prompt text and retrieved context are not kept on the llm_usage ledger or shown.
- `8.15-MCP4` (S) Maker-checker is per gate, not uniform for every AI-adopted write; no tool layer exists to apply it
  to.

### AI governance, model risk and monitoring (31)

- `8.16-ACC` (M) Thresholds are checked in batch harness runs only, not continuously on live output with alerts.
- `8.16-AUD` (M) Helix-side calls do not record prompt version, input fingerprint, retrieved context or output text.
- `8.16-CARD` (M) Model and prompt-set cards stating purpose, limitations, evaluation results and known risks.
- `8.16-CHG` (M) Second-person approval on LLM_CONFIG; a golden-set regression gate before a model or prompt change
  activates; CAB reference.
- `8.16-INV` (M) One registry with licence, provenance, risk classification, validation status and retirement for every
  model.
- `8.16-VAL` (M) No fairness metrics beyond strata, no AI drift tests, no risk-tiered validation workflow.
- `8.23-1.1` (M) Risk tier, classification basis and approval authority per model; third-party/foundation/embedded
  split.
- `8.23-1.2` (M) No approval step for an LLM model change (LLM_CONFIG one step); no periodic reassessment workflow.
- `8.23-3.3` (M) No packaged explainability, fairness or unseen-case test set for validators.
- `8.23-6.3` (M) Helix-side capability prompt versions and model per call are not recorded against the appraisal.
- `8.23-6.4` (M) One report combining factors, adverse findings, gaps, assumptions, limitations and officer
  interventions.
- `8.23-6.5` (M) Exact Helix prompt text, model version and retrieved passages per call are not captured for replay.
- `8.23-9.2` (M) Configurable AI baselines and escalation levels, owner alerts and a revalidation gate before restore.
- `8.23-10.1` (M) AI incident register with these classes and an ITSM link.
- `9.9.1` (M) No owner, intended / prohibited use, licence or validation record for prompts, LLMs, corpora and
  extraction schemas.
- `9.9.3-change` (M) No impact preview for DOA, PRICING or ELIGIBILITY packs; LLM_CONFIG one-step save; no
  security-review step in the approval flow.
- `48.3` (M) AI model inventory, independent-validation support and continuous AI monitoring (see 8.16).
- `AA-GATE-1` (M) An LLM_CONFIG model change has no approval gate. Case and document reads are not scoped (Z13).
- `AA-GATE-2` (M) No end-to-end reconstruction run; pricing is not re-run under its recorded pack. No GenAI model-risk
  alerts. No one-step rollback of packs or LLM config (Z15, Z22, Z29, Z30).
- `Z15` (M) No GenAI drift or quality alert. Affected cases are found only by reading each service's ledger
  (/api/llm/usage/calls: subject and model label); there is no by-model report. LLM config rollback is a re-save.
- `Z22` (M) No governed drift thresholds or alerts for GenAI extraction, narrative or abstention rates; AI CAM's
  findings dashboard has fixed code thresholds on refused suggestions and untraced figures (no alert, not governed).
  Drift alerting covers only the automated decision lane.
- `Z23` (M) An LLM_CONFIG model change saves in one step (audited, no maker-checker). No gate requires a passing
  evaluation before the switch.
- `Z29` (M) No one-step rollback for rule packs or LLM_CONFIG; the earlier version must be re-drafted and re-signed, or
  re-saved.
- `Z30` (M) Pricing is recorded but not re-run under its historical pack. No end-to-end reconstruction run reproduces an
  old appraisal.
- `8.16-RB` (S) LLM_CONFIG, the model switch, has no role gate (LlmConfigController PUT, X-Actor default config.admin);
  AI_GOVERNANCE names no authority; no AI rollback triggers or runbook.
- `8.16-STD` (S) No mapping to FREE-AI, NIST AI RMF, MeitY, OWASP LLM/API Top 10 or RBI directions.
- `8.19-cab-control` (S) LLM_CONFIG (model selection) saves in one step without maker-checker (LlmConfigController
  exemption); Helix's own prompts change only by code release.
- `8.23-2.3` (S) FREE-AI principle-to-control mapping and acceptance evidence pack.
- `8.23-12.2` (S) Weights, datasets, inference runtimes, module libraries and external dependencies; model identities
  null until selected.
- `59-F-C-metering` (S) No monthly report of distinct proposals processed by AI, regenerations included.
- `Z12` (S) No test proves that a document cannot make a narrative omit adverse facts.

### Testing, evaluation and handover (5)

- `8.10-DOCS` (M) No data dictionary, SOPs, troubleshooting guide or model cards. The user manual is written for
  demonstrations.
- `8.11-AIGOV` (M) No model cards, no guardrail library document, and no bias or drift reports for the GenAI
  capabilities.
- `9.10-monitoring` (M) Production telemetry carries a groundedness proxy (withheld rate, AI CAM untraceable figures per
  block) and human edit / reject rates; continuous accuracy and citation correctness are measured only offline
  (eval_harness).
- `22.5-drift-bias` (M) No drift or bias alerting for extraction, generation or scorecard models; no tracking of alert
  investigations against a 5-working-day timer.
- `22.5-methodology` (M) No stratified production sampler or bank review queue for ES / extraction outputs; harness
  scores commentary drafts, not AI CAM memos; eval runs kept only as report files.

### Security, privacy and audit (19)

- `8.1.6` (M) Core trail is append-only by code only: no hash chain, no database-level guard (only AI CAM chains).
  Client-built prints (table Print / Excel, company-rating print) are not logged.
- `8.18-ARCH` (M) Services trust X-Actor inside the cluster (mode none behind NetworkPolicy); no service-to-service
  mTLS.
- `8.18-ENC` (M) Field key is one environment value, no KMS/HSM call or versioned rotation; no TLS between pods; AI CAM
  uses Fernet (AES-128).
- `8.18-IAM` (M) No SAML, native MFA or PAM; no access-recertification workflow; not every state change is
  maker-checker.
- `8.18-MON` (M) No SIEM/SOC, DLP, DAM, EDR or ITSM connector; AI alerts are audit rows, not forwarded.
- `8.18-SDLC` (M) No container scanning in CI, no CBOM or API-BOM; Python modules absent from SBOM; AI-BOM not in
  CERT-In format.
- `8.23-7.3` (M) No signature verification of images or models before deployment; weight and endpoint protection rests
  on the hosting.
- `8.23-7.5` (M) PAM, session recording and recertification workflow not in product; access review was cut from scope.
- `8.23-8.3` (M) Built-in module stores (AI CAM, FinExtract) are outside erasure scope; cache propagation unproven.
- `9.8-1` (M) No in-cluster Zero Trust (services trust X-Actor behind NetworkPolicy, no service-to-service
  authentication); no ABAC policy engine; cache-level filtering unproven.
- `9.8-2` (M) No TLS between pods; HELIX_FIELD_KEY has no HSM / KMS envelope or rotation; database and volume encryption
  left to the platform.
- `9.8-3` (M) Account numbers and contact data not in the default masking policy; masking is display-only in lists;
  non-production data covers only the counterparty tokenised extract (/api/privacy/test-data), with no masked copy of
  the whole database or of the other services.
- `9.8-6` (M) Java audit trail is append-only by convention: no hash chain, no WORM store, no 180-day retention control;
  read access logged for documents only.
- `50.3.2-consent` (M) ConsentRequired is declarative only: no generic gate refusing processing under a consent-based
  purpose without an active consent.
- `8.18-AISEC` (S) No PII or toxicity filter on model output; injection, exfiltration and unknown-URL answers are
  withheld.
- `8.23-7.4` (S) Reads are counted, not persistently logged per request.
- `8.23-7.6` (S) No SIEM forwarder (syslog/CEF) or alert push.
- `9.8-4` (S) No container image scan in CI; SBOM / AI-BOM not mapped to CERT-In minimum fields; AI-BOM uses a custom
  format.
- `50.3.5-9.1-data-principal-rights` (S) No grievance / complaint request type or redressal workflow; no Data Principal
  self-service channel (staff register requests); CORRECTION carried out through ordinary edit screens.

### Cryptography and bills of materials (16)

- `8.23-15.1` (M) No PQC on any asymmetric path (TLS, token signing, OIDC validation); no documented PQC roadmap.
- `8.23-15.2` (M) Algorithms hard-coded; ciphertext and tokens carry no algorithm or key version, so a change needs code
  and re-encryption.
- `8.23-15.4` (M) No TLS between services inside the cluster; module and database links rely on the deployment.
- `8.23-15.5` (M) SLH-DSA (FIPS 205) not in the runtime; no product path uses ML-KEM or ML-DSA.
- `8.23-16.0` (M) CBOM/QBOM, vulnerability attributes, CERT-In minimum elements, Python modules and container images.
- `8.23-16.1` (S) CBOM, and QBOM once PQC is used.
- `8.23-16.3` (S) Python modules, JRE/base images and security attributes absent.
- `8.23-16.4` (S) AI CAM, FinExtract and Auto-scoring Python dependencies and container base images.
- `8.23-16.7` (S) Developer, licence, model version and type, data sources; CycloneDX ML-BOM format.
- `8.23-16.9` (S) AI-BOM is a custom Helix JSON, not CycloneDX/SPDX.
- `8.23-16.11` (S) Deployed images, runtimes and Python modules not described.
- `8.23-16.13` (S) No per-AI-model or per-configuration xBOM; model identities are null.
- `8.23-16.15` (S) Supplier on every component; Python module dependencies.
- `21-sbom` (S) Python dependencies of the three built-in modules (AI CAM, FinExtract, Auto-scoring) are in no SBOM.
- `51.1` (S) CBOM; Python modules and container images in the SBOM.
- `78-Y.2` (S) Python module dependencies (AI CAM, FinExtract, Auto-scoring) and container images not in the SBOM;
  artefacts unsigned; no model-weight or dataset hash/entitlement entries.

### Deployment, operations and service levels (14)

- `8.17-D3` (M) No image signing, CI container scan or CD pipeline; OpenShift needs chart DNS changes; module images run
  as root.
- `8.17-NFR-AUD` (M) Helix audit_events is not hash-chained or tamper-evident; 10-year retention is a deployment setting
  to prove.
- `8.17-NFR-USE` (M) No accessibility (WCAG) audit or test; browser suites run Chromium only. Hindi UI labels are bank
  content loaded through UI_TRANSLATION (the validator reads Devanagari).
- `9.1-1` (M) FinExtract, AI CAM and Auto-scoring cannot scale horizontally: one writer per SQLite store; moving their
  stores to a shared database is not built.
- `9.1-2` (M) Chart never rendered or applied in CI; OpenShift needs a DNS-port change and non-root module images
  (modules run as root, writable root filesystem).
- `9.1-5` (M) No Hindi UI catalogue (only Arabic ships); text outside label points stays English; no WCAG 2.1 AA audit
  (axe or manual).
- `9.4-1` (M) No continuous-training pipeline; no continuous delivery into bank environments; Helix-side prompts change
  only through code releases (AI CAM prompts change through the template studio).
- `9.4-2` (M) Evaluation not wired as a gate on template, rule-pack or model-config approval; shipped dataset
  synthetic_v1 is synthetic.
- `9.4-3` (M) No bias or groundedness monitor with alerts for generative capabilities; 5-day investigation is a process
  obligation.
- `9.4-5` (M) Helix-side outputs keep no prompt text or retrieved context per call; AI CAM snapshots prompt bundle,
  master versions and model identity per run, but exact regeneration is not demonstrated.
- `9.5-1` (M) No handwriting recognition, stamp / signature detection or de-noising; Helix's own text extraction does
  not read Word / Excel.
- `9.5-4` (M) Digital signatures only detected (/ByteRange, /Sig), never cryptographically verified (no PKCS#7 / PAdES
  chain validation).
- `9.4-4` (S) LLM_CONFIG provider / model change is a one-step audited save with no maker-checker (LlmConfigController
  exemption).
- `22.4-measurement` (S) Published p95 is per instance and decaying (HttpLatencyPercentiles, no histogram buckets or
  access log), so a monthly per-transaction p95 and failure rate cannot be computed; no SLA report.

### Platform architecture and configuration (9)

- `9.6-1` (M) No simulation of a draft DOA_MATRIX, PRICING, ELIGIBILITY_POLICY or EXPOSURE_LIMITS version; the
  exposure-norms preview reads live state only; pricing-concession tier ladder hard-coded in PricingExceptionService.
- `9.6-3` (M) Ordered stage list, not an arbitrary BPMN directed graph; leave delegation moves tasks, not credit
  authority.
- `9.7-2` (M) No mTLS; no API versioning scheme (unversioned /api paths); no schema validation of payloads at the
  gateway.
- `9.7-4` (M) No SAML 2.0; no built-in PAM, SIEM / SOC, DLP, EDR, ITSM or patch-tool integration (log shipping, alert
  feeds).
- `9.7-5` (M) Helix proposal, synopsis, generated-document and report exports are RTF / xlsx / print-to-PDF, not .docx;
  e-sign ships OFF, proven only against the stub.
- `8.23-6.2` (S) A cell has no timestamp or validation status of its own and keeps only its latest override; derived
  lines record no formula or transformation trace.
- `9.6-2` (S) Concession authority ladder is code (PricingExceptionService TIER_RANK, 50 bps RELATIONSHIP_HEAD literal);
  only the single / two-level bps cuts are in the pack.
- `9.7-3` (S) No circuit breakers (no resilience4j or equivalent); only bounded timeouts and fallbacks.
- `W.1-policy-rules` (S) Concession authority tiers are code, not configuration (see 9.6-2).

### Exit and portability (2)

- `34-data-export` (M) No one-step exit export bundling every service's data, documents and module stores with a
  manifest and checksums; transfer relies on database dumps and storage copies.
- `8.22-exit-export` (S) No packaged exit-export tool or bulk audit export; module stores (AI CAM templates, prompts,
  embeddings) leave only as SQLite files; no knowledge graph exists.

## Not held here

- **To be proven (64 rows):** built capabilities whose requirement is a measured outcome — accuracy against agreed
  thresholds, latency and volume, availability and DR drills, independent security assurance — measured on the bank's
  data and infrastructure during implementation, not built.
- **Met once configured or connected:** the bank's templates, policies, packs and masters, and live connections to its
  systems and licensed data providers — implementation work, not product.
- **Bidder obligations (394 rows):** the bid response.
