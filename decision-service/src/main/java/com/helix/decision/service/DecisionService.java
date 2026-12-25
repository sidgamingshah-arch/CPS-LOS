package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.model.Enums.DecisionOutcome;
import com.helix.common.notify.NotificationService;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.decision.client.ApprovalGateClient;
import com.helix.decision.client.ApprovalGateClient.ApprovalDto;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.client.UpstreamClient.CreditInputsDto;
import com.helix.decision.client.UpstreamClient.RiskSummaryDto;
import com.helix.decision.client.UpstreamClient.RulePackDto;
import com.helix.decision.dto.Dtos.ConditionSpec;
import com.helix.decision.dto.Dtos.DecisionRequest;
import com.helix.decision.entity.CommitteeVote;
import com.helix.decision.entity.CreditDecision;
import com.helix.decision.repo.CommitteeVoteRepository;
import com.helix.decision.repo.CreditDecisionRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Credit approval workflow (PRD §8). Routes per the DoA matrix and captures a
 * named human decision with conditions and dissent. AI never approves; it may
 * only draft the committee note for human editing.
 */
@Service
public class DecisionService {

    private static final org.slf4j.Logger log = org.slf4j.LoggerFactory.getLogger(DecisionService.class);

    private final CreditDecisionRepository decisions;
    private final UpstreamClient upstream;
    private final DoaRouter router;
    private final ActorDirectory roles;
    private final AuditService audit;
    private final ConditionPrecedentService conditionsPrecedent;
    private final CommitteeVoteRepository votes;
    private final NotificationService notifications;
    private final CoiService coi;
    /** The committee / DoA gate's state machine — workflow-service's WorkflowEngine. */
    private final ApprovalGateClient gates;
    /** The exposure a DoA matrix is evaluated on: matrix currency, facilities of record, FX at limit-service. */
    private final DoaExposure exposures;
    /** Pins (and governs) the FX snapshot a cross-currency routing converted at. */
    private final RoutingFxPin fxPin;
    /** {@link #initiate}'s one short write transaction, opened only after every upstream read has answered. */
    private final TransactionTemplate txTemplate;
    /**
     * Serialises credit-decision ROUTES and DECIDES (single signature and committee vote) in this service, as
     * the single SQLite connection used to while {@link #initiate} and {@link #decide} held it — but WITHOUT
     * holding the connection: reads and every other service's callbacks proceed while a route waits on its
     * upstream reads or a vote waits on the workflow engine. Fair, and bounded ({@link #ROUTE_LOCK_WAIT_SECONDS}).
     */
    /** The credit-route lock's name (H.5: the kill switch takes the same lock to suspend at once). */
    public static final String ROUTE_LOCK = "decision.credit-route";
    private final String routeLock = ROUTE_LOCK;
    /**
     * G1: {@link #routeLock} is a {@link com.helix.common.db.ClusterLock}. On SQLite it is the fair in-JVM lock this
     * service always used; on PostgreSQL it ALSO holds a session advisory lock in the database for the route / decide,
     * so a second decision-service instance waits for it too (two instances never interleave a route and a decide).
     */
    private com.helix.common.db.ClusterLock clusterLock;

    @org.springframework.beans.factory.annotation.Autowired
    void setClusterLock(com.helix.common.db.ClusterLock clusterLock) {
        this.clusterLock = clusterLock;
    }
    static final long ROUTE_LOCK_WAIT_SECONDS = 120;
    /**
     * The lifecycle kill switch (LIFECYCLE-PLAN §9, shared with {@link LifecycleNotifier}): false drops the
     * WITHDRAWN guard on route / decide along with the emission — the pre-round behaviour.
     */
    @org.springframework.beans.factory.annotation.Value("${helix.decision.lifecycle-sync.enabled:true}")
    private boolean lifecycleSyncEnabled = true;

    /**
     * The lifecycle OUTBOX (LIFECYCLE-PLAN §12.2): a route / decide writes its downstream posts' rows IN ITS OWN
     * write transaction, so a crash between the commit and the post loses nothing ({@link LifecycleNotifier}
     * delivers them after the commit; the sweep retries what is left).
     */
    @org.springframework.beans.factory.annotation.Autowired
    private LifecycleOutbox lifecycleOutbox;

    /** Theme K: the governed reason-code lists. */
    @org.springframework.beans.factory.annotation.Autowired
    private ReasonCodeGuard reasonCodeGuard;

    /** H.3: the automated decision path (absent in a slice test: every route REFERs). */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private AutoDecisionService autoDecision;

    /** H.5: QA sampling of automated decisions (optional, like the automated lane itself). */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private AutoDecisionQaService autoDecisionQa;

    /** The exposure-norm escalation (B4): limit-service evaluates the norms, a breach lifts the authority. */
    @org.springframework.beans.factory.annotation.Autowired
    private ExposureNormEscalation normEscalation;

    /**
     * 409 {@code APPLICATION_WITHDRAWN} when origination's status of record is WITHDRAWN; 502 (or origination's
     * 404) when it cannot be read. Called outside any transaction. A no-op with the lifecycle sync switched off.
     */
    private void refuseWithdrawnApplication(String reference, String act) {
        if (!lifecycleSyncEnabled) return;
        UpstreamClient.LoanApplicationRefDto app = upstream.applicationStrict(reference);
        if ("WITHDRAWN".equals(app.status())) {
            throw ApiException.conflict(("APPLICATION_WITHDRAWN: %s is WITHDRAWN in origination-service%s, so it"
                    + " cannot be %s; nothing was recorded").formatted(reference,
                    app.statusAttributedTo() == null || app.statusAttributedTo().isBlank() ? ""
                            : " (withdrawn by " + app.statusAttributedTo() + ")", act));
        }
    }

    public DecisionService(CreditDecisionRepository decisions, UpstreamClient upstream,
                           DoaRouter router, ActorDirectory roles, AuditService audit,
                           ConditionPrecedentService conditionsPrecedent, CommitteeVoteRepository votes,
                           NotificationService notifications, CoiService coi,
                           ApprovalGateClient gates, DoaExposure exposures, RoutingFxPin fxPin,
                           PlatformTransactionManager txManager) {
        this.txTemplate = new TransactionTemplate(txManager);
        this.exposures = exposures;
        this.fxPin = fxPin;
        this.decisions = decisions;
        this.upstream = upstream;
        this.router = router;
        this.roles = roles;
        this.audit = audit;
        this.conditionsPrecedent = conditionsPrecedent;
        this.votes = votes;
        this.notifications = notifications;
        this.coi = coi;
        this.gates = gates;
    }

    /**
     * Routes a deal for its credit decision.
     *
     * <h2>No database connection is held across an upstream read</h2>
     * <p>This method used to be {@code @Transactional} around everything it does — the gate read, origination's
     * credit inputs, envelope(s) and spread versions, risk-service's summary, config-service's matrix,
     * limit-service's FX table and pin, and the engine's instance / gate writes — so the service's ONE SQLite
     * connection (Hikari pool size 1) was held for the whole of every route: every read and every decide in this
     * service waited behind each route's slowest upstream, and any upstream that read this service back would
     * have waited on itself. Restructured the way {@code CadService.limitRelease} was:</p>
     * <ol>
     *   <li>every READ runs outside any transaction (the local ones each in their own short auto-transaction),
     *       and the routing is resolved from them — every refusal (409 / 502) still happens here, before
     *       anything is written anywhere;</li>
     *   <li>a COMMITTEE is convened in the engine, still before any row exists (fail-loud: if the gate cannot be
     *       armed nothing is written, so a routed committee always has a live gate — the old rollback guarantee);</li>
     *   <li>ONE short {@link #txTemplate} transaction RE-CHECKS what the routing was formed on — the deal's latest
     *       decision (id, status and local vote count) and the latest decision of every sibling the obligor
     *       aggregate looked at — and writes the decision and its APPROVAL_ROUTED event. Anything that moved is
     *       a 409 naming it, with nothing written: re-route.</li>
     * </ol>
     * <p>Routes themselves stay serialised in-process ({@link #routeLock}), as the held connection serialised
     * them, so two routes never interleave between the reads and the write; every decide — single signature or
     * committee vote — shares that lock ({@link #decide}), so a decide and a route never interleave either. The
     * re-check is therefore run once more BEFORE the gate is convened, so a route that is going to be refused
     * never touches the engine; a write that still fails after the gate was convened (a database error) is
     * stamped {@code COMMITTEE_GATE_UNBOUND} on the trail, naming the stage, rather than passing silently.</p>
     */
    public CreditDecision initiate(String reference, String actor) {
        com.helix.common.db.ClusterLock.Held held;
        try {
            held = clusterLock.acquire(routeLock, java.time.Duration.ofSeconds(ROUTE_LOCK_WAIT_SECONDS));
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw ApiException.conflict("ROUTING_BUSY: the route of " + reference + " was interrupted while waiting"
                    + " for another credit-decision route to finish; nothing was routed — route again");
        }
        if (held == null) {
            throw ApiException.conflict("ROUTING_BUSY: another credit-decision route has been in progress for over "
                    + ROUTE_LOCK_WAIT_SECONDS + "s; " + reference + " was not routed — route again");
        }
        CreditDecision routed;
        try {
            routed = routeUnlocked(reference, actor, null);
        } finally {
            held.close();
        }
        // H.5: an automated decision is considered for QA sampling AFTER the credit-route lock is released (its
        // config / workflow calls must not hold up other routes or the kill switch). Deterministic; a failure is
        // deferred to the QA sweep and never touches the decision.
        if (autoDecisionQa != null && routed != null && "AUTOMATED".equals(String.valueOf(routed.getDecisionMode()))) {
            autoDecisionQa.consider(routed);
        }
        return routed;
    }

    /**
     * H.4: how an override / appeal of an AUTOMATED decline routes the case to people. The ordinary route runs, with
     * three differences only: the automated lane is not evaluated (a person reviews it), the automated decline named
     * here does not close the case for this one route ({@link #refuseRouteAfterDecline}), and the new row names it in
     * {@code supersedesDecisionId} (the automated row is never edited). {@code beforeWrite} sees the routing — the DoA
     * evaluated now — after every read and before anything is written or convened; it may refuse (an override's
     * authority check). A dry run that writes nothing is {@link #evaluateReversalRoute}, which takes no lock.
     */
    public record ReversalRoute(Long supersedesDecisionId, Long reversalId,
                                java.util.function.Consumer<RouteEvaluation> beforeWrite) {
    }

    /** The DoA evaluated by a reversal's route, before its write. */
    public record RouteEvaluation(String requiredAuthority, String ruleApplied, boolean committee, int quorum,
                                  String committeeLabel, String doaPackCode, int doaPackVersion, double routedExposure,
                                  String matrixCurrency, Map<String, Object> exposureNorms) {
    }

    /**
     * H.4: the route of an override / appeal, under the route lock (re-entrant: the reversal service already holds
     * it across its whole act). See {@link ReversalRoute}.
     */
    public CreditDecision routeReversal(String reference, String actor, ReversalRoute reversal) {
        com.helix.common.db.ClusterLock.Held held;
        try {
            held = clusterLock.acquire(routeLock, java.time.Duration.ofSeconds(ROUTE_LOCK_WAIT_SECONDS));
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw ApiException.conflict("ROUTING_BUSY: the route of " + reference + " was interrupted; nothing was routed");
        }
        if (held == null) {
            throw ApiException.conflict("ROUTING_BUSY: another credit-decision route has been in progress for over "
                    + ROUTE_LOCK_WAIT_SECONDS + "s; " + reference + " was not routed — try again");
        }
        try {
            return routeUnlocked(reference, actor, reversal);
        } finally {
            held.close();
        }
    }

    /** H.4: the route lock, held by an override / appeal across its whole act (re-entrant with route / decide). */
    public com.helix.common.db.ClusterLock.Held acquireRouteLock(String reference) {
        try {
            com.helix.common.db.ClusterLock.Held held = clusterLock.acquire(routeLock,
                    java.time.Duration.ofSeconds(ROUTE_LOCK_WAIT_SECONDS));
            if (held == null) {
                throw ApiException.conflict("DECISION_BUSY: another credit-decision route or vote has been in progress"
                        + " for over " + ROUTE_LOCK_WAIT_SECONDS + "s; nothing was recorded on " + reference + " — try again");
            }
            return held;
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw ApiException.conflict("DECISION_BUSY: interrupted while waiting for the route lock; nothing was recorded");
        }
    }

    /** What a route read before its write: the deal's latest decision, as {@link #initiate} re-checks it. */
    private record PriorSnapshot(Long id, String status, long localVotes) {
        static PriorSnapshot of(CreditDecision d, CommitteeVoteRepository votes) {
            return d == null ? new PriorSnapshot(null, null, 0)
                    : new PriorSnapshot(d.getId(), d.getStatus(), votes.countByDecisionId(d.getId()));
        }
    }

    /**
     * H.4: the DoA an override / appeal of the automated decline {@code supersedesDecisionId} would route the case
     * to NOW — the reversal route's own reads and resolution, every refusal included, WITHOUT the credit-route lock and
     * writing nothing (no decision row, no committee convened, no automated lane). For the gates' readiness read and the
     * reversal service's pre-check; the reversal's real route reads and resolves again under the lock and re-checks
     * there ({@link ReversalRoute#beforeWrite}), so nothing is decided on this answer alone.
     */
    public RouteEvaluation evaluateReversalRoute(String reference, Long supersedesDecisionId) {
        RouteReads reads = readRoute(reference, new ReversalRoute(supersedesDecisionId, null, null));
        return evaluationOf(reads, resolveRoute(reference, reads));
    }

    /**
     * Week 3: the DoA tier an automated approval is checked against — the ordinary router, run dry on what the
     * route read, on a COPY of the routing basis ({@link #resolveRoute} records eligibility / scoped level / norms on
     * the basis it is handed, and the route's own basis must stay as it was). Asked for lazily by the automated lane,
     * only for an APPROVE_AND_DECLINE pack whose evaluation says AUTO_APPROVE, so no other route runs it. A refusal
     * (ELIGIBILITY_NOT_MET …) is answered as {@code refused}, never thrown: the lane REFERs it to people.
     */
    private Map<String, Object> dryApprovalTier(String reference, RouteReads reads) {
        Map<String, Object> out = new LinkedHashMap<>();
        try {
            RoutedExposure e = reads.exposure();
            RoutedExposure copy = new RoutedExposure(e.amount(), e.dealExposure(), e.otherLiveExposure(),
                    e.matrixCurrency(), new LinkedHashMap<>(e.basis()), e.siblingState(), e.envelope(), e.pipeline());
            RouteResolution r = resolveRoute(reference, new RouteReads(reads.priorRow(), reads.prior(),
                    reads.reversing(), reads.inputs(), reads.risk(), reads.spreadVersions(), reads.deviations(),
                    reads.doaPack(), copy, reads.normsSection(), reads.dealFacts(), reads.eligibility()));
            out.put("requiredAuthority", r.routing().requiredAuthority());
            out.put("committee", r.routing().committee());
            out.put("ruleApplied", r.routing().ruleApplied());
            out.put("normLifted", r.norms().lifted());
            out.put("normsBreached", r.norms().breached() == null ? List.of() : r.norms().breached());
            out.put("doaPackCode", reads.doaPack().code());
            out.put("doaPackVersion", reads.doaPack().version());
            out.put("routedExposure", e.amount());
            out.put("matrixCurrency", e.matrixCurrency());
            out.put("dryRun", true);
        } catch (RuntimeException ex) {
            out.clear();
            out.put("refused", String.valueOf(ex.getMessage()));
            out.put("dryRun", true);
        }
        return out;
    }

    /**
     * What a route READ before it decides anything: every read and every refusal of {@link #routeUnlocked} up to the
     * automated lane, in the order they always ran. Forming it writes nothing anywhere.
     */
    private record RouteReads(CreditDecision priorRow, PriorSnapshot prior, boolean reversing, CreditInputsDto inputs,
                              RiskSummaryDto risk, com.fasterxml.jackson.databind.JsonNode spreadVersions,
                              List<String> deviations, RulePackDto doaPack, RoutedExposure exposure,
                              Map<String, Object> normsSection, com.helix.common.policy.DealSelector.Facts dealFacts,
                              Map<String, Object> eligibility) {
    }

