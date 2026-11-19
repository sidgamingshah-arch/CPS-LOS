package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.model.Enums.DecisionOutcome;
import com.helix.common.notify.NotificationService;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.web.ApiException;
import com.helix.decision.client.ApprovalGateClient;
import com.helix.decision.client.ApprovalGateClient.ApprovalDto;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.client.UpstreamClient.CreditInputsDto;
import com.helix.decision.client.UpstreamClient.RiskSummaryDto;
import com.helix.decision.client.UpstreamClient.RulePackDto;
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

    public DecisionService(CreditDecisionRepository decisions, UpstreamClient upstream,
                           DoaRouter router, ActorDirectory roles, AuditService audit,
                           ConditionPrecedentService conditionsPrecedent, CommitteeVoteRepository votes,
                           NotificationService notifications, CoiService coi,
                           ApprovalGateClient gates) {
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

        RulePackDto doaPack = upstream.doaMatrix(inputs.jurisdiction());
        DoaRouter.Routing routing = router.route(inputs.requestedAmount(), risk.rating().finalGrade(),
                !deviations.isEmpty(), doaPack);

        CreditDecision decision = new CreditDecision();
        decision.setApplicationReference(reference);
        decision.setCounterpartyName(inputs.counterpartyName());
        decision.setAmount(inputs.requestedAmount());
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

        audit.engine("APPROVAL_ROUTED", "Application", reference,
                "Routed to %s%s (%s)%s".formatted(routing.requiredAuthority(),
                        routing.committeeLabel() == null ? "" : " · " + routing.committeeLabel(),
                        routing.ruleApplied(),
                        routing.committee() ? " — COMMITTEE, quorum " + saved.getQuorumRequired() : ""),
                Map.of("requiredAuthority", routing.requiredAuthority(), "ruleApplied", routing.ruleApplied(),
                        "deviations", deviations, "committeeMode", routing.committee(),
                        "quorumRequired", saved.getQuorumRequired()));
        return saved;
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
        materialiseConditions(reference, outcome, req, actor);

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
     * <p>The engine commit and this transaction are two commits, so a crash between them can leave a
     * vote recorded in the engine and the finalisation lost here. That window is closed by reading
     * the gate FIRST: a gate already at quorum whose decision is still PENDING_APPROVAL is finalised
     * from the engine's state rather than requiring another vote that nobody owes.</p>
     */
    private CreditDecision castCommitteeVote(String reference, CreditDecision decision, DecisionRequest req,
                                             DecisionOutcome outcome, String qualifyingRole, String actor) {
        String stageKey = decision.getApprovalGateStageKey();
        if (stageKey == null) {
            // The gate was never armed (the engine was unreachable when the deal was routed). Arm it
            // now — openApprovalGate is idempotent, so this is a repair, not a second committee.
            CreditInputsDto inputs = upstream.creditInputs(reference);
            stageKey = convene(reference, inputs.jurisdiction(), inputs.segment(),
                    decision.getQuorumRequired(), decision.getRoutedBy(), actor);
            decision.setApprovalGateStageKey(stageKey);
            decisions.save(decision);
        }

        ApprovalGateClient.GateView before = gates.gate(reference, stageKey);
        if (before.armed() && before.satisfied()) {
            // Convergence repair (see the class note above): the engine already holds a met quorum
            // while this decision is still PENDING_APPROVAL, so the finalisation — not another vote —
            // is what is missing. Finalise from the engine's own round.
            //
            // This branch never reaches the engine's recordApproval, so the engine's router
            // exclusion does not run here; it is applied locally instead. The round itself is
            // re-validated in finaliseFromGate — a satisfied flag is not taken on trust.
            if (decision.getRoutedBy() != null && decision.getRoutedBy().equalsIgnoreCase(actor)) {
                throw ApiException.forbiddenAutonomy("'" + actor + "' routed this deal and cannot"
                        + " also finalise its committee");
            }
            return finaliseFromGate(reference, decision, before, req, actor, true);
        }

        ApprovalGateClient.GateView gate = gates.recordApproval(reference, stageKey, outcome.name(),
                qualifyingRole, req.rationale(), req.conditions(), actor);
        projectAcceptedVote(reference, decision, gate, outcome, qualifyingRole, req, actor);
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
        return finaliseFromGate(reference, decision, gate, req, actor, false);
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
     * call. The residue is at worst one missing precedent quote, never a missing vote.</p>
     */
    private void projectAcceptedVote(String reference, CreditDecision decision,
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
        votes.save(projection);
    }

    /**
     * Finalise a committee decision from the ENGINE's round: the outcome, the approving count and
     * the aggregated conditions all come from the gate's recorded approvals, so this service holds
     * no second opinion about whether the committee approved.
     */
    private CreditDecision finaliseFromGate(String reference, CreditDecision decision,
                                            ApprovalGateClient.GateView gate, DecisionRequest req,
                                            String actor, boolean convergence) {
        List<ApprovalDto> round = gate.approvalsOrEmpty();
        requireRoundHonoursDecision(reference, decision, gate, round);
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
        decision.setOutcome(finalOutcome.name());
        decision.setDeciderRole(decision.getRequiredAuthority());
        decision.setDecidedBy("COMMITTEE");
        decision.setDecidedAt(Instant.now());
        // On the convergence path the caller cast no vote — the committee had already decided — so
        // their request text is not the committee's rationale and is not recorded as if it were.
        decision.setRationale(convergence
                ? "Finalised from the committee's already-met quorum (convergence repair, requested by "
                        + actor + ")"
                : req.rationale());
        decision.setConditions(aggregated);
        decision.setStatus("DECIDED");
        CreditDecision saved = decisions.save(decision);
        materialiseConditions(reference, finalOutcome, req, actor);

        audit.human(actor, "COMMITTEE_QUORUM_MET", "Application", reference,
                "%s by committee — %d approving vote(s) met quorum %d".formatted(
                        finalOutcome, gate.approvals(), gate.quorum()),
                Map.of("outcome", finalOutcome.name(), "approvals", gate.approvals(),
                        "quorum", gate.quorum(), "authority", decision.getRequiredAuthority(),
                        "gateStageKey", gate.stageKey() == null ? "" : gate.stageKey()));
        // The same DECISION_RECORDED event the single-approver path emits, so downstream
        // audit consumers see a uniform finalisation marker.
        audit.human("COMMITTEE", "DECISION_RECORDED", "Application", reference,
                "%s by committee (%s)".formatted(finalOutcome, decision.getRequiredAuthority()),
                Map.of("outcome", finalOutcome.name(), "authority", decision.getRequiredAuthority(),
                        "conditions", saved.getConditions(), "amount", decision.getAmount()));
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
     * outcome approves (fully or conditionally). Inert unless {@code conditionsPrecedent} is supplied,
     * so every existing caller is unaffected.
     */
    private void materialiseConditions(String reference, DecisionOutcome outcome, DecisionRequest req, String actor) {
        boolean approves = outcome == DecisionOutcome.APPROVE || outcome == DecisionOutcome.CONDITIONAL_APPROVE;
        if (approves && req.conditionsPrecedent() != null && !req.conditionsPrecedent().isEmpty()) {
            conditionsPrecedent.materializeFromDecision(reference, req.conditionsPrecedent(), actor);
        }
    }

    /**
     * One committee vote as the Committee Room reads it. The JSON field names are the shipped
     * contract ({@code voter} / {@code voterRole} / {@code voteOutcome} / {@code dissent} /
     * {@code castAt}); {@code source} says WHICH store the row came from, so engine-held and
     * pre-R3 locally-held rounds are never silently merged into one undifferentiated list.
     */
    public record CommitteeVoteView(Long id, String applicationReference, Long decisionId, String voter,
                                    String voterRole, String voteOutcome, String rationale,
                                    List<String> conditions, boolean dissent, String castAt,
                                    String source) {
    }

    /**
     * The votes on the latest decision. For a committee tier they are READ BACK FROM THE ENGINE —
     * this service no longer keeps a parallel ledger, so there is no second copy to drift. An
     * unreachable engine therefore surfaces as a 502 from {@link ApprovalGateClient} rather than as
     * an empty list, because "no votes cast" and "the vote store could not be read" must not look
     * alike on a sanction record.
     */
    @Transactional(readOnly = true)
    public List<CommitteeVoteView> votes(String reference) {
        CreditDecision d = latest(reference);
        List<CommitteeVoteView> out = new ArrayList<>();
        if (d.getApprovalGateStageKey() != null) {
            // Gated decision -> the ENGINE is the system of record. The local committee_votes rows
            // for this decision are a read-model of exactly these approvals, so they are deliberately
            // NOT merged in here: emitting both would double every vote in the Committee Room.
            for (ApprovalDto a : gates.gate(reference, d.getApprovalGateStageKey()).approvalsOrEmpty()) {
                out.add(new CommitteeVoteView(a.id(), reference, d.getId(), a.approver(),
                        a.approverRole(), a.outcome(), a.rationale(), a.conditions(),
                        !a.approving(), a.castAt(), "ENGINE"));
            }
            return out;
        }
        // No gate -> either a single-approver tier (no votes at all) or a committee decision taken
        // BEFORE the gate moved into the engine, whose local rows ARE its only record.
        for (CommitteeVote v : votes.findByDecisionIdOrderByCastAtAsc(d.getId())) {
            out.add(new CommitteeVoteView(v.getId(), v.getApplicationReference(), v.getDecisionId(),
                    v.getVoter(), v.getVoterRole(), v.getVoteOutcome(), v.getRationale(),
                    v.getConditions(), v.isDissent(),
                    v.getCastAt() == null ? null : v.getCastAt().toString(), "LOCAL_PRE_ENGINE"));
        }
        return out;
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
