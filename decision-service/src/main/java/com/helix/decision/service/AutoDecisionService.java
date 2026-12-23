package com.helix.decision.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.helix.common.audit.AuditService;
import com.helix.common.autodecision.AutoDecisionEvaluator;
import com.helix.common.autodecision.AutoDecisionPolicyValidator;
import com.helix.common.model.Enums;
import com.helix.common.policy.DealSelector;
import com.helix.common.policy.ReasonCodes;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.common.web.UpstreamErrors;
import com.helix.decision.client.UpstreamClient;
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
import com.helix.common.http.HelixRestClients;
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
import java.util.Set;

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
 * <p>H.0 rule 4: an input that is missing or not final is UNSTATED, never false — KYC is a fact only when VERIFIED
 * or REJECTED, screening only when no hit awaits a person — so a rule on it is NOT_EVALUATED and the deal REFERs.
 * A decline's reason codes must still be ACTIVE on the governed DECLINE_REASON list at decision time (read
 * strictly; a retired code or an unreadable list is REFER). The pins name the spread version and the pricing row
 * the facts came from (NOT_STATED with the reason when the read does not state them).</p>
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
    private final ReasonCodeGuard reasonCodes;
    private final TransactionTemplate tx;
    private final RestClient config;
    private final RestClient counterparty;
    private final RestClient portfolio;

    /** BDB H.5: the kill switch, read at every evaluation (the one suspension register). */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private AutoDecisionControlService control;

    /** PostgreSQL: the second evaluation of a deal waits for the first (a no-op on SQLite). */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.common.db.KeyedLock keyedLock;

    /** Screening dispositions that clear a hit (Enums.ScreeningDisposition): a person found it not adverse. */
    static final Set<String> SCREENING_CLEAR = Set.of(Enums.ScreeningDisposition.FALSE_POSITIVE.name(),
            Enums.ScreeningDisposition.TRUE_POSITIVE_CLEARED.name());
    /**
     * The terminal ADVERSE disposition: the relationship is exited. ESCALATED is NOT here — it is the hit sent to the
     * MLRO, awaiting their call (counterparty-service still blocks KYC on it, as on OPEN), so it is not final.
     */
    static final Set<String> SCREENING_ADVERSE = Set.of(Enums.ScreeningDisposition.EXIT.name());

    /** Refer-reason prefixes produced by a governed register's state at decision time (not by the pack's rules). */
    static final String SUSPENDED = "SUSPENDED:";
    static final String REASON_CODE_INACTIVE = "REASON_CODE_INACTIVE:";
    static final String REASON_CODES_UNREADABLE = "REASON_CODES_UNREADABLE:";
    /** BDB week 3: the lane's own checks before an automated approval (not the pack's outcome — replay states them). */
    static final String APPROVAL_AUTHORITY = "APPROVAL_AUTHORITY:";
    static final String APPROVAL_ELIGIBILITY = "APPROVAL_ELIGIBILITY:";
    static final String STANDING_DECISION = "STANDING_DECISION:";
    /** Review b-governance-1: the latest decision is a person's round still PENDING_APPROVAL (approvals and declines). */
    static final String IN_PEOPLES_HANDS = "IN_PEOPLES_HANDS:";
    static final String MODE_NOT_ENABLED = "MODE_NOT_ENABLED:";

    /**
     * BDB week 3: the fence on automated approvals (LIFTED, see config-service). While false, an APPROVE_AND_DECLINE pack that somehow became
     * active decides nothing (REFER {@code MODE_NOT_ENABLED}), as config-service refuses to activate one
     * ({@code AUTO_APPROVAL_NOT_ENABLED}). Lifted in one commit of its own, with config's.
     */
    public static final boolean AUTO_APPROVAL_ENABLED = true;

    /** The optional sanction-CP materialiser (the human decide's own), for a CONDITIONAL_APPROVE's standard conditions. */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private ConditionPrecedentService conditionsPrecedent;

    public AutoDecisionService(AutoDecisionRepository autoDecisions, AutoDecisionShadowRepository shadows,
                               CreditDecisionRepository decisions, AuditService audit, LifecycleOutbox outbox,
                               ReasonCodeGuard reasonCodes, PlatformTransactionManager txm,
                               @Value("${helix.config-service.base-url}") String configUrl,
                               @Value("${helix.counterparty-service.base-url}") String counterpartyUrl,
                               @Value("${helix.portfolio-service.base-url:http://localhost:8086}") String portfolioUrl) {
        this.autoDecisions = autoDecisions;
        this.shadows = shadows;
        this.decisions = decisions;
        this.audit = audit;
        this.outbox = outbox;
        this.reasonCodes = reasonCodes;
        this.tx = new TransactionTemplate(txm);
        this.config = client("decision.auto-decision.config", configUrl);
        this.counterparty = client("decision.auto-decision.counterparty", counterpartyUrl);
        this.portfolio = client("decision.auto-decision.portfolio", portfolioUrl);
    }

    /** ENG-03: a named, bounded client (3 s connect / 8 s read, overridable per client). */
    private static RestClient client(String name, String base) {
        return HelixRestClients.named(name)
                .defaults(java.time.Duration.ofSeconds(3), java.time.Duration.ofSeconds(8))
                .jdk(b -> b.version(java.net.http.HttpClient.Version.HTTP_1_1)).build(base);
    }

    /**
     * What routing does next. {@code decided} non-null = the deal was decided automatically: return it, route nothing.
     * {@code evaluated} states which evaluation the lane used (BDB H.7 review fix a-r2-5: a channel's REFER cites exactly
     * it, never a row it merely finds); null where nothing was evaluated (no pack / unreadable, or a reversing route).
     */
    public record Step(CreditDecision decided, PendingShadow shadow, Evaluated evaluated) {
        static final Step REFER = new Step(null, null, null);

        public Step(CreditDecision decided, PendingShadow shadow) {
            this(decided, shadow, null);
        }
    }

    /**
     * BDB H.7 (review fix a-r2-5): the evaluation a route's automated lane used — the pack and mode the lane itself read,
     * the REFER row it wrote or its dedupe matched ({@code autoDecisionId}; null when it recorded none) and whether that
     * row was already recorded before ({@code recordedBefore}: the same evaluation, matched), and {@code note}, why it
     * recorded none (OFF, SHADOW, taken over, a repeat of a superseded decision, a failed write). Read-only bookkeeping
     * for the caller; it changes nothing the lane does.
     */
    public record Evaluated(String packCode, Integer packVersion, String mode, Long autoDecisionId,
                            boolean recordedBefore, String note) {
        static Evaluated of(Map<String, Object> pack, String mode, Recorded row, String note) {
            return new Evaluated(String.valueOf(pack.get("code")),
                    pack.get("version") instanceof Number v ? v.intValue() : null, mode,
                    row == null ? null : row.id(), row != null && row.existed(), note);
        }
    }

    /** A REFER row: its id, and whether the same evaluation was already recorded (the append-only dedupe matched it). */
    private record Recorded(Long id, boolean existed) {
    }

    /** A REFER of the lane, stating the row {@link #refer} wrote or matched (null when it could not record one). */
    private static Step referred(Map<String, Object> pack, String mode, Recorded row) {
        return new Step(null, null, Evaluated.of(pack, mode, row,
                row == null ? "the REFER evaluation could not be recorded" : null));
    }

    /** A SHADOW evaluation to record once the human route has committed. */
    public record PendingShadow(Map<String, Object> pack, AutoDecisionEvaluator.Result result, Map<String, Object> pins) {
    }

    /**
     * The facts routing already read, handed over so nothing is read twice. {@code spreadVersions} is the spread
     * version chain routing's stale-rating check read (origination {@code GET /api/applications/{ref}/spread/versions},
     * oldest first), from which the spread of record is pinned.
     */
    public record RouteFacts(String reference, CreditInputsDto inputs, RiskSummaryDto risk, double amount,
                             String amountCurrency, List<String> facilityTypes, List<String> deviations,
                             Map<String, Object> normsSection, Map<String, Object> eligibility,
                             Map<String, Object> exposureBasis, JsonNode spreadVersions,
                             java.util.function.Supplier<Map<String, Object>> approvalTier,
                             List<com.helix.decision.client.UpstreamClient.FacilityViewDto> facilities) {

        /** The week-2 shape: no dry DoA tier (an approval then REFERs {@code APPROVAL_AUTHORITY}). */
        public RouteFacts(String reference, CreditInputsDto inputs, RiskSummaryDto risk, double amount,
                          String amountCurrency, List<String> facilityTypes, List<String> deviations,
                          Map<String, Object> normsSection, Map<String, Object> eligibility,
                          Map<String, Object> exposureBasis, JsonNode spreadVersions) {
            this(reference, inputs, risk, amount, amountCurrency, facilityTypes, deviations, normsSection, eligibility,
                    exposureBasis, spreadVersions, null, null);
        }

        /**
         * The shape before review b-autodecision-2: no facilities of record handed over, so the deal's tenor fact is
         * the application header's ({@link #dealTenorMonths}).
         */
        public RouteFacts(String reference, CreditInputsDto inputs, RiskSummaryDto risk, double amount,
                          String amountCurrency, List<String> facilityTypes, List<String> deviations,
                          Map<String, Object> normsSection, Map<String, Object> eligibility,
                          Map<String, Object> exposureBasis, JsonNode spreadVersions,
                          java.util.function.Supplier<Map<String, Object>> approvalTier) {
            this(reference, inputs, risk, amount, amountCurrency, facilityTypes, deviations, normsSection, eligibility,
                    exposureBasis, spreadVersions, approvalTier, null);
        }
    }

    // ================================================================ the routing hook

    /**
     * Evaluates the jurisdiction's policy. Called with no transaction open (the route lock held by the caller).
     * Never throws for a policy / evidence problem: those are REFER. Only a decision write that fails throws.
     */
    public Step evaluate(RouteFacts f, String routedBy) {
        return evaluate(f, routedBy, false);
    }

    /**
     * {@link #evaluate(RouteFacts, String)} on a route of a deal whose automated decline a person has taken over
     * ({@code takenOver}: an override or an appeal superseded it — BDB H.4). People decide such a deal from then on, so
     * a deciding mode is not evaluated again: REFER with nothing written, exactly as on the reversal's own route (the
     * same facts under the same pack would otherwise hand back the superseded decline, and new facts would decline a
     * case people are reviewing). OFF stays silent and SHADOW, which decides nothing, records as on any route — both
     * byte-identical to a deal that was never taken over.
     */
    public Step evaluate(RouteFacts f, String routedBy, boolean takenOver) {
        Map<String, Object> pack = activePack(f.inputs().jurisdiction());
        if (pack == null) return Step.REFER;   // no pack, or unreadable (logged): route as before
        @SuppressWarnings("unchecked")
        Map<String, Object> payload = pack.get("payload") instanceof Map<?, ?> p ? (Map<String, Object>) p : null;
        String mode = payload == null || payload.get("mode") == null ? "OFF"
                : String.valueOf(payload.get("mode")).trim().toUpperCase(Locale.ROOT);
        if ("OFF".equals(mode)) {   // shipped default: silent, byte-identical
            return new Step(null, null, Evaluated.of(pack, mode, null, "OFF"));
        }
        if (takenOver && !"SHADOW".equals(mode)) {   // BDB H.4: people decide it now
            return new Step(null, null, Evaluated.of(pack, mode, null,
                    "TAKEN_OVER: an override or an appeal superseded its automated decline; people decide it"));
        }

        String code = String.valueOf(pack.get("code"));
        int version = ((Number) pack.get("version")).intValue();
        Map<String, Boolean> evidence = new LinkedHashMap<>();
        Map<String, Object> facts = new LinkedHashMap<>();
        List<String> evidenceNotes = new ArrayList<>();
        gather(f, payload, evidence, facts, evidenceNotes);
        DealSelector.Facts deal = DealSelector.Facts.of(f.inputs().jurisdiction(), f.inputs().segment(),
                f.facilityTypes(), f.inputs().scheme(), f.inputs().sector(), f.amount(), f.amountCurrency());
        AutoDecisionEvaluator.Result r = AutoDecisionEvaluator.evaluate(code, version, payload, deal, evidence, facts);

        String suspension = suspended(code, r.schemeCode());
        Map<String, Object> pins = pins(pack, f, evidenceNotes);
        if (suspension != null) {
            r = referredByRegister(r, SUSPENDED + " " + suspension);
        } else if (r.outcome() == AutoDecisionEvaluator.Outcome.AUTO_DECLINE) {
            // The pack's codes were checked against the ACTIVE DECLINE_REASON list when it was drafted and signed; a
            // code retired since must not reach a customer. Read at decision time, strictly: unreadable = REFER.
            String inactive = inactiveReasonCodes(r, code, version);
            if (inactive != null) r = referredByRegister(r, inactive);
        }
        if ("SHADOW".equals(mode)) {
            return new Step(null, new PendingShadow(pack, r, pins), Evaluated.of(pack, mode, null, "SHADOW"));
        }
        boolean approveMode = AutoDecisionPolicyValidator.APPROVE_MODE.equals(mode);
        if (!"DECLINE_ONLY".equals(mode) && !(approveMode && AUTO_APPROVAL_ENABLED)) {
            // A mode not enabled here (APPROVE_AND_DECLINE behind the fence, or one the validator refuses) that
            // somehow became active: decide nothing.
            return referred(pack, mode, refer(f.reference(), pack, mode, r, pins, List.of(MODE_NOT_ENABLED + " " + mode)));
        }
        boolean deciding = r.outcome() == AutoDecisionEvaluator.Outcome.AUTO_DECLINE
                || (approveMode && r.outcome() == AutoDecisionEvaluator.Outcome.AUTO_APPROVE);
        if (deciding) {
            // Review b-governance-1: a re-route of a deal whose latest decision is a person's round still pending (the
            // DoA placed it with a named authority) goes to people again — the lane never decides a case people hold,
            // which would leave that round orphaned and its decider refused "already decided".
            CreditDecision pending = pendingHumanRound(f.reference());
            if (pending != null) {
                Map<String, Object> gates = new LinkedHashMap<>();
                gates.put("pendingDecisionId", pending.getId());
                pins.put("approvalGates", gates);
                refer(f.reference(), pack, mode, referredByRegister(r, IN_PEOPLES_HANDS + " decision #"
                        + pending.getId() + " is PENDING_APPROVAL with " + pending.getRequiredAuthority()
                        + " (routed by " + pending.getRoutedBy() + ") — the automated lane does not decide a case people"
                        + " hold; a person decides"), pins, List.of());
                return Step.REFER;
            }
        }
        if (approveMode && r.outcome() == AutoDecisionEvaluator.Outcome.AUTO_APPROVE) {
            // Idempotent per facts + pack: a repeat of the route that made THIS automated approval (a retry, a double
            // submit) is answered with it, before the standing-decision check would send it to people.
            CreditDecision same = sameApproval(f.reference(), pack, rowKey(r, mode, "AUTO_APPROVE"));
            if (same != null) return new Step(same, null);
            // BDB week 3: the lane's own checks before an approval — the decision of record, eligibility exactly
            // ELIGIBLE, the DoA tier the case routes to now (run dry) within maxAuthority. Each one's input is pinned.
            Map<String, Object> scheme = scheme(payload, r.schemeCode());
            Map<String, Object> gates = new LinkedHashMap<>();
            String gate = approvalGate(f, scheme, gates);
            pins.put("approvalGates", gates);
            if (scheme != null && scheme.get("approveCaps") != null) pins.put("approveCaps", scheme.get("approveCaps"));
            List<Map<String, Object>> conditions = standardConditions(scheme);
            pins.put("standardConditions", conditions);
            if (gate != null) {
                return referred(pack, mode, refer(f.reference(), pack, mode, referredByRegister(r, gate), pins, List.of()));
            }
            return decidedOrNot(write(f, pack, mode, r, pins, routedBy, conditions), pack, mode);
        }
        if (r.outcome() != AutoDecisionEvaluator.Outcome.AUTO_DECLINE) {
            List<String> extra = r.outcome() == AutoDecisionEvaluator.Outcome.AUTO_APPROVE
                    ? List.of("APPROVAL_NOT_AUTOMATED: the approval conditions hold, but automated approvals are not "
                    + "enabled — a person decides") : List.of();
            return referred(pack, mode, refer(f.reference(), pack, mode, r, pins, extra));
        }
        // BDB week 3 (owner decision 5, H.4's takenOver extended): the lane never decides over a standing approval of
        // record — a person's or its own. A re-route of such a deal goes to people.
        CreditDecision standing = standingApproval(f.reference());
        if (standing != null) {
            Map<String, Object> gates = new LinkedHashMap<>();
            gates.put("standingDecisionId", standing.getId());
            pins.put("approvalGates", gates);
            return referred(pack, mode, refer(f.reference(), pack, mode, referredByRegister(r, STANDING_DECISION
                    + " the decision of record #" + standing.getId() + " is a binding " + standing.getOutcome()
                    + " (decided by " + standing.getDecidedBy() + ") — the automated lane does not decline over an"
                    + " approval; a person decides"), pins, List.of()));
        }
        // write() answers null (nothing decided) for a superseded decision it would otherwise repeat: REFER.
        return decidedOrNot(write(f, pack, mode, r, pins, routedBy, List.of()), pack, mode);
    }

    /** The lane's decision, or the REFER {@code write} answered with null (a superseded decision it would repeat). */
    private static Step decidedOrNot(CreditDecision decided, Map<String, Object> pack, String mode) {
        return decided != null ? new Step(decided, null)
                : new Step(null, null, Evaluated.of(pack, mode, null,
                "SUPERSEDED: the same evaluation's automated decision was superseded; it is not made again"));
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
        // BDB week 3: an AUTO_APPROVE is the lane's outcome only under APPROVE_AND_DECLINE (a DECLINE_ONLY pack
        // REFERs it as APPROVAL_NOT_AUTOMATED, which replay keeps reproducing as REFER).
        String replayed = r.outcome() == AutoDecisionEvaluator.Outcome.AUTO_DECLINE ? "AUTO_DECLINE"
                : r.outcome() == AutoDecisionEvaluator.Outcome.AUTO_APPROVE
                        && AutoDecisionPolicyValidator.APPROVE_MODE.equals(a.getMode()) ? "AUTO_APPROVE" : "REFER";
        List<String> recordedReasons = a.getReferReasons() == null ? List.of() : a.getReferReasons();
        List<String> laneChecks = recordedReasons.stream().filter(x -> x.startsWith(APPROVAL_AUTHORITY)
                || x.startsWith(APPROVAL_ELIGIBILITY) || x.startsWith(STANDING_DECISION)
                || x.startsWith(IN_PEOPLES_HANDS) || x.startsWith(MODE_NOT_ENABLED)).toList();
        boolean suspendedAtTheTime = recordedReasons.stream().anyMatch(x -> x.startsWith(SUSPENDED));
        boolean reasonCodeInactiveAtTheTime = recordedReasons.stream()
                .anyMatch(x -> x.startsWith(REASON_CODE_INACTIVE) || x.startsWith(REASON_CODES_UNREADABLE));
        // A REFER a register produced at the time (a suspension, a retired / unreadable DECLINE_REASON) is not the
        // pack's outcome: the pack's own outcome and codes are those of the stored rule results, which is what the
        // replay — over the pinned pack and the stored inputs, never today's registers — must reproduce.
        boolean byRegister = (suspendedAtTheTime || reasonCodeInactiveAtTheTime || !laneChecks.isEmpty())
                && "REFER".equals(recordedOutcome);
        List<String> recordedCodes = byRegister ? wouldBeReasonCodes(stored.get("ruleResults"))
                : a.getReasonCodes() == null ? List.of() : a.getReasonCodes();
        String recordedFp = stored.get("evaluationFingerprint") != null
                ? String.valueOf(stored.get("evaluationFingerprint")) : a.getFingerprint();
        boolean reproduced = r.fingerprint().equals(recordedFp)
                && (replayed.equals(recordedOutcome) || byRegister)
                && java.util.Objects.equals(r.reasonCodes(), recordedCodes);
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
        out.put("reasonCodeInactiveAtTheTime", reasonCodeInactiveAtTheTime);
        out.put("laneChecksAtTheTime", laneChecks);
        if (a.getPins() != null && a.getPins().get("approvalGates") != null) {
            out.put("approvalGatesAtTheTime", a.getPins().get("approvalGates"));
        }
        out.put("reproduced", reproduced);
        out.put("ruleResults", r.ruleResults());
        out.put("writesNothing", true);
        return out;
    }

    // ================================================================ internals

    /**
     * The one write path of an automated decision (BDB week 3: shared by declines and approvals). An AUTO_DECLINE is a
     * DECIDED / DECLINE row with its reason codes; an AUTO_APPROVE is APPROVE, or CONDITIONAL_APPROVE carrying the
     * scheme's standard conditions as titles and as SANCTION CPs (the human decide's own materialiser). Everything
     * else — the policy marker, the two signers, AUTOMATED_POLICY, the pins, the audit, the outbox — is common.
     */
    private CreditDecision write(RouteFacts f, Map<String, Object> pack, String mode,
                                 AutoDecisionEvaluator.Result r, Map<String, Object> pins, String routedBy,
                                 List<Map<String, Object>> standardConditions) {
        boolean approve = r.outcome() == AutoDecisionEvaluator.Outcome.AUTO_APPROVE;
        String laneOutcome = approve ? "AUTO_APPROVE" : "AUTO_DECLINE";
        String outcome = !approve ? "DECLINE" : standardConditions.isEmpty() ? "APPROVE" : "CONDITIONAL_APPROVE";
        String code = String.valueOf(pack.get("code"));
        int version = ((Number) pack.get("version")).intValue();
        String decidedBy = "policy:" + code + "@" + version;
        String signers = signers(pack);
        return tx.execute(st -> {
            if (keyedLock != null) keyedLock.lock("auto-decision", f.reference());
            AutoDecision prior = autoDecisions.findFirstByApplicationReferenceAndPackCodeAndPackVersionAndFingerprint(
                    f.reference(), code, version, rowKey(r, mode, laneOutcome)).orElse(null);
            if (prior != null && prior.getDecisionId() != null) {
                CreditDecision existing = decisions.findById(prior.getDecisionId()).orElse(null);
                if (existing != null) {
                    // BDB H.4: a decline a later row supersedes (an override / appeal took it over) is never handed
                    // back as the route's answer: nothing is decided, and the deal goes to people. Defence in depth —
                    // a route of a taken-over deal does not reach here (DecisionService passes takenOver).
                    CreditDecision later = decisions.findFirstByApplicationReferenceAndSupersedesDecisionIdOrderByIdAsc(
                            f.reference(), existing.getId()).orElse(null);
                    if (later != null) {
                        log.warn("automated decision #{} of {} is superseded by decision #{}: not returned again — the"
                                + " route goes to people", existing.getId(), f.reference(), later.getId());
                        return null;
                    }
                    return existing;   // idempotent: the same facts under the same pack
                }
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
            d.setRuleApplied(approve
                    ? "AUTO_DECISION " + decidedBy + " scheme " + r.schemeCode() + " — every approval condition and cap"
                    + " held within " + tierOf(pins)
                    : "AUTO_DECISION " + decidedBy + " scheme " + r.schemeCode() + " — decline rule(s) "
                    + String.join(", ", r.ruleIds()) + " held");
            d.setDecisionMode(MODE_AUTOMATED);
            d.setRoutedBy(routedBy);
            d.setCommitteeMode(false);
            d.setQuorumRequired(1);
            d.setOutcome(outcome);
            d.setDeciderRole("AUTOMATED_POLICY");
            d.setDecidedBy(decidedBy);
            d.setDecidedByPolicy(code);
            d.setPolicyPackVersion(version);
            d.setAuthorisedBy(signers);
            d.setReasonCodes(r.reasonCodes());
            d.setPins(pins);
            d.setDecidedAt(Instant.now());
            d.setRationale(approve
                    ? "Approved by the automated decision policy " + code + " v" + version + " (scheme "
                    + r.schemeCode() + "): " + String.join("; ", r.ruleResults().stream()
                    .filter(x -> ("approveWhen".equals(x.get("list")) || "approveCaps".equals(x.get("list")))
                            && "PASS".equals(x.get("status")))
                    .map(x -> String.valueOf(x.get("detail"))).toList())
                    : "Declined by the automated decision policy " + code + " v" + version + " (scheme "
                    + r.schemeCode() + "): " + String.join("; ", r.ruleResults().stream()
                    .filter(x -> "declineWhen".equals(x.get("list")) && "PASS".equals(x.get("status")))
                    .map(x -> String.valueOf(x.get("detail"))).toList()));
            d.setConditions(standardConditions.stream().map(c -> String.valueOf(c.get("title"))).toList());
            d.setStatus("DECIDED");
            CreditDecision saved = decisions.save(d);

            AutoDecision a = prior != null ? prior : new AutoDecision();
            fill(a, f.reference(), pack, mode, r, pins);
            a.setFingerprint(rowKey(r, mode, laneOutcome));
            a.setOutcome(laneOutcome);
            a.setDecisionId(saved.getId());
            autoDecisions.save(a);

            if (!standardConditions.isEmpty() && conditionsPrecedent != null) {
                // SANCTION CPs, as the human decide materialises its conditions (actor: the lane's principal).
                conditionsPrecedent.materializeFromDecision(f.reference(), standardConditions.stream()
                        .map(c -> new com.helix.decision.dto.Dtos.ConditionSpec(null, str(c.get("code")),
                                str(c.get("title")), str(c.get("description")),
                                c.get("mandatory") == null || Boolean.TRUE.equals(c.get("mandatory"))))
                        .toList(), PRINCIPAL);
            }

            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("decisionId", saved.getId());
            detail.put("outcome", outcome);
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
            if (approve) {
                detail.put("approvalTier", tierOf(pins));
                detail.put("standardConditions", d.getConditions());
            }
            audit.system(PRINCIPAL, "AUTO_DECISION_MADE", "Application", f.reference(), approve
                    ? "AUTO_APPROVE by %s (scheme %s): %s".formatted(decidedBy, r.schemeCode(), outcome)
                    : "AUTO_DECLINE by %s (scheme %s): %s".formatted(decidedBy, r.schemeCode(),
                            String.join(", ", r.reasonCodes())), detail);
            outbox.enqueueDecided(saved);
            return saved;
        });
    }

    /**
     * Records a REFER evaluation and answers its row: the row written, or the earlier row of the same evaluation that the
     * append-only dedupe found (review fix a-r2-5); null when it could not be recorded.
     */
    private Recorded refer(String reference, Map<String, Object> pack, String mode, AutoDecisionEvaluator.Result r,
                       Map<String, Object> pins, List<String> extra) {
        String code = String.valueOf(pack.get("code"));
        int version = ((Number) pack.get("version")).intValue();
        // A REFER is bookkeeping beside the human route: it never fails that route (logged, like a SHADOW).
        try {
          return tx.execute(st -> {
            if (keyedLock != null) keyedLock.lock("auto-decision", reference);
            // Append-only: the row is keyed on the evaluation AND the mode / outcome / suspension it produced, so a
            // later evaluation (a lifted suspension, another mode) is a NEW row; the same evaluation is not rewritten.
            AutoDecision same = autoDecisions.findFirstByApplicationReferenceAndPackCodeAndPackVersionAndFingerprint(
                    reference, code, version, rowKey(r, mode, "REFER")).orElse(null);
            if (same != null) return new Recorded(same.getId(), true);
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
            return new Recorded(saved.getId(), false);
          });
        } catch (RuntimeException e) {
            log.warn("could not record the REFER auto-decision for {} ({}); routed to people as usual",
                    reference, e.getMessage());
            return null;
        }
    }

    /**
     * The evaluation row's key: the evaluator's fingerprint (facts, evidence, deal) plus the mode, the outcome and
     * which governed register's state at the time produced it (a suspension, a retired or unreadable DECLINE_REASON;
     * "-" when none — so every key formed before the reason-code check is unchanged). The evaluator's own
     * fingerprint is kept in {@code inputs.evaluationFingerprint} for replay.
     */
    static String rowKey(AutoDecisionEvaluator.Result r, String mode, String outcome) {
        String register = "-";
        if (r.referReasons().stream().anyMatch(x -> x.startsWith(SUSPENDED))) register = "SUSPENDED";
        else if (r.referReasons().stream().anyMatch(x -> x.startsWith(REASON_CODE_INACTIVE))) register = "REASON_CODE_INACTIVE";
        else if (r.referReasons().stream().anyMatch(x -> x.startsWith(REASON_CODES_UNREADABLE))) register = "REASON_CODES_UNREADABLE";
        else if (r.referReasons().stream().anyMatch(x -> x.startsWith(STANDING_DECISION))) register = "STANDING_DECISION";
        else if (r.referReasons().stream().anyMatch(x -> x.startsWith(IN_PEOPLES_HANDS))) register = "IN_PEOPLES_HANDS";
        else if (r.referReasons().stream().anyMatch(x -> x.startsWith(APPROVAL_ELIGIBILITY))) register = "APPROVAL_ELIGIBILITY";
        else if (r.referReasons().stream().anyMatch(x -> x.startsWith(APPROVAL_AUTHORITY))) register = "APPROVAL_AUTHORITY";
        String raw = r.fingerprint() + "|" + mode + "|" + outcome + "|" + register;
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
    private void gather(RouteFacts f, Map<String, Object> payload, Map<String, Boolean> evidence,
                        Map<String, Object> facts, List<String> notes) {
        CreditInputsDto in = f.inputs();
        // BDB week 3: the two approval evidence items, gathered only when a scheme of the pack in force lists them —
        // so a pack naming neither keeps its evidence map, fingerprints and row keys byte-identical.
        Set<String> listed = listedEvidence(payload);
        if (listed.contains("pricingAccepted")) {
            evidence.put("pricingAccepted", f.risk().pricing() != null && f.risk().pricing().acceptedBy() != null
                    && !f.risk().pricing().acceptedBy().isBlank());
        }
        if (listed.contains("noDeviations")) {
            evidence.put("noDeviations", f.deviations() != null && f.deviations().isEmpty());
        }
        boolean spread = Boolean.TRUE.equals(in.spreadConfirmed());
        evidence.put("spreadConfirmed", spread);
        evidence.put("ratingConfirmed", f.risk().rating() != null && f.risk().rating().confirmed());
        evidence.put("pricingOfRecord", f.risk().pricing() != null);
        facts.put("spreadConfirmed", spread);
        facts.put("deal.amount", f.amount());
        Integer tenor = dealTenorMonths(in.tenorMonths(), f.facilities());
        if (tenor != null) {
            facts.put("deal.tenorMonths", tenor);
        } else {
            notes.add("deal tenor: a proposed facility or sublimit of record states no positive tenor —"
                    + " deal.tenorMonths is not stated");
        }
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
        // KYC + screening: counterparty-service, read by the counterparty reference. H.0 rule 4: a missing or NOT-FINAL
        // input is unstated — the fact is left out, so a rule on it is NOT_EVALUATED and the deal REFERs — never read as
        // false. Only a terminal state is a fact: KYC VERIFIED / REJECTED; screening every hit cleared / a hit exited.
        // The evidence flag (is it evidenced as good?) is true only for the positive terminal state.
        Map<String, Object> cp = null;
        try {
            cp = counterparty.get().uri("/api/counterparties/by-reference/{r}", in.counterpartyRef())
                    .retrieve().body(Map.class);
            if (cp == null) throw new IllegalStateException("counterparty-service answered no counterparty record");
        } catch (RuntimeException e) {
            cp = null;
            notes.add("counterparty KYC / screening: " + UpstreamErrors.reason("counterparty-service", e)
                    + " — kycVerified and screeningClear are not stated");
        }
        Object kycStatus = cp == null ? null : cp.get("kycStatus");
        Boolean kyc = kycFact(kycStatus);
        if (kyc != null) facts.put("kycVerified", kyc);
        else if (cp != null) notes.add("KYC status " + (kycStatus == null ? "not stated" : kycStatus)
                + " is not final — kycVerified is not stated");
        evidence.put("kycVerified", Boolean.TRUE.equals(kyc));
        Boolean clear = null;
        Object id = cp == null ? null : cp.get("id");
        if (id != null) {
            try {
                List<Map<String, Object>> hits = counterparty.get().uri("/api/counterparties/{id}/screening", id)
                        .retrieve().body(List.class);
                if (hits == null) throw new IllegalStateException("counterparty-service answered no screening list");
                clear = screeningFact(hits);
                if (clear == null) {
                    long pending = hits.stream().filter(h -> screeningPending(h.get("disposition"))).count();
                    notes.add(pending + " screening hit(s) await a person's disposition (OPEN / ESCALATED)"
                            + " — screeningClear is not stated");
                }
            } catch (RuntimeException e) {
                notes.add("screening: " + UpstreamErrors.reason("counterparty-service", e)
                        + " — screeningClear is not stated");
            }
        } else if (cp != null) {
            notes.add("screening: the counterparty record states no id — screeningClear is not stated");
        }
        if (clear != null) facts.put("screeningClear", clear);
        evidence.put("screeningClear", Boolean.TRUE.equals(clear));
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
        p.put("spreadOfRecord", spreadPin(f.spreadVersions()));
        p.put("pricing", pricingPin(f.risk().pricing()));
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

    /**
     * The spread of record the ratios and {@code spreadConfirmed} came from (H.0 rule 5): the latest version of the
     * chain routing read, when that chain states it confirmed — origination's {@code spreadConfirmed} is true only
     * while the latest version is. Anything else is NOT_STATED with the reason; no version is invented.
     */
    static Map<String, Object> spreadPin(JsonNode versions) {
        JsonNode latest = null;
        if (versions != null && versions.isArray()) {
            for (JsonNode v : versions) {
                if (v == null || !v.hasNonNull("versionNo") || !v.get("versionNo").canConvertToInt()) continue;
                if (latest == null || v.get("versionNo").asInt() > latest.get("versionNo").asInt()) latest = v;
            }
        }
        if (latest == null) {
            return notStated("the spread version chain (origination spread/versions) states no version");
        }
        int no = latest.get("versionNo").asInt();
        if (!latest.path("confirmed").asBoolean(false)) {
            return notStated("the latest spread version v" + no + " is not stated confirmed by the version chain");
        }
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("versionNo", no);
        m.put("createdAt", text(latest.get("createdAt")));
        m.put("confirmedBy", text(latest.get("confirmedBy")));
        m.put("confirmedAt", text(latest.get("confirmedAt")));
        m.put("source", "origination GET /api/applications/{ref}/spread/versions");
        return m;
    }

    /**
     * The pricing row {@code pricing.raroc} / {@code pricing.belowHurdle} came from, by id, as risk-service's summary
     * states it, with whether a named person accepted it as the price of record. NOT_STATED when the summary states
     * no pricing row or no id for it.
     */
    static Map<String, Object> pricingPin(UpstreamClient.PricingDto pricing) {
        if (pricing == null) return notStated("risk-service's summary states no pricing for the deal");
        if (pricing.id() == null) return notStated("risk-service's summary states no id for its pricing row");
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("pricingResultId", pricing.id());
        m.put("createdAt", pricing.createdAt());
        m.put("priceOfRecordAccepted", pricing.acceptedBy() != null && !pricing.acceptedBy().isBlank());
        if (pricing.acceptedBy() != null) m.put("acceptedBy", pricing.acceptedBy());
        if (pricing.acceptedAt() != null) m.put("acceptedAt", pricing.acceptedAt());
        m.put("source", "risk GET /api/risk/{ref} pricing");
        return m;
    }

    private static Map<String, Object> notStated(String reason) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("status", "NOT_STATED");
        m.put("reason", reason);
        return m;
    }

    private static String text(JsonNode n) {
        return n == null || n.isNull() ? null : n.asText();
    }

    /**
     * KYC as a fact of record: VERIFIED = true, REJECTED = false (the terminal states). NOT_STARTED, IN_PROGRESS,
     * PENDING_REVIEW, RE_KYC_DUE, an unknown or absent status = null (not final: unstated, never false).
     */
    static Boolean kycFact(Object status) {
        String s = status == null ? null : String.valueOf(status).trim().toUpperCase(Locale.ROOT);
        if (Enums.KycStatus.VERIFIED.name().equals(s)) return Boolean.TRUE;
        if (Enums.KycStatus.REJECTED.name().equals(s)) return Boolean.FALSE;
        return null;
    }

    /**
     * Screening as a fact of record: null while any hit awaits a person (OPEN, ESCALATED, or a disposition this lane
     * does not know) — an automated decline is never formed on an unreviewed hit; else false when a hit was EXITED;
     * else true (every hit cleared, or none raised).
     */
    static Boolean screeningFact(List<Map<String, Object>> hits) {
        if (hits == null) return null;
        boolean adverse = false;
        for (Map<String, Object> h : hits) {
            Object d = h == null ? null : h.get("disposition");
            if (screeningPending(d)) return null;
            if (SCREENING_ADVERSE.contains(String.valueOf(d).trim().toUpperCase(Locale.ROOT))) adverse = true;
        }
        return !adverse;
    }

    private static boolean screeningPending(Object disposition) {
        String d = disposition == null ? "" : String.valueOf(disposition).trim().toUpperCase(Locale.ROOT);
        return !SCREENING_CLEAR.contains(d) && !SCREENING_ADVERSE.contains(d);
    }

    /**
     * A REFER of the evaluation {@code r} because of a governed register's state at decision time: the pack's rule
     * results, inputs and fingerprint are kept (replay reproduces them), nothing is decided.
     */
    private static AutoDecisionEvaluator.Result referredByRegister(AutoDecisionEvaluator.Result r, String reason) {
        List<String> refer = new ArrayList<>(r.referReasons());
        refer.add(0, reason);
        return new AutoDecisionEvaluator.Result(AutoDecisionEvaluator.Outcome.REFER, r.schemeCode(), List.of(),
                List.of(), refer, r.ruleResults(), r.inputs(), r.fingerprint());
    }

    /**
     * Null when every reason code the firing rule(s) name is an ACTIVE DECLINE_REASON now; else the refer reason. The
     * list is read strictly (ReasonCodeGuard): an outage is REFER with the reason, never a decision on a code the
     * platform cannot show is still governed.
     */
    private String inactiveReasonCodes(AutoDecisionEvaluator.Result r, String packCode, int packVersion) {
        Map<String, Map<String, Object>> usable;
        try {
            usable = reasonCodes.usable(ReasonCodes.DECLINE);
        } catch (RuntimeException e) {
            return REASON_CODES_UNREADABLE + " the DECLINE_REASON list cannot be read ("
                    + UpstreamErrors.reason("config-service", e) + "), so no automated decline is formed on "
                    + HumanText.list(r.reasonCodes());
        }
        List<String> inactive = ReasonCodes.unknown(r.reasonCodes(), usable);
        if (inactive.isEmpty()) return null;
        return REASON_CODE_INACTIVE + " " + HumanText.list(inactive) + " " + (inactive.size() == 1 ? "is" : "are")
                + " no longer an active DECLINE_REASON code (named by decline rule(s) " + HumanText.list(r.ruleIds())
                + " of " + packCode + " v" + packVersion + ", retired since it was signed) — a person decides";
    }

    /** The reason codes the stored rule results' decline rules that held name (the pack's own outcome), in order. */
    private static List<String> wouldBeReasonCodes(Object ruleResults) {
        List<String> out = new ArrayList<>();
        if (!(ruleResults instanceof List<?> rows)) return out;
        for (Object o : rows) {
            if (!(o instanceof Map<?, ?> m)) continue;
            if (!"declineWhen".equals(String.valueOf(m.get("list"))) || !"PASS".equals(String.valueOf(m.get("status")))) continue;
            if (m.get("reasonCode") == null) continue;
            String c = String.valueOf(m.get("reasonCode")).trim().toUpperCase(Locale.ROOT);
            if (!out.contains(c)) out.add(c);
        }
        return out;
    }

    private static String signers(Map<String, Object> pack) {
        List<String> s = new ArrayList<>();
        if (pack.get("policySignedOffBy") != null) s.add(String.valueOf(pack.get("policySignedOffBy")));
        if (pack.get("modelRiskSignedOffBy") != null) s.add(String.valueOf(pack.get("modelRiskSignedOffBy")));
        return String.join(", ", s);
    }

    /**
     * The active pack (with its signers), or null when there is none / it cannot be read (logged, REFER). Package-visible
     * for the channel's instant decision (H.7), which states which pack its request was formed under.
     */
    @SuppressWarnings("unchecked")
    Map<String, Object> activePack(String jurisdiction) {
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
     * BDB H.5: whether the kill switch (AUTO_DECISION_CONTROL — the ONE suspension register; it absorbed
     * AUTO_DECISION_SUSPENSION) covers this pack / scheme. Unreadable = SUSPENDED (fail closed): nothing is decided
     * without knowing.
     */
    private String suspended(String packCode, String scheme) {
        if (control == null) {
            return "the kill switch (AUTO_DECISION_CONTROL) is not available in this service, so nothing is decided automatically";
        }
        return control.suspension(packCode, scheme);
    }

    private static String str(Object o) {
        return o == null ? null : String.valueOf(o);
    }

    // ================================================================ BDB week 3: approvals

    /** Every evidence item any scheme of the payload lists. */
    /**
     * Review b-autodecision-2: the deal's tenor fact ({@code deal.tenorMonths}, which a scheme's
     * {@code approveCaps.maxTenorMonths} and any tenor rule read) is its LONGEST tenor of record — every proposed
     * facility's own tenor, and every sublimit's override of it (a sublimit stating none runs on its parent's) — never
     * the application header alone, which only the primary facility mirrors: a 120-month second facility must not pass
     * a 60-month cap on a 36-month header. A facility or sublimit whose tenor is not positive leaves the fact unstated
     * (null: a cap or rule on it is NOT_EVALUATED, so the case REFERs, never read as 0). With no facility listed, or
     * none handed over (the older {@link RouteFacts} shapes), it is the header's tenor, as before.
     */
    static Integer dealTenorMonths(int headerTenor,
                                   List<com.helix.decision.client.UpstreamClient.FacilityViewDto> facilities) {
        if (facilities == null || facilities.isEmpty()) return headerTenor;
        int max = 0;
        for (com.helix.decision.client.UpstreamClient.FacilityViewDto fv : facilities) {
            if (fv == null || fv.tenorMonths() <= 0) return null;
            max = Math.max(max, fv.tenorMonths());
            if (fv.sublimits() == null) continue;
            for (com.helix.decision.client.UpstreamClient.SublimitViewDto sl : fv.sublimits()) {
                if (sl == null || sl.tenorMonths() == null) continue;
                if (sl.tenorMonths() <= 0) return null;
                max = Math.max(max, sl.tenorMonths());
            }
        }
        return max;
    }

    static Set<String> listedEvidence(Map<String, Object> payload) {
        Set<String> out = new java.util.HashSet<>();
        if (payload != null && payload.get("schemes") instanceof List<?> schemes) {
            for (Object o : schemes) {
                if (o instanceof Map<?, ?> s && s.get("requiredEvidence") instanceof List<?> ev) {
                    for (Object e : ev) out.add(String.valueOf(e));
                }
            }
        }
        return out;
    }

    @SuppressWarnings("unchecked")
    static Map<String, Object> scheme(Map<String, Object> payload, String code) {
        if (code == null || payload == null || !(payload.get("schemes") instanceof List<?> schemes)) return null;
        for (Object o : schemes) {
            if (o instanceof Map<?, ?> s && code.equals(String.valueOf(s.get("code")))) return (Map<String, Object>) s;
        }
        return null;
    }

    /** The scheme's standard conditions ({code, title, description?, mandatory?}), in order; empty when none. */
    static List<Map<String, Object>> standardConditions(Map<String, Object> scheme) {
        List<Map<String, Object>> out = new ArrayList<>();
        if (scheme != null && scheme.get("standardConditions") instanceof List<?> l) {
            for (Object o : l) {
                if (!(o instanceof Map<?, ?> m)) continue;
                Map<String, Object> c = new LinkedHashMap<>();
                c.put("code", str(m.get("code")));
                c.put("title", str(m.get("title")));
                if (m.get("description") != null) c.put("description", str(m.get("description")));
                c.put("mandatory", m.get("mandatory") == null || Boolean.TRUE.equals(m.get("mandatory")));
                out.add(c);
            }
        }
        return out;
    }

    private static String tierOf(Map<String, Object> pins) {
        Object g = pins.get("approvalGates");
        Object t = g instanceof Map<?, ?> m && m.get("approvalTier") instanceof Map<?, ?> tm ? tm.get("requiredAuthority") : null;
        return t == null ? "the DoA tier (not stated)" : "the DoA tier " + t;
    }

    /**
     * The lane's three checks before an automated approval, in order; null when all hold, else the REFER reason. Each
     * check's input goes on {@code gates} (pinned on the row): the standing decision id, the eligibility outcome, the
     * dry DoA tier. The dry tier is asked for only when the first two hold.
     */
    String approvalGate(RouteFacts f, Map<String, Object> scheme, Map<String, Object> gates) {
        CreditDecision standing = standingApproval(f.reference());
        gates.put("standingDecisionId", standing == null ? null : standing.getId());
        if (standing != null) {
            return STANDING_DECISION + " the decision of record #" + standing.getId() + " is already a binding "
                    + standing.getOutcome() + " (decided by " + standing.getDecidedBy() + ") — a re-route over an"
                    + " approval goes to people";
        }
        Object el = f.eligibility() == null ? null : f.eligibility().get("outcome");
        gates.put("eligibilityOutcome", el == null ? null : String.valueOf(el));
        gates.put("eligibilityOverrideId", f.eligibility() == null ? null : f.eligibility().get("overrideId"));
        if (!"ELIGIBLE".equals(el == null ? null : String.valueOf(el))) {
            return APPROVAL_ELIGIBILITY + " the eligibility verdict is " + (el == null ? "not stated" : el)
                    + ", not ELIGIBLE — an automated approval needs every eligibility rule passed; a person decides";
        }
        Object maxAuthority = scheme == null || !(scheme.get("approveCaps") instanceof Map<?, ?> caps) ? null
                : caps.get("maxAuthority");
        gates.put("maxAuthority", maxAuthority);
        Map<String, Object> tier;
        try {
            tier = f.approvalTier() == null ? null : f.approvalTier().get();
        } catch (RuntimeException e) {
            tier = Map.of("refused", String.valueOf(e.getMessage()));
        }
        gates.put("approvalTier", tier);
        if (tier == null) {
            return APPROVAL_AUTHORITY + " the DoA tier the case routes to is not stated — a person decides";
        }
        if (tier.get("refused") != null) {
            return APPROVAL_AUTHORITY + " the DoA route run dry refused the case (" + tier.get("refused")
                    + ") — a person decides";
        }
        String required = str(tier.get("requiredAuthority"));
        if (maxAuthority == null || !Authorities.isKnown(String.valueOf(maxAuthority))) {
            return APPROVAL_AUTHORITY + " the scheme's approveCaps.maxAuthority is not a known authority — a person decides";
        }
        if (Authorities.isCommitteeClass(String.valueOf(maxAuthority))) {
            return APPROVAL_AUTHORITY + " the scheme's approveCaps.maxAuthority " + maxAuthority + " is committee-class —"
                    + " an automated approval is never in committee authority; a person decides";
        }
        if (required == null || !Authorities.isKnown(required)) {
            return APPROVAL_AUTHORITY + " the DoA tier " + required + " is not a known authority — a person decides";
        }
        if (Authorities.isCommitteeClass(required) || Boolean.TRUE.equals(tier.get("committee"))) {
            return APPROVAL_AUTHORITY + " the case routes to " + required + ", a committee — an automated approval is"
                    + " never in committee authority";
        }
        if (Boolean.TRUE.equals(tier.get("normLifted"))
                || (tier.get("normsBreached") instanceof List<?> b && !b.isEmpty())) {
            return APPROVAL_AUTHORITY + " an exposure-norm breach lifts the case to " + required + " — a person decides";
        }
        if (Authorities.rank(required) > Authorities.rank(String.valueOf(maxAuthority))) {
            return APPROVAL_AUTHORITY + " the case routes to " + required + ", above the scheme's maxAuthority "
                    + maxAuthority + " — a person decides";
        }
        return null;
    }

    /**
     * The automated approval this same pack version already made on these same facts (its evaluation row's key), when
     * it is still the binding decision of record and no row was written after it; null otherwise. Review b-r2-2: once
     * people have routed the case again after it (a round, or a send-back, which leave it the decision of record under
     * their review), a route is no longer a retry of the one that made it: it goes to people (STANDING_DECISION), so
     * the case people hold is decided by a person.
     */
    private CreditDecision sameApproval(String reference, Map<String, Object> pack, String key) {
        String code = String.valueOf(pack.get("code"));
        int version = ((Number) pack.get("version")).intValue();
        return tx.execute(st -> {
            AutoDecision prior = autoDecisions.findFirstByApplicationReferenceAndPackCodeAndPackVersionAndFingerprint(
                    reference, code, version, key).orElse(null);
            if (prior == null || prior.getDecisionId() == null) return null;
            if (!decisions.findByApplicationReferenceAndIdGreaterThanOrderByIdAsc(reference, prior.getDecisionId())
                    .isEmpty()) return null;
            CreditDecision standing = standingApproval(reference);
            return standing != null && standing.getId().equals(prior.getDecisionId()) ? standing : null;
        });
    }

    /**
     * Review b-governance-1: the application's latest decision when it is a person's round still PENDING_APPROVAL (a
     * human route — single signatory or a committee with no vote cast, which routing lets a re-route replace); null
     * otherwise. An automated row is never pending.
     */
    private CreditDecision pendingHumanRound(String reference) {
        return tx.execute(st -> decisions.findFirstByApplicationReferenceOrderByCreatedAtDesc(reference)
                .filter(d -> "PENDING_APPROVAL".equals(d.getStatus()) && !MODE_AUTOMATED.equals(d.getDecisionMode()))
                .orElse(null));
    }

    /**
     * The binding approval of record, read the way origination derives the status of record ({@code StatusOfRecord}):
     * newest first, a PENDING_APPROVAL row is never binding, an AUTOMATED decision a later row supersedes (an override's
     * or an appeal's route) is lifted, and a DECIDED REFER (a send-back) cannot lift what lies beneath it — so each is
     * skipped. The first row left is the binding decision: returned when it is APPROVE / CONDITIONAL_APPROVE, else
     * (a DECLINE) null. Null too when nothing binding exists. Review b-autodecision-1: it used to stop at the newest
     * DECIDED row, so a person's send-back above an approval hid it and the lane could decide over it.
     */
    private CreditDecision standingApproval(String reference) {
        return tx.execute(st -> {
            for (CreditDecision d : decisions.findByApplicationReferenceOrderByCreatedAtDesc(reference)) {
                if (!"DECIDED".equals(d.getStatus())) continue;
                if (MODE_AUTOMATED.equals(d.getDecisionMode())
                        && decisions.findFirstByApplicationReferenceAndSupersedesDecisionIdOrderByIdAsc(
                        reference, d.getId()).isPresent()) {
                    continue;   // a superseded automated decision is not binding
                }
                if ("REFER".equals(d.getOutcome())) continue;   // a send-back lifts nothing beneath it
                boolean approval = "APPROVE".equals(d.getOutcome()) || "CONDITIONAL_APPROVE".equals(d.getOutcome());
                return approval ? d : null;
            }
            return null;
        });
    }
}
