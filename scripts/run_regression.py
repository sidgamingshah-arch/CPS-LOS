#!/usr/bin/env python3
"""
Regression orchestrator — runs every e2e_*.py against the live gateway, parses
pass/fail counts and durations, snapshots the reference data the suites
exercise (rule packs, masters, RBAC, AI governance), samples the audit trail
each backend produced, and emits a single markdown report under
regression-reports/<timestamp>.md.

Methodology contract (the "actual data" the user approved):
  * The seeded reference data (IN-RBI & AE-CBUAE rule packs, ~80 masters,
    ACTOR_ROLE, AI_GOVERNANCE) and the deterministic engines (rating, capital,
    ECL, RAROC, FTP) are the real system surfaces under test.
  * Counterparty identities and financial figures the suites POST are
    illustrative inputs that drive the real engines; the BEHAVIOUR being
    asserted is real.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GW = "http://localhost:8080"

# Suite ordering deliberately follows the lifecycle: smoke first (it lays the
# foundation), then domain suites, then governance / load.
SUITES = [
    ("e2e_smoke",            "Core lifecycle: counterparty -> spread -> rate -> capital -> price -> approve -> book -> ECL/RAROC/MER/CAD/limits/CAP"),
    ("e2e_masters",          "Generic master-engine: maker-checker + jurisdiction versioning (default vs override coexistence)"),
    ("e2e_auth",             "Authentication: X-Actor header validation + actor credentials from ACTOR_ROLE master"),
    ("e2e_rbac",             "Role-based access (RBAC) + segregation of duties enforcement"),
    ("e2e_ai_governance",    "AI capability on/off switch with per-jurisdiction overrides"),
    ("e2e_governance_posture", "Fail-closed RBAC posture (G7): default fail-open on directory outage; governed maker-checker flip to fail-closed denies (403) with an RBAC_POSTURE_DENY audit; posture observable; simulate-outage hook proves both postures deterministically"),
    ("e2e_ai_off",           "Full lifecycle with every AI capability disabled (deterministic-only proof)"),
    ("e2e_ftp",              "FTP master: tenor-structured curves + behavioural-life pricing lookup"),
    ("e2e_codevalue",        "Generic CODE_VALUE master: every UI dropdown is master-driven (maker-checker, versioned), domain extension picks up at the resolver immediately, brand-new domains addable without code change"),
    ("e2e_modelconfig",      "Model configuration engine: sector/segment resolution + sections + visibility/conditional + min/max + iterative + master-driven options + weighted composite + advisory invariant"),
    ("e2e_ratingmodel",      "Rating model of record (opt-in): ratingModelOfRecord flag + confirmed instance flips authoritative grade via the shared MasterScale ladder; inert until confirmed; advisory model stays advisory (flag is the sole gate)"),
    ("e2e_fintemplate",      "Configurable financial templates: chart-of-accounts augmentation (extra input/derived lines + formula ratios) resolved by sector/segment; default leaves the canonical chart untouched; maker-checker"),
    ("e2e_formula_authoring", "Governed formula authoring (C3): the analyst-authored formulas in FINANCIAL_TEMPLATE / PROJECTION_TEMPLATE are validated at maker-submit — an unknown identifier (typo), unbalanced parentheses, a dependency cycle, a derived key colliding with the canonical chart, a ratio key colliding with the standard set and a projection forward reference are all REJECTED 400 naming the offending line key (they used to be accepted and silently resolve to 0 on the deterministic figure path); a VALID template whose derived lines are declared in the WRONG order now computes correctly (topological evaluation); overriding an input cell RECOMPUTES the template-derived lines so no stale figure reaches /analysis or /credit-inputs; the seeded templates still resolve and still produce their documented figures (fin-mfg INVENTORY_DAYS = 91.25); maker-checker/SoD on template submission unchanged"),
    ("e2e_projection",       "Financial projections engine: multi-year proforma from base actuals × drivers × PROJECTION_TEMPLATE; revenue compounding; projected DSCR; driver overrides; sensitivity; human-confirm; advisory invariant; maker-checker"),
    ("e2e_concentration",    "Single-name / group / sector / geo / rating-x-sector concentration + correlation stress"),
    ("e2e_sector_provenance", "Sector provenance (D6): a booked exposure records the REAL counterparty sector (not the segment proxy), flowing into the concentration SECTOR dimension; segment-fallback preserved"),
    ("e2e_group_grade",      "Group grade ladder (D10): deterministic exposure-weighted-notch group grade on the AAA..D master ladder from member grades+exposures; config-driven method (flip -> WORST_OF); advisory + SYSTEM-audited; member ratings unchanged"),
    ("e2e_amendment",        "Post-sanction facility amendment via DoA"),
    ("e2e_syndication",      "Syndication agency engine: lead + participants + fee distribution + secondary transfer"),
    ("e2e_pf",               "Project-finance mechanics: tranche drawdown, DSRA/TRA, milestone certification, LIE approval"),
    ("e2e_predisbursement",  "Conditions Precedent (CP) gate + mandatory CP clearing + drawdown authorization with SoD"),
    ("e2e_postdisbursement", "Drawdown release -> limit ledger -> ECL reconciliation -> RAROC actual"),
    ("e2e_monitoring",       "Covenant testing history + EWS scan + waiver L1/L2 + extension + alerts"),
    ("e2e_collections",      "NPA workflow: DPD stages, restructure, legal path, write-off DoA, cure"),
    ("e2e_sicr_notch",       "SICR-by-notch staging: origination-grade snapshot (immutable across re-register) + rating-downgrade >= threshold notches -> ECL STAGE_2 at dpd 0 (notch rule is the sole trigger)"),
    ("e2e_100_obligors",     "Load test: 100 obligors across 6 segments x 2 jurisdictions; MIS/Customer-360/Portfolio-360"),
    ("e2e_workflow",         "Workflow engine: WORKFLOW_DEFINITION pack consumption + humanGate/autonomy guard + SLA + grade/pricing invariant"),
    ("e2e_reporting",        "Self-service ad-hoc reports: whitelisted dataset registry + RBAC/SoD + master-engine saved defs + cross-check vs MIS"),
    ("e2e_currency",         "Two-level currency: financial-analysis presentation-currency normalisation + consistency guard + shared FX source-of-truth + system-currency base reconciliation"),
    ("e2e_decisioning",      "Decisioning loop closure: CONDITIONAL_APPROVE conditions -> CP register (fan-out + gate enforcement); sanction letter on approval (advisory + maker-checker confirm); committee/quorum voting with SoD (router can't vote, no double vote, quorum finalises)"),
    ("e2e_india_rbi",        "India (RBI) regulatory pack: SMA-0/1/2 -> NPA sub-classification + CRILC large-credit feed (idempotent, threshold-filtered); doubtful age-bands D1/D2/D3 with secured/unsecured split; working-capital drawing-power monitoring (advisory); restructure classification floor; all IN-RBI-only (CBUAE unchanged)"),
    ("e2e_notifications",    "Notification transport (G5-notify): EMAIL_TEMPLATE-rendered outbox for covenant due/breach, CP nudge, CRILC report-due, EWS breach; idempotent per (event,subject,dedupe); additive to the audit event + unchanged business response; SYSTEM-actor; queryable per-service /api/notifications"),
    ("e2e_cdd_tiers",        "CDD tiering from the CDD_TIERS pack (E3): tier derivation now reads enhanced_triggers/simplified_eligible/default_tier from the rule pack (behaviour-preserving vs the old hardcoded logic); re-authoring the pack (drop PEP trigger) moves the tier; finally-restored"),
    ("e2e_scorecard_pack",   "SCORECARD rule pack: scorecard factors/weights read from a versioned, dual-signed pack (fallback == prior built-in constants; grade parity preserved); a new pack version moves a fresh rating while stored ratings are unchanged"),
    ("e2e_hygiene",          "Borrower identifiers + hygiene (CLoM): PAN/GSTIN/LEI/CIN capture with format validation via VALIDATION_PARAMETER; dedup wired on identifier fields (legacy registrationNo preserved); PAN/CIN/LEI verification via the ExternalCheck facade; GREEN/AMBER/RED hygiene summary"),
    ("e2e_spread_versions",  "Financial-spread version timeline: append-only SpreadVersion snapshots (who/when/source, single confirmed pointer); live spread tables, confirm-gate and rating path untouched; an auxiliary history failure never rolls back the authoritative spread"),
    ("e2e_notify_schedule",  "Notification schedule-later + reminder sweep: scheduled rows dispatch only after their due time; capped auto-reminders fire idempotently per reminder ordinal; immediate-enqueue path unchanged"),
    ("e2e_casework",         "Case-management task layer (CLoM): WorkItem task-mirror over workflow-service with round-robin assignment (OOO-skip + delegate), queue claim/assign SoD (403), send-back rework cycle, parallel fan-out joins (ANY/ALL/QUORUM) + TAT from the event timeline; mirroring a task leaves the authoritative CadCase / pricing-exception byte-identical (the task layer never approves and holds no figures)"),
    ("e2e_query_rfi",        "Query/RFI collaboration (CLoM): helix-common auto-exposed /api/queries with INTERNAL + EXTERNAL-facade lanes; raiser-only resolve SoD (addressee self-resolve -> 403); schedule-later dispatch + external-response callback; RFI rendered/enqueued via NotificationService; resolution-listener extension point; audit HUMAN on raise/resolve, SYSTEM on scheduled dispatch"),
    ("e2e_notify_center",    "Notification center read-state (additive to G5-notify): nullable readAt/readBy on the outbox row + auto-exposed unread-count / mark-read / read-all endpoints; a uniquely-scoped recipient counts deterministically; enqueue raises the count (immediate-enqueue behaviour unchanged); mark-read stamps + decrements + is idempotent; read-all zeroes the scope; a read row stays in the list (read != deleted)"),
    ("e2e_notings",          "Noting engine (CLoM Wave 2): NOTING_TYPE-master-driven governed decision records (TOD/CAM-note/product-paper/deferral/second-stage-disb/SRM-renewal) with DoA + fixed-role routing; DRAFT->PENDING_APPROVAL->APPROVED[->PENDING_CAD->AUTHORIZED]|REJECTED|REVERSED|WITHDRAWN; SoD approver!=raiser + must hold routed authority (403); mandatory-reason gates; a noting is a record only -- the subject's authoritative facility/exposure figures are byte-identical across the full lifecycle; all NOTING_* audit events HUMAN"),
    ("e2e_monitoring_artifacts", "Monitoring-artifact engine (CLoM Wave 2): one MONITORING_ARTIFACT_TYPE-master-driven lifecycle (CALL_MEMO/PLANT_VISIT/LCR/QPR/BROKER_REVIEW/STOCK_AUDIT/AUDIT_NOTE) with sections materialised + master-version pinned; DRAFT->SUBMITTED->REVIEWED->APPROVED[->AUTHORIZED]; SoD reviewer!=owner + approver!=reviewer (403); stock-audit vendor RFQ via an EXTERNAL_VENDOR query + notification facade + external-response callback (human vendor-select); artifacts are records -- authoritative ECL/IRAC/exposure byte-identical across the lifecycle"),
    ("e2e_ip_note",          "IP Note (CLoM Wave 2): In-Principle notes in origination with own approval loop (SoD approver!=raiser + authority, 403); convert (APPROVED-only) creates a real LoanApplication linked both ways by ipNoteRef with the structure inherited verbatim; terminal-state + mandatory-reason gates; IP_NOTE_* audit HUMAN"),
    ("e2e_scf",              "SCF product paper (CLoM Wave 2): anchor ScfProgram + ScfSpoke deterministic eligibility from SCF_ELIGIBILITY master (PASS/FAIL + reasons, per-spoke cap + programme roll-up); submit creates a linked PRODUCT_PAPER noting in decision-service; approval SoD (approver!=raiser + authority, 403); best-effort limit-node registration via limit-service; SCF_* audit HUMAN"),
    ("e2e_escrow",           "Escrow monitoring (CLoM Wave 2): EscrowAccount + append-only versioned budget lines + category-tagged transactions; deterministic budget-vs-actual with GREEN/AMBER/RED from VALIDATION_PARAMETER thresholds; re-versioning changes the active baseline without deleting history; record surface -- portfolio ECL/exposure/limit untouched"),
    ("e2e_srm",              "SRM renewal (CLoM Wave 2): reuses the Noting engine (NOTING_TYPE=SRM_RENEWAL) + SRM_CHECKLIST; driving the linked noting to AUTHORIZED advances the subject's MER next-review date one cycle (idempotent) while other MER items are unchanged; SRM_*/MER_RENEWAL_ADVANCED audit HUMAN"),
    ("e2e_perfection",       "Mortgage/MOE perfection (CLoM Wave 2): PerfectionCase steps materialised in order from CHECKLIST_MASTER PERFECTION_MOE (version-pinned); role-gated step completion; MOE-vetting SoD (403); vendor RFQ via EXTERNAL_VENDOR query + external-response callback; optional limit-release gate defaults OFF -- CAD limit-release byte-identical when no pack carries perfectionRequired"),
    ("e2e_coi",              "Conflict-of-interest (CLoM Wave 2): CoiAttestation per subject+actor (records X-Actor, audit HUMAN); DoA/committee decision gate via DOA pack key require_coi_attestation defaults OFF (decisioning byte-identical when absent); gate-ON: un-attested->403, CONFLICTED->403 (cannot self-clear), DECLARED_MANAGED->allowed"),
    ("e2e_tat_mis",          "TAT/MIS reporting (CLoM Wave 3): deterministic cycle-time / SLA-breach / rework / throughput aggregations over the WorkItem + WorkItemEvent case layer (/api/tasks/mis) + query SLA rollup (/api/queries/sla-rollup); numbers are the exact function of the seeded case data; read-only, byte-identical re-run"),
    ("e2e_docpdf",           "PDF/print rendering (CLoM Wave 3): print-optimized standalone HTML (or %PDF) for the credit proposal, sanction letter and generated documents with governance letterhead + authoritative body verbatim; rendering leaves the source artifact byte-identical (confirm-lock + version intact), unknown id -> 404, append-only DOCUMENT_RENDERED HUMAN audit"),
    ("e2e_field_encryption", "Field-level encryption at rest (CLoM Wave 3): AES-256-GCM EncryptedStringConverter on curated sensitive PII free-text columns (screening rationale/notes, UBO name, collateral/covenant extraction text); transparent plaintext round-trip via API + ciphertext at rest in SQLite; identifier/lookup columns (pan/gstin/lei/cin/registrationNo) left plaintext so dedup + hygiene still match; key from HELIX_FIELD_KEY with documented dev-default"),
    ("e2e_cam_packs_core",   "CAM config packs core-lending (CLoM Wave 3): 8 formats (Standard Corporate/NBFC/Working Capital/Term Loan/Project Finance/LRD/Trade LC-BG/Construction-RE) as pure config-as-data -- SEGMENT + MODEL_DEFINITION + FINANCIAL_TEMPLATE + CHECKLIST + CP per format via the generic master engine (maker-checker); each resolves its model + template augmentation (segment ratios) + checklist/CP; no engine branch"),
    ("e2e_cam_packs_specialty", "CAM config packs specialty/FI (CLoM Wave 3): 8 formats (SCF-Vendor/SCF-Dealer/IBPC/Bank-FI/Insurance/Broker/ECB-Structured/Infra-Priority) as config-as-data with segment-appropriate prudential ratios (CRAR/GNPA/LCR, solvency/combined-ratio, net-capital, project-DSCR); each resolves model + template + checklist/CP; a live Bank/FI spread computes the prudential ratios through the real engine; no engine branch"),
    ("e2e_workflow_engine",  "Workflow engine hardening (review fix): parallelGroup/joinPolicy/queueKey WORKFLOW_DEFINITION consumption — parallel co-entry + WorkItem mirror, ANY/QUORUM join marks non-winning siblings SKIPPED, send-back is backwards-only (forward/same-ordinal + blank-actor rejected) and reopens a fresh rework mirror, withdraw requires a named actor"),
    ("e2e_auth_sso",         "Product SSO (profile-gated): default helix.security.mode=none preserves the X-Actor identity model byte-identical (token-less read+write succeed); oidc resource-server mode — no/invalid/expired/tampered token -> 401, valid JWT derives actor from the username claim + roles from the roles claim, token identity overrides a spoofed X-Actor"),
    ("e2e_notify_transport", "Product notification transport (config-gated): default outbox mode is byte-identical (render+persist, no send); smtp mode actually transmits to an SMTP sink and flips the outbox row to SENT with a provider ref; sms mode POSTs to the gateway with the api-key; fail-soft (no address -> FAILED, business tx intact)"),
    ("e2e_notify_lifecycle_events", "Lifecycle events that CLAIMED to notify and did not (the engine was complete; five callers were not): OBLIGOR_APPROVED / OWNERSHIP_CLAIM / OWNERSHIP_CHANGE / CAD_DEVIATION_RAISED / CAD_LIMIT_RELEASE each stamped an audit line NAMING the EMAIL_TEMPLATE it would have used and enqueued NOTHING -- three templates were authored with no NOTIFICATION_ROUTE and no caller, CAD had neither. Now each produces a REAL routed row: recipients exactly as the NOTIFICATION_ROUTE master authorises, rendered from the authored template (not the engine fallback) with every placeholder substituted, deterministic vars carried verbatim, deduped, terminal transport state, and NOTIFICATION_ENQUEUED on the trail instead of the old NOTIFICATION_SENT claim. THE INVARIANTS -- the notification never causes the transition it reports (ownership of record moves on the ACCEPTANCE, not the claim; the CAD alert leaves the deviation PENDING_L1), SoD is unaffected (only the receiving RM may accept; the raiser still cannot approve), and no service anywhere still stamps NOTIFICATION_SENT -- the class is gone, not just five instances"),
    ("e2e_dms_crm",          "Product DMS + CRM (config-gated): filesystem DocumentStore upload->store(sha256+metadata)->byte-identical download + list, DOCUMENT_STORED/RETRIEVED audit; CRM write-back simulated (idempotent ExportBatch per case/as-of) + a live-mode POST to a mock endpoint; defaults touch no existing engine path"),
    ("e2e_coedit",           "Product SharePoint/Excel-Online co-edit (config-gated): default provider=none returns the local artifact verbatim with NO external call; graph mode runs token->upload->webUrl (+ Excel workbook session) against a mock Graph server and returns the co-edit URL; a Graph 5xx degrades fail-soft to the local artifact"),
    ("e2e_llm",              "Centralised LLM endpoint config (config-gated): default provider=none keeps copilot/doc-intel/commentary byte-identical deterministic with zero external calls; a configured (mock) model drafts the advisory text/extraction while the authoritative rating/pricing/spread stay byte-identical, doc-intel stays SUGGESTED behind human-confirm, commentary stays an advisory DRAFT under SoD, copilot stays grounded+non-binding; a model 5xx degrades fail-soft to the deterministic path"),
    ("e2e_field_policy",     "Config-driven dynamic screen behaviour (FIELD_POLICY): a new master drives per-field label/help overrides + conditional visibility (visibleWhen) / conditional-required (requiredWhen) via helix-common FieldPolicyService (TTL-cached, fail-open) + auto-exposed /api/field-policy/{formKey}; wired into the origination application-capture form — collateralValue required-when collateralType present is enforced server-side (400, cannot be bypassed by client hiding), unsecured create still 200, explicit collateralValue=0 stays present (no regression to e2e_smoke NONE/0), unknown form -> empty specs (fail-open)"),
    ("e2e_source_ingest",    "Inbound source-system connectors (credit-bureau + inbound CRM): both ride the canonical ingestion contract (Envelope/Provenance/Connector/IngestionGuard) with PUSH (external POST) + PULL (Helix fetches out — simulated sample by default, live via env base-url, fail-soft); idempotent replay -> duplicate (not re-applied); every ingest is provenance-stamped; the ingested bureau score / CRM profile is advisory INPUT that never creates or mutates a Rating or any authoritative figure (counterparty byte-identical before vs after); simulated is the default (no external call, provenance vendor marks 'simulated')"),
    ("e2e_crm_obligor",      "CRM as primary obligor-creation system (pull-and-create): pull borrower(s) from CRM (simulated default / live via env) and CREATE them as governed PROSPECTS through the existing credit-initiation flow (createProspect) — never a bypass; idempotent on the CRM id (re-pull -> matchedExisting, no duplicate); dedup on identifiers before creating (match -> link/enrich the existing counterparty, no duplicate); negative-list hit flagged but NEVER auto-approved (human decides); a pulled prospect stays prospect-stage until a named human /approve promotes it to obligor; CrmProfile provenance attached; CRM_BORROWER_PULLED audit HUMAN; batch pull summary counts add up"),
    ("e2e_proposal_format",  "Format-selectable credit proposal (CAM formats): PROPOSAL_FORMAT master shapes the proposal's section SET/ORDER/titles via keyed section builders; no format resolves the deal-segment default else STANDARD (byte-identical to the pre-format universal proposal, empty-body generate preserved); an explicit format (PROJECT_FINANCE) assembles its layout incl. a segment-specific DSCR-waterfall section; a PROJECT_FINANCE-segment deal defaults to it; the authoritative figures quoted (grade/PD/pricing/DSCR) are unchanged by the format choice (a format is a rendering, not a figure source); print endpoint still renders the formatted proposal"),
    ("e2e_scoring_approval", "Configurable, parameter-routed scoring (score) approval: SCORING_APPROVAL_POLICY master (ordered, first-match-wins over exposure/grade/score-band/override-magnitude/segment/jurisdiction) resolves {requireApproval, requiredAuthority} per rating; behaviour-preserving default (ordinary deal -> CREDIT_OFFICER, confirm by credit.officer); large-exposure / >=2-notch-override / sub-BB route higher (CREDIT_COMMITTEE/CRO) with a routed RATING_APPROVAL work-item; sub-authority confirm -> 403 (forbiddenAutonomy), required authority -> APPROVED + task completed + credit decision can route; SoD (overrider cannot self-confirm); re-authoring the policy (raise the exposure threshold) moves an approval from committee back to CREDIT_OFFICER; the authoritative finalGrade/PD are byte-identical before vs after (gate, not a figure change)"),
    ("e2e_banking_asr",      "Banking ASR / account statement review (CLoM R1-10): capture a borrower's banking-arrangement monthly statement lines in origination -> deterministic account-conduct metrics (average balance, peak/avg utilisation = drawn/sanctioned, credit/debit summations, cheque-return split, min/max, txn count) computed with NO LLM in the figure path and hand-computable from known lines; an OPTIONAL advisory narrative summary is drafted at the governed LlmClient boundary (deterministic template fallback) and never changes any metric (byte-identical snapshot before vs after); the parent application's authoritative rating (modelGrade/finalGrade/pd) is byte-identical after the advisory run; human confirm DRAFT->CONFIRMED (records actor, re-confirm 409); BANKING_ASR_COMPUTED SYSTEM, _SUMMARISED AI, _CONFIRMED HUMAN"),
    ("e2e_annexures",        "CAM Annexure engine (CLoM R1-09): ONE ANNEXURE_TYPE-master-driven authoring lifecycle (CRI_SHEET/INDUSTRY_SCENARIO/ESG_ASSESSMENT/EXCHANGE_RISK/PROJECT_DEFERMENT/GROUP_ANALYSIS, config-as-data + MasterSeeder-seeded) attached to a deal/proposal; create materialises the section skeleton version-pinned (typeVersion); DRAFT->SUBMITTED->REVIEWED->APPROVED (or ->REJECTED with a mandatory reason); SoD reviewer/approver != author (403); optional advisory AI section draft at the governed LlmClient boundary (audit.ai, default provider none = no-op); an annexure is an advisory authoring artefact -- the subject deal's authoritative grade/PD/spread are byte-identical across the whole lifecycle; ANNEXURE_* audit HUMAN on the gates"),
    ("e2e_risk_note",        "Independent Risk Note (CLoM R1-13): the risk function's own narrative opinion record with a governed lifecycle (DRAFT->SUBMITTED->REVIEWED->APPROVED, + REJECTED/REVERSED + reassign) — DISTINCT from the advisory statistical RAG overlay; SoD reviewer/approver != author (403); reject/reverse mandatory-reason gates; reverse APPROVED-only (SUBMITTED->409); reassign moves assignedTo; AI section-draft is fail-soft (provider none -> blank sections stay blank); the deal's authoritative Rating finalGrade/PD is byte-identical before vs after the full lifecycle (opinion record, never a figure mutation); all RISK_NOTE_* gate audit events HUMAN"),
    ("e2e_doc_execution",    "Document Execution Workflow + Signatory Matrix (CLoM R1-14 / F73-F74): ExecutionPackage (EXE-*) opened over a deal from generated documents; per-document lifecycle PENDING->SENT (facade e-sign envelope id)->SIGNED (auto once all signatories sign)->RECEIVED; per-document signatory matrix (INTERNAL/CUSTOMER, mark-signed, no double-sign); deferral/waiver tags; package status auto-derives (all RECEIVED/waived -> COMPLETED); the source GeneratedDocument content + confirm-lock is byte-identical after the full execution run (execution tracks status only, never edits the doc); every transition audit HUMAN"),
    ("e2e_doc_compare",      "Document comparison / incremental-change diff (CLoM F57): a deterministic, read-only engine compares two versioned artifacts already in decision-service and emits a structured change table (ADDED/REMOVED/CHANGED/UNCHANGED). PROPOSAL_VERSIONS — generate v1, add a second covenant, generate v2; the returned diff is exactly the Covenants section CHANGED with every other section UNCHANGED and nothing ADDED/REMOVED (same STANDARD format), and the CHANGED row's new body carries the added covenant. DOCUMENT_VERSIONS — two docs from one template, one extra TNC clause added to the right, yields exactly one ADDED clause with the rest UNCHANGED. Re-running the same comparison is byte-identical (deterministic); the source proposals AND documents are byte-identical after (read-only invariant); a SYSTEM DOC_COMPARISON_COMPUTED audit event is stamped; GET /{ref} + GET ?subjectRef= read it back; unknown kind -> 400, missing artifact -> 404"),
    ("e2e_cam_packs_extra",  "CAM config packs additional/specialty-channel (CLoM comparative): 9 workbook formats (Commodity Exchange/Distributor-SCF/Dealer-Retail-Utility/Exchange House/Factoring-SCF/Fully-Cash-Collateralized/Mutual-Fund-AMC/Service-Providers/Stock-Exchange-Broker) as pure config-as-data -- SEGMENT + MODEL_DEFINITION + FINANCIAL_TEMPLATE + CHECKLIST + CP + PROPOSAL_FORMAT per format via the generic master engine (maker-checker); each resolves model + template with segment-appropriate prudential ratios (margin/position, channel-throughput/stock-turn, turnover÷net-worth, advance-rate/dilution, cash-cover, AUM-growth/expense, receivables-days/EBITDA-margin, net-capital/margin-cover) that COMPUTE through the real spreading engine on a live matching-segment deal; checklist/CP/proposal-format resolve; no engine branch"),
    ("e2e_email_action",     "Email-actionable approve/reject with comments (CLoM F12): an approvable notification is minted one-time approve/reject tokens/links (hashed at rest like the query external-response token, never serialised) + starts action-state PENDING; POST /api/notifications/action/{token} records the addressed recipient's decision + comment as an audit HUMAN NOTIFICATION_ACTION_APPROVE/REJECT and best-effort routes to the subject (fail-soft); single-use (replaying either link -> 403, one decision spends both); forged/unknown token -> 403; a plain non-approval notification enqueues with NO token/state and byte-identical immediate-enqueue behaviour"),
    ("e2e_doc_office",       "Word/Excel/CSV office output (CLoM F32): the credit-proposal + generated-document print endpoints gain an additive ?format=rtf|xlsx|csv (no external lib) alongside the byte-identical HTML default -- rtf returns a Word-openable '{\\rtf' document, xlsx a SpreadsheetML 2003 XML workbook (<?xml…><Workbook xmlns=urn:schemas-microsoft-com:office:spreadsheet> with ss:Type=String cells, formula-immune), csv the tabular content with the OWASP formula-injection guard; each sets the right Content-Type + attachment filename; injected <script> stays inert per format; a render mutates nothing (proposal version+content and document byte-identical before/after) and stamps a DOCUMENT_RENDERED HUMAN audit; unsupported format -> 400, unknown id -> 404"),
    ("e2e_global_cashflow",  "Global / combined cash-flow (relationship consolidated debt-service): portfolio-service consolidates each group member's latest CONFIRMED spread (revenue, EBITDA proxy, CFO, total debt service = interest expense + current-portion LTD) into a combined coverage view + per-member contribution; combined DSCR = combined CFO / combined debt service (hand-computed) and combined revenue = Σ members; fail-soft per member; GLOBAL_CASHFLOW_CONSOLIDATED SYSTEM-audited (never AI); read-side only -- each member's authoritative spread is byte-identical after"),
    ("e2e_exceptions",       "Unified exception / tickler register (U7): read-only rollup aggregates open covenant/MER/CAD/limit/EWS items into one normalised {source,type,subjectRef,description,owner,dueAt,severity,status} shape (best-effort — a down source degrades to a warning, never mutates a source of record; a real MER item is surfaced and byte-identical after); light manual Tickler (TKL-*) create->assign->resolve with SoD (owner resolving own -> 403) + audit HUMAN on transitions"),
    ("e2e_field_access",     "User hierarchy + field-level access (U9 / CLoM F13,F47,F77): FIELD_ACCESS master (role -> field -> READ|WRITE|HIDDEN) + helix-common FieldAccessService/Controller auto-exposed (TTL-cached, DEFAULT-PERMISSIVE fail-open) — GET returns the map, server-side enforce() strips READ and 403s an explicit WRITE to a HIDDEN field (client cannot bypass); USER_HIERARCHY master drives a workflow-service 'view my team' inbox scope (scope=team folds in the caller's subordinates' open tasks, scope=self/no-scope byte-identical to pre-U9); unmapped role -> full access, unmapped form -> empty specs, unmapped supervisor -> self-only (keeps e2e_casework/e2e_tat_mis/e2e_rbac/e2e_field_policy green); master authoring HUMAN maker-checker audited"),
    ("e2e_doc_spread",       "Doc-capture honesty + AI-EXTRACT->GRID->HUMAN-CONFIRM (U-G): the deterministic doc-intel fallback varies its sample field VALUES per borrower/segment (stable per-deal hash) so extraction differs across deals while the field KEYS/confidence/model stay fixed (contract preserved); POST /spread/from-extraction maps a CONFIRMED DocExtraction's figures onto canonical INPUT taxonomy keys and rebuilds the working spread as an UNCONFIRMED DRAFT (source DOC_INTEL) — confirming a FINANCIAL_STATEMENT extraction AUTO-drafts the spread from it (advisory DRAFT, spreadConfirmed=false, the authoritative confirm-spread gate untouched), from-extraction lands a DRAFT (spreadConfirmed=false, never auto-confirmed), the authoritative gate flips true ONLY on the separate spread/confirm, re-running always returns to DRAFT, and the source extraction row is byte-identical after; derived lines are engine-computed (never seeded); guards: cross-deal extraction->400, unknown id->404, non-financial (KYC) extraction with no figure fields->400 (nothing invented); SPREAD_DRAFTED_FROM_EXTRACTION audit AI"),
    ("e2e_doc_ocr",          "Real OCR / file upload for document capture (feat/real-ocr): the multipart /documents/upload path accepts actual file bytes, stores them in the governed DMS (storedDocId + sha256) and extracts the document's REAL text — PDFBox for text PDFs (pure Java, in-container), UTF-8 for text/csv, config-gated OCR (helix.ocr.provider default none) for images/scanned PDFs, fail-soft (never throws). A generated one-page PDF (correct xref byte offsets) embedding a known string is really parsed by PDFBox (extractedText CONTAINS 'Revenue'/'1250000000', method PDFBOX); classification is content-based (FINANCIAL_STATEMENT from the text keywords, not the neutral filename); doc-intel extract() derives fields FROM the text (revenue VALUE == 1250000000, the embedded number — NOT a template constant, model doc-intel-ocr-v1) as a SUGGESTED advisory, confirm stamps a HUMAN audit; the ADVISORY INVARIANT holds (authoritative rating finalGrade/modelGrade/pd + confirmed spread REVENUE byte-identical before vs after); a plain .txt extracts (method TEXT); a text-less image with provider=none degrades gracefully (OCR_NONE + note, no crash, nothing invented); the legacy filename-only upload path is unchanged (storedDocId null)"),
    ("e2e_auto_movement",    "Generalized config-driven automatic case movement (CLoM #72): OPTIONAL WORKFLOW_DEFINITION stage keys autoAdvanceAfterHours / autoLapseAfterHours (+autoLapseToStatus) and a nullable WorkItem autoLapseAfterHours drive a SYSTEM-actor sweep (POST /api/workflow/auto-movement/sweep, property-guarded helix.workflow.auto-movement.enabled) that auto-advances a dwelling non-gated stage and auto-lapses a stale instance/work-item with an append-only AUTO_ADVANCED/AUTO_LAPSED transition; human-gated (humanGate/autonomy=D) stages are NEVER auto-moved; a def/task with NO auto keys is byte-identical before/after the sweep (regression-safety proof); sweep is idempotent"),
    ("e2e_syndication_im",   "Syndication Information Memorandum workspace (CLoM #80 / R3-07): versioned IM per syndicated deal (IM-*, DRAFT->CIRCULATED->FINAL|WITHDRAWN, 7 deterministic seeded sections grounded from deal data, append-only re-draft at version+1) under /api/syndication; finalise enforces SoD (finaliser==creator -> 403 forbiddenAutonomy); the IM is a document artifact only -- the syndicate book + allocation ledger (commitments/shares/funded/fees) are byte-identical before vs after the full IM lifecycle; transitions HUMAN-audited"),
    ("e2e_customer_portal",  "Token-scoped customer/vendor self-service portal (CLoM #23) + Graph mail sender: /api/portal/{token} (helix-common, auto-exposed) resolves the ONE thread the RFI token maps to (GET context is a safe idempotent read, respond appends an EXTERNAL-actor message -> RESPONDED, multipart upload stores to the governed DMS tagged to the thread); SECURITY -- a token for thread A cannot read/respond/upload to thread B (no IDOR), no listing endpoint, invalid/withdrawn/resolved/legacy-spent tokens denied with a generic body carrying no topic/question/ref, internal usernames redacted to BANK/YOU; the internal /api/queries + one-time external-response paths are byte-identical; helix.notify.transport=graph adds a config-gated fail-soft MS Graph sendMail (default outbox unchanged, secret/token never logged)"),
    ("e2e_risk_flags",       "Configurable RISK_FLAG catalogue + CDD/HITL governance (tester hardening): the six historical counterparty risk flags become a config-service RISK_FLAG master (label/screeningListSource/defaultSeverity/defaultScore/matchedAttributes/order + descriptive cddImpact/blocksKyc, byte-identically reproducing the hardcoded flags) -- advisory screening (PEP 0.92/HIGH -> ADVERSE_MEDIA 0.74/MEDIUM -> OFAC 0.68/HIGH -> WORLDCHECK 0.41/LOW, in order) is driven from the catalogue with NO code branch, while CDD tiering (pep->ENHANCED, listedEntity->SIMPLIFIED, none->STANDARD, complexOwnership->ENHANCED) stays authored in the per-jurisdiction CDD_TIERS rule pack (the authoritative, editable source); GOVERNED no-simulated-text -- with no LLM a generated hit's aiRationale is NOT fabricated (null, rationaleSource=NONE) and a named human records one via /screening/{id}/rationale (rationaleSource=HUMAN, encrypted at rest, blank->400); HITL SoD -- verifyKyc blocks the counterparty creator (maker!=checker 403) and a distinct human signs off ->VERIFIED, obligor approval blocks the prospect creator (403) and a distinct human promotes ->OBLIGOR; forward-compatible -- a config-defined flag beyond the six booleans is captured via extraRiskFlags with no schema change"),
    ("e2e_cp_docautofill",   "Counterparty create-screen doc autofill (batch4): counterparty-scoped POST /extract-doc (multipart file OR {text}) deterministically parses trade-licence/MOA/AOA identity fields (legalName/cin/registrationNo/gstin/directors) as ADVISORY suggestions to pre-fill the create form; nothing is persisted by extract (audit.ai advisory=true), a second different document yields different values (no template), the human still edits+submits the real audited create"),
    ("e2e_deal_edit",        "Deal facility/collateral/sublimit EDIT (batch4): PATCH facility/collateral/sublimit + DELETE collateral, pre-sanction-gated (post-sanction -> 409 to the amendment path), primary facility non-editable; sublimit interchangeable-group combined cap = max/shared (NOT the sum) with no fungible double-count in the facility-cap check; collateral market value stays behind the revalue gate (descriptive PATCH only); HUMAN-audited"),
    ("e2e_collateral_upload","Collateral-intel document upload (batch4): POST /collateral-intel/{ref}/extract accepts an uploaded document (documentId -> DMS OCR text) feeding the same advisory extract pipeline; suggested collateral values derive from the document text; the human confirm remains the sole writer of a Collateral; deal envelope + rating byte-identical across the extract"),
    ("e2e_fin_template",     "Financials template-driven extraction (batch4): the extraction-field->canonical-line mapping resolves from the FINANCIAL_TEMPLATE master (payload.extractionMap) merged over the built-in fallback (byte-identical when omitted); a confirmed FINANCIAL_STATEMENT extraction auto-drafts an UNCONFIRMED DRAFT spread (spreadConfirmed=false) only on an EMPTY grid (never clobbers an existing spread), after commit (never fails the confirm); authoritative confirmed-spread/rating byte-identical"),
    ("e2e_capital_facilities","Per-facility capital + dual pricing (batch4): a SINGLE-facility deal yields byte-identical RWA/capital + pricing (legacy path); a MULTI-facility deal aggregates per-facility RWA (facility-type CCF + linked/pooled collateral); pricing returns per-facility RAROC + a deal aggregate; the recommended price shows RAROC + a deterministic PEER_PRICING dual price (fail-soft, never blended); hurdle read from the PRICING pack incl. segment overrides"),
    ("e2e_override_config",  "Override-notch config (batch4): notch ceilings resolve from the OVERRIDE_ROLE master (built-in fallback on outage), enforced from the AUTHENTICATED actor's roles (a request-body role claim is never a grant); editing the master's score moves the enforced limit; ANALYST beyond 1 notch -> 403, CRO large override allowed"),
    ("e2e_proposal_sections","Expanded bank-CAM proposal (batch4): the FULL_CAM PROPOSAL_FORMAT lists+renders the 12 new section builders (background/industry/trend/risks/perfection/conduct/deviations/raroc/esg/conditions/recommendation/compliance); multi-year financial_trend renders >1 period; missing data degrades gracefully; generation leaves authoritative rating/pricing/capital byte-identical"),
    ("e2e_discoverability",  "Discoverability (batch4): GET /syndication/deals returns SYNDICATION-only deal summaries (reference/borrower/totalCommitment/lenderCount) for the syndicated-deal filter; additive read-only, route does not collide with /{reference}/book"),
    ("e2e_rbac_gates",       "RBAC governance gates (round-3 defect sweep): origination is FIRST-LINE — a COMPLIANCE actor is denied (403) both deal-origination and prospect-creation via the soft ProtectedAction.ORIGINATE gate (ActorDirectory.requireRecognised: recognised control-function roles denied, unroled/system actors permissive), while an RM proceeds; CPT sign-off is a named relationship-owner act — an ANALYST is denied (403) via the hard ProtectedAction.CPT_REVIEW gate, an RM confirms; both fixes enforced server-side"),
    ("e2e_committee_ladder", "Stage-4 committee / DoP ladder (R3-2A): the DOA_MATRIX pack's active quantum×grade tiers now carry a NAMED committee + composition (behaviour-preserving — authority/quorum unchanged, asserted by e2e_smoke/e2e_decisioning); the full PSB committee ladder (Regional/Zonal → Circle/FGM → HOCAC-I/II/III → MCB → Board), the cross-cutting escalation matrix and the three lines of defence (RM=FIRST, credit=SECOND, board=OVERSIGHT; compliance=SECOND) are exposed as config-as-data via GET /api/decisions/doa/ladder for IN-RBI + AE-CBUAE"),
    ("e2e_rbac_config",      "RBAC configuration at admin level (R3-2B): the ACTION_ROLE master overlays the compile-time ProtectedAction enum (maker-checker), so who-may-perform-an-action is admin-editable DATA; GET /api/governance/rbac/actions exposes the effective catalogue (seeded byte-identical to the enum, source ACTION_ROLE_MASTER); the override has TEETH — remap `originate` to admit COMPLIANCE + invalidate the cache -> a COMPLIANCE actor can originate (was 403), revert -> blocked again; the enum stays the safe fallback"),
    ("e2e_deal_queue",       "Hybrid deal work-queue (R3-2C): the first (INTAKE) workflow stage now carries a queueKey, so creating a deal mints a WorkItem into the owning role's ASSIGNMENT_POOL queue (origination.queue, auto-assigned rm.user/rm.head); the deal stays globally searchable (hybrid — the WorkItem is a best-effort mirror that never gates the deal); ownership moves only on supervisor reassignment (mandatory reason, SoD)"),
    ("e2e_montecarlo",       "Monte-Carlo financial projections (R3-3A): an advisory ML overlay runs N stochastic iterations of the deterministic per-line proforma with each driver sampled Normal(mean, |mean|×volatility) — volatility calibrated in the PROJECTION_TEMPLATE from industry/peer/historical inputs; reports a well-ordered final-year DSCR band (P10<=P50<=P90) + covenant-breach probability P(DSCR<1) + per-line distributions; deterministic (seeded from the deal ref, a re-run reproduces the same P50); governed by the MONTE_CARLO capability; ADVISORY — the authoritative rating grade is byte-identical before/after and the run is an AI audit event"),
    ("e2e_cad_docai",        "CAD document-AI (R3-3B): advisory signature-specimen match + title/property-document field extraction & completeness check over a CAD checklist item — a CadDocVerification finding (advisory=true) governed by the CAD_DOC_AI capability, audit.ai on the run + audit.human on accept/reject; it NEVER auto-COMPLIES the item (a named human still sets the checklist status); fail-soft deterministic with an optional LLM overlay"),
    ("e2e_peer_cohort",      "Peer-cohort benchmarking engine (R4-4A): a cross-cutting, DETERMINISTIC peer engine builds a cohort of comparable booked exposures (segment → sector as the sample allows) and reports per-metric (PD/LGD/RWA-density/EAD/RAROC/priced-rate) cohort P25/median/P75 + mean + count, the subject's value + percentile position, and the cohort grade mix — for a booked subject (GET /api/peers/{ref}) or a pre-booking one (GET /api/peers?segment=…&pd=…, the Risk/Pricing Lab path); advisory + SYSTEM-audited (PEER_COHORT_COMPUTED), books/moves nothing"),
    ("e2e_code_default",     "CODE_VALUE dropdown conveniences (R4-4F): an admin can mark ONE value in a domain as the default (payload default:true) and the /api/code-values resolver surfaces it as isDefault so the UI (CodeSelect) pre-selects it when empty; a single-value domain resolves to exactly one option (the data precondition for the UI auto-filling a conditional dropdown narrowed to one); default is optional (a domain with none surfaces none). Maker-checker authored, bespoke demo domains"),
    ("e2e_borrower_profile", "Extended borrower profile + config-governed mandatory tabs (R4-4D): the obligor master now spans seven tabs (constitution/addresses/business/management/ownership/banking/compliance); which are MANDATORY is DATA in the BORROWER_PROFILE_POLICY master per jurisdiction+segment; per-tab completeness rolls up, an incomplete mandatory tab BLOCKS CDD sign-off (409, after SoD), filling the IN-RBI-required fields drives 100% + unblocks + round-trips scalars & child records (directors/shareholding), AE-CBUAE relaxes the Business tab where IN-RBI mandates it; profile save is HUMAN-audited (BORROWER_PROFILE_UPDATED), no figure touched"),
    ("e2e_borrower_fields",  "Borrower basic-details capture (R4-4C): the create screen's owning RM (rmId) + optional borrower-GROUP tag now persist on the direct-create path (were dropped before — the DTO had no field); creating WITH rmId+groupTag persists the RM and find-or-creates + tags the group (non-null groupId); omitting rmId defaults the owning RM to the creating actor; re-using the same group tag (case-insensitively) re-uses the same group id (find-or-create, not a duplicate)"),
    ("e2e_doc_routing",      "Document-intelligence full routing (R5): widened per-type extraction + a typed router on confirm routes each uploaded document to its origination entity as an ADVISORY, human-confirmed prefill — FINANCIAL_STATEMENT -> DRAFT spread (spreadConfirmed=false); KYC/CONSTITUTION/UBO/BANK/BUREAU/TAX -> a PENDING ProfileFieldSuggestion on the counterparty (applied only via the audited human PUT /profile); FACILITY_DOC -> draft ProposedFacility (primary facility untouched); VALUATION/TITLE/INSURANCE/VEHICLE/BOND/PG -> SUGGESTED CollateralExtraction (real Collateral only on the further human confirm). Asserts routedTarget per type + the advisory invariants (spread unconfirmed, profile completeness byte-identical, no Collateral materialised pre-confirm) + content classification"),
    ("e2e_copilot_broad",    "Copilot / Credit Intel broadened to any portfolio-wide query (R5): ref-less book-wide questions (exposure by sector, concentration by geography, covenant-breach list, EWS watchlist, RAROC variance, TAT by queue, pending approvals) resolve to the new book-wide intents, return grounded=true with citations and NO needRef; persona least-privilege still holds (RM/GUEST refused the analytics intents that CRO/PORTFOLIO_MGR get, same question); the action guardrail still refuses write requests (ACTION_BLOCKED, workflow hand-off) for every persona; definitional/help answered for GUEST without fabricated citations; /scope reflects the new intents per role. New governed read endpoints: covenant breaches, pending approvals, below-hurdle pricing"),
    ("e2e_llm_usage",        "LLM config admin surface + per-capability token-usage ledger (R4-4G): the LLM_CONFIG master is read masked at /config/api/governance/llm/config — the API key is WRITE-ONLY (GET reports only apiKeySet, never the key; a blank apiKey on save keeps the stored one), the write is HUMAN-audited (LLM_CONFIG_UPDATED), and provider 'none' (seeded default) keeps every capability deterministic so the stack stays byte-identical; token usage is logged at the single LlmClient chokepoint for EVERY capability call — triggering doc-intel language-normalise lands one llm_usage row tagged with the capability ('agent') + service (0-token, configured=false on the deterministic default path), the per-service /summary aggregates tokens per capability, and the ledger is auto-present in every service (helix-common)"),
    ("e2e_ubo_graph",        "UBO combined read model (R6): new GET /api/counterparties/{id}/ubo/graph returns BOTH nodes and edges (the legacy nodes-only GET stays unchanged) so the ownership tree can render on load; edges round-trip parentKey/childKey/ownershipPct; resolver + effective-ownership maths untouched"),
    ("e2e_llm_tls",          "LLM client CA-trust config + graceful extract degrade (R6): the governed LLM HTTP client accepts a runtime CA bundle / trust-store (plus a dev-only insecure toggle, default off) threaded through LLM_CONFIG so a corporate-proxy CA needs no JVM-truststore surgery or restart; provider=none keeps doc-intel extraction byte-identical deterministic, and a TLS/LLM failure degrades fail-soft to the deterministic fields (never a hard error)"),
    ("e2e_resolver_precedence", "Selector-resolution determinism (A1): the one resolver behind MODEL_DEFINITION + FINANCIAL_TEMPLATE + PROJECTION_TEMPLATE scored candidates by a RAW COUNT of pinned selector fields, so {segment:SME} and {sector:MANUFACTURING} tied and the winner fell out of recordKey ASC order -- alphabetical accident deciding which CHART and (credit-consequentially) which SCORECARD applies. Documented field precedence segment > sector > jurisdiction now breaks equal-specificity ties; field COUNT still dominates (a two-field selector still wins) and highest version is still the final discriminator; a residual tie logs a WARN naming every tied candidate instead of resolving silently"),
    ("e2e_schema_check",     "Startup schema self-check (A3): helix-common probes EVERY mapped JPA entity once on ApplicationReadyEvent with a bounded `select e from <Entity> e` and publishes the outcome read-only at GET /api/schema/health — so a `ddl-auto=update` ALTER that SQLite rejected (a NOT NULL primitive column added to an ALREADY-POPULATED table: \"Cannot add a NOT NULL column with default value NULL\", logged at WARN, startup continues) can no longer masquerade as a healthy boot. Asserts the endpoint answers on all nine helix-common services through the gateway; each reports ok/status=OK with a NON-ZERO probed-entity count (mapped == probed, every probe accounted for as ok/failure/inconclusive, empty failure list, no hint) and names its own service; the failure-signature classifier passes its own pinned self-test (\"no such column\" -> MISSING_COLUMN, \"no such table\" -> MISSING_TABLE, SQLITE_BUSY -> INCONCLUSIVE), which is how the drift path is covered without breaking a real database; and the check is read-only — no audit event and byte-identical repeated reads (memoised, same checkedAt). An empty table counts as success, an inconclusive probe is not an alarm, an incomplete sweep is PARTIAL/ok=false rather than green, and startup is never blocked"),
    ("e2e_rating_reports",   "Rating reports + rating trail (C1a): GET /risk/api/risk/{ref}/rating/trail merges the accumulated scoring rows with the APPEND-ONLY grade events (proposed/overridden/confirmed) into a time-ordered trail carrying from->to grades, signed notches, reason code and the named actor; originationGrade is now a reportable EXPOSURE_BOOK dimension (null -> explicit sentinel) so origination->current migration is pure config; four seeded REPORT_DEFINITION masters (migration, grade distribution, model-vs-final comparison over the new cross-service RATING_BOOK dataset, override analysis) execute by key and RECONCILE to /portfolio/api/mis/composition byGrade and /risk/api/risk/ratings/book; REPORT_DEFINE is enforced on the define path (an actor who may RUN may not AUTHOR) and maker cannot self-approve; the authoritative grade/PD and the MIS totals are byte-identical after every run and the trail read stamps no audit event"),
    ("e2e_collateral_marketdata", "MARKET_DATA feed driving collateral revaluation (C2): the already-declared-but-unused SourceSystem.MARKET_DATA / Canonical.MarketDataPoint contract is wired up in origination-service with PUSH + config-gated PULL (simulated default, no egress) on the canonical ingestion contract; a holding is bound to an instrument (human act, writes no figure) and a matched observation is routed through the SAME revalue path a human uses -- PENDING, trigger=MARKET_DATA, with sourceSystem/vendor/vendor-reference/as-of/quoted-unit-value stamped on the row; a REPLAY of the idempotencyKey returns duplicate=true and is not applied twice; an unbound instrument surfaces a WARNING (never a silent drop); THE INVARIANT -- Collateral.marketValue is UNCHANGED while PENDING and moves ONLY on the human apply, which is now SoD-guarded (the ingesting actor gets 403), with the authoritative rating grade/PD and booked capital RWA byte-identical throughout; one quote fans out to every bound holding, a quantity-less holding takes the quote as a total value (warned); the feed is DETERMINISTIC -- ingest + revaluation stamped SYSTEM, never AI"),
    ("e2e_fixture_blindspots", "Fixture blind-spots + pack-fallback parity (R7-B2): a deal whose facilities deliberately DISAGREE with the application headline (WORKING_CAPITAL headline carrying a LETTER_OF_CREDIT and a TERM_LOAN leg, each with its own amount + tenor) proves four per-facility surfaces resolve the ASSESSED facility, not the deal — drawing-power fund/non-fund classification from FACILITY_MASTER, limit-tree node productType/amount/tenor/revolving, the per-facility capital trace, and CP-register template resolution; plus pack-fallback parity — every numeric `pack.number(key, default)` fallback in the Java sources is compared against the seeded packs for both jurisdictions, so a fresh install and an upgraded deployment (which an additive seeder leaves on the fallback) cannot compute different figures silently"),
    ("e2e_config_rollout",   "Config rollout to an ALREADY-POPULATED database (A2): the master + rule-pack seeders no longer bail out globally when the DB is non-empty (which made every shipped record fresh-install-only) — they seed ABSENT-ONLY per record on every startup. Asserts the observable properties: every shipped master/pack/profile is present + ACTIVE (incl. the FINANCIAL_TEMPLATE charts and the COUNTERPARTY_IDENTIFIERS validation rules), exactly ONE ACTIVE row per (type, recordKey, jurisdiction) across every master type and one version-1 row per shipped pack code (the duplicate a naive re-seed would create), an operator's maker-checker edit survives with SoD enforced and the version line intact (then restored), and a shipped jurisdiction override coexists with the shared default"),
    ("e2e_transition_matrix", "Rating transition matrix (C1b): bespoke deterministic origination->current cross-tab over the booked book (GET /api/rating-transitions) — the generic ReportEngine cannot express it (no pivot, lexicographic sort, no derived measure). Axes ordered on the AAA..D MASTER LADDER (asserted against the known ladder AND against the alphabetical ordering); every cell count/exposure RECONCILES to the authoritative exposure rows and to /api/mis/composition byGrade less the excluded rows; per-row migration rates sum to exactly 1.0 (0 for an empty row); a deal booked at AAA then governed-downgraded to B lands in the AAA->B off-diagonal cell at 5 notches; rows with a null originationGrade are reported in the labelled NO_ORIGINATION_GRADE excluded bucket (never silently dropped) and scannedCount == gridded + excluded; jurisdiction/segment filters scope deterministically and an unmatched filter yields an empty-but-square matrix with zero rates; the run stamps a SYSTEM RATING_TRANSITION_MATRIX_COMPUTED audit; THE INVARIANT — repeated runs leave MIS totalEad/exposureCount/byGrade and the exposure's finalGrade/originationGrade/EAD/PD/RWA byte-identical (read-only report)"),
    ("e2e_taxonomy_shared",  "Shared canonical chart of accounts (R9-C): the 15-input/8-derived canonical chart and the 9-ratio standard set were defined TWICE — authoritatively in origination-service (CanonicalTaxonomy/Ratios, which compute the figures) and as a VERBATIM COPY in config-service's TemplateFormulaValidator, which needs the same keys as the legal identifier namespace for an analyst-authored FINANCIAL_TEMPLATE/PROJECTION_TEMPLATE formula but sits UPSTREAM of every consumer. The copy carried a one-directional drift hazard: a key REMOVED from the chart but left in the copy kept a DEAD reference authorable, and the evaluator resolves a dead reference to 0 — a silently wrong DETERMINISTIC figure feeding rating and pricing. Both definitions are now promoted to helix-common (com.helix.common.taxonomy.CanonicalChart/StandardRatios) with the key lists read out of their own arithmetic, so neither can drift from what the engine emits. Asserts the namespace matches the chart EXACTLY in all three directions (all 23 canonical keys legal; all 23 recognised as canonical chart lines, guarded by an EXACT reported-problem count; seven plausible-but-nonexistent keys — REVENEU, NET_DEBT, TOTAL_LIABILITIES, CAPEX, GROSS_MARGIN, EBITDA_MARGIN, INVENTORY — rejected BY NAME so nothing beyond the chart is authorable), that the standard ratio set is exactly nine non-overridable keys while a non-standard key is accepted, and THE INVARIANT — no computed figure moved: every canonical derived line (GROSS_PROFIT 1.8e9 … DEBT_SERVICE 0.35e9) and all nine standard ratios (NET_LEVERAGE 1.222, DSCR 2.0, GEARING 0.607, …) assert to their documented values on the default chart, the seeded charts still produce theirs (fin-mfg INVENTORY_DAYS 91.25, fin-sme PROMOTER_COVERAGE 1.765), /credit-inputs carries the same numbers, and the pre-existing coverage()/safeDiv() ASYMMETRY (a ~0 denominator yields 99.0 for coverage but the 0 fallback for safeDiv) is pinned as PRESERVED — deliberately not fixed here, since that would move real figures"),
    ("e2e_docgen_versioning", "Pre-populated doc/TnC generation + DMS versioning + per-stage e-mail templates (R9-G): a generated document arrives FILLED from the deal of record and its substituted figures RECONCILE FIELD-BY-FIELD -- sanctioned amount/tenor/currency vs origination's envelope, every facility's amount/tenor/indicative rate, collateral market+effective value and perfection status, the covenant threshold, grade/modelGrade/PD/recommendedRate/RAROC/RWA vs risk-service, and the DoA authority + NAMED approver vs the credit decision -- each field carrying its source-of-record path, and the rendered document quotes each value LOSSLESSLY (exact plain form + machine-checkable data-value; a rounded or restated amount fails). Regenerating appends version 2 to the SAME derived chain: v1 stays retrievable with its html/sha256/field-ledger/DMS bytes byte-identical (digest re-verified out of the governed DMS) and only its supersede POINTER moves; a moved upstream figure is named in the next version's changed-field list while untouched figures are not. REGENERATE-AFTER-LOCK IS A GOVERNED SUPERSEDE, NOT A SILENT ONE: over a CONFIRM-LOCKED version it is 409 without an explicit supersedeReason (and 409 for a token one), 403 forbiddenAutonomy when the confirmer tries to unwind their own sign-off, and only then allowed -- leaving the locked version intact + still CONFIRMED, stamping who/when/why/whose-lock on it, landing the replacement as a fresh DRAFT (lock not inherited), and stamping DOCUMENT_VERSION_COMMITTED SYSTEM + DOCUMENT_VERSION_SUPERSEDED HUMAN. A differently-cased template key appends to the same chain (no silent fork). Per-stage e-mail: an EMAIL_TEMPLATE bound to a stage as master DATA (payload `stage`, maker-checker, maker cannot self-approve) is rendered by a stage transition with the same exact substitutions and no surviving token; the DEFAULT TRANSPORT STAYS render-and-persist (OUTBOX, providerRef outbox:*, nothing transmitted); an unbound stage is reported NONE and still records the transition on the fallback body; and a one-shot simulated transport failure leaves the BUSINESS transaction intact (stage event persisted + readable, FAILED recorded on the row, injector auto-disarms, next transition SENT again). THE INVARIANT -- rating, pricing, capital, facility amounts, limit tree, booked exposure and the credit decision are byte-identical before/after every generation and supersede"),
    ("e2e_formula_builder",  "Formula grammar + saved-report runner (R9-E): the FormulaEvaluator behind FINANCIAL_TEMPLATE / PROJECTION_TEMPLATE gained a BOUNDED function set (MIN / MAX / ABS / ROUND / IF with comparison operators) plus exponentiation, and every addition is exercised THROUGH A REAL SPREAD with hand-derived figures — MIN picks the binding Tandon MPBF (1.475e9) with its dependencies declared BELOW it, MAX floors a negative at exactly 0, ABS is sign-independent, ROUND(91.25,1)=91.3 / ROUND(91.25)=91 (half-up), IF over a computed comparison, '^' binds tighter than '*' (2+3^2*2=20), is right-associative (2^3^2=512) and binds tighter than a sign (0-2^2=-4); the figures reach /credit-inputs and are recomputed after a cell override. A MALFORMED CALL IS REJECTED AT MAKER-SUBMIT naming the offending line key — unknown function, Excel range/lookup call, arity too few/too many/over the cap, missing comma, unclosed argument list, chained comparison, a function name used as a line — and nothing rejected reaches the maker-checker queue, while a legal use of every function is accepted. REGRESSION GUARD (a grammar change that moves an existing figure is a failure even if it compiles): every ACTIVE seeded chart's payload is put back through the authoring gate and still passes, fin-mfg INVENTORY_DAYS is still exactly 91.25, ASSET_TURNOVER 0.833, the standard NET_LEVERAGE 1.222 and every canonical derived line unchanged, and the seeded proj-corp-v1 PROJECTION_TEMPLATE (driver / base_<LINE> / prev_<LINE> namespace) still validates and still projects the identical year-1 grid (REVENUE 5.5e9 … DEBT_SERVICE 0.408e9, DSCR 1.91). Plus the saved-report runner: an approved REPORT_DEFINITION executed BY KEY returns byte-identical columns/rows/totals/scannedRows to the equivalent inline run, a blank X-Actor is 403, an unknown key 404, and a PENDING_APPROVAL draft is not runnable"),
    ("e2e_rating_questionnaire", "Guided dynamic questionnaire + ETB auto-fill + rating explainability + manual reference (R9-F): the stepped answering flow is driven ENTIRELY by the resolved MODEL_DEFINITION -- re-authoring the master (maker-checker) changes the questions asked on the next read while captured answers survive, a rule-hidden question is REFUSED server-side (400 naming the rule) while the gate and its dependent may be answered in one batch, unknown/wrong-step questions are refused, mandatory + iterative-min constraints gate the confirm, and every step persists immediately so progress/resume is server-side truth; ETB auto-fill proposes only answers it can EVIDENCE (prior CONFIRMED questionnaire on the same model / the analyst-confirmed spread / the prior rating, each row carrying a confidence + the provenance record, weak grade inferences labelled and discounted) and THE INVARIANT holds -- suggestions live in their own advisory table the scorer never reads, so the deterministic composite and the authoritative grade/PD/model score are byte-identical before vs after a run and the suggested questions stay unanswered until a named human confirms (audit.human) or rejects (mandatory reason, retained as history); with the model-scoring capability DISABLED auto-fill is 403 while the questionnaire still renders, answers and scores by hand (AI off removes AI, never human capability); explainability is DETERMINISTIC -- per-factor contributions recomputed as score x weight from the persisted scoreBreakdown and RECONCILING to its totalScore and to the authoritative model score, shares summing to 100%, the resolved grade ladder, the points to the next grade up/down, and band-boundary drivers found by a counterfactual re-grade (never narrated); the AI narrative sits on top carrying its deterministic basis and moves nothing; the explain read stamps NO audit event; and a risk-entity manual reference is first-class typed audited data (taxonomy-validated, justification mandatory, read-only grade/PD snapshot, withdraw-with-reason, never a deletion)"),
    ("e2e_autopopulate_news", "Source-system AUTO-POPULATE + inbound DMS + news / adverse-media feed (R9-K): wires up the already-declared-but-unused SourceSystem CORPORATE_REGISTRY / GST_TAX / DOCUMENT_STORE plus a new NEWS_MEDIA on the canonical ingestion contract (Envelope/Provenance/Connector/IngestionGuard) with PUSH + config-gated PULL (SIMULATED by default — no vendor base-url means no egress, marked on the provenance vendor AND a persisted simulated flag). Registry/tax/bureau attributes are mapped onto ADVISORY SourcedProfileField rows carrying PER-FIELD provenance (source system, vendor, source reference, payload version, retrieved-at) with a labelled evidence note; a REPLAY of the same idempotencyKey returns duplicate=true and creates no second row; validation warnings (non-ISO date, missing cin/status/address, unmappable companyClass) are SURFACED on the result, never dropped, and an unmappable class yields no guessed ownership type. THE INVARIANT — the authoritative borrower profile AND its deterministic completeness gate are BYTE-IDENTICAL before vs after every ingest, an unaccepted suggestion cannot satisfy the mandatory-profile gate (CDD sign-off still 409), and only the named-human accept writes a profile column (completeness then moves) while reject writes nothing; the closed whitelist keeps identity, statutory identifiers, risk-flag booleans, collections and customerRiskCategory off the feed, so a source system can never unlock CDD sign-off by itself. A fetched document lands in the EXISTING helix-common DMS (one store — same index, backend and SHA-256 as a human upload, with its own DOCUMENT_STORED event) with provenance; undecodable base64 is a 400 and a replay stores no second copy. A news item raises a reviewable ADVISORY signal that creates NO screening hit, resolves none (dispositions byte-identical), and moves no rating/grade/KYC state; dispositions are a closed vocabulary and REFERRED_TO_COMPLIANCE is a referral note only. Actor types asserted: HUMAN on ingest/accept/reject/review, SYSTEM on the deterministic field mapping"),
    ("e2e_icr_country_review", "ICR country review — multi-FI tagged, simultaneous renewal (R9-J): a country's institutional-credit-risk review across EVERY financial institution tagged to it, and the ONE governed action that renews those FI lines together. Multi-FI tagging reuses two signals that already exist — the FI_ICR deal structure tag AND the FI counterparty's country of record — and the suite proves BOTH are load-bearing (an FI in another country is excluded; an SG deal left without the FI_ICR tag is excluded too), verifying every gathered line against counterparty-service's country and origination's structure tag rather than a count. Figures are DETERMINISTIC and QUOTED: each FI's line / utilisation / expiry / node reference reconcile to its limit-tree obligor root (incl. a real booked draw quoted, never a stand-in zero) and its grade + PD to risk-service's rating of record, with the country assessment quoted verbatim from limit-service's country limit and an unreadable upstream surfaced as null + a named reason instead of a silent 0. The simultaneous renewal must state an outcome for EVERY reviewed FI (an omission, a stranger and an unknown outcome are all 400), routes an authority band PER FI and for the COMBINED exposure from the DOA_MATRIX pack (never a code branch) with the combined band FLOORED at the highest single-FI band, and ESCALATES above every single-FI band when the total crosses a tier; maker-checker refuses both the proposer and the raiser (403) and an actor holding only the per-FI band is refused the combined band (403) with nothing half-applied. One sanction records a named-human decision PER FI and extends only the renewed lines' expiry. PARTIAL-FAILURE SEMANTICS asserted exactly as documented — per-FI outcomes, the rest proceed: an FI whose rating of record is not approver-confirmed is BLOCKED with its reason on its own line while its siblings are renewed / re-priced / declined, the blocked and declined lines of record stay untouched, nothing is left PENDING and the review lands PARTIAL (never COMPLETED). THE INVARIANT — running a review and drafting/confirming its advisory narrative leaves every FI's rating, limit tree and exposure byte-identical; the trail is unambiguous per FI (one ICR_FI_RENEWAL_<status> event per institution) and every ICR_* event is HUMAN or AI, never an anonymous SYSTEM"),
    ("e2e_facility_vocabulary", "Canonical facility-type vocabulary (R9-A): facility types ran under THREE incompatible vocabularies — the nine offered CODE_VALUE values, product names that only appear in DATA (BILL_DISCOUNTING / OVERDRAFT / PROJECT_FINANCE), and eight CAM_* memo-FORMAT identifiers sitting in a facilityType position — and each shipped its own defect before anyone saw they were the same defect (CP_MASTER keyed LC/BG/OVERDRAFT/PROJECT_FINANCE so seven of nine OFFERED types seeded ZERO conditions precedent and cleared the pre-disbursement gate; FACILITY_MASTER classified neither four offered types nor OVERDRAFT so fund/non-fund read UNKNOWN; CapitalEngine.ccf() recognised neither LC nor BG). One authoritative vocabulary now answers at GET /config/api/facility-types, authored as the FACILITY_TYPE_REGISTRY master with the shipped payload as its own built-in fallback. Asserts every canonical type resolves BOTH a FACILITY_MASTER fund/non-fund classification and a non-empty CP_MASTER template (read from the masters themselves, so the registry cannot vouch for itself); every declared alias (PROJECT_FINANCE->PROJECT_LOAN, LC->LETTER_OF_CREDIT, BG->BANK_GUARANTEE) resolves to its canonical type AND carries its exact classification triple (a pure synonym, so collapsing it cannot move a figure) AND keeps its own FACILITY_MASTER row for the consumers that read by exact key; the offered dropdown contains nothing that is neither canonical nor an alias; every CAM_* value — plus an unseen ninth, via the excluded-prefix rule — is reported NOT_A_FACILITY_TYPE with NO classification and no dropdown entry; the masters-vs-vocabulary reconciliation is clean; and THE BEHAVIOURAL ONE — a drawdown gate on an ALIASED facility type behaves exactly as on the canonical one (both fail closed with mandatory conditions open, both open once cleared, and the alias leg gets the template authored for ITS name — CP resolution stays an exact match, so an alias never substitutes another leg's conditions). OVERDRAFT is deliberately kept CANONICAL rather than aliased onto CASH_CREDIT: their CP templates and FTP behavioural lives differ, so collapsing them would move a figure"),
    ("e2e_rating_validity",  "Rating validity / auto-review on expiry / exception handling (R10-B): a confirmed rating used to be valid forever -- nothing computed when it should next be looked at, and no governed way to defer a review. The period now comes from the RATING_VALIDITY_POLICY config master (per jurisdiction line / segment / grade / PD band, plus grace, escalation and both deferral caps) and NO month count exists in Java: with no ACTIVE record for the requested key the policy view, the per-rating validity view and the sweep all report SKIPPED and raise nothing, rather than defaulting a period the bank never approved. An IDEMPOTENT sweep (asOf evaluates validity at a point in time; shape copied from the re-KYC and MER sweeps) raises EXACTLY ONE advisory work item per expired confirmed rating, stamped with the policy master/version/rule that set the period; a re-sweep REFRESHES that row (same id, higher sweepCount, no duplicate) and ages it DUE -> OVERDUE past the configured grace -> ESCALATED past the configured escalation. Exception handling: no reason 400, the rating's OWN confirmer 403 (SoD), over the policy cap 400 quoting the master, a live deferral holds the review, the first sweep after it lapses returns the item to OVERDUE, and a further deferral beyond maxExceptions 409 -- so a review cannot be deferred indefinitely. A re-rating auto-completes the review the expiry opened and a human completion is terminal. THE INVARIANT -- rating modelGrade/finalGrade/PD/LGD/EAD, capital RWA/capitalRequired and pricing are byte-identical across expiry, escalation, deferral, lapse and completion; the rating stays CONFIRMED by the same human at the same instant; and no rating_history row is appended because no grade moved"),
    ("e2e_rating_history",   "Append-only rating history + notch sign convention (R9-B): risk-service now writes one IMMUTABLE rating_history row per grade-affecting transition (PROPOSED/OVERRIDDEN/CONFIRMED) keyed on the application AND the obligor (Rating.counterpartyRef, stamped in rate() from the credit-inputs already in hand) with an as-of instant — so a rate -> override -> override -> confirm sequence keeps BOTH overrides individually recoverable (from->to grades, reason, named actor) where the MUTABLE ratings row remembers only the last, which is exactly the history the trail previously had to reconstruct out of audit events. The trail is rebuilt over that table (basis=RATING_HISTORY; the audit-event merge survives all-or-nothing as a fallback for pre-table deals) and gains an OBLIGOR-level trail spanning several applications of one counterparty. Notch SIGN is unified on the cross-service convention index(to)-index(from) (POSITIVE = DOWNGRADE, identical to portfolio-service GradeLadder): asserted on a known downgrade AND a known upgrade, on every trail entry, and against the legacy Rating.overrideNotches which is kept byte-compatible and documented as the inverse/model-relative deviation. portfolio-service gains a GENUINE PERIOD_OVER_PERIOD basis on its own route over the dated history (opening grade = last transition strictly before the window, closing = last at or before it; sub-day ISO instant bounds honoured) that reconciles cell-for-cell to the history rows, keeps ladder-ordered axes and row-normalised rates, lands an intra-window migration off-diagonal, and reports a deal first rated inside the window in the labelled NOT_RATED_AT_WINDOW_OPEN bucket instead of faking it onto the diagonal — while ORIGINATION_TO_CURRENT is UNCHANGED (same basis tag / population / note, no window, byte-identical grid across runs) and REFUSES a date rather than silently reinterpreting itself. THE INVARIANT — finalGrade/modelGrade/PD/LGD/EAD byte-identical after every read, a trail read stamps no audit event, and the history rows are immutable across reads"),
    ("e2e_company_rating",   "Company Rating report (R9-D): the last of the five rating reports — a per-obligor rating DOCUMENT, not an aggregation (the generic ReportEngine has no pivot and only SUM/COUNT/AVG/MIN/MAX, so it cannot express it). GET /risk/api/risk/{ref}/company-rating ASSEMBLES and never recomputes: its grade/model grade/score/PD/LGD/EAD reconcile FIELD BY FIELD with GET /rating (same repository accessor) and its capital/pricing blocks with GET /api/risk/{ref}; the scorecard factors are all present and internally consistent (each stored contribution == score x weight, contributions sum to the stored totalScore, weights sum to 1, shares sum to 1) with the FINANCIAL_SPREAD quantitative provenance carried; override + approval provenance materialises once a grade is actually moved (named overrider, signed notches, reason code, override note, and the DISTINCT confirming human — the overrider's self-confirm is still 403); EVERY section publishes its own status + source + reason, so a section the upstream cannot fill (the un-booked obligor's Customer-360) is reported NOT_APPLICABLE with a NULL payload instead of the fail-soft empty map that would make an outage indistinguishable from 'no data', while the pre-booking peer cohort quotes the AUTHORITATIVE PD as its subject value; grade history merges the accumulated scoring rows with the append-only RATING_* events oldest-first; RBAC matches the sibling report surfaces (no/blank X-Actor -> 403, an actor without a report-run role -> 403, unrated deal -> 404); THE INVARIANT — three document runs leave the rating row (grade/PD/LGD/EAD/score/override/approval fields) and the capital + pricing of record byte-identical, create no extra scoring run, and stamp only a SYSTEM COMPANY_RATING_REPORT_GENERATED audit event (never AI, never a RATING_* movement)"),
    ("e2e_collateral_journey", "Advanced collateral journey (R9-H): Collateral.applicationId is now NULLABLE (V2 rebuilds the table -- SQLite has no ALTER COLUMN), so an OBLIGOR-LEVEL holding can exist before and independently of any deal and is linked to deals through a separate allocation register; ONE asset allocated across TWO deals for TWO borrowers with the sum of live slices capped SERVER-SIDE at the asset's effective value (market value net of haircut) -- over-allocation refused 400 with the arithmetic named, the cap re-checked on re-allocation (audited HUMAN), exact-headroom allowed, release returns the cover, a DEAL-SCOPED collateral refused for allocation so the deal envelope/capital stays out of the register; ADVISORY pre/post-disbursement triggers whose thresholds come from the COLLATERAL_MASTER -- unconfigured = SKIPPED naming the config key (never a built-in default), authoring valuationMaxAgeDays FIRES the trigger and re-authoring it RESOLVES the same trigger, items idempotent across re-scans and SYSTEM-stamped, never AI; climate physical/transition bands persist with provenance, validated against the governed CODE_VALUE band set (off-band -> 400), ADVISORY until a SECOND human confirms (capturer -> 403) and a re-capture invalidates the confirmation; cash margin for derivatives as its own shape (derivative/product/CSA/mark/lien, lodged amount never duplicated) with SoD on the lien marking; THE INVARIANTS -- Collateral.marketValue still moves ONLY through revalue -> SoD-guarded human apply (proven for the deal-scoped AND the obligor-level holding, and after driving every new journey endpoint), the descriptive PATCH still cannot move it, and both deals' authoritative rating grade/PD and booked capital RWA/capital-required are byte-identical across the whole run"),
    ("e2e_lifecycle_rekyc",  "Lifecycle terminal states + re-KYC sweep (D9): CLOSED reachable via a governed close transition (audited, idempotent); deterministic re-KYC sweep flips VERIFIED->RE_KYC_DUE past the CDD-tier interval (tier-differentiated from CDD_TIERS), SYSTEM-audited + advisory notification; fresh obligor untouched. Runs LAST (its as-of sweep touches the shared book)"),
]

RESULT_RE = re.compile(r"(\d+)\s+passed\s*,\s*(\d+)\s+failed\b", re.IGNORECASE)
# Suites count their own assertions via lines like "  PASS  …" / "  FAIL  …".
# This is the universal fallback when a suite doesn't print a summary line.
PASS_LINE = re.compile(r"^\s+PASS\s", re.MULTILINE)
FAIL_LINE = re.compile(r"^\s+FAIL\s", re.MULTILINE)


def http_json(path):
    try:
        with urllib.request.urlopen(GW + path, timeout=30) as r:
            return json.loads(r.read().decode())
    except Exception as e:
        return {"_error": str(e)}


def run_suite(name):
    script = ROOT / "scripts" / f"{name}.py"
    t0 = time.time()
    proc = subprocess.run(
        [sys.executable, str(script)],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        timeout=900,
    )
    elapsed = time.time() - t0
    out = (proc.stdout or "") + ("\n[stderr]\n" + proc.stderr if proc.stderr else "")
    # Prefer the suite's own summary line ("N passed, M failed") if present;
    # otherwise fall back to counting PASS/FAIL lines directly.
    summary_matches = RESULT_RE.findall(out)
    if summary_matches:
        passed, failed = int(summary_matches[-1][0]), int(summary_matches[-1][1])
        tally_source = "summary_line"
    else:
        passed = len(PASS_LINE.findall(out))
        failed = len(FAIL_LINE.findall(out))
        tally_source = "pass_fail_lines"
    return {
        "suite": name,
        "exit_code": proc.returncode,
        "duration_sec": round(elapsed, 2),
        "passed": passed,
        "failed": failed,
        "tally_source": tally_source,
        "stdout_tail": "\n".join(out.splitlines()[-50:]),
        "ok": proc.returncode == 0 and failed == 0 and passed > 0,
    }


PACK_TYPES = [
    "CAPITAL_SA", "ECRA_MAPPING", "RATING_PD_MAP", "LGD_MAP", "PROVISIONING",
    "DOA_MATRIX", "KYC_TIERS", "LARGE_EXPOSURE", "CONCENTRATION_LIMITS",
    "PRICING", "WORKFLOW_DEF",
]


def snapshot_reference_data():
    """Snapshot what's seeded in config-service — proof of the real data surface."""
    snap = {}
    snap["jurisdictions"] = http_json("/config/api/jurisdictions")
    # The /rulepacks endpoint returns one ACTIVE pack per (jurisdiction, type);
    # we walk the known pack types to enumerate what's seeded per jurisdiction.
    for jur in ("IN-RBI", "AE-CBUAE"):
        packs = []
        for pt in PACK_TYPES:
            p = http_json(f"/config/api/rulepacks?jurisdiction={jur}&type={pt}")
            if isinstance(p, dict) and "_error" not in p and "status" not in p:
                packs.append(p)
        snap[f"rule_packs_{jur.split('-')[0]}"] = packs
    # Masters — group by type
    master_types = [
        "ACTOR_ROLE", "AI_GOVERNANCE", "GOVERNANCE_POSTURE", "FACILITY_MASTER", "COLLATERAL_MASTER",
        "COVENANT_LIBRARY", "CP_MASTER", "CHECKLIST_MASTER", "EWS_TRIGGER",
        "FTP_CURVE", "RAROC_PD_TERM_STRUCTURE", "RAROC_BENCHMARK",
        "DEDUP_RULES", "NEGATIVE_LIST", "MODEL_DEFINITION", "FINANCIAL_TEMPLATE",
        "PROJECTION_TEMPLATE", "ESG_BAND", "CODE_VALUE",
        "EXTERNAL_RATING_AGENCY", "VALUATION_AGENCY", "CHARGE_AGENCY",
        "EMAIL_TEMPLATE",
    ]
    by_type = {}
    for t in master_types:
        recs = http_json(f"/config/api/masters/{t}")
        if isinstance(recs, list):
            by_type[t] = len(recs)
        else:
            by_type[t] = recs
    snap["masters_active_counts"] = by_type
    return snap


