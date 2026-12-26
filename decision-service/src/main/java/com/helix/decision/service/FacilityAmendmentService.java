package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.money.Money;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.decision.client.LimitClient;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.client.UpstreamClient.DealEnvelopeDto;
import com.helix.decision.client.UpstreamClient.FacilityViewDto;
import com.helix.decision.client.UpstreamClient.RiskSummaryDto;
import com.helix.decision.client.UpstreamClient.RulePackDto;
import com.helix.decision.entity.Disbursement;
import com.helix.decision.entity.FacilityAmendment;
import com.helix.decision.repo.DisbursementRepository;
import com.helix.decision.repo.FacilityAmendmentRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Post-sanction facility amendment workflow: increase / decrease / tenor
 * extension, routed through the SAME DoA matrix that sanctioned the deal.
 *
 * <ul>
 *   <li><b>Routing</b> — required authority computed by {@link DoaRouter} on the
 *       POST-amendment deal total × the current rating grade, by the same
 *       {@link DoaExposure} the credit decision routes on (every facility of record
 *       FX-converted into the DOA_MATRIX's currency). A bigger book needs a bigger
 *       signature; regime thresholds stay in the DOA_MATRIX rule pack, never in code.</li>
 *   <li><b>FX pin</b> — when the post-amendment total converts any facility, the FX snapshot it was
 *       converted at is PINNED by the same {@link RoutingFxPin} the credit decision uses and recorded on the
 *       amendment ({@code fxSnapshot}): limit-service's snapshot version and each leg's governed rate. A leg
 *       whose rate is not SEED or an authorised write is 409 {@code FX_RATE_UNGOVERNED}; a table that moved
 *       between the quote and the pin is 409 {@code FX_MOVED_DURING_ROUTING}; nothing is saved either way.</li>
 *   <li><b>Approval</b> — the approver must hold a role whose
 *       {@link Authorities#rank} is at least the required authority's rank
 *       (RBAC), and differ from the proposer (SoD). A committee-class amendment
 *       (CREDIT_COMMITTEE / BOARD_COMMITTEE) is refused 409: it needs a committee,
 *       and amendments have no committee gate yet (P0-3b).</li>
 *   <li><b>Application</b> — on approval, origination's facility of record and the
 *       limit tree are updated with ABSOLUTE target values; both applies are
 *       retry-safe, so a partial failure leaves the amendment PROPOSED and the
 *       next approval attempt heals it.</li>
 * </ul>
 */
@Service
public class FacilityAmendmentService {

    private final FacilityAmendmentRepository repo;
    private final DisbursementRepository disbursements;
    private final DoaRouter doaRouter;
    private final UpstreamClient upstream;
    @org.springframework.beans.factory.annotation.Autowired private DoaOrgPlacement orgPlacement;
    private final LimitClient limits;
    private final ActorDirectory roles;
    private final AuditService audit;
    /** The same exposure computation the credit decision routes on (matrix currency, facilities of record, FX). */
    private final DoaExposure exposures;
    /** The same FX snapshot pin the credit decision's routing records (governed source, snapshot version). */
    private final RoutingFxPin fxPin;
    /** The exposure-norm escalation (B4) an amount increase is routed through. */
    @org.springframework.beans.factory.annotation.Autowired
    private ExposureNormEscalation normEscalation;

    public FacilityAmendmentService(FacilityAmendmentRepository repo, DisbursementRepository disbursements,
                                    DoaRouter doaRouter, UpstreamClient upstream, LimitClient limits,
                                    ActorDirectory roles, AuditService audit, DoaExposure exposures,
                                    RoutingFxPin fxPin) {
        this.exposures = exposures;
        this.fxPin = fxPin;
        this.repo = repo;
        this.disbursements = disbursements;
        this.doaRouter = doaRouter;
        this.upstream = upstream;
        this.limits = limits;
        this.roles = roles;
        this.audit = audit;
    }

    // ============================================================ propose

    /** Theme T: the cached, fail-soft facility-type resolver (literal-only on a cold outage) the Islamic refusal reads. */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.common.facility.FacilityTypeResolver facilityTypes;

    /** Theme T3: the Sharia review of an amendment touching an Islamic facility (absent = refused, fail closed). */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.decision.service.ShariaReviewService shariaReviews;

    /** Theme T3: an amendment of an Islamic facility is approved only on its APPROVED Sharia round (409 otherwise). */
    private void requireShariaAmendmentApproved(FacilityAmendment a) {
        if (shariaReviews == null) {
            throw ApiException.conflict("SHARIA_AMENDMENT_REVIEW_REQUIRED: the Sharia review of amendment #" + a.getId()
                    + " cannot be read here; it stays PROPOSED");
        }
        shariaReviews.requireAmendmentApproved(a);
    }

    @Transactional
    public FacilityAmendment propose(String applicationReference, String facilityRef,
                                     Double newAmount, Integer newTenorMonths,
                                     String reason, String actor) {
        return propose(applicationReference, facilityRef, newAmount, newTenorMonths, reason, null, actor);
    }

    /** As above, with a governed AMENDMENT_REASON code the caller already validated (Theme K; null = none). */
    @Transactional
    public FacilityAmendment propose(String applicationReference, String facilityRef,
                                     Double newAmount, Integer newTenorMonths,
                                     String reason, String reasonCode, String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy("A named human actor is required to propose an amendment");
        }
        roles.require(actor, ProtectedAction.FACILITY_AMEND_PROPOSE);
        return proposeInternal(applicationReference, facilityRef, newAmount, newTenorMonths, reason, reasonCode, actor);
    }

    /**
     * RBAC-bypassing internal entry point. Called from CollectionsService when a
     * restructure flows through the amendment lane — the caller's own role check
     * (COLLECTIONS_UPDATE) already gates access. The amendment still routes through
     * the same DoA approver, so the actual approval signature is unchanged.
     */
    public FacilityAmendment proposeInternal(String applicationReference, String facilityRef,
                                             Double newAmount, Integer newTenorMonths,
                                             String reason, String actor) {
        return proposeInternal(applicationReference, facilityRef, newAmount, newTenorMonths, reason, null, actor);
    }

    public FacilityAmendment proposeInternal(String applicationReference, String facilityRef,
                                             Double newAmount, Integer newTenorMonths,
                                             String reason, String reasonCode, String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy("A named human actor is required to propose an amendment");
        }
        if (servicing != null) servicing.guardPropose(applicationReference, facilityRef);
        DealEnvelopeDto env = upstream.envelope(applicationReference);
        if (env == null) throw ApiException.notFound("No deal envelope for " + applicationReference);
        FacilityViewDto facility = findFacility(env, facilityRef);
        if (facility == null) {
            throw ApiException.badRequest("No facility '" + facilityRef + "' on " + applicationReference);
        }
        // Theme T3: an Islamic facility's amendment is proposed, then reviewed by the Sharia board (an AMENDMENT round)
        // before it is approved. Only a Murabaha whose commodity was ordered, bought or sold is refused here: its
        // amount is the trade's.
        com.helix.common.facility.IslamicContract islamic =
                com.helix.common.facility.IslamicContract.ofStrict(facilityTypes, facility.facilityType());
        if (islamic == com.helix.common.facility.IslamicContract.MURABAHA) {
            if (shariaReviews == null) {
                throw ApiException.conflict("MURABAHA_TRADE_EXISTS: the commodity trades of " + facilityRef
                        + " cannot be read here, so a Murabaha amendment is refused; nothing was proposed");
            }
            shariaReviews.requireNoLiveMurabahaTrade(applicationReference, facilityRef, "an amendment of the facility");
        }
        if (!repo.findByApplicationReferenceAndFacilityRefAndStatus(
                applicationReference, facilityRef, "PROPOSED").isEmpty()) {
            throw ApiException.conflict("Facility " + facilityRef
                    + " already has a PROPOSED amendment — decide it before raising another");
        }
        boolean amountChange = newAmount != null && Math.abs(newAmount - facility.amount()) > 0.009;
        boolean tenorChange = newTenorMonths != null && newTenorMonths != facility.tenorMonths();
        if (!amountChange && !tenorChange) {
            throw ApiException.badRequest("Amendment must change the amount and/or the tenor");
        }
        if (newAmount != null && newAmount <= 0) {
            throw ApiException.badRequest("newAmount must be positive");
        }
        if (newTenorMonths != null && newTenorMonths <= 0) {
            throw ApiException.badRequest("newTenorMonths must be positive");
        }
        // A decrease can never cut below what's already committed on the facility
        // (drafted + authorised + released, net of cancels/rejects/reversals).
        if (amountChange && newAmount < facility.amount()) {
            double committed = disbursements
                    .findByApplicationReferenceAndFacilityRefOrderByDrawdownNoAsc(applicationReference, facilityRef)
                    .stream()
                    .filter(d -> !"REJECTED".equals(d.getStatus()) && !"CANCELLED".equals(d.getStatus())
                            && !"REVERSED".equals(d.getStatus()))
                    .map(Disbursement::getAmount).reduce(Money.ZERO, Money::add).doubleValue();
            if (newAmount < committed - 0.01) {
                throw ApiException.badRequest(
                        "Cannot decrease %s below its committed drawdowns: proposed %.2f < committed %.2f"
                                .formatted(facilityRef, newAmount, committed));
            }
        }

        // Route on the POST-amendment deal total × current grade — computed by the SAME DoaExposure the
        // credit decision routes on: every facility of record at its current amount (this one at its
        // proposed amount), each converted at limit-service FX into the currency the DOA_MATRIX's
        // thresholds are in. The amounts used to be summed raw across currencies (USD 2M counted as
        // INR 2M), so an amendment of a multi-currency deal routed on a lower total — and a lower tier —
        // than the deal's own credit decision. The matrix is read STRICTLY (409 no governed pack / 502
        // outage), as for the credit decision: an amendment writes the facility of record and the limit tree.
        RulePackDto doaPack = upstream.doaMatrixStrict(env.jurisdiction());
        DoaExposure.MatrixCurrency mc = exposures.matrixCurrency(doaPack, env.jurisdiction());
        DoaExposure.Fx fx = exposures.fx(applicationReference);
        DoaExposure.DealTotal postAmendment = exposures.dealTotal(applicationReference, env,
                // only read when the deal has no facilities, where origination's total is a plain 0 —
                // FX_UNAVAILABLE (null) needs foreign facilities, which dealTotal converts itself.
                env.totalProposedAmount() == null ? 0.0 : env.totalProposedAmount(), env.currency(), mc.currency(),
                amountChange ? Map.of(facilityRef, newAmount) : Map.of(), fx);
        double routedExposure = postAmendment.amount();
        // THE FX SNAPSHOT OF RECORD, as the credit decision pins it: which limit-service table version, and
        // which governed rate per leg, converted the post-amendment total — refused (409 FX_RATE_UNGOVERNED)
        // on a rate that is not SEED or an authorised write, and (409 FX_MOVED_DURING_ROUTING) on a table
        // that moved between the quote above and this pin. Read BEFORE anything is saved, and only when FX
        // was actually used: a single-currency amendment records no snapshot (NULL), exactly as before.
        Set<String> fxLegs = new java.util.TreeSet<>();
        collectFxLegs(postAmendment.facilities(), mc.currency(), fxLegs);
        Map<String, Object> fxSnapshot = fx.used() && !fxLegs.isEmpty()
                ? fxPin.pin("the amendment of " + facilityRef + " on " + applicationReference, fxLegs, mc.currency(),
                        postAmendment.facilities())
                : null;
        RiskSummaryDto risk = upstream.riskSummaryOrNull(applicationReference);
        String grade = risk == null || risk.rating() == null ? null : risk.rating().finalGrade();
        // Scoped DOA levels (Theme K) resolve on the POST-amendment deal's facts, as the credit decision's routing
        // does; the deal's segment / scheme / sector are read only when the matrix declares a scoped level, so an
        // unscoped matrix routes exactly as before.
        com.helix.common.policy.DealSelector.Facts amendFacts = null;
        if (DoaRouter.hasScopedLevels(doaPack)) {
            com.helix.decision.client.UpstreamClient.CreditInputsDto in = upstream.creditInputs(applicationReference);
            java.util.LinkedHashSet<String> types = new java.util.LinkedHashSet<>();
            for (Map<String, Object> f : postAmendment.facilities()) {
                Object t = f.get("facilityType");
                if (t != null && !String.valueOf(t).isBlank()) types.add(String.valueOf(t));
            }
            if (types.isEmpty() && in.facilityType() != null) types.add(in.facilityType());
            amendFacts = com.helix.common.policy.DealSelector.Facts.of(in.jurisdiction(), in.segment(), types,
                    in.scheme(), in.sector(), routedExposure, mc.currency());
        }
        // U2a: a level scoped by org unit matches on the deal's placement (its application's branch), read strictly
        // only when the matrix declares one, so an amount increase never routes below the org-scoped level it met.
        com.helix.common.org.OrgPlacement amendOrg = amendFacts == null ? null
                : orgPlacement.placementIfDeclared(applicationReference, doaPack);
        if (amendOrg != null) amendFacts = amendFacts.withOrg(amendOrg);
        // A scoped level may only RAISE the authority (DoaRouter.resolve): lifted to the unscoped ladder's when lower.
        DoaRouter.Resolution resolution = doaRouter.resolve(routedExposure, grade, false, doaPack, amendFacts);
        DoaRouter.Routing base = resolution.routing();
        // THE EXPOSURE NORMS (B4) on the POST-amendment facilities, as the credit decision's routing evaluates them:
        // an INCREASE is evaluated by limit-service (strict — unreachable 502, refused 409, nothing proposed) and a
        // breach lifts the required authority to the one the norm names. A decrease or a tenor change adds no
        // exposure, so it is not evaluated (exposureNorms NULL) and routes exactly as before.
        boolean increase = amountChange && newAmount > facility.amount();
        Map<String, Object> normsRecord = null;
        List<String> normsBreached = List.of();
        if (increase) {
            String what = "cannot propose the amendment of " + facilityRef + " on " + applicationReference;
            String counterpartyRef = upstream.applicationStrict(applicationReference).counterpartyRef();
            Map<String, Object> section = normEscalation.evaluate(what, applicationReference, counterpartyRef,
                    env.jurisdiction(), postAmendment.facilities(), env, List.of(), mc.currency());
            normEscalation.requireSameFx(what, fxSnapshot, section);
            ExposureNormEscalation.Outcome norms = normEscalation.apply(base, section, doaPack, amendFacts, grade);
            base = norms.routing();
            normsRecord = norms.section();
            normsBreached = norms.breached();
        }
        // The committee-class invariant applies here too: a CREDIT_COMMITTEE / BOARD_COMMITTEE amendment
        // is a committee act (approve() refuses a single signature on it — see there).
        DoaRouter.Routing routing = doaRouter.enforceCommitteeClass(base, doaPack.payload());

        String type = amountChange && tenorChange ? "MIXED"
                : tenorChange ? "TENOR_EXTENSION"
                : newAmount > facility.amount() ? "INCREASE" : "DECREASE";

        FacilityAmendment a = new FacilityAmendment();
        a.setApplicationReference(applicationReference);
        a.setFacilityRef(facilityRef);
        a.setAmendmentType(type);
        a.setCurrentAmount(Money.of(facility.amount()));
        a.setProposedAmount(amountChange ? Money.of(newAmount) : null);
        a.setCurrentTenorMonths(facility.tenorMonths());
        a.setProposedTenorMonths(tenorChange ? newTenorMonths : null);
        a.setRoutedExposure(Money.of(routedExposure));
        a.setFxSnapshot(fxSnapshot);
        a.setExposureNorms(normsRecord);
        a.setCurrency(facility.currency() == null ? "INR" : facility.currency().toUpperCase());
        a.setReason(reason);
        if (reasonCode != null) a.setReasonCode(reasonCode);
        a.setRequiredAuthority(routing.requiredAuthority());
        a.setRuleApplied(routing.ruleApplied());
        a.setProposedBy(actor);
        FacilityAmendment saved = repo.save(a);
        Map<String, Object> detail = new java.util.LinkedHashMap<>();
        detail.put("facilityRef", facilityRef);
        detail.put("type", type);
        detail.put("requiredAuthority", routing.requiredAuthority());
        detail.put("committeeClass", routing.committee());
        detail.put("quorumRequired", routing.committee() ? routing.quorum() : 1);
        detail.put("routedExposure", routedExposure);
        detail.put("matrixCurrency", mc.currency());
        detail.put("matrixCurrencySource", mc.source());
        detail.put("fxSource", fx.used() ? DoaExposure.FX_SOURCE : null);
        if (fxSnapshot != null) detail.put("fxSnapshot", fxSnapshot);
        detail.put("facilities", postAmendment.facilities());
        detail.put("doaPackCode", doaPack.code());
        detail.put("doaPackVersion", doaPack.version());
        if (reasonCode != null) detail.put("reasonCode", reasonCode);
        detail.put("exposureNormsEvaluated", normsRecord != null);
        detail.put("exposureNormsBreached", normsBreached);
        if (normsRecord != null) detail.put("exposureNormEscalation", normsRecord.get("escalation"));
        if (resolution.scopedLevel() != null) detail.put("scopedDoaLevel", resolution.scopedLevel());
        if (amendOrg != null) detail.put("orgPlacement", amendOrg.toMap());
        audit.human(actor, "FACILITY_AMENDMENT_PROPOSED", "FacilityAmendment", String.valueOf(saved.getId()),
                "%s on %s: amount %.2f -> %s, tenor %d -> %s; routed to %s on %.2f %s (post-amendment deal total)%s"
                        .formatted(
                        type, facilityRef, facility.amount(),
                        amountChange ? "%.2f".formatted(newAmount) : "unchanged",
                        facility.tenorMonths(),
                        tenorChange ? String.valueOf(newTenorMonths) : "unchanged",
                        routing.requiredAuthority(), routedExposure, mc.currency(),
                        routing.committee() ? " — COMMITTEE-CLASS: no single signature can approve it" : ""),
                detail);
        return saved;
    }

    // ============================================================ approve / reject

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private ServicingAmendmentService servicing;   // Theme Q: closure guard + servicing amendment types

    /** Theme T2: the commodity purchase's own lock, which an amendment's approval and reject take first (e-r2-1). */
    @org.springframework.beans.factory.annotation.Autowired
    private com.helix.common.db.KeyedLock keyedLock;

    @Transactional
    public FacilityAmendment approve(Long id, String comment, String actor) {
        // Theme T2 (review e-correctness-2): an approval and a Murabaha's commodity purchase on the same facility are
        // serialised on the purchase's lock, taken before anything here reads the trades: the purchase that commits
        // first is seen by the approval's live-trade re-check, and an approval that commits first is seen by the
        // purchase (a pending amendment, a moved amount). A facility no purchase can hold never contends for it.
        // Review e-r2-1: the amendment itself is loaded only once the lock is held (lockFacilityOf).
        lockFacilityOf(id);
        FacilityAmendment a = get(id);
        if (!"PROPOSED".equals(a.getStatus())) {
            throw ApiException.conflict("Amendment is " + a.getStatus());
        }
        if (actor == null || actor.isBlank() || com.helix.common.actor.ActorIdentity.same(actor, a.getProposedBy())) {
            throw ApiException.forbiddenAutonomy(
                    "Amendment approver must be a named human different from the proposer ("
                    + a.getProposedBy() + ")");
        }
        // COMMITTEE-CLASS AMENDMENTS ARE NOT SINGLE-SIGNATURE ACTS. approve() is single-actor, and it writes
        // the facility of record and the limit tree — so a CREDIT_COMMITTEE / BOARD_COMMITTEE amendment
        // approved here was a committee-class tier reaching ONE signature (a 900M increase approved by 'cro'
        // alone). Credit decisions convene the workflow engine's multi-actor gate for that; amendments have
        // no committee gate yet (deferred P0-3b), so the approval is REFUSED rather than let through. Read
        // from the stored authority, so an amendment proposed before this rule is refused the same way.
        if (Authorities.isCommitteeClass(a.getRequiredAuthority())) {
            throw ApiException.conflict("COMMITTEE_CLASS_AMENDMENT: amendment #" + a.getId() + " requires "
                    + a.getRequiredAuthority() + " — a committee authority, decided by a quorum of at least "
                    + DoaRouter.MIN_COMMITTEE_QUORUM + " distinct members — and facility amendments have no"
                    + " committee gate yet (P0-3b), so a single signature cannot approve it. It stays PROPOSED;"
                    + " reject it, or re-propose within a delegated individual tier");
        }
        requireAuthorityRank(actor, a.getRequiredAuthority(), a.getId());
        requireShariaAmendmentApproved(a);

        // Apply to the systems of record — absolute targets, both retry-safe. Any
        // failure throws, rolls this transaction back, and leaves the amendment
        // PROPOSED for a clean retry.
        if (servicing != null && servicing.handles(a)) return servicing.approveServicing(a, comment, actor);
        String amendmentRef = "AMD-" + a.getApplicationReference() + "-" + a.getId();
        Double proposedD = a.getProposedAmount() == null ? null : a.getProposedAmount().doubleValue();
        upstream.applyFacilityAmendment(a.getApplicationReference(), a.getFacilityRef(),
                proposedD, a.getProposedTenorMonths(), amendmentRef, actor);
        limits.resyncFacility(a.getApplicationReference(), a.getFacilityRef(),
                proposedD, a.getProposedTenorMonths(), amendmentRef, actor);

        a.setStatus("APPROVED");
        a.setDecidedBy(actor);
        a.setDecidedAt(Instant.now());
        a.setDecisionComment(comment);
        a.setAppliedAt(Instant.now());
        FacilityAmendment saved = repo.save(a);
        audit.human(actor, "FACILITY_AMENDMENT_APPROVED", "FacilityAmendment", String.valueOf(id),
                "Approved %s on %s under %s authority — facility of record + limit tree updated (%s)".formatted(
                        a.getAmendmentType(), a.getFacilityRef(), a.getRequiredAuthority(), amendmentRef),
                Map.of("facilityRef", a.getFacilityRef(), "type", a.getAmendmentType(),
                        "requiredAuthority", a.getRequiredAuthority(), "amendmentRef", amendmentRef));
        return saved;
    }

    @Transactional
    public FacilityAmendment reject(Long id, String reason, String actor) {
        // Review e-r2-1: a reject takes the approval's lock first, so an approval and a reject of one amendment never
        // both act on PROPOSED (the second reads the first's decision); the amendment is loaded once the lock is held.
        lockFacilityOf(id);
        FacilityAmendment a = get(id);
        // A servicing amendment is decided under the facility-servicing lock (approveServicing takes it first and
        // re-reads the status as stored): the reject takes the same lock and re-reads, so a concurrent approval that
        // committed first is seen and refused here, never overwritten.
        if (servicing != null && servicing.handles(a)) a = servicing.lockForReject(a);
        if (!"PROPOSED".equals(a.getStatus())) {
            throw ApiException.conflict("Amendment is " + a.getStatus());
        }
        if (actor == null || actor.isBlank() || com.helix.common.actor.ActorIdentity.same(actor, a.getProposedBy())) {
            throw ApiException.forbiddenAutonomy(
                    "Amendment rejecter must be a named human different from the proposer");
        }
        // Any holder of a DoA-ladder authority may veto.
        if (bestAuthorityRank(actor) < Authorities.rank("RM_HEAD")) {
            throw ApiException.forbiddenAutonomy(
                    "Actor '" + actor + "' holds no delegated authority — cannot decide amendments");
        }
        a.setStatus("REJECTED");
        a.setDecidedBy(actor);
        a.setDecidedAt(Instant.now());
        a.setDecisionComment(reason);
        FacilityAmendment saved = repo.save(a);
        if (servicing != null) servicing.onRejected(saved, actor);
        audit.human(actor, "FACILITY_AMENDMENT_REJECTED", "FacilityAmendment", String.valueOf(id),
                "Rejected %s on %s — %s".formatted(a.getAmendmentType(), a.getFacilityRef(), reason),
                Map.of("facilityRef", a.getFacilityRef(), "reason", reason == null ? "" : reason));
        return saved;
    }

    /**
     * Review e-r2-1: the decision lock of an amendment — the facility's {@code commodity-trade} key, which a Murabaha
     * purchase takes too — as the first act of the deciding transaction. The facility is read as scalars (never the
     * entity), the key taken, and only then may the caller load the amendment: a load before the lock would leave the
     * managed instance read then in place, and the second of two decisions would act on its stale PROPOSED copy (G1).
     * A missing amendment is the 404 {@link #get} answers.
     */
    private void lockFacilityOf(Long id) {
        List<Object[]> facility = repo.facilityOf(id);
        if (facility.isEmpty()) throw ApiException.notFound("No amendment: " + id);
        keyedLock.lock(com.helix.decision.commodity.CommodityMurabahaService.LOCK,
                facility.get(0)[0] + "|" + facility.get(0)[1]);
    }

    // ============================================================ reads

    @Transactional(readOnly = true)
    public FacilityAmendment get(Long id) {
        return repo.findById(id).orElseThrow(() -> ApiException.notFound("No amendment: " + id));
    }

    @Transactional(readOnly = true)
    public List<FacilityAmendment> historyFor(String applicationReference) {
        return repo.findByApplicationReferenceOrderByIdDesc(applicationReference);
    }

    // ============================================================ helpers

    /**
     * The approver must hold a role whose authority rank is at least the required
     * authority's. With the directory cold-start-unavailable we fail open with a
     * WARN (consistent with ActorDirectory) — name-equality SoD still applies. An authority
     * off the {@link Authorities} ladder ranks {@code -1}, which every actor met (even one
     * holding no role at all): it is refused for everybody before the directory is read (409
     * {@code UNKNOWN_AUTHORITY}, {@link KnownAuthority}), so nothing is applied to the facility
     * or the limit tree. {@link #reject} is not ranked against it and stays the way out.
     */
    private void requireAuthorityRank(String actor, String requiredAuthority, Long amendmentId) {
        KnownAuthority.require(requiredAuthority, "amendment #" + amendmentId,
                "It stays PROPOSED; reject it (any holder of a ladder authority may) and propose it again, which"
                + " routes it under the active DOA_MATRIX (the router refuses an authority off the ladder)");
        Set<String> actorRoles = roles.rolesFor(actor);
        if (actorRoles == null) return;     // directory outage — ActorDirectory logs the WARN
        int required = Authorities.rank(requiredAuthority);
        int best = actorRoles.stream().mapToInt(Authorities::rank).max().orElse(-1);
        if (best < required) {
            throw ApiException.forbiddenAutonomy(
                    "Amendment requires " + requiredAuthority + " authority — actor '" + actor
                    + "' holds " + HumanText.sorted(actorRoles) + " (insufficient rank)");
        }
    }

    private int bestAuthorityRank(String actor) {
        Set<String> actorRoles = roles.rolesFor(actor);
        if (actorRoles == null) return Integer.MAX_VALUE;   // directory outage — fail open
        return actorRoles.stream().mapToInt(Authorities::rank).max().orElse(-1);
    }

    /** Every currency that took part in a conversion (both legs), as the credit decision's routing collects them. */
    private static void collectFxLegs(List<Map<String, Object>> lines, String matrixCcy, Set<String> legs) {
        if (lines == null) return;
        for (Map<String, Object> line : lines) {
            String ccy = line.get("currency") instanceof String s ? DoaExposure.norm(s) : null;
            if (ccy != null && !ccy.equals(matrixCcy)) {
                legs.add(ccy);
                legs.add(matrixCcy);
            }
        }
    }

    private FacilityViewDto findFacility(DealEnvelopeDto env, String facilityRef) {
        if (env.facilities() == null) return null;
        for (FacilityViewDto f : env.facilities()) {
            if (f.reference() != null && f.reference().equals(facilityRef)) return f;
        }
        return null;
    }

    private static double round2(double v) { return Math.round(v * 100.0) / 100.0; }
}
