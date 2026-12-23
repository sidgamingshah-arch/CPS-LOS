package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.facility.ServicingPolicy;
import com.helix.common.money.Money;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.decision.client.ServicingClient;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.client.UpstreamClient.DealEnvelopeDto;
import com.helix.decision.client.UpstreamClient.RulePackDto;
import com.helix.decision.entity.FacilityAmendment;
import com.helix.decision.entity.SettlementQuote;
import com.helix.decision.repo.FacilityAmendmentRepository;
import com.helix.decision.repo.ServicingAmendmentRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.math.BigDecimal;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

/**
 * Theme Q: the servicing side of a facility amendment — the closure guard on every proposal (A2) and the servicing
 * amendment types over the schedule of record, each through the amendment + DoA path with a governed reason code:
 * SETTLEMENT (A3) today. Called from {@code FacilityAmendmentService} at its anchors; it never depends on that service.
 *
 * <p><b>Propose</b> ({@link #propose}): the type must be enabled in {@code SERVICING_POLICY} (409
 * {@code SERVICING_TYPE_NOT_ENABLED}; the validator refuses enabling one whose implementation has not landed), the
 * facility not Islamic (409 {@code SERVICING_ISLAMIC_NOT_SUPPORTED}), the facility open and with no PROPOSED amendment,
 * under the facility's servicing lock. <b>Routing</b> is the TENOR_EXTENSION shape — the current deal total through
 * {@link DoaExposure#dealTotal} with no override, the FX pin when FX was used, {@link DoaRouter#resolve} with the scoped
 * facts when the matrix declares scoped levels, then {@link DoaRouter#enforceCommitteeClass}; no exposure norm is
 * evaluated (the amount does not change). The {@code FACILITY_AMENDMENT_PROPOSED} event carries the same detail keys.
 *
 * <p><b>SETTLEMENT</b> {@code {quoteId, waive {ACCRUED_INTEREST?, PREPAYMENT_FEE?}}}: each waiver at most the quote's
 * figure and waivable under the policy; a principal waiver is 409 {@code SETTLEMENT_PRINCIPAL_CONCESSION} (the
 * collections write-off is its path); a nil concession is 400 {@code SETTLEMENT_NO_CONCESSION}; an expired quote 409
 * {@code SETTLEMENT_QUOTE_EXPIRED}; a quote whose inputs moved 409 {@code SETTLEMENT_QUOTE_MOVED}. The route is lifted to
 * the authority the concession itself routes to as a fresh exposure with a deviation (the write-off pattern), never
 * below it. Approval re-verifies the quote and moves NOTHING: no facility, limit or schedule is written; the payment is
 * an ordinary repayment and the closure (SETTLED) is a second act.
 */
@Service
public class ServicingAmendmentService {

    public static final Set<String> WAIVE_KEYS = Set.of("ACCRUED_INTEREST", "PREPAYMENT_FEE");

    private final FacilityServicingState state;
    private final ServicingInputs inputs;
    private final ServicingClient client;
    private final UpstreamClient upstream;
    private final DoaRouter doaRouter;
    private final DoaExposure exposures;
    private final RoutingFxPin fxPin;
    private final FacilityAmendmentRepository amendments;
    private final ServicingAmendmentRepository servicingAmendments;
    private final SettlementQuoteService quotes;
    private final PersonGate persons;
    private final ActorDirectory roles;
    private final AuditService audit;
    private final TransactionTemplate tx;

    public ServicingAmendmentService(FacilityServicingState state, ServicingInputs inputs, ServicingClient client,
                                     UpstreamClient upstream, DoaRouter doaRouter, DoaExposure exposures,
                                     RoutingFxPin fxPin, FacilityAmendmentRepository amendments,
                                     ServicingAmendmentRepository servicingAmendments, SettlementQuoteService quotes,
                                     PersonGate persons, ActorDirectory roles, AuditService audit,
                                     PlatformTransactionManager txm) {
        this.state = state;
        this.inputs = inputs;
        this.client = client;
        this.upstream = upstream;
        this.doaRouter = doaRouter;
        this.exposures = exposures;
        this.fxPin = fxPin;
        this.amendments = amendments;
        this.servicingAmendments = servicingAmendments;
        this.quotes = quotes;
        this.persons = persons;
        this.roles = roles;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
    }

