package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.facility.ServicingPolicy;
import com.helix.common.money.Money;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.decision.client.LimitClient;
import com.helix.decision.client.ServicingClient;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.client.UpstreamClient.DealEnvelopeDto;
import com.helix.decision.client.UpstreamClient.RulePackDto;
import com.helix.decision.entity.FacilityAmendment;
import com.helix.decision.entity.RepaymentSchedule;
import com.helix.decision.entity.RepaymentScheduleRow;
import com.helix.decision.entity.SettlementQuote;
import com.helix.decision.repo.FacilityAmendmentRepository;
import com.helix.decision.repo.RepaymentScheduleRepository;
import com.helix.decision.repo.ServicingAmendmentRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.math.BigDecimal;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

/**
 * Theme Q: the servicing side of a facility amendment — the closure guard on every proposal (A2) and the servicing
 * amendment types over the schedule of record, each through the amendment + DoA path with a governed reason code:
 * SETTLEMENT (A3), DEFERRAL and POSTPONEMENT (A4). Called from {@code FacilityAmendmentService} at its anchors; it never depends on that service.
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
 *
 * <p><b>DEFERRAL</b> {@code {fromInstalment k, count n, recovery SPREAD|END}} and <b>POSTPONEMENT</b>
 * {@code {fromInstalment k, months m}} re-cut the ACTIVE schedule of record (409 {@code SCHEDULE_OF_RECORD_REQUIRED}
 * without one) into a DRAFT version (basis DEFERRAL / POSTPONEMENT, pinned to its base version) stored at proposal, so
 * the approver decides the exact rows. Row k must fall due after today (409 {@code SERVICING_ROW_PAST}), at proposal and
 * again at approval; rows before k are copied byte-identical. A DEFERRAL makes rows k..k+n−1 interest only and recovers
 * their principal equally over the rows after the block (SPREAD) or on the last row (END); a block that reaches the last
 * row is 409 {@code DEFERRAL_NO_RECOVERY_ROWS}; interest is recomputed on the higher balances; tenor and amount do not
 * change. A POSTPONEMENT inserts m / period interest-only rows at the gap's original due dates and shifts rows k.. by m
 * months; the tenor grows by m (schedule and facility both within {@code schedule.maxTenorMonths}), and on approval the
 * facility of record and the limit node take the new tenor. Approval activates the version (409 {@code SCHEDULE_MOVED}
 * when its base is no longer the ACTIVE version); a rejection marks it REJECTED.
 */
@Service
public class ServicingAmendmentService {

    public static final Set<String> WAIVE_KEYS = Set.of("ACCRUED_INTEREST", "PREPAYMENT_FEE");

    private final FacilityServicingState state;
    private final ServicingInputs inputs;
    private final ServicingClient client;
    private final UpstreamClient upstream;
    @org.springframework.beans.factory.annotation.Autowired private DoaOrgPlacement orgPlacement;
    private final DoaRouter doaRouter;
    private final DoaExposure exposures;
    private final RoutingFxPin fxPin;
    private final FacilityAmendmentRepository amendments;
    private final ServicingAmendmentRepository servicingAmendments;
    private final SettlementQuoteService quotes;
    private final ServicingScheduleService scheduleService;
    private final RepaymentScheduleRepository schedules;
    private final LimitClient limits;
    private final PersonGate persons;
    private final ActorDirectory roles;
    private final AuditService audit;
    private final TransactionTemplate tx;

