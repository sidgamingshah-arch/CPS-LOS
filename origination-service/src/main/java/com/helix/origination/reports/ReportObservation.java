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

/**
 * A stock-audit / inspection observation tracked to closure (E2): OPEN → RESPONDED (a person records the borrower's
 * response or rectification) → CLOSED by a DIFFERENT named person (maker ≠ checker), who may instead send it back to
 * OPEN with a note. Raised by the report's extraction (SYSTEM) or by a person.
 */
@Entity
@Table(name = "report_observations", indexes = @Index(name = "idx_observation_application", columnList = "applicationRef"))
@Getter
@Setter
public class ReportObservation {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 60)
    private String applicationRef;

    private Long collateralId;

    private Long reportId;

    private Long findingId;

    /** STOCK_AUDIT · INSPECTION · MANUAL. */
    @Column(nullable = false, length = 30)
    private String sourceKind;

    @Column(nullable = false, length = 1000)
    private String observation;

    /** HIGH · MEDIUM · LOW. */
    @Column(nullable = false, length = 10)
    private String severity;

    private Integer page;

    @Column(length = 1000)
    private String quote;

    /** OPEN · RESPONDED · CLOSED. */
    @Column(nullable = false, length = 20)
    private String status;

    @Column(length = 120)
    private String raisedBy;

    /** SYSTEM (the report's extraction) or HUMAN. */
    @Column(length = 10)
    private String raisedByType;

    private Instant raisedAt;

    @Column(length = 1000)
    private String response;

    @Column(length = 120)
    private String respondedBy;

    private Instant respondedAt;

    @Column(length = 1000)
    private String closureNote;

    @Column(length = 120)
    private String closedBy;

    private Instant closedAt;

    private int returnedCount;

    @Column(length = 1000)
    private String lastReturnNote;
}
