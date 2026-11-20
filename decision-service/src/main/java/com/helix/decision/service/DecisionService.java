package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.model.Enums.DecisionOutcome;
import com.helix.common.notify.NotificationService;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.web.ApiException;
import com.helix.decision.client.ApprovalGateClient;
import com.helix.decision.client.ApprovalGateClient.ApprovalDto;
import com.helix.decision.client.LimitClient;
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
import org.springframework.transaction.annotation.Transactional;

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
    /** limit-service's FX table — the rate a cross-currency facility is converted at for DoA routing. */
    private final LimitClient limits;

    public DecisionService(CreditDecisionRepository decisions, UpstreamClient upstream,
                           DoaRouter router, ActorDirectory roles, AuditService audit,
                           ConditionPrecedentService conditionsPrecedent, CommitteeVoteRepository votes,
                           NotificationService notifications, CoiService coi,
                           ApprovalGateClient gates, LimitClient limits) {
        this.limits = limits;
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

    @Transactional
    public CreditDecision initiate(String reference, String actor) {
        refuseRerouteOverLiveRound(reference);
        CreditInputsDto inputs = upstream.creditInputs(reference);
        RiskSummaryDto risk = upstream.riskSummary(reference);
        if (risk.rating() == null) {
            throw ApiException.conflict("Cannot route for approval: no rating exists yet");
        }
        if (!risk.rating().confirmed()) {
            throw ApiException.conflict("Cannot route for approval: rating is not yet approver-confirmed");
        }

        List<String> deviations = new ArrayList<>();
        if (risk.pricing() != null && risk.pricing().belowHurdle()) {
            deviations.add("Below RAROC hurdle (%.1f%% vs %.1f%%)".formatted(
                    risk.pricing().raroc() * 100, risk.pricing().hurdleRaroc() * 100));
        }
        if (risk.rating().overridden()) {
            deviations.add("Rating overridden (%s -> %s)".formatted(
                    risk.rating().modelGrade(), risk.rating().finalGrade()));
        }
        if (risk.rating().escalated()) {
            deviations.add("Rating override required escalation");
        }

        // DoA ON THE DEAL TOTAL (5.5-3(a)). Resolved — envelope read and every FX quote — BEFORE any row
        // is written, so an unreadable envelope (502) or an unconvertible facility (409) leaves nothing.
        RoutedExposure exposure = routedExposure(reference, inputs);

        RulePackDto doaPack = upstream.doaMatrix(inputs.jurisdiction());
        DoaRouter.Routing routed = router.route(exposure.amount(), risk.rating().finalGrade(),
                !deviations.isEmpty(), doaPack);
        // COMMITTEE-CLASS INVARIANT (P0-3a): a committee authority is decided by a committee, whatever
        // the pack's level flags declare. Credit-decision routing only — route() is unchanged for its
        // other callers.
        DoaRouter.Routing routing = router.enforceCommitteeClass(routed, doaPack.payload());
        boolean committeeClassEnforced = routing.committee() != routed.committee()
                || routing.quorum() != routed.quorum();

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
        CreditDecision saved = decisions.save(decision);

        // COMMITTEE TIERS ARE CONVENED IN THE ENGINE. The quorum ladder is no longer a second
        // approval state machine in this service: workflow-service's WorkflowEngine arms a
        // multi-actor approval gate on the lifecycle's approval stage, with this router as the SoD
        // exclusion. From here the committee IS a stage, so block / unblock / send-back / withdraw
        // and the SLA sweep apply to it with no committee-specific code.
        //
        // This is FAIL-LOUD on purpose (ApprovalGateClient): a committee whose gate could not be
        // armed must not be left "PENDING_APPROVAL" with nowhere to vote. The rollback of this
        // transaction takes the CreditDecision row with it, so route() either produces a routed deal
        // WITH a live gate or produces nothing. A single-approver tier opens no gate at all and is
        // byte-identical to before.
        if (routing.committee()) {
            saved.setApprovalGateStageKey(
                    convene(reference, inputs.jurisdiction(), inputs.segment(),
                            saved.getQuorumRequired(), actor, actor));
            saved = decisions.save(saved);
        }

        Map<String, Object> routedDetail = new LinkedHashMap<>();
        routedDetail.put("requiredAuthority", routing.requiredAuthority());
        routedDetail.put("ruleApplied", routing.ruleApplied());
        routedDetail.put("deviations", deviations);
        routedDetail.put("committeeMode", routing.committee());
        routedDetail.put("quorumRequired", saved.getQuorumRequired());
        routedDetail.put("decisionMode", saved.getDecisionMode());
        routedDetail.put("committeeClassEnforced", committeeClassEnforced);
        routedDetail.put("routedExposure", exposure.amount());
        routedDetail.put("requestedAmount", inputs.requestedAmount());
        routedDetail.put("currency", inputs.currency());
        routedDetail.put("basis", exposure.basis().get("basis"));
        routedDetail.put("doaPackCode", doaPack.code());
        routedDetail.put("doaPackVersion", doaPack.version());
        audit.engine("APPROVAL_ROUTED", "Application", reference,
                "Routed to %s%s (%s) on %s %.2f %s%s".formatted(routing.requiredAuthority(),
                        routing.committeeLabel() == null ? "" : " · " + routing.committeeLabel(),
                        routing.ruleApplied(), exposure.basis().get("basis"), exposure.amount(),
                        inputs.currency() == null ? "" : inputs.currency(),
                        routing.committee() ? " — COMMITTEE, quorum " + saved.getQuorumRequired()
                                + (committeeClassEnforced ? " (committee-class authority)" : "") : ""),
                routedDetail);
        return saved;
    }

    /** {@link CreditDecision#getDecisionMode()} values. */
    static final String MODE_COMMITTEE = "COMMITTEE";
    static final String MODE_SINGLE_SIGNATORY = "SINGLE_SIGNATORY";

    static final String BASIS_SUM = "SUM_OF_MAIN_LINE_FACILITIES";
    static final String BASIS_SINGLE = "REQUESTED_AMOUNT_SINGLE_FACILITY";
    static final String FX_SOURCE = "limit-service /api/limits/eod/fx";

    /** The exposure the DoA matrix is evaluated on, and the evidence of how it was formed. */
    record RoutedExposure(double amount, Map<String, Object> basis) {
    }

    /**
     * DoA ON THE DEAL TOTAL (5.5-3(a), REVIEW-ASSESSMENT (i)#4). Routing on {@code requestedAmount} — the
     * application's primary amount — let a multi-facility deal route below its tier.
     *
     * <ul>
     *   <li><b>At most one proposed facility</b>: {@link #BASIS_SINGLE}, the requested amount, so every
     *       single-facility route is byte-identical to before.</li>
     *   <li><b>Two or more</b>: {@link #BASIS_SUM}, the sum of {@code ProposedFacility.amount}. Sublimits and
     *       interchangeable groups are carved INSIDE their parent facility, so each counts once — at its
     *       parent's cap — and is never added.</li>
     *   <li>A facility in another currency is converted into the deal currency at limit-service's rate
     *       table, the platform's FX source of truth, and the rate is cited per facility. A currency the
     *       table cannot convert is a 409 naming the facility and the currency — never an assumed 1.0.</li>
     * </ul>
     *
     * <p>The envelope is read STRICTLY ({@link UpstreamClient#envelope}, 502 on any failure). The lenient
     * {@code envelopeOrNull} would let an origination blip route a multi-facility deal on its primary
     * amount and persist {@link #BASIS_SINGLE} as if it were the basis of record — a fallback presented
     * as evidence. "The envelope was read and lists at most one facility" and "the envelope could not be
     * read" are therefore different outcomes: the first routes, the second refuses.</p>
     *
     * <p>The rate table is read once per distinct foreign currency on the deal (one read for the usual
     * single foreign line). Each facility's converted amount uses the same arithmetic as
     * {@link LimitClient#fxQuote} — {@code round(amount × rate(from) / rate(to), 2)}.</p>
     */
    private RoutedExposure routedExposure(String reference, CreditInputsDto inputs) {
        String dealCcy = inputs.currency() == null ? null : inputs.currency().trim().toUpperCase(java.util.Locale.ROOT);
        UpstreamClient.DealEnvelopeDto env = upstream.envelope(reference);
        if (env == null) {
            throw new ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                    "origination-service returned no deal envelope for " + reference
                            + " — the routed exposure cannot be established, so the deal is not routed");
        }
        List<UpstreamClient.FacilityViewDto> facilities = env.facilities() == null ? List.of() : env.facilities();

        Map<String, Object> basis = new LinkedHashMap<>();
        List<Map<String, Object>> lines = new ArrayList<>();
        basis.put("currency", dealCcy);
        basis.put("requestedAmount", inputs.requestedAmount());
        basis.put("facilityCount", facilities.size());

        if (facilities.size() <= 1) {
            for (UpstreamClient.FacilityViewDto f : facilities) {
                Map<String, Object> e = facilityEntry(f);
                e.put("fxRate", null);
                e.put("convertedAmount", null);
                e.put("counted", false);
                lines.add(e);
            }
            basis.put("basis", BASIS_SINGLE);
            basis.put("fxSource", null);
            basis.put("note", "At most one proposed facility: the DoA matrix is evaluated on the requested amount.");
            basis.put("facilities", lines);
            basis.put("routedExposure", inputs.requestedAmount());
            return new RoutedExposure(inputs.requestedAmount(), basis);
        }

        if (dealCcy == null || dealCcy.isBlank()) {
            throw ApiException.conflict("Cannot route " + reference + ": the application carries no currency, so its "
                    + facilities.size() + " facilities cannot be summed into one routed exposure");
        }
        Map<String, Double> rateByCcy = new LinkedHashMap<>();
        double total = 0.0;
        boolean converted = false;
        for (UpstreamClient.FacilityViewDto f : facilities) {
            String ccy = f.currency() == null ? null : f.currency().trim().toUpperCase(java.util.Locale.ROOT);
            if (ccy == null || ccy.isBlank()) {
                throw ApiException.conflict("Cannot route " + reference + ": facility " + f.reference()
                        + " carries no currency, so it cannot be converted into " + dealCcy
                        + " — routing refused rather than assuming a rate");
            }
            double rate;
            double amountInDealCcy;
            if (ccy.equals(dealCcy)) {
                rate = 1.0;
                amountInDealCcy = f.amount();
            } else {
                Double r = rateByCcy.get(ccy);
                if (r == null) {
                    r = quoteRate(reference, f, ccy, dealCcy);
                    rateByCcy.put(ccy, r);
                }
                rate = r;
                amountInDealCcy = Math.round(f.amount() * rate * 100.0) / 100.0;
                converted = true;
            }
            Map<String, Object> e = facilityEntry(f);
            e.put("fxRate", rate);
            e.put("convertedAmount", amountInDealCcy);
            e.put("counted", true);
            lines.add(e);
            total += amountInDealCcy;
        }
        basis.put("basis", BASIS_SUM);
        basis.put("fxSource", converted ? FX_SOURCE : null);
        basis.put("note", "Sum of the main-line proposed facilities in " + dealCcy + ". Sublimits and interchangeable"
                + " groups are carved inside their parent facility and are not added.");
        basis.put("facilities", lines);
        basis.put("routedExposure", total);
        return new RoutedExposure(total, basis);
    }

    private static Map<String, Object> facilityEntry(UpstreamClient.FacilityViewDto f) {
        Map<String, Object> e = new LinkedHashMap<>();
        e.put("reference", f.reference());
        e.put("ordinal", f.ordinal());
        e.put("primary", f.primary());
        e.put("facilityType", f.facilityType());
        e.put("amount", f.amount());
        e.put("currency", f.currency());
        return e;
    }

    /**
     * The rate converting one unit of {@code ccy} into {@code dealCcy}, from limit-service's table.
     * {@link LimitClient#fxQuote} answers 409 when the table is unreachable or empty and 400 when a leg
     * is missing from it; for routing BOTH are a refusal to route this deal on these facts, so both
     * surface as a 409 naming the facility and the currency. Nothing has been saved at this point.
     */
    private double quoteRate(String reference, UpstreamClient.FacilityViewDto f, String ccy, String dealCcy) {
        try {
            return limits.fxQuote(ccy, dealCcy, 1.0).rate();
        } catch (ApiException e) {
            String why = e.getStatus() == org.springframework.http.HttpStatus.BAD_REQUEST
                    ? "has no rate for " + ccy + " (or " + dealCcy + ")"
                    : "could not be read (" + e.getMessage() + ")";
            throw ApiException.conflict("Cannot route " + reference + ": facility " + f.reference() + " is in "
                    + ccy + " and limit-service's FX table (" + FX_SOURCE + ") " + why + " — the deal total cannot"
                    + " be converted into " + dealCcy + ", so routing is refused rather than assuming a rate");
        }
    }

    /**
     * The governed Stage-4 DoP / committee ladder for a jurisdiction (config-as-data view): the active
     * quantum×grade tiers (with their named committee + composition), the full PSB committee ladder
     * reference, the cross-cutting escalation matrix and the three lines of defence — all read straight
     * from the DOA_MATRIX pack. Read-only; drives the governance view of "who sanctions what".
     */
    @Transactional(readOnly = true)
    public Map<String, Object> doaLadder(String jurisdiction) {
        RulePackDto doa = upstream.doaMatrix(jurisdiction);
        Map<String, Object> payload = doa == null ? Map.of() : doa.payload();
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
        return out;
    }

    @Transactional
    public CreditDecision decide(String reference, DecisionRequest req, String actor) {
        CreditDecision decision = latest(reference);
        if ("DECIDED".equals(decision.getStatus())) {
            throw ApiException.conflict("This application has already been decided");
        }
        DecisionOutcome outcome = parseOutcome(req.outcome());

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

        // Committee tiers (flagged in the DOA_MATRIX pack) require a quorum of distinct votes;
        // a single-authority tier keeps the original one-approver path (behaviour-preserving).
        if (decision.isCommitteeMode()) {
            return castCommitteeVote(reference, decision, req, outcome, qualifyingRole, actor);
        }

        decision.setOutcome(outcome.name());
        decision.setDeciderRole(qualifyingRole);
        decision.setDecidedBy(actor);
        decision.setDecidedAt(Instant.now());
        decision.setRationale(req.rationale());
        decision.setConditions(req.conditions() == null ? List.of() : req.conditions());
        decision.setDissent(req.dissent());
        decision.setStatus("DECIDED");
        CreditDecision saved = decisions.save(decision);
        materialiseConditions(reference, outcome, req.conditionsPrecedent(), actor);

        audit.human(actor, "DECISION_RECORDED", "Application", reference,
                "%s by %s (%s; claimed %s)".formatted(outcome, actor, qualifyingRole, req.role()),
                Map.of("outcome", outcome.name(), "authority", qualifyingRole,
                        "claimedRole", req.role() == null ? "" : req.role(),
                        "conditions", saved.getConditions(), "amount", decision.getAmount()));
        return saved;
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
    private void refuseRerouteOverLiveRound(String reference) {
        CreditDecision prior = decisions.findFirstByApplicationReferenceOrderByCreatedAtDesc(reference)
                .orElse(null);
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
     * request is REFUSED rather than turned into the committee's approval; and the outcome, the
     * rationale, the free-text conditions and the structured conditions of sanction all come from the
     * engine's round, exactly as the lost finalisation would have recorded them. It is stamped as a
     * SYSTEM convergence naming the caller as the requester, never as the caller's human act.</p>
     */
    private CreditDecision castCommitteeVote(String reference, CreditDecision decision, DecisionRequest req,
                                             DecisionOutcome outcome, String qualifyingRole, String actor) {
        String stageKey = decision.getApprovalGateStageKey();
        if (stageKey == null) {
            // A committee decision with no gate stage key was routed BEFORE the committee's state
            // moved into the engine. Today's routing cannot produce one: initiate() is @Transactional
            // and fail-loud, so it returns a routed committee deal WITH a live gate or rolls back.
            // (This comment used to say the null meant "the engine was unreachable when the deal was
            // routed" and that arming a gate here was "a repair, not a second committee". Neither was
            // true: the only real case is a pre-engine committee still in flight, and for one that
            // already holds votes a fresh gate IS a second committee.)
            requireNoPreEngineVotes(decision);
            // Nothing is on the local ledger, so arming the gate now drops no vote and lets nobody
            // vote twice — it is the gate today's routing would have armed.
            CreditInputsDto inputs = upstream.creditInputs(reference);
            stageKey = convene(reference, inputs.jurisdiction(), inputs.segment(),
                    decision.getQuorumRequired(), decision.getRoutedBy(), actor);
            decision.setApprovalGateStageKey(stageKey);
            decisions.save(decision);
        }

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
            // re-validated in finaliseFromGate — a satisfied flag is not taken on trust.
            if (decision.getRoutedBy() != null && decision.getRoutedBy().equalsIgnoreCase(actor)) {
                throw ApiException.forbiddenAutonomy("'" + actor + "' routed this deal and cannot"
                        + " also finalise its committee");
            }
            return finaliseFromGate(reference, decision, before, outcome, null, actor, true);
        }

        ApprovalGateClient.GateView gate = gates.recordApproval(reference, stageKey, outcome.name(),
                qualifyingRole, req.rationale(), req.conditions(), actor);
        CommitteeVote mine = projectAcceptedVote(reference, decision, gate, outcome, qualifyingRole, req, actor);
        audit.human(actor, "COMMITTEE_VOTE_CAST", "Application", reference,
                "%s vote by %s (%s)".formatted(outcome, actor, qualifyingRole),
                Map.of("outcome", outcome.name(), "voter", actor, "role", qualifyingRole,
                        "gateStageKey", stageKey, "approvals", gate.approvals(),
                        "quorum", gate.quorum()));

        if (!gate.satisfied()) {
            try {
                notifications.enqueue(new NotificationService.Enqueue("COMMITTEE_QUORUM_PENDING",
                        "COMMITTEE_QUORUM_PENDING", "Application", reference,
                        "decision:" + decision.getId() + ":pending:" + gate.approvals()
                                + "of" + gate.quorum(),
                        null, Map.of("borrower", decision.getCounterpartyName(),
                        "approvals", gate.approvals(), "quorum", gate.quorum(), "reference", reference,
                        "authority", decision.getRequiredAuthority()), null), actor);
            } catch (Exception e) {
                // never fail the vote on a notification error
            }
            return decision;   // quorum not yet met — still PENDING_APPROVAL
        }
        return finaliseFromGate(reference, decision, gate, outcome, mine, actor, false);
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
     *                         recorded; on the convergence path it was never recorded anywhere, and a
     *                         non-approving one is refused here rather than overridden.
     * @param closingVote      the local projection of the quorum-meeting vote (vote path only).
     */
    private CreditDecision finaliseFromGate(String reference, CreditDecision decision,
                                            ApprovalGateClient.GateView gate, DecisionOutcome requestedOutcome,
                                            CommitteeVote closingVote, String actor, boolean convergence) {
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
                                    : "; approval(s) " + sanction.approvalsWithoutLocalRecord()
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
    private String requireAuthorityRank(String actor, String requiredAuthority) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy("A named human actor is required to decide");
        }
        int required = Authorities.rank(requiredAuthority);
        Set<String> actorRoles = roles.rolesFor(actor);
        if (actorRoles == null) return requiredAuthority;   // directory outage — fail open (ActorDirectory logs WARN)
        return actorRoles.stream()
                .filter(r -> Authorities.rank(r) >= required)
                .max(Comparator.comparingInt(Authorities::rank))
                .orElseThrow(() -> ApiException.forbiddenAutonomy(
                        "This deal requires " + requiredAuthority + " authority — actor '" + actor
                        + "' holds " + actorRoles + " (insufficient rank); the request-body role is not trusted"));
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

    private DecisionOutcome parseOutcome(String value) {
        try {
            return DecisionOutcome.valueOf(value.toUpperCase());
        } catch (IllegalArgumentException e) {
            throw ApiException.badRequest("Unknown outcome: " + value);
        }
    }
}