    /** The DoA {@link #resolveRoute} resolved from a {@link RouteReads}, after the automated lane. */
    private record RouteResolution(DoaRouter.Routing routing, boolean committeeClassEnforced,
                                   ExposureNormEscalation.Outcome norms) {
    }

    /** The DoA evaluated by a reversal's route, as its {@link ReversalRoute#beforeWrite} sees it. */
    private static RouteEvaluation evaluationOf(RouteReads reads, RouteResolution resolved) {
        DoaRouter.Routing routing = resolved.routing();
        return new RouteEvaluation(routing.requiredAuthority(), routing.ruleApplied(),
                routing.committee(), routing.committee() ? Math.max(1, routing.quorum()) : 1,
                routing.committeeLabel(), reads.doaPack().code(), reads.doaPack().version(), reads.exposure().amount(),
                reads.exposure().matrixCurrency(), resolved.norms().section());
    }

    private CreditDecision routeUnlocked(String reference, String actor, ReversalRoute reversal) {
        RouteReads reads = readRoute(reference, reversal);
        PriorSnapshot prior = reads.prior();
        boolean reversing = reads.reversing();
        CreditInputsDto inputs = reads.inputs();
        RiskSummaryDto risk = reads.risk();
        List<String> deviations = reads.deviations();
        RulePackDto doaPack = reads.doaPack();
        RoutedExposure exposure = reads.exposure();
        com.helix.common.policy.DealSelector.Facts dealFacts = reads.dealFacts();
        // H.3: the automated decision path, under the route lock. OFF (shipped), out of scope, missing
        // evidence, suspended, unreadable: REFER — the routing below is unchanged. DECLINE_ONLY may decline here.
        // H.4: an override / appeal routes to people — the automated lane is not evaluated again. Nor does a
        // DECIDING lane run on any later route of a deal a person has taken over (an override or an appeal superseded
        // its automated decline): people decide it from then on (AutoDecisionService#evaluate). A local read, before
        // anything is written; false on every deal no automated decline was ever reversed on, so their routes are
        // unchanged.
        boolean takenOver = autoDecision != null && !reversing
                && decisions.existsByApplicationReferenceAndSupersedesDecisionIdIsNotNull(reference);
        AutoDecisionService.Step auto = autoDecision == null || reversing ? AutoDecisionService.Step.REFER
                : autoDecision.evaluate(new AutoDecisionService.RouteFacts(reference, inputs, risk, exposure.amount(),
                        exposure.matrixCurrency(), new ArrayList<>(dealFacts.facilityTypes()), deviations,
                        reads.normsSection(), reads.eligibility(), exposure.basis(), reads.spreadVersions(),
                        () -> dryApprovalTier(reference, reads),
                        exposure.envelope() == null ? null : exposure.envelope().facilities()), actor, takenOver);
        if (auto.decided() != null) return auto.decided();
        AutomatedOnlyCall automatedOnly = AUTOMATED_ONLY.get();
        if (automatedOnly != null) {
            automatedOnly.evaluated = auto.evaluated();   // which evaluation the lane used (review fix a-r2-5)
            return null;
        }
        RouteResolution resolved = resolveRoute(reference, reads);
        DoaRouter.Routing routing = resolved.routing();
        boolean committeeClassEnforced = resolved.committeeClassEnforced();
        ExposureNormEscalation.Outcome norms = resolved.norms();
        if (reversing && reversal.beforeWrite() != null) {
            // The DoA evaluated now, after every read and before anything is written or convened.
            reversal.beforeWrite().accept(evaluationOf(reads, resolved));
        }

        CreditDecision decision = new CreditDecision();
        decision.setApplicationReference(reference);
        decision.setCounterpartyName(inputs.counterpartyName());
        // `amount` keeps its meaning — the application's requested amount. The exposure the matrix was
        // evaluated on is `routedExposure`, with its basis beside it.
        decision.setAmount(inputs.requestedAmount());
        decision.setRoutedExposure(exposure.amount());
        decision.setRoutingBasis(exposure.basis());
        decision.setDoaPackCode(doaPack.code());
        decision.setDoaPackVersion(doaPack.version());
        decision.setRuleApplied(routing.ruleApplied());
        decision.setDecisionMode(routing.committee() ? MODE_COMMITTEE : MODE_SINGLE_SIGNATORY);
        decision.setCurrency(inputs.currency());
        decision.setSegment(inputs.segment());
        decision.setFinalGrade(risk.rating().finalGrade());
        decision.setRaroc(risk.pricing() == null ? 0.0 : risk.pricing().raroc());
        decision.setBelowHurdle(risk.pricing() != null && risk.pricing().belowHurdle());
        decision.setRatingEscalated(risk.rating().escalated());
        decision.setRequiredAuthority(routing.requiredAuthority());
        decision.setDeviations(deviations);
        decision.setRoutedBy(actor);
        decision.setCommitteeMode(routing.committee());
        decision.setQuorumRequired(routing.committee() ? Math.max(1, routing.quorum()) : 1);
        // Named Stage-4 committee tier (additive; from the DOA_MATRIX committee ladder).
        decision.setCommitteeLabel(routing.committeeLabel());
        decision.setCommitteeComposition(routing.composition());
        // Additive, default-OFF COI gate: capture the pack's require_coi_attestation flag at
        // routing time. Absent key (every existing pack) -> false -> behaviour unchanged.
        decision.setRequireCoiAttestation(coiRequired(doaPack));
        decision.setStatus("PENDING_APPROVAL");
        if (reversing) {
            decision.setSupersedesDecisionId(reversal.supersedesDecisionId());
            decision.setAutoReversalId(reversal.reversalId());
        }

        // COMMITTEE TIERS ARE CONVENED IN THE ENGINE. The quorum ladder is no longer a second
        // approval state machine in this service: workflow-service's WorkflowEngine arms a
        // multi-actor approval gate on the lifecycle's approval stage, with this router as the SoD
        // exclusion. From here the committee IS a stage, so block / unblock / send-back / withdraw
        // and the SLA sweep apply to it with no committee-specific code.
        //
        // This is FAIL-LOUD on purpose (ApprovalGateClient): a committee whose gate could not be
        // armed must not be left "PENDING_APPROVAL" with nowhere to vote. It is convened BEFORE the
        // decision row exists and outside any transaction, so a refusal or an outage here leaves no row:
        // route() either produces a routed deal WITH a live gate or produces nothing. (It used to run inside
        // the route's transaction, holding the service's one connection across the engine's HTTP writes.)
        // A single-approver tier opens no gate at all and is byte-identical to before.
        if (routing.committee()) {
            // Re-check what the route was formed on BEFORE the engine is touched: convening a deal decided before
            // sends its lifecycle back and voids the earlier round, which a later ROUTING_MOVED cannot undo.
            txTemplate.executeWithoutResult(status -> recheckRoutingInputs(reference, prior, exposure));
            decision.setApprovalGateStageKey(
                    convene(reference, inputs.jurisdiction(), inputs.segment(),
                            decision.getQuorumRequired(), actor, actor));
        }
        try {
            CreditDecision routedRow = txTemplate.execute(status -> persistRouted(reference, prior, exposure, decision,
                    routing, deviations, committeeClassEnforced, inputs, doaPack, norms));
            if (auto.shadow() != null && autoDecision != null) {
                autoDecision.recordShadow(reference, auto.shadow(), routedRow == null ? null : routedRow.getId());
            }
            return routedRow;
        } catch (RuntimeException e) {
            if (decision.getApprovalGateStageKey() != null) {
                recordUnboundGate(reference, decision.getApprovalGateStageKey(), actor, e);
            }
            throw e;
        }
    }

    /** {@link #routeUnlocked}'s reads, every refusal in its order; writes nothing (see {@link RouteReads}). */
    private RouteReads readRoute(String reference, ReversalRoute reversal) {
        // A WITHDRAWN application is never routed (LIFECYCLE-PLAN §4.2) — read outside any transaction, before
        // anything is written; an unreadable origination is a 502 (as the credit-inputs read already is).
        refuseWithdrawnApplication(reference, "routed");
        CreditDecision priorRow = decisions.findFirstByApplicationReferenceOrderByCreatedAtDesc(reference)
                .orElse(null);
        PriorSnapshot prior = PriorSnapshot.of(priorRow, votes);
        boolean reversing = reversal != null && priorRow != null && reversal.supersedesDecisionId() != null
                && reversal.supersedesDecisionId().equals(priorRow.getId())
                && AutoDecisionService.MODE_AUTOMATED.equals(priorRow.getDecisionMode());
        if (reversal != null && !reversing) {
            throw ApiException.conflict("AUTO_DECISION_NOT_LATEST: the decision of record of " + reference + " is no "
                    + "longer the automated decision #" + reversal.supersedesDecisionId() + " (it is #"
                    + (priorRow == null ? "none" : priorRow.getId()) + "); nothing was routed");
        }
        if (!reversing) refuseRouteAfterDecline(reference, priorRow);
        refuseRerouteOverLiveRound(reference, priorRow);
        CreditInputsDto inputs = upstream.creditInputs(reference);
        // THE SPREAD OF RECORD IS CONFIRMED (checked before anything else is read or saved). Routing used to
        // check only the rating, so a deal re-spread after rating — with SIMULATED demo lines that
        // confirmSpread refuses, or with real lines no second human had confirmed — routed on the rating
        // left over from the earlier spread, could be APPROVED, and the financials lock then froze the
        // unconfirmed spread under the APPROVE and refused the borrower's real figures. Origination's
        // spreadConfirmed is true only while the LATEST version is maker-checker confirmed, and a spread
        // holding a SIMULATED cell can never be confirmed, so this one flag closes both doors.
        if (!Boolean.TRUE.equals(inputs.spreadConfirmed())) {
            throw ApiException.conflict("SPREAD_NOT_CONFIRMED: cannot route " + reference + " for approval — the"
                    + " latest spread is not maker-checker confirmed (origination reports spreadConfirmed="
                    + inputs.spreadConfirmed() + "). A spread holding SIMULATED data can never be confirmed;"
                    + " re-spread on the borrower's figures, have a second human confirm it, then re-rate");
        }
        RiskSummaryDto risk = upstream.riskSummary(reference);
        if (risk.rating() == null) {
            throw ApiException.conflict("Cannot route for approval: no rating exists yet");
        }
        if (!risk.rating().confirmed()) {
            throw ApiException.conflict("Cannot route for approval: rating is not yet approver-confirmed");
        }
        com.fasterxml.jackson.databind.JsonNode spreadVersions = refuseStaleRating(reference, risk.rating());

        List<String> deviations = deviationsOf(risk);

        // The GOVERNED matrix, read strictly: no effective pack for the jurisdiction is a 409, an outage a
        // 502 — never the built-in fallback (which named no jurisdiction and carried IN-RBI's thresholds).
        RulePackDto doaPack = upstream.doaMatrixStrict(inputs.jurisdiction());

        // DoA ON THE OBLIGOR'S AGGREGATE, IN THE MATRIX'S CURRENCY (5.5-3(a)). Resolved — every envelope
        // read and every FX quote — BEFORE any row is written, so an unreadable envelope (502) or an
        // unconvertible facility (409) leaves nothing.
        RoutedExposure exposure = routedExposure(reference, inputs, doaPack);

        // THE EXPOSURE NORMS (B4), evaluated by limit-service on the facilities this routing counted, the deal's
        // collateral and the obligor's other live decisions — STRICT, still before anything is written: limit-service
        // unreachable is a 502, its refusal a 409, and nothing is routed. A breach does not refuse the deal; it lifts
        // the required authority below.
        String what = "cannot route " + reference;
        Map<String, Object> normsSection = normEscalation.evaluate(what, reference, inputs.counterpartyRef(),
                inputs.jurisdiction(), exposure.facilityLines(), exposure.envelope(), exposure.pipeline(),
                exposure.matrixCurrency());
        normEscalation.requireSameFx(what, exposure.basis().get("fxSnapshot"), normsSection);

        // Theme K: the deal's configuration dimensions, for a DOA_MATRIX level scoped by segment / facility type /
        // scheme / sector / amount band (a pack with no scoped level routes exactly as before).
        com.helix.common.policy.DealSelector.Facts dealFacts = orgPlacement.place(dealFacts(inputs, exposure), reference, doaPack, exposure.basis());
        shariaGate(reference, risk, exposure, dealFacts);

        // H.1: origination's eligibility verdict, read strictly (502 on an outage). No applicable policy
        // (every shipped deployment: the seeded policies are inactive) leaves the route byte-identical.
        Map<String, Object> eligibility = upstream.eligibilityVerdict(reference);
        return new RouteReads(priorRow, prior, reversing, inputs, risk, spreadVersions, deviations, doaPack,
                exposure, normsSection, dealFacts, eligibility);
    }

    /**
     * The DoA of a route from what it read, after the automated lane REFERred: the eligibility block, the ladder (and
     * a scoped level), the exposure-norm lift and the committee-class invariant, in the order they always ran. Pure
     * but for the facts it records on the routing basis it is handed; writes nothing.
     */
    private RouteResolution resolveRoute(String reference, RouteReads reads) {
        Map<String, Object> eligibility = reads.eligibility();
        RoutedExposure exposure = reads.exposure();
        RiskSummaryDto risk = reads.risk();
        List<String> deviations = reads.deviations();
        RulePackDto doaPack = reads.doaPack();
        Map<String, Object> normsSection = reads.normsSection();
        com.helix.common.policy.DealSelector.Facts dealFacts = reads.dealFacts();
        if (Boolean.TRUE.equals(eligibility.get("blocking"))) {
            throw ApiException.conflict("ELIGIBILITY_NOT_MET: cannot route " + reference + " — eligibility policy "
                    + eligibility.get("policyKey") + " v" + eligibility.get("policyVersion") + " says "
                    + eligibility.get("outcome") + ": " + eligibility.get("reason") + ". Nothing was routed;"
                    + " restructure the deal, have a SOFT exception overridden, or withdraw it");
        }
        if (eligibility.get("policyKey") != null) {
            Map<String, Object> el = new LinkedHashMap<>();
            el.put("policyKey", eligibility.get("policyKey"));
            el.put("policyVersion", eligibility.get("policyVersion"));
            el.put("outcome", eligibility.get("outcome"));
            el.put("overrideId", eligibility.get("overrideId"));
            el.put("fingerprint", eligibility.get("fingerprint"));
            exposure.basis().put("eligibility", el);
        }
        DoaRouter.Resolution resolution = router.resolve(exposure.amount(), risk.rating().finalGrade(),
                !deviations.isEmpty(), doaPack, dealFacts);
        DoaRouter.Routing routed = resolution.routing();
        // Theme K: a scoped level that matched, and whether it was lifted to the unscoped ladder's authority (a scoped
        // level may only raise it). Recorded only when a scoped level matched, so a ladder route's basis is unchanged.
        if (resolution.scopedLevel() != null) {
            exposure.basis().put("scopedDoaLevel", resolution.scopedLevel());
        }
        // A breached norm lifts the authority to the one the norm names (no breach: `routed` itself, unchanged).
        ExposureNormEscalation.Outcome norms = normEscalation.apply(routed, normsSection, doaPack, dealFacts, risk.rating().finalGrade());
        exposure.basis().put("exposureNorms", norms.section());
        // Roadmap D1: routed on the bank system's grade of record. Recorded only in the EXTERNAL lane, so a route in
        // INTERNAL_OF_RECORD keeps exactly the basis it always had.
        if (risk.externalLane()) {
            exposure.basis().put("ratingOfRecord", new java.util.LinkedHashMap<>(risk.ratingOfRecord()));
        }
        // COMMITTEE-CLASS INVARIANT (P0-3a): a committee authority is decided by a committee, whatever
        // the pack's level flags declare. Credit-decision routing only — route() is unchanged for its
        // other callers.
        DoaRouter.Routing routing = router.enforceCommitteeClass(norms.routing(), doaPack.payload());
        boolean committeeClassEnforced = routing.committee() != norms.routing().committee()
                || routing.quorum() != norms.routing().quorum();
        return new RouteResolution(routing, committeeClassEnforced, norms);
    }

