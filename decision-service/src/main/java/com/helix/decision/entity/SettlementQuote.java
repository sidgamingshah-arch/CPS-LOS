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
import java.time.LocalDate;

/**
 * Theme Q A3: one SETTLEMENT QUOTE (decision V99.8.272), append-only — never edited or deleted. A deterministic figure
 * for paying a facility off on one date: the outstanding principal, the interest accrued since the last due date
 * (day count of the policy), the prepayment fee and their total, in the facility's currency. It pins the ACTIVE
 * schedule version, the policy version, the price of record and a ledger fingerprint, so a replay states whether any
 * input moved. A quote is not a closure and moves no figure.
 */
@Entity
@Table(name = "settlement_quotes")
@Getter
@Setter
public class SettlementQuote {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(length = 40) private String quoteRef;                     // SQ-<id>
    @Column(nullable = false, length = 60) private String applicationReference;
    @Column(nullable = false, length = 60) private String facilityRef;
    @Column(nullable = false, length = 8) private String currency;
    @Column(nullable = false) private LocalDate settlementDate;
    @Column(nullable = false) private LocalDate accrualFrom;
    @Column(nullable = false) private int accrualDays;
    @Column(nullable = false) private int dayCountBasis;
    @Column(nullable = false, length = 40) private String annualRate;
    @Column(nullable = false, length = 40) private String prepaymentFeeRate;
    @Column(nullable = false, precision = 22, scale = 4) private BigDecimal principal;
    @Column(nullable = false, precision = 22, scale = 4) private BigDecimal accruedInterest;
    @Column(nullable = false, precision = 22, scale = 4) private BigDecimal prepaymentFee;
    @Column(nullable = false, precision = 22, scale = 4) private BigDecimal total;
    @Column(nullable = false) private Long scheduleId;
    @Column(nullable = false) private int scheduleVersionNo;
    private Long policyRecordId;
    private Integer policyVersion;
    private Long pricingId;
    @Column(length = 80) private String rateSource;
    @Column(nullable = false, length = 40) private String engineVersion;
    @Column(nullable = false, length = 64) private String ledgerFingerprint;
    @Column(nullable = false, length = 64) private String fingerprint;
    @Column(nullable = false, length = 120) private String quotedBy;
    @Column(nullable = false) private Instant quotedAt;
}