    public record ProposeRequest(String type, String reasonCode, String reason, Map<String, Object> terms) {
    }

    // ============================================================ the anchors in FacilityAmendmentService

    /** 409 FACILITY_CLOSED / FACILITY_CLOSURE_PENDING before an amendment of a closed / closing facility is proposed. */
    public void guardPropose(String applicationReference, String facilityRef) {
        state.requireOpen(applicationReference, facilityRef, "proposing an amendment");
    }

    /** Whether the amendment is a servicing type this service decides. */
    public boolean handles(FacilityAmendment a) {
        return a != null && a.getAmendmentType() != null
                && ServicingScheduleService.SERVICING_TYPES.contains(a.getAmendmentType());
    }

    /**
     * The approval of a servicing amendment, inside {@code FacilityAmendmentService.approve}'s transaction, after its
     * proposer / committee-class / authority-rank checks. Takes the facility lock and re-reads the status as stored.
     */
    public FacilityAmendment approveServicing(FacilityAmendment a, String comment, String actor) {
        state.lock(a.getApplicationReference(), a.getFacilityRef());
        String status = servicingAmendments.statusOf(a.getId()).orElse(null);
        if (!"PROPOSED".equals(status)) throw ApiException.conflict("Amendment is " + status);
        if (!ServicingPolicy.BUILT_TYPES.contains(a.getAmendmentType())) {
            throw ApiException.conflict("SERVICING_TYPE_NOT_BUILT: amendment #" + a.getId() + " is a "
                    + a.getAmendmentType() + " amendment, whose approval is not built");
        }
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("facilityRef", a.getFacilityRef());
        detail.put("type", a.getAmendmentType());
        detail.put("requiredAuthority", a.getRequiredAuthority());
        String summary;
        if ("SETTLEMENT".equals(a.getAmendmentType())) {
            SettlementQuote q = requireQuoteCurrent(a.getSettlementQuoteId(), "approved");
            detail.put("quoteRef", q.getQuoteRef());
            detail.put("movesNothing", true);
            summary = "the settlement concession on " + q.getQuoteRef() + " — nothing on the facility, the limit or the"
                    + " schedule moves; the payment is a repayment and the closure (SETTLED) is a second act";
        } else {
            throw ApiException.conflict("SERVICING_TYPE_NOT_BUILT: amendment #" + a.getId() + " is a "
                    + a.getAmendmentType() + " amendment, whose approval is not built");
        }
        a.setStatus("APPROVED");
        a.setDecidedBy(actor);
        a.setDecidedAt(Instant.now());
        a.setDecisionComment(comment);
        FacilityAmendment saved = amendments.save(a);
        audit.human(actor, "FACILITY_AMENDMENT_APPROVED", "FacilityAmendment", String.valueOf(a.getId()),
                "Approved %s on %s under %s authority — %s".formatted(a.getAmendmentType(), a.getFacilityRef(),
                        a.getRequiredAuthority(), summary), detail);
        return saved;
    }

    /** A rejected amendment's servicing follow-up (nothing for a SETTLEMENT: it carries no draft). */
    public void onRejected(FacilityAmendment a, String actor) {
        // A SETTLEMENT carries no draft schedule; nothing else to reject.
    }

    // ============================================================ propose