    public ServicingAmendmentService(FacilityServicingState state, ServicingInputs inputs, ServicingClient client,
                                     UpstreamClient upstream, DoaRouter doaRouter, DoaExposure exposures,
                                     RoutingFxPin fxPin, FacilityAmendmentRepository amendments,
                                     ServicingAmendmentRepository servicingAmendments, SettlementQuoteService quotes,
                                     ServicingScheduleService scheduleService, RepaymentScheduleRepository schedules,
                                     LimitClient limits, PersonGate persons, ActorDirectory roles, AuditService audit,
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
        this.scheduleService = scheduleService;
        this.schedules = schedules;
        this.limits = limits;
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
        // The policy in force NOW governs the approval as well as the proposal: a type switched off since, or caps
        // lowered below the proposed terms, refuse the approval (the amendment stays PROPOSED; reject it).
        ServicingClient.PolicyOfRecord policy = client.policy();
        if (!policy.policy().enabled(a.getAmendmentType())) {
            throw ApiException.conflict("SERVICING_TYPE_NOT_ENABLED: the " + a.getAmendmentType() + " servicing amendment"
                    + " is no longer enabled in " + policy.label() + "; amendment #" + a.getId() + " was not approved");
        }
        if ("DEFERRAL".equals(a.getAmendmentType()) || "POSTPONEMENT".equals(a.getAmendmentType())) {
            Map<String, Object> stored = a.getServicingTerms() == null ? Map.of() : a.getServicingTerms();
            Set<String> inputKeys = "DEFERRAL".equals(a.getAmendmentType()) ? Set.of("fromInstalment", "count", "recovery")
                    : Set.of("fromInstalment", "months");
            Map<String, Object> proposed = new LinkedHashMap<>();
            for (String k : inputKeys) if (stored.containsKey(k)) proposed.put(k, stored.get(k));
            try {
                recutTerms(a.getAmendmentType(), proposed, policy);
            } catch (ApiException e) {
                throw ApiException.conflict("SERVICING_POLICY_MOVED: amendment #" + a.getId() + "'s terms are outside "
                        + policy.label() + " as it stands now (" + e.getMessage() + "); it was not approved");
            }
            if ("POSTPONEMENT".equals(a.getAmendmentType()) && a.getProposedTenorMonths() != null
                    && a.getProposedTenorMonths() > policy.policy().maxTenorMonths()) {
                throw ApiException.conflict("SERVICING_POLICY_MOVED: the postponement takes facility " + a.getFacilityRef()
                        + "'s tenor to " + a.getProposedTenorMonths() + " months, above " + policy.policy().maxTenorMonths()
                        + " months (" + policy.label() + " as it stands now); it was not approved");
            }
        }
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("facilityRef", a.getFacilityRef());
        detail.put("type", a.getAmendmentType());
        detail.put("requiredAuthority", a.getRequiredAuthority());
        detail.put("policyVersion", policy.version());
        String summary;
        if ("SETTLEMENT".equals(a.getAmendmentType())) {
            SettlementQuote q = requireQuoteCurrent(a.getSettlementQuoteId(), "approved");
            detail.put("quoteRef", q.getQuoteRef());
            detail.put("movesNothing", true);
            summary = "the settlement concession on " + q.getQuoteRef() + " — nothing on the facility, the limit or the"
                    + " schedule moves; the payment is a repayment and the closure (SETTLED) is a second act";
        } else if ("DEFERRAL".equals(a.getAmendmentType()) || "POSTPONEMENT".equals(a.getAmendmentType())) {
            RepaymentSchedule v = requireVersionCurrent(a);
            String amendmentRef = "AMD-" + a.getApplicationReference() + "-" + a.getId();
            if ("POSTPONEMENT".equals(a.getAmendmentType())) {
                Integer newTenor = a.getProposedTenorMonths();
                ServicingInputs.FacilityOfRecord f = inputs.facility(a.getApplicationReference(), a.getFacilityRef());
                // The facility's tenor of record is either the tenor proposed on or, after an earlier attempt whose
                // origination write committed before a later step failed and rolled back here, the target itself; both
                // writes below are absolute targets, idempotent on the amendment ref, so the retry completes.
                int tenorOfRecord = f.facility().tenorMonths();
                if (newTenor == null || (tenorOfRecord != a.getCurrentTenorMonths() && tenorOfRecord != newTenor)) {
                    throw ApiException.conflict("SCHEDULE_MOVED: facility " + a.getFacilityRef() + "'s tenor of record is "
                            + f.facility().tenorMonths() + " months, not the " + a.getCurrentTenorMonths() + " months"
                            + " the postponement was proposed on; reject it and propose again");
                }
                // Absolute targets, both retry-safe: a failure throws, rolls the transaction back, and leaves the
                // amendment PROPOSED and its version DRAFT (the TENOR_EXTENSION pattern).
                upstream.applyFacilityAmendment(a.getApplicationReference(), a.getFacilityRef(), null, newTenor,
                        amendmentRef, actor);
                limits.resyncFacility(a.getApplicationReference(), a.getFacilityRef(), null, newTenor, amendmentRef,
                        actor);
                a.setAppliedAt(Instant.now());
                detail.put("newTenorMonths", newTenor);
            }
            RepaymentSchedule prior = scheduleService.activate(v, actor, "Activated by the approval of "
                    + a.getAmendmentType() + " amendment #" + a.getId());
            detail.put("scheduleVersionId", v.getId());
            detail.put("scheduleVersionNo", v.getVersionNo());
            detail.put("supersededVersionNo", prior == null ? 0 : prior.getVersionNo());
            detail.put("amendmentRef", amendmentRef);
            summary = "schedule v" + v.getVersionNo() + " (" + a.getAmendmentType() + ") is now the schedule of record"
                    + (prior == null ? "" : ", v" + prior.getVersionNo() + " superseded")
                    + ("POSTPONEMENT".equals(a.getAmendmentType())
                    ? "; facility of record + limit node tenor " + a.getProposedTenorMonths() + " months (" + amendmentRef + ")"
                    : "; the facility amount, tenor and limit are unchanged");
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

    /**
     * A rejected amendment's servicing follow-up, inside {@code FacilityAmendmentService.reject}'s transaction: the DRAFT
     * version a DEFERRAL / POSTPONEMENT carries becomes REJECTED (a SETTLEMENT carries none).
     */
    /**
     * The reject of a servicing amendment, first in {@code FacilityAmendmentService.reject}'s transaction: takes the
     * facility lock, then re-reads the status as stored (a scalar read, since the managed instance may be stale) and
     * refuses one another decision already moved.
     */
    public FacilityAmendment lockForReject(FacilityAmendment a) {
        state.lock(a.getApplicationReference(), a.getFacilityRef());
        String status = servicingAmendments.statusOf(a.getId()).orElse(null);
        if (!"PROPOSED".equals(status)) throw ApiException.conflict("Amendment is " + status);
        return a;
    }

    public void onRejected(FacilityAmendment a, String actor) {
        if (a == null || a.getScheduleVersionId() == null) return;
        state.lock(a.getApplicationReference(), a.getFacilityRef());
        RepaymentSchedule v = schedules.findById(a.getScheduleVersionId()).orElse(null);
        if (v == null || !"DRAFT".equals(schedules.statusOf(v.getId()).orElse(null))) return;
        v.setStatus("REJECTED");
        v.setDecidedBy(actor);
        v.setDecidedAt(Instant.now());
        v.setDecisionNote("Rejected with " + a.getAmendmentType() + " amendment #" + a.getId());
        schedules.save(v);
        audit.human(actor, "SERVICING_SCHEDULE_REJECTED", "RepaymentSchedule", String.valueOf(v.getId()),
                "Schedule v%d (%s) for %s on %s rejected with amendment #%d".formatted(v.getVersionNo(), v.getBasis(),
                        v.getFacilityRef(), v.getApplicationReference(), a.getId()),
                Map.of("facilityRef", v.getFacilityRef(), "amendmentId", a.getId(), "basis", v.getBasis()));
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
        return proposeRecut(ref, fac, f, policy, type, terms, reason, reasonCode, actor);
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

    // ============================================================ DEFERRAL / POSTPONEMENT (a re-cut schedule version)

    /** The validated terms of a re-cut: k (1-based), the block / gap size and the recovery. */
    record Recut(String type, int fromInstalment, int count, String recovery, int months) {
    }

    static LocalDate today() {
        return LocalDate.now(ZoneOffset.UTC);
    }

    private Recut recutTerms(String type, Map<String, Object> terms, ServicingClient.PolicyOfRecord policy) {
        Set<String> allowed = "DEFERRAL".equals(type) ? Set.of("fromInstalment", "count", "recovery")
                : Set.of("fromInstalment", "months");
        for (String k : terms.keySet()) {
            if (!allowed.contains(k)) {
                throw ApiException.badRequest("terms." + k + " is not a " + type + " term (allowed: "
                        + HumanText.sorted(allowed) + ")");
            }
        }
        Long k = longValue(terms.get("fromInstalment"), "terms.fromInstalment");
        if (k == null || k < 1) throw ApiException.badRequest("terms.fromInstalment (the first instalment, from 1) is required");
        ServicingPolicy.Policy p = policy.policy();
        if ("DEFERRAL".equals(type)) {
            Long n = longValue(terms.get("count"), "terms.count");
            if (n == null || n < 1 || n > p.deferralMaxInstalments()) {
                throw ApiException.badRequest("terms.count (the instalments deferred) must be from 1 to "
                        + p.deferralMaxInstalments() + " (" + policy.label() + ")");
            }
            String rec = terms.get("recovery") == null ? null
                    : String.valueOf(terms.get("recovery")).strip().toUpperCase(Locale.ROOT);
            if (rec == null || rec.isEmpty()) throw ApiException.badRequest("terms.recovery (SPREAD or END) is required");
            if (!Set.of("SPREAD", "END").contains(rec)) {
                throw ApiException.badRequest("terms.recovery must be SPREAD or END, was '" + rec + "'");
            }
            if (!p.deferralRecovery().contains(rec)) {
                throw ApiException.badRequest("Recovery " + rec + " is not allowed by " + policy.label() + " (allowed: "
                        + HumanText.sorted(p.deferralRecovery()) + ")");
            }
            return new Recut(type, k.intValue(), n.intValue(), rec, 0);
        }
        Long m = longValue(terms.get("months"), "terms.months");
        if (m == null || m < 1 || m > p.postponementMaxMonths()) {
            throw ApiException.badRequest("terms.months (the postponement) must be from 1 to " + p.postponementMaxMonths()
                    + " months (" + policy.label() + ")");
        }
        return new Recut(type, k.intValue(), 0, null, m.intValue());
    }

    private FacilityAmendment proposeRecut(String ref, String fac, ServicingInputs.FacilityOfRecord f,
                                           ServicingClient.PolicyOfRecord policy, String type, Map<String, Object> terms,
                                           String reason, String reasonCode, String actor) {
        Recut rc = recutTerms(type, terms, policy);
        int facilityTenor = f.facility().tenorMonths();
        Integer newFacilityTenor = null;
        if ("POSTPONEMENT".equals(type)) {
            newFacilityTenor = facilityTenor + rc.months();
            if (newFacilityTenor > policy.policy().maxTenorMonths()) {
                throw ApiException.badRequest("The postponement takes facility " + fac + "'s tenor to " + newFacilityTenor
                        + " months, above " + policy.policy().maxTenorMonths() + " months (" + policy.label() + ")");
            }
        }
        Route route = route(ref, fac, f);
        DoaRouter.Routing routing = doaRouter.enforceCommitteeClass(route.base(), route.doaPack().payload());
        final Integer targetTenor = newFacilityTenor;
        return tx.execute(st -> {
            state.requireOpen(ref, fac, "proposing a " + type.toLowerCase(Locale.ROOT));
            requireNoProposed(ref, fac);
            RepaymentSchedule base = schedules.findFirstByApplicationReferenceAndFacilityRefAndStatus(ref, fac, "ACTIVE")
                    .orElseThrow(() -> ApiException.conflict("SCHEDULE_OF_RECORD_REQUIRED: facility " + fac + " on " + ref
                            + " has no ACTIVE schedule of record; a " + type + " re-cuts the schedule of record"));
            List<RepaymentScheduleRow> baseRows = scheduleService.rowsOf(base.getId());
            Cut cut = cut(base, baseRows, rc, policy);
            RepaymentSchedule v = new RepaymentSchedule();
            v.setApplicationReference(ref);
            v.setFacilityRef(fac);
            v.setVersionNo(schedules.maxVersion(ref, fac) + 1);
            v.setBasis(type);
            v.setStatus("DRAFT");
            v.setMethod(base.getMethod());
            v.setFrequency(base.getFrequency());
            v.setPrincipal(base.getPrincipal());
            v.setCurrency(base.getCurrency());
            v.setAnnualRate(base.getAnnualRate());
            v.setRateSource(base.getRateSource());
            v.setPricingId(base.getPricingId());
            v.setTenorMonths(base.getTenorMonths() + rc.months());
            v.setMoratoriumMonths(base.getMoratoriumMonths());
            v.setFirstDueDate(base.getFirstDueDate());
            v.setInterestFrom(base.getInterestFrom());
            v.setPolicyRecordId(policy.recordId());
            v.setPolicyVersion(policy.version());
            v.setEngineVersion(base.getEngineVersion());
            v.setFingerprint(ServicingScheduleService.sha256(String.join("|", "base=" + base.getFingerprint(),
                    "baseId=" + base.getId(), "type=" + type, "k=" + rc.fromInstalment(), "n=" + rc.count(),
                    "recovery=" + rc.recovery(), "months=" + rc.months(),
                    "policy=" + policy.recordId() + "v" + policy.version(), "rows=" + rowsKey(cut.rows()))));
            v.setBaseVersionId(base.getId());
            v.setProposedBy(actor);
            v.setProposedAt(Instant.now());
            RepaymentSchedule savedV = schedules.save(v);
            scheduleService.saveRows(savedV.getId(), cut.rows());
            Map<String, Object> stored = new LinkedHashMap<>();
            stored.put("fromInstalment", rc.fromInstalment());
            if ("DEFERRAL".equals(type)) {
                stored.put("count", rc.count());
                stored.put("recovery", rc.recovery());
                stored.put("deferredPrincipal", cut.moved());
            } else {
                stored.put("months", rc.months());
                stored.put("gapRows", cut.gapRows());
                stored.put("newTenorMonths", targetTenor);
            }
            stored.put("baseVersionId", base.getId());
            stored.put("baseVersionNo", base.getVersionNo());
            stored.put("scheduleVersionId", savedV.getId());
            stored.put("scheduleVersionNo", savedV.getVersionNo());
            stored.put("currency", base.getCurrency());
            FacilityAmendment a = newRow(ref, fac, f, type, route, routing, reason, reasonCode, actor);
            if (targetTenor != null) a.setProposedTenorMonths(targetTenor);
            a.setServicingTerms(stored);
            a.setScheduleVersionId(savedV.getId());
            FacilityAmendment saved = amendments.save(a);
            savedV.setAmendmentId(saved.getId());
            schedules.save(savedV);
            Map<String, Object> detail = proposedDetail(fac, type, route, routing, reasonCode);
            detail.put("servicingTerms", stored);
            audit.human(actor, "FACILITY_AMENDMENT_PROPOSED", "FacilityAmendment", String.valueOf(saved.getId()),
                    "%s on %s from instalment %d (%s): draft schedule v%d over v%d; routed to %s on %.2f %s (deal total)%s"
                            .formatted(type, fac, rc.fromInstalment(), "DEFERRAL".equals(type)
                                            ? rc.count() + " instalment(s), recovery " + rc.recovery()
                                            : rc.months() + " month(s), tenor " + facilityTenor + " → " + targetTenor,
                                    savedV.getVersionNo(), base.getVersionNo(), routing.requiredAuthority(),
                                    route.total().amount(), route.matrixCurrency(),
                                    routing.committee() ? " — COMMITTEE-CLASS: no single signature can approve it" : ""),
                    detail);
            return saved;
        });
    }

    /** The re-cut rows, the principal moved (DEFERRAL) and the interest-only rows inserted (POSTPONEMENT). */
    record Cut(List<RepaymentScheduleEngine.Row> rows, BigDecimal moved, int gapRows) {
    }

    /** Pure: the re-cut of {@code base}'s rows under {@code rc}. Rows before k are copied as stored. */
    static Cut cut(RepaymentSchedule base, List<RepaymentScheduleRow> baseRows, Recut rc,
                   ServicingClient.PolicyOfRecord policy) {
        int total = baseRows.size();
        int k = rc.fromInstalment();
        if (k > total) {
            throw ApiException.badRequest("terms.fromInstalment (" + k + ") is beyond the schedule of record's last"
                    + " instalment (" + total + ")");
        }
        RepaymentScheduleRow rowK = baseRows.get(k - 1);
        requireFuture(rowK, base);
        int period = RepaymentScheduleEngine.periodMonths(base.getFrequency());
        int minor = RepaymentScheduleEngine.minorUnits(base.getCurrency());
        BigDecimal rate = new BigDecimal(base.getAnnualRate());
        List<RepaymentScheduleEngine.Row> out = new ArrayList<>();
        for (int i = 0; i < k - 1; i++) {
            RepaymentScheduleRow r = baseRows.get(i);
            out.add(new RepaymentScheduleEngine.Row(r.getN(), r.getDueDate(), r.getOpening(), r.getPrincipal(),
                    r.getInterest(), r.getPayment(), r.getClosing()));
        }
        BigDecimal opening = rowK.getOpening();
        List<LocalDate> dues = new ArrayList<>();
        List<BigDecimal> plan = new ArrayList<>();
        BigDecimal moved = BigDecimal.ZERO.setScale(minor);
        int gap = 0;
        if ("DEFERRAL".equals(rc.type())) {
            int lastBlock = k + rc.count() - 1;
            if (lastBlock >= total) {
                throw ApiException.conflict("DEFERRAL_NO_RECOVERY_ROWS: deferring instalments " + k + ".." + lastBlock
                        + " leaves no instalment after the block to recover the principal on (the schedule of record has "
                        + total + "); defer fewer instalments or start earlier");
            }
            for (int i = k - 1; i < lastBlock; i++) moved = moved.add(baseRows.get(i).getPrincipal());
            if (moved.signum() == 0) {
                throw ApiException.badRequest("DEFERRAL_NOTHING_DEFERRED: instalments " + k + ".." + lastBlock
                        + " carry no principal; there is nothing to defer");
            }
            int recoveryRows = total - lastBlock;
            BigDecimal share = RepaymentScheduleEngine.round(moved.divide(BigDecimal.valueOf(recoveryRows),
                    RepaymentScheduleEngine.MC), minor);
            for (int i = k - 1; i < total; i++) {
                RepaymentScheduleRow r = baseRows.get(i);
                dues.add(r.getDueDate());
                if (i < lastBlock) plan.add(BigDecimal.ZERO.setScale(minor));
                else if ("SPREAD".equals(rc.recovery())) plan.add(r.getPrincipal().add(share));
                else plan.add(r.getPrincipal());
            }
        } else {
            if (rc.months() % period != 0) {
                throw ApiException.badRequest("terms.months (" + rc.months() + ") must be a multiple of the schedule's"
                        + " period (" + period + " month(s), " + base.getFrequency() + ")");
            }
            int tenor = base.getTenorMonths() + rc.months();
            if (tenor > policy.policy().maxTenorMonths()) {
                throw ApiException.badRequest("The postponement takes the schedule's tenor to " + tenor + " months, above "
                        + policy.policy().maxTenorMonths() + " months (" + policy.label() + ")");
            }
            gap = rc.months() / period;
            LocalDate first = base.getFirstDueDate();
            for (int j = 0; j < gap; j++) {
                dues.add(first.plusMonths((long) (k - 1 + j) * period));
                plan.add(BigDecimal.ZERO.setScale(minor));
            }
            for (int i = k - 1; i < total; i++) {
                dues.add(first.plusMonths((long) (i + gap) * period));
                plan.add(baseRows.get(i).getPrincipal());
            }
        }
        out.addAll(RepaymentScheduleEngine.rebuild(opening, rate, period, minor, dues, plan, k));
        return new Cut(List.copyOf(out), moved, gap);
    }

    static void requireFuture(RepaymentScheduleRow row, RepaymentSchedule base) {
        if (!row.getDueDate().isAfter(today())) {
            throw ApiException.conflict("SERVICING_ROW_PAST: instalment " + row.getN() + " of schedule v"
                    + base.getVersionNo() + " fell due on " + row.getDueDate() + "; a servicing amendment re-cuts only"
                    + " instalments that fall due after today (" + today() + ")");
        }
    }

    static String rowsKey(List<RepaymentScheduleEngine.Row> rows) {
        StringBuilder b = new StringBuilder();
        for (RepaymentScheduleEngine.Row r : rows) {
            b.append(r.n()).append(',').append(r.dueDate()).append(',').append(r.opening().toPlainString()).append(',')
                    .append(r.principal().toPlainString()).append(',').append(r.interest().toPlainString()).append(';');
        }
        return b.toString();
    }

    /**
     * The DRAFT version of a DEFERRAL / POSTPONEMENT, re-checked under the lock: still DRAFT, its base still the ACTIVE
     * version (409 {@code SCHEDULE_MOVED}), and its first re-cut instalment still in the future.
     */
    private RepaymentSchedule requireVersionCurrent(FacilityAmendment a) {
        Long vid = a.getScheduleVersionId();
        RepaymentSchedule v = vid == null ? null : schedules.findById(vid).orElse(null);
        if (v == null) {
            throw ApiException.conflict("SCHEDULE_MOVED: amendment #" + a.getId() + " carries no draft schedule version");
        }
        String vs = schedules.statusOf(v.getId()).orElse(null);
        if (!"DRAFT".equals(vs)) {
            throw ApiException.conflict("SCHEDULE_MOVED: the draft schedule v" + v.getVersionNo() + " of amendment #"
                    + a.getId() + " is " + vs + "; reject the amendment and propose again");
        }
        RepaymentSchedule active = schedules.findFirstByApplicationReferenceAndFacilityRefAndStatus(
                a.getApplicationReference(), a.getFacilityRef(), "ACTIVE").orElse(null);
        if (active == null || !active.getId().equals(v.getBaseVersionId())) {
            throw ApiException.conflict("SCHEDULE_MOVED: amendment #" + a.getId() + " re-cut schedule version "
                    + v.getBaseVersionId() + ", which is no longer the ACTIVE schedule of record"
                    + (active == null ? "" : " (v" + active.getVersionNo() + " is)") + "; reject it and propose again");
        }
        Object k = a.getServicingTerms() == null ? null : a.getServicingTerms().get("fromInstalment");
        if (k instanceof Number kn) {
            List<RepaymentScheduleRow> baseRows = scheduleService.rowsOf(active.getId());
            if (kn.intValue() >= 1 && kn.intValue() <= baseRows.size()) requireFuture(baseRows.get(kn.intValue() - 1), active);
        }
        return v;
    }

    // ============================================================ routing (the TENOR_EXTENSION shape)

    /** The base routing of a servicing amendment, and what it was formed from. */
    record Route(RulePackDto doaPack, String matrixCurrency, String matrixCurrencySource, DoaExposure.Fx fx,
                 DoaExposure.DealTotal total, Map<String, Object> fxSnapshot, String grade,
                 DoaRouter.Routing base, Map<String, Object> scopedLevel, Map<String, Object> orgPlacement) {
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
        // U2a: the deal's placement for a level scoped by org unit, read strictly only when the matrix declares one.
        com.helix.common.org.OrgPlacement org = facts == null ? null : orgPlacement.placementIfDeclared(ref, doaPack);
        if (org != null) facts = facts.withOrg(org);
        DoaRouter.Resolution resolution = doaRouter.resolve(total.amount(), grade, false, doaPack, facts);
        return new Route(doaPack, mc.currency(), mc.source(), fx, total, fxSnapshot, grade, resolution.routing(),
                resolution.scopedLevel(), org == null ? null : org.toMap());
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
        if (route.orgPlacement() != null) detail.put("orgPlacement", route.orgPlacement());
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