def sample_audit_trail():
    """Hit each backend's audit endpoint for a small sample — proof the real
    engines and human gates fired during the run (with actorType breakdown)."""
    services = {
        "config":       "/config/api/audit",
        "counterparty": "/counterparty/api/audit",
        "origination":  "/origination/api/audit",
        "risk":         "/risk/api/audit",
        "decision":     "/decision/api/audit",
        "portfolio":    "/portfolio/api/audit",
        "limit":        "/limits/api/audit",
        "workflow":     "/workflow/api/audit",
    }
    out = {}
    for svc, path in services.items():
        evs = http_json(path)
        if isinstance(evs, list):
            by_actor = {}
            by_event = {}
            for e in evs:
                by_actor[e.get("actorType", "?")] = by_actor.get(e.get("actorType", "?"), 0) + 1
                et = e.get("eventType", "?")
                by_event[et] = by_event.get(et, 0) + 1
            top = sorted(by_event.items(), key=lambda kv: -kv[1])[:8]
            out[svc] = {"total_events": len(evs), "actor_types": by_actor, "top_events": top}
        else:
            out[svc] = {"_error": str(evs)}
    return out


def fmt_md(report):
    lines = []
    lines.append("# Helix CPS-LOS — Regression Report")
    lines.append("")
    lines.append(f"**Run timestamp:** {report['run_started']} (UTC)  ")
    lines.append(f"**Total duration:** {report['total_duration_sec']:.1f}s  ")
    lines.append(f"**Gateway:** `{GW}`  ")
    lines.append(f"**Source SHA:** `{report['git_sha']}` on `{report['git_branch']}`")
    lines.append("")
    lines.append("## Methodology")
    lines.append("")
    lines.append("Per session contract: this regression exercises **real** seeded")
    lines.append("reference data (RBI & CBUAE rule packs, ~80 masters, ACTOR_ROLE,")
    lines.append("AI_GOVERNANCE) and **real** deterministic engines (rating PD/LGD,")
    lines.append("capital RWA, ECL/IRAC, RAROC, FTP, limit ledger). Counterparty")
    lines.append("identities and financial figures the suites POST are illustrative")
    lines.append("inputs driving the real engines; the asserted behaviour is real.")
    lines.append("")
    lines.append("The AI-advisory invariant (authoritative grade/pricing unchanged")
    lines.append("after RAG/macro/qualitative overlays) is verified by the suites.")
    lines.append("")

    # Headline table
    lines.append("## Suite results")
    lines.append("")
    lines.append("| # | Suite | Passed | Failed | Duration (s) | Status |")
    lines.append("|---:|---|---:|---:|---:|:---:|")
    total_pass = total_fail = 0
    for i, r in enumerate(report["suites"], 1):
        status = "PASS" if r["ok"] else ("FAIL" if r["passed"] is not None else "ERROR")
        p = r["passed"] if r["passed"] is not None else "—"
        f = r["failed"] if r["failed"] is not None else "—"
        lines.append(f"| {i} | `{r['suite']}` — {next(d for s, d in SUITES if s == r['suite'])} | {p} | {f} | {r['duration_sec']} | {status} |")
        if isinstance(r["passed"], int): total_pass += r["passed"]
        if isinstance(r["failed"], int): total_fail += r["failed"]
    lines.append(f"| | **TOTAL** | **{total_pass}** | **{total_fail}** | **{report['total_duration_sec']:.1f}** | {'PASS' if total_fail == 0 and all(s['ok'] for s in report['suites']) else 'FAIL'} |")
    lines.append("")

    # Reference data
    snap = report["reference_data"]
    lines.append("## Reference data exercised (the 'real config' surface)")
    lines.append("")
    if isinstance(snap.get("jurisdictions"), list):
        lines.append(f"**Jurisdictions seeded:** {', '.join(j.get('code', '?') for j in snap['jurisdictions'])}")
    for jur_key, label in [("rule_packs_IN", "IN-RBI"), ("rule_packs_AE", "AE-CBUAE")]:
        packs = snap.get(jur_key)
        if isinstance(packs, list) and packs:
            lines.append(f"")
            lines.append(f"**{label} rule packs ({len(packs)} active):**")
            lines.append("")
            lines.append("| Pack | Type | Version | Policy sign-off | Model-risk sign-off | Dual-signed |")
            lines.append("|---|---|---:|---|---|:---:|")
            for p in packs:
                code = p.get("code") or p.get("packId") or p.get("id") or "?"
                typ = p.get("type") or p.get("packType") or "?"
                ver = p.get("version", "?")
                pol = p.get("policySignedOffBy") or "—"
                mr = p.get("modelRiskSignedOffBy") or "—"
                dual = "✓" if p.get("fullySignedOff") else "—"
                lines.append(f"| `{code}` | {typ} | {ver} | {pol} | {mr} | {dual} |")
    lines.append("")
    lines.append("**Active master records by type:**")
    lines.append("")
    lines.append("| Master type | Active records |")
    lines.append("|---|---:|")
    for t, c in snap.get("masters_active_counts", {}).items():
        lines.append(f"| `{t}` | {c if isinstance(c, int) else 'err'} |")
    lines.append("")

    # Audit trail
    lines.append("## Engine-execution evidence (audit trail samples)")
    lines.append("")
    lines.append("Sampling each backend's append-only `audit_events` table after the")
    lines.append("regression. `actorType` breakdown proves which actions were taken")
    lines.append("by a HUMAN, an AI capability, or a SYSTEM/engine path.")
    lines.append("")
    for svc, data in report["audit_samples"].items():
        if "_error" in data:
            lines.append(f"### {svc}-service\n\n_error: {data['_error']}_\n")
            continue
        lines.append(f"### {svc}-service")
        lines.append("")
        lines.append(f"- **Events recorded:** {data['total_events']}")
        lines.append(f"- **Actor mix:** " + ", ".join(f"`{k}`={v}" for k, v in sorted(data['actor_types'].items())))
        lines.append(f"- **Top events:** " + ", ".join(f"`{e}`({n})" for e, n in data['top_events']))
        lines.append("")

    # Tails
    lines.append("## Per-suite output tails")
    lines.append("")
    lines.append("Last 50 lines of each suite's stdout, for spot-checking which")
    lines.append("specific assertions executed (and how the real engines responded).")
    lines.append("")
    for r in report["suites"]:
        lines.append(f"<details><summary><code>{r['suite']}</code> — {r['passed']} passed, {r['failed']} failed, {r['duration_sec']}s</summary>\n")
        lines.append("```")
        lines.append(r["stdout_tail"])
        lines.append("```\n</details>\n")

    lines.append("## Environment")
    lines.append("")
    lines.append("| | |")
    lines.append("|---|---|")
    lines.append(f"| Java | {report['java_version']} |")
    lines.append(f"| Python | {sys.version.split()[0]} |")
    lines.append(f"| Services | 9 (config, counterparty, origination, risk, decision, portfolio, copilot, limit, gateway) |")
    lines.append(f"| Database | SQLite per service (1 connection each) in `./data/` |")
    return "\n".join(lines) + "\n"