    /**
     * A committee gate convened for a route whose write then failed. Under {@link #routeLock} nothing in this
     * service can move the routing inputs in between, so this is a database failure; the gate is left armed (the
     * engine has no governed disarm), and the trail says so, naming the stage — a re-route on the same terms
     * re-opens that gate idempotently and binds it to the new decision.
     */
    private void recordUnboundGate(String reference, String stageKey, String actor, RuntimeException cause) {
        try {
            audit.engine("COMMITTEE_GATE_UNBOUND", "Application", reference,
                    "The committee gate on " + stageKey + " was convened but the route's decision was not written ("
                            + cause.getMessage() + ") — re-route the deal to bind the gate to a decision",
                    Map.of("gateStageKey", stageKey, "routedBy", actor == null ? "" : actor,
                            "reason", String.valueOf(cause.getMessage())));
        } catch (RuntimeException ignored) {
            log.warn("could not stamp COMMITTEE_GATE_UNBOUND for {} on {}: {}", reference, stageKey,
                    ignored.getMessage());
        }
    }

    /**
     * {@link #initiate}'s one short transaction: re-check what the routing was formed on, then write. The deal's
     * latest decision must be the one the route read (same id, status and local vote count — a decide, a vote or
     * another route in between is a 409), and every sibling the obligor aggregate looked at must still carry the
     * latest decision it was counted (or not counted) on: the aggregate is this service's own state, which the
     * held connection used to freeze for the length of the route.
     */
    private CreditDecision persistRouted(String reference, PriorSnapshot prior, RoutedExposure exposure,
                                         CreditDecision decision, DoaRouter.Routing routing, List<String> deviations,
                                         boolean committeeClassEnforced, CreditInputsDto inputs, RulePackDto doaPack,
                                         ExposureNormEscalation.Outcome norms) {
        recheckRoutingInputs(reference, prior, exposure);
        CreditDecision saved = decisions.save(decision);
        Object escalation = norms.section().get("escalation");

        Map<String, Object> routedDetail = new LinkedHashMap<>();
        routedDetail.put("requiredAuthority", routing.requiredAuthority());
        routedDetail.put("ruleApplied", routing.ruleApplied());
        routedDetail.put("deviations", deviations);
        routedDetail.put("committeeMode", routing.committee());
        routedDetail.put("quorumRequired", saved.getQuorumRequired());
        routedDetail.put("decisionMode", saved.getDecisionMode());
        // W3 lane a: who routed, so a person's route after a channel REFER is named on the trail (additive key).
        if (saved.getRoutedBy() != null) routedDetail.put("routedBy", saved.getRoutedBy());
        routedDetail.put("committeeClassEnforced", committeeClassEnforced);
        routedDetail.put("routedExposure", exposure.amount());
        routedDetail.put("dealExposure", exposure.dealExposure());
        routedDetail.put("requestedAmount", inputs.requestedAmount());
        // The currency routedExposure is in — the MATRIX's — and, separately, the deal's own.
        routedDetail.put("currency", exposure.matrixCurrency());
        routedDetail.put("matrixCurrency", exposure.matrixCurrency());
        routedDetail.put("matrixCurrencySource", exposure.basis().get("matrixCurrencySource"));
        routedDetail.put("dealCurrency", inputs.currency());
        routedDetail.put("basis", exposure.basis().get("basis"));
        routedDetail.put("routedOn", exposure.basis().get("routedOn"));
        routedDetail.put("obligorOtherLiveExposure", exposure.otherLiveExposure());
        routedDetail.put("doaPackCode", doaPack.code());
        routedDetail.put("doaPackVersion", doaPack.version());
        routedDetail.put("exposureNormsBreached", norms.breached());
        routedDetail.put("exposureNormEscalation", escalation);
        // Only when a scoped DOA level matched (Theme K), so a ladder route's trail detail is unchanged.
        Object scopedLevel = exposure.basis().get("scopedDoaLevel");
        if (scopedLevel != null) routedDetail.put("scopedDoaLevel", scopedLevel);
        // H.4: only on the route of an override / appeal, so every other route's trail detail is unchanged.
        if (saved.getSupersedesDecisionId() != null) {
            routedDetail.put("supersedesDecisionId", saved.getSupersedesDecisionId());
            routedDetail.put("autoReversalId", saved.getAutoReversalId());
        }
        audit.engine("APPROVAL_ROUTED", "Application", reference,
                "Routed to %s%s (%s) on %s %.2f %s%s%s".formatted(routing.requiredAuthority(),
                        routing.committeeLabel() == null ? "" : " · " + routing.committeeLabel(),
                        routing.ruleApplied(), exposure.basis().get("basis"), exposure.amount(),
                        exposure.matrixCurrency(),
                        exposure.otherLiveExposure() > 0
                                ? " (obligor aggregate: deal %.2f + other live %.2f)".formatted(
                                        exposure.dealExposure(), exposure.otherLiveExposure())
                                : "",
                        routing.committee() ? " — COMMITTEE, quorum " + saved.getQuorumRequired()
                                + (committeeClassEnforced ? " (committee-class authority)" : "") : ""),
                routedDetail);
        if (norms.lifted()) {
            // The escalation on its own line of the trail (B4): which norms, and to which authority.
            Map<String, Object> escDetail = new LinkedHashMap<>();
            escDetail.put("decisionId", saved.getId());
            escDetail.put("breached", norms.breached());
            escDetail.put("escalation", escalation);
            audit.engine("EXPOSURE_NORM_ESCALATED", "Application", reference,
                    "Exposure norm%s breached (%s): the routing was escalated to %s".formatted(
                            norms.breached().size() == 1 ? "" : "s", HumanText.list(norms.breached()),
                            routing.requiredAuthority()), escDetail);
        }
        // In THIS transaction: the ROUTED event and its evidence commit with the decision, or not at all.
        lifecycleOutbox.enqueueRouted(saved);
        return saved;
    }

    /** The deal's latest decision and every counted sibling's must still be what the route read: 409 otherwise. */
    private void recheckRoutingInputs(String reference, PriorSnapshot prior, RoutedExposure exposure) {
        PriorSnapshot now = PriorSnapshot.of(
                decisions.findFirstByApplicationReferenceOrderByCreatedAtDesc(reference).orElse(null), votes);
        if (!now.equals(prior)) {
            throw ApiException.conflict("ROUTING_MOVED: the credit decision of " + reference + " changed while this"
                    + " route read its inputs (it was " + priorLabel(prior) + ", it is now " + priorLabel(now)
                    + ") — nothing was routed; route again on the current state");
        }
        Map<String, CreditDecision> latestNow = latestDecisions(exposure.siblingState().keySet());
        for (Map.Entry<String, String> sib : exposure.siblingState().entrySet()) {
            String current = siblingState(latestNow.get(sib.getKey()));
            if (!current.equals(sib.getValue())) {
                throw ApiException.conflict("ROUTING_MOVED: the obligor aggregate of " + reference + " moved while"
                        + " this route read its inputs — sibling application " + sib.getKey() + "'s latest credit"
                        + " decision was " + sib.getValue() + " and is now " + current + "; nothing was routed —"
                        + " route again on the current aggregate");
            }
        }
    }

    private static String priorLabel(PriorSnapshot p) {
        return p.id() == null ? "no decision"
                : "decision #" + p.id() + " " + p.status() + " with " + p.localVotes() + " local vote(s)";
    }

    /** The latest decision of each reference (absent when it has none), from one query. */
    private Map<String, CreditDecision> latestDecisions(java.util.Collection<String> references) {
        Map<String, CreditDecision> out = new java.util.HashMap<>();
        if (references == null || references.isEmpty()) return out;
        for (CreditDecision d : decisions.findByApplicationReferenceInOrderByCreatedAtDescIdDesc(references)) {
            out.putIfAbsent(d.getApplicationReference(), d);
        }
        return out;
    }

    /** A sibling's latest decision as the obligor aggregate read it: what {@link #persistRouted} re-checks. */
    private static String siblingState(CreditDecision d) {
        return d == null ? "none"
                : "#" + d.getId() + " " + d.getStatus() + (d.getOutcome() == null ? "" : " " + d.getOutcome());
    }

    /** {@link CreditDecision#getDecisionMode()} values. */
    static final String MODE_COMMITTEE = "COMMITTEE";
    static final String MODE_SINGLE_SIGNATORY = "SINGLE_SIGNATORY";

    static final String BASIS_SUM = DoaExposure.BASIS_SUM;
    static final String FX_SOURCE = DoaExposure.FX_SOURCE;
    static final String ROUTED_ON_DEAL = "DEAL_TOTAL";
    static final String ROUTED_ON_OBLIGOR = "OBLIGOR_AGGREGATE";

    /** At most this many not-counted sibling applications are itemised in the routing evidence. */
    private static final int MAX_LISTED_UNCOUNTED = 20;

    /**
     * The exposure the DoA matrix is evaluated on ({@code amount}, in {@code matrixCurrency}), the deal's own
     * share of it, the obligor's other live exposure, and the evidence of how it was formed.
     */
    record RoutedExposure(double amount, double dealExposure, double otherLiveExposure, String matrixCurrency,
                          Map<String, Object> basis, Map<String, String> siblingState,
                          UpstreamClient.DealEnvelopeDto envelope, List<Map<String, Object>> pipeline) {

        /** The main-line facility lines the matrix was evaluated on (DoaExposure's evidence rows). */
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> facilityLines() {
            Object f = basis.get("facilities");
            return f instanceof List<?> l ? (List<Map<String, Object>>) l : List.of();
        }
    }

    /** The deal's facts a scoped DOA level is matched on: amounts in the matrix currency (the routed exposure). */
    static com.helix.common.policy.DealSelector.Facts dealFacts(CreditInputsDto inputs, RoutedExposure exposure) {
        java.util.LinkedHashSet<String> types = new java.util.LinkedHashSet<>();
        for (Map<String, Object> f : exposure.facilityLines()) {
            Object t = f.get("facilityType");
            if (t != null && !String.valueOf(t).isBlank()) types.add(String.valueOf(t));
        }
        if (types.isEmpty() && inputs.facilityType() != null) types.add(inputs.facilityType());
        return com.helix.common.policy.DealSelector.Facts.of(inputs.jurisdiction(), inputs.segment(), types,
                inputs.scheme(), inputs.sector(), exposure.amount(), exposure.matrixCurrency());
    }

    /** The deviations a routing escalates on (below hurdle, an overridden or escalated rating). */
    private static List<String> deviationsOf(RiskSummaryDto risk) {
        List<String> deviations = new ArrayList<>();
        if (risk.pricing() != null && risk.pricing().belowHurdle()) {
            deviations.add("Below RAROC hurdle (%.1f%% vs %.1f%%)".formatted(
                    risk.pricing().raroc() * 100, risk.pricing().hurdleRaroc() * 100));
        }
        if (risk.rating() != null && risk.rating().overridden()) {
            deviations.add("Rating overridden (%s -> %s)".formatted(
                    risk.rating().modelGrade(), risk.rating().finalGrade()));
        }
        if (risk.rating() != null && risk.rating().escalated()) {
            deviations.add("Rating override required escalation");
        }
        // Roadmap D1: a FALLBACK from the bank's rating system of record to Helix's own grade departs from the system
        // of record (an override of it already reads as the "overridden" deviation above).
        if (risk.rating() != null && "FALLBACK_INTERNAL".equals(risk.ratingFlag())) {
            deviations.add("Rating of record is a FALLBACK to Helix's own grade (" + risk.rating().finalGrade()
                    + "): the bank's rating system did not rate the deal");
        }
        return deviations;
    }

    /**
     * READ-ONLY PREVIEW of the exposure norms a route of {@code reference} would evaluate now (B4), for the screen
     * that routes: the same facilities, collateral and obligor aggregate {@link #initiate} sends to limit-service, its
     * evaluation quoted verbatim, and — when the deal is rated — the authority the DoA tier resolves and the one the
     * norms lift it to. Writes nothing, takes no lock and checks none of the route's refusals (spread confirmed, the
     * rating current, a live committee round); the route re-evaluates everything at the moment it routes. Strict
     * like the route: limit-service unreachable is a 502, its refusal a 409.
     */
    @SuppressWarnings("unchecked")
    public Map<String, Object> exposureNormsPreview(String reference) {
        CreditInputsDto inputs = upstream.creditInputs(reference);
        RulePackDto doaPack = upstream.doaMatrixStrict(inputs.jurisdiction());
        RoutedExposure exposure = routedExposure(reference, inputs, doaPack);
        String what = "cannot preview the exposure norms of " + reference;
        Map<String, Object> section = normEscalation.evaluate(what, reference, inputs.counterpartyRef(),
                inputs.jurisdiction(), exposure.facilityLines(), exposure.envelope(), exposure.pipeline(),
                exposure.matrixCurrency());
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationReference", reference);
        out.put("preview", true);
        out.put("note", "A preview: nothing is recorded. Routing re-evaluates the norms when it routes, on the facts"
                + " as they are then.");
        out.put("routedExposure", exposure.amount());
        out.put("matrixCurrency", exposure.matrixCurrency());
        out.put("doaPackCode", doaPack.code());
        out.put("doaPackVersion", doaPack.version());
        RiskSummaryDto risk = upstream.riskSummaryOrNull(reference);
        if (risk == null || risk.rating() == null) {
            Map<String, Object> esc = normEscalation.breachSummary(section);
            esc.put("baseAuthority", null);
            esc.put("requiredAuthority", null);
            esc.put("lifted", null);
            esc.put("note", esc.get("requiredByNorms") == null
                    ? "No exposure norm breached; the deal is not rated, so the DoA tier is not resolved"
                    : "The deal is not rated, so the DoA tier is not resolved; the breach requires at least "
                            + esc.get("requiredByNorms"));
            section.put("source", com.helix.decision.client.ExposureNormClient.SOURCE);
            section.put("escalation", esc);
            out.put("exposureNorms", section);
            out.put("committeeMode", null);
            out.put("quorumRequired", null);
            return out;
        }
        // The preview resolves the tier on the same deal facts the route uses (scoped DOA levels, Theme K).
        com.helix.common.policy.DealSelector.Facts previewFacts = orgPlacement.place(dealFacts(inputs, exposure), reference, doaPack, out);
        DoaRouter.Resolution resolution = router.resolve(exposure.amount(), risk.rating().finalGrade(),
                !deviationsOf(risk).isEmpty(), doaPack, previewFacts);
        DoaRouter.Routing routed = resolution.routing();
        if (resolution.scopedLevel() != null) out.put("scopedDoaLevel", resolution.scopedLevel());
        ExposureNormEscalation.Outcome norms = normEscalation.apply(routed, section, doaPack, previewFacts, risk.rating().finalGrade());
        DoaRouter.Routing routing = router.enforceCommitteeClass(norms.routing(), doaPack.payload());
        out.put("exposureNorms", norms.section());
        out.put("routedOnGrade", risk.rating().finalGrade());
        if (risk.externalLane()) {
            out.put("ratingOfRecord", risk.ratingOfRecord());   // roadmap D1: the bank system's grade of record
        }
        out.put("requiredAuthority", routing.requiredAuthority());
        out.put("committeeMode", routing.committee());
        out.put("quorumRequired", routing.committee() ? Math.max(1, routing.quorum()) : 1);
        out.put("ruleApplied", routing.ruleApplied());
        return out;
    }