    public FacilityAmendment propose(String ref, String fac, ProposeRequest req, String reasonCode, String actor) {
        ServicingScheduleService.requireActor(actor, "proposing a servicing amendment");
        persons.requirePerson(actor, "proposing a servicing amendment");
        roles.require(actor, ProtectedAction.FACILITY_AMEND_PROPOSE);
        if (req == null || req.type() == null || req.type().isBlank()) {
            throw ApiException.badRequest("type is required (" + HumanText.sorted(ServicingScheduleService.SERVICING_TYPES)
                    + ")");
        }
        String type = req.type().strip().toUpperCase(Locale.ROOT);
        if (!ServicingScheduleService.SERVICING_TYPES.contains(type)) {
            throw ApiException.badRequest("'" + type + "' is not a servicing amendment type ("
                    + HumanText.sorted(ServicingScheduleService.SERVICING_TYPES) + "); amount and tenor changes go"
                    + " through POST /api/amendments/{ref}/propose");
        }
        ServicingClient.PolicyOfRecord policy = client.policy();
        if (!policy.policy().enabled(type) || !ServicingPolicy.BUILT_TYPES.contains(type)) {
            throw ApiException.conflict("SERVICING_TYPE_NOT_ENABLED: the " + type + " servicing amendment is not enabled"
                    + " in " + policy.label() + "; nothing was proposed");
        }
        ServicingInputs.FacilityOfRecord f = inputs.facility(ref, fac);
        inputs.refuseIslamic(f, "a " + type + " servicing amendment");
        Map<String, Object> terms = req.terms() == null ? Map.of() : req.terms();
        String reason = req.reason() == null || req.reason().isBlank() ? null : req.reason().strip();
        if ("SETTLEMENT".equals(type)) return proposeSettlement(ref, fac, f, policy, terms, reason, reasonCode, actor);
        throw ApiException.conflict("SERVICING_TYPE_NOT_ENABLED: the " + type + " servicing amendment is not built");
    }

