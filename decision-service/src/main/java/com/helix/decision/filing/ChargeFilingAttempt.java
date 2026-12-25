package com.helix.decision.filing;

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
 * U4 lane a: one post of a charge filing (append-only). The answer's bytes are never kept here: {@code responseSha256}
 * names them and {@code evidenceDocId} is the DMS document that holds them. Written {@code IN_FLIGHT} by the claim
 * before any byte is sent; its outcome is written once by the mark, or {@code OUTCOME_UNKNOWN} by the next claim after
 * the lease (an answer that still comes is kept on the row as {@code LATE_ANSWER <verdict>} and applied to nothing).
 */
@Entity
@Table(name = "charge_filing_attempts")
@Getter
@Setter
public class ChargeFilingAttempt {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long filingId;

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