    /**
     * THE EXPOSURE A CREDIT DECISION IS ROUTED ON (5.5-3(a), REVIEW-ASSESSMENT (i)#4).
     *
     * <ul>
     *   <li><b>In the matrix's currency</b> ({@link DoaExposure#matrixCurrency}): every facility is converted
     *       into the currency the DOA_MATRIX thresholds are denominated in, never into the deal's headline
     *       currency — a stronger headline currency used to push the same exposure several tiers down.
     *       {@code routingBasis.currency} is that matrix currency; {@code dealCurrency} and
     *       {@code dealExposureInDealCurrency} keep the deal-currency figure beside it.</li>
     *   <li><b>On the facilities of record</b> ({@link DoaExposure#dealTotal}): every main-line facility at its
     *       CURRENT amount, including a single facility — which used to route on the application's
     *       never-updated {@code requestedAmount}, so a primary amended from 40M to 900M still routed on 40M.
     *       Sublimits and interchangeable groups are carved inside their parent and are not added.</li>
     *   <li><b>On the obligor's aggregate</b> ({@link #obligorAggregate}): the deal total PLUS the obligor's other
     *       live exposure — every other application of the same counterparty whose latest credit decision is
     *       PENDING_APPROVAL or DECIDED with an approving outcome (and that is not WITHDRAWN / DECLINED).
     *       Per-application routing reopened the gap the deal total closed: six 45M applications on one
     *       obligor each routed RM_HEAD, 270M sanctioned by single signatures.</li>
     * </ul>
     *
     * <p>Every read is STRICT: the envelopes (this deal's and each live sibling's) and the sibling list are
     * 502 on failure, an unconvertible currency is a 409. A read failure never falls back to a smaller,
     * deal-only figure presented as the basis of record.</p>
     */
    private RoutedExposure routedExposure(String reference, CreditInputsDto inputs, RulePackDto doaPack) {
        DoaExposure.MatrixCurrency mc = exposures.matrixCurrency(doaPack, inputs.jurisdiction());
        String matrixCcy = mc.currency();
        String dealCcy = DoaExposure.norm(inputs.currency());
        DoaExposure.Fx fx = exposures.fx(reference);
        UpstreamClient.DealEnvelopeDto env = upstream.envelope(reference);
        DoaExposure.DealTotal own = exposures.dealTotal(reference, env, inputs.requestedAmount(), dealCcy,
                matrixCcy, Map.of(), fx);
        // Every currency that took part in a conversion (both legs), for the FX snapshot pin below.
        Set<String> fxLegs = new java.util.TreeSet<>();
        collectFxLegs(own.facilities(), matrixCcy, fxLegs);
        ObligorAggregate agg = obligorAggregate(reference, inputs.counterpartyRef(), matrixCcy, fx, fxLegs);
        double routed = DoaExposure.round2(own.amount() + agg.otherLiveExposure());
        Double dealCcyFigure = dealCcy == null ? null
                : dealCcy.equals(matrixCcy) ? own.amount()
                : DoaExposure.round2(own.amount() * fx.rate(matrixCcy, dealCcy, "(deal-currency figure)"));
        if (dealCcy != null && !dealCcy.equals(matrixCcy)) {
            fxLegs.add(dealCcy);
            fxLegs.add(matrixCcy);
        }
        // THE FX SNAPSHOT OF RECORD: which table version, and which governed rate per leg, the matrix was
        // evaluated at — refused (409) on a rate that is not SEED or an authorised write, or on a table that
        // moved between the quote and the pin. Only when FX was actually used: a single-currency deal's basis
        // is unchanged.
        Map<String, Object> fxSnapshot = fx.used() && !fxLegs.isEmpty()
                ? fxPin.pin(reference, fxLegs, matrixCcy, own.facilities()) : null;

        Map<String, Object> basis = new LinkedHashMap<>();
        basis.put("currency", matrixCcy);
        basis.put("matrixCurrency", matrixCcy);
        basis.put("matrixCurrencySource", mc.source());
        basis.put("dealCurrency", dealCcy);
        basis.put("requestedAmount", inputs.requestedAmount());
        basis.put("facilityCount", own.facilityCount());
        basis.put("basis", own.basis());
        basis.put("fxSource", fx.used() ? FX_SOURCE : null);
        if (fxSnapshot != null) basis.put("fxSnapshot", fxSnapshot);
        basis.put("note", (own.facilityCount() == 0
                ? "The application lists no proposed facility: its requested amount, converted into " + matrixCcy + "."
                : "Sum of the main-line proposed facilities at their current amounts, converted into " + matrixCcy
                        + " (the DoA matrix's currency). Sublimits and interchangeable groups are carved inside"
                        + " their parent facility and are not added.")
                + (agg.otherLiveExposure() > 0
                        ? " The matrix is evaluated on the obligor aggregate: this deal plus the obligor's other live"
                                + " credit decisions."
                        : ""));
        basis.put("facilities", own.facilities());
        basis.put("dealExposure", own.amount());
        basis.put("dealExposureInDealCurrency", dealCcyFigure);
        basis.put("obligorAggregate", agg.evidence());
        basis.put("routedOn", agg.otherLiveExposure() > 0 ? ROUTED_ON_OBLIGOR : ROUTED_ON_DEAL);
        basis.put("routedExposure", routed);
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> pipeline = agg.evidence().get("members") instanceof List<?> m
                ? (List<Map<String, Object>>) m : List.of();
        return new RoutedExposure(routed, own.amount(), agg.otherLiveExposure(), matrixCcy, basis, agg.siblingState(),
                env, pipeline);
    }

    /** The obligor's other live exposure in the matrix currency, and the evidence: every sibling, counted or not. */
    private record ObligorAggregate(double otherLiveExposure, Map<String, Object> evidence,
                                    Map<String, String> siblingState) {
    }

    /**
     * The obligor's OTHER live exposure: each other application of {@code counterpartyRef} whose latest credit
     * decision is still live — PENDING_APPROVAL, or DECIDED with APPROVE / CONDITIONAL_APPROVE, on an
     * application that is not WITHDRAWN or DECLINED — counted at its CURRENT facilities of record (its own
     * envelope, read strictly), converted into the matrix currency. An application never routed, declined,
     * referred or withdrawn is listed with the reason it is not counted. The list read is strict (502).
     */
    /** Adds both legs of every facility line converted into {@code matrixCcy} (a same-currency line adds none). */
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

    private ObligorAggregate obligorAggregate(String reference, String counterpartyRef, String matrixCcy,
                                              DoaExposure.Fx fx, Set<String> fxLegs) {
        Map<String, Object> ev = new LinkedHashMap<>();
        ev.put("counterpartyRef", counterpartyRef);
        ev.put("currency", matrixCcy);
        ev.put("rule", "other applications of the obligor whose latest credit decision is PENDING_APPROVAL or"
                + " DECIDED APPROVE / CONDITIONAL_APPROVE, on an application not WITHDRAWN or DECLINED");
        List<Map<String, Object>> counted = new ArrayList<>();
        List<Map<String, Object>> uncounted = new ArrayList<>();
        int uncountedTotal = 0;
        double other = 0.0;
        // Every sibling's latest decision as read here, counted or not — persistRouted re-checks it.
        Map<String, String> siblingState = new LinkedHashMap<>();
        if (counterpartyRef == null || counterpartyRef.isBlank()) {
            ev.put("note", "origination names no counterparty reference for " + reference
                    + " — there is no obligor to aggregate over");
        } else {
            List<UpstreamClient.LoanApplicationRefDto> siblings = new ArrayList<>();
            for (UpstreamClient.LoanApplicationRefDto app : upstream.applicationsForCounterparty(counterpartyRef)) {
                if (app == null || app.reference() == null || app.reference().equalsIgnoreCase(reference)) continue;
                siblings.add(app);
            }
            // Every sibling's latest decision in ONE local read — the state persistRouted re-checks.
            Map<String, CreditDecision> latestBySibling =
                    latestDecisions(siblings.stream().map(UpstreamClient.LoanApplicationRefDto::reference).toList());
            for (UpstreamClient.LoanApplicationRefDto app : siblings) {
                CreditDecision d = latestBySibling.get(app.reference());
                siblingState.put(app.reference(), siblingState(d));
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("applicationReference", app.reference());
                m.put("applicationStatus", app.status());
                if (d != null) {
                    m.put("decisionId", d.getId());
                    m.put("decisionStatus", d.getStatus());
                    m.put("outcome", d.getOutcome());
                }
                String notLive = notLiveReason(app, d);
                if (notLive != null) {
                    m.put("counted", false);
                    m.put("reason", notLive);
                    if (uncounted.size() < MAX_LISTED_UNCOUNTED) uncounted.add(m);
                    uncountedTotal++;
                    continue;
                }
                double requested = app.requestedAmount() != null ? app.requestedAmount() : d.getAmount();
                String ccy = app.currency() != null ? app.currency() : d.getCurrency();
                DoaExposure.DealTotal t = exposures.dealTotal(app.reference(), upstream.envelope(app.reference()),
                        requested, DoaExposure.norm(ccy), matrixCcy, Map.of(), fx);
                collectFxLegs(t.facilities(), matrixCcy, fxLegs);
                m.put("exposure", t.amount());
                m.put("basis", t.basis());
                m.put("counted", true);
                counted.add(m);
                other += t.amount();
            }
        }
        ev.put("members", counted);
        ev.put("notCounted", uncounted);
        ev.put("notCountedTotal", uncountedTotal);
        ev.put("otherLiveExposure", DoaExposure.round2(other));
        return new ObligorAggregate(DoaExposure.round2(other), ev, siblingState);
    }

    /** Null when the sibling's exposure is live (counted); otherwise why it is not. */
    private static String notLiveReason(UpstreamClient.LoanApplicationRefDto app, CreditDecision d) {
        String status = app.status() == null ? "" : app.status().toUpperCase(java.util.Locale.ROOT);
        if ("WITHDRAWN".equals(status) || "DECLINED".equals(status)) return "APPLICATION_" + status;
        if (d == null) return "NOT_ROUTED";
        if ("PENDING_APPROVAL".equals(d.getStatus())) return null;
        if ("DECIDED".equals(d.getStatus())) {
            String o = d.getOutcome() == null ? "" : d.getOutcome().toUpperCase(java.util.Locale.ROOT);
            if (DecisionOutcome.APPROVE.name().equals(o) || DecisionOutcome.CONDITIONAL_APPROVE.name().equals(o)) {
                return null;
            }
            return "DECIDED_" + (o.isEmpty() ? "WITHOUT_OUTCOME" : o);
        }
        return "DECISION_" + d.getStatus();
    }

    /**
     * THE RATING WAS COMPUTED ON THE CURRENT SPREAD. {@code spreadConfirmed} says the latest spread is
     * confirmed, not that the rating of record was computed on it: a re-spread confirmed by a second human
     * but never re-rated would otherwise route on the grade of the PREVIOUS figures. Every spread version is
     * timestamped by origination and every rating by risk-service; a spread version created after the
     * rating means the rating predates the spread of record, so the deal is refused (409) until it is
     * re-rated. The version chain is read strictly (502); a rating with no computation time cannot be shown
     * to be current and is refused too. Returns the chain it read (the automated lane pins the spread of record
     * from it, H.0 rule 5), so it is not read twice.
     */
    private com.fasterxml.jackson.databind.JsonNode refuseStaleRating(String reference, UpstreamClient.RatingDto rating) {
        Instant ratedAt = instant(rating.createdAt());
        if (ratedAt == null) {
            throw ApiException.conflict("RATING_STALE: cannot route " + reference + " — the rating of record carries"
                    + " no computation time, so it cannot be shown to have been computed on the current spread;"
                    + " re-rate before routing");
        }
        com.fasterxml.jackson.databind.JsonNode versions = upstream.spreadVersionsJson(reference);
        Instant latest = null;
        String latestNo = null;
        if (versions != null && versions.isArray()) {
            for (com.fasterxml.jackson.databind.JsonNode v : versions) {
                com.fasterxml.jackson.databind.JsonNode c = v.get("createdAt");
                Instant at = c == null || c.isNull() ? null : instant(c.asText());
                if (at != null && (latest == null || at.isAfter(latest))) {
                    latest = at;
                    latestNo = v.hasNonNull("versionNo") ? v.get("versionNo").asText() : "?";
                }
            }
        }
        if (latest != null && latest.isAfter(ratedAt)) {
            throw ApiException.conflict("RATING_STALE: cannot route " + reference + " — spread version v" + latestNo
                    + " was created at " + latest + ", after the rating of record was computed (" + ratedAt
                    + "); the grade is that of an earlier spread. Re-rate the confirmed spread before routing");
        }
        return versions;
    }

    private static Instant instant(String iso) {
        if (iso == null || iso.isBlank()) return null;
        try {
            return Instant.parse(iso.trim());
        } catch (java.time.format.DateTimeParseException e) {
            try {
                return java.time.OffsetDateTime.parse(iso.trim()).toInstant();
            } catch (java.time.format.DateTimeParseException e2) {
                return null;
            }
        }
    }

    /**
     * The governed Stage-4 DoP / committee ladder for a jurisdiction (config-as-data view): the active
     * quantum×grade tiers (with their named committee + composition), the full PSB committee ladder
     * reference, the cross-cutting escalation matrix and the three lines of defence — all read straight
     * from the DOA_MATRIX pack. Read-only; drives the governance view of "who sanctions what".
     *
     * <p><b>The currency the tiers are compared in</b> ({@code matrixCurrency} / {@code matrixCurrencySource})
     * is resolved by {@link DoaExposure#matrixCurrency} — the SAME call credit-decision routing and facility
     * amendments make — so a governance view never has to mirror decision-service's configuration to name it:
     * {@code PACK} (the pack's own {@code currency} / {@code matrix_currency}), else {@code JURISDICTION_DEFAULT}
     * ({@code helix.decision.doa.jurisdiction-currency}), else {@code FX_BASE} (limit-service's FX base). When
     * none can be established (no declared currency, no jurisdiction default and the FX table unreadable) the
     * currency is null, the source {@code UNRESOLVED} and {@code matrixCurrencyProblem} carries the refusal
     * routing itself would give — never a guessed currency.</p>
     */
    @Transactional(readOnly = true)
    public Map<String, Object> doaLadder(String jurisdiction) {
        RulePackDto doa = upstream.doaMatrix(jurisdiction);
        Map<String, Object> payload = doa == null || doa.payload() == null ? Map.of() : doa.payload();
        java.util.LinkedHashMap<String, Object> out = new java.util.LinkedHashMap<>();
        out.put("jurisdiction", jurisdiction);
        out.put("pack", doa == null ? null : (doa.code() + " v" + doa.version()));
        out.put("tiers", payload.getOrDefault("levels", List.of()));
        out.put("committeeLadder", payload.getOrDefault("committee_ladder", List.of()));
        out.put("escalationMatrix", payload.getOrDefault("escalation_matrix", List.of()));
        out.put("linesOfDefence", payload.getOrDefault("lines_of_defence", Map.of()));
        out.put("hurdleGrade", payload.get("hurdle_grade"));
        out.put("deviationEscalatesOneLevel", payload.getOrDefault("deviation_escalates_one_level", false));
        out.put("belowHurdleRequiresEscalation", payload.getOrDefault("below_hurdle_requires_escalation", false));
        try {
            DoaExposure.MatrixCurrency mc = exposures.matrixCurrency(doa, jurisdiction);
            out.put("matrixCurrency", mc.currency());
            out.put("matrixCurrencySource", mc.source());
        } catch (ApiException e) { // FX_BASE path with limit-service's FX table unreadable
            out.put("matrixCurrency", null);
            out.put("matrixCurrencySource", DoaExposure.CCY_SOURCE_UNRESOLVED);
            out.put("matrixCurrencyProblem", e.getMessage());
        }
        return out;
    }

