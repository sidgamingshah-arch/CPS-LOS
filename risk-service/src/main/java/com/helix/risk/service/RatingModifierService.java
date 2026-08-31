package com.helix.risk.service;

import com.helix.common.audit.AuditService;
import com.helix.common.web.ApiException;
import com.helix.risk.client.ConfigClient;
import com.helix.risk.client.OriginationClient;
import com.helix.risk.client.RatingModifierPolicyClient;
import com.helix.risk.client.RatingModifierPolicyClient.ResolvedPolicy;
import com.helix.risk.client.RatingModifierUpstreamClient;
import com.helix.risk.client.RatingModifierUpstreamClient.DealStructure;
import com.helix.risk.dto.CreditInputsDto;
import com.helix.risk.dto.RatingModifierDtos.ModifierBoard;
import com.helix.risk.dto.RatingModifierDtos.PolicyView;
import com.helix.risk.dto.RatingModifierDtos.ProposeRequest;
import com.helix.risk.dto.RatingModifierDtos.RatingSnapshot;
import com.helix.risk.dto.RulePackDto;
import com.helix.risk.entity.Rating;
import com.helix.risk.entity.RatingModifier;
import com.helix.risk.repo.RatingModifierRepository;
import com.helix.risk.repo.RatingRepository;
import com.helix.risk.service.RatingModifierEngine.Context;
import com.helix.risk.service.RatingModifierEngine.Outcome;
import com.helix.risk.service.RatingModifierEngine.ParentRating;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Rating MODIFIERS — parent / government / guarantee support uplift and the credit-policy notch
 * up/down — the only path besides a rating override that may move the grade of record (PRD §5).
 *
 * <p><b>The governance shape is the whole safety argument:</b></p>
 * <ol>
 *   <li><b>Compute moves nothing.</b> {@link #propose} runs the deterministic
 *       {@link RatingModifierEngine} against the RATING_MODIFIER_POLICY in force and persists a
 *       {@code PROPOSED} row. The rating is not read-modify-written at all — grade, PD, LGD, EAD and
 *       the confirmation state are untouched.</li>
 *   <li><b>A named human confirms, and only the confirm moves the grade.</b> {@link #confirm}
 *       applies the capped notch to {@link Rating#setFinalGrade} and remaps the PD through the
 *       RATING_PD_MAP pack — the identical mechanics {@code RiskService.overrideRating} uses.</li>
 *   <li><b>Maker ≠ checker.</b> The confirmer may not be the proposer ({@code 403}
 *       {@link ApiException#forbiddenAutonomy}).</li>
 *   <li><b>{@code modelGrade} is never touched</b>, by anything, ever — asserted defensively here
 *       and again in the e2e.</li>
 *   <li><b>No authority bypass.</b> The confirmer must hold the same per-actor notch authority an
 *       override of the same magnitude would demand ({@code RiskService.notchAuthorityLimit}), and
 *       the policy's own caps (per kind, cumulative, distance from the model grade, investment-grade
 *       boundary) are applied by the engine before anyone is asked to confirm.</li>
 *   <li><b>The movement is recoverable.</b> The confirm appends to the append-only rating history
 *       the platform already publishes ({@code RatingTrailService} merges the {@code ratings} rows
 *       with the {@code RATING_PROPOSED / RATING_OVERRIDDEN / RATING_CONFIRMED} audit events), so a
 *       modifier-driven movement shows up in the trail with its named human and notch count, and the
 *       confirmation gate re-opens exactly as an override re-opens it.</li>
 * </ol>
 *
 * <p>Nothing on this path is AI. Every figure is arithmetic over governed config plus data a human
 * already captured on the deal.</p>
 */
@Service
public class RatingModifierService {

    /** Audit events. The last one is the canonical grade-movement event the rating trail reads. */
    private static final String EVT_PROPOSED = "RATING_MODIFIER_PROPOSED";
    private static final String EVT_CONFIRMED = "RATING_MODIFIER_CONFIRMED";
    private static final String EVT_REJECTED = "RATING_MODIFIER_REJECTED";
    private static final String EVT_GRADE_MOVED = "RATING_OVERRIDDEN";

    private final RatingRepository ratings;
    private final RatingModifierRepository modifiers;
    private final RatingModifierPolicyClient policies;
    private final RatingModifierUpstreamClient upstream;
    private final RatingModifierEngine engine;
    private final OriginationClient origination;
    private final ConfigClient config;
    private final RiskService risk;
    private final AuditService audit;

    public RatingModifierService(RatingRepository ratings, RatingModifierRepository modifiers,
                                 RatingModifierPolicyClient policies, RatingModifierUpstreamClient upstream,
                                 RatingModifierEngine engine, OriginationClient origination,
                                 ConfigClient config, RiskService risk, AuditService audit) {
        this.ratings = ratings;
        this.modifiers = modifiers;
        this.policies = policies;
        this.upstream = upstream;
        this.engine = engine;
        this.origination = origination;
        this.config = config;
        this.risk = risk;
        this.audit = audit;
    }

    // ------------------------------------------------------------------ propose (moves NOTHING)

    /**
     * Computes a modifier deterministically and persists it as {@code PROPOSED}. The rating of
     * record is READ ONLY here: no grade, PD, LGD, EAD or confirmation flag changes.
     */
    @Transactional
    public RatingModifier propose(String reference, ProposeRequest req, String actor) {
        String kind = req.kind() == null ? "" : req.kind().trim().toUpperCase();
        if (!RatingModifier.KINDS.contains(kind)) {
            throw ApiException.badRequest("kind must be one of " + RatingModifier.KINDS);
        }
        Rating rating = latest(reference);
        CreditInputsDto in = origination.creditInputs(reference);
        ResolvedPolicy policy = resolvePolicy(in.jurisdiction(), in.segment());
        DealStructure structure = upstream.structure(reference);

        ParentRating parent = null;
        if ("PARENT_SUPPORT".equals(kind)) {
            parent = resolveParent(reference, req.parentApplicationReference());
        }

        Outcome outcome = engine.compute(kind, new Context(
                reference, in.jurisdiction(), in.segment(), in.sector(),
                rating.getFinalGrade(), rating.getModelGrade(), rating.getPd(), rating.getEad(),
                structure, parent, req.reasonCode(),
                appliedUpliftNotches(rating.getId()), policy));

        RatingModifier m = new RatingModifier();
        m.setApplicationReference(reference);
        m.setRatingId(rating.getId());
        m.setKind(kind);
        m.setStatus(RatingModifier.PROPOSED);
        m.setNotchAdjustment(outcome.grantedNotches());
        m.setRequestedNotches(outcome.requestedNotches());
        m.setCapApplied(outcome.capApplied());
        m.setDirection(outcome.grantedNotches() < 0 ? "UPGRADE" : "DOWNGRADE");
        m.setGradeBefore(rating.getFinalGrade());
        m.setGradeAfter(outcome.gradeAfter());
        m.setModelGradeAtPropose(rating.getModelGrade());
        m.setPdBefore(rating.getPd());
        m.setReasonCode(outcome.reasonCode());
        m.setNote(req.note());
        m.setPolicyMasterType(policy.masterType());
        m.setPolicyRecordKey(policy.recordKey());
        m.setPolicyJurisdiction(policy.jurisdiction());
        m.setPolicyVersion(policy.version());
        m.setInputs(outcome.inputs());
        m.setProposedBy(actor);
        m.setProposedAt(Instant.now());
        RatingModifier saved = modifiers.save(m);

        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("modifierId", saved.getId());
        detail.put("kind", kind);
        detail.put("requestedNotches", saved.getRequestedNotches());
        detail.put("grantedNotches", saved.getNotchAdjustment());
        detail.put("capApplied", saved.isCapApplied());
        detail.put("gradeBefore", saved.getGradeBefore());
        detail.put("gradeAfter", saved.getGradeAfter());
        detail.put("modelGrade", saved.getModelGradeAtPropose());
        detail.put("policy", policy.recordKey() + " v" + policy.version());
        detail.put("appliesNothingYet", true);
        // A named human asked for the computation; the figure itself is deterministic (no AI).
        audit.human(actor, EVT_PROPOSED, "Application", reference,
                ("%s modifier PROPOSED: %s -> %s (%+d notch, computed %+d) per %s v%d — "
                        + "the grade of record is UNCHANGED until a different human confirms").formatted(
                        kind, saved.getGradeBefore(), saved.getGradeAfter(), saved.getNotchAdjustment(),
                        saved.getRequestedNotches(), policy.recordKey(), policy.version()),
                detail);
        return saved;
    }

    // ------------------------------------------------------------------ confirm (the only mover)

    /** Confirms a proposed modifier: the ONLY transition that moves the grade of record. */
    @Transactional
    public RatingModifier confirm(Long id, String note, String actor) {
        RatingModifier m = modifier(id);
        requireProposed(m, "confirmed");
        if (m.getProposedBy() != null && m.getProposedBy().equalsIgnoreCase(actor)) {
            throw ApiException.forbiddenAutonomy(("Confirmer '%s' proposed this %s modifier — "
                    + "the human who confirms a movement of the grade of record must differ from the "
                    + "human who proposed it (maker != checker)").formatted(actor, m.getKind()));
        }

        Rating rating = latest(m.getApplicationReference());
        if (!rating.getId().equals(m.getRatingId())) {
            throw ApiException.conflict(("The deal has been re-scored since this modifier was proposed "
                    + "(rating %d -> %d) — re-propose it against the current rating").formatted(
                    m.getRatingId(), rating.getId()));
        }
        if (!m.getGradeBefore().equals(rating.getFinalGrade())) {
            throw ApiException.conflict(("The grade of record moved from %s to %s after this modifier was "
                    + "proposed — re-propose so the notch is computed off the current grade").formatted(
                    m.getGradeBefore(), rating.getFinalGrade()));
        }

        int magnitude = Math.abs(m.getNotchAdjustment());
        int limit = risk.notchAuthorityLimit(actor);
        if (magnitude > limit) {
            throw ApiException.forbiddenAutonomy(("Actor '%s' may move a grade by at most %d notch(es); "
                    + "confirming this %s modifier moves it %d — escalate to a higher authority. A "
                    + "modifier is not a way around the notch-authority ceiling").formatted(
                    actor, limit, m.getKind(), magnitude));
        }

        // ---- the movement. modelGrade / modelScore / LGD / EAD are deliberately untouched. ----
        String modelGradeBefore = rating.getModelGrade();
        String jurisdiction = origination.creditInputs(m.getApplicationReference()).jurisdiction();
        RulePackDto pdPack = config.activePack(jurisdiction, "RATING_PD_MAP");
        double pdBefore = rating.getPd();
        rating.setFinalGrade(m.getGradeAfter());
        rating.setPd(pdPack.number(m.getGradeAfter(), pdBefore));
        rating.setModifierNotches(appliedNotches(rating.getId()) + m.getNotchAdjustment());
        // A confirmed modifier re-opens the confirmation gate and re-routes the approval, exactly
        // as an override does — a moved grade must be re-approved by a named human.
        risk.reopenConfirmationForGradeMove(rating, jurisdiction);
        if (!modelGradeBefore.equals(rating.getModelGrade())) {
            // Unreachable by construction; kept as a loud tripwire on the platform's core invariant.
            throw new IllegalStateException("A rating modifier moved modelGrade — invariant violated");
        }
        ratings.save(rating);

        m.setStatus(RatingModifier.CONFIRMED);
        m.setConfirmedBy(actor);
        m.setConfirmedAt(Instant.now());
        m.setPdAfter(rating.getPd());
        m.setDecisionNote(note);
        RatingModifier saved = modifiers.save(m);

        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("modifierId", saved.getId());
        detail.put("kind", saved.getKind());
        detail.put("grantedNotches", saved.getNotchAdjustment());
        detail.put("gradeBefore", saved.getGradeBefore());
        detail.put("gradeAfter", saved.getGradeAfter());
        detail.put("modelGrade", modelGradeBefore);
        detail.put("modelGradeUnchanged", true);
        detail.put("pdBefore", pdBefore);
        detail.put("pdAfter", saved.getPdAfter());
        detail.put("policy", saved.getPolicyRecordKey() + " v" + saved.getPolicyVersion());
        detail.put("proposedBy", saved.getProposedBy());
        audit.human(actor, EVT_CONFIRMED, "Application", saved.getApplicationReference(),
                ("%s modifier CONFIRMED by %s (proposed by %s): grade of record %s -> %s (%+d notch), "
                        + "PD %.4f -> %.4f; model grade %s unchanged").formatted(
                        saved.getKind(), actor, saved.getProposedBy(), saved.getGradeBefore(),
                        saved.getGradeAfter(), saved.getNotchAdjustment(), pdBefore, rating.getPd(),
                        modelGradeBefore),
                detail);

        // The canonical grade-movement event, so the append-only rating history (RatingTrailService,
        // which merges the ratings rows with RATING_PROPOSED/OVERRIDDEN/CONFIRMED) records THIS
        // movement too, with its named human and signed notch. Sign convention here is the trail's
        // legacy one (positive = upgrade), measured model grade -> new grade of record, exactly as
        // RiskService.overrideRating publishes it.
        Map<String, Object> move = new LinkedHashMap<>();
        move.put("model_grade", modelGradeBefore);
        move.put("final_grade", saved.getGradeAfter());
        move.put("override_notches", -RatingModifierScale.downgradeNotches(modelGradeBefore, saved.getGradeAfter()));
        move.put("reason_code", saved.getReasonCode() == null ? saved.getKind() : saved.getReasonCode());
        move.put("approver_id", actor);
        move.put("movement_source", "RATING_MODIFIER");
        move.put("modifier_kind", saved.getKind());
        move.put("modifier_id", saved.getId());
        move.put("pd", rating.getPd());
        audit.human(actor, EVT_GRADE_MOVED, "Application", saved.getApplicationReference(),
                ("Grade of record moved %s -> %s by a confirmed %s modifier (%+d notch from the model "
                        + "grade); model grade unchanged").formatted(modelGradeBefore, saved.getGradeAfter(),
                        saved.getKind(), -RatingModifierScale.downgradeNotches(modelGradeBefore, saved.getGradeAfter())),
                move);
        return saved;
    }

    // ------------------------------------------------------------------ reject

    /**
     * Rejects a proposed modifier. Nothing moves. Deliberately NOT SoD-gated: withdrawing one's own
     * proposal is not an exercise of authority, and requiring a second human to clear a mistaken
     * proposal would just leave dead rows in the queue. The confirm — the transition that actually
     * moves a figure — is the one that demands a different human.
     */
    @Transactional
    public RatingModifier reject(Long id, String note, String actor) {
        RatingModifier m = modifier(id);
        requireProposed(m, "rejected");
        m.setStatus(RatingModifier.REJECTED);
        m.setRejectedBy(actor);
        m.setRejectedAt(Instant.now());
        m.setDecisionNote(note);
        RatingModifier saved = modifiers.save(m);

        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("modifierId", saved.getId());
        detail.put("kind", saved.getKind());
        detail.put("grantedNotches", saved.getNotchAdjustment());
        detail.put("gradeOfRecord", saved.getGradeBefore());
        detail.put("proposedBy", saved.getProposedBy());
        detail.put("note", note == null ? "" : note);
        audit.human(actor, EVT_REJECTED, "Application", saved.getApplicationReference(),
                ("%s modifier REJECTED by %s — the grade of record stays %s").formatted(
                        saved.getKind(), actor, saved.getGradeBefore()),
                detail);
        return saved;
    }

    // ------------------------------------------------------------------ reads

    /** One deal's modifier board: grade of record, the policy in force, and every modifier row. */
    @Transactional(readOnly = true)
    public ModifierBoard board(String reference) {
        Rating rating = latest(reference);
        CreditInputsDto in = origination.creditInputs(reference);
        ResolvedPolicy policy = policies.resolve(in.jurisdiction(), in.segment());
        return new ModifierBoard(reference, in.jurisdiction(), in.segment(),
                snapshot(rating),
                policy == null ? null : view(policy),
                modifiers.findByApplicationReferenceOrderByIdDesc(reference));
    }

    /** The resolved policy (and its provenance) for a jurisdiction/segment — powers the screen. */
    @Transactional(readOnly = true)
    public PolicyView policy(String jurisdiction, String segment) {
        return view(resolvePolicy(jurisdiction, segment));
    }

    /** Every modifier awaiting a human decision, newest first — the confirm queue. */
    @Transactional(readOnly = true)
    public List<RatingModifier> pending() {
        return modifiers.findByStatusOrderByIdDesc(RatingModifier.PROPOSED);
    }

    // ------------------------------------------------------------------ internals

    private Rating latest(String reference) {
        return ratings.findFirstByApplicationReferenceOrderByCreatedAtDesc(reference)
                .orElseThrow(() -> ApiException.notFound(
                        "No rating for " + reference + " — rate the deal before proposing a modifier"));
    }

    private RatingModifier modifier(Long id) {
        return modifiers.findById(id)
                .orElseThrow(() -> ApiException.notFound("No rating modifier " + id));
    }

    private void requireProposed(RatingModifier m, String verb) {
        if (!RatingModifier.PROPOSED.equals(m.getStatus())) {
            throw ApiException.conflict("Modifier " + m.getId() + " is " + m.getStatus()
                    + " — only a PROPOSED modifier can be " + verb);
        }
    }

    private ResolvedPolicy resolvePolicy(String jurisdiction, String segment) {
        ResolvedPolicy policy = policies.resolve(jurisdiction, segment);
        if (policy == null) {
            throw ApiException.conflict(("No active %s master for jurisdiction %s / segment %s — a rating "
                    + "modifier cannot be computed without its policy, and no cap, threshold or notch "
                    + "count is defaulted in code").formatted(
                    RatingModifierPolicyClient.MASTER_TYPE, jurisdiction, segment));
        }
        return policy;
    }

    /** The parent's authoritative rating — read of record, never recomputed here. */
    private ParentRating resolveParent(String reference, String parentReference) {
        if (parentReference == null || parentReference.isBlank()) {
            throw ApiException.badRequest("PARENT_SUPPORT requires parentApplicationReference — the "
                    + "uplift anchors on the parent's own rating of record");
        }
        if (parentReference.equalsIgnoreCase(reference)) {
            throw ApiException.badRequest("A deal cannot be its own parent");
        }
        Rating parent = ratings.findFirstByApplicationReferenceOrderByCreatedAtDesc(parentReference)
                .orElseThrow(() -> ApiException.conflict("Parent " + parentReference
                        + " has no rating — the parent must be rated before it can anchor an uplift"));
        return new ParentRating(parentReference, parent.getFinalGrade(), parent.getModelGrade(),
                parent.getPd(), parent.getEad(), parent.isConfirmed());
    }

    /** Signed sum of every CONFIRMED modifier on a rating row (canonical: + = downgrade). */
    private int appliedNotches(Long ratingId) {
        return modifiers.findByRatingIdAndStatusOrderByIdAsc(ratingId, RatingModifier.CONFIRMED)
                .stream().mapToInt(RatingModifier::getNotchAdjustment).sum();
    }

    /** Signed sum of the UPLIFT part only (negative), for the cumulative-uplift cap. */
    private int appliedUpliftNotches(Long ratingId) {
        return modifiers.findByRatingIdAndStatusOrderByIdAsc(ratingId, RatingModifier.CONFIRMED)
                .stream().mapToInt(m -> Math.min(0, m.getNotchAdjustment())).sum();
    }

    private static RatingSnapshot snapshot(Rating r) {
        return new RatingSnapshot(r.getId(), r.getSegment(), r.getModelScore(), r.getModelGrade(),
                r.getFinalGrade(), r.getPd(), r.getLgd(), r.getEad(), r.isOverridden(),
                r.getOverrideNotches(), r.isConfirmed(), r.getModifierNotches());
    }

    private static PolicyView view(ResolvedPolicy p) {
        return new PolicyView(p.masterType(), p.recordKey(), p.jurisdiction(), p.version(), p.payload());
    }
}
