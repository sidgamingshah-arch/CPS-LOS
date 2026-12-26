package com.helix.config.api;

import com.helix.config.entity.MasterRecord;
import com.helix.config.service.AutoscoringMapValidator;
import com.helix.config.service.CpConfigValidator;
import com.helix.config.service.MasterDataService;
import com.helix.config.service.ModelDefinitionValidator;
import com.helix.config.service.TemplateFormulaValidator;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

/**
 * Generic master-maintenance API (front-end CRUD + maker-checker + bulk).
 * Every "X Master" in the platform is a {@code masterType} over this controller.
 *
 * <p><b>X-Actor is REQUIRED on every write, with no default.</b> A header-less submit / bulk /
 * approve / reject used to be attributed to {@code master.maker} / {@code master.checker} — two names
 * no directory holds — so two header-less calls satisfied maker != checker on any master, including
 * the RBAC posture. A missing header is now 400 (Spring), and an invisible-only one is 400 from
 * {@link MasterDataService}. The governance-control types additionally need a governed human on both
 * sides ({@link com.helix.config.service.GovernanceControlAuthority}).</p>
 */
@RestController
@RequestMapping("/api/masters")
public class MasterController {

    /** Status a maker-submitted record sits in until a checker acts (MasterDataService). */
    private static final String PENDING_APPROVAL = "PENDING_APPROVAL";

    private final MasterDataService masters;
    private final TemplateFormulaValidator formulas;
    private final ModelDefinitionValidator models;
    private final CpConfigValidator cpConfig;
    private final AutoscoringMapValidator autoscoringMaps;
    private final com.helix.config.service.NomenclatureValidator nomenclature;
    private final com.helix.config.service.LlmEgressAllowlistValidator egressAllowlist;
    private final com.helix.config.service.RatingSystemMasterValidator ratingSystems;
    private final com.helix.config.service.AiMeasurementMasterValidator aiMeasurement;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.config.service.IslamicFacilityMasterValidator islamicFacilities;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.config.service.BrandingValidator branding;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.config.service.DocumentValidityRuleValidator validityRules;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.config.service.OpportunityScoringValidator opportunityScoring;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.config.service.ExternalDataMasterValidator externalData;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.config.service.DataProtectionMasterValidator dataProtection;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.config.service.NotificationGovernanceValidator notificationGovernance;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.config.service.DecisioningMasterValidator decisioning;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.config.service.IndividualIdentityPolicyValidator individualIdentity;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.config.service.ReportScheduleValidator reportSchedules;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.config.service.OrgStructureValidator orgStructure;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.config.service.LanguageMasterValidator language;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.config.security.SecurityMasterValidator security;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.config.service.JurisdictionAvailabilityValidator jurisdictionAvailability;

    public MasterController(MasterDataService masters, TemplateFormulaValidator formulas,
                            ModelDefinitionValidator models, CpConfigValidator cpConfig,
                            AutoscoringMapValidator autoscoringMaps,
                            com.helix.config.service.NomenclatureValidator nomenclature,
                            com.helix.config.service.LlmEgressAllowlistValidator egressAllowlist,
                            com.helix.config.service.RatingSystemMasterValidator ratingSystems,
                            com.helix.config.service.AiMeasurementMasterValidator aiMeasurement) {
        this.masters = masters;
        this.formulas = formulas;
        this.models = models;
        this.cpConfig = cpConfig;
        this.autoscoringMaps = autoscoringMaps;
        this.nomenclature = nomenclature;
        this.egressAllowlist = egressAllowlist;
        this.ratingSystems = ratingSystems;
        this.aiMeasurement = aiMeasurement;
    }

