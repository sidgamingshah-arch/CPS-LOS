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
 * A post's row is written {@code IN_FLIGHT} in the claim's own transaction, before any byte is sent, and its outcome is
 * written once, by the mark that follows the answer — or, when the instance stopped (or its mark failed) and the lease
 * expired, as {@code OUTCOME_UNKNOWN} by the next claim before anything is posted again (an answer that still arrives
 * after that is kept on the same row — its outcome stays {@code OUTCOME_UNKNOWN}, the reason starts {@code LATE_ANSWER
 * <verdict>}, its HTTP status, sha256 and evidence are recorded — and changes nothing else). A post whose delivery an
 * acknowledgement decided while it was under way, and whose mark never came, is recorded {@code OUTCOME_UNKNOWN} by a
 * pass once the longest lease has passed. So every post the CBS may have received has its row, and the running
 * {@code attemptNo} is never reused. Rows are never deleted.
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

    /** The delivery's running attempt number (never reset by a requeue): the highest so far + 1, taken at the claim. */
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