def main():
    # --render-only <existing.json>: re-render the markdown from a saved JSON,
    # refreshing the reference-data + audit-trail snapshots from the live stack
    # without re-running the suites. Useful when the report template is fixed
    # after a successful run.
    if len(sys.argv) >= 3 and sys.argv[1] == "--render-only":
        prev = json.load(open(sys.argv[2]))
        prev["reference_data"] = snapshot_reference_data()
        prev["audit_samples"] = sample_audit_trail()
        out_dir = ROOT / "regression-reports"
        out_dir.mkdir(exist_ok=True)
        stamp = prev["run_started"].replace(":", "").replace("-", "")[:15]
        (out_dir / f"{stamp}.md").write_text(fmt_md(prev))
        (out_dir / f"{stamp}.json").write_text(json.dumps(prev, indent=2, default=str))
        print(f"[+] Re-rendered: regression-reports/{stamp}.md")
        return

    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    t0 = time.time()

    print(f"[*] Regression started {started}", flush=True)

    print("[*] Snapshotting reference data...", flush=True)
    ref_data = snapshot_reference_data()

    results = []
    for name, _ in SUITES:
        print(f"[*] running {name} ...", flush=True)
        r = run_suite(name)
        flag = "OK " if r["ok"] else ("FAIL" if r["passed"] is not None else "ERR ")
        print(f"    [{flag}] {name}: {r['passed']} passed, {r['failed']} failed, {r['duration_sec']}s",
              flush=True)
        results.append(r)

    print("[*] Sampling audit trail...", flush=True)
    audit = sample_audit_trail()

    java = subprocess.run(["java", "-version"], capture_output=True, text=True).stderr.splitlines()[0]
    git_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(ROOT), capture_output=True, text=True).stdout.strip()
    git_branch = subprocess.run(["git", "branch", "--show-current"], cwd=str(ROOT), capture_output=True, text=True).stdout.strip()

    report = {
        "run_started": started,
        "total_duration_sec": time.time() - t0,
        "java_version": java,
        "git_sha": git_sha[:12],
        "git_branch": git_branch,
        "reference_data": ref_data,
        "suites": results,
        "audit_samples": audit,
    }

    # Save report.
    out_dir = ROOT / "regression-reports"
    out_dir.mkdir(exist_ok=True)
    stamp = started.replace(":", "").replace("-", "")[:15]
    md_path = out_dir / f"{stamp}.md"
    json_path = out_dir / f"{stamp}.json"
    md_path.write_text(fmt_md(report))
    json_path.write_text(json.dumps(report, indent=2, default=str))

    overall_pass = all(r["ok"] for r in results)
    print(f"\n[+] Report written: {md_path.relative_to(ROOT)}")
    print(f"[+] Raw JSON:       {json_path.relative_to(ROOT)}")
    print(f"[+] Overall: {'PASS' if overall_pass else 'FAIL'}")
    sys.exit(0 if overall_pass else 1)


if __name__ == "__main__":
    main()
