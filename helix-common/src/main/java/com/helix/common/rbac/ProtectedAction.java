package com.helix.common.rbac;

import java.util.Set;

/**
 * Catalogue of role-gated actions. Name-equality SoD (maker ≠ checker) says two
 * DIFFERENT humans acted; this layer says each of them was ALLOWED to act at all.
 * Like {@link com.helix.common.governance.AiCapability}, keeping the catalogue as
 * a compile-time enum makes "who may move money in this platform" an auditable
 * artefact, not a doc.
 *
 * <p>Each action carries the set of roles permitted to perform it (any-of). The
 * actor→roles mapping is the {@code ACTOR_ROLE} master in config-service —
 * maker-checker governed like every other master — resolved via
 * {@link ActorDirectory}.</p>
 */
public enum ProtectedAction {
    DISBURSEMENT_REQUEST("disbursement-request", Set.of("CREDIT_OPS")),
    DISBURSEMENT_AMEND("disbursement-amend", Set.of("CREDIT_OPS")),
    DISBURSEMENT_CANCEL("disbursement-cancel", Set.of("CREDIT_OPS", "CREDIT_OFFICER")),
    DISBURSEMENT_AUTHORIZE("disbursement-authorize", Set.of("CREDIT_OFFICER")),
    DISBURSEMENT_RELEASE("disbursement-release", Set.of("TREASURY_OPS")),
    DISBURSEMENT_REVERSE("disbursement-reverse", Set.of("TREASURY_OPS")),
    DISBURSEMENT_REJECT("disbursement-reject", Set.of("CREDIT_OFFICER")),
    CP_CLEAR("cp-clear", Set.of("CAD_OPS", "CREDIT_OPS")),
    CP_WAIVE("cp-waive", Set.of("CREDIT_COMMITTEE")),
    PF_CERTIFY("pf-certify", Set.of("LIE")),
    PF_RESERVE_FUND("pf-reserve-fund", Set.of("TREASURY_OPS")),
    PF_RESERVE_WITHDRAW("pf-reserve-withdraw", Set.of("TREASURY_OPS")),
    REPAYMENT_RECORD("repayment-record", Set.of("LOAN_OPS")),
    REPAYMENT_CONFIRM("repayment-confirm", Set.of("LOAN_OPS")),
    REPAYMENT_REJECT("repayment-reject", Set.of("LOAN_OPS")),
    /** Approval of an amendment is rank-checked against the DoA authority, not this set. */
    FACILITY_AMEND_PROPOSE("facility-amend-propose", Set.of("RM", "CREDIT_OPS")),
    COLLECTIONS_OPEN("collections-open", Set.of("COLLECTIONS_OPS", "CREDIT_OPS")),
    COLLECTIONS_UPDATE("collections-update", Set.of("COLLECTIONS_OPS", "CREDIT_OPS")),
    COLLECTIONS_LEGAL("collections-legal", Set.of("COLLECTIONS_HEAD", "LEGAL")),
    COLLECTIONS_CURE("collections-cure", Set.of("COLLECTIONS_OPS", "CREDIT_OPS")),
    /** Write-off proposal — approval is rank-checked against the DoA authority, not this set. */
    COLLECTIONS_WRITEOFF_PROPOSE("collections-writeoff-propose",
            Set.of("COLLECTIONS_OPS", "COLLECTIONS_HEAD", "CREDIT_OPS")),
    /** Theme Q: propose a facility's repayment schedule of record (a DRAFT version; maker). */
    SERVICING_SCHEDULE_PROPOSE("servicing-schedule-propose", Set.of("LOAN_OPS", "CREDIT_OPS")),
    /** Theme Q: confirm or reject a DRAFT schedule version (checker; never its proposer). */
    SERVICING_SCHEDULE_CONFIRM("servicing-schedule-confirm", Set.of("LOAN_OPS", "CREDIT_OPS")),
    /** Theme Q: request a deterministic settlement quote on a facility (append-only, pinned). */
    SETTLEMENT_QUOTE("settlement-quote", Set.of("LOAN_OPS", "CREDIT_OPS", "RM")),
    /** Theme Q: request a facility's closure (maker; every readiness check must pass). */
    FACILITY_CLOSURE_REQUEST("facility-closure-request", Set.of("LOAN_OPS", "CREDIT_OPS", "CAD_OPS")),
    /** Theme Q: approve or reject a facility closure (checker; never its requester). */
    FACILITY_CLOSURE_APPROVE("facility-closure-approve", Set.of("CAD_HEAD", "CREDIT_ADMIN", "CREDIT_HEAD")),
    /** Theme Q: request the cancellation of an undrawn facility limit line (maker). */
    LIMIT_CANCEL_REQUEST("limit-cancel-request", Set.of("CREDIT_OPS", "CAD_OPS")),
    /** Theme Q: approve or reject a limit cancellation (checker; never its requester). */
    LIMIT_CANCEL_APPROVE("limit-cancel-approve", Set.of("CAD_HEAD", "CREDIT_ADMIN", "CREDIT_HEAD")),
    /** Theme Q: link a new facility to the facilities its restructure closes (a take-out). */
    RESTRUCTURE_LINK("restructure-link", Set.of("RM", "CREDIT_OPS")),
    /** Execute a saved or inline ad-hoc report — read-only over the book. */
    REPORT_RUN("report-run",
            Set.of("RM", "CREDIT_OPS", "CREDIT_OFFICER", "CREDIT_HEAD", "RM_HEAD",
                   "PORTFOLIO_OPS", "RISK_OFFICER", "CREDIT_COMMITTEE")),
    /** Author/edit a report definition draft (the master goes through maker-checker before ACTIVE). */
    REPORT_DEFINE("report-define",
            Set.of("CREDIT_OPS", "PORTFOLIO_OPS", "RISK_OFFICER", "MASTER_MAKER")),
    /**
     * Theme M: read a report-builder dataset BANK-WIDE (every row, every counterparty). Also the gate on the owners'
     * read-only {@code /api/report-sources/**} reads, which portfolio-service calls as its declared report reader
     * ({@code REPORT_READER_SERVICE}). A reader without it sees only their own book ({@link #REPORT_DATASET_OWN_BOOK}).
     */
    REPORT_DATASET_BANKWIDE("report-dataset-bankwide",
            Set.of("CREDIT_OPS", "CREDIT_OFFICER", "CREDIT_HEAD", "RM_HEAD", "PORTFOLIO_OPS", "PORTFOLIO",
                   "RISK_OFFICER", "CREDIT_COMMITTEE", "CRO", "COMPLIANCE", "CREDIT_ADMIN", "REPORT_READER_SERVICE")),
    /** Theme M: read a report-builder dataset scoped to the reader's own book (counterparties whose RM of record they are). */
    REPORT_DATASET_OWN_BOOK("report-dataset-own-book", Set.of("RM")),
    /**
     * Theme M: read a dataset's rows as JSON ({@code GET /portfolio/api/reports/datasets/{key}/rows}) — the Power BI
     * service principal's ONLY grant. Read-only: a principal holding {@code REPORT_READER_SERVICE} is refused every
     * write by helix-common {@code ReadOnlyPrincipalFilter}.
     */
    REPORT_DATASET_EXPORT("report-dataset-export",
            Set.of("REPORT_READER_SERVICE", "CREDIT_OPS", "PORTFOLIO_OPS", "PORTFOLIO", "RISK_OFFICER", "CRO",
                   "COMPLIANCE", "CREDIT_ADMIN")),
    /**
     * Move a credit deal through ANY workflow stage (advance / record / convene a gate) — the
     * operational roles whose act ROUTING a deal is. This set is deliberately NOT "whoever owns the
     * stage": a stage that declares a {@code queueKey} additionally admits ITS routed owner (the
     * members / supervisors of that queue's ASSIGNMENT_POOL — e.g. the analyst on SPREAD_CONFIRM)
     * on that stage alone, which WorkflowEngine decides per stage. Widening this set to cover a
     * stage owner would let that role move every stage.
     */
    WORKFLOW_ADVANCE("workflow-advance",
            Set.of("RM", "CREDIT_OPS", "CREDIT_OFFICER", "CREDIT_HEAD", "RM_HEAD",
                   "TREASURY_OPS", "CAD_OPS", "COLLECTIONS_OPS", "CREDIT_COMMITTEE")),
    /**
     * Recording a vote on a multi-actor approval gate (WorkflowEngine.recordApproval). Every role
     * here is one that can hold DELEGATED SANCTIONING AUTHORITY in the DoA matrix (rank >= 1 in
     * decision-service's Authorities, plus CREDIT_HEAD); rank-0 first-line roles (RM, ANALYST) and
     * the second line (COMPLIANCE) are deliberately absent. This is the engine's coarse gate only:
     * whether a holder's rank meets THIS deal's required authority stays decision-service's call.
     */
    COMMITTEE_VOTE("committee-vote",
            Set.of("RM_HEAD", "CREDIT_OFFICER", "CREDIT_HEAD", "CREDIT_COMMITTEE", "CRO",
                   "BOARD_COMMITTEE")),

