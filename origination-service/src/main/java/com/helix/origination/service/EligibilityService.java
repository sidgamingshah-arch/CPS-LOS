package com.helix.origination.service;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.eligibility.EligibilityEvaluator;
import com.helix.common.eligibility.EligibilityPolicySchema;
import com.helix.common.policy.DealSelector;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import com.helix.origination.client.OriginationMasterClient;
import com.helix.origination.dto.Dtos.CreditFacility;
import com.helix.origination.dto.Dtos.CreditInputs;
import com.helix.origination.entity.EligibilityAssessment;
import com.helix.origination.entity.LoanApplication;
import com.helix.origination.repo.EligibilityAssessmentRepository;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import com.helix.common.http.HelixRestClients;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * BDB H.1 — the eligibility rule engine's owner. Deterministic: the governed ELIGIBILITY_POLICY records
 * (read strictly: an outage is 502, never "no policy") evaluated by helix-common
 * {@link EligibilityEvaluator} over the facts origination holds of record. Ratios count only from a
 * CONFIRMED spread; an unstated fact is NOT_EVALUATED, never 0.
 *
 * <p>Every evaluation is an append-only row. A SOFT exception may be overridden by a named PERSON holding
 * {@code eligibility-override}, who is not the deal's RM of record, with a reason; a HARD failure never. A
 * counterparty with no RM of record cannot be overridden (409 {@code ELIGIBILITY_NO_RM_OF_RECORD}: nobody to exclude,
 * so the maker-checker check cannot be made) until an RM is assigned.
 * An override is carried while the facts and policy version are unchanged (same fingerprint).</p>
 *
 * <p>{@link #verdict} is the read-only check routing uses: it evaluates afresh and persists nothing.
 * It BLOCKS when a policy applies and the deal is NOT_ELIGIBLE or INCOMPLETE, or has SOFT exceptions no
 * override covers. No applicable policy blocks nothing.</p>
 */
@Service
public class EligibilityService {

    public static final String STAGE_EVALUATION = "EVALUATION";
    public static final String STAGE_OVERRIDE = "OVERRIDE";
    public static final String OVERRIDDEN = "SOFT_EXCEPTIONS_OVERRIDDEN";

    private final OriginationService origination;
    private final OriginationMasterClient masters;
    private final EligibilityAssessmentRepository rows;
    private final ActorDirectory roles;
    private final AuditService audit;
    private final TransactionTemplate tx;
    private final RestClient counterpartyService;

    public EligibilityService(OriginationService origination, OriginationMasterClient masters,
                              EligibilityAssessmentRepository rows, ActorDirectory roles, AuditService audit,
                              PlatformTransactionManager txm,
                              @Value("${helix.counterparty-service.base-url:http://localhost:8082}") String cpBase) {
        this.origination = origination;
        this.masters = masters;
        this.rows = rows;
        this.roles = roles;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
        // ENG-03: a named, bounded client (3 s connect / 10 s read, overridable per client).
        this.counterpartyService = HelixRestClients.named("origination.eligibility.counterparty")
                .defaults(java.time.Duration.ofSeconds(3), java.time.Duration.ofSeconds(10))
                .jdk(b -> b.version(java.net.http.HttpClient.Version.HTTP_1_1)).build(cpBase);
    }

    /** The routing check's answer. */
    public record Verdict(String applicationReference, String policyKey, Integer policyVersion, String outcome,
                          boolean blocking, String reason, List<String> declineCodes, List<String> softExceptions,
                          Long overrideId, String fingerprint, List<Map<String, Object>> rules) {
    }

    // ------------------------------------------------------------------ evaluate

    /** Evaluates and appends a row (no transaction open across the master read). */
    public EligibilityAssessment evaluate(String reference, String actor) {
        if (actor == null || actor.isBlank()) throw ApiException.badRequest("X-Actor is required");
        EligibilityEvaluator.Assessment a = assess(reference);
        return tx.execute(s -> {
            EligibilityAssessment row = toRow(reference, a, STAGE_EVALUATION, actor.strip());
            EligibilityAssessment saved = rows.save(row);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("outcome", a.outcome().name());
            detail.put("policyKey", a.policyKey());
            detail.put("policyVersion", a.policyVersion());
            detail.put("fingerprint", a.fingerprint());
            detail.put("deterministic", true);
            detail.put("requestedBy", actor.strip());
            audit.engine("ELIGIBILITY_EVALUATED", "Application", reference,
                    "Eligibility %s under %s".formatted(a.outcome().name(),
                            a.policyKey() == null ? "no applicable policy" : a.policyKey() + " v" + a.policyVersion()),
                    detail);
            return saved;
        });
    }

    /** The read-only verdict routing uses: evaluated afresh, nothing written. */
    public Verdict verdict(String reference) {
        EligibilityEvaluator.Assessment a = assess(reference);
        List<Map<String, Object>> rules = a.results().stream().map(EligibilityEvaluator.RuleResult::toMap).toList();
        EligibilityAssessment override = a.outcome() == EligibilityEvaluator.Outcome.ELIGIBLE_WITH_EXCEPTIONS
                ? coveringOverride(reference, a) : null;
        boolean blocking;
        String reason;
        switch (a.outcome()) {
            case NO_POLICY -> { blocking = false; reason = "no eligibility policy applies to this deal"; }
            case ELIGIBLE -> { blocking = false; reason = "every eligibility rule passes"; }
            case ELIGIBLE_WITH_EXCEPTIONS -> {
                blocking = override == null;
                reason = override == null
                        ? "SOFT exception(s) " + String.join(", ", a.softExceptions()) + " not overridden"
                        : "SOFT exception(s) overridden by " + override.getEvaluatedBy();
            }
            case INCOMPLETE -> { blocking = true; reason = "a HARD eligibility rule cannot be evaluated: " + failing(a, "NOT_EVALUATED"); }
            default -> { blocking = true; reason = "HARD eligibility rule(s) failed: " + failing(a, "FAIL"); }
        }
        return new Verdict(reference, a.policyKey(), a.policyVersion(), a.outcome().name(), blocking, reason,
                a.declineCodes(), a.softExceptions(), override == null ? null : override.getId(), a.fingerprint(), rules);
    }

    /** History, newest first, plus the current verdict. */
    public Map<String, Object> read(String reference) {
        origination.get(reference);   // 404 for an unknown deal
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationReference", reference);
        out.put("history", tx.execute(s -> rows.findByApplicationReferenceOrderByIdDesc(reference)));
        try {
            out.put("verdict", verdict(reference));
        } catch (ApiException e) {
            out.put("verdict", null);
            out.put("verdictNotStated", e.getMessage());
        }
        return out;
    }

    // ------------------------------------------------------------------ override

    public EligibilityAssessment override(String reference, Long id, String actor, String reason) {
        if (actor == null || actor.isBlank()) throw ApiException.badRequest("X-Actor is required");
        if (reason == null || reason.strip().length() < 10) {
            throw ApiException.badRequest("a reason of at least 10 characters is required to override eligibility exceptions");
        }
        String who = actor.strip();
        PrincipalKind kind = roles.principalKind(who);
        if (kind != PrincipalKind.HUMAN) {
            throw ApiException.forbiddenAutonomy("an eligibility override is a person's act; '" + who + "' is "
                    + (kind == null ? "of unknown kind (the directory cannot answer)" : "a " + kind.name()));
        }
        roles.require(who, ProtectedAction.ELIGIBILITY_OVERRIDE);
        LoanApplication app = origination.get(reference);
        String rm = rmOfRecord(app);
        // Maker-checker needs someone to exclude: with no RM of record the "never the RM" check could not be made,
        // so the override is refused until an RM owns the counterparty (an unreadable read is already a 502).
        if (rm == null) {
            throw ApiException.conflict("ELIGIBILITY_NO_RM_OF_RECORD: counterparty #" + app.getCounterpartyId()
                    + " of deal " + reference + " has no RM of record, so the override cannot be checked against the"
                    + " deal's own RM — assign an RM to the counterparty first (ownership ASSIGN or CLAIM in"
                    + " counterparty-service), then override. Nothing was recorded");
        }
        if (rm.equalsIgnoreCase(who)) {
            throw ApiException.forbiddenAutonomy("'" + who + "' is the RM of record for deal " + reference
                    + "; the eligibility override must be made by someone else (maker-checker)");
        }
        EligibilityEvaluator.Assessment now = assess(reference);
        return tx.execute(s -> {
            EligibilityAssessment target = rows.findById(id)
                    .filter(r -> reference.equals(r.getApplicationReference()))
                    .orElseThrow(() -> ApiException.notFound("No eligibility assessment " + id + " on " + reference));
            if (!STAGE_EVALUATION.equals(target.getStage())) {
                throw ApiException.conflict("assessment " + id + " is an override, not an evaluation");
            }
            if (!EligibilityEvaluator.Outcome.ELIGIBLE_WITH_EXCEPTIONS.name().equals(target.getOutcome())) {
                throw ApiException.conflict("ELIGIBILITY_NOT_OVERRIDABLE: assessment " + id + " is "
                        + target.getOutcome() + "; only SOFT exceptions can be overridden (a HARD rule never)");
            }
            if (!Objects.equals(target.getFingerprint(), now.fingerprint())) {
                throw ApiException.conflict("ELIGIBILITY_STALE: the deal's facts or the policy have changed since "
                        + "assessment " + id + "; evaluate again and override the current assessment");
            }
            EligibilityAssessment o = new EligibilityAssessment();
            o.setApplicationReference(reference);
            o.setStage(STAGE_OVERRIDE);
            o.setPolicyKey(target.getPolicyKey());
            o.setPolicyVersion(target.getPolicyVersion());
            o.setOutcome(OVERRIDDEN);
            o.setResults(target.getResults());
            o.setInputs(target.getInputs());
            o.setFingerprint(target.getFingerprint());
            o.setEvaluatedBy(who);
            o.setEvaluatedAt(Instant.now());
            o.setOverrideOfId(target.getId());
            o.setOverrideReason(reason.strip());
            EligibilityAssessment saved = rows.save(o);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("overrideOf", target.getId());
            detail.put("policyKey", target.getPolicyKey());
            detail.put("policyVersion", target.getPolicyVersion());
            detail.put("softExceptions", target.getResults() == null ? List.of()
                    : target.getResults().getOrDefault("softExceptions", List.of()));
            detail.put("reason", reason.strip());
            detail.put("rmOfRecord", rm);
            audit.human(who, "ELIGIBILITY_OVERRIDDEN", "Application", reference,
                    "Eligibility SOFT exceptions of assessment %d overridden".formatted(target.getId()), detail);
            return saved;
        });
    }

    // ------------------------------------------------------------------ internals

    /** The facts and the governed records, evaluated. No transaction is held across the master read. */
    EligibilityEvaluator.Assessment assess(String reference) {
        CreditInputs in = origination.creditInputs(reference);
        List<EligibilityEvaluator.PolicyRecord> recs = new ArrayList<>();
        for (OriginationMasterClient.MasterRecordDto m : masters.listActiveStrict(EligibilityPolicySchema.TYPE)) {
            if (m.jurisdiction() != null && !m.jurisdiction().isBlank()
                    && !m.jurisdiction().equalsIgnoreCase(in.jurisdiction())) continue;
            recs.add(new EligibilityEvaluator.PolicyRecord(m.recordKey(), m.version(), m.payload()));
        }
        Set<String> types = new LinkedHashSet<>();
        if (in.facilities() != null) for (CreditFacility f : in.facilities()) if (f.facilityType() != null) types.add(f.facilityType());
        if (types.isEmpty() && in.facilityType() != null) types.add(in.facilityType());
        DealSelector.Facts deal = DealSelector.Facts.of(in.jurisdiction(), in.segment(), types, in.scheme(),
                in.sector(), in.requestedAmount(), in.currency());
        // Theme P: the people's DERIVED facts are read only when a jurisdiction-matching active record has a person
        // rule; otherwise the deal-only evaluation runs exactly as before (same inputs, fingerprint and verdict).
        boolean personRules = recs.stream().anyMatch(r -> r.payload() != null
                && !Boolean.FALSE.equals(r.payload().get("active")) && EligibilityPolicySchema.hasPersonRules(r.payload()));
        if (!personRules) return EligibilityEvaluator.evaluate(recs, deal, facts(in));
        return EligibilityEvaluator.evaluate(recs, deal, facts(in), persons(in));
    }

    /** The principal origination reads the person facts as: counterparty-service's facts door admits it by name + kind. */
    static final String FACTS_CALLER = "system.origination-service";

    /**
     * Theme P: the deal's linked people as counterparty-service DERIVES them (no name, number or date of birth), as of
     * today (UTC) with the application's tenor. Strict: an outage, a refusal or an empty answer is 502 naming
     * counterparty-service — the verdict is never evaluated without the people it names.
     */
    @SuppressWarnings("unchecked")
    List<EligibilityEvaluator.Person> persons(CreditInputs in) {
        Map<String, Object> body;
        try {
            body = counterpartyService.get().uri(u -> u.path("/api/individuals/eligibility-facts")
                            .queryParam("counterpartyId", in.counterpartyId())
                            .queryParam("applicationRef", in.applicationReference())
                            .queryParam("asOf", java.time.LocalDate.now(java.time.ZoneOffset.UTC).toString())
                            .queryParam("tenorMonths", in.tenorMonths()).build())
                    .header("X-Actor", FACTS_CALLER)
                    .retrieve().body(Map.class);
        } catch (RuntimeException e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, UpstreamErrors.reason("counterparty-service", e)
                    + " — the people linked to the counterparty cannot be read, so the eligibility policy's person rules"
                    + " cannot be evaluated");
        }
        if (body == null || !(body.get("persons") instanceof List<?> rows)) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "counterparty-service answered the people of counterparty #"
                    + in.counterpartyId() + " with no list — the eligibility policy's person rules cannot be evaluated");
        }
        Map<String, List<String>> roles = new LinkedHashMap<>();
        Map<String, Map<String, Object>> facts = new LinkedHashMap<>();
        for (Object o : rows) {
            if (!(o instanceof Map<?, ?> row) || row.get("individualRef") == null) continue;
            String ref = String.valueOf(row.get("individualRef"));
            List<String> rs = roles.computeIfAbsent(ref, k -> new ArrayList<>());
            if (row.get("role") != null && !rs.contains(String.valueOf(row.get("role")))) rs.add(String.valueOf(row.get("role")));
            Map<String, Object> f = facts.computeIfAbsent(ref, k -> new LinkedHashMap<>());
            if (row.get("facts") instanceof Map<?, ?> fm) {
                for (Map.Entry<?, ?> e : fm.entrySet()) {
                    if (e.getValue() != null) f.putIfAbsent(String.valueOf(e.getKey()), e.getValue());
                }
            }
        }
        List<EligibilityEvaluator.Person> out = new ArrayList<>();
        for (Map.Entry<String, List<String>> e : roles.entrySet()) {
            out.add(new EligibilityEvaluator.Person(e.getKey(), List.copyOf(e.getValue()), facts.get(e.getKey())));
        }
        return out;
    }

    static Map<String, Object> facts(CreditInputs in) {
        Map<String, Object> f = new LinkedHashMap<>();
        f.put("requestedAmount", in.requestedAmount());
        f.put("tenorMonths", in.tenorMonths());
        f.put("collateralValue", in.collateralValue());
        if (in.requestedAmount() > 0) f.put("collateralCover", Math.round(in.collateralValue() / in.requestedAmount() * 1e6) / 1e6);
        f.put("facilityCount", in.facilities() == null ? 0 : in.facilities().size());
        f.put("jurisdiction", in.jurisdiction());
        f.put("segment", in.segment());
        f.put("sector", in.sector());
        f.put("facilityType", in.facilityType());
        f.put("currency", in.currency());
        f.put("scheme", in.scheme());
        f.put("collateralType", in.collateralType());
        f.put("secured", in.secured());
        f.put("spreadConfirmed", in.spreadConfirmed());
        // Ratios are facts of record only once the spread is CONFIRMED; otherwise they stay unstated.
        if (in.spreadConfirmed() && in.ratios() != null) {
            in.ratios().forEach((k, v) -> { if (v != null && Double.isFinite(v)) f.put("ratio." + k, v); });
        }
        return f;
    }

    private EligibilityAssessment coveringOverride(String reference, EligibilityEvaluator.Assessment a) {
        return tx.execute(s -> rows.findByApplicationReferenceOrderByIdDesc(reference).stream()
                .filter(r -> STAGE_OVERRIDE.equals(r.getStage()))
                .filter(r -> Objects.equals(r.getFingerprint(), a.fingerprint()))
                .findFirst().orElse(null));
    }

    private static String failing(EligibilityEvaluator.Assessment a, String status) {
        List<String> out = new ArrayList<>();
        for (EligibilityEvaluator.RuleResult r : a.results()) {
            if ("HARD".equals(r.severity()) && status.equals(r.status())) out.add(r.id() + " (" + r.detail() + ")");
        }
        return String.join("; ", out);
    }

    private static EligibilityAssessment toRow(String reference, EligibilityEvaluator.Assessment a, String stage, String actor) {
        EligibilityAssessment row = new EligibilityAssessment();
        row.setApplicationReference(reference);
        row.setStage(stage);
        row.setPolicyKey(a.policyKey());
        row.setPolicyVersion(a.policyVersion());
        row.setOutcome(a.outcome().name());
        Map<String, Object> results = new LinkedHashMap<>();
        results.put("rules", a.results().stream().map(EligibilityEvaluator.RuleResult::toMap).toList());
        results.put("declineCodes", a.declineCodes());
        results.put("softExceptions", a.softExceptions());
        results.put("skipped", a.skipped());
        row.setResults(results);
        row.setInputs(new LinkedHashMap<>(a.inputs()));
        row.setFingerprint(a.fingerprint());
        row.setEvaluatedBy(actor);
        row.setEvaluatedAt(Instant.now());
        return row;
    }

    /**
     * counterparty-service's RM of record, or null when the counterparty names none (blank); an outage, or an answer
     * with no body, is 502 (the SoD check cannot be skipped).
     */
    private String rmOfRecord(LoanApplication app) {
        try {
            @SuppressWarnings("unchecked")
            Map<String, Object> cp = counterpartyService.get().uri("/api/counterparties/{id}", app.getCounterpartyId())
                    .retrieve().body(Map.class);
            if (cp == null) {
                throw new ApiException(HttpStatus.BAD_GATEWAY, "counterparty-service answered counterparty #"
                        + app.getCounterpartyId() + " with no body — the RM of record cannot be established, so the"
                        + " override is refused");
            }
            Object rm = cp.get("rmId");
            return rm == null || String.valueOf(rm).isBlank() ? null : String.valueOf(rm).strip();
        } catch (RestClientResponseException e) {
            if (e.getStatusCode().value() == 404) {
                throw ApiException.notFound("counterparty-service holds no counterparty #" + app.getCounterpartyId()
                        + ", so the RM of record cannot be established — the override is refused");
            }
            throw new ApiException(HttpStatus.BAD_GATEWAY, UpstreamErrors.reason("counterparty-service", e)
                    + " — the RM of record cannot be established, so the override is refused");
        } catch (ApiException e) {
            throw e;
        } catch (RuntimeException e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, UpstreamErrors.reason("counterparty-service", e)
                    + " — the RM of record cannot be established, so the override is refused");
        }
    }
}
