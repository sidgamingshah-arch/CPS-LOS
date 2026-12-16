package com.helix.risk.entity;

import jakarta.persistence.Column;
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

/**
 * APPEND-ONLY rating history: one immutable row per grade-affecting transition of the authoritative
 * rating (PROPOSED on a scoring run, OVERRIDDEN on a human notch move, CONFIRMED on the approval
 * gate).
 *
 * <p><b>Why this table exists.</b> {@code ratings} is the persisted STATE: {@code RiskService.rate()}
 * inserts a new row per scoring run, but {@code overrideRating()} and {@code confirmRating()} UPDATE
 * the latest row in place. A second override therefore overwrote {@code finalGrade} /
 * {@code reasonCode} / {@code overriddenBy} and the first override became unrecoverable from the
 * table — the trail had to be reconstructed by merging the {@code audit_events} rows, and an audit
 * event is a narrative, not a schema. This table is the schema: every movement, keyed on the
 * application AND the obligor, with an as-of timestamp, and never mutated after write. There is
 * deliberately no setter-driven update path and no delete path anywhere in this service.</p>
 *
 * <p><b>Sign convention.</b> {@link #notchMovement} is
 * {@code MasterScale.downgradeNotches(fromGrade, toGrade)} = {@code index(to) - index(from)}:
 * <b>positive = DOWNGRADE</b> (down the AAA..D ladder), negative = upgrade, 0 = no move. That is
 * byte-identical to portfolio-service {@code GradeLadder.downgradeNotches} and to the
 * rating-transition-matrix cell's {@code notches}, so a notch number means the same thing on both
 * sides of the wire. It is measured against the grade of record IMMEDIATELY BEFORE the transition —
 * never against the never-updated {@code Rating.modelGrade} (which is what the legacy, inverted
 * {@code Rating.overrideNotches} does).</p>
 *
 * <p>Deterministic throughout: no AI writes here, and the figures ({@link #pd}, {@link #modelScore},
 * {@link #ead}) are copied verbatim from the authoritative {@link Rating} row at the moment of the
 * transition — a snapshot, never a recomputation.</p>
 */
@Entity
@Table(name = "rating_history", indexes = {
        @Index(name = "idx_rating_hist_app", columnList = "applicationReference"),
        @Index(name = "idx_rating_hist_cp", columnList = "counterpartyRef"),
        @Index(name = "idx_rating_hist_at", columnList = "occurredAt")
})
@Getter
@Setter
public class RatingHistory {

    /** A deterministic scoring run produced (or re-produced) the grade of record. */
    public static final String EVENT_PROPOSED = "PROPOSED";
    /** A named human moved the grade of record off the model grade. */
    public static final String EVENT_OVERRIDDEN = "OVERRIDDEN";
    /** A named approver confirmed the grade of record (moves no grade — {@code notchMovement} 0). */
    public static final String EVENT_CONFIRMED = "CONFIRMED";

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 30)
    private String applicationReference;

    /**
     * The OBLIGOR. Nullable because a transition on a rating row written before
     * {@code Rating.counterpartyRef} existed has no truthful obligor to stamp; absent means
     * "unknown", never "no obligor".
     */
    @Column(length = 40)
    private String counterpartyRef;

    @Column(nullable = false, length = 40)
    private String segment;

    /**
     * Jurisdiction of record at the transition, carried so a period-over-period matrix can be
     * scoped exactly like the origination→current one. Nullable: {@code confirmRating()} holds no
     * credit-inputs snapshot, so a confirm carries the value forward from the application's
     * previous history row and is null only when nothing preceded it.
     */
    @Column(length = 20)
    private String jurisdiction;

    /** {@link #EVENT_PROPOSED} | {@link #EVENT_OVERRIDDEN} | {@link #EVENT_CONFIRMED}. */
    @Column(nullable = false, length = 20)
    private String eventType;

    /** Grade of record immediately BEFORE this transition; null for a deal's first ever rating. */
    @Column(length = 5)
    private String fromGrade;

    /** Grade of record AFTER this transition — the authoritative grade, copied verbatim. */
    @Column(nullable = false, length = 5)
    private String toGrade;

    /**
     * Signed ladder movement {@code fromGrade -> toGrade}, canonical convention:
     * positive = DOWNGRADE, negative = upgrade, 0 = no move (also 0 when {@code fromGrade} is null,
     * i.e. a first rating has nothing to move from).
     */
    @Column(nullable = false)
    private int notchMovement;

    /** The scorecard / model-of-record grade on the underlying rating row — provenance, not a move. */
    @Column(length = 5)
    private String modelGrade;

    @Column(length = 60)
    private String reasonCode;

    @Column(length = 500)
    private String note;

    /** The NAMED actor: a human user for an override/confirm, {@code engine} for a scoring run. */
    @Column(nullable = false, length = 120)
    private String actor;

    /** HUMAN | SYSTEM — matches the actorType stamped on the paired audit event. */
    @Column(nullable = false, length = 20)
    private String actorType;

    /** Deterministic figure snapshot at the transition (copied from the rating row, never recomputed). */
    @Column(nullable = false)
    private double pd;

    @Column(nullable = false)
    private double modelScore;

    @Column(nullable = false)
    private double ead;

    // ---- calibration pins (risk V109.15) ----
    // A SNAPSHOT of the rating row's pins at this transition, copied verbatim in the same transaction
    // (CalibrationPin.copy) and never recomputed. Semantics as on Rating. A backfilled PROPOSED row
    // carries the SCORING-time PD pin even when the rating row was later moved by a human.

    private Long pdPackId;

    @Column(length = 100)
    private String pdPackCode;

    private Integer pdPackVersion;

    @Column(length = 100)
    private String lgdPackCode;

    private Integer lgdPackVersion;

    @Column(length = 100)
    private String scorecardPackCode;

    private Integer scorecardPackVersion;

    @Column(length = 80)
    private String modelKey;

    private Integer modelVersion;

    @Column(length = 40)
    private String calibrationSource;

    @Column(length = 120)
    private String calibrationRef;

    @Column(length = 20)
    private String pinBasis;

    /** The {@code ratings} row this transition acted on, for provenance. */
    private Long ratingId;

    /** As-of timestamp. Stored truncated by SQLite, so order by (occurredAt, id) — never occurredAt alone. */
    @CreationTimestamp
    @Column(updatable = false, nullable = false)
    private Instant occurredAt;
}
