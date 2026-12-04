package com.helix.origination.reports;

import com.helix.common.util.JsonAttributeConverters;
import jakarta.persistence.Column;
import jakarta.persistence.Convert;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;
import org.hibernate.annotations.CreationTimestamp;

import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * One finding of a third-party report (E2), anchored to its page and the verbatim quote it was read from. EXTRACTED
 * until a named person (never the person who ran the analysis) CONFIRMS or REJECTS it. Confirming moves no figure of
 * record — except that a confirmed other-lender facility becomes a row of the deal's multiple-banking record, which
 * exists only because of that confirmation.
 */
@Entity
@Table(name = "report_findings", indexes = {
        @Index(name = "idx_finding_report", columnList = "reportId"),
        @Index(name = "idx_finding_application", columnList = "applicationRef")
})
@Getter
@Setter
public class ReportFinding {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long reportId;

    @Column(nullable = false, length = 60)
    private String applicationRef;

    private Long collateralId;

    @Column(nullable = false, length = 30)
    private String reportKind;

    /** IDENTITY · VALUATION · TITLE · ENCUMBRANCE · STOCK · OBSERVATION · PROJECT · MILESTONE · OTHER_LENDER. */
    @Column(nullable = false, length = 30)
    private String category;

    @Column(nullable = false, length = 40)
    private String fieldKey;

    @Column(length = 120)
    private String label;

    @Column(length = 1000)
    private String valueText;

    private Double valueNumber;

    @Column(length = 3)
    private String currency;

    /** MONEY · PERCENT · MONTHS · DATE · TEXT. */
    @Column(length = 20)
    private String unit;

    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 4000)
    private Map<String, Object> detail = new LinkedHashMap<>();

    private Integer page;

    @Column(length = 1000)
    private String quote;

    /** PARSER (the deterministic reader) or MODEL (kept only when its quote is on the cited page). */
    @Column(nullable = false, length = 10)
    private String source;

    /** EXTRACTED · CONFIRMED · REJECTED · SUPERSEDED. */
    @Column(nullable = false, length = 20)
    private String status;

    @Column(length = 120)
    private String reviewedBy;

    private Instant reviewedAt;

    @Column(length = 500)
    private String reviewNote;

    /** What the confirmation created, e.g. {@code OtherLenderExposure/7}; null when it created nothing. */
    @Column(length = 60)
    private String recordRef;

    private boolean advisory = true;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;
}
