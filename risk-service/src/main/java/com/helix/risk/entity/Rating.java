package com.helix.risk.entity;

import com.helix.common.util.JsonAttributeConverters;
import jakarta.persistence.Column;
import jakarta.persistence.Convert;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;
import org.hibernate.annotations.CreationTimestamp;

import java.time.Instant;
import java.util.Map;

/**
 * Obligor/facility rating with PD/LGD/EAD (PRD §5). Carries model vs final grade,
 * override metadata and per-factor contributions. Rating is decision-support:
 * the analyst proposes and an approver confirms; every override is logged and
 * feeds the model-monitoring override-rate signal.
 */
@Entity
@Table(name = "ratings", indexes = {
        @Index(name = "idx_rating_app", columnList = "applicationReference"),
        @Index(name = "idx_rating_segment", columnList = "segment"),
        // Documentation only (Flyway owns the schema): created by risk V109.
        @Index(name = "idx_rating_pd_pin", columnList = "pdPackCode,pdPackVersion"),
        @Index(name = "idx_rating_jur", columnList = "jurisdiction")
})
@Getter
@Setter
public class Rating {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 30)
    private String applicationReference;

    /**
     * The OBLIGOR this rating belongs to, copied from the credit-inputs snapshot the scoring run
     * already holds. Nullable on purpose: rows written before this column existed cannot be
     * back-filled truthfully (the deal→obligor link would have to be re-resolved through
     * origination-service long after the fact), so an absent value means "unknown", never
     * "no obligor". Obligor-level rating history keys on this.
     */
    @Column(length = 40)
    private String counterpartyRef;

    @Column(nullable = false, length = 40)
    private String segment;

    @Column(nullable = false)
    private double modelScore;         // 0..100

    @Column(nullable = false, length = 5)
    private String modelGrade;

    @Column(nullable = false, length = 5)
    private String finalGrade;

    @Column(nullable = false)
    private double pd;

    @Column(nullable = false)
    private double lgd;

    @Column(nullable = false)
    private double ead;

    // ---- override metadata (PRD §5, US-5.2) ----
    private boolean overridden;

    /**
     * LEGACY notch field — kept for wire/report compatibility, NOT the grade movement.
     *
     * <p>Exact meaning: {@code MasterScale.notches(modelGrade, finalGrade)} =
     * {@code index(modelGrade) - index(finalGrade)}, so <b>POSITIVE means an UPGRADE</b> — the
     * INVERSE of the canonical cross-service convention
     * ({@link com.helix.risk.service.MasterScale#downgradeNotches}, portfolio-service
     * {@code GradeLadder.downgradeNotches}). It is measured against the MODEL grade, which an
     * override never changes, so it is the deviation of the final grade FROM THE MODEL — on a
     * second override it is NOT the movement the human just made.</p>
     *
     * <p>Read {@link #overrideNotchMovement} for the movement, or the append-only
     * {@code RatingHistory} rows for the full sequence. This field survives because the
     * {@code override_notches} column, the {@code RATING_BOOK} report dimension and the
     * {@code overrideNotchesGte} policy predicate are all built on this exact meaning; re-signing
     * it in place would silently flip every stored row.</p>
     *
     * @deprecated use {@link #overrideNotchMovement} (or {@code RatingHistory}) for the movement.
     */
    @Deprecated
    private int overrideNotches;

    /**
     * The CORRECTED signed movement of the last override applied to this row: the ladder distance
     * from the grade of record IMMEDIATELY BEFORE that override to the grade it set, in the
     * canonical convention ({@link com.helix.risk.service.MasterScale#downgradeNotches} —
     * <b>positive = DOWNGRADE</b>, negative = upgrade). 0 when the row was never overridden.
     *
     * <p>This is the field that answers "how far did the human move the grade of record?" on a
     * SECOND override too, where {@link #overrideNotches} cannot (it stays model-relative).</p>
     */
    @Column(nullable = false)
    private int overrideNotchMovement;

    private String reasonCode;
    private String overrideNote;
    private String overriddenBy;
    private boolean escalated;

    // ---- rating modifiers (R10-A): support uplift + credit-policy notch ----

    /**
     * Cumulative signed notch adjustment that CONFIRMED rating modifiers (parent / government /
     * guarantee support, credit-policy notch) have applied to {@link #finalGrade}, in the canonical
     * convention ({@link com.helix.risk.service.MasterScale#downgradeNotches} —
     * <b>positive = DOWNGRADE</b>, negative = uplift). Null means no modifier has been confirmed on
     * this row; it is also RESET to null by a later override, which sets the grade of record
     * absolutely and therefore subsumes (and supersedes) every modifier that preceded it.
     *
     * <p>Denormalised for the read path only — the {@code rating_modifiers} rows are the record, and
     * each carries its own deterministic inputs and policy version. {@link #modelGrade} is NEVER
     * touched by a modifier.</p>
     */
    private Integer modifierNotches;

    /**
     * The LAST named human to move the grade of record by ANY path — an override
     * ({@code overriddenBy}) or a confirmed rating modifier. {@link #overriddenBy} alone could not
     * carry the modifier path: a modifier is not an override (it must not set the override
     * metadata, the escalation flag or the legacy notch field), yet the maker-checker rule on the
     * rating confirm is the same either way — nobody signs off a grade they themselves moved.
     * Null when only the engine has ever set the grade of record.
     */
    @Column(length = 120)
    private String gradeMovedBy;

    // ---- confirmation gate ----
    private boolean confirmed;
    private String confirmedBy;
    private Instant confirmedAt;

    // ---- configurable, parameter-routed scoring approval (additive, all nullable) ----
    // Resolved from the SCORING_APPROVAL_POLICY master when the rating is scored/overridden.
    // approvalRequired/requiredAuthority route a RATING_APPROVAL work-item and gate the confirm
    // authority; approvalStatus tracks PENDING_APPROVAL | APPROVED | NOT_REQUIRED. All names are
    // SQLite-reserved-word-safe. `confirmed` remains the unchanged downstream signal (== approved).
    private Boolean approvalRequired;

    @Column(length = 30)
    private String requiredAuthority;

    @Column(length = 20)
    private String approvalStatus;

    // ---- calibration pins (risk V109.15): the packs this row was rated under ----
    // Every pin is NULLABLE: a row written before V109.15 carries only what its provenance text could
    // truthfully be parsed into (pin_basis BACKFILLED), and NULL means "not recorded", never "none".
    // Activating a new pack version changes no pin and no figure on an existing row: an override or
    // a confirmed modifier remaps PD through the PINNED RATING_PD_MAP (PinnedPdPackResolver), and only
    // a new scoring run (POST /rate) writes a row pinned to whatever is active then.

    /** Jurisdiction of the credit inputs the row was scored on (scopes the calibration preview). */
    @Column(length = 20)
    private String jurisdiction;

    /**
     * config-service id of the RATING_PD_MAP this row's PD of record was last mapped through. Null
     * for the built-in fallback (version 0 is not a pack) and for backfilled rows (the provenance
     * text carries no id).
     */
    private Long pdPackId;

    /** Code of that RATING_PD_MAP (the built-in fallback reads {@code fallback_rating_pd_map}). */
    @Column(length = 100)
    private String pdPackCode;

    /** Its version; 0 = ConfigClient's built-in outage fallback table. */
    private Integer pdPackVersion;

    /** The LGD_MAP used at scoring (code + version; version 0 = built-in fallback). */
    @Column(length = 100)
    private String lgdPackCode;

    private Integer lgdPackVersion;

    /**
     * The SCORECARD pack that actually scored the row, or ({@code BUILT_IN}, 0) when RatingEngine
     * scored on its built-in constants (config down or the pack malformed).
     */
    @Column(length = 100)
    private String scorecardPackCode;

    private Integer scorecardPackVersion;

    /** The model-of-record key, only when {@code gradeSource == MODEL_OF_RECORD}; null otherwise. */
    @Column(length = 80)
    private String modelKey;

    /**
     * The model instance's resolved MODEL_DEFINITION version at rating time, only for a
     * model-of-record row. Under owner decision 17 the definition version FLOATS: the instance's
     * composite may have been computed under an earlier version (no recorded version pins that
     * computation), which the breakdown's {@code modelOfRecordPin} block states alongside the
     * definition version resolved for the grade-of-record decision.
     */
    private Integer modelVersion;

    /**
     * Where the PD calibration came from: BUILT_IN (version 0) | PARTIAL_PACK (an active pack missing
     * a grade — per-grade fallback kept, never swapped whole) | AUTOSCORING (the pack carries the
     * config-half import evidence) | RULE_PACK (a hand-authored governed pack). Null on a backfilled
     * row, where the text cannot tell these apart.
     */
    @Column(length = 40)
    private String calibrationSource;

    /** The source's own reference, verbatim (Auto-scoring: the revision id); null otherwise. */
    @Column(length = 120)
    private String calibrationRef;

    /**
     * STAMPED (written by RiskService.rate) | BACKFILLED (risk V109.15) | STAMPED_ON_MOVE (a legacy row
     * whose PD pin was written by a later override / modifier; its LGD / scorecard / model pins, if
     * any, keep their BACKFILLED origin).
     */
    @Column(length = 20)
    private String pinBasis;

    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 8000)
    private Map<String, Object> scoreBreakdown;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;
}
