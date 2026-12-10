package com.helix.origination.entity;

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
 * One downstream post of an origination lifecycle act (LIFECYCLE-PLAN §3.4), written in the SAME transaction as
 * the act (V106.6). {@code target} is {@code WORKFLOW_EVIDENCE} (workflow's evidence endpoint) or
 * {@code DECISION_WITHDRAWN} (decision-service's withdrawn callback). {@code status} is PENDING (to be delivered),
 * DELIVERED, REFUSED (a 4xx: permanent, never retried) or FAILED (5xx / timeout past the maximum attempts).
 */
@Entity
@Table(name = "lifecycle_outbox")
@Getter
@Setter
public class LifecycleOutboxRow {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(name = "application_ref", nullable = false, length = 30)
    private String applicationRef;

    @Column(nullable = false, length = 30)
    private String target;

    @Column(nullable = false, length = 40)
    private String act;

    @Column(name = "evidence_ref", length = 80)
    private String evidenceRef;

    @Column(nullable = false, length = 20)
    private String status = "PENDING";

    @Column(nullable = false)
    private int attempts;

    @Column(name = "next_attempt_at")
    private Instant nextAttemptAt;

    @Column(name = "last_attempt_at")
    private Instant lastAttemptAt;

    @Column(name = "last_http_status")
    private Integer lastHttpStatus;

    @Column(name = "last_error", length = 1000)
    private String lastError;

    @Column(length = 200)
    private String outcome;

    @Column(name = "created_at")
    private Instant createdAt;

    @Column(name = "delivered_at")
    private Instant deliveredAt;
}
