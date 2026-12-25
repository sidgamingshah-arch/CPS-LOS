package com.helix.config.seed;

import com.helix.config.service.FacilityTypeRegistry;
import com.helix.config.service.MasterDataService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.CommandLineRunner;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Seeds representative records across many master types — demonstrating that the
 * single generic master engine covers the entity-specific masters in the spec
 * (dedup rules, negative list, thresholds, email templates, facility/collateral/
 * covenant libraries, RAROC masters, agencies, EWS triggers, benchmarks, …).
 */
@Component
@Order(20)
public class MasterSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(MasterSeeder.class);

    private final MasterDataService masters;

    /**
     * True when the store already held master records when this run began — i.e. this is a
     * RELEASE ROLL-OUT into a live installation, not a first-install bootstrap. Only used to
     * decide whether a delivered record is stamped on the audit trail (see
     * {@link MasterDataService#seedIfAbsent(String, String, String, Map, boolean)}); it must
     * never gate the seeding itself, which is what the old global bail-out did.
     */
    private boolean rollout;

    /** Shipped records this run could not seed — summarised at the end of {@link #run}. */
    private int failures;

    public MasterSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    /**
     * Delivers ONE shipped record, absent-only, and never lets a single bad record take the
     * service down. Seeding now runs on every startup (not just on an empty database), and a
     * {@code CommandLineRunner} exception aborts {@code SpringApplication} — so without this
     * guard one unseedable shipped record would stop an already-working config-service from
     * booting, which would in turn push every other service onto its conservative built-in
     * fallback packs. Each call is its own transaction (it goes through the {@code
     * MasterDataService} proxy), so continuing after a failure is safe; the failure is logged at
     * ERROR with the exact record, never swallowed silently, and the missing record simply stays
     * missing until the next restart.
     */
    /** A FIELD_POLICY field list with no rule on any field: {@code [{field: k}, ...]}. */
    private static List<Map<String, Object>> fieldsOf(String... keys) {
        List<Map<String, Object>> out = new java.util.ArrayList<>();
        for (String k : keys) out.add(map("field", k));
        return out;
    }

    /** One EVAL_ACCEPTANCE record (Theme C5): illustrative, per-stratum, a ratio threshold (null for REPORT). */
    private void seedEvalAcceptance(String metric, String label, String comparator, Double threshold, String description) {
        Map<String, Object> p = new java.util.LinkedHashMap<>();
        p.put("metric", metric);
        p.put("label", label);
        p.put("comparator", comparator);
        if (threshold != null) p.put("threshold", threshold);
        p.put("unit", "RATIO");
        p.put("perStratum", true);
        p.put("minStratumSize", 1);
        p.put("illustrative", true);
        p.put("description", description);
        seedShipped("EVAL_ACCEPTANCE", metric, null, p);
    }

    private void seedShipped(String masterType, String recordKey, String jurisdiction,
                             Map<String, Object> payload) {
        try {
            masters.seedIfAbsent(masterType, recordKey, jurisdiction, payload, rollout);
        } catch (RuntimeException e) {
            failures++;
            // Throwable passed last so SLF4J logs the stack trace + cause, not just its message —
            // an operator chasing a missing master needs the cause, and this is the only record of
            // it (the record is left absent, so consumers fall back to their built-in defaults).
            log.error("Could not seed shipped master {}/{}{} — leaving it absent",
                    masterType, recordKey, jurisdiction == null ? "" : "@" + jurisdiction, e);
        }
    }

    /**
     * Runs on EVERY startup, seeding each shipped record ABSENT-ONLY via
     * {@link MasterDataService#seedIfAbsent}. There is deliberately NO global "already
     * populated → bail out" short-circuit: such a guard makes every record shipped in a
     * release fresh-install-only, so a master added in a later release would never reach an
     * already-running deployment — which breaks the platform's config-as-data thesis. Going
     * per-record is what lets a NEW master be delivered by a restart.
     *
     * <p>Per-record seeding is ABSENT-ONLY (never overwrite): {@code seedActive} would create a
     * new ACTIVE version every single startup and silently clobber the bank's own
     * maker-checker-approved edits, and would also resurrect a record an operator had
     * deliberately deactivated (an INACTIVE record still HAS a version, so absent-only skips
     * it). Same idempotency contract as {@link UserSeeder}.</p>
     *
     * <p><b>Limitation (deliberate, see {@code seedIfAbsent}).</b> This adds missing RECORDS; it
     * does not reconcile an existing record's PAYLOAD, so a new key added to an
     * already-seeded record still will not reach an existing deployment. Consumers must keep a
     * conservative built-in fallback for such keys; rewriting a bank's authored payload on
     * restart is the governed version-bump path's job, not the seeder's.</p>
     */
    @Override
    public void run(String... args) {
        // Read ONCE, before any seeding: a populated store means this run is a release roll-out
        // into a live installation, so anything delivered is audited. hasAny() is a reporting
        // input only — it must never short-circuit the seeding again.
        rollout = masters.hasAny();
        failures = 0;
        // ---- Credit-initiation masters ----
        seedShipped("DEDUP_RULES", "default", null, map(
                "strategy", "NAME_AND_IDENTIFIER",
                "identifierFields", List.of("registrationNo", "pan", "gstin", "lei", "cin"),
                "nameMatchThreshold", 0.82,
                "combineWith", "OR"));
        // VALIDATION_PARAMETER — config-driven field-format rules (ConfigValidator in
        // helix-common). recordKey = validation domain; rules apply to present-and-non-blank
        // fields only (identifiers are optional), so this is additive to existing flows.
        seedShipped("VALIDATION_PARAMETER", "COUNTERPARTY_IDENTIFIERS", null, map(
                "rules", List.of(
                        map("field", "pan", "type", "REGEX",
                                "param", "^[A-Z]{5}[0-9]{4}[A-Z]$", "severity", "ERROR"),
                        map("field", "gstin", "type", "CHECKSUM", "param", "GSTIN", "severity", "ERROR"),
                        map("field", "lei", "type", "CHECKSUM", "param", "LEI", "severity", "ERROR"),
                        map("field", "cin", "type", "REGEX",
                                "param", "^[UL][0-9]{5}[A-Z]{2}[0-9]{4}[A-Z]{3}[0-9]{6}$", "severity", "ERROR"),
                        // India-Stack KYB identifiers. Format rules are REQUIRED here, not optional:
                        // ExternalCheckService only reports VERIFIED for an identifier that has a rule
                        // (otherwise the fail-open validator would return no violations and the check
                        // would assert VERIFIED against an unvalidated value).
                        // Udyam (MSME) registration — UDYAM-XX-00-0000000.
                        map("field", "udyamRegistration", "type", "REGEX",
                                "param", "^UDYAM-[A-Z]{2}-[0-9]{2}-[0-9]{7}$", "severity", "ERROR"),
                        // TAN — 4 letters, 5 digits, 1 letter (e.g. MUMA12345B).
                        map("field", "tan", "type", "REGEX",
                                "param", "^[A-Z]{4}[0-9]{5}[A-Z]$", "severity", "ERROR"),
                        // Importer-Exporter Code — 10 alphanumerics (PAN-based since 2021).
                        map("field", "iec", "type", "REGEX",
                                "param", "^[A-Z0-9]{10}$", "severity", "ERROR"))));
        // FIELD_POLICY — config-driven dynamic screen behaviour (FieldPolicyService in
        // helix-common). recordKey = a business-form key; payload.fields carry per-field
        // label/help overrides + conditional visibility (visibleWhen) / conditional-required
        // (requiredWhen), enforced server-side and mirrored in the UI. Condition ops:
        // PRESENT | BLANK | EQ | NE | IN. First form: the origination application-capture form.
        // collateralValue is required only WHEN collateralType is present — and every existing
        // flow/e2e/seed sends collateralValue alongside collateralType, so this requiredWhen
        // NEVER rejects a current payload (additive; fail-open when the master/config is absent).
        seedShipped("FIELD_POLICY", "ORIGINATION_APPLICATION", null, map(
                "fields", List.of(
                        map("field", "requestedAmount",
                                "label", "Facility amount",
                                "help", "Total facility amount requested by the borrower, in the deal currency."),
                        map("field", "collateralValue",
                                "label", "Collateral value (INR)",
                                "help", "Market value of the pledged security",
                                "hidden", false,
                                "visibleWhen", map("field", "collateralType", "op", "PRESENT"),
                                "requiredWhen", map("field", "collateralType", "op", "PRESENT"),
                                "requiredSeverity", "ERROR"))));
        // FIELD_POLICY for the other main lifecycle forms — each lists its fields (the server request's own keys)
        // with NO rule, so the shipped behaviour is unchanged until a bank authors one: a label / help, hidden,
        // required, visibleWhen / requiredWhen. The create endpoint enforces it (FieldPolicyService.enforceRecord)
        // and the screen applies it (frontend policy-field.tsx). Names shared across forms are renamed once, in
        // NOMENCLATURE, not per form.
        seedShipped("FIELD_POLICY", "COUNTERPARTY_ONBOARDING", null, map("fields", fieldsOf(
                "legalName", "registrationNo", "cin", "gstin", "legalForm", "jurisdiction", "segment", "sector",
                "country", "rmId", "groupTag")));
        seedShipped("FIELD_POLICY", "FACILITY", null, map("fields", fieldsOf(
                "facilityType", "amount", "currency", "tenorMonths", "purpose", "indicativeRate")));
        seedShipped("FIELD_POLICY", "COLLATERAL", null, map("fields", fieldsOf(
                "collateralType", "description", "marketValue", "valuationDate", "valuationSource", "haircut",
                "owner", "location", "perfectionStatus", "facilityId")));
        seedShipped("FIELD_POLICY", "DRAWDOWN_REQUEST", null, map("fields", fieldsOf(
                "facilityRef", "amount", "currency", "purpose", "narrative", "milestoneSequence")));
        // USER_HIERARCHY — organisational supervisor tree (U9 / CLoM F13,F47,F77). recordKey =
        // actorId; payload {supervisor, department, role}. Read best-effort by workflow-service to
        // resolve a supervisor's subordinates for the "view my team" inbox scope. ADDITIVE and
        // DEFAULT-PERMISSIVE: an unmapped actor -> no team (self-only inbox), so no scope param
        // leaves every existing flow byte-identical.
        seedShipped("USER_HIERARCHY", "rm.user", null, map(
                "supervisor", "credit.head", "department", "WHOLESALE_CREDIT", "role", "RM"));
        seedShipped("USER_HIERARCHY", "analyst.user", null, map(
                "supervisor", "credit.head", "department", "WHOLESALE_CREDIT", "role", "ANALYST"));
        seedShipped("USER_HIERARCHY", "credit.head", null, map(
                "supervisor", "cro", "department", "WHOLESALE_CREDIT", "role", "CREDIT_HEAD"));
        // FIELD_ACCESS — field-level access control per form + role (U9 / CLoM F13,F47,F77).
        // recordKey = a business-form key; payload.roles {role -> {field -> READ|WRITE|HIDDEN}}.
        // Enforced by helix-common FieldAccessService (TTL-cached, DEFAULT-PERMISSIVE: an unmapped
        // form/role/field -> full access). Demo row for the origination application-capture form:
        // an RM may edit the requested amount but never sees the internal risk grade; an analyst
        // sees both read-only; the credit head may edit both. This is inert w.r.t. existing flows
        // (no engine reads it) — it is exercised only via the auto-exposed /api/field-access surface.
        seedShipped("FIELD_ACCESS", "ORIGINATION_APPLICATION", null, map(
                "roles", map(
                        "RM", map("requestedAmount", "WRITE", "internalRiskGrade", "HIDDEN"),
                        "ANALYST", map("requestedAmount", "READ", "internalRiskGrade", "READ"),
                        "CREDIT_HEAD", map("requestedAmount", "WRITE", "internalRiskGrade", "WRITE"))));
        // RISK_FLAG — the counterparty risk-flag catalogue (CLoM tester ask: "can risk flags be
        // configurable + how do they impact"). One record per flag. The LIVE, WIRED controls are the
        // screening parameters — screeningListSource / defaultSeverity / defaultScore /
        // matchedAttributes / order / active: ScreeningService reads them, so editing a record
        // reshapes the advisory screening hit that flag raises with NO code change (byte-identical
        // to the historical hardcoded flags, verified by e2e_risk_flags). cddImpact + blocksKyc are
        // DESCRIPTIVE metadata only — authoritative CDD tiering is authored in the per-jurisdiction
        // CDD_TIERS rule pack (enhanced_triggers / simplified_eligible, see e2e_cdd_tiers) and the
        // KYC HITL gate blocks on a hit's severity >= MEDIUM; those remain the sources of truth.
        // Flags feed CDD intensity + advisory screening + the KYC-verify gate only — never an
        // authoritative rating/pricing figure. `{country}` in an attribute is interpolated at
        // screening time.
        seedShipped("RISK_FLAG", "PEP", null, map(
                "label", "Politically Exposed Person", "order", 10,
                "description", "Counterparty (or a related party) is a politically exposed person.",
                "cddImpact", "ENHANCED", "screeningListSource", "PEP",
                "defaultSeverity", "HIGH", "defaultScore", 0.92,
                "matchedAttributes", List.of("name", "role:director", "jurisdiction:{country}"),
                "blocksKyc", true, "active", true));
        seedShipped("RISK_FLAG", "ADVERSE_MEDIA", null, map(
                "label", "Adverse Media", "order", 20,
                "description", "Negative news / regulatory-investigation coverage on the counterparty.",
                "cddImpact", "ENHANCED", "screeningListSource", "ADVERSE_MEDIA",
                "defaultSeverity", "MEDIUM", "defaultScore", 0.74,
                "matchedAttributes", List.of("name", "topic:regulatory-investigation"),
                "blocksKyc", true, "active", true));
        seedShipped("RISK_FLAG", "HIGH_RISK_JURISDICTION", null, map(
                "label", "High-Risk Jurisdiction", "order", 30,
                "description", "Counterparty is domiciled in / connected to a high-risk jurisdiction.",
                "cddImpact", "ENHANCED", "screeningListSource", "OFAC",
                "defaultSeverity", "HIGH", "defaultScore", 0.68,
                "matchedAttributes", List.of("name", "country:{country}"),
                "blocksKyc", true, "active", true));
        seedShipped("RISK_FLAG", "COMPLEX_OWNERSHIP", null, map(
                "label", "Complex Ownership", "order", 40,
                "description", "Opaque / multi-layered beneficial-ownership structure.",
                "cddImpact", "ENHANCED", "blocksKyc", false, "active", true));
        seedShipped("RISK_FLAG", "LISTED_ENTITY", null, map(
                "label", "Listed Entity", "order", 50,
                "description", "Publicly listed entity (simplified-CDD eligible).",
                "cddImpact", "SIMPLIFIED", "blocksKyc", false, "active", true));
        seedShipped("RISK_FLAG", "REGULATED_FI", null, map(
                "label", "Regulated Financial Institution", "order", 60,
                "description", "Regulated FI (simplified-CDD eligible).",
                "cddImpact", "SIMPLIFIED", "blocksKyc", false, "active", true));
        seedShipped("NEGATIVE_LIST", "country:CU", null, map("type", "COUNTRY", "value", "CU", "reason", "sanctions"));
        seedShipped("NEGATIVE_LIST", "country:KP", null, map("type", "COUNTRY", "value", "KP", "reason", "sanctions"));
        seedShipped("NEGATIVE_LIST", "country:IR", null, map("type", "COUNTRY", "value", "IR", "reason", "sanctions"));
        seedShipped("NEGATIVE_LIST", "entity:ACME_SHELL", null, map("type", "ENTITY", "value", "Acme Shell Holdings", "reason", "fraud-watch"));
        seedShipped("INACTIVITY_THRESHOLD", "default", null, map("days", 90));
        seedShipped("DRAFT_CLEANUP", "default", null, map("months", 6));

        // ---- Notification templates ----
        seedShipped("EMAIL_TEMPLATE", "OWNERSHIP_CLAIM", null, map(
                "subject", "Ownership transfer pending on {{borrower}}",
                // Wording must hold for every mode: ASSIGN is a push by the outgoing RM, CLAIM a pull by
                // the incoming one (decided by the owner or an RM head, never the claimer), REASSIGN an RM
                // head's move for an absent RM. {{decider}} names who moves it out of PENDING.
                "body", "Ownership of {{borrower}} is set to move from {{oldRm}} to {{newRm}} "
                        + "({{mode}}). It stays PENDING until {{decider}} accepts it."));
        seedShipped("EMAIL_TEMPLATE", "OWNERSHIP_CHANGE", null, map(
                "subject", "Ownership changed for {{borrower}}",
                "body", "Ownership of {{borrower}} reassigned to {{newRm}}."));
        seedShipped("EMAIL_TEMPLATE", "OBLIGOR_APPROVED", null, map(
                "subject", "Obligor {{borrower}} created",
                // No group RM here: the only thing in hand is the group's primary key, and a mail
                // reading "Group RM 42" is worse than one that does not mention it.
                "body", "Obligor {{borrower}} ({{reference}}) is now ACTIVE. RM {{rm}}."));
        seedShipped("EMAIL_TEMPLATE", "COVENANT_DUE", null, map(
                "subject", "Covenant due for {{borrower}}",
                "body", "Covenant {{metric}} test is due on {{dueDate}}."));
        // G5-notify: templates for the previously audit-only lifecycle events.
        seedShipped("EMAIL_TEMPLATE", "COVENANT_BREACH", null, map(
                "subject", "Covenant breach on {{borrower}}",
                "body", "Covenant {{metric}} {{operator}} {{threshold}} tested {{result}} as of {{asOf}}; action: {{action}}."));
        seedShipped("EMAIL_TEMPLATE", "MER_DUE", null, map(
                "subject", "MER item due for {{borrower}}",
                "body", "MER item '{{description}}' is due on {{dueDate}} (owner {{owner}})."));
        seedShipped("EMAIL_TEMPLATE", "MER_OVERDUE", null, map(
                "subject", "MER item overdue for {{borrower}}",
                "body", "MER item '{{description}}' has been overdue since {{dueDate}} (owner {{owner}})."));
        seedShipped("EMAIL_TEMPLATE", "MER_ESCALATED", null, map(
                "subject", "MER escalation for {{borrower}}",
                "body", "MER item '{{description}}' escalated to {{escalatedTo}} after {{days}} day(s) overdue."));
        seedShipped("EMAIL_TEMPLATE", "CP_NUDGE", null, map(
                "subject", "Open conditions precedent on {{borrower}}",
                "body", "{{openCount}} mandatory CP(s) still open on {{facilityRef}}: {{codes}}."));
        seedShipped("EMAIL_TEMPLATE", "COMMITTEE_QUORUM_PENDING", null, map(
                "subject", "Committee decision pending — {{borrower}}",
                "body", "{{approvals}} of {{quorum}} approvals recorded on {{reference}} ({{authority}}); awaiting quorum."));
        seedShipped("EMAIL_TEMPLATE", "CRILC_REPORT_DUE", null, map(
                "subject", "CRILC large-credit report ready ({{asOf}})",
                "body", "{{count}} reportable borrower(s) in SMA/NPA at/above the threshold as of {{asOf}}."));
        seedShipped("EMAIL_TEMPLATE", "EWS_BREACH", null, map(
                "subject", "Early-warning signal — {{borrower}}",
                "body", "{{signalType}} ({{severity}}) on {{reference}}: {{rationale}}."));
        seedShipped("EMAIL_TEMPLATE", "REKYC_DUE", null, map(
                "subject", "Re-KYC due for {{borrower}}",
                "body", "{{borrower}} ({{reference}}, CDD {{cddTier}}) is due for re-KYC as of {{dueDate}}. RM {{rm}}."));
        // CAD alerts. A raised deviation is the one that needs a HUMAN to act — it cannot clear
        // itself, and its two approval levels are held by different named people — so it is the
        // event most worth routing. The limit release is informational to downstream ops.
        seedShipped("EMAIL_TEMPLATE", "CAD_DEVIATION_RAISED", null, map(
                "subject", "CAD deviation raised on {{borrower}}",
                "body", "Deviation on '{{item}}' ({{reference}}) raised by {{raisedBy}}: {{reason}}. "
                        + "Two approval levels are required and neither may be the raiser."));
        seedShipped("EMAIL_TEMPLATE", "CAD_LIMIT_RELEASE", null, map(
                "subject", "Limits released for {{borrower}}",
                "body", "CAD {{reference}} is complete and the limit release has been applied for "
                        + "{{borrower}} ({{facilityCount}} limit node(s)). Disbursement can proceed."));
        // The failure counterpart. A limit-service outage leaves the CAD released but the limits NOT
        // active, and ops must be told THAT rather than the success text — a separate event key is
        // what makes it impossible for one mail to claim the other outcome.
        seedShipped("EMAIL_TEMPLATE", "CAD_LIMIT_RELEASE_RETRY", null, map(
                "subject", "ACTION: limits NOT active for {{borrower}}",
                "body", "CAD {{reference}} (case {{caseId}}) is released, but limit-service could not "
                        + "be reached, so the limits are NOT yet active and disbursement must not "
                        + "proceed. Retry the limit release."));

        // G5-notify: recipient-role routing per event (recordKey = eventType). Absent -> no routing.
        seedShipped("NOTIFICATION_ROUTE", "COVENANT_DUE", null, map("roles", List.of("RM", "CREDIT_OFFICER")));
        seedShipped("NOTIFICATION_ROUTE", "COVENANT_BREACH", null, map("roles", List.of("RM", "CREDIT_OFFICER", "CREDIT_COMMITTEE")));
        seedShipped("NOTIFICATION_ROUTE", "MER_DUE", null, map("roles", List.of("CAD_OPS")));
        seedShipped("NOTIFICATION_ROUTE", "MER_OVERDUE", null, map("roles", List.of("CAD_OPS", "CREDIT_OFFICER")));
        seedShipped("NOTIFICATION_ROUTE", "MER_ESCALATED", null, map("roles", List.of("CREDIT_OFFICER", "CREDIT_COMMITTEE")));
        seedShipped("NOTIFICATION_ROUTE", "CP_NUDGE", null, map("roles", List.of("CAD_OPS", "RM")));
        seedShipped("NOTIFICATION_ROUTE", "COMMITTEE_QUORUM_PENDING", null, map("roles", List.of("CREDIT_COMMITTEE")));
        seedShipped("NOTIFICATION_ROUTE", "CRILC_REPORT_DUE", null, map("roles", List.of("REGULATORY_REPORTING")));
        seedShipped("NOTIFICATION_ROUTE", "EWS_BREACH", null, map("roles", List.of("RM", "CREDIT_OFFICER")));
        seedShipped("NOTIFICATION_ROUTE", "REKYC_DUE", null, map("roles", List.of("RM", "COMPLIANCE")));
        // These three EMAIL_TEMPLATEs were authored but had no route and no enqueue, so the
        // lifecycle events they describe only ever stamped an audit line NAMING the template they
        // would have used. Routing them is what makes them reachable.
        seedShipped("NOTIFICATION_ROUTE", "OWNERSHIP_CLAIM", null,
                map("roles", List.of("RM", "CREDIT_OFFICER")));
        seedShipped("NOTIFICATION_ROUTE", "OWNERSHIP_CHANGE", null,
                map("roles", List.of("RM", "CREDIT_OFFICER")));
        seedShipped("NOTIFICATION_ROUTE", "OBLIGOR_APPROVED", null,
                map("roles", List.of("RM", "CREDIT_OFFICER")));
        seedShipped("NOTIFICATION_ROUTE", "CAD_DEVIATION_RAISED", null,
                map("roles", List.of("CAD_OPS", "CREDIT_OFFICER")));
        seedShipped("NOTIFICATION_ROUTE", "CAD_LIMIT_RELEASE", null,
                map("roles", List.of("CAD_OPS", "LOAN_OPS")));
        seedShipped("NOTIFICATION_ROUTE", "CAD_LIMIT_RELEASE_RETRY", null,
                map("roles", List.of("CAD_OPS", "LOAN_OPS", "CREDIT_OFFICER")));

        // ---- Facility master (classification / type / category) ----
        seedShipped("FACILITY_MASTER", "TERM_LOAN", null, map("classification", "FUND_BASED", "type", "NON_REVOLVING", "category", "LONG_TERM"));
        seedShipped("FACILITY_MASTER", "WORKING_CAPITAL", null, map("classification", "FUND_BASED", "type", "REVOLVING", "category", "SHORT_TERM"));
        seedShipped("FACILITY_MASTER", "CASH_CREDIT", null, map("classification", "FUND_BASED", "type", "REVOLVING", "category", "SHORT_TERM"));
        seedShipped("FACILITY_MASTER", "LETTER_OF_CREDIT", null, map("classification", "NON_FUND_BASED", "type", "REVOLVING", "category", "SHORT_TERM"));
        seedShipped("FACILITY_MASTER", "BANK_GUARANTEE", null, map("classification", "NON_FUND_BASED", "type", "NON_REVOLVING", "category", "LONG_TERM"));
        // The CODE_VALUE FACILITY_TYPE list offers nine types; these four had no FACILITY_MASTER
        // record, so every consumer that resolves fund/non-fund by facility type classified them
        // UNKNOWN — including the drawing-power basis and the limit tree. Classifications here are
        // definitional, not policy: a guarantee and a trade line are contingent (non-funded)
        // obligations, a revolving credit line and a project loan are funded.
        seedShipped("FACILITY_MASTER", "REVOLVING_CREDIT", null, map("classification", "FUND_BASED", "type", "REVOLVING", "category", "SHORT_TERM"));
        seedShipped("FACILITY_MASTER", "PROJECT_LOAN", null, map("classification", "FUND_BASED", "type", "NON_REVOLVING", "category", "LONG_TERM"));
        seedShipped("FACILITY_MASTER", "GUARANTEE", null, map("classification", "NON_FUND_BASED", "type", "NON_REVOLVING", "category", "LONG_TERM"));
        seedShipped("FACILITY_MASTER", "TRADE_LINE", null, map("classification", "NON_FUND_BASED", "type", "REVOLVING", "category", "SHORT_TERM"));
        // Product names that appear as a facility/sublimit type in practice but are absent from the
        // CODE_VALUE FACILITY_TYPE list. Without these, a limit node or exposure carrying them
        // classifies UNKNOWN. Both are funded: bill discounting purchases receivables, and
        // PROJECT_FINANCE is a synonym for PROJECT_LOAN (the duplication is a naming inconsistency
        // worth collapsing separately — classifying both is strictly better than leaving one blind).
        seedShipped("FACILITY_MASTER", "BILL_DISCOUNTING", null, map("classification", "FUND_BASED", "type", "REVOLVING", "category", "SHORT_TERM"));
        seedShipped("FACILITY_MASTER", "PROJECT_FINANCE", null, map("classification", "FUND_BASED", "type", "NON_REVOLVING", "category", "LONG_TERM"));
        // R9-A — the last three names that sat in a facilityType position with no classification.
        // OVERDRAFT is a CANONICAL product here, deliberately NOT an alias of CASH_CREDIT: their CP
        // templates differ substantively (OD: lien on the counter-security; CC: hypothecation of
        // current assets + the monthly stock-statement obligation that drives drawing power) and
        // FTP_CURVE gives OD a 6-month DEMAND behavioural life against WC/CC's 12-month REVOLVING
        // one, so collapsing them would erase either the drawing-power mechanics or a pricing
        // input. The triple below is definitional (an OD is a funded, revolving, short-term line)
        // and is the same payload e2e_smoke's maker-checker fixture submits for this key.
        seedShipped("FACILITY_MASTER", "OVERDRAFT", null, map("classification", "FUND_BASED", "type", "REVOLVING", "category", "SHORT_TERM"));
        // LC / BG are DECLARED ALIASES of LETTER_OF_CREDIT / BANK_GUARANTEE (see
        // FacilityTypeRegistry), but they still need a row: CP_MASTER and FTP_CURVE.behavioural key
        // these short names, and the consumers that resolve fund/non-fund (limit-service,
        // portfolio drawing power) read FACILITY_MASTER by exact record key and cannot see an alias
        // map — so without a row a facility typed "LC" classifies UNKNOWN. Each carries its
        // canonical target's EXACT triple, which is what makes them pure synonyms: collapsing an
        // alias onto its canonical form can never move a figure.
        seedShipped("FACILITY_MASTER", "LC", null, map("classification", "NON_FUND_BASED", "type", "REVOLVING", "category", "SHORT_TERM"));
        seedShipped("FACILITY_MASTER", "BG", null, map("classification", "NON_FUND_BASED", "type", "NON_REVOLVING", "category", "LONG_TERM"));
        // Theme T — the three Islamic-finance contracts (helix-common IslamicContract). Each is FUNDED by
        // definition (the bank buys / owns / invests in the asset), which IslamicFacilityMasterValidator holds
        // every later edit to. The type / category are ILLUSTRATIVE: a Murabaha is typically a short deferred
        // sale, an Ijara and a Musharaka longer-term; a bank restates them through maker-checker.
        seedShipped("FACILITY_MASTER", "MURABAHA", null, map("classification", "FUND_BASED", "type", "NON_REVOLVING", "category", "SHORT_TERM", "illustrative", true));
        seedShipped("FACILITY_MASTER", "IJARA", null, map("classification", "FUND_BASED", "type", "NON_REVOLVING", "category", "LONG_TERM", "illustrative", true));
        seedShipped("FACILITY_MASTER", "MUSHARAKA", null, map("classification", "FUND_BASED", "type", "NON_REVOLVING", "category", "LONG_TERM", "illustrative", true));

        // ---- FACILITY_TYPE_REGISTRY — the ONE canonical facility-type vocabulary ----
        // Facility types ran under three incompatible vocabularies (the offered CODE_VALUE list,
        // product names that only appear in data, and eight CAM_* memo-FORMAT identifiers), and
        // each one shipped its own defect before anyone saw they were the same defect. This record
        // is the authoritative list: which codes are canonical, which are aliases that collapse
        // onto them, and which values are explicitly NOT facility types. It is config, so a bank
        // can add its own product names through maker-checker; FacilityTypeRegistry joins it to
        // FACILITY_MASTER / CP_MASTER / CODE_VALUE and reports the reconciliation at
        // GET /api/facility-types (and in the boot log). The payload IS the resolver's built-in
        // fallback constant, so a fresh install and an upgraded deployment cannot disagree.
        seedShipped(FacilityTypeRegistry.MASTER_TYPE, FacilityTypeRegistry.RECORD_KEY, null,
                FacilityTypeRegistry.SHIPPED_PAYLOAD);

        // ---- Collateral master (hierarchy + valuation + risk weight) ----
        seedShipped("COLLATERAL_MASTER", "CASH", null, hier("TANGIBLE", "FINANCIAL", "MARKETABLE_SECURITIES", "CASH_DEPOSIT", 0.0, "MARK_TO_MARKET"));
        seedShipped("COLLATERAL_MASTER", "GOVT_SECURITIES", null, hier("TANGIBLE", "FINANCIAL", "MARKETABLE_SECURITIES", "BOND", 0.02, "MARK_TO_MARKET"));
        seedShipped("COLLATERAL_MASTER", "EQUITY_LISTED", null, hier("TANGIBLE", "FINANCIAL", "MARKETABLE_SECURITIES", "SHARES", 0.25, "MARK_TO_MARKET"));
        seedShipped("COLLATERAL_MASTER", "PROPERTY", null, hier("TANGIBLE", "NON_FINANCIAL", "IMMOVABLE_FIXED_ASSET", "COMMERCIAL_BUILDING", 0.40, "VALUATION_REPORT"));
        seedShipped("COLLATERAL_MASTER", "RECEIVABLES", null, hier("TANGIBLE", "NON_FINANCIAL", "CURRENT_ASSET", "TRADE_RECEIVABLES", 0.50, "BOOK_VALUE"));

        // ---- Covenant library (category + standard definition) ----
        seedShipped("COVENANT_LIBRARY", "DSCR", null, map("category", "FINANCIAL", "operator", ">=", "defaultThreshold", 1.25, "definition", "Debt service coverage ratio"));
        seedShipped("COVENANT_LIBRARY", "NET_LEVERAGE", null, map("category", "FINANCIAL", "operator", "<=", "defaultThreshold", 3.5, "definition", "Net debt / EBITDA"));
        seedShipped("COVENANT_LIBRARY", "CURRENT_RATIO", null, map("category", "FINANCIAL", "operator", ">=", "defaultThreshold", 1.1, "definition", "Current assets / current liabilities"));
        seedShipped("COVENANT_LIBRARY", "AUDITED_FS_SUBMISSION", null, map("category", "INFORMATION", "operator", "BY_DATE", "definition", "Submit audited financials within 180 days of FYE"));
        seedShipped("COVENANT_LIBRARY", "NEGATIVE_PLEDGE", null, map("category", "NEGATIVE", "definition", "No further charge on assets without lender consent"));
        seedShipped("COVENANT_LIBRARY", "INTEREST_COVERAGE", null, map("category", "INFORMATION", "operator", ">=", "defaultThreshold", 2.0, "definition", "EBITDA / interest expense"));

        // ---- Agencies ----
        seedShipped("VALUATION_AGENCY", "ARGUS_VALUERS", null, map("name", "Argus Valuers LLP", "empanelled", true));
        seedShipped("CHARGE_AGENCY", "MCA_ROC", "IN-RBI", map("name", "MCA / Registrar of Companies", "country", "IN"));
        seedShipped("CHARGE_AGENCY", "EIRC", "AE-CBUAE", map("name", "Emirates Integrated Registries", "country", "AE"));
        // An agency's PUBLISHED scale, and it must be the agency's real notation — these are the
        // same keys ExternalRatingEquivalenceSeeder maps to internal grades. They were previously
        // seven un-notched buckets per agency while the equivalence master shipped the full 22-value
        // +/- ladder, so the two governed masters stated the same agency's scale differently: a
        // MODEL_DEFINITION mapping an internal grade to S&P "AA+" was refused by
        // ModelDefinitionValidator as "not on SP's published scale" on the same day
        // counterparty-service ingested, mapped and fed an "AA+" rating. FITCH had no record at all,
        // although the equivalence master ships a complete one. Keep the two in step when either
        // moves — the validator reads THIS record, the ECRA path reads the other.
        List<String> plusMinus = List.of("AAA", "AA+", "AA", "AA-", "A+", "A", "A-",
                "BBB+", "BBB", "BBB-", "BB+", "BB", "BB-", "B+", "B", "B-",
                "CCC+", "CCC", "CCC-", "CC", "C", "D");
        seedShipped("EXTERNAL_RATING_AGENCY", "SP", null, map("name", "S&P Global", "scale", plusMinus));
        seedShipped("EXTERNAL_RATING_AGENCY", "FITCH", null, map("name", "Fitch Ratings", "scale", plusMinus));
        seedShipped("EXTERNAL_RATING_AGENCY", "MOODYS", null, map("name", "Moody's", "scale",
                List.of("Aaa", "Aa1", "Aa2", "Aa3", "A1", "A2", "A3", "Baa1", "Baa2", "Baa3",
                        "Ba1", "Ba2", "Ba3", "B1", "B2", "B3", "Caa1", "Caa2", "Caa3", "Ca", "C")));
        // NOTE (unfixed, deliberately): the EXTERNAL_RATING_POLICY agencyPriority names CRISIL and
        // ICRA, which have neither an agency record here nor an equivalence record. Seeding them
        // would mean inventing two agencies' rating scales, so they are left absent and named here.

        // ---- RAROC masters ----
        seedShipped("RAROC_PD_TERM_STRUCTURE", "default", null, map("AAA", 0.0003, "AA", 0.0005, "A", 0.0010, "BBB", 0.0030, "BB", 0.0100, "B", 0.0350, "CCC", 0.1200));
        seedShipped("RAROC_CCF", "default", null, map("undrawn_commitment", 0.40, "trade_contingent", 0.20, "direct_credit_substitute", 1.00));
        seedShipped("RAROC_OPERATING_COST", "MID_CORPORATE", null, map("rate", 0.010));
        seedShipped("RAROC_LIQUIDITY_PREMIUM", "default", null, map("rate", 0.0025));
        seedShipped("RAROC_FTP", "default", null, map("rate", 0.075));
        seedShipped("RAROC_BENCHMARK", "MIBOR", "IN-RBI", map("rate", 0.069));
        seedShipped("RAROC_BENCHMARK", "EIBOR", "AE-CBUAE", map("rate", 0.045));

        // ---- EWS trigger master (threshold + criticality) ----
        seedShipped("EWS_TRIGGER", "DPD", null, map("enabled", true, "thresholds", map("red", ">=90", "amber", ">=30", "green", "<30"), "criticality", "HIGH", "nature", "REAL_TIME"));
        seedShipped("EWS_TRIGGER", "NET_LEVERAGE", null, map("enabled", true, "thresholds", map("red", ">4.0", "amber", ">4.0", "green", "<=4.0"), "criticality", "MEDIUM", "nature", "LAGGING"));
        seedShipped("EWS_TRIGGER", "DSCR", null, map("enabled", true, "thresholds", map("red", "<1.1", "amber", "<1.1", "green", ">=1.1"), "criticality", "HIGH", "nature", "LAGGING"));

        // ---- Industry benchmark master ----
        seedShipped("INDUSTRY_BENCHMARK", "MANUFACTURING", null, map("ebitdaMargin", 0.15, "netLeverage", 3.0, "currentRatio", 1.3, "interestCoverage", 3.0));
        seedShipped("INDUSTRY_BENCHMARK", "INFRASTRUCTURE", null, map("ebitdaMargin", 0.25, "netLeverage", 5.0, "currentRatio", 1.1, "dscr", 1.3));

        // ---- CAD / documentation masters ----
        seedShipped("CHECKLIST_MASTER", "CORP_TERM_LOAN_SECURED", null, map("items", List.of("Sanction letter", "Facility agreement", "Mortgage deed", "Board resolution", "Insurance assignment")));
        // CAD checklist BY PRODUCT × SECURITY (decision-service CadService.resolveChecklist). Keys are
        // '<FACILITY_TYPE>:<SECURITY_TYPE>', '<FACILITY_TYPE>:*' or '*:<SECURITY_TYPE>' — most specific
        // wins, the facility type resolved LITERAL_THEN_CANONICAL (FACILITY_MASTER keys above), the
        // security type the deal's collateral type, 'NONE' when the facility has no collateral at all.
        // No key carries the substring 'SECURED': CORP_TERM_LOAN_SECURED stays the LEGACY record the
        // resolver names exactly, and e2e_cam_packs_* pin it as the only 'SECURED' key. The content is
        // ILLUSTRATIVE (a bank authors its own documentation standard through maker-checker); CAD_BASE
        // carries the product-agnostic documents every case starts with, so no resolution can open an
        // empty case.
        seedShipped("CHECKLIST_MASTER", "CAD_BASE", null, map(
                "items", List.of("Sanction letter", "Facility agreement", "Board resolution"),
                "description", "Product-agnostic base documents carried by every CAD case, before any"
                        + " product x security items"));
        seedShipped("CHECKLIST_MASTER", "TERM_LOAN:PROPERTY", null, map(
                "items", List.of("Mortgage / MOE deed (memorandum of deposit of title deeds)",
                        "Title search report and legal opinion on title",
                        "Valuation report on the mortgaged property",
                        "CERSAI registration of the mortgage",
                        "Insurance assignment (bank noted as loss payee)"),
                "facilityTypes", List.of("TERM_LOAN"), "securityTypes", List.of("PROPERTY"),
                "illustrative", true));
        for (String wcType : List.of("WORKING_CAPITAL", "CASH_CREDIT")) {
            seedShipped("CHECKLIST_MASTER", wcType + ":RECEIVABLES", null, map(
                    "items", List.of("Deed of hypothecation over receivables / book debts",
                            "Stock and book-debt statement (drawing-power basis)",
                            "ROC charge filing (Form CHG-1)"),
                    "facilityTypes", List.of(wcType), "securityTypes", List.of("RECEIVABLES"),
                    "illustrative", true));
        }
        seedShipped("CHECKLIST_MASTER", "*:CASH", null, map(
                "items", List.of("Lien letter on the deposit (lien marked in the bank's favour)"),
                "facilityTypes", List.of("*"), "securityTypes", List.of("CASH"),
                "illustrative", true));
        seedShipped("CHECKLIST_MASTER", "*:NONE", null, map(
                "items", List.of(),
                "facilityTypes", List.of("*"), "securityTypes", List.of("NONE"),
                "description", "No collateral: no security documents — the case carries the CAD_BASE"
                        + " documents only",
                "illustrative", true));
        for (String nfType : List.of("BANK_GUARANTEE", "LETTER_OF_CREDIT")) {
            seedShipped("CHECKLIST_MASTER", nfType + ":*", null, map(
                    "items", List.of("Counter-indemnity from the applicant"),
                    "facilityTypes", List.of(nfType), "securityTypes", List.of("*"),
                    "illustrative", true));
        }
        // DOC_TEMPLATE_MASTER — the existing clause keys + order are preserved; richer clause keys
        // are APPENDED (each has a render case in DocGenService.renderTemplateClause). Existing
        // e2e assertions (len>=5, membership of approved_facilities / conditions_precedent) hold.
        seedShipped("DOC_TEMPLATE_MASTER", "FACILITY_AGREEMENT", null, map("format", "DOCX", "clauses", List.of(
                "definitions", "facility", "interest", "covenants", "events_of_default",
                "drawdown", "default_interest", "security_and_perfection", "financial_covenants",
                "information_covenants", "prepayment", "fees_and_charges", "cross_default",
                "representations", "governing_law_jurisdiction")));
        seedShipped("DOC_TEMPLATE_MASTER", "SANCTION_LETTER", null, map("format", "PDF", "clauses", List.of(
                "sanction_summary", "approved_facilities", "pricing_terms", "conditions_precedent",
                "conditions_general", "validity", "acceptance",
                "security_summary", "covenants_summary", "insurance_summary", "fees_summary")));
        // ---- TNC_MASTER — REGISTERED_MORTGAGE kept intact (byte-identical); the canonical clause
        // library is APPENDED below. Every new record carries `text` (== body) so the existing
        // DocGenService add-clause / list-clause paths are unchanged, plus {title, body, appliesTo}.
        seedShipped("TNC_MASTER", "REGISTERED_MORTGAGE", null, map("text", "Borrower to maintain valid insurance on the mortgaged property assigned to the bank.", "appliesTo", "PROPERTY"));
        seedTncLibrary();

        // ---- CP_MASTER — pre-disbursement Conditions Precedent templates per facility type ----
        // The pre-disbursement gate (decision-service) seeds an application's CP register
        // from this master at sanction-time. Jurisdiction-specific keys layer on top:
        // a "TERM_LOAN:IN-RBI" key wins over the plain "TERM_LOAN" default.
        seedShipped("CP_MASTER", "TERM_LOAN", null, map("items", List.of(
                map("code", "CP-FA",      "title", "Executed facility agreement",      "mandatory", true,  "description", "Original facility agreement executed by all parties and held in safe custody."),
                map("code", "CP-BR",      "title", "Board resolution",                 "mandatory", true,  "description", "Borrower board / shareholder resolution authorising the borrowing."),
                map("code", "CP-SEC",     "title", "Security perfection",              "mandatory", true,  "description", "All collateral charges registered with the regulator (ROC/CERSAI) and on-record."),
                map("code", "CP-INS",     "title", "Insurance assignment",             "mandatory", true,  "description", "Valid insurance on charged assets with the bank named as loss-payee."),
                map("code", "CP-VAL",     "title", "Independent valuation within 90 days", "mandatory", true,  "description", "Empanelled valuer report not older than 90 days, at sanction value or better."),
                map("code", "CP-MAC",     "title", "No material adverse change",       "mandatory", true,  "description", "RM confirmation that no MAC has occurred since the sanction date."),
                map("code", "CP-KYC",     "title", "KYC re-verified",                  "mandatory", false, "description", "KYC refreshed within INACTIVITY_THRESHOLD if the relationship was dormant."))));
        seedShipped("CP_MASTER", "WORKING_CAPITAL", null, map("items", List.of(
                map("code", "CP-FA",      "title", "Executed facility agreement",      "mandatory", true),
                map("code", "CP-DPN",     "title", "Demand promissory note",           "mandatory", true,  "description", "Borrower-executed DPN held on file."),
                map("code", "CP-SEC",     "title", "Hypothecation of current assets",  "mandatory", true,  "description", "Charge over book debts + inventory perfected."),
                map("code", "CP-STK",     "title", "Stock statement template signed",  "mandatory", true,  "description", "Borrower acknowledges monthly stock/debtor statement obligation."),
                map("code", "CP-MAC",     "title", "No material adverse change",       "mandatory", true))));
        seedShipped("CP_MASTER", "OVERDRAFT", null, map("items", List.of(
                map("code", "CP-FA",      "title", "Executed OD agreement",            "mandatory", true),
                map("code", "CP-SEC",     "title", "Lien on FD / counter-security",    "mandatory", true,  "description", "Lien marked on the counter-security (FD/cash margin) before account is enabled for drawing."),
                map("code", "CP-MAC",     "title", "No material adverse change",       "mandatory", true))));
        seedShipped("CP_MASTER", "BG", null, map("items", List.of(
                map("code", "CP-CG",      "title", "Counter-guarantee + indemnity",    "mandatory", true,  "description", "Borrower counter-guarantee + indemnity executed before issuance."),
                map("code", "CP-MAR",     "title", "Cash margin lodged",               "mandatory", true,  "description", "Cash margin per sanction terms lodged in lien-marked account."),
                map("code", "CP-DRAFT",   "title", "BG draft text approved",           "mandatory", true,  "description", "Beneficiary BG text reviewed and approved by Legal."))));
        seedShipped("CP_MASTER", "LC", null, map("items", List.of(
                map("code", "CP-AGR",     "title", "Executed LC agreement",            "mandatory", true),
                map("code", "CP-MAR",     "title", "LC margin lodged",                 "mandatory", true),
                map("code", "CP-TRADE",   "title", "Underlying trade documents",       "mandatory", true,  "description", "Proforma invoice / contract / import licence on record."),
                map("code", "CP-MAC",     "title", "No material adverse change",       "mandatory", true))));
        seedShipped("CP_MASTER", "PROJECT_FINANCE", null, map("items", List.of(
                map("code", "CP-CTA",     "title", "Common Terms Agreement executed",  "mandatory", true),
                map("code", "CP-IA",      "title", "Intercreditor / inter-se",         "mandatory", true,  "description", "Inter-creditor / inter-se agreement signed by every lender in the consortium."),
                map("code", "CP-EQ",      "title", "Sponsor equity tied up",           "mandatory", true,  "description", "Sponsor equity contribution evidenced (bank statement / share allotment)."),
                map("code", "CP-PERMITS", "title", "All required statutory permits",   "mandatory", true,  "description", "Environmental, land, regulatory approvals on file."),
                map("code", "CP-DSRA",    "title", "DSRA / TRA funded",                "mandatory", true,  "description", "Debt-service reserve / trust-and-retention account funded per facility doc."),
                map("code", "CP-MILES",   "title", "Milestone certification",          "mandatory", true,  "description", "LIE / lender's engineer certifies the milestone for the tranche being drawn."),
                map("code", "CP-INS",     "title", "Construction & operating insurance", "mandatory", true,  "description", "CAR/EAR + operating insurance with lender as loss-payee."))));

        // CP_MASTER keyed by the facility types the platform actually OFFERS.
        // ConditionPrecedentService.pickPack matches recordKey to the deal's facilityType exactly,
        // and CP_MASTER previously carried "LC" / "BG" / "OVERDRAFT" / "PROJECT_FINANCE" — names
        // absent from the CODE_VALUE FACILITY_TYPE list. Seven of the nine offered types therefore
        // resolved NO template and seeded ZERO conditions. That used to clear the pre-disbursement
        // gate outright (canDrawdown = mandatoryOpen == 0 is trivially true on an empty register);
        // the gate now fails closed, which is correct but leaves those facilities unable to draw at
        // all until a template exists. These records close that. The legacy keys are left in place
        // so a deployment already referencing them is unaffected.
        seedShipped("CP_MASTER", "LETTER_OF_CREDIT", null, map("items", List.of(
                map("code", "CP-AGR",     "title", "Executed LC agreement",            "mandatory", true),
                map("code", "CP-MAR",     "title", "LC margin lodged",                 "mandatory", true),
                map("code", "CP-TRADE",   "title", "Underlying trade documents",       "mandatory", true,  "description", "Proforma invoice / contract / import licence on record."),
                map("code", "CP-MAC",     "title", "No material adverse change",       "mandatory", true))));
        seedShipped("CP_MASTER", "BANK_GUARANTEE", null, map("items", List.of(
                map("code", "CP-CG",      "title", "Counter-guarantee + indemnity",    "mandatory", true,  "description", "Borrower counter-guarantee + indemnity executed before issuance."),
                map("code", "CP-MAR",     "title", "Cash margin lodged",               "mandatory", true,  "description", "Cash margin per sanction terms lodged in lien-marked account."),
                map("code", "CP-DRAFT",   "title", "BG draft text approved",           "mandatory", true,  "description", "Beneficiary BG text reviewed and approved by Legal."))));
        seedShipped("CP_MASTER", "GUARANTEE", null, map("items", List.of(
                map("code", "CP-CG",      "title", "Counter-guarantee + indemnity",    "mandatory", true),
                map("code", "CP-MAR",     "title", "Cash margin lodged",               "mandatory", true),
                map("code", "CP-DRAFT",   "title", "Guarantee text approved by Legal", "mandatory", true))));
        seedShipped("CP_MASTER", "TRADE_LINE", null, map("items", List.of(
                map("code", "CP-AGR",     "title", "Executed trade-finance agreement", "mandatory", true),
                map("code", "CP-TRADE",   "title", "Underlying trade documents",       "mandatory", true,  "description", "Invoice / bill of lading / contract evidencing the underlying trade."),
                map("code", "CP-MAR",     "title", "Margin lodged per sanction",       "mandatory", true),
                map("code", "CP-MAC",     "title", "No material adverse change",       "mandatory", true))));
        seedShipped("CP_MASTER", "CASH_CREDIT", null, map("items", List.of(
                map("code", "CP-FA",      "title", "Executed cash-credit agreement",   "mandatory", true),
                map("code", "CP-SEC",     "title", "Hypothecation of current assets",  "mandatory", true,  "description", "Charge over book debts + inventory perfected before the account is enabled for drawing."),
                map("code", "CP-STK",     "title", "Stock statement template signed",  "mandatory", true,  "description", "Borrower acknowledges the monthly stock/debtor statement obligation."),
                map("code", "CP-MAC",     "title", "No material adverse change",       "mandatory", true))));
        seedShipped("CP_MASTER", "REVOLVING_CREDIT", null, map("items", List.of(
                map("code", "CP-FA",      "title", "Executed facility agreement",      "mandatory", true),
                map("code", "CP-DPN",     "title", "Demand promissory note",           "mandatory", true),
                map("code", "CP-MAC",     "title", "No material adverse change",       "mandatory", true))));
        seedShipped("CP_MASTER", "PROJECT_LOAN", null, map("items", List.of(
                map("code", "CP-CTA",     "title", "Common Terms Agreement executed",  "mandatory", true),
                map("code", "CP-EQ",      "title", "Sponsor equity tied up",           "mandatory", true,  "description", "Sponsor equity contribution evidenced (bank statement / share allotment)."),
                map("code", "CP-PERMITS", "title", "All required statutory permits",   "mandatory", true,  "description", "Environmental, land and regulatory approvals on file."),
                map("code", "CP-DSRA",    "title", "DSRA / TRA funded",                "mandatory", true),
                map("code", "CP-MILES",   "title", "Milestone certification",          "mandatory", true,  "description", "Lender's engineer certifies the milestone for the tranche being drawn."))));
        // R9-A — BILL_DISCOUNTING was the one canonical facility type with NO CP template. It is a
        // real product (a WC sublimit uses it, and FACILITY_MASTER classifies it), so a facility of
        // that type seeded ZERO conditions precedent — and now that the gate fails closed on an
        // empty register, such a facility could never be drawn at all. The conditions are the
        // definitional ones for discounting receivables.
        seedShipped("CP_MASTER", "BILL_DISCOUNTING", null, map("items", List.of(
                map("code", "CP-FA",      "title", "Executed bill-discounting agreement", "mandatory", true),
                map("code", "CP-TRADE",   "title", "Accepted bills / invoices on record", "mandatory", true,  "description", "Drawee-accepted bills or invoices with proof of dispatch, evidencing the underlying trade."),
                map("code", "CP-ASSGN",   "title", "Assignment of receivables",           "mandatory", true,  "description", "Charge / assignment over the discounted receivables perfected in the bank's favour."),
                map("code", "CP-DRAWEE",  "title", "Drawee-wise sub-limits recorded",     "mandatory", true,  "description", "Per-drawee concentration sub-limits recorded before the first discounting."),
                map("code", "CP-MAC",     "title", "No material adverse change",          "mandatory", true))));
        // Theme T — ILLUSTRATIVE conditions precedent for the three Islamic contracts, so each canonical type has
        // a usable template (the pre-disbursement gate fails closed on an empty register). The bank's Sharia and
        // documentation policy supplies the real lists.
        seedShipped("CP_MASTER", "MURABAHA", null, map("illustrative", true, "items", List.of(
                map("code", "CP-MMA",     "title", "Master Murabaha agreement executed",  "mandatory", true),
                map("code", "CP-PROMISE", "title", "Customer's promise to purchase",      "mandatory", true,  "description", "Wa'd to buy the asset from the bank at cost plus the stated profit."),
                map("code", "CP-OWN",     "title", "Bank's title to the asset evidenced", "mandatory", true,  "description", "Purchase / commodity certificate showing the bank owned the asset before the onward sale."),
                map("code", "CP-SHARIA",  "title", "Sharia board approval on file",       "mandatory", true),
                map("code", "CP-MAC",     "title", "No material adverse change",          "mandatory", true))));
        seedShipped("CP_MASTER", "IJARA", null, map("illustrative", true, "items", List.of(
                map("code", "CP-IJA",     "title", "Ijara agreement executed",            "mandatory", true),
                map("code", "CP-OWN",     "title", "Bank's title to the leased asset",    "mandatory", true),
                map("code", "CP-INS",     "title", "Takaful / insurance of the asset",    "mandatory", true,  "description", "Cover arranged by the owner (the bank), as the lessor bears ownership risk."),
                map("code", "CP-SHARIA",  "title", "Sharia board approval on file",       "mandatory", true),
                map("code", "CP-MAC",     "title", "No material adverse change",          "mandatory", true))));
        seedShipped("CP_MASTER", "MUSHARAKA", null, map("illustrative", true, "items", List.of(
                map("code", "CP-MSH",     "title", "Musharaka agreement executed",        "mandatory", true,  "description", "States each partner's capital contribution and the profit-sharing ratio."),
                map("code", "CP-CAPITAL", "title", "Customer's capital contribution",     "mandatory", true),
                map("code", "CP-SHARIA",  "title", "Sharia board approval on file",       "mandatory", true),
                map("code", "CP-MAC",     "title", "No material adverse change",          "mandatory", true))));

        // ---- CP_MASTER jurisdiction overrides ----
        // Layered ON TOP of the default-keyed records above. The ConditionPrecedentService
        // picker prefers a {facilityType}:{jurisdiction} key over the plain default — so
        // when a deal is jurisdiction=IN-RBI on a TERM_LOAN, this overrides the seed.
        // IN-RBI specifics: ROC charge filing (Indian Companies Act §77/78), CERSAI
        // registration (SARFAESI §20A), revenue-stamping, India-specific KYC refresh.
        seedShipped("CP_MASTER", "TERM_LOAN", "IN-RBI", map("items", List.of(
                map("code", "CP-FA",       "title", "Executed facility agreement",     "mandatory", true),
                map("code", "CP-BR",       "title", "Board resolution",                "mandatory", true),
                map("code", "CP-STAMP",    "title", "Revenue stamping per state",      "mandatory", true,  "description", "Facility + security documents stamped per the borrower's state Stamp Act."),
                map("code", "CP-ROC",      "title", "ROC charge filing (Form CHG-1)",  "mandatory", true,  "description", "Charge on company assets filed with Registrar of Companies within 30 days."),
                map("code", "CP-CERSAI",   "title", "CERSAI registration (SARFAESI)",  "mandatory", true,  "description", "Security interest registered on the CERSAI portal under SARFAESI §20A."),
                map("code", "CP-INS",      "title", "Insurance assignment to bank",    "mandatory", true),
                map("code", "CP-VAL",      "title", "Empanelled valuer report ≤90d",   "mandatory", true,  "description", "Valuation by an RBI-empanelled valuer not older than 90 days."),
                map("code", "CP-CIBIL",    "title", "CIBIL refresh + flagging check",  "mandatory", true,  "description", "Fresh CIBIL commercial report; willful-defaulter / SMA flag check."),
                map("code", "CP-MAC",      "title", "No material adverse change",      "mandatory", true))));
        seedShipped("CP_MASTER", "WORKING_CAPITAL", "IN-RBI", map("items", List.of(
                map("code", "CP-FA",       "title", "Executed WC agreement",           "mandatory", true),
                map("code", "CP-DPN",      "title", "Demand promissory note + stamp",  "mandatory", true,  "description", "DPN executed and revenue-stamped per state."),
                map("code", "CP-HYPO",     "title", "Hypothecation of current assets", "mandatory", true,  "description", "Charge on book debts + inventory perfected via ROC + CERSAI."),
                map("code", "CP-DP",       "title", "Drawing-power computation signed","mandatory", true,  "description", "Borrower signs the drawing-power working from latest stock statement."),
                map("code", "CP-MAC",      "title", "No material adverse change",      "mandatory", true))));
        // AE-CBUAE specifics: Emirates ID + UAE mortgage at the Land Department, no Indian
        // CERSAI/ROC; UAE-specific KYC (AECB Al Etihad) + economic-substance.
        seedShipped("CP_MASTER", "TERM_LOAN", "AE-CBUAE", map("items", List.of(
                map("code", "CP-FA",       "title", "Executed facility agreement",     "mandatory", true),
                map("code", "CP-EID",      "title", "Authorised-signatory Emirates ID","mandatory", true,  "description", "Emirates IDs of signing officers + power of attorney on file."),
                map("code", "CP-MOR-LD",   "title", "Mortgage with Land Department",   "mandatory", true,  "description", "Registered mortgage at the relevant emirate's Land Department / Tabu."),
                map("code", "CP-INS",      "title", "Insurance assigned to bank",      "mandatory", true),
                map("code", "CP-VAL",      "title", "RICS-equivalent valuation ≤90d",  "mandatory", true),
                map("code", "CP-AECB",     "title", "Al Etihad bureau report fresh",   "mandatory", true,  "description", "AECB commercial bureau report pulled within 30 days."),
                map("code", "CP-ESR",      "title", "Economic substance compliance",   "mandatory", true,  "description", "ESR notification + report filing evidenced where applicable."),
                map("code", "CP-MAC",      "title", "No material adverse change",      "mandatory", true))));
        seedShipped("CP_MASTER", "WORKING_CAPITAL", "AE-CBUAE", map("items", List.of(
                map("code", "CP-FA",       "title", "Executed WC agreement",           "mandatory", true),
                map("code", "CP-CHQ",      "title", "Security cheques on file",        "mandatory", true,  "description", "Undated security cheques per UAE practice, in line with bank policy."),
                map("code", "CP-CHARGE",   "title", "Charge on receivables (UAE)",     "mandatory", true,  "description", "Movable-collateral pledge registered with the Emirates Movable Collateral Registry."),
                map("code", "CP-AECB",     "title", "Al Etihad bureau report fresh",   "mandatory", true),
                map("code", "CP-MAC",      "title", "No material adverse change",      "mandatory", true))));

        // ---- FTP_CURVE master — funds-transfer-pricing curve per currency ----
        // The pricing path reads this to derive a term-structured, behaviourally-adjusted
        // cost of funds instead of a flat number. recordKey = currency; jurisdiction
        // optional (a jurisdiction-specific curve overrides the default). tenorPoints is
        // the funding curve; behavioural maps each facility type to its behavioural life.
        seedShipped("FTP_CURVE", "INR", null, map(
                "tenorPoints", List.of(
                        map("months", 1, "rate", 0.0625), map("months", 3, "rate", 0.0655),
                        map("months", 12, "rate", 0.0690), map("months", 36, "rate", 0.0730),
                        map("months", 60, "rate", 0.0760), map("months", 120, "rate", 0.0795)),
                "liquidityPremiumBpsPerYear", 2.0,
                "behavioural", map(
                        "TERM_LOAN", map("lifeFactor", 0.6, "type", "AMORTISING"),
                        "PROJECT_FINANCE", map("lifeFactor", 0.7, "type", "AMORTISING"),
                        "WORKING_CAPITAL", map("behaviouralMonths", 12, "type", "REVOLVING"),
                        "OVERDRAFT", map("behaviouralMonths", 6, "type", "DEMAND"),
                        "BG", map("behaviouralMonths", 12, "type", "CONTINGENT"),
                        "LC", map("behaviouralMonths", 6, "type", "CONTINGENT"))));
        seedShipped("FTP_CURVE", "USD", null, map(
                "tenorPoints", List.of(
                        map("months", 1, "rate", 0.0530), map("months", 3, "rate", 0.0545),
                        map("months", 12, "rate", 0.0560), map("months", 36, "rate", 0.0585),
                        map("months", 60, "rate", 0.0605), map("months", 120, "rate", 0.0635)),
                "liquidityPremiumBpsPerYear", 1.5,
                "behavioural", map(
                        "TERM_LOAN", map("lifeFactor", 0.6, "type", "AMORTISING"),
                        "PROJECT_FINANCE", map("lifeFactor", 0.7, "type", "AMORTISING"),
                        "WORKING_CAPITAL", map("behaviouralMonths", 12, "type", "REVOLVING"),
                        "OVERDRAFT", map("behaviouralMonths", 6, "type", "DEMAND"))));
        seedShipped("FTP_CURVE", "AED", null, map(
                "tenorPoints", List.of(
                        map("months", 1, "rate", 0.0540), map("months", 12, "rate", 0.0570),
                        map("months", 36, "rate", 0.0595), map("months", 60, "rate", 0.0615)),
                "liquidityPremiumBpsPerYear", 1.5,
                "behavioural", map(
                        "TERM_LOAN", map("lifeFactor", 0.6, "type", "AMORTISING"),
                        "WORKING_CAPITAL", map("behaviouralMonths", 12, "type", "REVOLVING"))));

        // ---- FX_RATE master — DATED period-end rates for financial-analysis currency ----
        // The historical/dated authority for Level-1 currency normalisation: a borrower's
        // foreign-currency period is restated at the rate AS-AT that period-end, not at
        // today's spot. recordKey = "<CCY>@<asOf>" (ISO date); payload carries the
        // rate to the INR base. limit-service's FxService remains the runtime SPOT table
        // for Level-2 limit math; these dated points are what cross-period analysis reads.
        // Rates are deliberately a touch off today's spot so restatement is observably
        // period-dated rather than current.
        seedFxRate("USD", "2023-03-31", 82.0);
        seedFxRate("USD", "2024-03-31", 83.4);
        seedFxRate("AED", "2023-03-31", 22.3);
        seedFxRate("AED", "2024-03-31", 22.7);
        seedFxRate("EUR", "2023-03-31", 89.0);
        seedFxRate("EUR", "2024-03-31", 90.5);
        seedFxRate("GBP", "2023-03-31", 101.0);
        seedFxRate("GBP", "2024-03-31", 105.5);

        // ---- SYNDICATION_FEE_MASTER — fee schedule for the syndication agency engine ----
        // recordKey 'default'; jurisdiction-overridable. bps applied as: arrangement +
        // underwriting + agency accrue to the lead/agent on the total; participation
        // fee accrues to each lender on its committed share.
        seedShipped("SYNDICATION_FEE_MASTER", "default", null, map(
                "arrangementFeeBps", 75.0, "underwritingFeeBps", 25.0,
                "agencyFeeBps", 10.0, "participationFeeBps", 30.0));

        // ---- AI governance master (default record per capability, jurisdiction=null) ----
        // Default posture: every governed AI capability is ENABLED except the one whose catalogue default is off
        // (AiCapability.defaultEnabled(): retrieval-embedding, U5 lane d). A bank can flip an
        // individual capability off, or layer a per-jurisdiction override on top of
        // the default. The frontend reads /config/api/governance/ai/resolved to render
        // the surface; each AI service consults AiGovernanceClient.enforce(...) before
        // doing AI work, returning 403 forbiddenAutonomy when disabled.
        for (com.helix.common.governance.AiCapability cap : com.helix.common.governance.AiCapability.values()) {
            seedShipped("AI_GOVERNANCE", cap.key(), null,
                    map("enabled", cap.defaultEnabled(), "description", cap.description()));
        }

        // G7 — RBAC governance posture. Default FAIL-CLOSED (REVIEW-ASSESSMENT (i)#6, P0-2a(1)): on
        // a directory cold-start outage a role-gated write is DENIED rather than allowed, because a
        // gate that opens whenever config-service is unreachable is not a gate. A bank that prefers
        // availability flips this to failClosed:false through the governed maker-checker change on
        // this master record — never by code. Absent-only seeding: an installation that already
        // holds this record keeps it, so flipping a live install is that operator act, not a
        // restart. ActorDirectory's cold-start property fallback (helix.rbac.fail-closed-default)
        // defaults to the same fail-closed answer for the window before this record is readable.
        seedShipped("GOVERNANCE_POSTURE", "rbac", null,
                map("failClosed", true,
                        "description", "RBAC directory-outage posture: fail-closed (deny) by default;"
                                + " fail-open only through a governed maker-checker change"));

        // ---- floating-rate benchmarks ----        // currentRate = the rate the next reset boundary will apply. history is for
        // back-testing/audit (decision-service reads from it when the schedule's
        // reset date is in the past).
        seedBenchmark("EBLR", "INR", 0.0870, "Reserve Bank of India External Benchmark Lending Rate");
        seedBenchmark("MCLR_1Y", "INR", 0.0895, "1-year Marginal Cost of Funds Lending Rate");
        seedBenchmark("SOFR_3M", "USD", 0.0530, "3-month Secured Overnight Financing Rate");
        seedBenchmark("EIBOR_3M", "AED", 0.0460, "3-month Emirates Interbank Offered Rate");
        seedBenchmark("EURIBOR_3M", "EUR", 0.0375, "3-month Euro Interbank Offered Rate");

        // ---- CODE_VALUE master — the generic code-value table behind UI dropdowns ----
        // One record per DOMAIN (e.g. GRADE_SCALE, FACILITY_TYPE, COLLATERAL_TYPE, SEGMENT,
        // DOC_KIND, STRUCTURE_TYPE, OVERRIDE_REASON, OVERRIDE_ROLE, DECISION_OUTCOME, ...).
        // Payload: { label, "values": [{code, label, score?, sortOrder?}], "version": n }.
        // Closes the configurability gap: every dropdown reads from here under maker-checker.
        seedCodeValues();

        // ---- MODEL_DEFINITION master — the configurable scoring-model engine ----
        // Replaces the flat QUAL_SCORECARD. A model is selected by (jurisdiction, sector,
        // segment), holds SECTIONS (qualitative AND quantitative) of typed questions
        // (DROPDOWN / INPUT / NUMBER / ITERATIVE) with visibility rules, min/max-answered
        // constraints, master-driven options, and a weighted composite -> band. The model
        // is built / re-weighted in the Model Builder UI under maker-checker.
        seedModels();
        // ---- AUTOSCORING_MAP — which Auto-scoring parameter answers which standalone question ----
        seedAutoscoringMaps();
        // ---- AICAM_MEMO_POLICY — the governed memo-drafting policy (Theme A4, decision-service AiCamMemoService) ----
        // proceedWithGaps=false: a memo is never drafted around missing required documents on its own — the case is
        // NEEDS_INFORMATION with one prompt per document. humanMayProceedWithGaps=true: a named person may proceed
        // with a reason, recorded. A maker-checker edit changes either; an absent record reads as these values.
        seedShipped("AICAM_MEMO_POLICY", "default", null,
                map("proceedWithGaps", false, "humanMayProceedWithGaps", true,
                        "description", "Whether AI CAM drafts around missing required documents (never on its own "
                                + "by default) and whether a named person may choose to, with a reason"));
        // ---- EVAL_ACCEPTANCE — the evaluation harness's acceptance thresholds (Theme C5, docs/EVAL-HARNESS.md) ----
        // ILLUSTRATIVE until the bank's model-risk function sets its own (maker-checker edit). Each threshold applies
        // to the pooled score AND to every stratum (segment, source quality), so a pooled pass cannot hide an unsafe
        // subgroup. Abstention is REPORTED (a safe outcome), never pass / fail. No LLM_PRICE is seeded: a price is the
        // bank's contract, and a call with no governed price reads "Not stated", never 0.
        seedEvalAcceptance("extraction_accuracy", "Extraction accuracy", ">=", 0.98,
                "Labelled fields the first-pass extraction states with the right value, sign, unit and period, over the "
                        + "labelled fields it stated (an abstention is reported apart, a silent miss counts as wrong)");
        seedEvalAcceptance("auto_population", "Spread auto-population", ">=", 0.95,
                "Labelled spread lines the draft spread carries with the right value after the first-pass extraction");
        seedEvalAcceptance("citation_correctness", "Citation correctness", ">=", 0.99,
                "Stated claims whose cited source is the expected one and holds the stated value");
        seedEvalAcceptance("material_claim_coverage", "Material-claim coverage", ">=", 1.0,
                "Material expected claims the output states with a citation");
        seedEvalAcceptance("unsupported_claim_rate", "Unsupported-claim rate", "<", 0.02,
                "Figures the output states that no source it cites and no expected claim supports, over figures stated");
        seedEvalAcceptance("numeric_consistency", "Numeric consistency", ">=", 1.0,
                "Stated figures equal to the figure of record re-read from its owning service");
        seedEvalAcceptance("policy_outcome_accuracy", "Policy / authority outcomes", ">=", 1.0,
                "Routing previews whose authority, committee mode and quorum match the expected outcome, including "
                        + "just-below / equal / just-above threshold cases and group aggregation");
        seedEvalAcceptance("abstention_rate", "Abstention (safe outcome)", "REPORT", null,
                "Labelled fields and claims the output abstained on — reported apart as a safe outcome, never a pass "
                        + "or a fail");
        // ---- DOCUMENT_VALIDITY_RULE — the document gap report's governed rules (E1, helix-common ValidityRules) ----
        // One record per document kind (valuation report max age, insurance expiry, sanction-letter validity), seeded
        // byte-identical to the built-in defaults every service falls back to (labelled BUILT_IN_DEFAULT) when this
        // master cannot be read. A maker-checker edit changes the max age / validity days / labels the check reads.
        for (Map.Entry<String, Map<String, Object>> rule
                : com.helix.common.dms.integrity.ValidityRules.defaults().entrySet()) {
            seedShipped(com.helix.common.dms.integrity.ValidityRules.MASTER_TYPE, rule.getKey(), null,
                    new java.util.LinkedHashMap<>(rule.getValue()));
        }
        // ---- OPPORTUNITY_SCORING — the RM book's next-best-action scoring policy (F4, helix-common
        // OpportunityScoringPolicy): factor weights and thresholds, score bands, and whether supplier / customer leads
        // from value-chain data may be proposed at all (OFF as shipped). Seeded byte-identical to the built-in default
        // decision-service falls back to (labelled BUILT_IN_DEFAULT) when this master cannot be read.
        seedShipped(com.helix.common.policy.OpportunityScoringPolicy.MASTER_TYPE,
                com.helix.common.policy.OpportunityScoringPolicy.RECORD_KEY, null,
                com.helix.common.policy.OpportunityScoringPolicy.defaults());
        // ---- E3: TRANSLATION_GLOSSARY — the governed financial terms per language pair, applied before and after every
        // machine translation (helix-common TranslationGlossary; origination falls back to the same defaults, labelled
        // BUILT_IN_DEFAULT). ILLUSTRATIVE until a qualified translator and credit policy review them. Changes are
        // maker-checker; nothing a model answers is ever written back into the glossary.
        for (Map.Entry<String, Map<String, Object>> g : com.helix.common.lang.TranslationGlossary.defaults().entrySet()) {
            seedShipped(com.helix.common.lang.TranslationGlossary.MASTER_TYPE, g.getKey(), null,
                    new java.util.LinkedHashMap<>(g.getValue()));
        }
        // ---- G3 (DPDP Act 2023): processing purposes, retention rules per data category, the list-masking policy.
        // CONSENT_RECORD and LEGAL_HOLD are captured by people (maker-checker), never seeded. ILLUSTRATIVE periods and
        // obligations: the bank's legal / compliance function replaces them.
        for (Map.Entry<String, Map<String, Object>> p : com.helix.common.privacy.DataProtectionSeeds.purposes().entrySet()) {
            seedShipped(com.helix.common.privacy.DataProtection.PURPOSE, p.getKey(), null, new java.util.LinkedHashMap<>(p.getValue()));
        }
        for (Map.Entry<String, Map<String, Object>> r : com.helix.common.privacy.DataProtectionSeeds.retentionRules().entrySet()) {
            seedShipped(com.helix.common.privacy.DataProtection.RETENTION, r.getKey(), null, new java.util.LinkedHashMap<>(r.getValue()));
        }
        seedShipped(com.helix.common.privacy.PiiMaskingPolicy.MASTER_TYPE, com.helix.common.privacy.PiiMaskingPolicy.RECORD_KEY,
                null, com.helix.common.privacy.PiiMaskingPolicy.defaults());


        // recordKey = actor name, payload.roles = the roles the actor holds. The
        // ProtectedAction catalogue (helix-common) maps each money-movement action to
        // its permitted roles; ActorDirectory enforces at the head of the transition.
        // Role grants flow maker -> checker like every other master change.
        seedActor("rm.user", "Relationship Manager", "RM");
        seedActor("analyst.user", "Credit Analyst", "ANALYST");
        seedActor("credit.ops", "Credit Operations", "CREDIT_OPS");
        seedActor("credit.officer", "Credit Officer", "CREDIT_OFFICER");
        seedActor("credit.committee", "Credit Committee", "CREDIT_COMMITTEE");
        seedActor("compliance.officer", "Compliance Officer", "COMPLIANCE");
        seedActor("portfolio.manager", "Portfolio Manager", "PORTFOLIO");
        seedActor("rm.head", "Relationship Head", "RM_HEAD");
        seedActor("cro", "Chief Risk Officer", "CRO", "CREDIT_COMMITTEE", "BOARD_COMMITTEE");
        seedActor("treasury.ops", "Treasury Operations", "TREASURY_OPS");
        seedActor("finance.ops", "Finance Operations", "TREASURY_OPS");
        seedActor("ops.checker", "Operations Control", "TREASURY_OPS", "CREDIT_OFFICER");
        seedActor("cad.maker", "Credit Administration", "CAD_OPS");
        seedActor("loan.ops", "Loan Servicing Ops", "LOAN_OPS");
        seedActor("loan.checker", "Loan Servicing Control", "LOAN_OPS");
        seedActor("lie.engineer", "Lender's Independent Engineer", "LIE");
        seedActor("collections.ops", "Collections Officer", "COLLECTIONS_OPS");
        seedActor("collections.head", "Collections Head", "COLLECTIONS_HEAD", "COLLECTIONS_OPS",
                "CREDIT_OFFICER");
        seedActor("legal.counsel", "Legal Counsel", "LEGAL");
        // G3: the data-protection officer (maker of data-subject requests and retention sweeps) and a second DPO who
        // approves execution (maker != checker).
        seedActor("dpo.officer", "Data Protection Officer", "DATA_PROTECTION_OFFICER");
        seedActor("dpo.checker", "Data Protection Officer (checker)", "DATA_PROTECTION_OFFICER");
        // Rule-pack sign-off (REVIEW-ASSESSMENT (i)#13): each control is a ProtectedAction —
        // RULEPACK_SIGNOFF_POLICY needs POLICY_APPROVER, RULEPACK_SIGNOFF_MODEL_RISK needs MODEL_RISK —
        // resolved in-process by RulePackSignoffAuthority. The two demo personas:
        seedActor("policy.officer", "Credit Policy Officer", "POLICY_APPROVER");
        seedActor("model.risk.officer", "Model Risk Officer", "MODEL_RISK");
        // The regression's rule-pack signers (e2e_smoke 1b/1c and every suite that authors a pack), so
        // the role gate is exercised rather than bypassed. Test identities, like the bot block below;
        // they must move behind the deployment profile when P0-2c lands (open item).
        seedActor("policy.betty", "Policy Approver (regression)", "POLICY_APPROVER");
        seedActor("modelrisk.carol", "Model Risk Approver (regression)", "MODEL_RISK");
        seedActor("wf.policy", "Workflow Policy Approver (regression)", "POLICY_APPROVER");
        seedActor("wf.modelrisk", "Workflow Model Risk Approver (regression)", "MODEL_RISK");
        // Holds BOTH roles on purpose: e2e_smoke 1b's "the same actor cannot sign both controls" is a real
        // segregation-of-duties test only if the role gate would otherwise have admitted the second
        // signature — so its 403 is provably the dual-control rule, not a missing role.
        seedActor("dual.control", "Dual-control probe (regression)", "POLICY_APPROVER", "MODEL_RISK");
        // Access administration (GovernanceControlAuthority): GOVERNANCE_POSTURE, ACTOR_ROLE, ACTION_ROLE
        // and ASSIGNMENT_POOL decide WHO MAY ACT, so their maker AND checker must each hold ACCESS_ADMIN
        // (maker != checker on top, and nobody is maker or checker of their own ACTOR_ROLE record). These
        // are the existing Configuration Admin / Configuration Checker logins (UserSeeder), which until
        // now held no role at all — the live fail-open flip was approved by two names this master did
        // not hold. Absent-only like every seeded actor: a running install gains them on restart.
        seedActor("config.admin", "Configuration Admin", "ACCESS_ADMIN");
        seedActor("config.checker", "Configuration Checker", "ACCESS_ADMIN");
        // The frontend's default actor — a demo super-user holding every operational
        // role so the UI walkthrough is frictionless. SoD still applies on top: even
        // with every role, the same person cannot be maker AND checker.
        seedActor("demo.user", "Demo Super User",
                "CREDIT_OPS", "CREDIT_OFFICER", "TREASURY_OPS", "LOAN_OPS",
                "CAD_OPS", "CREDIT_COMMITTEE", "BOARD_COMMITTEE", "LIE", "RM",
                "COLLECTIONS_OPS", "COLLECTIONS_HEAD", "LEGAL");

        // Bulk-stress bot identities (e2e_100_obligors) mirror their human peers so the
        // 100-obligor book exercises the same RBAC / DoA gates at scale (G1). credit.officer.bot
        // holds CREDIT_OFFICER (rating-confirm gate) plus CREDIT_COMMITTEE + BOARD_COMMITTEE so
        // it can decide every tier the distributed book routes to.
        seedActor("seed.bot", "Seed Bot", "CREDIT_OPS");
        seedActor("rm.bot", "RM Bot", "RM");
        seedActor("analyst.bot", "Analyst Bot", "ANALYST");
        seedActor("compliance.bot", "Compliance Bot", "COMPLIANCE");
        seedActor("credit.ops.bot", "Credit Ops Bot", "CREDIT_OPS");
        seedActor("credit.officer.bot", "Credit Officer Bot", "CREDIT_OFFICER", "CREDIT_COMMITTEE", "BOARD_COMMITTEE");
        seedActor("portfolio.bot", "Portfolio Bot", "PORTFOLIO");

        // ---- ACTION_ROLE master — admin-configurable action→role catalogue (R3-2B) ----
        // Seeded BYTE-IDENTICAL to the compile-time ProtectedAction enum, so default authorization is
        // unchanged. Editing a record (maker-checker) remaps who-may-perform-an-action as DATA; the enum
        // stays the safe fallback when a record is absent. ActorDirectory.allowedRolesFor() overlays this
        // master over the enum, so "RBAC configuration at admin level" is real without a code change.
        for (com.helix.common.rbac.ProtectedAction pa : com.helix.common.rbac.ProtectedAction.values()) {
            seedShipped("ACTION_ROLE", pa.key(), null,
                    map("roles", new java.util.ArrayList<>(pa.allowedRoles()),
                            "description", "Roles permitted to perform " + pa.key()));
        }

        // ---- ASSIGNMENT_POOL masters — the default deal work-queues (R3-2C hybrid queue) ----
        // Entering a queueKey'd workflow stage mints a WorkItem into that queue's pool; the deal then
        // sits with the owning role/team and moves only on advance or reassignment (it stays globally
        // searchable — the WorkItem is a best-effort mirror that never gates the deal). Members are the
        // seeded persona actors; an absent pool would still create the WorkItem, just OPEN/unassigned.
        seedShipped("ASSIGNMENT_POOL", "origination.queue", null,
                map("members", java.util.List.of("rm.user", "rm.head"),
                        "supervisors", java.util.List.of("rm.head"),
                        "strategy", "ROUND_ROBIN", "slaHours", 8,
                        "description", "Coverage / RM origination queue (first line)"));
        seedShipped("ASSIGNMENT_POOL", "analyst.queue", null,
                map("members", java.util.List.of("analyst.user"),
                        "supervisors", java.util.List.of("credit.ops"),
                        "strategy", "ROUND_ROBIN", "slaHours", 8,
                        "description", "Credit-analyst spreading / confirmation queue"));
        seedShipped("ASSIGNMENT_POOL", "approval.queue", null,
                map("members", java.util.List.of("credit.officer", "credit.committee"),
                        "supervisors", java.util.List.of("cro"),
                        "strategy", "ROUND_ROBIN", "slaHours", 48,
                        "description", "DoA / committee approval queue (second line)"));
        seedShipped("ASSIGNMENT_POOL", "cad.queue", null,
                map("members", java.util.List.of("cad.maker"),
                        "supervisors", java.util.List.of("credit.ops"),
                        "strategy", "ROUND_ROBIN", "slaHours", 24,
                        "description", "Credit-administration documentation queue"));

        // ---- PROPOSAL_FORMAT master — CAM formats that shape the credit-proposal layout ----
        // Appended LAST to minimise merge surface. One record per CAM format keyed by a format code;
        // payload = { label, segment (for defaulting from the deal's segment), sections:[{key,title}] }.
        // Section keys map to the CreditProposalService section builders. STANDARD is the DEFAULT: its
        // sections == the universal proposal layout in the universal order, so a no-format generate is
        // byte-identical to the pre-format proposal. The other formats reorder/subset those keys and
        // add a segment-specific section (dscr_waterfall / rent_roll / scf_program). Codes + segments
        // align with the existing SEGMENT / CAM-format catalogue.
        seedProposalFormats();
        seedScoringApprovalPolicy();
        seedAnnexureTypes();
        seedPeerPricing();
        seedBorrowerProfilePolicies();
        seedLlmConfig();
        seedExternalDataHub();

        if (failures > 0) {
            // Per-record failures are contained (the service still boots) but must not be quiet:
            // each absent record silently degrades a consumer to its built-in fallback.
            log.error("Master seeding finished with {} shipped record(s) NOT seeded — "
                    + "affected consumers will fall back to their built-in defaults", failures);
        }
    }

    // ---------------------------------------------------------------- LLM configuration (R4-G)

    /**
     * LLM_CONFIG master — the admin-editable OVERLAY on the boot {@code helix.llm.*} config
     * (env / {@code config/llm.yml}), consumed by the governed LlmClient in every service. Seeded
     * with an EMPTY payload on purpose: the overlay is a NO-OP until an admin configures a provider
     * on the LLM-configuration screen, so the boot config stays authoritative out of the box (the
     * default {@code provider=none} keeps every capability deterministic, and an operator who wired a
     * real provider via env is NOT silently clobbered back to none by the seed). {@code LlmConfigClient}
     * skips the overlay entirely while the payload is empty. The dedicated masked controller still
     * surfaces sensible field defaults for the screen; the api-key never leaves the server.
     */
    /**
     * D3 / E2. One {@code EXTERNAL_DATA_PROVIDER} per data domain, each a CONTRACT STUB that is NOT approved and NOT
     * connected (blank base URL): no real provider is reachable or licensed from this repository, so nothing shipped
     * can be called until the bank enters its licensed provider (endpoint, host, licence, coverage, quota, unit cost)
     * and a second person approves it — and the host is also on the DATA egress allow-list. The refresh policies
     * and quotas are illustrative. Each domain's fallback order ({@code EXTERNAL_DATA_ROUTING}) names its stub;
     * {@code REPORT_INTEL_POLICY} holds the third-party report variance thresholds (illustrative).
     */
    private void seedExternalDataHub() {
        // Theme U: the governed domain list. The eight D3 domains first, each byte-identical to the former code enum.
        for (com.helix.common.ingest.ExternalData.Domain d : com.helix.common.ingest.ExternalData.Domain.values()) {
            seedShipped(com.helix.common.ingest.ExternalData.DOMAIN_MASTER, d.name(), null,
                    com.helix.common.ingest.ExternalDataDomains.builtInPayload(d));
        }
        seedThemeUDomains();
        Map<String, Integer> refresh = new java.util.LinkedHashMap<>();
        refresh.put("MCA", 90);
        refresh.put("CIBIL", 30);
        refresh.put("CRILC", 30);
        refresh.put("GSTN", 30);
        refresh.put("AA", 30);
        refresh.put("LITIGATION", 30);
        refresh.put("RATING", 90);
        refresh.put("NEWS", 7);
        for (com.helix.common.ingest.ExternalData.Domain d : com.helix.common.ingest.ExternalData.Domain.values()) {
            String code = "STUB_" + d.name();
            Map<String, Object> p = new java.util.LinkedHashMap<>();
            p.put("providerName", "Contract stub — " + d.label() + " (not a licensed provider)");
            p.put("domain", d.name());
            p.put("baseUrl", "");
            p.put("host", "");
            p.put("path", d.defaultPath());
            p.put("licenceReference", "");
            p.put("coverage", "");
            p.put("quota", map("calls", 100, "period", "MONTH"));
            p.put("unitCost", 0.0);
            p.put("currency", "INR");
            p.put("refreshDays", refresh.getOrDefault(d.name(), 30));
            p.put("approved", false);
            p.put("timeoutMs", 5000);
            p.put("contractVersion", "1");
            p.put("illustrative", true);
            p.put("note", "Shipped placeholder for the " + d.label() + " contract (docs/INTEGRATIONS.md §2d). Not "
                    + "connected and not approved: enter the bank's licensed provider and have a second person approve it.");
            seedShipped(com.helix.common.ingest.ExternalData.PROVIDER_MASTER, code, null, p);
            seedShipped(com.helix.common.ingest.ExternalData.ROUTING_MASTER, d.name(), null,
                    map("order", new java.util.ArrayList<>(List.of(code)), "illustrative", true));
        }
        seedShipped("REPORT_INTEL_POLICY", "DEFAULT", null, map(
                "valuationVariancePct", 15.0, "collateralVariancePct", 10.0, "stockVariancePct", 10.0,
                "revenueVariancePct", 20.0, "projectCostVariancePct", 10.0, "illustrative", true));
    }

    /**
     * Theme U. Domains added AS CONFIGURATION (no connector code written for them): a real-time sanctions screening
     * source (lands through the existing screening connector) and the CBB / Bahrain jurisdiction pack's three sources —
     * the commercial registration (CR) register, the credit bureau and the CPR identity (eKYC) check, scoped to BH-CBB,
     * each landing through the governed FACTS mapping. Every domain ships with ONE contract-stub provider that is NOT
     * approved and NOT connected, and a routing record naming it: nothing here can be called until the bank enters its
     * licensed provider and a second person approves it (and its host is on the DATA egress allow-list). The identifier
     * shapes, facts and refresh policies are ILLUSTRATIVE (docs/JURISDICTION-PACK-BH-CBB.md lists what a bank supplies).
     */
    private void seedThemeUDomains() {
        String dm = com.helix.common.ingest.ExternalData.DOMAIN_MASTER;
        Map<String, Object> crId = map("key", "crNumber", "label", "Bahrain commercial registration (CR) number",
                "pattern", "^[0-9]{1,6}(-[0-9]{1,3})?$", "source", "COUNTERPARTY", "field", "registrationNo");
        Map<String, Object> cprId = map("key", "cpr", "label", "Bahrain CPR (personal number)",
                "pattern", "^[0-9]{9}$", "source", "REQUEST");
        seedShipped(dm, "SCREENING_RT", null, themeUDomain("Real-time sanctions and watch-list screening",
                "SANCTIONS_SCREENING", "SCREENING", List.of("legalName"), List.of(), null, null,
                "Real-time screening request: the answer's hits land OPEN through the existing screening connector."));
        seedShipped(dm, "BH_CR_REGISTRY", null, themeUDomain("Bahrain commercial registration (CR) register",
                "CORPORATE_REGISTRY", "FACTS", List.of("crNumber"), List.of(crId), List.of(
                        fact("legalName", "registration.legalName", "TEXT", true, "Registered name"),
                        fact("crStatus", "registration.status", "TEXT", true, "CR status"),
                        fact("registeredOn", "registration.registeredOn", "DATE", false, "Registered on"),
                        fact("expiresOn", "registration.expiresOn", "DATE", false, "CR expiry"),
                        fact("paidUpCapital", "capital.paidUp", "NUMBER", false, "Paid-up capital"),
                        fact("capitalCurrency", "capital.currency", "TEXT", false, "Capital currency")),
                List.of("BH-CBB"), "CBB / Bahrain pack (illustrative): the CR register as configuration."));
        seedShipped(dm, "BH_CREDIT_BUREAU", null, themeUDomain("Bahrain credit bureau report",
                "CREDIT_BUREAU", "FACTS", List.of("crNumber", "cpr"), List.of(crId, cprId), List.of(
                        fact("score", "report.score", "NUMBER", true, "Bureau score"),
                        fact("scoreBand", "report.band", "TEXT", false, "Score band"),
                        fact("enquiriesLast12m", "report.enquiriesLast12m", "NUMBER", false, "Enquiries, last 12 months"),
                        fact("overdueAmount", "report.overdueAmount", "NUMBER", false, "Overdue amount"),
                        fact("overdueCurrency", "report.currency", "TEXT", false, "Overdue currency"),
                        fact("defaultsLast24m", "report.defaultsLast24m", "NUMBER", false, "Defaults, last 24 months")),
                List.of("BH-CBB"), "CBB / Bahrain pack (illustrative): the credit bureau as configuration; a BUREAU scorecard input."));
        seedShipped(dm, "BH_EKYC", null, themeUDomain("Bahrain CPR identity check (eKYC)",
                "IDENTITY_REGISTRY", "FACTS", List.of("cpr"), List.of(cprId), List.of(
                        fact("matchResult", "verification.result", "TEXT", true, "Identity match"),
                        fact("cprStatus", "verification.cprStatus", "TEXT", false, "CPR status"),
                        fact("cardExpiresOn", "verification.cardExpiresOn", "DATE", false, "ID card expiry")),
                List.of("BH-CBB"), "CBB / Bahrain pack (illustrative): a CPR eKYC check as configuration (minimal personal data)."));
        Map<String, Object[]> stubs = new java.util.LinkedHashMap<>();
        stubs.put("SCREENING_RT", new Object[]{"USD", 1});
        stubs.put("BH_CR_REGISTRY", new Object[]{"BHD", 90});
        stubs.put("BH_CREDIT_BUREAU", new Object[]{"BHD", 30});
        stubs.put("BH_EKYC", new Object[]{"BHD", 30});
        for (Map.Entry<String, Object[]> e : stubs.entrySet()) {
            String code = "STUB_" + e.getKey();
            Map<String, Object> p = new java.util.LinkedHashMap<>();
            p.put("providerName", "Contract stub — " + e.getKey() + " (not a licensed provider)");
            p.put("domain", e.getKey());
            p.put("baseUrl", "");
            p.put("host", "");
            p.put("path", "/v1/" + e.getKey().toLowerCase(java.util.Locale.ROOT));
            p.put("licenceReference", "");
            p.put("coverage", "");
            p.put("quota", map("calls", 100, "period", "MONTH"));
            p.put("unitCost", 0.0);
            p.put("currency", e.getValue()[0]);
            p.put("refreshDays", e.getValue()[1]);
            p.put("approved", false);
            p.put("timeoutMs", 5000);
            p.put("contractVersion", "1");
            p.put("illustrative", true);
            p.put("note", "Shipped placeholder (Theme U). Not connected and not approved: enter the bank's licensed "
                    + "provider and have a second person approve it.");
            seedShipped(com.helix.common.ingest.ExternalData.PROVIDER_MASTER, code, null, p);
            seedShipped(com.helix.common.ingest.ExternalData.ROUTING_MASTER, e.getKey(), null,
                    map("order", new java.util.ArrayList<>(List.of(code)), "illustrative", true));
        }
    }

    private static Map<String, Object> themeUDomain(String label, String source, String connector, List<String> identifiers,
                                                    List<Map<String, Object>> types, List<Map<String, Object>> facts,
                                                    List<String> jurisdictions, String note) {
        Map<String, Object> p = new java.util.LinkedHashMap<>();
        p.put("label", label);
        p.put("sourceSystem", source);
        p.put("owner", "COUNTERPARTY");
        p.put("landingConnector", connector);
        p.put("identifiers", new java.util.ArrayList<>(identifiers));
        if (!types.isEmpty()) p.put("identifierTypes", new java.util.ArrayList<>(types));
        p.put("evidence", com.helix.common.ingest.ExternalDataDomains.evidenceRule());
        p.put("freshness", map("servedFromRecord", !"SCREENING".equals(connector)));
        if (facts != null) p.put("facts", new java.util.ArrayList<>(facts));
        if (jurisdictions != null) p.put("jurisdictions", new java.util.ArrayList<>(jurisdictions));
        p.put("illustrative", true);
        p.put("note", note);
        String why = com.helix.common.ingest.ExternalDataDomains.validate("SHIPPED_CHECK", p);
        if (why != null) {
            throw new IllegalStateException("shipped Theme U domain '" + label + "' fails its own payload gate: " + why);
        }
        return p;
    }

    private static Map<String, Object> fact(String key, String path, String type, boolean required, String label) {
        return map("key", key, "path", path, "type", type, "required", required, "label", label);
    }

    private void seedLlmConfig() {
        seedShipped("LLM_CONFIG", "DEFAULT", null, map());
    }

    // ---------------------------------------------------------------- borrower profile policy (R4-D)

    /**
     * BORROWER_PROFILE_POLICY master (R4-E: FIELD-LEVEL) — per tab, a list of field overrides
     * {@code fields:[{key, mandatory, hidden}]}. A field defaults to visible + optional unless the
     * policy lists it; {@code mandatory:true} HARD-GATES CDD sign-off (an incomplete mandatory field
     * → 409), {@code hidden:true} removes the field from the screen. Resolved by counterparty-service
     * per jurisdiction+segment; recordKey precedence {@code "<JUR>:<SEGMENT>"} → {@code "<JUR>"} →
     * {@code "DEFAULT"}. Admin-editable (maker-checker) via the Borrower Profile Policy editor.
     *
     * <p>DEFAULT + AE-CBUAE are seeded fully advisory (no mandatory field). IN-RBI is a
     * curated-minimal hard gate: incorporation date, ownership type and customer risk category must
     * be captured before sign-off — a deliberate, tightenable default, never retroactively blocking
     * more than those three. It is a data-quality gate, never a credit figure.</p>
     */
    private void seedBorrowerProfilePolicies() {
        // FIELD-LEVEL policy: each tab lists field overrides {key, mandatory, hidden}. A field the
        // policy doesn't list defaults to mandatory:false, hidden:false — the screen renders the full
        // known field set and applies these overrides. mandatory:true HARD-GATES CDD sign-off;
        // hidden:true removes the field from the screen. All admin-editable (maker-checker).

        // DEFAULT + AE-CBUAE — advisory (no mandatory field, nothing gated).
        java.util.List<Map<String, Object>> advisory = java.util.List.of(
                tabF("constitution", "Constitution & Registration"),
                tabF("addresses", "Addresses & Contact"),
                tabF("business", "Business Profile"),
                tabF("management", "Management & Governance"),
                tabF("ownership", "Ownership & Group"),
                tabF("banking", "Banking & Credit"),
                tabF("compliance", "Compliance & Regulatory"));
        seedShipped("BORROWER_PROFILE_POLICY", "DEFAULT", null, map(
                "label", "Default borrower-profile policy (advisory)", "jurisdiction", "DEFAULT", "segment", "", "tabs", advisory));
        seedShipped("BORROWER_PROFILE_POLICY", "AE-CBUAE", null, map(
                "label", "UAE (CBUAE) borrower-profile policy (advisory)", "jurisdiction", "AE-CBUAE", "segment", "", "tabs", advisory));

        // IN-RBI — curated-minimal HARD gate: incorporation date + ownership type + customer risk
        // category must be captured before CDD sign-off. Everything else advisory. Tighten per field
        // any time in the admin policy editor.
        seedShipped("BORROWER_PROFILE_POLICY", "IN-RBI", null, map(
                "label", "India (RBI) borrower-profile policy", "jurisdiction", "IN-RBI", "segment", "",
                "tabs", java.util.List.of(
                        tabF("constitution", "Constitution & Registration",
                                field("incorporationDate", true, false), field("ownershipType", true, false)),
                        tabF("addresses", "Addresses & Contact"),
                        tabF("business", "Business Profile"),
                        tabF("management", "Management & Governance"),
                        tabF("ownership", "Ownership & Group"),
                        tabF("banking", "Banking & Credit"),
                        tabF("compliance", "Compliance & Regulatory",
                                field("customerRiskCategory", true, false)))));
    }

    @SafeVarargs
    private final Map<String, Object> tabF(String key, String label, Map<String, Object>... fields) {
        return map("key", key, "label", label, "fields", java.util.List.of(fields));
    }

    private Map<String, Object> field(String key, boolean mandatory, boolean hidden) {
        return map("key", key, "mandatory", mandatory, "hidden", hidden);
    }

    // ---------------------------------------------------------------- peer / benchmark pricing

    /**
     * PEER_PRICING master — the benchmark leg of the dual-approach price. risk-service presents this
     * deterministic market rate ALONGSIDE the RAROC-based price (never blends them silently); the
     * human sees both. recordKey degrades most-specific → broadest:
     * {@code {SEGMENT}:{GRADE}:{PRODUCT}} → {@code {SEGMENT}:{GRADE}} → {@code {SEGMENT}:{PRODUCT}} →
     * {@code {SEGMENT}} → {@code DEFAULT}. Payload carries an {@code allInRateBps} (absolute all-in
     * benchmark rate) or a {@code spreadBps} (over the deal's cost of funds), plus a {@code source}.
     * Purely advisory presentation — no authoritative figure reads this.
     */
    private void seedPeerPricing() {
        // Broadest fallback: a spread over the deal's own cost of funds.
        seedShipped("PEER_PRICING", "DEFAULT", null, map(
                "spreadBps", 250, "source", "Wholesale syndicated-loan survey 2026 (blended)"));
        // Segment-level benchmarks (all-in market rates).
        seedShipped("PEER_PRICING", "MID_CORPORATE", null, map(
                "allInRateBps", 1030, "source", "Mid-corporate primary-loan benchmark 2026"));
        seedShipped("PEER_PRICING", "LARGE_CORPORATE", null, map(
                "allInRateBps", 920, "source", "Large-corporate primary-loan benchmark 2026"));
        seedShipped("PEER_PRICING", "SME", null, map(
                "allInRateBps", 1180, "source", "SME primary-loan benchmark 2026"));
        // Rating-refined mid-corporate benchmarks.
        seedShipped("PEER_PRICING", "MID_CORPORATE:A", null, map(
                "allInRateBps", 965, "source", "Mid-corporate A-grade benchmark 2026"));
        seedShipped("PEER_PRICING", "MID_CORPORATE:BBB", null, map(
                "allInRateBps", 1045, "source", "Mid-corporate BBB-grade benchmark 2026"));
        seedShipped("PEER_PRICING", "MID_CORPORATE:BB", null, map(
                "allInRateBps", 1210, "source", "Mid-corporate BB-grade benchmark 2026"));
        // Product-refined cells (rating + product) — the most specific keys.
        seedShipped("PEER_PRICING", "MID_CORPORATE:BBB:TERM_LOAN", null, map(
                "allInRateBps", 1055, "source", "Mid-corporate BBB term-loan benchmark 2026"));
        seedShipped("PEER_PRICING", "MID_CORPORATE:BBB:WORKING_CAPITAL", null, map(
                "allInRateBps", 995, "source", "Mid-corporate BBB working-capital benchmark 2026"));
    }

    // ---------------------------------------------------------------- annexure types

    /**
     * ANNEXURE_TYPE master — CAM annexures attached to a deal / proposal (CLoM R1-09).
     * ONE master-driven engine in decision-service materialises an annexure's section
     * skeleton from the keyed row (payload = { sections:[{key,title}] }), version-pinned;
     * a new annexure type is a new master row, never a code change. Appended LAST to
     * minimise merge surface.
     */
    private void seedAnnexureTypes() {
        seedShipped("ANNEXURE_TYPE", "CRI_SHEET", null, map(
                "label", "Credit Risk Information sheet",
                "sections", java.util.List.of(
                        sec("borrower_profile", "Borrower profile"),
                        sec("exposure_summary", "Exposure summary"),
                        sec("rating_summary", "Rating summary"),
                        sec("key_risks", "Key risks"),
                        sec("recommendation", "Recommendation"))));
        seedShipped("ANNEXURE_TYPE", "INDUSTRY_SCENARIO", null, map(
                "label", "Industry scenario analysis",
                "sections", java.util.List.of(
                        sec("industry_overview", "Industry overview"),
                        sec("demand_supply", "Demand-supply dynamics"),
                        sec("regulatory_landscape", "Regulatory landscape"),
                        sec("outlook", "Sector outlook"),
                        sec("borrower_positioning", "Borrower positioning"))));
        seedShipped("ANNEXURE_TYPE", "ESG_ASSESSMENT", null, map(
                "label", "ESG assessment",
                "sections", java.util.List.of(
                        sec("environmental", "Environmental"),
                        sec("social", "Social"),
                        sec("governance", "Governance"),
                        sec("esg_risk_rating", "ESG risk rating"),
                        sec("mitigants", "Mitigants"))));
        seedShipped("ANNEXURE_TYPE", "EXCHANGE_RISK", null, map(
                "label", "Exchange-risk assessment",
                "sections", java.util.List.of(
                        sec("fx_exposure", "FX exposure"),
                        sec("hedging_policy", "Hedging policy"),
                        sec("natural_hedge", "Natural hedge"),
                        sec("stress_scenario", "Stress scenario"),
                        sec("residual_risk", "Residual risk"))));
        seedShipped("ANNEXURE_TYPE", "PROJECT_DEFERMENT", null, map(
                "label", "Project deferment note",
                "sections", java.util.List.of(
                        sec("project_status", "Project status"),
                        sec("deferment_reason", "Deferment reason"),
                        sec("revised_timeline", "Revised timeline"),
                        sec("cost_overrun", "Cost overrun"),
                        sec("impact_on_repayment", "Impact on repayment"))));
        seedShipped("ANNEXURE_TYPE", "GROUP_ANALYSIS", null, map(
                "label", "Group analysis",
                "sections", java.util.List.of(
                        sec("group_structure", "Group structure"),
                        sec("intra_group_exposure", "Intra-group exposure"),
                        sec("group_financials", "Group financials"),
                        sec("related_party", "Related-party transactions"),
                        sec("group_risk_assessment", "Group risk assessment"))));
    }

    // ---------------------------------------------------------------- proposal formats

    private void seedProposalFormats() {
        // STANDARD (default) — universal layout, universal order, exact universal section titles.
        seedShipped("PROPOSAL_FORMAT", "STANDARD", null, map(
                "label", "Standard universal CAM", "segment", "",
                "sections", java.util.List.of(
                        sec("executive_summary", "Executive summary"),
                        sec("facilities", "Facilities proposed"),
                        sec("collateral", "Collateral and security"),
                        sec("financials", "Financials"),
                        sec("ratios", "Ratios"),
                        sec("rating", "Rating"),
                        sec("capital", "Capital projection"),
                        sec("pricing", "Pricing"),
                        sec("covenants", "Covenants"),
                        sec("routing", "Routing & decision"),
                        sec("provenance", "Provenance"))));

        // PROJECT_FINANCE — DSCR & cashflow-waterfall centric; defaults from the PROJECT_FINANCE segment.
        seedShipped("PROPOSAL_FORMAT", "PROJECT_FINANCE", null, map(
                "label", "Project Finance CAM", "segment", "PROJECT_FINANCE",
                "sections", java.util.List.of(
                        sec("executive_summary", "Executive Summary"),
                        sec("facilities", "Facilities & Structure"),
                        sec("financials", "Financial Analysis"),
                        sec("dscr_waterfall", "DSCR & Cashflow Waterfall"),
                        sec("rating", "Rating"),
                        sec("capital", "Capital"),
                        sec("pricing", "Pricing"),
                        sec("covenants", "Covenants"),
                        sec("routing", "Approval Routing"),
                        sec("provenance", "Provenance"))));

        // LRD (lease-rental discounting) — rent-roll + security centric.
        seedShipped("PROPOSAL_FORMAT", "LRD", null, map(
                "label", "Lease Rental Discounting CAM", "segment", "LEASE_RENTAL_DISCOUNTING",
                "sections", java.util.List.of(
                        sec("executive_summary", "Executive Summary"),
                        sec("facilities", "Facilities"),
                        sec("collateral", "Security & Property"),
                        sec("financials", "Financial Analysis"),
                        sec("rent_roll", "Rent Roll & Lease Profile"),
                        sec("rating", "Rating"),
                        sec("capital", "Capital"),
                        sec("pricing", "Pricing"),
                        sec("covenants", "Covenants"),
                        sec("routing", "Approval Routing"),
                        sec("provenance", "Provenance"))));

        // SCF (supply-chain finance) — programme centric.
        seedShipped("PROPOSAL_FORMAT", "SCF", null, map(
                "label", "Supply-Chain Finance CAM", "segment", "SCF_VENDOR",
                "sections", java.util.List.of(
                        sec("executive_summary", "Executive Summary"),
                        sec("facilities", "Programme Facilities"),
                        sec("scf_program", "Supply-Chain-Finance Programme"),
                        sec("financials", "Financial Analysis"),
                        sec("rating", "Rating"),
                        sec("capital", "Capital"),
                        sec("pricing", "Pricing"),
                        sec("covenants", "Covenants"),
                        sec("routing", "Approval Routing"),
                        sec("provenance", "Provenance"))));

        // WORKING_CAPITAL — sublimits/interchangeability as a distinct section.
        seedShipped("PROPOSAL_FORMAT", "WORKING_CAPITAL", null, map(
                "label", "Working Capital CAM", "segment", "WORKING_CAPITAL",
                "sections", java.util.List.of(
                        sec("executive_summary", "Executive Summary"),
                        sec("facilities", "Facilities & Sublimits"),
                        sec("sublimits", "Sublimits & Interchangeability"),
                        sec("collateral", "Security"),
                        sec("financials", "Financial Analysis"),
                        sec("ratios", "Key Ratios"),
                        sec("rating", "Rating"),
                        sec("capital", "Capital"),
                        sec("pricing", "Pricing"),
                        sec("covenants", "Covenants"),
                        sec("routing", "Approval Routing"),
                        sec("provenance", "Provenance"))));

        // NBFC (lending to NBFCs) — prudential-ratio centric.
        seedShipped("PROPOSAL_FORMAT", "NBFC", null, map(
                "label", "NBFC CAM", "segment", "NBFC",
                "sections", java.util.List.of(
                        sec("executive_summary", "Executive Summary"),
                        sec("facilities", "Facilities"),
                        sec("financials", "Financial Analysis"),
                        sec("ratios", "Prudential Ratios"),
                        sec("rating", "Rating"),
                        sec("capital", "Capital"),
                        sec("pricing", "Pricing"),
                        sec("covenants", "Covenants"),
                        sec("routing", "Approval Routing"),
                        sec("provenance", "Provenance"))));

        // FULL_CAM — the comprehensive bank-grade CAM: every core section PLUS the richer sections a
        // real committee memo carries (borrower/management overview, industry outlook, multi-year
        // financial trend, key risks & mitigants, security-perfection detail, account conduct,
        // deviations & justifications, RAROC/profitability, ESG, conditions, RM recommendation and
        // regulatory/exposure-norm compliance). No default segment — it is an explicit-pick format so
        // it never changes any segment's default layout. Every section is a rendering; figures are
        // quoted verbatim, and the advisory prose is fail-soft (deterministic content when no provider).
        seedShipped("PROPOSAL_FORMAT", "FULL_CAM", null, map(
                "label", "Full bank CAM (comprehensive)", "segment", "",
                "sections", java.util.List.of(
                        sec("executive_summary", "Executive Summary"),
                        sec("borrower_background", "Borrower Background & Management"),
                        sec("industry_outlook", "Industry Outlook"),
                        sec("facilities", "Facilities Proposed"),
                        sec("sublimits", "Sublimits & Interchangeability"),
                        sec("collateral", "Collateral & Security"),
                        sec("security_perfection", "Security & Perfection Status"),
                        sec("financials", "Financial Position (latest)"),
                        sec("financial_trend", "Financial Trend (multi-year)"),
                        sec("ratios", "Key Ratios"),
                        sec("rating", "Risk Rating"),
                        sec("key_risks_mitigants", "Key Risks & Mitigants"),
                        sec("capital", "Capital Projection"),
                        sec("pricing", "Risk-Adjusted Pricing"),
                        sec("raroc_profitability", "RAROC & Profitability"),
                        sec("covenants", "Covenants"),
                        sec("conditions", "Conditions Precedent & Subsequent"),
                        sec("deviations", "Deviations & Justifications"),
                        sec("esg", "ESG Assessment"),
                        sec("account_conduct", "Account Conduct"),
                        sec("regulatory_compliance", "Regulatory & Exposure-Norm Compliance"),
                        sec("routing", "Approval Routing"),
                        sec("recommendation", "Recommendation"),
                        sec("provenance", "Provenance"))));
    }

    private Map<String, Object> sec(String key, String title) {
        return map("key", key, "title", title);
    }

    private void seedScoringApprovalPolicy() {
        // ---- SCORING_APPROVAL_POLICY master — configurable, parameter-routed rating (score) approval ----
        // Ordered rules, FIRST-MATCH-WINS. A rule matches when ALL of its present conditions hold.
        // The consumer (risk-service ScoringApprovalPolicyClient) evaluates a scored rating's params
        // (exposure/EAD, finalGrade, score band, override notch magnitude, overridden flag, segment,
        // jurisdiction) against these rules to resolve {requireApproval, approverAuthority}. It then
        // raises a routed RATING_APPROVAL work-item and gates confirmation on the resolved authority.
        // Condition keys (all optional): exposureGte/exposureLte, gradeIn(list)/gradeWorseThan(ladder),
        // scoreBandIn, overrideNotchesGte, overriddenEq(bool), segmentIn, jurisdictionIn.
        // BEHAVIOUR-PRESERVING DEFAULT: ordinary deals fall on the "default" rule -> CREDIT_OFFICER
        // (today's flat confirm gate). The higher tiers are pitched high enough (>=10bn exposure,
        // >=2-notch override, sub-BB grade) that ordinary lifecycle deals never reach them. The client
        // fails open to this flat CREDIT_OFFICER behaviour when the master/config-service is absent.
        seedShipped("SCORING_APPROVAL_POLICY", "default", null, map(
                "rules", List.of(
                        map("id", "large-exposure", "when", map("exposureGte", 10_000_000_000L),
                                "requireApproval", true, "approverAuthority", "CREDIT_COMMITTEE"),
                        map("id", "deep-override", "when", map("overrideNotchesGte", 2),
                                "requireApproval", true, "approverAuthority", "CRO"),
                        map("id", "sub-investment", "when", map("gradeWorseThan", "BB"),
                                "requireApproval", true, "approverAuthority", "CREDIT_COMMITTEE"),
                        map("id", "default", "when", map(),
                                "requireApproval", true, "approverAuthority", "CREDIT_OFFICER"))));
    }

    // ---------------------------------------------------------------- model definitions

    private void seedModels() {
        // A small option master proving master-driven dropdowns: a question with
        // optionsFromMaster="ESG_BAND" resolves its choices from these records at
        // render time. Each record's payload carries the display label + 0-100 score.
        seedShipped("ESG_BAND", "LEADING", null, map("label", "Leading", "score", 90));
        seedShipped("ESG_BAND", "ADEQUATE", null, map("label", "Adequate", "score", 60));
        seedShipped("ESG_BAND", "LAGGING", null, map("label", "Lagging", "score", 30));

        // ---- FINANCIAL_TEMPLATE master — configurable chart-of-accounts augmentation ----
        // The canonical 15 input / 8 derived lines + standard ratios are always computed
        // (CanonicalTaxonomy + Ratios). A FINANCIAL_TEMPLATE ADDS sector/segment-specific
        // extra input lines, derived lines, and ratios (formula-driven) on top — so a bank
        // can spread NBFCs / manufacturers / SMEs without code changes. Resolved by the same
        // most-specific (jurisdiction,sector,segment) rule as scoring models.
        seedFinancialTemplates();
        seedRegulatoryReturns();
        seedProjectionTemplates();

        // Default corporate rating model — jurisdiction/sector/segment all wildcard.
        seedShipped("MODEL_DEFINITION", "corporate-rating-v1", null,
                corporateRatingModel("corporate-rating-v1", "Corporate Credit Rating Model",
                        map(), /* extra qualitative question */ false, /* manufacturing risks */ false));

        // Sector-specific override: MANUFACTURING adds a capacity-utilisation question
        // and a master-driven ESG-band dropdown — proving sector specialisation.
        seedShipped("MODEL_DEFINITION", "corporate-rating-mfg-v1", null,
                corporateRatingModel("corporate-rating-mfg-v1",
                        "Corporate Rating — Manufacturing",
                        map("sector", "MANUFACTURING"), true, true));

        // Segment-specific override: SME uses a lighter model (fewer mandatory questions).
        seedShipped("MODEL_DEFINITION", "sme-rating-v1", null,
                smeRatingModel());
    }

    /**
     * AUTOSCORING_MAP (module step 3a): for the two shipped corporate scoring models, the standalone
     * judgemental questions Auto-scoring's CORP_V1 model answers, and how its option codes (A best to
     * D worst) map onto each question's own option labels. Absent-only like every shipped record, and
     * maker-checker editable; the semantic choices (business profile answered by competitive
     * position, C and D both mapped to the bottom option) are methodology decisions for the owner.
     *
     * <p>What is deliberately NOT mapped: every module-sourced question (a CPS figure of record),
     * {@code succession} (conditional; no module parameter speaks to it), {@code related_parties}
     * (iterative) and {@code capacity_utilisation} (a number). No SME map: the module's SME model has
     * different codes, and its offline fixture cannot answer it. Identity documents (KYC_ID, UBO) are
     * never sent, and the validator refuses them. The MODEL_DEFINITION payloads are not touched.</p>
     */
    private void seedAutoscoringMaps() {
        Map<String, Object> docTypes = map(
                "FINANCIAL_STATEMENT", "annual_report",
                "MOA_AOA", "company_profile",
                "CONSTITUTION", "company_profile",
                "TAX_GST", "regulatory_filing");
        seedShipped("AUTOSCORING_MAP", "corporate-rating-v1", null, map(
                "modelKey", "corporate-rating-v1",
                "autoscoringModel", "CORP_V1",
                "enabled", true,
                "docTypeMap", docTypes,
                "questions", map(
                        "mgmt_quality", map("parameter", "MANAGEMENT_EXPERIENCE", "options",
                                map("A", "Strong", "B", "Adequate", "C", "Weak", "D", "Weak")),
                        "business_profile", map("parameter", "COMPETITIVE_POSITION", "options",
                                map("A", "Diversified / resilient", "B", "In line with peers",
                                        "C", "Concentrated / fragile", "D", "Concentrated / fragile")),
                        "esg_band", map("parameter", "GOVERNANCE", "options",
                                map("A", "Leading", "B", "Adequate", "C", "Weak", "D", "Weak")))));
        // Manufacturing: esg_band's options come from the ESG_BAND master (Leading / Adequate / Lagging).
        seedShipped("AUTOSCORING_MAP", "corporate-rating-mfg-v1", null, map(
                "modelKey", "corporate-rating-mfg-v1",
                "autoscoringModel", "CORP_V1",
                "enabled", true,
                "docTypeMap", docTypes,
                "questions", map(
                        "mgmt_quality", map("parameter", "MANAGEMENT_EXPERIENCE", "options",
                                map("A", "Strong", "B", "Adequate", "C", "Weak", "D", "Weak")),
                        "business_profile", map("parameter", "COMPETITIVE_POSITION", "options",
                                map("A", "Diversified / resilient", "B", "In line with peers",
                                        "C", "Concentrated / fragile", "D", "Concentrated / fragile")),
                        "esg_band", map("parameter", "GOVERNANCE", "options",
                                map("A", "Leading", "B", "Adequate", "C", "Lagging", "D", "Lagging")))));
    }

    private void seedCodeValues() {
        // Credit-rating master scale (ladder order matters — sortOrder preserved on render).
        codes("GRADE_SCALE", "Credit-rating master scale",
                v("AAA", "AAA"), v("AA", "AA"), v("A", "A"), v("BBB", "BBB"),
                v("BB", "BB"), v("B", "B"), v("CCC", "CCC"), v("CC", "CC"),
                v("C", "C"), v("D", "D"));
        // Manual rating override reason codes.
        codes("OVERRIDE_REASON", "Manual rating override reasons",
                v("POST_BALANCE_SHEET_EVENT", "Post balance sheet event"),
                v("MANAGEMENT_QUALITY", "Management quality"),
                v("GROUP_SUPPORT", "Group support"),
                v("SECTOR_OUTLOOK", "Sector outlook"),
                v("DATA_QUALITY", "Data quality"),
                v("COLLATERAL_STRENGTH", "Collateral strength"),
                v("OTHER", "Other"));
        // Override role + per-role notch limit (score field).
        codes("OVERRIDE_ROLE", "Override roles + notch limits",
                vs("ANALYST", "Analyst", 1),
                vs("CREDIT_OFFICER", "Credit officer", 2),
                vs("CREDIT_COMMITTEE", "Credit committee", 99),
                vs("CRO", "Chief risk officer", 99));
        // Facility types — this dropdown offers the CANONICAL vocabulary
        // (FacilityTypeRegistry.SHIPPED_PAYLOAD "canonical"), which is also the set of
        // FACILITY_MASTER / CP_MASTER record keys, EXCEPT the three Islamic contracts (MURABAHA,
        // IJARA, MUSHARAKA), deliberately not offered: this is one global record, so offering them
        // here would offer them in every jurisdiction. A bank enables them by a maker-checker edit. OVERDRAFT and BILL_DISCOUNTING are added here
        // because both already appear in real facility/sublimit data (and in the FTP curve's
        // behavioural map) while no dropdown could produce them — a list that cannot express the
        // values the data holds is what let three vocabularies drift apart in the first place.
        // Aliases (PROJECT_FINANCE / LC / BG) are deliberately NOT offered: the dropdown should
        // only ever produce canonical names.
        codes("FACILITY_TYPE", "Facility types",
                v("TERM_LOAN", "Term loan"),
                v("WORKING_CAPITAL", "Working capital"),
                v("CASH_CREDIT", "Cash credit"),
                v("OVERDRAFT", "Overdraft"),
                v("LETTER_OF_CREDIT", "Letter of credit"),
                v("BANK_GUARANTEE", "Bank guarantee"),
                v("REVOLVING_CREDIT", "Revolving credit"),
                v("BILL_DISCOUNTING", "Bill discounting"),
                v("PROJECT_LOAN", "Project loan"),
                v("GUARANTEE", "Guarantee"),
                v("TRADE_LINE", "Trade line"));
        // Collateral types — aligned with COLLATERAL_MASTER record keys.
        codes("COLLATERAL_TYPE", "Collateral types",
                v("CASH", "Cash"),
                v("GOVT_SECURITIES", "Government securities"),
                v("EQUITY_LISTED", "Listed equity"),
                v("PROPERTY", "Property"),
                v("RECEIVABLES", "Receivables"));
        // Counterparty segment classifications.
        codes("SEGMENT", "Counterparty segments",
                v("MID_CORPORATE", "Mid corporate"),
                v("LARGE_CORPORATE", "Large corporate"),
                v("SME", "SME"),
                v("PROJECT_FINANCE", "Project finance"),
                v("TRADE_FINANCE", "Trade finance"),
                v("FINANCIAL_INSTITUTION", "Financial institution"));
        // Industry sectors — counterparty sector dropdown (CLoM tester ask: sector as a dropdown).
        codes("SECTOR", "Industry sectors",
                v("MANUFACTURING", "Manufacturing"),
                v("INFRASTRUCTURE", "Infrastructure"),
                v("REAL_ESTATE", "Real estate"),
                v("SERVICES", "Services"),
                v("TRADING", "Trading"),
                v("AGRICULTURE", "Agriculture & allied"),
                v("ENERGY", "Energy & utilities"),
                v("METALS_MINING", "Metals & mining"),
                v("CHEMICALS", "Chemicals"),
                v("PHARMA_HEALTHCARE", "Pharma & healthcare"),
                v("TECHNOLOGY", "Technology & IT"),
                v("TELECOM", "Telecom"),
                v("TEXTILES", "Textiles"),
                v("AUTOMOTIVE", "Automotive"),
                v("HOSPITALITY", "Hospitality"),
                v("FINANCIAL_SERVICES", "Financial services"));
        // Countries (ISO-3166 alpha-2) — counterparty country dropdown.
        codes("COUNTRY", "Countries",
                v("IN", "India"),
                v("AE", "United Arab Emirates"),
                v("US", "United States"),
                v("GB", "United Kingdom"),
                v("SG", "Singapore"),
                v("HK", "Hong Kong"),
                v("DE", "Germany"),
                v("FR", "France"),
                v("JP", "Japan"),
                v("AU", "Australia"),
                v("CH", "Switzerland"),
                v("NL", "Netherlands"),
                v("SA", "Saudi Arabia"),
                v("QA", "Qatar"),
                v("BH", "Bahrain"),
                v("MU", "Mauritius"));
        // Specialised deal-structure variants.
        codes("STRUCTURE_TYPE", "Deal structure types",
                v("SINGLE", "Single"),
                v("GROUP", "Group"),
                v("JOINT_OBLIGOR", "Joint obligor"),
                v("DUAL_OBLIGOR", "Dual obligor"),
                v("SYNDICATION", "Syndication"),
                v("FI_ICR", "FI ICR"));
        codes("PARTICIPANT_ROLE", "Participant roles",
                v("PRIMARY_OBLIGOR", "Primary obligor"),
                v("CO_OBLIGOR", "Co-obligor"),
                v("GUARANTOR", "Guarantor"),
                v("GROUP_MEMBER", "Group member"),
                v("LEAD_BANK", "Lead bank"),
                v("PARTICIPANT_LENDER", "Participant lender"));
        codes("LIABILITY_TYPE", "Liability types",
                v("JOINT", "Joint"),
                v("SEVERAL", "Several"),
                v("JOINT_AND_SEVERAL", "Joint and several"));
        // Decision outcomes (credit decision).
        codes("DECISION_OUTCOME", "Credit decision outcomes",
                v("APPROVE", "Approve"),
                v("CONDITIONAL_APPROVE", "Conditional approve"),
                v("DECLINE", "Decline"),
                v("REFER", "Refer"));
        // Document classification kinds (doc-intel).
        codes("DOC_KIND", "Document kinds",
                v("FINANCIAL_STATEMENT", "Financial statement"),
                v("KYC_ID", "KYC / identity"),
                v("FACILITY_DOC", "Facility document"),
                v("SECURITY_DOC", "Security document"),
                v("BANK_STATEMENT", "Bank statement"),
                v("TAX_GST", "Tax / GST"),
                v("MOA_AOA", "MoA / AoA"),
                v("BUREAU_REPORT", "Bureau report"),
                v("OTHER", "Other"));
        codes("TRANSLATION_LANGUAGE", "Translation languages",
                v("en", "English"), v("ar", "Arabic"), v("hi", "Hindi"), v("fr", "French"), v("mr", "Marathi"),
                v("bn", "Bengali"), v("gu", "Gujarati"), v("pa", "Punjabi"), v("ta", "Tamil"), v("te", "Telugu"),
                v("kn", "Kannada"), v("ml", "Malayalam"), v("or", "Odia"), v("ur", "Urdu"));
        // RAG / qualitative sector outlook for Risk Lab macro card.
        codes("SECTOR_OUTLOOK", "Macro sector outlook",
                v("IMPROVING", "Improving"),
                v("STABLE", "Stable"),
                v("DETERIORATING", "Deteriorating"));
        // Sort direction — tiny, used by the report builder.
        codes("SORT_DIRECTION", "Sort direction",
                v("DESC", "Descending"), v("ASC", "Ascending"));

        // Constitution / legal form of the counterparty.
        codes("LEGAL_FORM", "Legal form / constitution",
                vd("PRIVATE_LTD", "Private Limited"),
                v("PUBLIC_LTD", "Public Limited"),
                v("LLP", "LLP"),
                v("PARTNERSHIP", "Partnership"),
                v("SOLE_PROPRIETOR", "Sole Proprietor"),
                v("TRUST", "Trust"),
                v("SOCIETY", "Society"),
                v("HUF", "HUF"),
                v("COOPERATIVE", "Cooperative"),
                v("SECTION_8", "Section 8 Company"),
                v("BRANCH_OFFICE", "Branch Office"),
                v("GOVERNMENT", "Government"));
        // Ownership type.
        codes("OWNERSHIP_TYPE", "Ownership type",
                vd("PRIVATE", "Private"),
                v("PUBLIC", "Public"),
                v("GOVERNMENT", "Government"),
                v("FOREIGN", "Foreign"),
                v("JOINT_VENTURE", "Joint Venture"),
                v("PSU", "PSU"));
        // Listing status.
        codes("LISTING_STATUS", "Listing status",
                vd("UNLISTED", "Unlisted"),
                v("LISTED", "Listed"));
        // Industry classification scheme.
        codes("INDUSTRY_CODE_TYPE", "Industry code type",
                vd("NIC", "NIC"),
                v("SIC", "SIC"),
                v("NAICS", "NAICS"),
                v("ISIC", "ISIC"));
        // FATCA classification.
        codes("FATCA_STATUS", "FATCA status",
                vd("NON_US", "Non-US"),
                v("US_PERSON", "US Person"),
                v("EXEMPT", "Exempt"),
                v("NON_PARTICIPATING_FFI", "Non-participating FFI"),
                v("PARTICIPATING_FFI", "Participating FFI"));
        // CRS classification.
        codes("CRS_STATUS", "CRS status",
                vd("NON_REPORTABLE", "Non-reportable"),
                v("REPORTABLE", "Reportable"),
                v("EXEMPT", "Exempt"));
        // Priority-sector lending category.
        codes("PRIORITY_SECTOR_CATEGORY", "Priority-sector category",
                vd("NON_PRIORITY", "Non-priority"),
                v("AGRICULTURE", "Agriculture"),
                v("MSME", "MSME"),
                v("EXPORT_CREDIT", "Export credit"),
                v("EDUCATION", "Education"),
                v("HOUSING", "Housing"),
                v("RENEWABLE_ENERGY", "Renewable energy"),
                v("SOCIAL_INFRA", "Social infrastructure"));
        // Address type.
        codes("ADDRESS_TYPE", "Address type",
                vd("REGISTERED", "Registered"),
                v("CORPORATE", "Corporate"),
                v("COMMUNICATION", "Communication"),
                v("FACTORY", "Factory"),
                v("BRANCH", "Branch"),
                v("RESIDENTIAL", "Residential"));
        // External rating outlook.
        codes("RATING_OUTLOOK", "Rating outlook",
                vd("STABLE", "Stable"),
                v("POSITIVE", "Positive"),
                v("NEGATIVE", "Negative"),
                v("DEVELOPING", "Developing"),
                v("RATING_WATCH", "Rating watch"));
        // Person / individual role type.
        codes("PERSON_TYPE", "Person type",
                vd("DIRECTOR", "Director"),
                v("PARTNER", "Partner"),
                v("TRUSTEE", "Trustee"),
                v("KARTA", "Karta"),
                v("PROMOTER", "Promoter"),
                v("AUTHORISED_SIGNATORY", "Authorised signatory"),
                v("KEY_MANAGEMENT", "Key management personnel"),
                v("BENEFICIAL_OWNER", "Beneficial owner"));
        // Shareholding holder category.
        codes("HOLDER_CATEGORY", "Holder category",
                vd("PROMOTER", "Promoter"),
                v("PROMOTER_GROUP", "Promoter group"),
                v("PUBLIC", "Public"),
                v("INSTITUTIONAL", "Institutional"),
                v("FOREIGN", "Foreign"),
                v("EMPLOYEE", "Employee"),
                v("OTHER", "Other"));
        // Inter-entity relationship type.
        codes("RELATIONSHIP_TYPE", "Relationship type",
                vd("SUBSIDIARY", "Subsidiary"),
                v("HOLDING", "Holding"),
                v("ASSOCIATE", "Associate"),
                v("JOINT_VENTURE", "Joint venture"),
                v("SISTER_CONCERN", "Sister concern"),
                v("GROUP_COMPANY", "Group company"),
                v("AFFILIATE", "Affiliate"));
        // Banking arrangement.
        codes("BANKING_ARRANGEMENT", "Banking arrangement",
                vd("SOLE", "Sole banking"),
                v("MULTIPLE", "Multiple banking"),
                v("CONSORTIUM", "Consortium"),
                v("JOINT_LENDING", "Joint lending"));
        // Credit bureau.
        codes("BUREAU_NAME", "Credit bureau",
                vd("CIBIL", "CIBIL"),
                v("EXPERIAN", "Experian"),
                v("EQUIFAX", "Equifax"),
                v("CRIF_HIGHMARK", "CRIF High Mark"));
        // External rating agency.
        codes("RATING_AGENCY", "Rating agency",
                vd("CRISIL", "CRISIL"),
                v("ICRA", "ICRA"),
                v("CARE", "CARE"),
                v("INDIA_RATINGS", "India Ratings"),
                v("BRICKWORK", "Brickwork"),
                v("S_AND_P", "S&P"),
                v("MOODYS", "Moody's"),
                v("FITCH", "Fitch"));
        // Defaulter / stress classification.
        codes("DEFAULTER_STATUS", "Defaulter status",
                vd("NONE", "None"),
                v("SMA_0", "SMA-0"),
                v("SMA_1", "SMA-1"),
                v("SMA_2", "SMA-2"),
                v("NPA", "NPA"),
                v("WILFUL_DEFAULTER", "Wilful defaulter"),
                v("SUIT_FILED", "Suit filed"));
        // MSME classification.
        codes("MSME_CATEGORY", "MSME category",
                vd("NOT_MSME", "Not MSME"),
                v("MICRO", "Micro"),
                v("SMALL", "Small"),
                v("MEDIUM", "Medium"));
        // Customer AML/KYC risk category.
        codes("CUSTOMER_RISK_CATEGORY", "Customer risk category",
                vd("LOW", "Low"),
                v("MEDIUM", "Medium"),
                v("HIGH", "High"));
        // Currencies (ISO-4217).
        codes("CURRENCY", "Currencies",
                vd("INR", "Indian Rupee"),
                v("USD", "US Dollar"),
                v("EUR", "Euro"),
                v("GBP", "Pound Sterling"),
                v("JPY", "Japanese Yen"),
                v("AED", "UAE Dirham"),
                v("SGD", "Singapore Dollar"),
                v("CHF", "Swiss Franc"),
                v("AUD", "Australian Dollar"),
                v("CAD", "Canadian Dollar"));
        // Facility purpose.
        codes("PURPOSE", "Facility purpose",
                vd("WORKING_CAPITAL", "Working capital"),
                v("TERM_LOAN_CAPEX", "Term loan / capex"),
                v("PROJECT_FINANCE", "Project finance"),
                v("TRADE_FINANCE", "Trade finance"),
                v("ACQUISITION", "Acquisition"),
                v("REFINANCE", "Refinance"),
                v("GENERAL_CORPORATE", "General corporate"),
                v("BRIDGE", "Bridge"),
                v("LC_BG", "LC / BG"));
        // Credit products.
        codes("PRODUCT", "Credit products",
                vd("CASH_CREDIT", "Cash credit"),
                v("OVERDRAFT", "Overdraft"),
                v("WCDL", "WCDL"),
                v("TERM_LOAN", "Term loan"),
                v("LETTER_OF_CREDIT", "Letter of credit"),
                v("BANK_GUARANTEE", "Bank guarantee"),
                v("BILL_DISCOUNTING", "Bill discounting"),
                v("EXPORT_PACKING_CREDIT", "Export packing credit"),
                v("BUYERS_CREDIT", "Buyer's credit"),
                v("INVOICE_FINANCING", "Invoice financing"));
    }

    /** Seed one CODE_VALUE record per domain. {@code values} ARE the dropdown options
     *  in order; sortOrder pinned by position. */
    private void codes(String domain, String label, Map<String, Object>... values) {
        java.util.List<Object> ordered = new java.util.ArrayList<>();
        int i = 0;
        for (Map<String, Object> v : values) {
            v = new java.util.LinkedHashMap<>(v);
            v.putIfAbsent("sortOrder", i++);
            ordered.add(v);
        }
        seedShipped("CODE_VALUE", domain, null,
                map("domain", domain, "label", label, "values", ordered));
    }

    private Map<String, Object> v(String code, String label) {
        return map("code", code, "label", label);
    }

    /** Like {@link #v} but flags this value as the domain default ({@code default:true}) — the
     *  CodeValue resolver surfaces it as {@code isDefault} so CodeSelect pre-selects it. */
    private Map<String, Object> vd(String code, String label) {
        return map("code", code, "label", label, "default", true);
    }

    private Map<String, Object> vs(String code, String label, double score) {
        return map("code", code, "label", label, "score", score);
    }

    /**
     * RBI regulatory-return templates as REPORT_DEFINITION masters (PRD: regulatory reporting).
     * These are pure config-as-data over the existing deterministic ReportEngine — no new engine,
     * no code branch, and every figure is a plain aggregation of the booked exposure book.
     *
     * <p>REPORT_DEFINITION masters are looked up BY KEY (ReportDefinitionClient), never resolved
     * by selector, so adding definitions cannot displace an existing report the way a
     * selector-bearing master can. A bank re-authors or adds returns through the master engine
     * (maker-checker + SoD) without a release.</p>
     *
     * <p>Each payload IS a ReportDefinition: {title, dataset, dimensions, measures, filters,
     * sort, limit}. `sort.by` must name a result column — a dimension or a measure alias.</p>
     */
    private void seedRegulatoryReturns() {
        // Sectoral deployment of bank credit — exposure by sector.
        seedShipped("REPORT_DEFINITION", "rbi-sectoral-credit", "IN-RBI", map(
                "title", "RBI — Sectoral deployment of bank credit",
                "dataset", "EXPOSURE_BOOK",
                "dimensions", List.of("sector"),
                "measures", List.of(
                        measure("ead", "SUM", "totalEad"),
                        measure("*", "COUNT", "accounts")),
                "filters", List.of(filter("jurisdiction", "EQ", "IN-RBI")),
                "sort", List.of(sort("totalEad", "DESC"))));

        // Large-exposures framework — borrower-wise aggregate exposure, largest first.
        seedShipped("REPORT_DEFINITION", "rbi-large-exposures", "IN-RBI", map(
                "title", "RBI — Large exposures (borrower-wise)",
                "dataset", "EXPOSURE_BOOK",
                "dimensions", List.of("counterpartyName"),
                "measures", List.of(
                        measure("ead", "SUM", "aggregateExposure"),
                        measure("rwa", "SUM", "totalRwa")),
                "filters", List.of(filter("jurisdiction", "EQ", "IN-RBI")),
                "sort", List.of(sort("aggregateExposure", "DESC"))));

        // Rating-grade distribution — grade-wise exposure + average PD.
        seedShipped("REPORT_DEFINITION", "rbi-rating-distribution", "IN-RBI", map(
                "title", "RBI — Internal-rating grade distribution",
                "dataset", "EXPOSURE_BOOK",
                "dimensions", List.of("finalGrade"),
                "measures", List.of(
                        measure("ead", "SUM", "totalEad"),
                        measure("*", "COUNT", "accounts"),
                        measure("pd", "AVG", "avgPd")),
                "filters", List.of(filter("jurisdiction", "EQ", "IN-RBI")),
                "sort", List.of(sort("finalGrade", "ASC"))));

        // Structural-liquidity / ALM maturity profile — exposure by tenor bucket.
        seedShipped("REPORT_DEFINITION", "rbi-maturity-profile", "IN-RBI", map(
                "title", "RBI — Maturity profile of advances (ALM buckets)",
                "dataset", "EXPOSURE_BOOK",
                "dimensions", List.of("tenorBucket"),
                "measures", List.of(
                        measure("ead", "SUM", "totalEad"),
                        measure("*", "COUNT", "accounts")),
                "filters", List.of(filter("jurisdiction", "EQ", "IN-RBI")),
                "sort", List.of(sort("totalEad", "DESC"))));

        // Overdue / DPD ageing by account status.
        seedShipped("REPORT_DEFINITION", "rbi-overdue-ageing", "IN-RBI", map(
                "title", "RBI — Overdue advances ageing",
                "dataset", "EXPOSURE_BOOK",
                "dimensions", List.of("status"),
                "measures", List.of(
                        measure("ead", "SUM", "totalEad"),
                        measure("*", "COUNT", "accounts"),
                        measure("daysPastDue", "MAX", "maxDpd")),
                "filters", List.of(filter("jurisdiction", "EQ", "IN-RBI")),
                "sort", List.of(sort("totalEad", "DESC"))));

        // Capital adequacy components — RWA + capital by segment.
        seedShipped("REPORT_DEFINITION", "rbi-capital-adequacy", "IN-RBI", map(
                "title", "RBI — Capital adequacy components by segment",
                "dataset", "EXPOSURE_BOOK",
                "dimensions", List.of("segment"),
                "measures", List.of(
                        measure("ead", "SUM", "totalEad"),
                        measure("rwa", "SUM", "totalRwa"),
                        measure("capitalRequired", "SUM", "totalCapital")),
                "filters", List.of(filter("jurisdiction", "EQ", "IN-RBI")),
                "sort", List.of(sort("totalRwa", "DESC"))));
    }

    private static Map<String, Object> measure(String field, String agg, String as) {
        return map("field", field, "agg", agg, "as", as);
    }

    private static Map<String, Object> filter(String field, String op, Object value) {
        return map("field", field, "op", op, "value", value);
    }

    private static Map<String, Object> sort(String by, String dir) {
        return map("by", by, "dir", dir);
    }

    private void seedFinancialTemplates() {
        // Default — matches everything, adds nothing to the chart: the canonical chart is unchanged.
        // It DOES carry the default extractionMap (extraction-field → canonical key), so the doc-intel
        // → spread bridge maps against the governed master rather than a hard-coded table.
        seedShipped("FINANCIAL_TEMPLATE", "fin-default", null, map(
                "templateKey", "fin-default", "displayName", "Standard chart of accounts",
                "selector", map(),
                "extraInputLines", java.util.List.of(),
                "extraDerivedLines", java.util.List.of(),
                "extraRatios", java.util.List.of(),
                "extractionMap", defaultExtractionMap()));

        // SME — adds promoter net worth (extra input) + asset-turnover & promoter-cover ratios.
        seedShipped("FINANCIAL_TEMPLATE", "fin-sme", null, map(
                "templateKey", "fin-sme", "displayName", "SME chart (promoter-aware)",
                "selector", map("segment", "SME"),
                "extraInputLines", java.util.List.of(
                        map("key", "PROMOTER_NET_WORTH", "label", "Promoter net worth (external)")),
                "extraDerivedLines", java.util.List.of(),
                "extraRatios", java.util.List.of(
                        finRatio("ASSET_TURNOVER", "Asset turnover (x)", "REVENUE / TOTAL_ASSETS"),
                        finRatio("PROMOTER_COVERAGE", "Promoter cover (x)", "PROMOTER_NET_WORTH / TOTAL_DEBT")),
                "extractionMap", defaultExtractionMap()));

        // MANUFACTURING — adds inventory + capacity-utilisation inputs, an inventory-days
        // derived line, and an asset-turnover ratio (resolved by sector).
        seedShipped("FINANCIAL_TEMPLATE", "fin-mfg", null, map(
                "templateKey", "fin-mfg", "displayName", "Manufacturing chart",
                "selector", map("sector", "MANUFACTURING"),
                "extraInputLines", java.util.List.of(
                        map("key", "INVENTORY", "label", "Inventory"),
                        map("key", "CAPACITY_UTIL_PCT", "label", "Capacity utilisation (%)")),
                "extraDerivedLines", java.util.List.of(
                        finDerived("INVENTORY_DAYS", "Inventory days", "INVENTORY / COGS * 365")),
                "extraRatios", java.util.List.of(
                        finRatio("ASSET_TURNOVER", "Asset turnover (x)", "REVENUE / TOTAL_ASSETS")),
                "extractionMap", defaultExtractionMap()));

        // CMA (Ind AS Schedule III working-capital) — RBI Credit Monitoring Arrangement chart.
        // Adds the Schedule-III current-asset/liability lines a CMA needs, the deterministic MPBF
        // (Tandon Method I & II) + working-capital-gap derived lines, and CMA turnover ratios.
        // Pure config-as-data — no engine branch (mirrors fin-mfg).
        //
        // Selector NOTE (collision safety): this pins the dedicated `CMA` segment, NOT
        // `WORKING_CAPITAL`. The CAM core-lending pack already owns segment=WORKING_CAPITAL with
        // `fin-working-capital`, and ModelResolveService breaks an equal-specificity tie on version
        // only — falling back to recordKey order, where "cma-schedule3" sorts BEFORE
        // "fin-working-capital" and would silently displace it for every working-capital deal.
        // Pinning `CMA` keeps this chart genuinely opt-in: it is resolved by a CMA assessment that
        // asks for it (segment=CMA / templateKey=cma-schedule3) and never auto-wins another slot.
        seedShipped("FINANCIAL_TEMPLATE", "cma-schedule3", null, map(
                "templateKey", "cma-schedule3", "displayName", "CMA / Ind AS Schedule III (working capital)",
                "selector", map("segment", "CMA"),
                "extraInputLines", java.util.List.of(
                        map("key", "INVENTORY", "label", "Inventory / stock (Sch III)"),
                        map("key", "BOOK_DEBTORS", "label", "Sundry debtors / receivables"),
                        map("key", "TRADE_CREDITORS", "label", "Sundry creditors / payables"),
                        map("key", "BANK_BORROWING_WC", "label", "Existing WC bank borrowing"),
                        map("key", "OTHER_CURRENT_LIABILITIES", "label", "Other current liabilities (excl. bank borrowing)")),
                "extraDerivedLines", java.util.List.of(
                        finDerived("WORKING_CAPITAL_GAP", "Working-capital gap", "CURRENT_ASSETS - OTHER_CURRENT_LIABILITIES"),
                        finDerived("MPBF_METHOD_I", "MPBF (Tandon Method I)", "0.75 * (CURRENT_ASSETS - OTHER_CURRENT_LIABILITIES)"),
                        finDerived("MPBF_METHOD_II", "MPBF (Tandon Method II)", "0.75 * CURRENT_ASSETS - OTHER_CURRENT_LIABILITIES")),
                "extraRatios", java.util.List.of(
                        finRatio("STOCK_TURNOVER", "Stock turnover (x)", "REVENUE / INVENTORY"),
                        finRatio("DEBTOR_DAYS", "Debtor days", "BOOK_DEBTORS / REVENUE * 365"),
                        finRatio("CREDITOR_DAYS", "Creditor days", "TRADE_CREDITORS / COGS * 365")),
                "extractionMap", defaultExtractionMap()));
    }

    /**
     * Default extraction-field-name → canonical INPUT taxonomy key mapping — seeded onto every
     * FINANCIAL_TEMPLATE so the doc-intel → spread bridge resolves the mapping FROM the governed
     * master. Mirrors origination-service's built-in fallback verbatim (parity: existing spreads
     * are unchanged). Derived lines (EBITDA, TOTAL_DEBT, …) are intentionally absent — the engine
     * computes them; {@code total_debt} seeds LONG_TERM_DEBT so the analyst splits before confirming.
     */
    private Map<String, Object> defaultExtractionMap() {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("revenue", "REVENUE"); m.put("sales", "REVENUE"); m.put("turnover", "REVENUE");
        m.put("total_revenue", "REVENUE"); m.put("annual_turnover", "REVENUE");
        m.put("cogs", "COGS"); m.put("cost_of_goods_sold", "COGS"); m.put("cost_of_sales", "COGS");
        m.put("operating_expenses", "OPERATING_EXPENSES"); m.put("opex", "OPERATING_EXPENSES");
        m.put("depreciation", "DEPRECIATION"); m.put("depreciation_amortisation", "DEPRECIATION");
        m.put("interest_expense", "INTEREST_EXPENSE"); m.put("finance_cost", "INTEREST_EXPENSE");
        m.put("interest", "INTEREST_EXPENSE");
        m.put("tax", "TAX"); m.put("tax_expense", "TAX");
        m.put("total_assets", "TOTAL_ASSETS");
        m.put("current_assets", "CURRENT_ASSETS");
        m.put("cash", "CASH"); m.put("cash_equivalents", "CASH");
        m.put("current_liabilities", "CURRENT_LIABILITIES");
        m.put("short_term_debt", "SHORT_TERM_DEBT"); m.put("st_debt", "SHORT_TERM_DEBT");
        m.put("long_term_debt", "LONG_TERM_DEBT"); m.put("lt_debt", "LONG_TERM_DEBT");
        m.put("term_debt", "LONG_TERM_DEBT");
        m.put("total_debt", "LONG_TERM_DEBT");
        m.put("current_portion_ltd", "CURRENT_PORTION_LTD");
        m.put("net_worth", "NET_WORTH"); m.put("networth", "NET_WORTH"); m.put("equity", "NET_WORTH");
        m.put("shareholders_equity", "NET_WORTH");
        m.put("cfo", "CFO"); m.put("cash_flow_operations", "CFO"); m.put("operating_cash_flow", "CFO");
        return m;
    }

    private void seedProjectionTemplates() {
        // PROJECTION_TEMPLATE — a multi-year proforma driver model. Each line's formula may
        // reference: a driver key (revenue_growth, …), base_<LINE> (base-year actual),
        // prev_<LINE> (prior projected year), or <LINE> (this year, computed in order).
        // Advisory: projections never move authoritative figures. Resolved by selector.
        seedShipped("PROJECTION_TEMPLATE", "proj-corp-v1", null, map(
                "templateKey", "proj-corp-v1",
                "displayName", "5-year corporate projection",
                "selector", map(),
                "horizonYears", 5,
                "drivers", java.util.List.of(
                        // The 4th arg is the Monte-Carlo volatility (σ-fraction), calibrated from
                        // industry feed / peer stats / historical trend — inert for the deterministic proforma.
                        projDriver("revenue_growth", "Revenue growth (YoY)", 0.10, 0.35),
                        projDriver("ebitda_margin", "EBITDA margin", 0.18, 0.15),
                        projDriver("interest_rate", "Interest rate on debt", 0.09, 0.12),
                        projDriver("amortisation_pct", "Debt amortisation / yr", 0.15, 0.10),
                        projDriver("tax_rate", "Tax rate", 0.25, 0.05),
                        projDriver("capex_pct_revenue", "Capex (% revenue)", 0.05, 0.30)),
                "lines", java.util.List.of(
                        projLine("REVENUE", "Revenue", "prev_REVENUE * (1 + revenue_growth)", "REVENUE"),
                        projLine("EBITDA", "EBITDA", "REVENUE * ebitda_margin", "EBITDA"),
                        projLine("DEBT", "Total debt (closing)", "prev_DEBT * (1 - amortisation_pct)", "TOTAL_DEBT"),
                        projLine("INTEREST", "Interest expense", "prev_DEBT * interest_rate", null),
                        projLine("TAX", "Tax", "(EBITDA - INTEREST) * tax_rate", null),
                        projLine("PAT", "Profit after tax", "EBITDA - INTEREST - TAX", null),
                        projLine("CAPEX", "Capex", "REVENUE * capex_pct_revenue", null),
                        projLine("CFO", "Operating cash flow", "EBITDA - TAX", "CFO"),
                        projLine("DEBT_SERVICE", "Debt service", "INTEREST + prev_DEBT * amortisation_pct", null),
                        projLine("DSCR", "Projected DSCR", "CFO / DEBT_SERVICE", null))));
    }

    private Map<String, Object> projDriver(String key, String label, double dflt) {
        return map("key", key, "label", label, "defaultValue", dflt);
    }

    /** Projection driver with a Monte-Carlo {@code volatility} (σ-fraction) for the stochastic overlay. */
    private Map<String, Object> projDriver(String key, String label, double dflt, double volatility) {
        return map("key", key, "label", label, "defaultValue", dflt, "volatility", volatility);
    }

    /** A projected line. {@code seedFrom} names the base-year actual line that seeds prev_/base_ (null = computed only). */
    private Map<String, Object> projLine(String key, String label, String formula, String seedFrom) {
        Map<String, Object> m = map("key", key, "label", label, "formula", formula);
        if (seedFrom != null) m.put("seedFrom", seedFrom);
        return m;
    }

    private Map<String, Object> finRatio(String key, String label, String formula) {
        return map("key", key, "label", label, "formula", formula);
    }

    private Map<String, Object> finDerived(String key, String label, String formula) {
        return map("key", key, "label", label, "formula", formula);
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> corporateRatingModel(String modelKey, String displayName,
                                                     Map<String, Object> selector,
                                                     boolean sectorExtra, boolean masterDrivenEsg) {
        // Qualitative parameters are STANDALONE — not fed by another module, so the model's
        // advisory recommender scores them (prompt grounds each one); a human reviews.
        java.util.List<Object> qualQuestions = new java.util.ArrayList<>(java.util.List.of(
                withSource(dropdown("mgmt_quality", "Management quality & track record", 0.30, true, null,
                        opt("Strong", 90), opt("Adequate", 60), opt("Weak", 30)),
                        standaloneSrc("Assess management depth, succession, governance and delivery vs. prior plans.")),
                withSource(dropdown("business_profile", "Business & operating profile", 0.25, true, null,
                        opt("Diversified / resilient", 90), opt("In line with peers", 60),
                        opt("Concentrated / fragile", 30)),
                        standaloneSrc("Assess scale, diversification and operating resilience.")),
                // Conditional/visibility: only asked when management is not Weak.
                withSource(dropdown("succession", "Succession & key-person depth", 0.15, false,
                        "mgmt_quality != 'Weak'",
                        opt("Deep bench", 85), opt("Adequate", 55), opt("Key-person risk", 25)),
                        standaloneSrc("Assess succession planning and key-person concentration.")),
                // Iterative/repeating group: capture related-party exposures.
                iterative("related_parties", "Related-party exposures", 0, 8,
                        field("name", "INPUT", "Counterparty"),
                        field("amount", "NUMBER", "Amount (INR m)"))));
        if (masterDrivenEsg) {
            // Master-driven dropdown: options come from the ESG_BAND master at render time.
            qualQuestions.add(withSource(dropdownFromMaster("esg_band", "ESG posture", 0.15, false, "ESG_BAND"),
                    standaloneSrc("Assess governance independence, disclosure quality and material ESG risk.")));
        } else {
            qualQuestions.add(withSource(dropdown("esg_band", "Governance & ESG", 0.15, false, null,
                    opt("Leading", 85), opt("Adequate", 55), opt("Weak", 25)),
                    standaloneSrc("Assess governance independence, disclosure quality and material ESG risk.")));
        }
        if (sectorExtra) {
            qualQuestions.add(number("capacity_utilisation", "Capacity utilisation (%)", 0.10, false,
                    band("min", 85, 90), band("min", 65, 60), band("min", 0, 30)));
        }

        // Quantitative parameters are MODULE-sourced — pulled from the spreading module's ratios.
        java.util.List<Object> quantQuestions = java.util.List.of(
                withSource(number("leverage", "Net leverage (Net debt / EBITDA, x)", 0.40, true,
                        band("max", 2.0, 90), band("max", 3.5, 60), band("max", 99, 30)),
                        moduleSrc("RATIO:NET_LEVERAGE")),
                withSource(number("dscr", "DSCR (x)", 0.35, true,
                        band("min", 1.5, 90), band("min", 1.25, 60), band("min", 0, 30)),
                        moduleSrc("RATIO:DSCR")),
                withSource(number("current_ratio", "Current ratio (x)", 0.25, false,
                        band("min", 1.5, 90), band("min", 1.1, 60), band("min", 0, 30)),
                        moduleSrc("RATIO:CURRENT_RATIO")));

        Map<String, Object> model = map(
                "modelKey", modelKey,
                "displayName", displayName,
                "selector", selector,
                "constraints", map("minAnswered", 4, "maxAnswered", 40,
                        "mandatory", java.util.List.of("mgmt_quality", "business_profile", "leverage", "dscr")),
                "scoring", map("bands", java.util.List.of(
                        map("band", "STRONG", "min", 67),
                        map("band", "ADEQUATE", "min", 45),
                        map("band", "WEAK", "min", 0))),
                "sections", java.util.List.of(
                        map("key", "QUALITATIVE", "kind", "QUALITATIVE", "label", "Qualitative assessment",
                                "weight", 0.4, "questions", qualQuestions),
                        map("key", "QUANTITATIVE", "kind", "QUANTITATIVE", "label", "Quantitative ratios",
                                "weight", 0.6, "questions", quantQuestions)));
        return model;
    }

    private Map<String, Object> smeRatingModel() {
        return map(
                "modelKey", "sme-rating-v1",
                "displayName", "SME Rating Model",
                "selector", map("segment", "SME"),
                "constraints", map("minAnswered", 2, "maxAnswered", 20,
                        "mandatory", java.util.List.of("promoter_strength", "leverage")),
                "scoring", map("bands", java.util.List.of(
                        map("band", "STRONG", "min", 67),
                        map("band", "ADEQUATE", "min", 45),
                        map("band", "WEAK", "min", 0))),
                "sections", java.util.List.of(
                        map("key", "QUALITATIVE", "kind", "QUALITATIVE", "label", "Promoter & business",
                                "weight", 0.5, "questions", java.util.List.of(
                                        withSource(dropdown("promoter_strength", "Promoter strength", 0.6, true, null,
                                                opt("Strong", 90), opt("Adequate", 60), opt("Weak", 30)),
                                                standaloneSrc("Assess promoter capability, commitment and track record.")),
                                        withSource(dropdown("banking_conduct", "Banking conduct", 0.4, false, null,
                                                opt("Clean", 85), opt("Minor irregularities", 55),
                                                opt("Adverse", 25)),
                                                standaloneSrc("Assess account conduct, cheque returns and covenant history.")))),
                        map("key", "QUANTITATIVE", "kind", "QUANTITATIVE", "label", "Financials",
                                "weight", 0.5, "questions", java.util.List.of(
                                        withSource(number("leverage", "Net leverage (x)", 1.0, true,
                                                band("max", 3.0, 90), band("max", 4.5, 60), band("max", 99, 30)),
                                                moduleSrc("RATIO:NET_LEVERAGE"))))));
    }

    // ---- question builders ----

    @SafeVarargs
    private final Map<String, Object> dropdown(String key, String label, double weight, boolean required,
                                         String visibleWhen, Map<String, Object>... options) {
        Map<String, Object> q = map("key", key, "type", "DROPDOWN", "label", label,
                "weight", weight, "required", required,
                "options", java.util.List.of((Object[]) options));
        if (visibleWhen != null) q.put("visibleWhen", visibleWhen);
        return q;
    }

    private Map<String, Object> dropdownFromMaster(String key, String label, double weight,
                                                   boolean required, String masterType) {
        return map("key", key, "type", "DROPDOWN", "label", label, "weight", weight,
                "required", required, "optionsFromMaster", masterType);
    }

    @SafeVarargs
    private final Map<String, Object> number(String key, String label, double weight, boolean required,
                                       Map<String, Object>... scoreBands) {
        return map("key", key, "type", "NUMBER", "label", label, "weight", weight,
                "required", required, "scoreBands", java.util.List.of((Object[]) scoreBands));
    }

    @SafeVarargs
    private final Map<String, Object> iterative(String key, String label, int min, int max,
                                          Map<String, Object>... itemFields) {
        return map("key", key, "type", "ITERATIVE", "label", label, "weight", 0.0,
                "required", false, "min", min, "max", max,
                "itemFields", java.util.List.of((Object[]) itemFields));
    }

    private Map<String, Object> field(String key, String type, String label) {
        return map("key", key, "type", type, "label", label);
    }

    private Map<String, Object> opt(String label, double score) {
        return map("label", label, "score", score);
    }

    /** Attach a parameter source to a question and return it (fluent). */
    private Map<String, Object> withSource(Map<String, Object> q, Map<String, Object> source) {
        q.put("source", source);
        return q;
    }

    /** MODULE source: the parameter's value comes from another CPS module/screen ({@code namespace:key}). */
    private Map<String, Object> moduleSrc(String ref) {
        return map("kind", "MODULE", "ref", ref);
    }

    /** STANDALONE source: no upstream module — scored by the model's advisory recommender (prompt grounds it). */
    private Map<String, Object> standaloneSrc(String prompt) {
        return map("kind", "STANDALONE", "prompt", prompt);
    }

    /** A numeric score band: {@code edge} is "min" or "max", {@code threshold} the bound, {@code score} the award. */
    private Map<String, Object> band(String edge, double threshold, double score) {
        return map(edge, threshold, "score", score);
    }

    private void seedActor(String actor, String displayName, String... roles) {
        seedShipped("ACTOR_ROLE", actor, null,
                map("displayName", displayName, "roles", java.util.List.of(roles)));
    }

    private void seedBenchmark(String code, String currency, double currentRate, String displayName) {
        seedShipped("BENCHMARK", code, null,
                map("displayName", displayName, "currency", currency, "currentRate", currentRate,
                        "history", java.util.List.of(
                                map("asOf", java.time.LocalDate.now().minusMonths(6).toString(),
                                        "rate", currentRate - 0.0025),
                                map("asOf", java.time.LocalDate.now().minusMonths(3).toString(),
                                        "rate", currentRate - 0.0010),
                                map("asOf", java.time.LocalDate.now().toString(),
                                        "rate", currentRate))));
    }

    private Map<String, Object> hier(String group, String subGroup, String type, String subType, double rw, String valMethod) {
        return map("group", group, "subGroup", subGroup, "type", type, "subType", subType,
                "riskWeight", rw, "valuationMethod", valMethod);
    }

    /** A dated FX point: rate is units of the INR base per 1 unit of {@code currency}. */
    private void seedFxRate(String currency, String asOf, double rateToInr) {
        seedShipped("FX_RATE", currency + "@" + asOf, null,
                map("currency", currency, "asOf", asOf, "base", "INR", "rateToInr", rateToInr));
    }

    private static Map<String, Object> map(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i < kv.length; i += 2) {
            m.put((String) kv[i], kv[i + 1]);
        }
        return m;
    }

    /**
     * One TNC_MASTER payload. Carries {@code title} + {@code body} (the requested structure) and
     * {@code text} (== body) + {@code appliesTo} for backward compatibility with the existing
     * DocGenService add-clause / list-clause paths, which read {@code text} / {@code appliesTo}.
     */
    private static Map<String, Object> tnc(String title, String appliesTo, String body) {
        return map("title", title, "body", body, "text", body, "appliesTo", appliesTo);
    }

    /**
     * Canonical wholesale-credit clause library appended to TNC_MASTER (REGISTERED_MORTGAGE stays
     * as-is above). These are real facility/sanction clauses selectable via the doc-generation
     * clause-surgery API; each is a maker-checker master record like every other master.
     */
    private void seedTncLibrary() {
        seedShipped("TNC_MASTER", "DRAWDOWN_MECHANICS", null, tnc(
                "Drawdown mechanics", "ALL",
                "The Borrower shall avail the Facility by irrevocable drawdown request delivered at least two "
                + "Business Days before the drawdown date, specifying the amount and value date, and subject to the "
                + "satisfaction of all conditions precedent, the accuracy of the representations on the drawdown date "
                + "and no Event of Default being continuing."));
        seedShipped("TNC_MASTER", "INTEREST_AND_DEFAULT_INTEREST", null, tnc(
                "Interest and default interest", "ALL",
                "Interest accrues on the daily outstanding at the applicable rate on an actual/365 basis, payable "
                + "monthly in arrears. Default interest of 2.00% per annum above the applicable rate accrues on any "
                + "overdue amount from the due date until payment and is compounded at monthly rests."));
        seedShipped("TNC_MASTER", "SECURITY_CREATION_CERSAI_ROC", null, tnc(
                "Security creation & charge registration (CERSAI/ROC)", "SECURED",
                "The Borrower shall create and perfect a first-ranking charge over the secured assets prior to first "
                + "drawdown, register the charge with the Registrar of Companies (Form CHG-1) and on the CERSAI "
                + "portal under SARFAESI, and deliver evidence of registration to the Lender."));
        seedShipped("TNC_MASTER", "INSURANCE_BANK_CLAUSE", null, tnc(
                "Insurance with bank clause", "SECURED",
                "The Borrower shall keep the charged assets comprehensively insured for full reinstatement value "
                + "against all usual risks with the Lender named as loss payee / mortgagee (bank clause), assign the "
                + "policies to the Lender, and furnish evidence of renewal on each due date."));
        seedShipped("TNC_MASTER", "FINANCIAL_COVENANTS", null, tnc(
                "Financial covenants", "ALL",
                "The Borrower shall maintain, and test at the agreed frequency, the financial covenants specified in "
                + "the credit decision (including debt-service coverage, leverage and current-ratio covenants) and "
                + "certify compliance in each compliance certificate; the Lender's recomputation prevails on a "
                + "discrepancy."));
        seedShipped("TNC_MASTER", "INFORMATION_COVENANTS", null, tnc(
                "Information covenants", "ALL",
                "The Borrower shall furnish audited financial statements within 180 days of each financial year-end, "
                + "management accounts and a covenant compliance certificate at the agreed frequency, the annual "
                + "business plan, and shall promptly notify the Lender of any material litigation, regulatory action "
                + "or event of default."));
        seedShipped("TNC_MASTER", "EVENTS_OF_DEFAULT", null, tnc(
                "Events of default", "ALL",
                "Each of the following is an Event of Default: non-payment when due; breach of covenant uncured "
                + "within the cure period; misrepresentation; insolvency or inability to pay debts; cross-default; "
                + "invalidity of any Security Document; and any material adverse change. On an Event of Default the "
                + "Lender may declare the Facility immediately due and payable and enforce its security."));
        seedShipped("TNC_MASTER", "CROSS_DEFAULT", null, tnc(
                "Cross-default", "ALL",
                "An Event of Default occurs if any financial indebtedness of the Borrower or a guarantor is not paid "
                + "when due after any grace period, or becomes (or becomes capable of being declared) due before its "
                + "stated maturity by reason of a default, or any commitment for such indebtedness is cancelled or "
                + "suspended by a creditor by reason of a default."));
        seedShipped("TNC_MASTER", "REPRESENTATIONS_AND_WARRANTIES", null, tnc(
                "Representations and warranties", "ALL",
                "The Borrower represents that it is duly incorporated with full power to enter into the facility "
                + "documentation, that its obligations are legal, valid, binding and enforceable, that its financial "
                + "statements fairly present its position, that no Event of Default is continuing and that no material "
                + "litigation is pending or threatened."));
        seedShipped("TNC_MASTER", "CONDITIONS_PRECEDENT", null, tnc(
                "Conditions precedent", "ALL",
                "The Lender's obligation to permit the first drawdown is subject to receipt, in form and substance "
                + "satisfactory to it, of the executed facility and security documentation, constitutional documents "
                + "and authorising resolutions, evidence of security perfection and insurance, KYC, and payment of "
                + "all fees then due."));
        seedShipped("TNC_MASTER", "CONDITIONS_SUBSEQUENT", null, tnc(
                "Conditions subsequent", "ALL",
                "The Borrower shall satisfy, within the periods specified in the facility documentation, the "
                + "conditions subsequent (including registration of charges, delivery of original title documents, "
                + "and filing of statutory forms); failure to do so within the stipulated period is an Event of "
                + "Default."));
        seedShipped("TNC_MASTER", "FEES_AND_CHARGES", null, tnc(
                "Fees and charges", "ALL",
                "The Borrower shall pay the processing, commitment, documentation, agency and other fees per the "
                + "Lender's schedule of charges, together with all stamp duty, registration charges and applicable "
                + "taxes, and shall gross up any payment subject to a required deduction of tax."));
        seedShipped("TNC_MASTER", "PREPAYMENT", null, tnc(
                "Prepayment", "ALL",
                "The Borrower may prepay in whole or in part on not less than seven Business Days' notice together "
                + "with accrued interest, any prepayment premium and break costs; amounts prepaid on a term facility "
                + "may not be redrawn. Mandatory prepayment applies on specified events including change of control "
                + "or material asset disposal."));
        seedShipped("TNC_MASTER", "SET_OFF", null, tnc(
                "Set-off", "ALL",
                "The Lender may combine or consolidate the Borrower's accounts and set off any matured obligation of "
                + "the Borrower against any obligation of the Lender to the Borrower, applying any applicable rate of "
                + "exchange, and shall notify the Borrower promptly after doing so."));
        seedShipped("TNC_MASTER", "ASSIGNMENT_AND_NOVATION", null, tnc(
                "Assignment and novation", "ALL",
                "The Borrower shall not assign or transfer its rights or obligations without the Lender's prior "
                + "written consent. The Lender may assign, transfer, novate or grant a participation in its rights and "
                + "obligations to any bank, financial institution or other person and may disclose reasonably "
                + "required information to a prospective transferee."));
        seedShipped("TNC_MASTER", "GOVERNING_LAW_AND_JURISDICTION", null, tnc(
                "Governing law and jurisdiction", "ALL",
                "The facility documentation and any non-contractual obligations arising out of it are governed by the "
                + "laws of the Lender's jurisdiction, and the parties submit to the exclusive jurisdiction of the "
                + "courts at the Lender's head office, save that the Lender may enforce its security in any court of "
                + "competent jurisdiction."));
        seedShipped("TNC_MASTER", "INDEMNITY", null, tnc(
                "Indemnity", "ALL",
                "The Borrower shall indemnify the Lender on demand against any loss, cost, claim, liability or expense "
                + "(including legal fees) incurred as a consequence of an Event of Default, a drawdown not made by "
                + "reason of the Borrower's default, any funding break cost, or the enforcement or preservation of the "
                + "Lender's rights."));
        seedShipped("TNC_MASTER", "FORCE_MAJEURE", null, tnc(
                "Force majeure", "ALL",
                "Neither party is liable for any failure or delay in performing its obligations (other than a payment "
                + "obligation) to the extent caused by an event beyond its reasonable control, provided it notifies "
                + "the other party and uses reasonable endeavours to mitigate; a payment obligation is never excused "
                + "by force majeure."));
        seedShipped("TNC_MASTER", "CONFIDENTIALITY", null, tnc(
                "Confidentiality", "ALL",
                "Each party shall keep confidential all non-public information received from the other in connection "
                + "with the facilities and shall not disclose it save to its officers, advisers, regulators and "
                + "permitted assignees on a need-to-know basis, or as required by law or by a competent court or "
                + "regulator."));
        seedShipped("TNC_MASTER", "NEGATIVE_PLEDGE", null, tnc(
                "Negative pledge", "ALL",
                "The Borrower shall not create or permit to subsist any charge, lien, mortgage or other encumbrance "
                + "over its assets, nor dispose of any secured asset otherwise than in the ordinary course, without "
                + "the Lender's prior written consent."));
        seedShipped("TNC_MASTER", "END_USE_OF_FUNDS", null, tnc(
                "End-use of funds", "ALL",
                "The Borrower shall utilise the Facility solely for the sanctioned purpose, shall not divert the "
                + "proceeds to any group entity or to capital-market / speculative purposes, and shall furnish an "
                + "end-use certificate from its statutory auditor when required by the Lender."));
        seedShipped("TNC_MASTER", "CONTINUING_GUARANTEE", null, tnc(
                "Continuing guarantee", "GUARANTEE",
                "The Guarantee is a continuing guarantee for the whole of the Borrower's obligations, is independent "
                + "of and additional to any security, is not discharged by any variation, indulgence or release, and "
                + "the Guarantor waives any right to require the Lender first to proceed against the Borrower or to "
                + "enforce any security."));
    }
}
