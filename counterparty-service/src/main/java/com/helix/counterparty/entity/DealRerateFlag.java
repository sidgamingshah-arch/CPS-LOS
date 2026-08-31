package com.helix.counterparty.entity;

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
 * A deal flagged as needing re-rating / re-spreading / review because the obligor's segment
 * changed underneath it (R10-F).
 *
 * <p>This is the ONLY thing a segment reclassification does to a deal. It never re-grades, never
 * re-spreads and never touches the authoritative {@code Rating} / {@code CapitalResult} /
 * {@code PricingResult} in risk-service — those stay byte-identical until a named human re-runs
 * them. The flag is the signal that they are now derived from a superseded segment.</p>
 *
 * <p><b>Cross-service shape.</b> The flag is stored HERE, in counterparty-service, and published
 * as a read ({@code GET /api/rerate-flags}) that risk-service / origination-service consult. It is
 * deliberately not a write into their tables: the segment is counterparty data, so the counterparty
 * service owns the record of "this deal's segment basis is stale", and a consuming service reads it
 * rather than having its rows mutated from outside.</p>
 */
@Entity
@Table(name = "deal_rerate_flags", indexes = {
        @Index(name = "idx_reflag_cp", columnList = "counterpartyId"),
        @Index(name = "idx_reflag_app", columnList = "applicationRef"),
        @Index(name = "idx_reflag_status", columnList = "status")
})
@Getter
@Setter
public class DealRerateFlag {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long counterpartyId;

    @Column(nullable = false, length = 30)
    private String counterpartyRef;

    @Column(nullable = false, length = 30)
    private String applicationRef;

    /** The deal's status when the flag was raised (Enums.ApplicationStatus name). */
    @Column(length = 30)
    private String applicationStatus;

    /**
     * RE_RATE | RE_SPREAD | REVIEW. RE_RATE/RE_SPREAD are raised on a pre-decision deal whose
     * scorecard / financial template must be re-resolved; REVIEW is raised on an already-decided
     * deal whose approved rating stands and is carried into the next credit review instead.
     */
    @Column(nullable = false, length = 20)
    private String flagType;

    /** OPEN | CLEARED. */
    @Column(nullable = false, length = 20)
    private String status = "OPEN";

    @Column(length = 60)
    private String fromSegment;

    @Column(length = 60)
    private String toSegment;

    @Column(nullable = false, length = 1000)
    private String reason;

    @Column(nullable = false, length = 60)
    private String raisedBy;

    @Column(nullable = false)
    private Instant raisedAt;

    @Column(length = 60)
    private String clearedBy;

    private Instant clearedAt;

    @Column(length = 1000)
    private String clearNote;

    /** The {@link SegmentReclassification} that raised this flag. */
    private Long reclassificationId;
}