    private FacilityAmendment proposeSettlement(String ref, String fac, ServicingInputs.FacilityOfRecord f,
                                                ServicingClient.PolicyOfRecord policy, Map<String, Object> terms,
                                                String reason, String reasonCode, String actor) {
        for (String k : terms.keySet()) {
            if (!Set.of("quoteId", "waive").contains(k)) {
                throw ApiException.badRequest("terms." + k + " is not a SETTLEMENT term (allowed: quoteId, waive)");
            }
        }
        Long quoteId = longValue(terms.get("quoteId"), "terms.quoteId");
        if (quoteId == null) throw ApiException.badRequest("terms.quoteId (the settlement quote conceded on) is required");
        SettlementQuote q = quotes.get(quoteId);
        if (!ref.equals(q.getApplicationReference()) || !fac.equals(q.getFacilityRef())) {
            throw ApiException.badRequest("Settlement quote " + q.getQuoteRef() + " is for " + q.getFacilityRef() + " on "
                    + q.getApplicationReference() + ", not " + fac + " on " + ref);
        }
        if (SettlementQuoteService.expired(q)) {
            throw ApiException.conflict("SETTLEMENT_QUOTE_EXPIRED: quote " + q.getQuoteRef() + " was for "
                    + q.getSettlementDate() + "; quote again");
        }
        Object rawWaive = terms.get("waive");
        if (!(rawWaive instanceof Map<?, ?> waive) || waive.isEmpty()) {
            throw ApiException.badRequest("SETTLEMENT_NO_CONCESSION: terms.waive names no concession; with nothing waived,"
                    + " pay the quote and close the facility as REPAID");
        }
        int minor = RepaymentScheduleEngine.minorUnits(q.getCurrency());
        Map<String, Object> waived = new LinkedHashMap<>();
        BigDecimal concession = BigDecimal.ZERO;
        for (Map.Entry<?, ?> e : new java.util.TreeMap<>(waive).entrySet()) {
            String k = String.valueOf(e.getKey()).strip().toUpperCase(Locale.ROOT);
            if ("PRINCIPAL".equals(k) || "OUTSTANDING_PRINCIPAL".equals(k)) {
                throw ApiException.conflict("SETTLEMENT_PRINCIPAL_CONCESSION: a settlement may not waive principal; a"
                        + " principal concession is a collections write-off, routed on its own amount");
            }
            if (!WAIVE_KEYS.contains(k)) {
                throw ApiException.badRequest("terms.waive." + e.getKey() + " is not a settlement component (allowed: "
                        + HumanText.sorted(WAIVE_KEYS) + ")");
            }
            if (!policy.policy().waivable().contains(k)) {
                throw ApiException.conflict("SETTLEMENT_WAIVER_NOT_ALLOWED: " + k + " is not waivable under "
                        + policy.label() + " (waivable: " + HumanText.sorted(policy.policy().waivable()) + ")");
            }
            BigDecimal amt = decimal(e.getValue(), "terms.waive." + k);
            if (amt.signum() < 0) throw ApiException.badRequest("terms.waive." + k + " may not be negative");
            BigDecimal cap = "ACCRUED_INTEREST".equals(k) ? q.getAccruedInterest() : q.getPrepaymentFee();
            BigDecimal rounded = RepaymentScheduleEngine.round(amt, minor);
            if (rounded.compareTo(RepaymentScheduleEngine.round(cap, minor)) > 0) {
                throw ApiException.badRequest("terms.waive." + k + " (" + rounded.toPlainString() + ") is above the"
                        + " quote's " + k.toLowerCase(Locale.ROOT).replace('_', ' ') + " ("
                        + RepaymentScheduleEngine.round(cap, minor).toPlainString() + " " + q.getCurrency() + ")");
            }
            waived.put(k, rounded);
            concession = concession.add(rounded);
        }
        if (concession.signum() == 0) {
            throw ApiException.badRequest("SETTLEMENT_NO_CONCESSION: the concession totals 0; with nothing waived, pay"
                    + " the quote and close the facility as REPAID");
        }
        Route route = route(ref, fac, f);
        // The concession routes as a fresh exposure with a deviation (the write-off pattern), in the matrix currency.
        String qccy = ServicingLedger.norm(q.getCurrency());
        double concessionMatrix = qccy.equals(route.matrixCurrency()) ? concession.doubleValue()
                : DoaExposure.round2(concession.doubleValue() * route.fx().rate(qccy, route.matrixCurrency(), fac));
        DoaRouter.Routing concessionRoute = doaRouter.route(concessionMatrix, route.grade(), true, route.doaPack());
        DoaRouter.Routing base = route.base();
        boolean lifted = Authorities.rank(concessionRoute.requiredAuthority()) > Authorities.rank(base.requiredAuthority());
        if (lifted) {
            base = doaRouter.liftTo(base, concessionRoute.requiredAuthority(), " · settlement concession of "
                    + concession.toPlainString() + " " + qccy + " routes to " + concessionRoute.requiredAuthority(),
                    route.doaPack());
        }
        DoaRouter.Routing routing = doaRouter.enforceCommitteeClass(base, route.doaPack().payload());
        Map<String, Object> stored = new LinkedHashMap<>();
        stored.put("quoteId", q.getId());
        stored.put("quoteRef", q.getQuoteRef());
        stored.put("quoteFingerprint", q.getFingerprint());
        stored.put("waive", waived);
        stored.put("concession", concession);
        stored.put("concessionCurrency", qccy);
        stored.put("concessionInMatrixCurrency", concessionMatrix);
        stored.put("concessionAuthority", concessionRoute.requiredAuthority());
        stored.put("liftedByConcession", lifted);
        stored.put("quoteTotal", RepaymentScheduleEngine.round(q.getTotal(), minor));
        stored.put("amountToSettle", RepaymentScheduleEngine.round(q.getTotal().subtract(concession), minor));
        final BigDecimal conceded = concession;
        return tx.execute(st -> {
            state.requireOpen(ref, fac, "proposing a settlement");
            requireNoProposed(ref, fac);
            SettlementQuoteService.Replay r = quotes.replayLocal(q, f.currency(), policy);
            if (r.inputsMoved()) {
                throw ApiException.conflict("SETTLEMENT_QUOTE_MOVED: " + r.reason() + "; quote again");
            }
            FacilityAmendment a = newRow(ref, fac, f, "SETTLEMENT", route, routing, reason, reasonCode, actor);
            a.setServicingTerms(stored);
            a.setSettlementQuoteId(q.getId());
            FacilityAmendment saved = amendments.save(a);
            Map<String, Object> detail = proposedDetail(fac, "SETTLEMENT", route, routing, reasonCode);
            detail.put("servicingTerms", stored);
            audit.human(actor, "FACILITY_AMENDMENT_PROPOSED", "FacilityAmendment", String.valueOf(saved.getId()),
                    "SETTLEMENT on %s: concession %s %s on quote %s (total %s); routed to %s on %.2f %s (deal total)%s"
                            .formatted(fac, conceded.toPlainString(), qccy, q.getQuoteRef(),
                                    RepaymentScheduleEngine.round(q.getTotal(), minor).toPlainString(),
                                    routing.requiredAuthority(), route.total().amount(), route.matrixCurrency(),
                                    routing.committee() ? " — COMMITTEE-CLASS: no single signature can approve it" : ""),
                    detail);
            return saved;
        });
    }