    /**
     * The payload gate for the master families whose payload IS a control rather than a label —
     * formula-carrying templates and scoring-model definitions (the deterministic figure path), and
     * {@code CP_MASTER} (the pre-disbursement gate's own content: a template that seeds zero
     * conditions, or two conditions under one code, breaks a drawdown control). Every validator is a
     * no-op for the types it does not own, so this is safe to call unconditionally, and all of them
     * reject (400, naming the offending key) rather than repair.
     */
    private void gate(String masterType, String recordKey, Map<String, Object> payload) {
        formulas.validate(masterType, recordKey, payload);
        models.validate(masterType, recordKey, payload);
        cpConfig.validate(masterType, recordKey, payload);
        // Theme T: a FACILITY_MASTER record for an Islamic contract (MURABAHA / IJARA / MUSHARAKA, or an alias) is FUND_BASED.
        if (islamicFacilities != null) islamicFacilities.validate(masterType, recordKey, payload);
        // AUTOSCORING_MAP decides which Auto-scoring answer a human is shown on a scoring-model
        // question (module step 3a): a map onto a module-sourced figure, a label the question does
        // not have, or an inverted option order is refused here.
        autoscoringMaps.validate(masterType, recordKey, payload);
        // NOMENCLATURE renames a term on every screen: a blank / markup name or a term two records claim is refused.
        nomenclature.validate(masterType, recordKey, payload);
        // LLM_EGRESS_ALLOWLIST approves the hosts a model / OCR call may reach (Theme C2): one exact host per
        // record, a channel list and a purpose — never a pattern, a URL or a wildcard.
        egressAllowlist.validate(masterType, recordKey, payload);
        // D1 / D2: the rating system of record, the system definition and its field map, the account-conduct
        // metric definitions and the EWS triggers that name a conduct metric.
        ratingSystems.validate(masterType, recordKey, payload);
        // LLM_PRICE (C4: a governed price per provider + model label) and EVAL_ACCEPTANCE (C5: the harness thresholds).
        aiMeasurement.validate(masterType, recordKey, payload);
        // DOCUMENT_VALIDITY_RULE decides when a valuation report is stale, an insurance policy expired or a sanction
        // letter lapsed (E1 gap report): a basis, its day count and the labels its date is read beside are required.
        if (validityRules != null) validityRules.validate(masterType, recordKey, payload);
        // U2 lane e: CHARGE_SCHEDULE (flat / % of the facility amount / slab, min / max, tax code, a segment / facility
        // type `when`) and TAX_RATE (a rate in [0, 1)); closed keys, money always with its currency.
        com.helix.common.charges.ChargeSchedulePolicy.validate(masterType, recordKey, payload);
        // OPPORTUNITY_SCORING weighs the RM book's next-best-action factors (F4): known factors only, positive weights
        // summing to 100, thresholds in range, a conduct / EWS penalty with its severities, ordered bands, a plain
        // true / false value-chain lead switch.
        if (opportunityScoring != null) opportunityScoring.validate(masterType, recordKey, payload);
        // Theme Q: SERVICING_POLICY (schedule methods / caps, the servicing amendment switches — only a built type may be
        // enabled — the settlement waivers, never PRINCIPAL, and the quote's day count, fee and window).
        com.helix.common.facility.ServicingPolicy.validate(masterType, recordKey, payload);
        com.helix.common.facility.GuaranteeSchemePolicy.validate(masterType, recordKey, payload);   // U4c: GUARANTEE_SCHEME
        com.helix.common.facility.AgencyPanelPolicy.validate(masterType, recordKey, payload);   // U4c: agency empanelment
        // U1 lane c: PROJECTION_VALIDATION_POLICY (closed keys, every line's class has a tolerance, no duplicate line).
        com.helix.common.policy.ProjectionValidationPolicy.validate(masterType, recordKey, payload);
        com.helix.common.dms.esign.EsignProviderPolicy.validate(masterType, recordKey, payload);   // U4 lane b
        com.helix.common.dms.esign.EsignPolicy.validate(masterType, recordKey, payload);           // U4 lane b
        // D3 / E2: EXTERNAL_DATA_PROVIDER (domain, licence, coverage, quota, unit cost, refresh policy, approved, the
        // exact host the DATA egress channel must also approve), EXTERNAL_DATA_ROUTING (the governed fallback order of
        // a domain's providers) and REPORT_INTEL_POLICY (third-party report variance thresholds).
        if (externalData != null) externalData.validate(masterType, recordKey, payload);
        // G3 / E3: PROCESSING_PURPOSE, CONSENT_RECORD (an ACTIVE purpose, evidence, withdrawal after consent),
        // RETENTION_RULE (never acting before its own legal obligation ends), LEGAL_HOLD, PII_MASKING_POLICY and the
        // TRANSLATION_GLOSSARY language pairs.
        if (dataProtection != null) dataProtection.validate(masterType, recordKey, payload);
        // U2c: OCR_LANGUAGES (one DEFAULT record, one to five codes from the closed ISO 639-1 -> tesseract table).
        com.helix.common.lang.OcrLanguages.validate(masterType, recordKey, payload);
        // Theme J: APPLICANT_CHANNEL_PREFERENCE (EMAIL / SMS with an address for each) and SLA_NOTICE_POLICY (the
        // about-to-breach share of slaHours, strictly between 0 and 1, and the reminder cadence / cap).
        if (notificationGovernance != null) notificationGovernance.validate(masterType, recordKey, payload);
        // Theme N: BRANDING (one DEFAULT record: product name, a stored PNG / JPEG logo, Studio palette tokens with WCAG AA
        // text contrast; the provenance lanes and any remote reference refused).
        if (branding != null) branding.validate(masterType, recordKey, payload);
        // U1 lane d: NARRATIVE_METRIC_TERMS (the figure-attribution check's terms: package keys, terms named once,
        // rounding and window in range).
        com.helix.common.llm.NarrativeMetricTerms.validate(masterType, recordKey, payload);
        // Theme K / H: the reason-code lists, ELIGIBILITY_POLICY criteria and AUTO_DECISION_SUSPENSION records.
        if (decisioning != null) decisioning.validate(masterType, recordKey, payload);
        // Theme P: INDIVIDUAL_IDENTITY_POLICY (ID types, document kinds, validity, online checks against their domains).
        if (individualIdentity != null) individualIdentity.validate(masterType, recordKey, payload);
        // Week U2 (lane f): COMMITTEE_MEETING_POLICY (the agenda cap 1..100 and the advisory narrative switch; closed keys).
        com.helix.common.committee.CommitteeMeetingPolicy.validate(masterType, recordKey, payload);
        // U4 lane a: FILING_ENDPOINT (a charge registry endpoint: https, its exact host, registry kind, jurisdictions, SYNC).
        com.helix.common.filing.FilingEndpointPolicy.validate(masterType, recordKey, payload);
        // U4 lane a: CHARGE_FILING_RULE (a statutory filing window in calendar days per registry kind and jurisdiction).
        com.helix.common.filing.ChargeFilingRulePolicy.validate(masterType, recordKey, payload);
        // Theme M: REPORT_SCHEDULE (an ACTIVE REPORT_DEFINITION, a DAILY / WEEKLY / MONTHLY cadence, recipient ROLES only).
        if (reportSchedules != null) reportSchedules.validate(masterType, recordKey, payload);
        // U5 lane e: DASHBOARD_DEFINITION (closed keys, 1-12 KPI / TABLE / BAR widgets, the grid, the engine's vocabulary).
        com.helix.common.report.DashboardDefinitionPolicy.validate(masterType, recordKey, payload);
        // U1a: JURISDICTION_AVAILABILITY (a jurisdiction profile's key, exactly {onboarding: boolean}; global, MasterDataService).
        if (jurisdictionAvailability != null) jurisdictionAvailability.validate(masterType, recordKey, payload);
        // Theme O: LANGUAGE (one active default, ltr / rtl, a script), UI_TRANSLATION and the <EVENT>_APPLICANT_<LANG> templates.
        if (language != null) language.validate(masterType, recordKey, payload);
        // Theme R: LOGIN_POLICY (lockout threshold / window, the session cap, client token life, step-up) and
        // API_CLIENT (a client's owner, route scopes, rate tier and expiry; never a secret).
        if (security != null) security.validate(masterType, recordKey, payload);
        com.helix.common.ingest.ChannelIntakePolicy.validate(masterType, recordKey, payload);
        com.helix.common.export.CbsEndpointPolicy.validate(masterType, recordKey, payload);
        // Week U3 (lane d): AA_CONSENT_POLICY (closed keys; purposes, FI types and which are landable, fetch types, caps).
        com.helix.common.ingest.AaConsentPolicy.validate(masterType, recordKey, payload);
        // Org hierarchy I (U1): ORG_STRUCTURE (ordered levels, BRANCH among them) and ORG_UNIT (one root, an ACTIVE parent
        // exactly one level up, no cycle, no retiring a unit with active children), and ACTOR_ROLE's optional orgUnit.
        com.helix.common.org.OrgStructurePolicy.validate(masterType, recordKey, payload);
        if (orgStructure != null) orgStructure.validate(masterType, recordKey, payload);
    }

