package com.helix.limit.entity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.math.BigDecimal;
import java.time.Instant;

/**
 * Theme Q A2: the cancellation of one facility's limit line (and its sublimits). A person's request is REQUESTED until
 * a different person approves (CANCELLED) or rejects (REJECTED) it; the facility-closure door of decision-service
 * writes a CANCELLED row directly, source FACILITY_CLOSURE, keyed by the closure's reference. Append-only in spirit:
 * a decided row is never changed again.
 */
@Entity
@Table(name = "limit_cancellations")
@Getter
@Setter
public class LimitCancellation {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(length = 40)
    private String cancellationRef;          // LCN-<id>

    @Column(nullable = false, length = 60)
    private String applicationRef;

    @Column(nullable = false, length = 60)
    private String facilityRef;

    @Column(nullable = false)
    private Long limitNodeId;

    @Column(nullable = false, length = 30)
    private String nodeReference;

    @Column(nullable = false, length = 30)
    private String cif;

    @Column(nullable = false, length = 20)
    private String status;                   // REQUESTED | CANCELLED | REJECTED

    @Column(nullable = false, length = 30)
    private String source;                   // PERSON | FACILITY_CLOSURE

    @Column(length = 60)
    private String sourceRef;                // the facility closure's reference (FCL-<id>), FACILITY_CLOSURE only

    @Column(nullable = false, length = 400)
    private String reason;

    @Column(nullable = false, length = 120)
    private String requestedBy;

    @Column(nullable = false)
    private Instant requestedAt;

    @Column(length = 120)
    private String decidedBy;

    private Instant decidedAt;

    @Column(length = 400)
    private String decisionNote;

    @Column(length = 8)
    private String currency;

    @Column(precision = 22, scale = 2)
    private BigDecimal sanctionedAmount;

    @Column(precision = 22, scale = 2)
    private BigDecimal baseAmount;

    @Column(precision = 22, scale = 2)
    private BigDecimal releasedReserved;     // base currency, summed over the subtree

    @Column(length = 2000)
    private String closedNodes;              // the node references closed, comma-separated
}
