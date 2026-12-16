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

import java.time.Instant;

/**
 * An OVERRIDE of the external grade of record, or a FALLBACK to Helix's own confirmed rating when the bank's system
 * has insufficient data or is unavailable (roadmap D1). Maker-checker: {@link #proposedBy} documents the reason,
 * a different person ({@link #decidedBy}) authorises it, and only an AUTHORISED row is ever on record — flagged
 * EXTERNAL_OVERRIDE / FALLBACK_INTERNAL wherever the rating of record is shown. The figures it puts on record are
 * snapshotted here at proposal (an override's PD remapped through the external grade's pinned RATING_PD_MAP; a
 * fallback's grade / PD / LGD / EAD copied from the confirmed Helix row), so nothing later moves them. A newer
 * ingested external grade supersedes it.
 */
@Entity
@Table(name = "external_rating_authorisations", indexes = {
        @Index(name = "idx_ext_rating_auth_app", columnList = "applicationReference")
})
@Getter
@Setter
public class ExternalRatingAuthorisation {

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
    private String systemCode;

    /** OVERRIDE · FALLBACK. */
    @Column(nullable = false, length = 20)
    private String kind;

    private Long externalRatingId;

    private Long internalRatingId;

    @Column(length = 64)
    private String requestId;

    @Column(length = 5)
    private String proposedGrade;

    @Column(nullable = false, length = 5)
    private String grade;

    @Column(nullable = false)
    private double pd;

    @Column(length = 60)
    private String pdSource;

    @Column(nullable = false)
    private double lgd;

    @Column(nullable = false)
    private double ead;

    @Column(nullable = false, length = 60)
    private String reasonCode;

    @Column(nullable = false, length = 2000)
    private String reason;

    /** PROPOSED · AUTHORISED · REJECTED · SUPERSEDED. */
    @Column(nullable = false, length = 20)
    private String status;

    @Column(nullable = false, length = 120)
    private String proposedBy;

    private Instant proposedAt;

    @Column(length = 120)
    private String decidedBy;

    private Instant decidedAt;

    @Column(length = 1000)
    private String decisionNote;

    @Column(length = 400)
    private String supersededReason;
}
