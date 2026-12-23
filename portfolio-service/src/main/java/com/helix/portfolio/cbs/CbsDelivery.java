package com.helix.portfolio.cbs;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.time.Instant;

/**
 * Theme Q: one delivery of one export batch to one CBS endpoint — the outbox row. Unique on (endpoint, batch
 * idempotency key); the {@code payloadSha256} pin is the sha256 of the stored {@code export_batches.envelope} text,
 * taken at enqueue and re-checked before every post. Its status is the delivery's only state: the export batch itself is
 * never changed ({@code ExportBatch.status} stays GENERATED).
 */
@Entity
@Table(name = "cbs_deliveries")
@Getter
@Setter
public class CbsDelivery {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 40)
    private String endpointCode;

    @Column(nullable = false, length = 160)
    private String idempotencyKey;

    @Column(nullable = false)
    private Long exportBatchId;

    /** {@code <destination>:<feedType>}, e.g. CORE_BANKING:LIMIT_SANCTION. */
    @Column(nullable = false, length = 80)
    private String feed;

    @Column(nullable = false, length = 20)
    private String asOf;

    @Column(nullable = false, length = 64)
    private String payloadSha256;

    @Column(nullable = false, length = 30)
    private String status;

    /** Attempts since the row was enqueued or last requeued (compared with the record's maxAttempts). */
    @Column(nullable = false)
    private int attempts;

    private Instant nextAttemptAt;

    @Column(length = 2000)
    private String lastReason;

    @Column(length = 200)
    private String cbsReference;

    private Integer recordsAccepted;

    private Integer recordsRejected;

    /** The CBS's errors[], as the JSON text it sent (never parsed into a figure). */
    @Column(length = 20000)
    private String errors;

    /** ASYNC: when an AWAITING_ACK row becomes overdue (RECEIVED time + ackTimeoutHours). */
    private Instant ackOverdueAt;

    @Column(length = 120)
    private String requeuedBy;

    @Column(length = 2000)
    private String requeueReason;

    @Column(nullable = false)
    private Instant createdAt;

    private Instant updatedAt;
}