    // ============================================================ routing (the TENOR_EXTENSION shape)

    /** The base routing of a servicing amendment, and what it was formed from. */
    record Route(RulePackDto doaPack, String matrixCurrency, String matrixCurrencySource, DoaExposure.Fx fx,
                 DoaExposure.DealTotal total, Map<String, Object> fxSnapshot, String grade,
                 DoaRouter.Routing base, Map<String, Object> scopedLevel) {
    }

    /** Read outside any transaction: the matrix strictly, the deal total at current amounts, the FX pin, the grade. */
    Route route(String ref, String fac, ServicingInputs.FacilityOfRecord f) {
        DealEnvelopeDto env = f.deal();
        RulePackDto doaPack = upstream.doaMatrixStrict(env.jurisdiction());
        DoaExposure.MatrixCurrency mc = exposures.matrixCurrency(doaPack, env.jurisdiction());
        DoaExposure.Fx fx = exposures.fx(ref);
        DoaExposure.DealTotal total = exposures.dealTotal(ref, env,
                env.totalProposedAmount() == null ? 0.0 : env.totalProposedAmount(), env.currency(), mc.currency(),
                Map.of(), fx);
        Set<String> legs = new TreeSet<>();
        for (Map<String, Object> line : total.facilities()) {
            String ccy = line.get("currency") instanceof String s ? DoaExposure.norm(s) : null;
            if (ccy != null && !ccy.equals(mc.currency())) {
                legs.add(ccy);
                legs.add(mc.currency());
            }
        }
        Map<String, Object> fxSnapshot = fx.used() && !legs.isEmpty()
                ? fxPin.pin("the amendment of " + fac + " on " + ref, legs, mc.currency(), total.facilities())
                : null;
        UpstreamClient.RiskSummaryDto risk = upstream.riskSummaryOrNull(ref);
        String grade = risk == null || risk.rating() == null ? null : risk.rating().finalGrade();
        com.helix.common.policy.DealSelector.Facts facts = null;
        if (DoaRouter.hasScopedLevels(doaPack)) {
            UpstreamClient.CreditInputsDto in = upstream.creditInputs(ref);
            java.util.LinkedHashSet<String> types = new java.util.LinkedHashSet<>();
            for (Map<String, Object> line : total.facilities()) {
                Object t = line.get("facilityType");
                if (t != null && !String.valueOf(t).isBlank()) types.add(String.valueOf(t));
            }
            if (types.isEmpty() && in.facilityType() != null) types.add(in.facilityType());
            facts = com.helix.common.policy.DealSelector.Facts.of(in.jurisdiction(), in.segment(), types, in.scheme(),
                    in.sector(), total.amount(), mc.currency());
        }
        DoaRouter.Resolution resolution = doaRouter.resolve(total.amount(), grade, false, doaPack, facts);
        return new Route(doaPack, mc.currency(), mc.source(), fx, total, fxSnapshot, grade, resolution.routing(),
                resolution.scopedLevel());
    }

    /** The same detail keys {@code FacilityAmendmentService.proposeInternal} stamps (no exposure norm evaluated). */
    static Map<String, Object> proposedDetail(String fac, String type, Route route, DoaRouter.Routing routing,
                                              String reasonCode) {
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("facilityRef", fac);
        detail.put("type", type);
        detail.put("requiredAuthority", routing.requiredAuthority());
        detail.put("committeeClass", routing.committee());
        detail.put("quorumRequired", routing.committee() ? routing.quorum() : 1);
        detail.put("routedExposure", route.total().amount());
        detail.put("matrixCurrency", route.matrixCurrency());
        detail.put("matrixCurrencySource", route.matrixCurrencySource());
        detail.put("fxSource", route.fx().used() ? DoaExposure.FX_SOURCE : null);
        if (route.fxSnapshot() != null) detail.put("fxSnapshot", route.fxSnapshot());
        detail.put("facilities", route.total().facilities());
        detail.put("doaPackCode", route.doaPack().code());
        detail.put("doaPackVersion", route.doaPack().version());
        if (reasonCode != null) detail.put("reasonCode", reasonCode);
        detail.put("exposureNormsEvaluated", false);
        detail.put("exposureNormsBreached", List.of());
        if (route.scopedLevel() != null) detail.put("scopedDoaLevel", route.scopedLevel());
        return detail;
    }