    /** Force a utilisation past an available / exposure / country-cap breach — a credit-risk override, not a system action. */
    LIMIT_OVERRIDE("limit-override", Set.of("CREDIT_OFFICER", "CREDIT_HEAD", "CREDIT_COMMITTEE")),
    /**
     * Release a deal's SANCTIONED limit nodes for utilisation (limit-service
     * {@code LimitService.releaseApplication}, P0-1d) — the act that lets money move against a sanction.
     * The CAD checker set decision-service's {@code CadService.limitRelease} requires. Enforced HARD by
     * limit-service through {@link ActorDirectory#allowedRolesFor} (so an ACTION_ROLE override follows the
     * catalogue rules like every other key), on top of the gates no override can relax there: a named
     * human, never a system principal or an AI_AGENT holder, and never on a directory outage whatever the
     * posture.
     */
    LIMIT_RELEASE("limit-release", Set.of("CAD_OPS", "CAD_HEAD", "CREDIT_ADMIN")),
    /**
     * Originate a prospect / loan application — a FIRST-LINE coverage act. Enforced with the SOFT
     * {@link ActorDirectory#requireRecognised} gate: an actor positively recognised as holding only
     * second/third-line roles (e.g. COMPLIANCE) is denied, while an unroled/unknown actor stays
     * permissive (the directory narrows only for a role it recognises). This is the fix for
     * "compliance can originate" — origination is coverage, not control.
     */
    ORIGINATE("originate", Set.of("RM", "RM_HEAD", "ANALYST", "CREDIT_OPS")),
    /**
     * Confirm/reject an advisory Client Planning Template. The relationship owner (or the credit
     * officer over them) signs off the plan — NOT an analyst. Hard-gated: this is a named sign-off.
     */
    CPT_REVIEW("cpt-review", Set.of("RM", "RM_HEAD", "CREDIT_OFFICER")),
    /**
     * Govern the credit-memo formats AI CAM drafts with (Theme A1, decision-service Memo templates): draft,
     * submit, approve, reject, retire and roll back a memo template, section prompt or reference code list.
     * HARD gate ({@link ActorDirectory#require}, fail-closed) and a HUMAN principal only; the module's own
     * maker-checker (approver != author) applies on top. A credit-policy or credit-administration act, never
     * a first-line one: who writes the format the memo is drafted in is not who drafts the memo.
     */
    MEMO_TEMPLATE_GOVERN("memo-template-govern", Set.of("POLICY_APPROVER", "CREDIT_ADMIN")),
    /**
     * The POLICY key of the two dual-control signatures on a rule-pack version (REVIEW-ASSESSMENT
     * (i)#13). A pack activates only once a POLICY_APPROVER and a MODEL_RISK approver have both
     * signed, and neither may be its author/importer. Enforced in config-service by
     * {@code RulePackSignoffAuthority}, which reads the ACTOR_ROLE master IN-PROCESS (config-service
     * owns the masters and deliberately carries no {@link ActorDirectory} bean). For these two keys
     * config-service honours the role set declared HERE, not an ACTION_ROLE override: an override is
     * a single maker-checker edit, and it must not be able to widen a dual-signed gate.
     */
    RULEPACK_SIGNOFF_POLICY("rulepack-signoff-policy", Set.of("POLICY_APPROVER")),
    /** The MODEL-RISK key of the dual-control signatures on a rule-pack version; see {@link #RULEPACK_SIGNOFF_POLICY}. */
    RULEPACK_SIGNOFF_MODEL_RISK("rulepack-signoff-model-risk", Set.of("MODEL_RISK")),
    /**
     * Comply (or re-open) a CAD checklist item — decision-service {@code CadService.updateItem}: the
     * credit-administration MAKER lane. Enforced as a SOFT gate ({@link ActorDirectory#requireRecognised}):
     * an actor the directory positively recognises with roles ALL outside this set (an RM, an analyst,
     * compliance, a sanctioning officer or committee) is refused 403; an unroled CAD operator is not,
     * because the shipped ACTOR_ROLE seed gives the operators who comply items no CAD role yet.
     * Hardening it to {@link ActorDirectory#require} needs that seed first. WAIVED is never a value this
     * action may write: a waiver is the two-level deviation flow's outcome, never a direct status edit.
     */
    CAD_ITEM_UPDATE("cad-item-update", Set.of("CAD_OPS", "CAD_HEAD", "CREDIT_ADMIN", "CREDIT_OPS")),
    /**
     * Post a lifecycle EVENT to origination ({@code POST /api/applications/{ref}/lifecycle}, LIFECYCLE-PLAN
     * §2.4). The role set is deliberately EMPTY: no person holds this action. Origination enforces it as
     * {@code PrincipalKind == SERVICE} AND the caller in {@code helix.origination.lifecycle.callers}
     * (default {@code system.decision-service}); the key is never resolved through
     * {@link ActorDirectory#require}, so no ACTION_ROLE record can widen it. The event never chooses the
     * status: origination re-reads decision-service's history and derives it.
     */
    APPLICATION_LIFECYCLE("application-lifecycle", Set.of()),
    /**
     * Withdraw an application ({@code PATCH /api/applications/{ref}/status} with WITHDRAWN, LIFECYCLE-PLAN
     * §2.4): the one status a named human may still type. HARD gate ({@link ActorDirectory#require},
     * fail-closed) and a HUMAN principal only; refused 409 after a binding credit decision.
     */
    APPLICATION_WITHDRAW("application-withdraw", Set.of("RM", "RM_HEAD", "CREDIT_OPS")),
    /**
     * Confirm a facility ASSESSMENT as the deal's assessment of record (risk-service
     * {@code POST /api/assessments/{id}/confirm}; roadmap Theme B1–B3). The assessed limits are a
     * deterministic engine run under a pinned ASSESSMENT_METHOD pack; confirming records the credit
     * officer's acceptance of those workings and moves no figure. HARD gate ({@link ActorDirectory#require},
     * fail-closed by default) behind a person-only check, and the confirmer may not be the analyst who ran
     * the assessment (maker != checker, 403 {@code forbiddenAutonomy}).
     */
    ASSESSMENT_CONFIRM("assessment-confirm", Set.of("CREDIT_OFFICER", "CREDIT_HEAD")),
    /**
     * Accept the deal's PRICE OF RECORD (risk-service {@code POST /api/risk/{ref}/pricing/accept}; owner decision
     * D-L2 (d), 2026-12-03). The price is a deterministic engine run, so the PRICING stage had no human act to close
     * on; this is that act. The relationship manager, who carries the price to the client, or the credit officer over
     * the deal accepts it. HARD gate ({@link ActorDirectory#require}, fail-closed by default) behind a person-only
     * check (a SERVICE or AI_AGENT principal is refused whatever roles it holds). Accepting moves no figure.
     */
    PRICING_ACCEPT("pricing-accept", Set.of("RM", "CREDIT_OFFICER")),
    /**
     * Override the SOFT exceptions of an eligibility assessment (H.1, origination-service
     * {@code POST /api/applications/{ref}/eligibility/{id}/override}). HARD gate behind a person-only check;
     * the overrider is never the deal's RM of record, and a reason is required. A HARD failure is never
     * overridable. The override moves no figure: it records that a named person accepted the exceptions.
     */
    ELIGIBILITY_OVERRIDE("eligibility-override", Set.of("CREDIT_OFFICER", "CREDIT_HEAD", "RM_HEAD")),
    /**
     * Register or correct a person in the individuals register, link / end their role on a counterparty, and record a
     * manual ID&amp;V document check (Theme P, counterparty-service {@code /api/individuals}). A named person only.
     */
    INDIVIDUAL_MAINTAIN("individual-maintain", Set.of("RM", "RM_HEAD", "ANALYST", "CREDIT_OPS", "COMPLIANCE")),
    /**
     * Verify or reject a person's ID&amp;V check (Theme P): a named person who neither recorded nor requested the check,
     * on the person's latest PENDING_REVIEW check while the identity it pinned is unchanged.
     */
    INDIVIDUAL_IDV_VERIFY("individual-idv-verify", Set.of("COMPLIANCE", "CREDIT_OPS")),
    /** Theme P (week 4): a person's connected exposure — what they guarantee and what they own or run (HARD). */
    INDIVIDUAL_EXPOSURE_READ("individual-exposure-read", Set.of("CREDIT_OFFICER", "CREDIT_HEAD", "RM_HEAD", "CRO", "COMPLIANCE")),
    /**
     * Send the deal to the bank's own rating system of record (roadmap D1, risk-service
     * {@code POST /api/risk/{ref}/external-rating/request}): the outbound request is built from CPS's records of
     * the deal through the governed field map, never re-keyed. HARD gate behind a person-only check; the request
     * is refused (409) until the system's mandatory inputs are complete. Sending a request moves no figure.
     */
    EXTERNAL_RATING_REQUEST("external-rating-request", Set.of("RM", "ANALYST", "CREDIT_OFFICER")),
    /**
     * PROPOSE an override of the external grade of record, or a fallback to Helix's own confirmed rating when the
     * system has insufficient data or is unavailable (roadmap D1). The MAKER of a maker-checker pair: a documented
     * reason is required and nothing moves until a different person holding {@link #EXTERNAL_RATING_AUTHORISE}
     * authorises it. HARD gate, person-only.
     */
    EXTERNAL_RATING_PROPOSE("external-rating-propose", Set.of("ANALYST", "CREDIT_OFFICER")),
    /**
     * AUTHORISE (or reject) a proposed override / fallback of the external grade of record (roadmap D1): the
     * CHECKER, never the proposer (403). HARD gate, person-only. Authorising is the only act that puts an override
     * or a fallback grade on record; the flag it carries is shown wherever the rating of record is shown.
     */
    EXTERNAL_RATING_AUTHORISE("external-rating-authorise", Set.of("CREDIT_OFFICER", "CREDIT_COMMITTEE", "CRO")),
    /**
     * Disposition a document-integrity finding (E1, helix-common {@code DocumentIntegrityService}): accept it with a
     * reason, or reject the document. A control act over what the first line uploaded, so a SOFT gate
     * ({@link ActorDirectory#requireRecognised}) narrowed to the control and credit-administration roles, behind a
     * person-only check and the rule that the uploader never dispositions a finding on their own upload.
     */
    DOCUMENT_INTEGRITY_DISPOSITION("document-integrity-disposition",
            Set.of("CREDIT_OPS", "CREDIT_OFFICER", "CREDIT_HEAD", "CAD_OPS", "CAD_HEAD", "CREDIT_ADMIN", "COMPLIANCE",
                   "RISK_OFFICER", "ANALYST")),
    /**
     * Send a CONFIRMED / ISSUED generated document for e-sign through an approved {@code ESIGN_PROVIDER} (U4 lane b,
     * decision-service {@code /api/esign}), and re-send, refresh or cancel its request. HARD gate, a HUMAN principal
     * only. Shipped OFF: {@code ESIGN_POLICY/DEFAULT} is disabled until the bank's legal review.
     */
    ESIGN_REQUEST("esign-request", Set.of("CAD_OPS", "CAD_HEAD", "CREDIT_ADMIN")),
    /**
     * Govern the policy and circular library (F1, decision-service {@code /api/policy-library}): upload a version
     * for approval, publish or reject it (a DIFFERENT person than the uploader), withdraw a published one. HARD
     * gate, a HUMAN principal only: what the bank's policy says is a credit-policy / credit-administration act.
     */
    POLICY_LIBRARY_GOVERN("policy-library-govern", Set.of("POLICY_APPROVER", "CREDIT_ADMIN")),
    /**
     * Ask the policy library a question (F1): cited answers drawn only from published, in-force documents. Every
     * credit role; a SOFT gate ({@link ActorDirectory#requireRecognised}) keeps an identity recognised only outside
     * credit out. Asking moves no figure, rule pack or status.
     */
    POLICY_LIBRARY_ASK("policy-library-ask",
            Set.of("RM", "RM_HEAD", "ANALYST", "CREDIT_OPS", "CREDIT_OFFICER", "CREDIT_HEAD", "CREDIT_COMMITTEE", "CRO",
                   "BOARD_COMMITTEE", "RISK_OFFICER", "POLICY_APPROVER", "CREDIT_ADMIN", "MODEL_RISK", "CAD_OPS",
                   "CAD_HEAD", "COMPLIANCE", "PORTFOLIO")),
    /**
     * Read the decision memory BANK-WIDE (F2, decision-service {@code /api/decision-memory}): past decisions,
     * amendments and closures of every counterparty, their proposals, conditions, deviations, covenants and memo
     * narratives of record. The credit, risk, policy and book-oversight roles, whose work spans the whole book. A
     * read scope, not an act: it moves no figure. An ACTION_ROLE override may narrow or widen it as data.
     */
    DECISION_MEMORY_BANKWIDE("decision-memory-bankwide",
            Set.of("RM_HEAD", "ANALYST", "CREDIT_OPS", "CREDIT_OFFICER", "CREDIT_HEAD", "CREDIT_COMMITTEE", "CRO",
                   "BOARD_COMMITTEE", "RISK_OFFICER", "POLICY_APPROVER", "CREDIT_ADMIN", "MODEL_RISK", "PORTFOLIO")),
    /**
     * Read the decision memory for one's OWN BOOK only (F2): the decisions of counterparties the reader is the RM of
     * record for (counterparty-service {@code rmId}, read at search time, so a reassignment moves the scope at once)
     * and the decisions the reader routed or decided. An identity holding neither this nor
     * {@link #DECISION_MEMORY_BANKWIDE} finds nothing.
     */
    DECISION_MEMORY_OWN_BOOK("decision-memory-own-book", Set.of("RM")),
    /**
     * Read company and industry intelligence (F3, decision-service {@code /api/company-intel}) and review its
     * advisory narratives: every credit, risk, compliance and book role. A SOFT gate
     * ({@link ActorDirectory#requireRecognised}) keeps an identity recognised only outside credit out; the review
     * is person-only and never by the person who requested the draft.
     */
    COMPANY_INTEL("company-intel",
            Set.of("RM", "RM_HEAD", "ANALYST", "CREDIT_OPS", "CREDIT_OFFICER", "CREDIT_HEAD", "CREDIT_COMMITTEE", "CRO",
                   "BOARD_COMMITTEE", "RISK_OFFICER", "POLICY_APPROVER", "CREDIT_ADMIN", "MODEL_RISK", "COMPLIANCE",
                   "PORTFOLIO")),
    /**
     * Act on a book opportunity (F4, decision-service {@code /api/opportunities}): record it TAKEN or DISMISSED with a
     * reason, or link the application it converted into. HARD gate, a HUMAN principal only, and only by the
     * counterparty's RM of record or an RM head. Acting records what a person decided; the platform contacts no one.
     */
    OPPORTUNITY_ACT("opportunity-act", Set.of("RM", "RM_HEAD")),
    /**
     * Approve (or reject) a supplier / customer LEAD drawn from a counterparty's value-chain data (F4), when the
     * governed OPPORTUNITY_SCORING policy allows value-chain leads at all. The CHECKER of a maker-checker pair: never
     * the RM who proposed the lead (403). HARD gate, person-only. An approved lead is permission for a named RM to
     * approach; the platform contacts no one.
     */
    VALUE_CHAIN_LEAD_APPROVE("value-chain-lead-approve", Set.of("RM_HEAD")),
    /**
     * Fetch a counterparty's data from an external provider through the connector hub (D3, counterparty-service
     * {@code /api/external-data}; origination-service for GSTN returns and Account Aggregator statements): MCA,
     * bureau, CRILC, litigation, ratings, news. A call costs money against a licensed quota and sends the subject's
     * identifiers out of the bank, so a HARD gate behind a person-only check. Fetching moves no figure of record.
     */
    EXTERNAL_DATA_FETCH("external-data-fetch",
            Set.of("RM", "ANALYST", "CREDIT_OPS", "CREDIT_OFFICER", "COMPLIANCE", "PORTFOLIO")),
    /**
     * Grant a provider extra calls past its governed quota for the current period (D3): a named person, with a
     * reason, takes responsibility for the spend. HARD gate, person-only.
     */
    EXTERNAL_DATA_QUOTA_OVERRIDE("external-data-quota-override", Set.of("CREDIT_ADMIN", "CREDIT_HEAD", "CRO")),
    /**
     * Week U3 (lane d): register an Account Aggregator consent for a counterparty (its terms, within the governed
     * AA_CONSENT_POLICY, resting on an approved CONSENT_RECORD) and pause, resume or revoke it, with a reason. A HARD
     * gate and person-only; an AA fetch happens only inside a registered live consent.
     */
    AA_CONSENT_MANAGE("aa-consent-manage", Set.of("RM", "CREDIT_OPS", "COMPLIANCE")),
    /**
     * Operate the core-banking write-back outbox (Theme Q, portfolio-service {@code /api/cbs}): read the delivery rows,
     * their attempts and the coverage, and requeue a REFUSED / FAILED / ANSWER_QUARANTINED delivery with a reason
     * (person-only). Nothing it does writes a figure, a batch or a status of record.
     */
    CBS_DELIVERY_OPERATE("cbs-delivery-operate", Set.of("LOAN_OPS", "CREDIT_ADMIN")),
    /**
     * Prepare a charge filing with the central registry of security interests or the companies registry (U4 lane a,
     * decision-service {@code /api/charge-filings}) for one collateral of a decided deal, naming the executed instrument
     * in the DMS, or withdraw one's own PREPARED filing. HARD gate, person-only; a different person approves.
     */
    CHARGE_FILING_PREPARE("charge-filing-prepare", Set.of("CAD_OPS", "CREDIT_OPS")),
    /**
     * Approve (queue) or reject a PREPARED charge filing (U4 lane a): never its preparer. HARD gate, person-only.
     */
    CHARGE_FILING_APPROVE("charge-filing-approve", Set.of("CAD_HEAD", "CREDIT_ADMIN", "LEGAL")),
    /**
     * Operate the charge filing outbox (U4 lane a): read the filings, their attempts and the coverage, and requeue a
     * REFUSED / FAILED / ANSWER_QUARANTINED filing with a reason (person-only). Nothing it does writes a figure.
     */
    CHARGE_FILING_OPERATE("charge-filing-operate", Set.of("CAD_OPS", "CAD_HEAD", "CREDIT_ADMIN")),
    /**
     * Run third-party report intelligence over a stored report (E2, origination-service
     * {@code /api/applications/{ref}/third-party-reports}) and record a response to an observation. A first-line
     * act, so a SOFT gate ({@link ActorDirectory#requireRecognised}) behind a person-only check; extraction is
     * advisory and moves no figure of record.
     */
    THIRD_PARTY_REPORT_ANALYSE("third-party-report-analyse",
            Set.of("RM", "ANALYST", "CREDIT_OPS", "CREDIT_OFFICER", "CAD_OPS", "LIE", "PORTFOLIO", "LEGAL")),
    /**
     * Confirm (or reject) an extracted third-party report finding (E2) — the only act that puts an other lender's
     * exposure into the deal's multiple-banking record. HARD gate, person-only, and never the person who ran the
     * extraction.
     */
    THIRD_PARTY_FINDING_CONFIRM("third-party-finding-confirm",
            Set.of("ANALYST", "CREDIT_OPS", "CREDIT_OFFICER", "CAD_OPS")),
    /**
     * Close (or send back) a stock-audit / inspection observation after its response (E2): the CHECKER of the
     * observation tracker, never the person who recorded the response. HARD gate, person-only.
     */
    REPORT_OBSERVATION_CLOSE("report-observation-close",
            Set.of("CREDIT_OPS", "CREDIT_OFFICER", "CAD_OPS", "CAD_HEAD", "CREDIT_HEAD", "RISK_OFFICER", "PORTFOLIO")),
    /**
     * Assign a third-party report request (valuation, stock audit, inspection) to an agency empanelled on the request
     * date, and cancel one (U4 lane c, origination {@code /api/applications/{ref}/report-requests}). A HARD gate,
     * person-only. The RM of the deal is deliberately absent: rotation keeps the valuer's choice away from the deal's
     * owner. A request moves no collateral, report, finding or application.
     */
    REPORT_REQUEST_ASSIGN("report-request-assign", Set.of("CREDIT_OPS", "CAD_OPS")),
    /**
     * Verify (or reject) a machine translation of a deal document (E3, origination {@code /api/doc-intel}): a named
     * person compares it with the original side by side and records the outcome. Never the person who requested the
     * translation (403). A SOFT gate ({@link ActorDirectory#requireRecognised}) narrowed to the roles that read deal
     * documents; person-only. Verifying moves no figure: the original stays the document of record.
     */
    TRANSLATION_VERIFY("translation-verify",
            Set.of("RM", "RM_HEAD", "ANALYST", "CREDIT_OPS", "CREDIT_OFFICER", "CREDIT_HEAD", "CAD_OPS", "CAD_HEAD",
                   "CREDIT_ADMIN", "COMPLIANCE", "LEGAL")),
    /**
     * Propose a waiver of a governed charge on one facility of a deal (U2 lane e, decision {@code /api/charges}): a
     * named person states the amount and a reason. HARD gate, person-only. The waiver changes nothing until a DIFFERENT
     * person approves it ({@link #CHARGE_WAIVER_APPROVE}); it never moves the price of record.
     */
    CHARGE_WAIVER_PROPOSE("charge-waiver-propose", Set.of("RM", "RM_HEAD", "CREDIT_OFFICER", "CREDIT_HEAD")),
    /**
     * Approve or reject a proposed charge waiver (U2 lane e). HARD gate, person-only, never the proposer and never the
     * deal's RM of record.
     */
    CHARGE_WAIVER_APPROVE("charge-waiver-approve", Set.of("CREDIT_OFFICER", "CREDIT_HEAD")),
    /**
     * Change the platform's DEFAULT language (Theme O week 4, config-service {@code /api/languages/default-switch}):
     * the language a person with no preference sees and a counterparty whose preference names no language is written
     * to. One person requests (with a reason), a DIFFERENT person approves or rejects; the approval moves both LANGUAGE
     * records in one act. Person-only, held by access administration and compliance. It never changes the shipped
     * language (the code's own text) and moves no figure or status.
     */
    LANGUAGE_DEFAULT_SWITCH("language-default-switch", Set.of("ACCESS_ADMIN", "COMPLIANCE")),
    /**
     * Ask a question across one deal's documents (E3, decision-service {@code /api/deal-documents/{ref}/ask}): cited
     * answers from the deal's own pages and tables, or an abstention. Every credit role; a SOFT gate keeps an identity
     * recognised only outside credit out. Asking moves no figure or status.
     */
    DOCUMENT_QA("document-qa-ask",
            Set.of("RM", "RM_HEAD", "ANALYST", "CREDIT_OPS", "CREDIT_OFFICER", "CREDIT_HEAD", "CREDIT_COMMITTEE", "CRO",
                   "BOARD_COMMITTEE", "RISK_OFFICER", "CAD_OPS", "CAD_HEAD", "CREDIT_ADMIN", "COMPLIANCE", "LEGAL",
                   "PORTFOLIO")),
    /**
     * Read the platform's API usage, error and latency figures (Theme L, helix-common {@code /api/platform/api-usage} on
     * every service and decision-service's {@code /api/platform/usage} across them). Operational telemetry about the
     * platform itself, not about a deal: the access, credit-administration, risk-oversight and compliance roles. HARD
     * gate; it is a read and moves nothing.
     */
    API_USAGE_READ("api-usage-read", Set.of("ACCESS_ADMIN", "CREDIT_ADMIN", "CRO", "RISK_OFFICER", "COMPLIANCE")),
    /**
     * Read the bank's side of the channel intake (Theme I / H.7): the intake register, an application's documents verdict,
     * a channel decision's internal readiness and its record (with the internal outcome, missing items and refer reasons
     * the channel is never shown). A SOFT gate keeps an identity recognised only outside first-line / credit / compliance
     * out; every one of these reads is a PERSON's (a SERVICE or AI principal is refused before the gate). A read.
     */
    CHANNEL_INTAKE_REVIEW("channel-intake-review",
            Set.of("RM", "RM_HEAD", "CREDIT_OPS", "CREDIT_OFFICER", "CREDIT_HEAD", "COMPLIANCE")),
    /**
     * Run data protection (G3, counterparty-service {@code /api/privacy}): register and handle a data-subject request,
     * export a person's data across services, request a retention sweep (a dry run), propose an erasure. The MAKER of
     * every data-protection act. HARD gate, a HUMAN principal only.
     */
    DATA_PROTECTION_MANAGE("data-protection-manage", Set.of("DATA_PROTECTION_OFFICER", "COMPLIANCE")),
    /**
     * Approve the EXECUTION of a retention sweep or an erasure (G3): the CHECKER, never the person who requested it
     * (403). HARD gate, a HUMAN principal only. Execution archives or anonymises only what the governed RETENTION_RULE
     * and the absence of a LEGAL_HOLD allow, never an audit trail and never a figure of record.
     */
    DATA_PROTECTION_APPROVE("data-protection-approve", Set.of("DATA_PROTECTION_OFFICER", "COMPLIANCE", "CRO")),
    /**
     * Pull the automated-decision kill switch (H.5, decision-service {@code POST /api/auto-decision/control/suspend}):
     * suspend every automated decision, one AUTO_DECISION_POLICY pack or one scheme, at once and alone (owner decision 5:
     * one person, the CRO or the Head of Credit). HARD gate, a HUMAN principal only. Suspending decides nothing: every
     * deal REFERs to the people the DoA matrix names.
     */
    AUTO_DECISION_SUSPEND("auto-decision-suspend", Set.of("CRO", "CREDIT_HEAD")),
    /**
     * Request or approve the RESUMPTION of a suspended automated lane (H.5): maker-checker, the requester never the
     * approver, both persons. HARD gate, a HUMAN principal only.
     */
    AUTO_DECISION_RESUME("auto-decision-resume", Set.of("CRO", "CREDIT_HEAD")),
    /**
     * Review a QA sample of an automated decision (H.5, decision-service {@code /api/auto-decision/qa/{id}/confirm |
     * flag}): a credit officer confirms the policy's outcome or flags it with a reason. HARD gate, a HUMAN principal
     * only, never a signer of the pack that decided. A review moves no decision and no figure.
     */
    AUTO_DECISION_QA_REVIEW("auto-decision-qa-review", Set.of("CREDIT_OFFICER", "CREDIT_HEAD")),
    /**
     * Ask the automated decision lane for an INDICATIVE quote on entered figures (week 3 H.7, decision-service
     * {@code POST /api/auto-decision/quote}): a HUMAN principal only. A quote is recorded and never a decision.
     */
    AUTO_DECISION_QUOTE("auto-decision-quote", Set.of("RM", "RM_HEAD", "CREDIT_OFFICER", "CREDIT_HEAD")),
    /**
     * Lift a built-in sign-in lockout (Theme R, config-service {@code POST /api/auth/lockouts/{username}/unlock}):
     * an access administrator, a HUMAN principal, never the locked account's own person, with a reason. Resolved
     * in-process by config-service.
     */
    LOGIN_UNLOCK("login-unlock", Set.of("ACCESS_ADMIN")),
    /**
     * Read who holds which roles, their sign-ins and their acts (Theme R, config-service {@code /api/access-report},
     * the sign-in events and lockouts). A read; it moves nothing.
     */
    ACCESS_REPORT_READ("access-report-read", Set.of("ACCESS_ADMIN", "COMPLIANCE", "CRO")),
    /**
     * Revoke a registered API client at once (Theme R client credentials): every token it holds is refused at the
     * gateway from its next refresh, and no new secret is issued for that client id. A HUMAN principal; the client's
     * own named owner may revoke it too.
     */
    API_CLIENT_REVOKE("api-client-revoke", Set.of("ACCESS_ADMIN", "CRO")),
    /**
     * Propose a joiner / mover / leaver change to a person's access (U4 lane d, config-service
     * {@code POST /api/users/changes}): a HUMAN principal holding ACCESS_ADMIN, never the person the change is about,
     * with a reason. Resolved in-process by config-service against this enum's roles (an ACTION_ROLE override does not
     * widen it); step-up applies when LOGIN_POLICY lists it.
     */
    USER_ADMIN_PROPOSE("user-admin-propose", Set.of("ACCESS_ADMIN")),
    /**
     * Approve or reject a proposed user change (U4 lane d, config-service {@code POST /api/users/changes/{ref}/approve
     * | reject}): a HUMAN principal holding ACCESS_ADMIN, never its proposer and never the person it is about. On
     * approval every record of the person moves in one transaction. Resolved in-process by config-service against this
     * enum's roles; step-up applies when LOGIN_POLICY lists it.
     */
    USER_ADMIN_APPROVE("user-admin-approve", Set.of("ACCESS_ADMIN")),
    /**
     * Export a dataset with its declared identifiers TOKENISED (Theme R, counterparty-service
     * {@code /api/privacy/test-data/**}): for analytics and test data. A HUMAN principal.
     */
    TOKENISED_EXPORT("tokenised-export", Set.of("DATA_PROTECTION_OFFICER", "COMPLIANCE")),
    /**
     * Cast a Sharia-board opinion on an Islamic deal (Theme T, decision-service {@code POST /api/sharia/{ref}/opinions},
     * and the workflow engine's vote on a stage whose {@code approval.action} declares it). HARD gate, a HUMAN principal
     * only, never the deal's RM of record and never the convener. Deliberately disjoint from {@link #COMMITTEE_VOTE}: a
     * credit-committee member does not vote on the Sharia board, and a scholar does not vote on the credit committee.
     * The shipped seed gives no one {@code SHARIA_BOARD}: a board member is a named person the bank adds through
     * ACTOR_ROLE maker-checker.
     */
    SHARIA_BOARD_VOTE("sharia-board-vote", Set.of("SHARIA_BOARD")),
    /**
     * Order, re-send, cancel and fetch the confirmations of a Murabaha's commodity purchase from a governed commodity
     * broker (Theme T2, decision-service {@code /api/commodity-murabaha}). A HUMAN principal, never the deal's RM of
     * record: the bank's treasury operations buy the commodity the bank then sells to the customer.
     */
    COMMODITY_MURABAHA_TRADE("commodity-murabaha-trade", Set.of("TREASURY_OPS")),
    /**
     * Record a Murabaha's sale of the commodity to the customer (Theme T2): only once the bank's ownership is confirmed,
     * at the accepted price of record, on a served acceptance stored after ownership. A HUMAN principal, never the
     * purchase's initiator and never the RM of record.
     */
    COMMODITY_MURABAHA_SELL("commodity-murabaha-sell", Set.of("CREDIT_OPS", "CAD_OPS")),
    /**
     * Enter an Islamic facility's contract term from a served document (Theme T6: the Musharaka profit-sharing ratio).
     * A HUMAN principal; the term counts only once a different person confirms it ({@link #ISLAMIC_TERM_CONFIRM}).
     */
    ISLAMIC_TERM_ENTER("islamic-term-enter", Set.of("RM", "CREDIT_OPS")),
    /**
     * Confirm an entered Islamic contract term (Theme T6). A HUMAN principal, never the person who entered it.
     */
    ISLAMIC_TERM_CONFIRM("islamic-term-confirm", Set.of("CREDIT_OFFICER", "CREDIT_HEAD")),
    /**
     * Propose a governed guarantee scheme's cover on a facility (U4 lane c, {@code GUARANTEE_SCHEME}), from a served
     * document of the application. A HUMAN principal; the cover counts only once a different person confirms it
     * ({@link #GUARANTEE_COVER_CONFIRM}), and it moves LGD only on a fresh rating under an LGD_MAP that declares
     * {@code guarantee_cover}.
     */
    GUARANTEE_COVER_PROPOSE("guarantee-cover-propose", Set.of("RM", "CREDIT_OPS")),
    /**
     * Confirm a proposed guarantee cover (U4 lane c). A HUMAN principal, never the person who proposed it.
     */
    GUARANTEE_COVER_CONFIRM("guarantee-cover-confirm", Set.of("CREDIT_OFFICER", "CREDIT_HEAD")),
    /**
     * Reassign a deal's branch or a counterparty's home branch to another ACTIVE branch-level org unit, with a reason
     * (org hierarchy I, week U1). A HUMAN principal; the RM of record is unaffected, and nothing reads a branch for
     * routing, pools, lists or scope in U1.
     */
    ORG_BRANCH_REASSIGN("org-branch-reassign", Set.of("CREDIT_HEAD", "RM_HEAD")),
    /**
     * Week U3, lane b: read a scoped report dataset by the reader's org UNIT (the deals booked in it and below it).
     * EMPTY as shipped: no role holds it until a bank grants it through ACTION_ROLE (maker-checker); a person only;
     * read through {@code UnitScope}.
     */
    REPORT_DATASET_OWN_UNIT("report-dataset-own-unit", Set.of()),
    /**
     * Week U3, lane b: read the decision memory by the reader's org UNIT. EMPTY as shipped: no role holds it until a
     * bank grants it through ACTION_ROLE (maker-checker); a person only; read through {@code UnitScope}.
     */
    DECISION_MEMORY_OWN_UNIT("decision-memory-own-unit", Set.of()),
    /**
     * Week U3, lane b: list the applications booked in the reader's org UNIT ({@code GET /api/applications/in-unit}).
     * EMPTY as shipped: no role holds it until a bank grants it through ACTION_ROLE (maker-checker); a person only;
     * read through {@code UnitScope}. The full deal list is unchanged.
     */
    DEAL_LIST_OWN_UNIT("deal-list-own-unit", Set.of()),
    /**
     * Week U3, lane b: read the next-best-action UNIT book ({@code GET /api/opportunities/unit-book}), read-only. EMPTY
     * as shipped: no role holds it until a bank grants it through ACTION_ROLE (maker-checker); a person only; read
     * through {@code UnitScope}. TAKEN / DISMISSED stay with the RM of record or an RM head.
     */
    OPPORTUNITY_OWN_UNIT("opportunity-own-unit", Set.of());

    private final String key;
    private final Set<String> allowedRoles;

    ProtectedAction(String key, Set<String> allowedRoles) {
        this.key = key;
        this.allowedRoles = allowedRoles;
    }

    public String key() { return key; }

    /** Roles permitted to perform this action (any one suffices). */
    public Set<String> allowedRoles() { return allowedRoles; }
}
