package com.helix.decision.entity;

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
 * U2 lane e: the waiver of one governed charge on one facility of a deal. PROPOSED by one person, then APPROVED or
 * REJECTED by a DIFFERENT one who is not the deal's RM of record. An approved waiver applies to the charge line only
 * while the line's fingerprint is still {@link #lineFingerprint}; otherwise it reads STALE and is not applied. At most
 * one PROPOSED waiver per (deal, facility, charge code), by a partial unique index (decision V99.8.440).
 */
@Entity
@Table(name = "charge_waivers")
@Getter
@Setter
public class ChargeWaiver {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 60)
    private String applicationReference;

    @Column(nullable = false, length = 60)
    private String facilityRef;

    @Column(nullable = false, length = 40)
    private String chargeCode;

    private Integer scheduleVersion;

    @Column(length = 8)
    private String currency;

    @Column(nullable = false, precision = 22, scale = 4)
    private BigDecimal amount;

    @Column(nullable = false, length = 80)
    private String lineFingerprint;

    @Column(nullable = false, length = 20)
    private String status;                  // PROPOSED | APPROVED | REJECTED

    @Column(nullable = false, length = 120)
    private String proposedBy;

    @Column(nullable = false)
    private Instant proposedAt;

    @Column(nullable = false, length = 400)
    private String proposalReason;

    @Column(length = 120)
    private String decidedBy;

    private Instant decidedAt;

    @Column(length = 400)
    private String decisionReason;
}
