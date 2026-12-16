package com.helix.risk.service;

import com.helix.risk.entity.Rating;
import com.helix.risk.entity.RatingHistory;
import com.helix.risk.repo.RatingHistoryRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/**
 * The single WRITER of the append-only {@code rating_history} table — one immutable row per
 * grade-affecting transition of the authoritative rating.
 *
 * <p>Called from {@code RiskService.rate() / overrideRating() / confirmRating()} INSIDE their own
 * transaction (never {@code REQUIRES_NEW}: SQLite runs a one-connection Hikari pool and a nested
 * transaction deadlocks it — the same rule the shared {@code AuditService} follows). A history row
 * and the authoritative rating row it describes therefore commit together or not at all.</p>
 *
 * <p>Nothing here recomputes a figure: PD / model score / EAD are copied verbatim from the rating
 * row, and the only derived value is the signed notch movement, taken from
 * {@link MasterScale#downgradeNotches(String, String)} (positive = DOWNGRADE — the canonical
 * cross-service convention shared with portfolio-service {@code GradeLadder}). Deterministic
 * throughout: no AI writes here.</p>
 */
@Service
public class RatingHistoryService {

    private final RatingHistoryRepository history;

    public RatingHistoryService(RatingHistoryRepository history) {
        this.history = history;
    }

    /**
     * A deterministic scoring run set the grade of record.
     *
     * @param priorGradeOfRecord the application's grade of record immediately before this run
     *                           ({@code null} for its first ever rating)
     */
    @Transactional
    public RatingHistory recordProposed(Rating rating, String priorGradeOfRecord, String jurisdiction) {
        return append(rating, RatingHistory.EVENT_PROPOSED, priorGradeOfRecord, rating.getFinalGrade(),
                jurisdiction, "engine", "SYSTEM", null, null);
    }

    /**
     * A named human moved the grade of record. {@code priorGradeOfRecord} MUST be the grade the row
     * carried before the override was applied — that, not the never-updated {@code modelGrade}, is
     * what makes the movement recoverable on a second and third override.
     */
    @Transactional
    public RatingHistory recordOverridden(Rating rating, String priorGradeOfRecord, String jurisdiction,
                                          String actor, String reasonCode, String note) {
        return append(rating, RatingHistory.EVENT_OVERRIDDEN, priorGradeOfRecord, rating.getFinalGrade(),
                jurisdiction, actor, "HUMAN", reasonCode, note);
    }

    /**
     * A named approver confirmed the grade of record. A confirm moves no grade, so
     * {@code fromGrade == toGrade} and the notch movement is 0 — recorded rather than inferred, so
     * the gate is visible in the history itself.
     */
    @Transactional
    public RatingHistory recordConfirmed(Rating rating, String actor) {
        return append(rating, RatingHistory.EVENT_CONFIRMED, rating.getFinalGrade(), rating.getFinalGrade(),
                null, actor, "HUMAN", rating.getReasonCode(), null);
    }

    // =============================================================== internals

    private RatingHistory append(Rating rating, String eventType, String fromGrade, String toGrade,
                                 String jurisdiction, String actor, String actorType,
                                 String reasonCode, String note) {
        RatingHistory h = new RatingHistory();
        h.setApplicationReference(rating.getApplicationReference());
        h.setCounterpartyRef(rating.getCounterpartyRef());
        h.setSegment(rating.getSegment());
        h.setJurisdiction(jurisdiction == null || jurisdiction.isBlank()
                ? carriedForwardJurisdiction(rating.getApplicationReference())
                : jurisdiction);
        h.setEventType(eventType);
        h.setFromGrade(fromGrade);
        h.setToGrade(toGrade);
        h.setNotchMovement(movement(fromGrade, toGrade));
        h.setModelGrade(rating.getModelGrade());
        h.setReasonCode(reasonCode);
        h.setNote(truncate(note, 500));
        h.setActor(actor == null || actor.isBlank() ? "unknown" : actor);
        h.setActorType(actorType);
        h.setPd(rating.getPd());
        h.setModelScore(rating.getModelScore());
        h.setEad(rating.getEad());
        h.setRatingId(rating.getId());
        // The row's calibration pins at THIS transition (risk V109.15), verbatim — a PROPOSED row keeps
        // the scoring-time calibration even after a later movement re-stamps the rating row.
        CalibrationPin.copy(rating, h);
        return history.save(h);
    }

    /**
     * Signed movement in the canonical convention — positive = DOWNGRADE. 0 when there is no prior
     * grade (a first rating moves from nothing) or when either grade is off the master ladder;
     * an off-ladder grade must never fabricate a distance.
     */
    private static int movement(String fromGrade, String toGrade) {
        if (fromGrade == null || toGrade == null) {
            return 0;
        }
        if (!MasterScale.GRADES.contains(fromGrade) || !MasterScale.GRADES.contains(toGrade)) {
            return 0;
        }
        return MasterScale.downgradeNotches(fromGrade, toGrade);
    }

    /**
     * The jurisdiction of the application's previous transition. Used only for a CONFIRM, which
     * holds no credit-inputs snapshot of its own — re-fetching origination-service just to stamp a
     * scoping field would put a cross-service call on the confirm gate. Null when nothing precedes.
     */
    private String carriedForwardJurisdiction(String applicationReference) {
        return history.findFirstByApplicationReferenceOrderByOccurredAtDescIdDesc(applicationReference)
                .map(RatingHistory::getJurisdiction)
                .orElse(null);
    }

    private static String truncate(String s, int max) {
        if (s == null) {
            return null;
        }
        return s.length() <= max ? s : s.substring(0, max);
    }
}