    /**
     * Records a credit decision — one signature on a single-signatory tier, one committee member's vote on a
     * committee tier.
     *
     * <h2>A committee vote holds no database connection across the engine</h2>
     * <p>This method used to be {@code @Transactional} around everything, so a committee vote held the service's
     * ONE SQLite connection (Hikari pool size 1) across every workflow-engine call it makes — the gate read, the
     * engine's {@code recordApproval} write and, for a pre-engine committee, {@code convene} — and every other
     * read and write in decision-service waited behind the engine. The committee path is now restructured the way
     * {@link #initiate} was:</p>
     * <ol>
     *   <li>every READ and every engine call runs outside any transaction (the local reads each in their own short
     *       auto-transaction), and every refusal — the authority rank, COI, the convergence rules, the round's
     *       honour of the routing ({@link #requireRoundHonoursDecision}) — happens before anything is written
     *       locally, in the order it always did;</li>
     *   <li>ONE short {@link #txTemplate} transaction re-checks that the decision is still the one the vote was
     *       cast on (the deal's latest decision, same status, same gate stage) and writes the vote's projection,
     *       its audit event and, at quorum, the finalisation — the same writes, atomically, as before;</li>
     *   <li>every decide is serialised in-process with each other and with routes ({@link #routeLock}), as
     *       the held connection serialised them, so a decide and a re-route of the same deal never interleave
     *       between the route's read, its engine calls and its local write.</li>
     * </ol>
     * <p>The single-signatory path calls no engine: one transaction around its reads, checks and write, under
     * the same lock.</p>
     */
    public CreditDecision decide(String reference, DecisionRequest req, String actor) {
        // The WITHDRAWN guard of the admission (LIFECYCLE-PLAN §4.2): origination's status is read HERE, before
        // the single-signatory transaction opens and before a committee vote reaches the engine — never inside a
        // transaction. 409 APPLICATION_WITHDRAWN; 502 when origination cannot be read (a new availability
        // dependency of decide, switched off with the lifecycle sync).
        refuseWithdrawnApplication(reference, "decided");
        // Theme K: a named reason code is validated against the governed DECLINE_REASON list here, outside any
        // transaction and before the lock (unknown 400, config-service unreachable 502). Absent = unchanged.
        final List<String> reasonCodes = declineReasonCodes(req);
        // EVERY decide — the single signature as well as a committee vote — is serialised with every route on
        // routeLock. A route reads the deal's latest decision, convenes the committee gate in the engine (which,
        // on a deal decided before, sends the lifecycle back and voids that round) and only then writes; a
        // single-signatory decide that committed in between used to make the route's write a 409 ROUTING_MOVED
        // AFTER the gate had been armed and the earlier round voided, leaving the lifecycle on a gate that
        // belongs to no decision. Holding the lock here means nothing in this service can move a decision while
        // a route is between its read and its write.
        com.helix.common.db.ClusterLock.Held held;
        try {
            held = clusterLock.acquire(routeLock, java.time.Duration.ofSeconds(ROUTE_LOCK_WAIT_SECONDS));
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw ApiException.conflict("DECISION_BUSY: the decision on " + reference + " was interrupted while"
                    + " waiting for another credit-decision route or vote to finish; nothing was recorded — decide again");
        }
        if (held == null) {
            throw ApiException.conflict("DECISION_BUSY: another credit-decision route or vote has been in progress for"
                    + " over " + ROUTE_LOCK_WAIT_SECONDS + "s; nothing was recorded on " + reference + " — decide again");
        }
        try {
            if (!latest(reference).isCommitteeMode()) {
                CreditDecision decided = txTemplate.execute(status -> decideSingleSignatory(reference, req, actor,
                        reasonCodes));
                if (decided != null) {
                    return decided;
                }
                // null: the latest decision is a committee's — nothing was written; it is decided as a committee
                // vote below.
            }
            Admission a = admit(reference, req, actor);
            if (!a.decision().isCommitteeMode()) {
                throw ApiException.conflict("DECISION_MOVED: the credit decision of " + reference + " was re-routed"
                        + " to a single signatory (decision #" + a.decision().getId() + ") while this decide was"
                        + " being admitted — nothing was recorded; decide again");
            }
            if (reasonCodes != null && !reasonCodes.isEmpty()) {
                // A committee's outcome is the engine round's, finalised by the SYSTEM; a member's reason code has no
                // place on it yet, so it is refused rather than silently dropped (Theme K, recorded in the handoff).
                throw ApiException.badRequest("REASON_CODE_COMMITTEE_UNSUPPORTED: a decline reason code is recorded on"
                        + " a single-signatory decision only; vote without reasonCode and state the reason in the"
                        + " rationale");
            }
            return castCommitteeVote(reference, a.decision(), req, a.outcome(), a.qualifyingRole(), actor);
        } finally {
            held.close();
        }
    }

    /** Theme K: the governed reason code a person's decide names (DECLINE only), validated; null when none. */
    private List<String> declineReasonCodes(DecisionRequest req) {
        if (req == null || req.reasonCode() == null || req.reasonCode().isBlank()) return null;
        if (!"DECLINE".equalsIgnoreCase(req.outcome() == null ? "" : req.outcome().trim())) {
            throw ApiException.badRequest("REASON_CODE_NOT_APPLICABLE: a reasonCode is a DECLINE_REASON and is named"
                    + " only on a DECLINE (this decide is " + req.outcome() + "); nothing was recorded");
        }
        return reasonCodeGuard.require(com.helix.common.policy.ReasonCodes.DECLINE, List.of(req.reasonCode()),
                "the decline");
    }

    /** What every decide is admitted on, before any write: the decision, the outcome and the decider's role. */
    private record Admission(CreditDecision decision, DecisionOutcome outcome, String qualifyingRole) {
    }

    /** decide()'s refusals, in the order they always ran — every one before anything is written anywhere. */
    private Admission admit(String reference, DecisionRequest req, String actor) {
        CreditDecision decision = latest(reference);
        if ("DECIDED".equals(decision.getStatus())) {
            throw ApiException.conflict("This application has already been decided");
        }
        DecisionOutcome outcome = parseOutcome(req.outcome());
        refuseLegacySingleSignatoryCommittee(decision);
        refuseUnknownRequiredAuthority(decision);

        // AUTHORITY is resolved from the ACTOR_ROLE master, never the request body (G1).
        // req.role() is an advisory claim — recorded for the trail but never rank-checked.
        String qualifyingRole = requireAuthorityRank(actor, decision.getRequiredAuthority());
        requireConditionOnConditional(outcome, req);

        // COI gate — ADDITIVE, DEFAULT-OFF. Only enforced when the DOA_MATRIX pack opted in
        // (require_coi_attestation=true, captured on the decision at routing time). For every
        // pack without the key this is a no-op, so the single-approver and committee paths are
        // byte-identical to today. When active, the acting approver/voter must hold an ATTESTED,
        // non-CONFLICTED COI attestation for this application or the decision/vote is refused (403).
        if (decision.isRequireCoiAttestation()) {
            coi.assertCleared(reference, actor);
        }
        return new Admission(decision, outcome, qualifyingRole);
    }

    /**
     * The single-signatory decide, inside {@link #decide}'s one transaction, exactly as before. Returns null —
     * having written nothing — when the deal's latest decision turns out to be a committee's (re-routed since
     * {@link #decide} looked), so it is decided as a committee vote outside this transaction instead.
     */
    private CreditDecision decideSingleSignatory(String reference, DecisionRequest req, String actor,
                                                 List<String> reasonCodes) {
        Admission a = admit(reference, req, actor);
        CreditDecision decision = a.decision();
        DecisionOutcome outcome = a.outcome();
        String qualifyingRole = a.qualifyingRole();

        // Committee tiers (flagged in the DOA_MATRIX pack) require a quorum of distinct votes;
        // a single-authority tier keeps the original one-approver path (behaviour-preserving).
        if (decision.isCommitteeMode()) {
            return null;
        }

        decision.setOutcome(outcome.name());
        decision.setDeciderRole(qualifyingRole);
        decision.setDecidedBy(actor);
        decision.setDecidedAt(Instant.now());
        decision.setRationale(req.rationale());
        decision.setConditions(req.conditions() == null ? List.of() : req.conditions());
        decision.setDissent(req.dissent());
        if (reasonCodes != null) decision.setReasonCodes(reasonCodes);
        decision.setStatus("DECIDED");
        CreditDecision saved = decisions.save(decision);
        materialiseConditions(reference, outcome, req.conditionsPrecedent(), actor);

        Map<String, Object> recorded = new LinkedHashMap<>();
        recorded.put("outcome", outcome.name());
        recorded.put("authority", qualifyingRole);
        recorded.put("claimedRole", req.role() == null ? "" : req.role());
        recorded.put("conditions", saved.getConditions());
        recorded.put("amount", decision.getAmount());
        if (reasonCodes != null) recorded.put("reasonCodes", reasonCodes);
        audit.human(actor, "DECISION_RECORDED", "Application", reference,
                "%s by %s (%s; claimed %s)".formatted(outcome, actor, qualifyingRole, req.role()), recorded);
        // In THIS transaction: the DECIDED event and its evidence commit with the decision, or not at all.
        lifecycleOutbox.enqueueDecided(saved);
        return saved;
    }

    /**
     * AN AUTHORITY OFF THE LADDER IS SATISFIABLE BY NOBODY (refute minor 1). {@link Authorities#rank} reads an
     * authority it does not know as {@code -1}, so {@link #requireAuthorityRank}'s {@code rank(role) >= required}
     * accepted ANY role — the lowest, or one the ladder has never heard of — on a decision whose routed authority
     * was off the {@link Authorities} ladder. Today's router refuses to route onto one
     * ({@code DoaRouter.refuseUnknownAuthority}), but a row routed before that (under an active pack the validator
     * never re-judged) still carries it. Refused (409, naming it) on the single-signatory AND the committee path,
     * before any actor is ranked: nothing is recorded and the decision stays PENDING_APPROVAL until the deal is
     * re-routed under a pack whose authorities are on the ladder.
     */
    private static void refuseUnknownRequiredAuthority(CreditDecision decision) {
        if (Authorities.isKnown(decision.getRequiredAuthority())) {
            return;
        }
        throw ApiException.conflict("UNKNOWN_AUTHORITY: decision #" + decision.getId() + " requires '"
                + decision.getRequiredAuthority() + "', which is not an authority of the delegated-authority ladder ("
                + HumanText.sorted(Authorities.known()) + ") — no role can be ranked against it, so no actor can"
                + " decide it and nothing is recorded; the decision stays " + decision.getStatus()
                + ". Re-route the deal under a DOA_MATRIX whose authorities are on the ladder");
    }

    /**
     * THE COMMITTEE-CLASS INVARIANT HOLDS AT DECISION TIME, not only at routing time. {@link #initiate}
     * lifts every committee-class authority to committee mode, but a decision routed BEFORE that invariant
     * existed (every committee-class route under the seeded packs, until V99.1) still carries
     * {@code committee_mode = 0}, and {@code decide()} branched on that stored flag alone — so on an upgraded
     * deployment a CREDIT_COMMITTEE / BOARD_COMMITTEE decision in flight could still be closed by one
     * signature (the UI labels such a row "LEGACY · SINGLE SIGNATORY"). Refused instead: nothing is recorded
     * and the decision stays PENDING_APPROVAL until it is re-routed, which convenes the committee in the
     * engine. {@link #refuseRerouteOverLiveRound} does not block that re-route: a single-signatory row has no
     * committee round.
     */
    private static void refuseLegacySingleSignatoryCommittee(CreditDecision decision) {
        if (Authorities.isCommitteeClass(decision.getRequiredAuthority()) && !decision.isCommitteeMode()) {
            throw ApiException.conflict("LEGACY_SINGLE_SIGNATORY_COMMITTEE: decision #" + decision.getId()
                    + " requires " + decision.getRequiredAuthority() + " but was routed as a single signatory,"
                    + " before the committee-class invariant — a committee authority is decided by a committee,"
                    + " so no single signature is recorded on it. Re-route the deal to convene the committee;"
                    + " the decision stays " + decision.getStatus());
        }
    }

    /**
     * A DECLINE CLOSES THE APPLICATION. Once the decision of record is DECIDED / DECLINE, workflow-service ends the
     * lifecycle instance (DECLINED, terminal) and refuses every later act on it. Routing used to refuse only a
     * WITHDRAWN application, so a declined deal could be re-routed and approved: origination moved DECLINED to
     * APPROVED (a binding-to-binding move is legal there), CAD released the limits, and every evidence post the
     * outbox carried was refused as INSTANCE_TERMINAL for good — an approved, limit-released deal the tracker
     * showed DECLINED. Refused instead (409, nothing read further, nothing written): a declined borrower comes
     * back as a NEW application, with its own lifecycle.
     */
    private static void refuseRouteAfterDecline(String reference, CreditDecision prior) {
        if (prior != null && "DECIDED".equals(prior.getStatus())
                && DecisionOutcome.DECLINE.name().equals(prior.getOutcome())) {
            throw ApiException.conflict("APPLICATION_DECLINED: " + reference + " was declined (decision #"
                    + prior.getId() + (prior.getDecidedBy() == null ? "" : ", decided by " + prior.getDecidedBy())
                    + ") and its lifecycle is closed, so it cannot be routed again; nothing was routed. Originate a"
                    + " new application to bring the borrower back to credit");
        }
    }

    /**
     * A re-route creates a NEW CreditDecision, but the engine scopes a committee's round to the
     * gate stage's ENTRY, not to a decision — and a re-route on the same terms re-opens that stage
     * idempotently. So re-routing over a round that already holds votes would hand the old
     * decision's votes, cast on the old decision's figures, to the new one, and the new decision
     * could be decided with fewer of its own votes than its quorum. Refused instead: the round must
     * be finished, or voided by sending the lifecycle back, before the deal is routed again.
     * A round with no votes carries nothing, so re-routing over it is unaffected.
     */
    private void refuseRerouteOverLiveRound(String reference, CreditDecision prior) {
        if (prior == null || !"PENDING_APPROVAL".equals(prior.getStatus()) || !prior.isCommitteeMode()
                || prior.getApprovalGateStageKey() == null) {
            return;
        }
        ApprovalGateClient.GateView g = gates.gate(reference, prior.getApprovalGateStageKey());
        boolean live = g.armed() && !"COMPLETE".equals(g.stageStatus()) && !"SKIPPED".equals(g.stageStatus())
                && "ACTIVE".equals(g.instanceStatus());
        int cast = g.approvalsOrEmpty().size();
        if (live && cast > 0) {
            throw ApiException.conflict("Decision #" + prior.getId() + " has a committee round in flight on "
                    + prior.getApprovalGateStageKey() + " with " + cast + " vote(s) recorded — it cannot be"
                    + " re-routed until that round is decided, or voided by sending the lifecycle back;"
                    + " a re-route would otherwise carry those votes over to the new decision");
        }
    }

    /**
     * Arm the committee's approval gate in the engine and return the stage key that hosts it.
     *
     * <p>Idempotent for identical terms. If the gate stage already CLOSED — a deal re-routed after an
     * earlier approval — the lifecycle is sent back to it first, which is the engine's own vocabulary
     * for "this stage must be redone" and is what voids the superseded round: approvals are scoped to
     * the stage's ENTRY, so re-entry starts from zero approvals without deleting any of the old ones.</p>
     */
    private String convene(String reference, String jurisdiction, String segment, int quorum,
                           String excludedActor, String actor) {
        String stageKey = gates.gateStageKey();
        gates.ensureInstance(reference, jurisdiction, segment, actor);
        String note = "Committee convened by DoA routing — quorum " + quorum;
        try {
            gates.openGate(reference, stageKey, quorum, excludedActor, note, actor);
        } catch (ApiException e) {
            boolean closedStage = e.getStatus() == org.springframework.http.HttpStatus.CONFLICT
                    && e.getMessage() != null
                    && (e.getMessage().contains("already COMPLETE") || e.getMessage().contains("already SKIPPED"));
            if (!closedStage) throw e;
            gates.sendBackToGate(reference, stageKey,
                    "Re-routed for a fresh committee — the previous approval round is superseded", actor);
            gates.openGate(reference, stageKey, quorum, excludedActor, note, actor);
        }
        return stageKey;
    }