    static FacilityAmendment newRow(String ref, String fac, ServicingInputs.FacilityOfRecord f, String type, Route route,
                                    DoaRouter.Routing routing, String reason, String reasonCode, String actor) {
        FacilityAmendment a = new FacilityAmendment();
        a.setApplicationReference(ref);
        a.setFacilityRef(fac);
        a.setAmendmentType(type);
        a.setCurrentAmount(Money.of(f.facility().amount()));
        a.setProposedAmount(null);
        a.setCurrentTenorMonths(f.facility().tenorMonths());
        a.setProposedTenorMonths(null);
        a.setRoutedExposure(Money.of(route.total().amount()));
        a.setFxSnapshot(route.fxSnapshot());
        a.setExposureNorms(null);
        a.setCurrency(f.currency() == null ? "INR" : f.currency());
        a.setReason(reason);
        if (reasonCode != null) a.setReasonCode(reasonCode);
        a.setRequiredAuthority(routing.requiredAuthority());
        a.setRuleApplied(routing.ruleApplied());
        a.setProposedBy(actor);
        return a;
    }

    /** One PROPOSED amendment per facility, of any type, as today. Call under the facility lock. */
    void requireNoProposed(String ref, String fac) {
        if (!amendments.findByApplicationReferenceAndFacilityRefAndStatus(ref, fac, "PROPOSED").isEmpty()) {
            throw ApiException.conflict("Facility " + fac + " already has a PROPOSED amendment — decide it before raising"
                    + " another");
        }
    }

    /** The quote of a SETTLEMENT, re-verified now: unexpired and with no input moved. */
    private SettlementQuote requireQuoteCurrent(Long quoteId, String act) {
        if (quoteId == null) {
            throw ApiException.conflict("SETTLEMENT_QUOTE_MOVED: the settlement amendment names no quote; it cannot be "
                    + act);
        }
        SettlementQuote q = quotes.get(quoteId);
        if (SettlementQuoteService.expired(q)) {
            throw ApiException.conflict("SETTLEMENT_QUOTE_EXPIRED: quote " + q.getQuoteRef() + " was for "
                    + q.getSettlementDate() + "; the settlement cannot be " + act + " — reject it and quote again");
        }
        SettlementQuoteService.Replay r = quotes.replayOf(q);
        if (r.inputsMoved()) {
            throw ApiException.conflict("SETTLEMENT_QUOTE_MOVED: " + r.reason() + "; the settlement cannot be " + act
                    + " — reject it and quote again");
        }
        return q;
    }

    // ============================================================ reads

    public List<FacilityAmendment> servicingOf(String ref, String fac) {
        return servicingAmendments.servicingOf(ref, fac);
    }

    // ============================================================ helpers

    static Long longValue(Object v, String at) {
        if (v == null) return null;
        if (v instanceof Number n && n.doubleValue() == Math.rint(n.doubleValue())) return n.longValue();
        try {
            return Long.parseLong(String.valueOf(v).strip());
        } catch (NumberFormatException e) {
            throw ApiException.badRequest(at + " must be a whole number");
        }
    }

    static BigDecimal decimal(Object v, String at) {
        if (v instanceof Number n) return new BigDecimal(n.toString());
        if (v instanceof String s && !s.isBlank()) {
            try {
                return new BigDecimal(s.strip());
            } catch (NumberFormatException e) {
                throw ApiException.badRequest(at + " must be a number");
            }
        }
        throw ApiException.badRequest(at + " must be a number");
    }
}
