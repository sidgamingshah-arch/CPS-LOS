package com.helix.decision.filing;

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
 * U4 lane a: one charge filing — the bank's filing of the charge it holds over one collateral of a decided deal with
 * one registry (the central registry of security interests, or the companies registry), prepared by one person and
 * approved by another, then posted by the outbox. The row holds references, codes, dates, an amount and states ONLY:
 * no chargor name, address, registry message or other free text about a person. The payload that names the chargor
 * ({@code helix.charge-filing/1}) and every registry answer are documents in the DMS ({@link #payloadDocId}, the
 * attempts' evidence), so the deal's documents keep them; {@link #errorCodes} keeps the answer's error CODES only.
 * {@link #liveKey} is set while the filing is live (one per deal, collateral, registry kind and filing kind; unique on
 * both migration lines) and NULL once it ended (REJECTED, WITHDRAWN, REJECTED_BY_REGISTRY, PAYLOAD_CHANGED).
 */
@Entity
@Table(name = "charge_filings")
@Getter
@Setter
public class ChargeFiling {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    /** A random UUID taken before the payload is built: the payload's filingKey, the Idempotency-Key, the path. */
    @Column(nullable = false, length = 36)
    private String reference;

    @Column(nullable = false, length = 60)
    private String applicationRef;

    @Column(nullable = false)
    private Long collateralId;

    @Column(length = 60)
    private String counterpartyRef;

    @Column(length = 40)
    private String jurisdiction;

    @Column(nullable = false, length = 30)
    private String registryKind;

    @Column(nullable = false, length = 20)
    private String filingKind;

    /** ISO date, as the person stated it. */
    @Column(nullable = false, length = 20)
    private String chargeCreatedOn;

    @Column(nullable = false, precision = 22, scale = 4)
    private BigDecimal securedAmount;

    @Column(nullable = false, length = 3)
    private String currency;

    @Column(nullable = false)
    private Long instrumentDocId;

    @Column(nullable = false, length = 64)
    private String instrumentSha256;

    @Column(nullable = false)
    private Long payloadDocId;

    @Column(nullable = false, length = 64)
    private String payloadSha256;

    /** sha256 over every quoted fact, the instrument's sha256, the amount and the pinned rule. */
    @Column(nullable = false, length = 64)
    private String factsFingerprint;

    @Column(length = 60)
    private String ruleKey;

    private Integer ruleVersion;

    /** ISO date; NULL unless the deadline basis is RULE. */
    @Column(length = 20)
    private String dueDate;

    /** RULE | DEADLINE_NOT_GOVERNED | RULE_AMBIGUOUS. */
    @Column(nullable = false, length = 40)
    private String deadlineBasis;

    @Column(nullable = false, length = 30)
    private String status;

    @Column(length = 200)
    private String liveKey;

    /** The endpoint the filing was first posted to: every later post goes only there. */
    @Column(length = 40)
    private String endpointCode;

    @Column(nullable = false)
    private int attempts;

    private Instant nextAttemptAt;

    @Column(length = 2000)
    private String lastReason;

    @Column(length = 200)
    private String registryReference;

    @Column(length = 20)
    private String registeredOn;

    @Column(length = 2000)
    private String errorCodes;

    @Column(nullable = false, length = 120)
    private String preparedBy;

    @Column(nullable = false)
    private Instant preparedAt;

    @Column(length = 120)
    private String decidedBy;

    private Instant decidedAt;

    @Column(length = 2000)
    private String decideReason;

    @Column(length = 120)
    private String requeuedBy;

    @Column(length = 2000)
    private String requeueReason;

    private Instant taskMirroredAt;

    private Instant overdueNoticedAt;

    @Column(nullable = false)
    private Instant createdAt;

    private Instant updatedAt;
}
