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
import org.hibernate.annotations.UpdateTimestamp;

import java.time.Instant;
import java.time.LocalDate;

/**
 * A <b>risk-entity manual reference</b> recorded against a rating — an external rating
 * agency opinion, a committee note, a regulator/inspection reference, a peer or internal
 * memo — captured as FIRST-CLASS, AUDITED, QUERYABLE data rather than as free text buried
 * in an override note.
 *
 * <p>Why it is its own entity: the pre-existing places to put this were
 * {@code Rating.overrideNote} (a 255-char string that only exists when the grade was
 * overridden) and the narrative sections of a {@link RiskNote}. Neither is queryable,
 * neither carries the reference's own type / source / as-of date, and neither can be
 * withdrawn without rewriting the record it lives in.</p>
 *
 * <p><b>Advisory invariant.</b> A reference is a RECORD ABOUT a rating. It quotes a
 * read-only snapshot of the grade / PD / model score it was recorded against and writes
 * nothing back — the authoritative {@link Rating} is byte-identical before and after.</p>
 */
@Entity
@Table(name = "rating_references", indexes = {
        @Index(name = "idx_ratingref_app", columnList = "applicationReference"),
        @Index(name = "idx_ratingref_status", columnList = "status")
})
@Getter
@Setter
public class RatingReference {

    public static final String RECORDED = "RECORDED";
    public static final String WITHDRAWN = "WITHDRAWN";

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 30)
    private String applicationReference;

    /** The rating row the reference was recorded against (read-only linkage). */
    private Long ratingId;

    /**
     * EXTERNAL_RATING | COMMITTEE_NOTE | REGULATORY_REFERENCE | INTERNAL_MEMO |
     * PEER_REFERENCE | BUREAU_REPORT — validated against the {@code RATING_REFERENCE_TYPE}
     * master when configured, else the built-in canonical set.
     */
    @Column(nullable = false, length = 40)
    private String referenceType;

    /** Short label, e.g. {@code CRISIL AA-/Stable}. */
    @Column(length = 200)
    private String referenceLabel;

    /** The reference's own identifier / value, e.g. an agency report number or grade. */
    @Column(length = 200)
    private String referenceValue;

    /** Who issued it — agency, committee, regulator, author. */
    @Column(length = 160)
    private String referenceSource;

    /** The reference's own as-of date (not the date it was captured). */
    private LocalDate referenceAsOf;

    /** Mandatory: why this reference is relevant to the rating. */
    @Column(nullable = false, length = 2000)
    private String justification;

    @Column(nullable = false, length = 16)
    private String status = RECORDED;

    @Column(nullable = false, length = 80)
    private String recordedBy;

    @Column(length = 80)
    private String withdrawnBy;

    private Instant withdrawnAt;

    @Column(length = 400)
    private String withdrawalReason;

    // ---- authoritative rating snapshot at record time (READ-ONLY, never written back) ----
    @Column(length = 5)
    private String gradeSnapshot;

    private double pdSnapshot;

    private double modelScoreSnapshot;

    /** Always true — a reference informs a human; it is never a figure. */
    @Column(nullable = false)
    private boolean advisory = true;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;

    @UpdateTimestamp
    private Instant updatedAt;
}