    /**
     * Records one committee member's vote <b>by routing it into the engine's approval gate</b>.
     *
     * <h2>What moved, and why it is not just the arithmetic</h2>
     * <p>This method used to BE the committee state machine: it persisted a {@code CommitteeVote},
     * enforced SoD itself, counted approvals itself and decided finalisation itself. All four now
     * belong to {@code WorkflowEngine.recordApproval}, which:
     * <ul>
     *   <li>derives the actorType from the principal through {@code ActorTypeResolver} — the single
     *       server-side authority — and applies the human-gate / autonomy=D guards to it, so an AI
     *       or SYSTEM principal is refused on a committee exactly as on any other gated stage. This
     *       service does not re-derive an actorType anywhere;</li>
     *   <li>decides whether a vote COUNTS from the canonical outcome enum, not from any field a
     *       caller supplies;</li>
     *   <li>enforces SoD (excluded proposer; no actor twice — the latter backed by a unique index,
     *       which a service-side scan of a list is not);</li>
     *   <li>evaluates the quorum with the same {@code JoinPolicy} the parallel-stage join uses;</li>
     *   <li>and, on quorum, COMPLETES the stage and advances the lifecycle cursor.</li>
     * </ul>
     * What stays here is what the engine has no competence for: ranking delegated authorities
     * (ACTOR_ROLE + the DoA matrix), the COI gate, the credit outcome, the conditions of sanction
     * and the CP register.</p>
     *
     * <h2>The seam this leaves</h2>
     * <p>The engine commit and this transaction are two commits, so a crash between them — or a
     * response timeout after the engine has committed, which {@link ApprovalGateClient} reports as a
     * 502 and this transaction rolls back on — can leave a vote recorded in the engine and the
     * finalisation lost here. That window is closed by reading the gate FIRST: a gate already at
     * quorum whose decision is still PENDING_APPROVAL is finalised from the engine's state rather than
     * requiring another vote that nobody owes.</p>
     *
     * <p>That CONVERGENCE finalisation is not the caller's act and takes nothing from the caller's
     * request. Whoever calls next is merely the trigger — possibly a member who meant to DECLINE, or
     * one retrying a vote that timed out — so: the instance must still be live (ACTIVE or COMPLETED;
     * a quorum met on a WITHDRAWN deal sanctions nothing); the router may not trigger it; the round
     * must honour this decision's routing ({@link #requireRoundHonoursDecision}); a non-approving
     * request is REFUSED rather than turned into the committee's approval, and so is an approving one
     * whose outcome is not the round's (a CONDITIONAL_APPROVE on a round that closed unconditionally, or
     * the reverse — 409 CONVERGENCE_OUTCOME_MISMATCH naming the round's outcome); and the outcome, the
     * rationale, the free-text conditions and the structured conditions of sanction all come from the
     * engine's round, exactly as the lost finalisation would have recorded them. It is stamped as a
     * SYSTEM convergence naming the caller as the requester, never as the caller's human act.</p>
     *
     * <h2>Transaction boundary</h2>
     * <p>Runs OUTSIDE any transaction ({@link #decide} holds {@link #routeLock}, not the connection): the gate
     * read, {@code recordApproval} and — for a pre-engine committee — {@code convene} and origination's credit
     * inputs are HTTP calls no connection waits on. Every local write is in ONE short {@link #txTemplate}
     * transaction that first re-checks the decision ({@link #currentForWrite}): a pre-engine committee's gate-stage
     * pin, the vote's projection, its audit and (at quorum) the finalisation commit together, as they did when the
     * whole method was one transaction. A finalisation's refusals ({@link #admitFinalisation}) all run before
     * that write, so a refused finalisation still leaves nothing local — the engine's vote stands, as it always
     * did, and the convergence branch finalises from it on the next call.</p>
     */
    private CreditDecision castCommitteeVote(String reference, CreditDecision decision, DecisionRequest req,
                                             DecisionOutcome outcome, String qualifyingRole, String actor) {
        String stageKey = decision.getApprovalGateStageKey();
        if (stageKey == null) {
            // A committee decision with no gate stage key was routed BEFORE the committee's state
            // moved into the engine. Today's routing cannot produce one: initiate() is fail-loud and
            // convenes the gate before the decision row exists, so it returns a routed committee deal
            // WITH a live gate or writes nothing.
            // (This comment used to say the null meant "the engine was unreachable when the deal was
            // routed" and that arming a gate here was "a repair, not a second committee". Neither was
            // true: the only real case is a pre-engine committee still in flight, and for one that
            // already holds votes a fresh gate IS a second committee.)
            requireNoPreEngineVotes(decision);
            // Nothing is on the local ledger, so arming the gate now drops no vote and lets nobody
            // vote twice — it is the gate today's routing would have armed. Convened outside any
            // transaction; the stage key is pinned on the decision in the SAME short write transaction
            // as the vote's projection (as it used to commit with it), so a vote the engine then
            // refuses leaves the decision exactly as it was.
            CreditInputsDto inputs = upstream.creditInputs(reference);
            stageKey = convene(reference, inputs.jurisdiction(), inputs.segment(),
                    decision.getQuorumRequired(), decision.getRoutedBy(), actor);
        }
        final String gateStage = stageKey;
        final boolean pinStage = decision.getApprovalGateStageKey() == null;
        final CreditDecision admitted = decision;

        ApprovalGateClient.GateView before = gates.gate(reference, stageKey);
        if (before.armed() && before.satisfied()) {
            // Convergence repair (see the method note above): the engine already holds a met quorum
            // while this decision is still PENDING_APPROVAL, so the finalisation — not another vote —
            // is what is missing. Finalise from the engine's own round, and only from it.
            String instanceStatus = before.instanceStatus();
            if (!"ACTIVE".equals(instanceStatus) && !"COMPLETED".equals(instanceStatus)) {
                throw ApiException.conflict("The lifecycle for " + reference + " is " + instanceStatus
                        + " — the committee quorum met on " + stageKey + " cannot finalise a credit"
                        + " decision on a deal that is no longer live; the decision stays PENDING_APPROVAL");
            }
            // This branch never reaches the engine's recordApproval, so the engine's router
            // exclusion does not run here; it is applied locally instead. The round itself is
            // re-validated in admitFinalisation — a satisfied flag is not taken on trust.
            if (decision.getRoutedBy() != null && decision.getRoutedBy().equalsIgnoreCase(actor)) {
                throw ApiException.forbiddenAutonomy("'" + actor + "' routed this deal and cannot"
                        + " also finalise its committee");
            }
            DecisionOutcome finalOutcome = admitFinalisation(reference, admitted, before, outcome, true);
            return txTemplate.execute(status -> finaliseFromGate(reference,
                    currentForWrite(reference, admitted, gateStage, pinStage), before, finalOutcome, outcome, null,
                    actor, true));
        }

        ApprovalGateClient.GateView gate = gates.recordApproval(reference, stageKey, outcome.name(),
                qualifyingRole, req.rationale(), req.conditions(), actor);
        // A quorum-meeting vote's finalisation is ADMITTED before anything local is written (the round is ranked
        // member by member against the directory, the COI gate re-run) — reads, outside any transaction. It used
        // to run after the projection below, inside the one transaction, whose rollback then took the projection
        // with it; a refusal here leaves the same local state: nothing.
        DecisionOutcome finalOutcome = gate.satisfied() ? admitFinalisation(reference, admitted, gate, outcome, false)
                : null;
        CreditDecision result = txTemplate.execute(status -> {
            CreditDecision current = currentForWrite(reference, admitted, gateStage, pinStage);
            CommitteeVote mine = projectAcceptedVote(reference, current, gate, outcome, qualifyingRole, req, actor);
            audit.human(actor, "COMMITTEE_VOTE_CAST", "Application", reference,
                    "%s vote by %s (%s)".formatted(outcome, actor, qualifyingRole),
                    Map.of("outcome", outcome.name(), "voter", actor, "role", qualifyingRole,
                            "gateStageKey", gateStage, "approvals", gate.approvals(),
                            "quorum", gate.quorum()));
            if (!gate.satisfied()) {
                return current;   // quorum not yet met — still PENDING_APPROVAL
            }
            return finaliseFromGate(reference, current, gate, finalOutcome, outcome, mine, actor, false);
        });

        if (!gate.satisfied()) {
            // After the vote's commit, in the notification's own transaction: a notification error can neither
            // fail the vote nor mark its transaction rollback-only.
            try {
                notifications.enqueue(new NotificationService.Enqueue("COMMITTEE_QUORUM_PENDING",
                        "COMMITTEE_QUORUM_PENDING", "Application", reference,
                        "decision:" + result.getId() + ":pending:" + gate.approvals()
                                + "of" + gate.quorum(),
                        null, Map.of("borrower", result.getCounterpartyName(),
                        "approvals", gate.approvals(), "quorum", gate.quorum(), "reference", reference,
                        "authority", result.getRequiredAuthority()), null), actor);
            } catch (Exception e) {
                // never fail the vote on a notification error
            }
        }
        return result;
    }

    /**
     * Inside a committee decide's write transaction: the decision the vote / finalisation was admitted on must
     * still be the deal's LATEST decision, in the same status, on the same gate stage — re-read, not trusted from
     * the admission. A committee decide no longer holds the connection across the engine, so this is where a
     * decision that moved in between is caught: 409, nothing written. (Routes and committee decides share
     * {@link #routeLock}, so in this service only something outside both can move it.)
     */
    private CreditDecision currentForWrite(String reference, CreditDecision admitted, String gateStage,
                                           boolean pinStage) {
        if (!pinStage) {
            return requireStillPending(reference, admitted, gateStage);
        }
        // A pre-engine committee convened by this decide: the row must still carry NO stage key and still hold no
        // local vote (the round requireNoPreEngineVotes admitted), and it is pinned to the gate just convened, in
        // this transaction, together with whatever the vote writes.
        CreditDecision current = requireStillPending(reference, admitted, null);
        if (votes.countByDecisionId(current.getId()) > 0) {
            throw ApiException.conflict("DECISION_MOVED: decision #" + current.getId() + " gained a vote on the local"
                    + " ledger while its committee gate was being convened — nothing was recorded here; re-route the"
                    + " deal to convene the committee in the engine");
        }
        current.setApprovalGateStageKey(gateStage);
        return decisions.save(current);
    }

    private CreditDecision requireStillPending(String reference, CreditDecision admitted, String stageKey) {
        CreditDecision current = decisions.findFirstByApplicationReferenceOrderByCreatedAtDesc(reference).orElse(null);
        if (current == null || !current.getId().equals(admitted.getId())) {
            throw ApiException.conflict("DECISION_MOVED: the credit decision of " + reference + " was re-routed while"
                    + " this committee decide was in flight (decision #" + admitted.getId() + " was admitted; the"
                    + " latest is now " + (current == null ? "none" : "#" + current.getId()) + ") — nothing was"
                    + " recorded here; decide the current decision");
        }
        if ("DECIDED".equals(current.getStatus())) {
            throw ApiException.conflict("This application has already been decided");
        }
        if (!java.util.Objects.equals(current.getStatus(), admitted.getStatus())
                || !java.util.Objects.equals(current.getApprovalGateStageKey(), stageKey)) {
            throw ApiException.conflict("DECISION_MOVED: decision #" + current.getId() + " moved while this committee"
                    + " decide was in flight (it was " + admitted.getStatus() + " on gate " + stageKey + ", it is now "
                    + current.getStatus() + " on gate " + current.getApprovalGateStageKey() + ") — nothing was"
                    + " recorded here; decide again on the current state");
        }
        return current;
    }

    /**
     * A pre-engine committee decision still in flight keeps its round on the LOCAL ledger: those
     * {@code CommitteeVote} rows (no {@code engineApprovalId}) are the only record of the votes cast.
     * Arming an engine gate for it would start that gate at zero — the votes would drop off the
     * sanction record ({@code votes(..)} would switch to the empty engine round) and, because the
     * engine cannot see them, every member who had voted could vote again. Neither is acceptable, and
     * the engine has no governed way to receive votes cast by other principals, so the round is not
     * continued at all: the decision keeps its recorded votes, readable as before, and the deal is
     * re-routed to convene a committee in the engine. Re-routing creates a NEW decision; nothing of
     * this one's round carries over to it, because its votes are keyed to this decision.
     */
    private void requireNoPreEngineVotes(CreditDecision decision) {
        long recorded = votes.countByDecisionId(decision.getId());
        if (recorded > 0) {
            throw ApiException.conflict("Decision #" + decision.getId() + " is a committee round recorded"
                    + " before the committee moved into the workflow engine: it holds " + recorded
                    + " vote(s) on the local ledger that an engine gate cannot see. Arming a gate now would"
                    + " start it at zero, drop those votes off the sanction record and let their members vote"
                    + " again, so this round cannot be continued — its votes stay on this decision's record;"
                    + " re-route the deal to convene the committee in the engine");
        }
    }

    /**
     * Mirror the approval the engine just ACCEPTED into the local read-model, so precedent retrieval
     * can quote committee rationales from one local query instead of one HTTP call per historical
     * decision in the book.
     *
     * <p>Strictly downstream of the engine's decision: it runs only after {@code recordApproval}
     * returned, copies the engine's own row (including its id), and is never read back to decide
     * whether a vote counts, whether the quorum is met, or who may vote.</p>
     *
     * <p>A failure here is NOT swallowed, and that is deliberate. Catching a persistence error inside
     * an active JPA transaction leaves the session rollback-only, so the "harmless" catch would turn
     * into an unexplained failure at commit — worse than the loud one. Losing the local commit is
     * also recoverable by construction: the engine has already accepted the vote, so if this was the
     * quorum-meeting vote the gate reads satisfied while the decision reads PENDING_APPROVAL, which
     * is exactly the state {@link #castCommitteeVote}'s convergence branch finalises on the next
     * call. The residue is a missing precedent quote and — because the engine's row has no column for
     * them — the structured conditions of sanction that vote carried; never a missing vote. The
     * finalisation's audit event names every round approval with no local record, so that residue is
     * on the trail rather than silent.</p>
     *
     * <p>The vote's structured conditions of sanction are recorded HERE, verbatim, because this row
     * is the only place they can live (see {@link CommitteeVote#getConditionsPrecedent()}).</p>
     */
    private CommitteeVote projectAcceptedVote(String reference, CreditDecision decision,
                                              ApprovalGateClient.GateView gate, DecisionOutcome outcome,
                                              String qualifyingRole, DecisionRequest req, String actor) {
        ApprovalDto mine = null;
        for (ApprovalDto a : gate.approvalsOrEmpty()) {
            if (a.approver() != null && a.approver().equalsIgnoreCase(actor)) mine = a;
        }
        CommitteeVote projection = new CommitteeVote();
        projection.setApplicationReference(reference);
        projection.setDecisionId(decision.getId());
        projection.setVoter(actor);
        projection.setVoterRole(qualifyingRole);
        projection.setVoteOutcome(outcome.name());
        projection.setRationale(req.rationale());
        projection.setConditions(req.conditions() == null ? List.of() : req.conditions());
        // Dissent follows the ENGINE's reading of the outcome, not a second opinion formed here.
        // The fallback is only for a round the engine did not echo back; it uses the same two
        // approving outcomes the engine's own enum mapping uses, so the two can never disagree.
        projection.setDissent(mine != null ? !mine.approving()
                : !(outcome == DecisionOutcome.APPROVE || outcome == DecisionOutcome.CONDITIONAL_APPROVE));
        projection.setEngineApprovalId(mine == null ? null : mine.id());
        List<Map<String, Object>> specs = new ArrayList<>();
        if (req.conditionsPrecedent() != null) {
            for (ConditionSpec s : req.conditionsPrecedent()) {
                if (s != null) specs.add(specToMap(s));
            }
        }
        projection.setConditionsPrecedent(specs);
        return votes.save(projection);
    }

    /**
     * Finalise a committee decision from the ENGINE's round, and from nothing else.
     *
     * <p>The outcome, the approving count, the rationale, the free-text conditions and the structured
     * conditions of sanction all come from the gate's recorded round, so this service holds no second
     * opinion about what the committee decided — and the result is the same whether the finalisation
     * runs on the quorum-meeting vote ({@code convergence=false}) or later, from a round whose
     * finalisation was lost ({@code convergence=true}):</p>
     * <ul>
     *   <li>the rationale is the quorum-meeting approval's own (the last approving vote of the round),
     *       which is exactly what the vote path has always recorded — so a convergence no longer
     *       writes a caller's text, or a placeholder, where the committee's rationale belongs;</li>
     *   <li>the structured conditions of sanction are the union of those carried by EVERY approving
     *       vote in the round (they were the closing caller's alone, so an earlier member's
     *       CONDITIONAL_APPROVE could finalise with its conditions in no register at all);</li>
     *   <li>the round's entry stamp is recorded as the DECIDING round, so the sanction record is
     *       read from it later even after a send-back has emptied the stage's current round.</li>
     * </ul>
     *
     * @param requestedOutcome the outcome the caller asked for. On the vote path it is the vote just
     *                         recorded; on the convergence path it was never recorded anywhere, and one
     *                         that is not the round's own outcome (non-approving, or the other approving
     *                         outcome) is refused here rather than overridden.
     * @param closingVote      the local projection of the quorum-meeting vote (vote path only).
     * @param finalOutcome     what the round decided, as {@link #admitFinalisation} established it — every
     *                         refusal of a finalisation runs there, BEFORE this write (and its transaction)
     *                         begins.
     */
    private CreditDecision finaliseFromGate(String reference, CreditDecision decision,
                                            ApprovalGateClient.GateView gate, DecisionOutcome finalOutcome,
                                            DecisionOutcome requestedOutcome,
                                            CommitteeVote closingVote, String actor, boolean convergence) {
        List<ApprovalDto> round = gate.approvalsOrEmpty();
        List<String> aggregated = new ArrayList<>();
        for (ApprovalDto a : round) {
            if (a.conditions() != null) {
                for (String c : a.conditions()) if (!aggregated.contains(c)) aggregated.add(c);
            }
        }
        ApprovalDto quorumMeeting = null;
        for (ApprovalDto a : round) {
            if (a.approving()) quorumMeeting = a;     // id order — the last approving vote closed the round
        }
        RoundConditions sanction = structuredConditionsOfRound(decision, round, closingVote);
        return recordFinalisation(reference, decision, gate, round, finalOutcome, requestedOutcome, aggregated,
                quorumMeeting, sanction, actor, convergence);
    }

