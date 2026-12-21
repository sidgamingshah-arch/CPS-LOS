package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.autodecision.AutoDecisionEvaluator;
import com.helix.common.autodecision.AutoDecisionPolicyValidator;
import com.helix.common.policy.DealSelector;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import com.helix.decision.client.UpstreamClient.CreditInputsDto;
import com.helix.decision.client.UpstreamClient.RiskSummaryDto;
import com.helix.decision.entity.AutoDecision;
import com.helix.decision.entity.AutoDecisionShadow;
import com.helix.decision.entity.CreditDecision;
import com.helix.decision.repo.AutoDecisionRepository;
import com.helix.decision.repo.AutoDecisionShadowRepository;
import com.helix.decision.repo.CreditDecisionRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.client.JdkClientHttpRequestFactory;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * BDB H.3 — the automated decision path, inside {@link DecisionService#initiate} before DoA routing, under the
 * route lock. Deterministic and pinned: the jurisdiction's active, dual-signed AUTO_DECISION_POLICY pack is
 * evaluated by helix-common {@link AutoDecisionEvaluator} over facts of record only (a confirmed spread, the
 * confirmed rating, the price of record, KYC / screening, EWS, exposure norms, eligibility).
 *
 * <ul>
 *   <li>mode OFF (shipped), no pack, a pack that cannot be read or does not validate, a suspension, a deal out of
 *       scope, missing evidence: REFER — the routing that follows is exactly the routing without this class.</li>
 *   <li>SHADOW: the would-be outcome is recorded ({@link AutoDecisionShadow}) after the human route; nothing is
 *       decided.</li>
 *   <li>DECLINE_ONLY: a decline rule that holds AUTO_DECLINEs the deal — a DECIDED / DECLINE credit decision,
 *       decisionMode AUTOMATED, decidedBy {@code policy:<code>@<version>}, authorisedBy the pack's two signers,
 *       with its reason codes and pins, through the lifecycle outbox. Anything else is REFER.</li>
 * </ul>
 *
 * <p>The actor is {@code system.auto-decision}, a declared SERVICE: it can pass no person-only gate, and there
 * is no endpoint that decides "as system" — the human decide path is untouched. Idempotent per application +
 * pack version + inputs fingerprint (a unique index and {@code KeyedLock("auto-decision", ref)}).</p>
 */
@Service
public class AutoDecisionService {

    private static final Logger log = LoggerFactory.getLogger(AutoDecisionService.class);

    public static final String PRINCIPAL = "system.auto-decision";
    public static final String MODE_AUTOMATED = "AUTOMATED";

    private final AutoDecisionRepository autoDecisions;
    private final AutoDecisionShadowRepository shadows;
    private final CreditDecisionRepository decisions;
    private final AuditService audit;
    private final LifecycleOutbox outbox;
    private final TransactionTemplate tx;
    private final RestClient config;
    private final RestClient counterparty;
    private final RestClient portfolio;

    /** PostgreSQL: the second evaluation of a deal waits for the first (a no-op on SQLite). */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.common.db.KeyedLock keyedLock;

    public AutoDecisionService(AutoDecisionRepository autoDecisions, AutoDecisionShadowRepository shadows,
                               CreditDecisionRepository decisions, AuditService audit, LifecycleOutbox outbox,
                               PlatformTransactionManager txm,
                               @Value("${helix.config-service.base-url}") String configUrl,
                               @Value("${helix.counterparty-service.base-url}") String counterpartyUrl,
                               @Value("${helix.portfolio-service.base-url:http://localhost:8086}") String portfolioUrl) {
        this.autoDecisions = autoDecisions;
        this.shadows = shadows;
        this.decisions = decisions;
        this.audit = audit;
        this.outbox = outbox;
        this.tx = new TransactionTemplate(txm);
        this.config = client(configUrl);
        this.counterparty = client(counterpartyUrl);
        this.portfolio = client(portfolioUrl);
    }

    private static RestClient client(String base) {
        JdkClientHttpRequestFactory f = new JdkClientHttpRequestFactory(java.net.http.HttpClient.newBuilder()
                .version(java.net.http.HttpClient.Version.HTTP_1_1)
                .connectTimeout(java.time.Duration.ofSeconds(3)).build());
        f.setReadTimeout(java.time.Duration.ofSeconds(8));
        return RestClient.builder().requestFactory(f).baseUrl(base).build();
    }

    /** What routing does next. {@code decided} non-null = the deal was auto-declined: return it, route nothing. */
    public record Step(CreditDecision decided, PendingShadow shadow) {
        static final Step REFER = new Step(null, null);
    }

    /** A SHADOW evaluation to record once the human route has committed. */
    public record PendingShadow(Map<String, Object> pack, AutoDecisionEvaluator.Result result, Map<String, Object> pins) {
    }

    /** The facts routing already read, handed over so nothing is read twice. */
    public record RouteFacts(String reference, CreditInputsDto inputs, RiskSummaryDto risk, double amount,
                             String amountCurrency, List<String> facilityTypes, List<String> deviations,
                             Map<String, Object> normsSection, Map<String, Object> eligibility,
                             Map<String, Object> exposureBasis) {
    }

    // ================================================================ the routing hook

    /**
     * Evaluates the jurisdiction's policy. Called with no transaction open (the route lock held by the caller).
     * Never throws for a policy / evidence problem: those are REFER. Only a decision write that fails throws.
     */
    public Step evaluate(RouteFacts f, String routedBy) {
        Map<String, Object> pack = activePack(f.inputs().jurisdiction());
        if (pack == null) return Step.REFER;   // no pack, or unreadable (logged): route as before
        @SuppressWarnings("unchecked")
        Map<String, Object> payload = pack.get("payload") instanceof Map<?, ?> p ? (Map<String, Object>) p : null;
        String mode = payload == null || payload.get("mode") == null ? "OFF"
                : String.valueOf(payload.get("mode")).trim().toUpperCase(Locale.ROOT);
        if ("OFF".equals(mode)) return Step.REFER;   // shipped default: silent, byte-identical

        String code = String.valueOf(pack.get("code"));
        int version = ((Number) pack.get("version")).intValue();
        Map<String, Boolean> evidence = new LinkedHashMap<>();
        Map<String, Object> facts = new LinkedHashMap<>();
        List<String> evidenceNotes = new ArrayList<>();
        gather(f, evidence, facts, evidenceNotes);
        DealSelector.Facts deal = DealSelector.Facts.of(f.inputs().jurisdiction(), f.inputs().segment(),
                f.facilityTypes(), f.inputs().scheme(), f.inputs().sector(), f.amount(), f.amountCurrency());
        AutoDecisionEvaluator.Result r = AutoDecisionEvaluator.evaluate(code, version, payload, deal, evidence, facts);

        String suspension = suspended(code, r.schemeCode());
        Map<String, Object> pins = pins(pack, f, evidenceNotes);
        if (suspension != null) {
            List<String> refer = new ArrayList<>(r.referReasons());
            refer.add(0, "SUSPENDED: " + suspension);
            r = new AutoDecisionEvaluator.Result(AutoDecisionEvaluator.Outcome.REFER, r.schemeCode(), List.of(),
                    List.of(), refer, r.ruleResults(), r.inputs(), r.fingerprint());
        }
        if ("SHADOW".equals(mode)) return new Step(null, new PendingShadow(pack, r, pins));
        if (!"DECLINE_ONLY".equals(mode)) {
            // A mode the validator refuses (APPROVE_AND_DECLINE) that somehow became active: decide nothing.
            refer(f.reference(), pack, mode, r, pins, List.of("MODE_NOT_ENABLED: " + mode));
            return Step.REFER;
        }
        if (r.outcome() != AutoDecisionEvaluator.Outcome.AUTO_DECLINE) {
            List<String> extra = r.outcome() == AutoDecisionEvaluator.Outcome.AUTO_APPROVE
                    ? List.of("APPROVAL_NOT_AUTOMATED: the approval conditions hold, but automated approvals are not "
                    + "enabled — a person decides") : List.of();
            refer(f.reference(), pack, mode, r, pins, extra);
            return Step.REFER;
        }
        return new Step(decline(f, pack, mode, r, pins, routedBy), null);
    }

    /** Records a SHADOW evaluation against the human route it ran beside (its own transaction). */
    public void recordShadow(String reference, PendingShadow s, Long routedDecisionId) {
        if (s == null) return;
        try {
            tx.executeWithoutResult(st -> {
                AutoDecisionShadow row = new AutoDecisionShadow();
                row.setApplicationReference(reference);
                row.setPackCode(String.valueOf(s.pack().get("code")));
                row.setPackVersion(((Number) s.pack().get("version")).intValue());
                row.setSchemeCode(s.result().schemeCode());
                row.setWouldBeOutcome(s.result().outcome().name());
                row.setRuleId(ruleIds(s.result()));
                row.setReasonCodes(s.result().reasonCodes());
                row.setReferReasons(s.result().referReasons());
                row.setInputs(inputsOf(s.result()));
                row.setPins(s.pins());
                row.setFingerprint(s.result().fingerprint());
                row.setRoutedDecisionId(routedDecisionId);
                AutoDecisionShadow saved = shadows.save(row);
                Map<String, Object> d = new LinkedHashMap<>();
                d.put("shadowId", saved.getId());
                d.put("wouldBeOutcome", s.result().outcome().name());
                d.put("packCode", row.getPackCode());
                d.put("packVersion", row.getPackVersion());
                d.put("routedDecisionId", routedDecisionId);
                d.put("decidesNothing", true);
                audit.system(PRINCIPAL, "AUTO_DECISION_SHADOWED", "Application", reference,
                        "SHADOW: policy %s v%d would %s (routed to people as usual)".formatted(row.getPackCode(),
                                row.getPackVersion(), s.result().outcome().name()), d);
            });
        } catch (RuntimeException e) {
            // A shadow record must never fail the human route that already committed.
            log.warn("could not record the SHADOW auto-decision for {} ({})", reference, e.getMessage());
        }
    }

    // ================================================================ reads + replay

    public List<AutoDecision> history(String reference) {
        return tx.execute(s -> autoDecisions.findByApplicationReferenceOrderByIdDesc(reference));
    }

    public List<AutoDecisionShadow> shadows(String reference) {
        return tx.execute(s -> shadows.findByApplicationReferenceOrderByIdDesc(reference));
    }

    /**
     * Re-evaluates a stored evaluation from its own stored inputs under its PINNED pack version (read by code +
     * version, strict). Writes nothing. {@code reproduced} is true when outcome, reason codes and fingerprint match.
     */
    @SuppressWarnings("unchecked")
    public Map<String, Object> replay(Long id) {
        AutoDecision a = tx.execute(s -> autoDecisions.findById(id).orElse(null));
        if (a == null) throw ApiException.notFound("No automated decision evaluation " + id);
        Map<String, Object> pack;
        try {
            pack = config.get().uri(u -> u.path("/api/rulepacks/lookup").queryParam("code", a.getPackCode())
                    .queryParam("version", a.getPackVersion()).build()).retrieve().body(Map.class);
        } catch (RuntimeException e) {
            throw new ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                    UpstreamErrors.reason("config-service", e) + " — the pinned policy " + a.getPackCode() + " v"
                            + a.getPackVersion() + " cannot be read, so the evaluation is not replayed");
        }
        Map<String, Object> stored = a.getInputs() == null ? Map.of() : a.getInputs();
        Map<String, Object> facts = stored.get("facts") instanceof Map<?, ?> m ? (Map<String, Object>) m : Map.of();
        Map<String, Boolean> evidence = new LinkedHashMap<>();
        if (stored.get("evidence") instanceof Map<?, ?> ev) ev.forEach((k, v) -> evidence.put(String.valueOf(k), Boolean.TRUE.equals(v)));
        Map<String, Object> dm = stored.get("deal") instanceof Map<?, ?> d ? (Map<String, Object>) d : Map.of();
        DealSelector.Facts deal = DealSelector.Facts.of(str(dm.get("jurisdiction")), str(dm.get("segment")),
                dm.get("facilityTypes") instanceof List<?> l ? l.stream().map(String::valueOf).toList() : List.of(),
                str(dm.get("scheme")), str(dm.get("sector")),
                dm.get("amount") instanceof Number n ? n.doubleValue() : null, str(dm.get("currency")));
        Map<String, Object> payload = pack == null ? null
                : pack.get("payload") instanceof Map<?, ?> p ? (Map<String, Object>) p : null;
        if (payload == null) {
            throw ApiException.notFound("The pinned policy " + a.getPackCode() + " v" + a.getPackVersion()
                    + " is not held by config-service, so the evaluation is not replayed");
        }
        AutoDecisionEvaluator.Result r = AutoDecisionEvaluator.evaluate(a.getPackCode(), a.getPackVersion(),
                payload, deal, evidence, facts);
        String recordedOutcome = a.getOutcome();
        String replayed = r.outcome() == AutoDecisionEvaluator.Outcome.AUTO_DECLINE ? "AUTO_DECLINE" : "REFER";
        boolean suspendedAtTheTime = a.getReferReasons() != null
                && a.getReferReasons().stream().anyMatch(x -> x.startsWith("SUSPENDED:"));
        String recordedFp = stored.get("evaluationFingerprint") != null
                ? String.valueOf(stored.get("evaluationFingerprint")) : a.getFingerprint();
        boolean reproduced = r.fingerprint().equals(recordedFp)
                && (replayed.equals(recordedOutcome) || (suspendedAtTheTime && "REFER".equals(recordedOutcome)))
                && java.util.Objects.equals(r.reasonCodes(), a.getReasonCodes() == null ? List.of() : a.getReasonCodes());
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("id", a.getId());
        out.put("applicationReference", a.getApplicationReference());
        out.put("packCode", a.getPackCode());
        out.put("packVersion", a.getPackVersion());
        out.put("recordedOutcome", recordedOutcome);
        out.put("replayedOutcome", replayed);
        out.put("recordedReasonCodes", a.getReasonCodes());
        out.put("replayedReasonCodes", r.reasonCodes());
        out.put("recordedFingerprint", recordedFp);
        out.put("replayedFingerprint", r.fingerprint());
        out.put("suspendedAtTheTime", suspendedAtTheTime);
        out.put("reproduced", reproduced);
        out.put("ruleResults", r.ruleResults());
        out.put("writesNothing", true);
        return out;
    }

    // ================================================================ internals

    private CreditDecision decline(RouteFacts f, Map<String, Object> pack, String mode,
                                   AutoDecisionEvaluator.Result r, Map<String, Object> pins, String routedBy) {
        String code = String.valueOf(pack.get("code"));
        int version = ((Number) pack.get("version")).intValue();
        String decidedBy = "policy:" + code + "@" + version;
        String signers = signers(pack);
        return tx.execute(st -> {
            if (keyedLock != null) keyedLock.lock("auto-decision", f.reference());
            AutoDecision prior = autoDecisions.findFirstByApplicationReferenceAndPackCodeAndPackVersionAndFingerprint(
                    f.reference(), code, version, rowKey(r, mode, "AUTO_DECLINE")).orElse(null);
            if (prior != null && prior.getDecisionId() != null) {
                CreditDecision existing = decisions.findById(prior.getDecisionId()).orElse(null);
                if (existing != null) return existing;   // idempotent: the same facts under the same pack
            }
            CreditDecision d = new CreditDecision();
            d.setApplicationReference(f.reference());
            d.setCounterpartyName(f.inputs().counterpartyName());
            d.setAmount(f.inputs().requestedAmount());
            d.setRoutedExposure(f.amount());
            d.setRoutingBasis(f.exposureBasis());
            d.setCurrency(f.inputs().currency());
            d.setSegment(f.inputs().segment());
            d.setFinalGrade(f.risk().rating().finalGrade());
            d.setRaroc(f.risk().pricing() == null ? 0.0 : f.risk().pricing().raroc());
            d.setBelowHurdle(f.risk().pricing() != null && f.risk().pricing().belowHurdle());
            d.setRatingEscalated(f.risk().rating().escalated());
            d.setDeviations(f.deviations());
            d.setRequiredAuthority("AUTOMATED_POLICY");
            d.setRuleApplied("AUTO_DECISION " + decidedBy + " scheme " + r.schemeCode() + " — decline rule(s) "
                    + String.join(", ", r.ruleIds()) + " held");
            d.setDecisionMode(MODE_AUTOMATED);
            d.setRoutedBy(routedBy);
            d.setCommitteeMode(false);
            d.setQuorumRequired(1);
            d.setOutcome("DECLINE");
            d.setDeciderRole("AUTOMATED_POLICY");
            d.setDecidedBy(decidedBy);
            d.setDecidedByPolicy(code);
            d.setPolicyPackVersion(version);
            d.setAuthorisedBy(signers);
            d.setReasonCodes(r.reasonCodes());
            d.setPins(pins);
            d.setDecidedAt(Instant.now());
            d.setRationale("Declined by the automated decision policy " + code + " v" + version + " (scheme "
                    + r.schemeCode() + "): " + String.join("; ", r.ruleResults().stream()
                    .filter(x -> "declineWhen".equals(x.get("list")) && "PASS".equals(x.get("status")))
                    .map(x -> String.valueOf(x.get("detail"))).toList()));
            d.setConditions(List.of());
            d.setStatus("DECIDED");
            CreditDecision saved = decisions.save(d);

            AutoDecision a = prior != null ? prior : new AutoDecision();
            fill(a, f.reference(), pack, mode, r, pins);
            a.setOutcome("AUTO_DECLINE");
            a.setDecisionId(saved.getId());
            autoDecisions.save(a);

            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("decisionId", saved.getId());
            detail.put("outcome", "DECLINE");
            detail.put("decisionMode", MODE_AUTOMATED);
            detail.put("decidedBy", decidedBy);
            detail.put("authorisedBy", signers);
            detail.put("packCode", code);
            detail.put("packVersion", version);
            detail.put("scheme", r.schemeCode());
            detail.put("rules", r.ruleIds());
            detail.put("reasonCodes", r.reasonCodes());
            detail.put("fingerprint", r.fingerprint());
            detail.put("deterministic", true);
            detail.put("modelCall", false);
            audit.system(PRINCIPAL, "AUTO_DECISION_MADE", "Application", f.reference(),
                    "AUTO_DECLINE by %s (scheme %s): %s".formatted(decidedBy, r.schemeCode(),
                            String.join(", ", r.reasonCodes())), detail);
            outbox.enqueueDecided(saved);
            return saved;
        });
    }

    private void refer(String reference, Map<String, Object> pack, String mode, AutoDecisionEvaluator.Result r,
                       Map<String, Object> pins, List<String> extra) {
        String code = String.valueOf(pack.get("code"));
        int version = ((Number) pack.get("version")).intValue();
        // A REFER is bookkeeping beside the human route: it never fails that route (logged, like a SHADOW).
        try {
          tx.executeWithoutResult(st -> {
            if (keyedLock != null) keyedLock.lock("auto-decision", reference);
            // Append-only: the row is keyed on the evaluation AND the mode / outcome / suspension it produced, so a
            // later evaluation (a lifted suspension, another mode) is a NEW row; the same evaluation is not rewritten.
            if (autoDecisions.findFirstByApplicationReferenceAndPackCodeAndPackVersionAndFingerprint(
                    reference, code, version, rowKey(r, mode, "REFER")).isPresent()) return;
            AutoDecision a = new AutoDecision();
            fill(a, reference, pack, mode, r, pins);
            a.setFingerprint(rowKey(r, mode, "REFER"));
            List<String> reasons = new ArrayList<>(extra);
            reasons.addAll(r.referReasons());
            a.setReferReasons(reasons);
            a.setOutcome("REFER");
            AutoDecision saved = autoDecisions.save(a);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("autoDecisionId", saved.getId());
            detail.put("packCode", code);
            detail.put("packVersion", version);
            detail.put("mode", mode);
            detail.put("scheme", r.schemeCode());
            detail.put("referReasons", reasons);
            detail.put("routedToPeople", true);
            audit.system(PRINCIPAL, "AUTO_DECISION_REFERRED", "Application", reference,
                    "REFER to the human route under %s v%d: %s".formatted(code, version,
                            reasons.isEmpty() ? "no reason stated" : reasons.get(0)), detail);
          });
        } catch (RuntimeException e) {
            log.warn("could not record the REFER auto-decision for {} ({}); routed to people as usual",
                    reference, e.getMessage());
        }
    }

    /**
     * The evaluation row's key: the evaluator's fingerprint (facts, evidence, deal) plus the mode, the outcome and
     * whether a suspension produced it. The evaluator's own fingerprint is kept in {@code inputs.evaluationFingerprint}
     * for replay.
     */
    static String rowKey(AutoDecisionEvaluator.Result r, String mode, String outcome) {
        boolean suspended = r.referReasons().stream().anyMatch(x -> x.startsWith("SUSPENDED:"));
        String raw = r.fingerprint() + "|" + mode + "|" + outcome + "|" + (suspended ? "SUSPENDED" : "-");
        try {
            byte[] h = java.security.MessageDigest.getInstance("SHA-256")
                    .digest(raw.getBytes(java.nio.charset.StandardCharsets.UTF_8));
            return java.util.HexFormat.of().formatHex(h);
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    private void fill(AutoDecision a, String reference, Map<String, Object> pack, String mode,
                      AutoDecisionEvaluator.Result r, Map<String, Object> pins) {
        a.setApplicationReference(reference);
        a.setPackCode(String.valueOf(pack.get("code")));
        a.setPackVersion(((Number) pack.get("version")).intValue());
        a.setSchemeCode(r.schemeCode());
        a.setMode(mode);
        a.setRuleId(ruleIds(r));
        a.setReasonCodes(r.reasonCodes());
        a.setReferReasons(r.referReasons());
        a.setInputs(inputsOf(r));
        a.setPins(pins);
        a.setFingerprint(rowKey(r, mode, "AUTO_DECLINE"));
        a.setEvaluatedBy(PRINCIPAL);
    }

    private static Map<String, Object> inputsOf(AutoDecisionEvaluator.Result r) {
        Map<String, Object> m = new LinkedHashMap<>(r.inputs());
        m.put("ruleResults", r.ruleResults());
        m.put("evaluationFingerprint", r.fingerprint());
        return m;
    }

    private static String ruleIds(AutoDecisionEvaluator.Result r) {
        if (r.ruleIds().isEmpty()) return null;
        String s = String.join(",", r.ruleIds());
        return s.length() > 80 ? s.substring(0, 80) : s;
    }

    /** The evidence flags and the facts of record, from what routing read plus three strict-or-absent reads. */
    @SuppressWarnings("unchecked")
    private void gather(RouteFacts f, Map<String, Boolean> evidence, Map<String, Object> facts, List<String> notes) {
        CreditInputsDto in = f.inputs();
        boolean spread = Boolean.TRUE.equals(in.spreadConfirmed());
        evidence.put("spreadConfirmed", spread);
        evidence.put("ratingConfirmed", f.risk().rating() != null && f.risk().rating().confirmed());
        evidence.put("pricingOfRecord", f.risk().pricing() != null);
        facts.put("spreadConfirmed", spread);
        facts.put("deal.amount", f.amount());
        facts.put("deal.tenorMonths", in.tenorMonths());
        facts.put("deal.segment", in.segment());
        facts.put("deal.sector", in.sector());
        facts.put("deal.facilityType", in.facilityType());
        facts.put("deal.deviationCount", f.deviations() == null ? 0 : f.deviations().size());
        if (f.risk().rating() != null) {
            facts.put("rating.grade", f.risk().rating().finalGrade());
            facts.put("rating.pd", f.risk().rating().pd());
            facts.put("rating.confirmed", f.risk().rating().confirmed());
            facts.put("rating.overridden", f.risk().rating().overridden());
        }
        if (f.risk().pricing() != null) {
            facts.put("pricing.raroc", f.risk().pricing().raroc());
            facts.put("pricing.belowHurdle", f.risk().pricing().belowHurdle());
        }
        if (spread && in.ratios() != null) {
            in.ratios().forEach((k, v) -> { if (v != null && Double.isFinite(v)) facts.put("ratio." + k, v); });
        }
        // Exposure norms: routing already evaluated them strictly.
        Object esc = f.normsSection() == null ? null : f.normsSection().get("evaluation");
        boolean breached = false;
        if (esc instanceof Map<?, ?> e && e.get("norms") instanceof List<?> norms) {
            for (Object n : norms) if (n instanceof Map<?, ?> nm && Boolean.TRUE.equals(nm.get("breached"))) breached = true;
            facts.put("norms.breached", breached);
            evidence.put("noNormBreach", !breached);
        } else {
            evidence.put("noNormBreach", false);
            notes.add("exposure norms: not stated");
        }
        // Eligibility (H.1): routing read the verdict strictly.
        Map<String, Object> el = f.eligibility();
        if (el != null && el.get("outcome") != null) {
            facts.put("eligibility.outcome", String.valueOf(el.get("outcome")));
            evidence.put("eligibilityPassed", !Boolean.TRUE.equals(el.get("blocking"))
                    && !"NO_POLICY".equals(String.valueOf(el.get("outcome"))));
        } else {
            evidence.put("eligibilityPassed", false);
        }
        // KYC + screening: counterparty-service, read by the counterparty reference. Unreadable = not evidenced.
        try {
            Map<String, Object> cp = counterparty.get().uri("/api/counterparties/by-reference/{r}", in.counterpartyRef())
                    .retrieve().body(Map.class);
            Object kyc = cp == null ? null : cp.get("kycStatus");
            boolean verified = "VERIFIED".equals(String.valueOf(kyc));
            facts.put("kycVerified", verified);
            evidence.put("kycVerified", verified);
            Object id = cp == null ? null : cp.get("id");
            List<Map<String, Object>> hits = id == null ? null
                    : counterparty.get().uri("/api/counterparties/{id}/screening", id).retrieve().body(List.class);
            if (hits == null) throw new IllegalStateException("no screening read");
            boolean clear = hits.stream().noneMatch(h -> {
                String disp = String.valueOf(h.get("disposition"));
                return !"FALSE_POSITIVE".equals(disp) && !"TRUE_POSITIVE_CLEARED".equals(disp);
            });
            facts.put("screeningClear", clear);
            evidence.put("screeningClear", clear);
        } catch (RuntimeException e) {
            evidence.putIfAbsent("kycVerified", false);
            evidence.put("screeningClear", false);
            notes.add("counterparty KYC / screening: " + UpstreamErrors.reason("counterparty-service", e));
        }
        // EWS: portfolio-service; a deal not yet booked holds no signal (an empty list).
        try {
            List<Map<String, Object>> sig = portfolio.get().uri("/api/portfolio/exposures/{r}/ews", f.reference())
                    .retrieve().body(List.class);
            long open = sig == null ? 0 : sig.stream().filter(s -> "OPEN".equals(String.valueOf(s.get("status")))).count();
            facts.put("ews.openSignals", open);
            evidence.put("noOpenEws", open == 0);
        } catch (RestClientResponseException e) {
            if (e.getStatusCode().value() == 404) {
                facts.put("ews.openSignals", 0);
                evidence.put("noOpenEws", true);
            } else {
                evidence.put("noOpenEws", false);
                notes.add("EWS: " + UpstreamErrors.reason("portfolio-service", e));
            }
        } catch (RuntimeException e) {
            evidence.put("noOpenEws", false);
            notes.add("EWS: " + UpstreamErrors.reason("portfolio-service", e));
        }
    }

    private static Map<String, Object> pins(Map<String, Object> pack, RouteFacts f, List<String> notes) {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("policyPack", Map.of("code", String.valueOf(pack.get("code")), "version", pack.get("version")));
        p.put("policySignedOffBy", pack.get("policySignedOffBy"));
        p.put("modelRiskSignedOffBy", pack.get("modelRiskSignedOffBy"));
        if (f.risk().rating() != null) {
            Map<String, Object> rating = new LinkedHashMap<>();
            rating.put("finalGrade", f.risk().rating().finalGrade());
            rating.put("pd", f.risk().rating().pd());
            rating.put("createdAt", f.risk().rating().createdAt());
            p.put("rating", rating);
        }
        if (f.exposureBasis() != null && f.exposureBasis().get("fxSnapshot") != null) {
            p.put("fxSnapshot", f.exposureBasis().get("fxSnapshot"));
        }
        if (f.eligibility() != null) {
            Map<String, Object> el = new LinkedHashMap<>();
            el.put("policyKey", f.eligibility().get("policyKey"));
            el.put("policyVersion", f.eligibility().get("policyVersion"));
            el.put("outcome", f.eligibility().get("outcome"));
            el.put("fingerprint", f.eligibility().get("fingerprint"));
            p.put("eligibility", el);
        }
        p.put("amountCurrency", f.amountCurrency());
        if (!notes.isEmpty()) p.put("evidenceNotStated", notes);
        return p;
    }

    private static String signers(Map<String, Object> pack) {
        List<String> s = new ArrayList<>();
        if (pack.get("policySignedOffBy") != null) s.add(String.valueOf(pack.get("policySignedOffBy")));
        if (pack.get("modelRiskSignedOffBy") != null) s.add(String.valueOf(pack.get("modelRiskSignedOffBy")));
        return String.join(", ", s);
    }

    /** The active pack (with its signers), or null when there is none / it cannot be read (logged, REFER). */
    @SuppressWarnings("unchecked")
    private Map<String, Object> activePack(String jurisdiction) {
        try {
            Map<String, Object> p = config.get().uri(u -> u.path("/api/rulepacks").queryParam("jurisdiction", jurisdiction)
                    .queryParam("type", AutoDecisionPolicyValidator.TYPE).build()).retrieve().body(Map.class);
            if (p == null || p.get("code") == null || !(p.get("version") instanceof Number)) return null;
            // Defence in depth: only a pack signed by two persons decides anything.
            if (p.get("policySignedOffBy") == null || p.get("modelRiskSignedOffBy") == null) return null;
            return p;
        } catch (RestClientResponseException e) {
            if (e.getStatusCode().value() != 404) {
                log.warn("AUTO_DECISION_POLICY for {} unreadable ({}) — REFER to the human route", jurisdiction,
                        e.getMessage());
            }
            return null;
        } catch (RuntimeException e) {
            log.warn("AUTO_DECISION_POLICY for {} unreadable ({}) — REFER to the human route", jurisdiction, e.getMessage());
            return null;
        }
    }

    /**
     * An ACTIVE AUTO_DECISION_SUSPENSION naming this pack (and this scheme, or no scheme) with suspended:true.
     * The master unreadable is treated as SUSPENDED (fail safe: nothing is decided without knowing).
     */
    @SuppressWarnings("unchecked")
    private String suspended(String packCode, String scheme) {
        try {
            List<Map<String, Object>> recs = config.get().uri("/api/masters/{t}", AutoDecisionPolicyValidator.SUSPENSION_TYPE)
                    .retrieve().body(List.class);
            if (recs == null) return null;
            for (Map<String, Object> r : recs) {
                Map<String, Object> p = r.get("payload") instanceof Map<?, ?> m ? (Map<String, Object>) m : Map.of();
                if (!Boolean.TRUE.equals(p.get("suspended"))) continue;
                if (!packCode.equals(String.valueOf(p.get("packCode")))) continue;
                Object sc = p.get("schemeCode");
                if (sc != null && !String.valueOf(sc).isBlank() && !String.valueOf(sc).equals(scheme)) continue;
                return "policy " + packCode + (sc == null ? "" : " scheme " + sc) + " suspended: " + p.get("reason");
            }
            return null;
        } catch (RuntimeException e) {
            return "the suspension register cannot be read (" + UpstreamErrors.reason("config-service", e) + ")";
        }
    }

    private static String str(Object o) {
        return o == null ? null : String.valueOf(o);
    }
}
