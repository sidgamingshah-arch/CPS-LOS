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
 * Theme Q: one VERSION of a facility's repayment schedule of record (decision V99.8.270). A version line per
 * (application, facility): DRAFT → ACTIVE → SUPERSEDED, or REJECTED. Basis ORIGINAL / DEFERRAL / POSTPONEMENT. Nothing
 * edits or deletes a version's rows: a change is a new version, confirmed by a person other than its proposer. At
 * most one ACTIVE version per facility ({@code ux_repayment_schedule_active}, both lines).
 */
@Entity
@Table(name = "repayment_schedules")
@Getter
@Setter
public class RepaymentSchedule {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 60) private String applicationReference;
    @Column(nullable = false, length = 60) private String facilityRef;
    @Column(nullable = false) private int versionNo;
    /** ORIGINAL · DEFERRAL · POSTPONEMENT */
    @Column(nullable = false, length = 20) private String basis;
    /** DRAFT · ACTIVE · SUPERSEDED · REJECTED */
    @Column(nullable = false, length = 20) private String status;
    @Column(nullable = false, length = 20) private String method;
    @Column(nullable = false, length = 20) private String frequency;
    @Column(nullable = false, precision = 22, scale = 4) private BigDecimal principal;
    @Column(nullable = false, length = 8) private String currency;
    /** The annual rate as a plain decimal string (exact; 0.095 = 9.5%). */
    @Column(nullable = false, length = 40) private String annualRate;
    /** PRICING_OF_RECORD · BENCHMARK:&lt;code&gt;+&lt;bps&gt; */
    @Column(nullable = false, length = 80) private String rateSource;
    private Long pricingId;
    @Column(nullable = false) private int tenorMonths;
    @Column(nullable = false) private int moratoriumMonths;
    @Column(nullable = false) private LocalDate firstDueDate;
    /** The date interest runs from (one period before the first due date of an ORIGINAL version). */
    @Column(nullable = false) private LocalDate interestFrom;
    private Long policyRecordId;
    private Integer policyVersion;
    @Column(nullable = false, length = 40) private String engineVersion;
    @Column(nullable = false, length = 64) private String fingerprint;
    private Long baseVersionId;
    private Long amendmentId;
    @Column(nullable = false, length = 120) private String proposedBy;
    @Column(nullable = false) private Instant proposedAt;
    @Column(length = 120) private String decidedBy;
    private Instant decidedAt;
    @Column(length = 400) private String decisionNote;
}