    /**
     * EVERY REFUSAL OF A COMMITTEE FINALISATION, before anything is written: the round must honour this decision's
     * routing ({@link #requireRoundHonoursDecision} — each approving member re-ranked against the directory, the
     * COI gate re-run), and on the convergence path the caller's request must be the round's own outcome. Reads
     * only (the engine's round is already in hand), so it runs outside any transaction. Returns what the round
     * decided.
     */
    private DecisionOutcome admitFinalisation(String reference, CreditDecision decision,
                                              ApprovalGateClient.GateView gate, DecisionOutcome requestedOutcome,
                                              boolean convergence) {
        List<ApprovalDto> round = gate.approvalsOrEmpty();
        requireRoundHonoursDecision(reference, decision, gate, round);
        if (convergence && !approves(requestedOutcome)) {
            // The caller is not casting a vote — the round closed before they acted — so a DECLINE or
            // REFER cannot be recorded on it. Turning it into "APPROVE by COMMITTEE" (what this branch
            // used to do, with the dissenter on the trail as the finaliser) would record the opposite of
            // what they asked for. Refuse; an approving request, or the next member's, finalises.
            throw ApiException.conflict("The committee round on " + gate.stageKey() + " already closed at an"
                    + " approving quorum (" + gate.approvals() + " of " + gate.quorum() + ") before this "
                    + requestedOutcome + " was submitted — a " + requestedOutcome + " cannot be cast on a"
                    + " closed round and will not be converted into the committee's approval; the decision"
                    + " stays PENDING_APPROVAL until it is finalised from that round");
        }
        boolean anyConditional = round.stream()
                .anyMatch(a -> a.approving()
                        && DecisionOutcome.CONDITIONAL_APPROVE.name().equals(a.outcome()));
        DecisionOutcome finalOutcome = anyConditional
                ? DecisionOutcome.CONDITIONAL_APPROVE : DecisionOutcome.APPROVE;
        if (convergence && requestedOutcome != finalOutcome) {
            // THE REQUESTED OUTCOME IS RESPECTED OR REFUSED, never silently replaced (R3 convergence major).
            // An approving request used to finalise whatever the round decided: a CONDITIONAL_APPROVE asked
            // for on a round that closed unconditionally came back DECIDED APPROVE, the caller's conditionality
            // gone, and an APPROVE on a conditional round came back CONDITIONAL_APPROVE. The round cannot be
            // re-voted, so the request is refused, naming what the round decided; submitting THAT outcome
            // finalises it from the round (and, as on every convergence, takes nothing else from the request).
            throw ApiException.conflict("CONVERGENCE_OUTCOME_MISMATCH: the committee round on " + gate.stageKey()
                    + " already closed at an approving quorum (" + gate.approvals() + " of " + gate.quorum()
                    + ") as " + finalOutcome + " before this " + requestedOutcome + " was submitted — a closed"
                    + " round is finalised only as what it decided, so this " + requestedOutcome + " will not be"
                    + " converted into the committee's " + finalOutcome + " and nothing is recorded; the decision"
                    + " stays PENDING_APPROVAL. Submit " + finalOutcome + " to finalise it from that round (its"
                    + " rationale and conditions are the round's, not the request's)");
        }
        return finalOutcome;
    }

    /** {@link #finaliseFromGate}'s writes: the decision DECIDED by COMMITTEE, its CPs and its audit trail. */
    private CreditDecision recordFinalisation(String reference, CreditDecision decision,
                                              ApprovalGateClient.GateView gate, List<ApprovalDto> round,
                                              DecisionOutcome finalOutcome, DecisionOutcome requestedOutcome,
                                              List<String> aggregated, ApprovalDto quorumMeeting,
                                              RoundConditions sanction, String actor, boolean convergence) {
        decision.setOutcome(finalOutcome.name());
        decision.setDeciderRole(decision.getRequiredAuthority());
        decision.setDecidedBy("COMMITTEE");
        decision.setDecidedAt(Instant.now());
        decision.setRationale(quorumMeeting == null ? null : quorumMeeting.rationale());
        decision.setConditions(aggregated);
        decision.setDecidingEntryStamp(gate.entryStamp());
        decision.setStatus("DECIDED");
        CreditDecision saved = decisions.save(decision);
        materialiseConditions(reference, finalOutcome, sanction.specs(), convergence ? "system" : actor);

        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("outcome", finalOutcome.name());
        detail.put("approvals", gate.approvals());
        detail.put("quorum", gate.quorum());
        detail.put("authority", decision.getRequiredAuthority());
        detail.put("gateStageKey", gate.stageKey() == null ? "" : gate.stageKey());
        detail.put("decidingEntryStamp", gate.entryStamp());
        detail.put("structuredConditions", sanction.specs().size());
        detail.put("approvalsWithoutLocalRecord", sanction.approvalsWithoutLocalRecord());
        if (convergence) {
            // NOT the caller's human act: the committee's humans acted in the engine (their votes are
            // on its trail, HUMAN), and nothing of the caller's request is applied. The caller is named
            // as the requester so the trail still says who triggered the repair.
            detail.put("convergence", true);
            detail.put("requestedBy", actor);
            detail.put("requestedOutcome", requestedOutcome.name());
            detail.put("callerRequestApplied", false);
            audit.engine("COMMITTEE_QUORUM_MET", "Application", reference,
                    ("%s by committee — finalised from the engine's already-met round (%d approving vote(s),"
                            + " quorum %d; convergence repair requested by %s — the request's rationale and"
                            + " conditions were not applied)%s").formatted(
                            finalOutcome, gate.approvals(), gate.quorum(), actor,
                            sanction.approvalsWithoutLocalRecord().isEmpty() ? ""
                                    : "; approval(s) " + sanction.approvalsWithoutLocalRecord().stream()
                                            .map(id -> "#" + id).collect(java.util.stream.Collectors.joining(", "))
                                    + " have no local record, so any structured conditions of sanction they"
                                    + " carried were not recorded and must be added to the CP register"),
                    detail);
        } else {
            audit.human(actor, "COMMITTEE_QUORUM_MET", "Application", reference,
                    "%s by committee — %d approving vote(s) met quorum %d".formatted(
                            finalOutcome, gate.approvals(), gate.quorum()),
                    detail);
        }
        // The same DECISION_RECORDED event the single-approver path emits, so downstream audit consumers
        // see a uniform finalisation marker — but stamped as what it is (P0-3d). "COMMITTEE" is not a
        // human: the committee's humans acted in the engine, each vote on its own HUMAN trail entry, and
        // this event is the finalisation the quorum produced. It is therefore SYSTEM ('engine') and names
        // every approving member of the deciding round, with the engine approval id of their vote, so the
        // finalisation can be traced to the named humans behind it. decidedBy stays 'COMMITTEE'.
        List<Map<String, Object>> members = new ArrayList<>();
        for (ApprovalDto a : round) {
            if (!a.approving()) continue;
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("approver", a.approver());
            m.put("role", a.approverRole());
            m.put("engineApprovalId", a.id());
            members.add(m);
        }
        Map<String, Object> recorded = new LinkedHashMap<>();
        recorded.put("outcome", finalOutcome.name());
        recorded.put("authority", decision.getRequiredAuthority());
        recorded.put("decidedBy", "COMMITTEE");
        recorded.put("conditions", saved.getConditions());
        recorded.put("amount", decision.getAmount());
        recorded.put("routedExposure", decision.getRoutedExposure());
        recorded.put("approvingMembers", members);
        recorded.put("quorum", gate.quorum());
        recorded.put("roundEntryStamp", gate.entryStamp());
        audit.engine("DECISION_RECORDED", "Application", reference,
                "%s by committee (%s) — %d approving member(s) of quorum %d: %s".formatted(finalOutcome,
                        decision.getRequiredAuthority(), members.size(), gate.quorum(),
                        String.join(", ", members.stream().map(m -> String.valueOf(m.get("approver"))).toList())),
                recorded);
        // In THIS transaction (the committee's finalisation): the DECIDED event and its evidence.
        lifecycleOutbox.enqueueDecided(saved);
        return saved;
    }

    /**
     * The engine's {@code satisfied} flag is a statement about ITS gate, not about this decision's
     * committee. Before a credit decision is finalised from it, the round must be shown to honour
     * the terms THIS decision was routed under, and every approval in it must come from a principal
     * this service would itself have accepted a vote from. Without this, the gate endpoints
     * (reachable directly through the gateway) were a second door: re-arm the gate at a lower
     * quorum or without the proposer's exclusion, vote there with unranked principals, and the next
     * ranked /decide — even a DECLINE — finalised APPROVE "by COMMITTEE".
     */
    private void requireRoundHonoursDecision(String reference, CreditDecision decision,
                                             ApprovalGateClient.GateView gate, List<ApprovalDto> round) {
        String routedBy = decision.getRoutedBy();
        if (gate.quorum() != decision.getQuorumRequired()
                || !java.util.Objects.equals(lower(gate.excludedActor()), lower(routedBy))) {
            throw ApiException.conflict("The engine's approval gate does not carry this decision's committee"
                    + " terms (gate quorum " + gate.quorum() + ", excluded '" + gate.excludedActor()
                    + "'; decision quorum " + decision.getQuorumRequired() + ", routed by '" + routedBy
                    + "') — the gate was re-armed outside the routing, so it cannot finalise the decision");
        }
        // The round is recorded as THE deciding round by its entry stamp, so every approval in it must
        // carry that stamp — a view whose rows came from different entries is not one round.
        Long stamp = gate.entryStamp();
        for (ApprovalDto a : round) {
            if (stamp == null || a.entryStamp() != stamp) {
                throw ApiException.conflict("The engine's approval gate on " + gate.stageKey() + " returned an"
                        + " approval (#" + a.id() + ", entry " + a.entryStamp() + ") outside its current round"
                        + " (entry " + stamp + ") — it cannot finalise the decision from a mixed round");
            }
        }
        int qualifying = 0;
        for (ApprovalDto a : round) {
            if (!a.approving()) continue;
            String who = a.approver();
            if (who == null || who.isBlank() || (routedBy != null && routedBy.equalsIgnoreCase(who))) {
                throw ApiException.forbiddenAutonomy("The committee round holds an approval by '" + who
                        + "', who routed this deal or is unnamed — it cannot finalise the decision");
            }
            requireAuthorityRank(who, decision.getRequiredAuthority());
            if (decision.isRequireCoiAttestation()) {
                coi.assertCleared(reference, who);
            }
            qualifying++;
        }
        if (qualifying < decision.getQuorumRequired()) {
            throw ApiException.conflict("The committee round holds " + qualifying + " qualifying approval(s);"
                    + " this decision requires " + decision.getQuorumRequired());
        }
    }

    private static String lower(String v) {
        return v == null || v.isBlank() ? null : v.toLowerCase(java.util.Locale.ROOT);
    }

    private static boolean approves(DecisionOutcome o) {
        return o == DecisionOutcome.APPROVE || o == DecisionOutcome.CONDITIONAL_APPROVE;
    }

    /** The deciding round's structured conditions of sanction, and the approvals that could not supply theirs. */
    private record RoundConditions(List<ConditionSpec> specs, List<Long> approvalsWithoutLocalRecord) {
    }

    /**
     * The union of the structured conditions of sanction carried by every APPROVING vote of the round
     * (a dissent sanctions nothing, the same rule the single-approver path applies to its one outcome).
     * Each vote's conditions are read from its local projection, matched to the engine row by
     * {@code engineApprovalId} — never by voter name across rounds, because a projection from a round
     * a send-back voided belongs to the same decision and the same voter, and its conditions are not
     * this round's. An approving round entry with no matching projection is reported, not guessed.
     */
    private RoundConditions structuredConditionsOfRound(CreditDecision decision, List<ApprovalDto> round,
                                                        CommitteeVote closingVote) {
        Map<Long, CommitteeVote> byEngineId = new java.util.HashMap<>();
        for (CommitteeVote v : votes.findByDecisionIdOrderByCastAtAsc(decision.getId())) {
            if (v.getEngineApprovalId() != null) byEngineId.putIfAbsent(v.getEngineApprovalId(), v);
        }
        if (closingVote != null && closingVote.getEngineApprovalId() != null) {
            byEngineId.put(closingVote.getEngineApprovalId(), closingVote);
        }
        List<ConditionSpec> specs = new ArrayList<>();
        Set<String> seen = new java.util.HashSet<>();
        List<Long> unrecorded = new ArrayList<>();
        for (ApprovalDto a : round) {
            if (!a.approving()) continue;
            CommitteeVote v = a.id() == null ? null : byEngineId.get(a.id());
            if (v == null && closingVote != null && closingVote.getEngineApprovalId() == null
                    && a.approver() != null && a.approver().equalsIgnoreCase(closingVote.getVoter())) {
                // The vote just accepted INTO THIS ROUND, whose engine id was not echoed back.
                v = closingVote;
            }
            if (v == null) {
                unrecorded.add(a.id());
                continue;
            }
            if (v.getConditionsPrecedent() == null) continue;
            for (Map<String, Object> m : v.getConditionsPrecedent()) {
                if (m == null) continue;
                ConditionSpec s = mapToSpec(m);
                String key = String.valueOf(s.facilityRef()).trim().toUpperCase(java.util.Locale.ROOT) + "|"
                        + String.valueOf(s.code()).trim().toUpperCase(java.util.Locale.ROOT) + "|"
                        + String.valueOf(s.title()).trim();
                if (seen.add(key)) specs.add(s);
            }
        }
        return new RoundConditions(specs, unrecorded);
    }

