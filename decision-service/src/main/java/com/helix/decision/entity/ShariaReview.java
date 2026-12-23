package com.helix.decision.entity;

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
 * Theme T: one convened Sharia-board round of an Islamic deal (decision V99.8.250). It pins what the board reviews: the
 * price of record ACCEPTED under D-L2 ({@code pricingId} / {@code pricingAcceptedBy}) and a fingerprint of the
 * facilities (id, type, amount, currency, tenor). The verdict is never stored here: {@code ShariaReviewService} derives
 * it on every read from the engine's round (the vote of record) and these pins. Append-only; unique on
 * (reference, round).
 */
@Entity
@Table(name = "sharia_reviews", indexes = {
        @Index(name = "ux_sharia_reviews_round", columnList = "applicationReference, roundNo", unique = true),
        @Index(name = "idx_sharia_reviews_amendment", columnList = "amendmentId")})
@Getter
@Setter
public class ShariaReview {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 60)
    private String applicationReference;

    @Column(name = "round_no", nullable = false)
    private int roundNo;

    @Column(nullable = false, length = 40)
    private String stageKey;

    /** MURABAHA · IJARA · MUSHARAKA (helix-common IslamicContract), comma-joined when the deal holds several. */
    @Column(nullable = false, length = 40)
    private String contract;

    @Column(length = 400)
    private String facilityTypes;

    @Column(nullable = false)
    private int quorum;

    @Column(nullable = false, length = 120)
    private String convenedBy;

    @Column(nullable = false)
    private Long pricingId;

    @Column(nullable = false, length = 120)
    private String pricingAcceptedBy;

    @Column(nullable = false, length = 80)
    private String structureFingerprint;

    /** The engine's entry stamp of the round this row convened (the round its votes belong to). */
    private Long entryStamp;

    /**
     * Theme T3: NULL = the LIFECYCLE round the workflow engine votes on (week 3); AMENDMENT (with {@link #amendmentId})
     * or REREVIEW = a decision-local round after the credit decision, voted here.
     */
    @Column(length = 20)
    private String kind;

    /** Theme T3: the facility amendment an AMENDMENT round reviews. */
    private Long amendmentId;

    /** Theme T3: concession-fingerprint/1 over the APPROVED pricing concessions; NULL on a week-3 row. */
    @Column(length = 80)
    private String concessionFingerprint;

    @Column(length = 1000)
    private String note;

    @CreationTimestamp
    private Instant createdAt;
}
