package com.helix.risk.service;

import com.helix.common.audit.AuditService;
import com.helix.common.web.ApiException;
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
import com.helix.risk.entity.Rating;
import com.helix.risk.entity.RatingModifier;
import com.helix.risk.repo.RatingModifierRepository;
import com.helix.risk.service.RatingModifierEngine.Context;
import com.helix.risk.service.RatingModifierEngine.Outcome;
import com.helix.risk.service.RatingModifierEngine.ParentRating;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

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
 *       delegates to {@link RiskService#applyGradeOfRecordMovement}, so the grade of record, the PD
 *       remap through the RATING_PD_MAP pack, the re-opened confirmation gate, the re-routed
 *       SCORING_APPROVAL_POLICY and the append-only {@code rating_history} row are the IDENTICAL
 *       mechanics {@code overrideRating} uses — not a second, subtly-different copy of them.</li>
 *   <li><b>Maker ≠ checker.</b> The confirmer may not be the proposer ({@code 403}
 *       {@link ApiException#forbiddenAutonomy}), and the human who confirmed the movement then
 *       cannot sign off the rating either ({@code Rating.gradeMovedBy}, read by
 *       {@code RiskService.confirmRating}).</li>
 *   <li><b>{@code modelGrade} is never touched</b>, by anything, ever — asserted defensively here
 *       and again in the e2e.</li>
 *   <li><b>No authority bypass.</b> The confirmer must clear the same per-actor notch ceiling an
 *       override of the same magnitude would demand, measured in the same unit
 *       ({@link RiskService#notchAuthorityLimit} against
 *       {@link RiskService#deviationFromModelGrade}) — the DEVIATION OF THE GRADE OF RECORD FROM THE
 *       MODEL GRADE, not the size of one step, so a series of small modifiers cannot walk a deal
 *       past an authority nobody holds. The policy's own caps (per kind, cumulative, distance from
 *       the model grade, investment-grade boundary) are applied by the engine before anyone is asked
 *       to confirm.</li>
 * </ol>
 *
 * <p>Nothing on this path is AI. Every figure is arithmetic over governed config plus data a human
 * already captured on the deal.</p>
 */
@Service
public class RatingModifierService {

    private static final String EVT_PROPOSED = "RATING_MODIFIER_PROPOSED";
    private static final String EVT_CONFIRMED = "RATING_MODIFIER_CONFIRMED";
    private static final String EVT_REJECTED = "RATING_MODIFIER_REJECTED";

    private final RatingModifierRepository modifiers;
    private final RatingModifierPolicyClient policies;
    private final RatingModifierUpstreamClient upstream;
    private final RatingModifierEngine engine;
    private final OriginationClient origination;
    private final RiskService risk;
    private final AuditService audit;

    public RatingModifierService(RatingModifierRepository modifiers,
                                 RatingModifierPolicyClient policies, RatingModifierUpstreamClient upstream,
                                 RatingModifierEngine engine, OriginationClient origination,
                                 RiskService risk, AuditService audit) {
        this.modifiers = modifiers;
        this.policies = policies;
        this.upstream = upstream;
        this.engine = engine;
        this.origination = origination;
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
        String kind = req.kind() == null ? "" : req.kind().trim().toUpperCase(Locale.ROOT);
        if (!RatingModifier.KINDS.contains(kind)) {
            throw ApiException.badRequest("kind must be one of " + String.join(", ", RatingModifier.KINDS));
        }
        Rating rating = currentRating(reference);
        CreditInputsDto in = origination.creditInputs(reference);
        ResolvedPolicy policy = resolvePolicy(in.jurisdiction(), in.segment());
        DealStructure structure = upstream.structure(reference);

        ParentRating parent = "PARENT_SUPPORT".equals(kind)
                ? resolveParent(reference, req.parentApplicationReference()) : null;

        List<RatingModifier> confirmed = confirmedOn(rating.getId());
        Outcome outcome = engine.compute(kind, new Context(
                reference, in.jurisdiction(), in.segment(), in.sector(),
                rating.getFinalGrade(), rating.getModelGrade(), rating.getPd(), rating.getEad(),
                structure, parent, req.reasonCode(),
                appliedUpliftNotches(confirmed), appliedForKind(confirmed, kind),
                bankedParties(confirmed), policy));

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
        // The credit enhancements this row BANKS: a participant taken credit for here is excluded
        // from every later modifier, so one guarantee cannot pay for two uplifts.
        m.setCreditedParties(outcome.creditedParties());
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
        detail.put("capReasons", outcome.capReasons());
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

    /**
     * Confirms a proposed modifier: the ONLY transition that moves the grade of record. PD is remapped
     * through the rating's PINNED RATING_PD_MAP ({@code pinned}, read by the controller before this
     * transaction opened), never the pack active now (owner decision 16).
     */
    @Transactional
    public RatingModifier confirm(Long id, String note, String actor, PinnedPdPackResolver.Prefetched pinned) {
        RatingModifier m = modifier(id);
        requireProposed(m, "confirmed");
        if (m.getProposedBy() != null && m.getProposedBy().equalsIgnoreCase(actor)) {
            throw ApiException.forbiddenAutonomy(("Confirmer '%s' proposed this %s modifier — "
                    + "the human who confirms a movement of the grade of record must differ from the "
                    + "human who proposed it (maker != checker)").formatted(actor, m.getKind()));
        }

        Rating rating = currentRating(m.getApplicationReference());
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

        // NO AUTHORITY BYPASS. The ceiling is asked in the SAME unit overrideRating asks it in: the
        // magnitude of the resulting grade of record's DEVIATION FROM THE MODEL GRADE. Measuring one
        // step instead would let a 1-notch-authority actor walk a deal arbitrarily far from the model
        // in a series of small modifiers — the exact hole this rule exists to close.
        int deviation = risk.deviationFromModelGrade(rating, m.getGradeAfter());
        int limit = risk.notchAuthorityLimit(actor);
        if (deviation > limit) {
            throw ApiException.forbiddenAutonomy(("Actor '%s' may hold the grade of record at most %d "
                    + "notch(es) away from the model grade; confirming this %s modifier puts it %d "
                    + "notch(es) away (%s -> %s, model %s) — escalate to a higher authority. A modifier "
                    + "is not a way around the notch-authority ceiling").formatted(
                    actor, limit, m.getKind(), deviation, m.getGradeBefore(), m.getGradeAfter(),
                    rating.getModelGrade()));
        }

        // ---- the movement. modelGrade / modelScore / LGD / EAD are deliberately untouched. ----
        String modelGradeBefore = rating.getModelGrade();
        double pdBefore = rating.getPd();
        String jurisdiction = origination.creditInputs(m.getApplicationReference()).jurisdiction();
        // Denormalised cumulative counter for the read path; set BEFORE the movement saves the row.
        rating.setModifierNotches(appliedNotches(confirmedOn(rating.getId())) + m.getNotchAdjustment());
        Rating moved = risk.applyGradeOfRecordMovement(rating, m.getGradeAfter(), jurisdiction, actor,
                m.getReasonCode() == null ? m.getKind() : m.getReasonCode(), note,
                "%s modifier confirmed: %s -> %s (%+d notch)".formatted(
                        m.getKind(), m.getGradeBefore(), m.getGradeAfter(), m.getNotchAdjustment()),
                pinned);
        if (!modelGradeBefore.equals(moved.getModelGrade())) {
            // Unreachable by construction; kept as a loud tripwire on the platform's core invariant.
            throw new IllegalStateException("A rating modifier moved modelGrade — invariant violated");
        }

        m.setStatus(RatingModifier.CONFIRMED);
        m.setConfirmedBy(actor);
        m.setConfirmedAt(Instant.now());
        m.setPdAfter(moved.getPd());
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
        detail.put("deviationFromModelGrade", deviation);
        detail.put("notchAuthorityLimit", limit);
        detail.put("pdBefore", pdBefore);
        detail.put("pdAfter", saved.getPdAfter());
        detail.put("cumulativeModifierNotches", moved.getModifierNotches());
        detail.put("policy", saved.getPolicyRecordKey() + " v" + saved.getPolicyVersion());
        detail.put("proposedBy", saved.getProposedBy());
        detail.put("confirmationGateReopened", !moved.isConfirmed());
        // The calibration the PD was remapped through (the rating's PINNED pack) and why that one.
        // applyGradeOfRecordMovement verified `pinned` against this very row, so it is non-empty here.
        detail.put("pdRemapPack", pinned.label());
        detail.put("pdRemapBasis", pinned.basis());
        detail.put("pdGradeServedByPack", PdCalibrationInspector.servesGrade(pinned.pack(), saved.getGradeAfter()));
        audit.human(actor, EVT_CONFIRMED, "Application", saved.getApplicationReference(),
                ("%s modifier CONFIRMED by %s (proposed by %s): grade of record %s -> %s (%+d notch), "
                        + "PD %.4f -> %.4f; model grade %s unchanged").formatted(
                        saved.getKind(), actor, saved.getProposedBy(), saved.getGradeBefore(),
                        saved.getGradeAfter(), saved.getNotchAdjustment(), pdBefore, moved.getPd(),
                        modelGradeBefore),
                detail);
        return saved;
    }

    // ------------------------------------------------------------------ reject

    /**
     * Rejects a proposed modifier. Nothing moves. Deliberately NOT SoD-gated: withdrawing a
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

    /**
     * One deal's modifier board: grade of record, the policy in force, every modifier row, and
     * {@code withdrawalAtRisk} — the CONFIRMED uplift a re-score or an override issued right now
     * would WITHDRAW. The warning is deliberately shown BEFORE the movement, not only reconstructed
     * from SUPERSEDED rows afterwards: a re-score is the platform's own remediation instruction for
     * a re-segmented deal, and following it silently sets aside uplift two named humans signed off.
     * The figure comes from {@link RiskService#confirmedModifiersAtRisk} — the same code the
     * supersede itself reports with, so the warning and the event cannot disagree.
     */
    @Transactional(readOnly = true)
    public ModifierBoard board(String reference) {
        Rating rating = currentRating(reference);
        CreditInputsDto in = origination.creditInputs(reference);
        ResolvedPolicy policy = policies.resolve(in.jurisdiction(), in.segment());
        return new ModifierBoard(reference, in.jurisdiction(), in.segment(),
                snapshot(rating),
                policy == null ? null : view(policy),
                modifiers.findByApplicationReferenceOrderByIdDesc(reference),
                risk.confirmedModifiersAtRisk(rating.getId()));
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

    /**
     * The CURRENT rating row — deliberately {@link RiskService#latestRating}, not a second query of
     * this service's own. The stale-rating guard in {@link #confirm} compares THIS row's id against
     * the one the modifier was proposed against, and the movement itself is applied through
     * RiskService; if the two disagreed on which row of a same-second tie is current, a confirm
     * would move a row that {@code GET /rating}, capital and pricing do not read.
     */
    private Rating currentRating(String reference) {
        return risk.latestRating(reference);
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

    /**
     * The parent's authoritative rating — read of record, never recomputed here. An unrated parent is
     * a 409 (the caller must rate it first), not the 404 {@code latestRating} raises for the deal
     * under work: the resource the caller asked about exists, its precondition does not.
     */
    private ParentRating resolveParent(String reference, String parentReference) {
        if (parentReference == null || parentReference.isBlank()) {
            throw ApiException.badRequest("PARENT_SUPPORT requires parentApplicationReference — the "
                    + "uplift anchors on the parent's own rating of record");
        }
        if (parentReference.equalsIgnoreCase(reference)) {
            throw ApiException.badRequest("A deal cannot be its own parent");
        }
        Rating parent;
        try {
            parent = currentRating(parentReference);
        } catch (ApiException e) {
            throw ApiException.conflict("Parent " + parentReference
                    + " has no rating — the parent must be rated before it can anchor an uplift");
        }
        return new ParentRating(parentReference, parent.getFinalGrade(), parent.getModelGrade(),
                parent.getPd(), parent.getEad(), parent.isConfirmed());
    }

    /** Every CONFIRMED modifier on a rating row — the cumulative-cap and banked-party input set. */
    private List<RatingModifier> confirmedOn(Long ratingId) {
        return modifiers.findByRatingIdAndStatusOrderByIdAsc(ratingId, RatingModifier.CONFIRMED);
    }

    /** Signed sum of every CONFIRMED modifier on a rating row (canonical: + = downgrade). */
    private static int appliedNotches(List<RatingModifier> confirmed) {
        return confirmed.stream().mapToInt(RatingModifier::getNotchAdjustment).sum();
    }

    /** Signed sum of the UPLIFT part only (negative), for the cumulative-uplift cap. */
    private static int appliedUpliftNotches(List<RatingModifier> confirmed) {
        return confirmed.stream().mapToInt(m -> Math.min(0, m.getNotchAdjustment())).sum();
    }

    /** Signed sum of the confirmed modifiers of ONE kind, so a per-kind ceiling bounds the kind. */
    private static int appliedForKind(List<RatingModifier> confirmed, String kind) {
        return confirmed.stream().filter(m -> kind.equals(m.getKind()))
                .mapToInt(RatingModifier::getNotchAdjustment).sum();
    }

    /** Participant keys already banked by a CONFIRMED modifier — one enhancement, one uplift. */
    private static Set<String> bankedParties(List<RatingModifier> confirmed) {
        Set<String> banked = new LinkedHashSet<>();
        for (RatingModifier m : confirmed) {
            if (m.getCreditedParties() != null) {
                banked.addAll(m.getCreditedParties());
            }
        }
        return banked;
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
