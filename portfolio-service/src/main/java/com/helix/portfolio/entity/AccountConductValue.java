package com.helix.portfolio.entity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.time.Instant;
import java.time.LocalDate;

/**
 * One governed account-conduct value from the core-banking system (roadmap D2): one metric, for one account of one
 * obligor, for one period. {@link #unit} is the governed {@code ACCOUNT_CONDUCT_METRIC} record's unit at ingestion;
 * a numeric unit carries {@link #numericValue}, a CODE unit (an SMA / NPA classification) {@link #codeValue}. A later
 * delivery for the same account, period and metric restates it: this row goes RESTATED and stays readable.
 */
@Entity
@Table(name = "account_conduct_values", indexes = {
        @Index(name = "idx_conduct_cp", columnList = "counterpartyRef"),
        @Index(name = "idx_conduct_account_period", columnList = "accountRef,periodEnd")
})
@Getter
@Setter
public class AccountConductValue {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 40)
    private String counterpartyRef;

    @Column(nullable = false, length = 60)
    private String accountRef;

    @Column(length = 60)
    private String facilityRef;

    @Column(length = 3)
    private String currency;

    @Column(nullable = false)
    private LocalDate periodStart;

    @Column(nullable = false)
    private LocalDate periodEnd;

    @Column(length = 40)
    private String periodLabel;

    @Column(nullable = false, length = 60)
    private String metricCode;

    @Column(nullable = false, length = 20)
    private String unit;

    private Double numericValue;

    @Column(length = 40)
    private String codeValue;

    @Column(nullable = false, length = 200)
    private String ingestionKey;

    @Column(length = 80)
    private String vendor;

    @Column(length = 20)
    private String payloadVersion;

    @Column(length = 120)
    private String receivedBy;

    private Instant receivedAt;

    /** CURRENT · RESTATED. */
    @Column(nullable = false, length = 20)
    private String status = "CURRENT";

    private Instant restatedAt;

    @Column(length = 200)
    private String restatedByKey;
}