    @GetMapping("/{type}")
    public List<MasterRecord> listActive(@PathVariable String type) {
        return masters.listActive(type);
    }

    @GetMapping("/{type}/{key}")
    public MasterRecord active(@PathVariable String type, @PathVariable String key,
                               @RequestParam(required = false) String jurisdiction) {
        // Jurisdiction-aware resolution when supplied (override → default → fallback);
        // otherwise the jurisdiction-agnostic default.
        return (jurisdiction == null || jurisdiction.isBlank())
                ? masters.active(type, key)
                : masters.resolve(type, key, jurisdiction);
    }

    @GetMapping("/{type}/{key}/history")
    public List<MasterRecord> history(@PathVariable String type, @PathVariable String key) {
        return masters.history(type, key);
    }

    @GetMapping("/queue/pending")
    public List<MasterRecord> pending() {
        return masters.pendingQueue();
    }

    /** Maker submits a record for approval. */
    @PostMapping("/{type}")
    public MasterRecord submit(@PathVariable String type, @RequestBody Map<String, Object> body,
                               @RequestHeader("X-Actor") String actor) {
        String key = String.valueOf(body.get("recordKey"));
        // Identity BEFORE the payload gate: who may make this change is answered first (400 for an
        // unnamed maker; 403 for an ungoverned one on a governance-control type), so a refused maker
        // never learns anything from payload validation.
        masters.requireMaker(type, key, actor);
        String jur = body.get("jurisdiction") == null ? null : String.valueOf(body.get("jurisdiction"));
        // Optional maker rationale ("comment"/"rationale") for the change — persisted &
        // audited, never merged into the payload.
        Object rat = body.get("comment") != null ? body.get("comment") : body.get("rationale");
        String comment = rat == null ? null : String.valueOf(rat);
        @SuppressWarnings("unchecked")
        Map<String, Object> payload = body.get("payload") instanceof Map<?, ?> p ? (Map<String, Object>) p : Map.of();
        // Payload gate BEFORE the record is versioned: a formula-carrying master
        // (FINANCIAL_TEMPLATE / PROJECTION_TEMPLATE) whose formulas would silently resolve to 0,
        // or a MODEL_DEFINITION whose scorecard would silently score fewer parameters than it
        // declares, is rejected 400 here, naming the offending key — never persisted, never
        // approved, never able to move a deterministic figure. A no-op for every other type.
        gate(type, key, payload);
        return masters.submit(type, key, jur, payload, actor, comment);
    }

