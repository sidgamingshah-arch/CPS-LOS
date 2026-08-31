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

import java.time.Instant;
import java.util.List;
import java.util.Map;

/**
 * A rating MODIFIER: a deterministic, policy-bounded notch adjustment to the grade of record —
 * parent / government / guarantee support uplift, or a credit-policy notch up/down (PRD §5).
 *
 * <p><b>Governance shape.</b> Computing a modifier persists a {@code PROPOSED} row and moves
 * NOTHING. A named human then CONFIRMS it (maker ≠ checker), and only that confirm applies the
 * adjustment to {@link Rating#getFinalGrade()} plus the PD remap through the RATING_PD_MAP pack —
 * exactly the path a rating override already takes, via
 * {@code RiskService.applyGradeOfRecordMovement}. {@link Rating#getModelGrade()} is never touched by
 * anything on this path: the model's own opinion stays intact, so the override-rate /
 * model-monitoring signals keep measuring what they claim to measure.</p>
 *
 * <p>Every figure on the row is derived from config (the {@code RATING_MODIFIER_POLICY} master,
 * whose record key + version are pinned here) and from real deal data (the deal's participants /
 * structure, the parent's authoritative rating). {@link #inputs} carries that deterministic input
 * set verbatim, so the movement is reproducible and reviewable long after the fact. No AI touches
 * this row.</p>
 *
 * <p>A row is {@code SUPERSEDED} when a later OVERRIDE sets the grade of record absolutely: the
 * uplift it granted no longer affects any figure, so it must stop consuming cumulative headroom (see
 * {@code RiskService.supersedeConfirmedModifiers}). Nothing is ever deleted.</p>
 */
@Entity
@Table(name = "rating_modifiers", indexes = {
        @Index(name = "idx_ratingmod_app", columnList = "applicationReference"),
        @Index(name = "idx_ratingmod_rating", columnList = "ratingId"),
        @Index(name = "idx_ratingmod_status", columnList = "status")
})
@Getter
@Setter
public class RatingModifier {

    /** The modifier kinds — the three support sources plus the credit-policy notch. */
    public static final List<String> KINDS = List.of(
            "PARENT_SUPPORT", "GOVERNMENT_SUPPORT", "GUARANTEE_SUPPORT", "CREDIT_POLICY");

    public static final String PROPOSED = "PROPOSED";
    public static final String CONFIRMED = "CONFIRMED";
    public static final String REJECTED = "REJECTED";
    /** Confirmed, then made irrelevant by a later override of the grade of record. */
    public static final String SUPERSEDED = "SUPERSEDED";

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 30)
    private String applicationReference;

    /** The rating row this modifier attaches to — a re-score invalidates it (see the service). */
    @Column(nullable = false)
    private Long ratingId;

    /** PARENT_SUPPORT | GOVERNMENT_SUPPORT | GUARANTEE_SUPPORT | CREDIT_POLICY. */
    @Column(nullable = false, length = 24)
    private String kind;

    /** PROPOSED | CONFIRMED | REJECTED | SUPERSEDED. */
    @Column(nullable = false, length = 12)
    private String status = PROPOSED;

    /**
     * The GRANTED signed notch adjustment in the CANONICAL convention
     * ({@link com.helix.risk.service.MasterScale#downgradeNotches}): positive = DOWNGRADE,
     * negative = uplift. This is the value the confirm applies — already capped by policy.
     */
    @Column(nullable = false)
    private int notchAdjustment;

    /** What the deterministic computation asked for BEFORE the policy caps were applied. */
    @Column(nullable = false)
    private int requestedNotches;

    /** True when a policy cap (per-kind, cumulative, model distance, or the IG boundary) bit. */
    @Column(nullable = false)
    private boolean capApplied;

    /** UPGRADE | DOWNGRADE — the human-readable direction of {@link #notchAdjustment}. */
    @Column(nullable = false, length = 10)
    private String direction;

    /** The grade of record when the modifier was proposed (the confirm re-checks it). */
    @Column(nullable = false, length = 5)
    private String gradeBefore;

    /** The grade the confirm would (and, once CONFIRMED, did) make the grade of record. */
    @Column(nullable = false, length = 5)
    private String gradeAfter;

    /** The model grade at propose time — recorded to PROVE it never moved. */
    @Column(nullable = false, length = 5)
    private String modelGradeAtPropose;

    @Column(nullable = false)
    private double pdBefore;

    /** The PD remapped through RATING_PD_MAP on confirm; null while PROPOSED / REJECTED. */
    private Double pdAfter;

    /** For CREDIT_POLICY: the policy reason code the notch came from. */
    @Column(length = 40)
    private String reasonCode;

    @Column(length = 1000)
    private String note;

    /**
     * The credit enhancements this modifier BANKED — one stable key per participant it took credit
     * for ({@code externalRef} where captured, else the upper-cased name). A later modifier of a
     * DIFFERENT kind must not re-bank the same guarantee: a single sovereign guarantee cannot pay
     * for a government uplift and a commercial-guarantee uplift at the same time. Empty for
     * CREDIT_POLICY and PARENT_SUPPORT, which bank no participant.
     */
    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 2000)
    private List<String> creditedParties;

    // ---- policy provenance: which master record, at which version, decided every figure ----

    @Column(nullable = false, length = 40)
    private String policyMasterType;

    @Column(nullable = false, length = 60)
    private String policyRecordKey;

    @Column(length = 20)
    private String policyJurisdiction;

    @Column(nullable = false)
    private int policyVersion;

    /** The deterministic inputs the notch was computed from (real deal data + policy figures). */
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 8000)
    private Map<String, Object> inputs;

    // ---- named humans on every transition ----

    @Column(nullable = false, length = 120)
    private String proposedBy;

    private Instant proposedAt;

    @Column(length = 120)
    private String confirmedBy;

    private Instant confirmedAt;

    @Column(length = 120)
    private String rejectedBy;

    private Instant rejectedAt;

    @Column(length = 1000)
    private String decisionNote;

    /** Set when a later override made a CONFIRMED modifier irrelevant. */
    private Instant supersededAt;

    @Column(length = 200)
    private String supersededReason;
}