    private static Map<String, Object> specToMap(ConditionSpec s) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("facilityRef", s.facilityRef());
        m.put("code", s.code());
        m.put("title", s.title());
        m.put("description", s.description());
        m.put("mandatory", s.mandatory());
        return m;
    }

    private static ConditionSpec mapToSpec(Map<String, Object> m) {
        Object mandatory = m.get("mandatory");
        return new ConditionSpec(str(m.get("facilityRef")), str(m.get("code")), str(m.get("title")),
                str(m.get("description")),
                mandatory == null ? null
                        : mandatory instanceof Boolean b ? b : Boolean.valueOf(String.valueOf(mandatory)));
    }

    private static String str(Object o) {
        return o == null ? null : String.valueOf(o);
    }

    /** Reads the optional {@code require_coi_attestation} flag from the DOA_MATRIX pack (default false). */
    private static boolean coiRequired(RulePackDto doaPack) {
        if (doaPack == null || doaPack.payload() == null) return false;
        Object v = doaPack.payload().get("require_coi_attestation");
        return Boolean.TRUE.equals(v) || "true".equalsIgnoreCase(String.valueOf(v));
    }

    private void requireConditionOnConditional(DecisionOutcome outcome, DecisionRequest req) {
        if (outcome != DecisionOutcome.CONDITIONAL_APPROVE) return;
        boolean hasFreeText = req.conditions() != null && !req.conditions().isEmpty();
        boolean hasStructured = req.conditionsPrecedent() != null && !req.conditionsPrecedent().isEmpty();
        if (!hasFreeText && !hasStructured) {
            throw ApiException.badRequest("Conditional approval requires at least one condition");
        }
    }

    /**
     * Materialises the decision's structured conditions of sanction into the CP register when the
     * outcome approves (fully or conditionally). Inert unless conditions are supplied, so every
     * existing caller is unaffected. The single-approver path passes its request's conditions; a
     * committee passes its deciding round's (see {@link #structuredConditionsOfRound}).
     */
    private void materialiseConditions(String reference, DecisionOutcome outcome, List<ConditionSpec> specs,
                                       String actor) {
        if (approves(outcome) && specs != null && !specs.isEmpty()) {
            conditionsPrecedent.materializeFromDecision(reference, specs, actor);
        }
    }

    /**
     * One committee vote as the Committee Room reads it. The JSON field names are the shipped
     * contract ({@code voter} / {@code voterRole} / {@code voteOutcome} / {@code dissent} /
     * {@code castAt}); {@code source} says WHICH store the row came from, so engine-held and
     * pre-R3 locally-held rounds are never silently merged into one undifferentiated list.
     * {@code roundEntryStamp} (additive) names the engine round an ENGINE row belongs to — the
     * deciding round for a decided decision — and is null for a local row.
     */
    public record CommitteeVoteView(Long id, String applicationReference, Long decisionId, String voter,
                                    String voterRole, String voteOutcome, String rationale,
                                    List<String> conditions, boolean dissent, String castAt,
                                    String source, Long roundEntryStamp) {
    }

    /**
     * The votes on the latest decision. For a committee tier they are READ BACK FROM THE ENGINE —
     * this service no longer keeps a parallel ledger, so there is no second copy to drift. An
     * unreachable engine therefore surfaces as a 502 from {@link ApprovalGateClient} rather than as
     * an empty list, because "no votes cast" and "the vote store could not be read" must not look
     * alike on a sanction record.
     *
     * <p><b>Which round.</b> A DECIDED committee decision's votes are the round that decided it, read
     * from the engine's append-only history filtered to {@link CreditDecision#getDecidingEntryStamp()}.
     * They used to be read from the gate's CURRENT round, which is scoped to the stage's present
     * entry: a send-back to or past the approval stage after the decision re-enters the stage with a
     * fresh, empty round, and the sanction record of a decision "by COMMITTEE" then read as no votes
     * at all. A decision still in flight reads the current round — that is the round it is being
     * voted in. A committee decision finalised before the deciding stamp was recorded (null) keeps the
     * old reading, because nothing truthful says which round decided it.</p>
     */
    @Transactional(readOnly = true)
    public List<CommitteeVoteView> votes(String reference) {
        CreditDecision d = latest(reference);
        List<CommitteeVoteView> out = new ArrayList<>();
        if (d.getApprovalGateStageKey() != null) {
            // Gated decision -> the ENGINE is the system of record. The local committee_votes rows
            // for this decision are a read-model of exactly these approvals, so they are deliberately
            // NOT merged in here: emitting both would double every vote in the Committee Room.
            for (ApprovalDto a : roundOf(reference, d)) {
                out.add(new CommitteeVoteView(a.id(), reference, d.getId(), a.approver(),
                        a.approverRole(), a.outcome(), a.rationale(), a.conditions(),
                        !a.approving(), a.castAt(), "ENGINE", a.entryStamp()));
            }
            return out;
        }
        // No gate -> either a single-approver tier (no votes at all) or a committee decision taken
        // BEFORE the gate moved into the engine, whose local rows ARE its only record.
        for (CommitteeVote v : votes.findByDecisionIdOrderByCastAtAsc(d.getId())) {
            out.add(new CommitteeVoteView(v.getId(), v.getApplicationReference(), v.getDecisionId(),
                    v.getVoter(), v.getVoterRole(), v.getVoteOutcome(), v.getRationale(),
                    v.getConditions(), v.isDissent(),
                    v.getCastAt() == null ? null : v.getCastAt().toString(), "LOCAL_PRE_ENGINE", null));
        }
        return out;
    }

    /** The engine round a gated decision's sanction record is: its deciding round, else the current one. */
    private List<ApprovalDto> roundOf(String reference, CreditDecision d) {
        String stageKey = d.getApprovalGateStageKey();
        Long stamp = d.getDecidingEntryStamp();
        if (stamp == null) {
            return gates.gate(reference, stageKey).approvalsOrEmpty();
        }
        List<ApprovalDto> round = new ArrayList<>();
        for (ApprovalDto a : gates.history(reference, stageKey)) {
            if (a.entryStamp() == stamp) round.add(a);
        }
        if (round.isEmpty()) {
            // Finalisation requires at least a quorum of qualifying approvals in this round, so an
            // empty deciding round means the engine's ledger no longer holds what decided the
            // decision. Saying so beats an empty list, which a reader would take for "no votes cast".
            throw ApiException.conflict("Decision #" + d.getId() + " was decided by the committee round entered"
                    + " at " + stamp + " on " + stageKey + ", but the workflow engine's approval history holds"
                    + " no approval for that round — the sanction record cannot be read back");
        }
        return round;
    }

    /**
     * Resolve the decider's authority from the ACTOR_ROLE master (never the request body):
     * the actor must hold a role whose {@link Authorities#rank} is at least the routed
     * requirement. Returns the highest-ranked qualifying role (recorded as the decider role).
     * A cold-start directory outage fails open with the required authority, matching the
     * ActorDirectory / FacilityAmendmentService posture; an actor absent from a HEALTHY
     * directory resolves to no roles and is denied.
     */
    /**
     * H.4: the role by which {@code actor} holds at least {@code requiredAuthority} (decide's own rank rule), for an
     * override checked BEFORE anything is written. Unlike decide, a directory that cannot answer is refused (502): an
     * override reverses a signed policy's decision and is never admitted on an unverified authority.
     */
    public String qualifyingAuthority(String actor, String requiredAuthority) {
        if (actor != null && !actor.isBlank() && roles.rolesFor(actor) == null) {
            throw new ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY, "The actor directory cannot be"
                    + " read, so the authority of '" + actor + "' cannot be verified; nothing was recorded");
        }
        return requireAuthorityRank(actor, requiredAuthority);
    }

    private String requireAuthorityRank(String actor, String requiredAuthority) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy("A named human actor is required to decide");
        }
        // An unknown REQUIRED authority ranks -1, which every role satisfies: never rank against one (this
        // also covers the committee path's re-rank of every round approval, requireRoundHonoursDecision).
        if (!Authorities.isKnown(requiredAuthority)) {
            throw ApiException.conflict("UNKNOWN_AUTHORITY: '" + requiredAuthority + "' is not an authority of the"
                    + " delegated-authority ladder (" + HumanText.sorted(Authorities.known()) + ") — no role can be"
                    + " ranked against it, so '" + actor + "' cannot be shown to hold it");
        }
        int required = Authorities.rank(requiredAuthority);
        Set<String> actorRoles = roles.rolesFor(actor);
        if (actorRoles == null) return requiredAuthority;   // directory outage — fail open (ActorDirectory logs WARN)
        // P0-3c: credit authority is a PERSON's. A SERVICE principal (system.* / engine.* or a declared
        // service) or an AI_AGENT holder is refused whatever authority roles it also carries.
        com.helix.common.actor.PrincipalKind kind = roles.principalKind(actor);
        if (kind != null && !kind.isHuman()) {
            throw ApiException.forbiddenAutonomy("Credit authority is a named human's: '" + actor + "' is a"
                    + " non-human principal (" + kind + " — ACTOR_ROLE principal kind / AI_AGENT role / system name rule), so it"
                    + " cannot decide a credit decision whatever roles it holds (" + HumanText.sorted(actorRoles) + ")");
        }
        return actorRoles.stream()
                .filter(r -> Authorities.rank(r) >= required)
                .max(Comparator.comparingInt(Authorities::rank))
                .orElseThrow(() -> ApiException.forbiddenAutonomy(
                        "This deal requires " + requiredAuthority + " authority — actor '" + actor
                        + "' holds " + HumanText.sorted(actorRoles) + " (insufficient rank); the request-body role is not trusted"));
    }

    /**
     * Committee-note draft, grounded in and citing the deal facts (PRD §8, US-8.3).
     *
     * <h2>Attribution</h2>
     * <p>The note is assembled HERE, by the formatted template below, from figures already on the
     * {@link CreditDecision} row. {@code DecisionService} injects no model client at all (nothing
     * from {@code com.helix.common.llm}) and makes no model call on this path under ANY
     * configuration, so the header must not say
     * "AI-generated": a credit committee would be handed a document declaring itself model-written
     * by a service that cannot call a model. That is the same false attribution as an
     * {@code audit.ai} stamp on a no-model run, on the surface a committee actually reads — and it
     * contradicted the note's own closing line. There is no {@code llmDrafted} flag to follow here
     * because there is nothing that could set one; the claim is simply dropped, not made
     * conditional.</p>
     */
    @Transactional(readOnly = true)
    public Map<String, String> committeeNote(String reference) {
        CreditDecision d = latest(reference);
        String note = ("""
                CREDIT COMMITTEE NOTE (DRAFT · SYSTEM-ASSEMBLED, no model call — requires human edit and sign-off)
                Application: %s   Borrower: %s
                Facility: %.0f %s   Segment: %s   Final grade: %s
                RAROC: %.1f%%%s
                Routing: requires %s under the delegated-authority matrix.
                Deviations: %s
                Recommendation: subject to committee judgement. This draft cites only platform figures;
                no model was called to produce it and no fact or number in it was generated by one.
                """).formatted(
                d.getApplicationReference(), d.getCounterpartyName(), d.getAmount(), d.getCurrency(),
                d.getSegment(), d.getFinalGrade(), d.getRaroc() * 100,
                d.isBelowHurdle() ? " (BELOW HURDLE)" : "",
                d.getRequiredAuthority(),
                d.getDeviations() == null || d.getDeviations().isEmpty() ? "none" : String.join("; ", d.getDeviations()));
        return Map.of("draft", note);
    }

    @Transactional(readOnly = true)
    public CreditDecision latest(String reference) {
        return decisions.findFirstByApplicationReferenceOrderByCreatedAtDesc(reference)
                .orElseThrow(() -> ApiException.notFound("No decision routed for " + reference));
    }

    @Transactional(readOnly = true)
    public List<CreditDecision> history(String reference) {
        return decisions.findByApplicationReferenceOrderByCreatedAtDesc(reference);
    }

    /** Book-wide queue of credit decisions still awaiting an approver / committee quorum (read-only). */
    @Transactional(readOnly = true)
    public List<CreditDecision> pending() {
        return decisions.findByStatusOrderByCreatedAtDesc("PENDING_APPROVAL");
    }

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private ShariaReviewService shariaReviews;
    @org.springframework.beans.factory.annotation.Autowired(required = false) private DoaOrgPlacement orgPlacement;

    /**
     * Theme T: the Sharia gate, inside {@link #readRoute} so it stops every route (automated, human, an H.4 override /
     * appeal) before anything is written. No Islamic facility type returns at once: nothing read, nothing added, routing
     * byte-identical. An Islamic deal routes only once the board APPROVED on the accepted price of record and the
     * facilities routing just read (409 SHARIA_APPROVAL_REQUIRED / SHARIA_REJECTED / SHARIA_REVIEW_STALE /
     * ISLAMIC_DEAL_MIXED; 502 when the engine's round cannot be read); then {@code routingBasis.sharia} records it.
     */
    private void shariaGate(String reference, RiskSummaryDto risk, RoutedExposure exposure,
                            com.helix.common.policy.DealSelector.Facts dealFacts) {
        if (shariaReviews == null) {
            // Never wired in a shipped build; if it were absent, an Islamic deal is refused rather than routed unreviewed.
            if (com.helix.common.facility.IslamicContract.composition(null, dealFacts.facilityTypes())
                    != com.helix.common.facility.IslamicContract.Composition.NONE) {
                throw ApiException.conflict("SHARIA_APPROVAL_REQUIRED: cannot route " + reference
                        + " — the Sharia review service is not available, so an Islamic deal is not routed");
            }
            return;
        }
        Map<String, Object> block = shariaReviews.routeGate(reference, dealFacts.facilityTypes(),
                risk == null ? null : risk.pricing(), exposure.envelope());
        if (block != null) exposure.basis().put("sharia", block);
    }

    private DecisionOutcome parseOutcome(String value) {
        try {
            return DecisionOutcome.valueOf(value.toUpperCase());
        } catch (IllegalArgumentException e) {
            throw ApiException.badRequest("Unknown outcome: " + value);
        }
    }

    /**
     * H.7: the request {@link #routeAutomatedOnly} is serving (set only for its call of {@link #routeUnlocked}). With
     * it set, a route stops right after the automated lane: an automated decision is returned, and a REFER returns null
     * with nothing past the lane written — no credit decision, approval-queue item, committee, workflow or lifecycle.
     */
    private static final ThreadLocal<AutomatedOnlyCall> AUTOMATED_ONLY = new ThreadLocal<>();

    /** The call {@link #AUTOMATED_ONLY} marks; the route states on it which evaluation its automated lane used. */
    private static final class AutomatedOnlyCall {
        AutoDecisionService.Evaluated evaluated;
    }

    /**
     * H.7: a channel's instant decision — ONLY the automated lane, under the route lock exactly as {@link #initiate}
     * takes it. Every refusal of the route's reads applies unchanged and the automated lane runs unchanged; a REFER
     * returns null and routes nothing (the RM of record routes the deal as a person: the router of record is the SoD
     * exclusion, so a channel never routes). SHADOW records no shadow row here (it is recorded on the person's route).
     * An AUTOMATED result is considered for QA after the lock is released, as {@link #initiate} does — unless the lane
     * handed back a decision that was already of record ({@link AutomatedOnly#existing}), which was considered when made.
     */
    public AutomatedOnly routeAutomatedOnly(String reference, String principal) {
        com.helix.common.db.ClusterLock.Held held;
        try {
            held = clusterLock.acquire(routeLock, java.time.Duration.ofSeconds(ROUTE_LOCK_WAIT_SECONDS));
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw ApiException.conflict("ROUTING_BUSY: the instant decision of " + reference + " was interrupted while"
                    + " waiting for another credit-decision route to finish; nothing was routed");
        }
        if (held == null) {
            throw ApiException.conflict("ROUTING_BUSY: another credit-decision route has been in progress for over "
                    + ROUTE_LOCK_WAIT_SECONDS + "s; " + reference + " was not routed");
        }
        CreditDecision routed;
        boolean existing;
        AutomatedOnlyCall call = new AutomatedOnlyCall();
        try {
            // Read under the lock: every write of a credit decision (a route, the automated lane) holds it, so a
            // decision the lane hands back is a NEW one exactly when it is not among these.
            java.util.Set<Long> before = new java.util.HashSet<>();
            for (CreditDecision d : decisions.findByApplicationReferenceOrderByCreatedAtDesc(reference)) {
                before.add(d.getId());
            }
            AUTOMATED_ONLY.set(call);
            routed = routeUnlocked(reference, principal, null);
            existing = routed != null && before.contains(routed.getId());
        } finally {
            AUTOMATED_ONLY.remove();
            held.close();
        }
        if (autoDecisionQa != null && routed != null && !existing
                && "AUTOMATED".equals(String.valueOf(routed.getDecisionMode()))) {
            autoDecisionQa.consider(routed);
        }
        return new AutomatedOnly(routed, existing, routed == null ? call.evaluated : null);
    }

    /**
     * H.7: what {@link #routeAutomatedOnly} answers — the automated decision (null on REFER: nothing was routed),
     * whether that decision was already of record before the call (the lane handed back an existing one, e.g. the same
     * facts under the same pack: a repeat, never a new decision), and on a REFER the evaluation the lane itself used
     * ({@code evaluated}: its pack, mode and REFER row; null when the lane read no pack) — review fix a-r2-5.
     */
    public record AutomatedOnly(CreditDecision decision, boolean existing, AutoDecisionService.Evaluated evaluated) {
    }
}
