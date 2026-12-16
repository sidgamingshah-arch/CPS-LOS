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
import org.hibernate.annotations.CreationTimestamp;

import java.time.Instant;

/**
 * An RM ownership transfer of one counterparty (PRD §1; RM reassignment, owner decision 2026-12-02). Three modes:
 * ASSIGN — the owning RM hands it over, the receiving RM accepts; CLAIM — an RM asks to take it over, the owning RM
 * (or an RM head) accepts, never the claimer; REASSIGN — an RM head moves it because the owner is unavailable or has
 * left, the receiving RM accepts. The counterparty's {@code rmId} moves only on the acceptance.
 */
@Entity
@Table(name = "ownership_assignments", indexes = {
        @Index(name = "idx_ownership_cp", columnList = "counterpartyId"),
        @Index(name = "idx_ownership_batch", columnList = "batchRef"),
        @Index(name = "idx_ownership_status", columnList = "status")
})
@Getter
@Setter
public class OwnershipAssignment {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long counterpartyId;

    private String fromRm;

    @Column(nullable = false)
    private String toRm;

    @Column(nullable = false, length = 20)
    private String mode;                // ASSIGN | CLAIM | REASSIGN

    @Column(nullable = false, length = 20)
    private String status;              // PENDING | ACCEPTED | REJECTED | SUPERSEDED

    /** REASSIGN only: RM_UNAVAILABLE | RM_LEFT_ORGANISATION | PORTFOLIO_REBALANCE. NULL on legacy rows. */
    @Column(length = 40)
    private String reason;

    /** The book reassignment this row belongs to, else NULL. */
    @Column(length = 40)
    private String batchRef;

    private String requestedBy;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant requestedAt;

    private Instant decidedAt;
    /** Who accepted / rejected it, or the RM head whose reassignment superseded it. NULL on legacy rows. */
    private String decidedBy;
    private String note;
}