    @PostMapping("/{type}/bulk")
    public List<MasterRecord> bulk(@PathVariable String type, @RequestBody List<Map<String, Object>> rows,
                                   @RequestHeader("X-Actor") String actor) {
        // Same gates on the spreadsheet path — identity, then every row's payload, all up-front so
        // the whole bulk fails before a single audit event is written for it.
        for (Map<String, Object> row : rows) masters.requireMaker(type, String.valueOf(row.get("recordKey")), actor);
        for (Map<String, Object> row : rows) {
            @SuppressWarnings("unchecked")
            Map<String, Object> payload = row.get("payload") instanceof Map<?, ?> p
                    ? (Map<String, Object>) p : Map.of();
            gate(type, String.valueOf(row.get("recordKey")), payload);
        }
        return masters.bulkSubmit(type, rows, actor);
    }

    @PostMapping("/records/{id}/approve")
    public MasterRecord approve(@PathVariable Long id, @RequestParam(required = false) String comment,
                                @RequestHeader("X-Actor") String actor) {
        // The checker's gate too, not only the maker's: a formula-carrying, model-definition or
        // CP_MASTER record that was already sitting in the pending queue (submitted before this
        // validation existed, or by a path that bypassed it) must not be approvable into ACTIVE with
        // a formula that would silently resolve to 0, a scorecard that would silently drop
        // parameters, or a CP template that would seed a drawdown gate nothing can satisfy. A no-op
        // for every other type. The checker's own finding list is GET /api/cp-config/review/{id} —
        // this refusal is the backstop, not the explanation.
        // Applied only to a record that is genuinely approvable, so the service's own
        // not-pending (409) and maker≠checker (403) answers still take precedence.
        MasterRecord record = masters.get(id);
        if (PENDING_APPROVAL.equals(record.getStatus())
                && (actor == null || !actor.equalsIgnoreCase(record.getMaker()))) {
            // U2 lane e: a CHARGE_SCHEDULE / TAX_RATE record failing its schema NOW is 409 at approval (400 at submit).
            com.helix.common.charges.ChargeSchedulePolicy.validateAtApproval(record.getMasterType(),
                    record.getRecordKey(), record.getPayload());
            gate(record.getMasterType(), record.getRecordKey(), record.getPayload());
        }
        return masters.approve(id, actor, comment);
    }

    @PostMapping("/records/{id}/reject")
    public MasterRecord reject(@PathVariable Long id, @RequestParam(required = false) String comment,
                               @RequestHeader("X-Actor") String actor) {
        // H.5: a kill-switch resumption is decided only through decision-service (its person / role / audit checks).
        if (com.helix.common.autodecision.AutoDecisionPolicyValidator.CONTROL_TYPE.equals(masters.get(id).getMasterType())) {
            throw com.helix.common.web.ApiException.badRequest("AUTO_DECISION_CONTROL is decided only through"
                    + " decision-service /api/auto-decision/control (a person holding CRO or CREDIT_HEAD); nothing changed");
        }
        return masters.reject(id, actor, comment);
    }
}
