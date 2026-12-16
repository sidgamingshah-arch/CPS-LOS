package com.helix.risk.entity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Lob;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.time.Instant;

/**
 * One grade INGESTED from the bank's own rating system (roadmap D1), through the canonical
 * Envelope → Connector → IngestionGuard path (idempotent on {@code (INTERNAL_RATING_SYSTEM, idempotencyKey)}).
 *
 * <p>{@link #systemGrade} is the system's own scale value, verbatim. {@link #mappedGrade} is its master-ladder
 * equivalent per the governed {@code gradeEquivalence}, or NULL (UNMAPPED) — an unmapped grade is kept and shown,
 * and is never a rating of record. {@link #pdMapSnapshot} is the grade-to-PD map of the RATING_PD_MAP active at
 * ingestion ({@link #pdPackCode} v{@link #pdPackVersion}): the CALIBRATION PIN an authorised override remaps
 * through, so activating a new pack never moves an external rating of record. Whether this row IS the rating of
 * record is decided at read time by the jurisdiction's governed mode, never stored here.</p>
 */
@Entity
@Table(name = "external_ratings", indexes = {
        @Index(name = "idx_ext_ratings_app", columnList = "applicationReference"),
        @Index(name = "idx_ext_ratings_cp", columnList = "counterpartyRef")
})
@Getter
@Setter
public class ExternalRating {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 30)
    private String applicationReference;

    @Column(length = 40)
    private String counterpartyRef;

    @Column(length = 20)
    private String jurisdiction;

    @Column(length = 40)
    private String segment;

    @Column(nullable = false, length = 40)
    private String systemCode;

    @Column(length = 64)
    private String requestId;

    @Column(nullable = false, length = 120)
    private String externalRef;

    @Column(nullable = false, length = 200)
    private String idempotencyKey;

    @Column(nullable = false, length = 40)
    private String systemGrade;

    @Column(length = 5)
    private String mappedGrade;

    private Double pd;

    /** EXTERNAL_SYSTEM (the system's own PD) · RATING_PD_MAP (the pinned pack, for the mapped grade) · null. */
    @Column(length = 40)
    private String pdSource;

    @Column(length = 100)
    private String pdPackCode;

    private Integer pdPackVersion;

    /** JSON {grade: pd} of the pinned RATING_PD_MAP over the master ladder. */
    @Column(length = 2000)
    private String pdMapSnapshot;

    private Double lgd;

    /** EXTERNAL_SYSTEM · LGD_MAP (Helix's grade-independent LGD for the deal, pinned below). */
    @Column(length = 40)
    private String lgdSource;

    @Column(length = 100)
    private String lgdPackCode;

    private Integer lgdPackVersion;

    private Double ead;

    @Lob
    private String rationale;

    @Column(length = 30)
    private String approvalStatus;

    @Column(length = 120)
    private String approvedBy;

    private Instant ratedAt;

    @Column(length = 60)
    private String modelVersion;

    @Column(length = 80)
    private String vendor;

    @Column(length = 20)
    private String payloadVersion;

    /** SYNC_RESPONSE · INBOUND_PUSH. */
    @Column(nullable = false, length = 20)
    private String receivedVia;

    @Column(length = 120)
    private String receivedBy;

    private Instant receivedAt;

    @Column(length = 64)
    private String rawSha256;

    /** Helix's own grade of record (the challenger) when this grade arrived, and its rating row. */
    @Column(length = 5)
    private String challengerGrade;

    private Long challengerRatingId;

    /** CURRENT · SUPERSEDED (a later grade for the same deal arrived). */
    @Column(nullable = false, length = 20)
    private String status = "CURRENT";

    private Instant supersededAt;
}
