package com.helix.origination.reports;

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
 * U4 lane c: a request for a third-party report (valuation, stock audit, inspection), assigned to an agency that was
 * empanelled on the request date (the server's), serves the kind, was not suspended and was within its rotation limit.
 * REQUESTED → RECEIVED (a report analysed against it) or CANCELLED. The agency record's key + version, the panel basis
 * and the rotation basis it was judged on are pinned; a later suspension never cancels a request. Moves no collateral,
 * report, finding or application. An agency is an institution: no personal data.
 */
@Entity
@Table(name = "third_party_report_requests", indexes = {
        @Index(name = "idx_tprr_application", columnList = "applicationReference"),
        @Index(name = "idx_tprr_counterparty_agency", columnList = "counterpartyRef, agencyKey")})
@Getter
@Setter
public class ThirdPartyReportRequest {

    public static final String REQUESTED = "REQUESTED";
    public static final String RECEIVED = "RECEIVED";
    public static final String CANCELLED = "CANCELLED";
    /** The subject key of a request that names no collateral. */
    public static final String DEAL = "DEAL";

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 60)
    private String applicationReference;

    @Column(nullable = false)
    private Long applicationId;

    @Column(length = 60)
    private String counterpartyRef;

    private Long collateralId;

    @Column(nullable = false, length = 40)
    private String subjectKey;

    @Column(nullable = false, length = 30)
    private String reportKind;

    @Column(nullable = false, length = 40)
    private String agencyType;

    @Column(nullable = false, length = 80)
    private String agencyKey;

    @Column(nullable = false)
    private Integer agencyVersion;

    @Column(length = 40)
    private String agencyJurisdiction;

    @Column(length = 200)
    private String agencyName;

    @Column(nullable = false)
    private LocalDate requestDate;

    @Column(length = 4000)
    private String panelBasis;

    @Column(length = 4000)
    private String rotationBasis;

    @Column(nullable = false, length = 20)
    private String status;

    @Column(nullable = false, length = 120)
    private String requestedBy;

    @Column(nullable = false)
    private Instant requestedAt;

    @Column(length = 120)
    private String cancelledBy;

    private Instant cancelledAt;

    @Column(length = 1000)
    private String cancelReason;

    private Long reportId;

    @Column(length = 1000)
    private String note;
}
