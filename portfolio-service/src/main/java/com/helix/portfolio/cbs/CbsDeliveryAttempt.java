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
 * Theme Q: one post of a delivery (append-only) — or one asynchronous acknowledgement applied to it. The answer's bytes
 * are never kept here: {@code responseSha256} names them and {@code evidenceDocId} is the DMS document that holds them.
 */
@Entity
@Table(name = "cbs_delivery_attempts")
@Getter
@Setter
public class CbsDeliveryAttempt {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long deliveryId;

    /** The delivery's running attempt number (never reset by a requeue). */
    @Column(nullable = false)
    private int attemptNo;

    @Column(nullable = false)
    private Instant startedAt;

    private Instant finishedAt;

    @Column(length = 255)
    private String endpointHost;

    private Integer httpStatus;

    @Column(nullable = false, length = 40)
    private String outcome;

    @Column(length = 2000)
    private String reason;

    @Column(length = 64)
    private String responseSha256;

    private Long evidenceDocId;
}
