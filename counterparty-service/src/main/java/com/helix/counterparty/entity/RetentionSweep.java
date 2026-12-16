package com.helix.counterparty.entity;

import com.helix.common.util.JsonAttributeConverters;
import jakarta.persistence.Column;
import jakarta.persistence.Convert;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Lob;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.time.Instant;
import java.time.LocalDate;
import java.util.Map;

/**
 * A retention sweep across the services (G3): a DRY RUN first (PREVIEWED — what each service would archive / anonymise
 * under the governed RETENTION_RULEs, and what a LEGAL_HOLD blocks), executed only on a named person's approval —
 * never the requester (maker ≠ checker) — with every row re-checked by its service at execution.
 */
@Entity
@Table(name = "dp_retention_sweeps", indexes = {
        @Index(name = "uq_dp_sweep_ref", columnList = "reference", unique = true)
})
@Getter
@Setter
public class RetentionSweep {

    public static final String PREVIEWED = "PREVIEWED";
    public static final String EXECUTING = "EXECUTING";
    public static final String EXECUTED = "EXECUTED";
    public static final String PARTIAL = "PARTIAL";
    public static final String REJECTED = "REJECTED";

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 40)
    private String reference;

    @Column(nullable = false, length = 20)
    private String status;

    @Column(name = "as_of", nullable = false)
    private LocalDate asOf;

    @Column(name = "due_rows", nullable = false)
    private int dueRows;

    @Column(name = "held_rows", nullable = false)
    private int heldRows;

    @Column(name = "services_not_assessed", nullable = false)
    private int servicesNotAssessed;

    @Column(name = "requested_by", nullable = false, length = 120)
    private String requestedBy;

    @Column(name = "requested_at", nullable = false)
    private Instant requestedAt;

    @Column(length = 1000)
    private String note;

    @Column(name = "decided_by", length = 120)
    private String decidedBy;

    @Column(name = "decided_at")
    private Instant decidedAt;

    @Column(name = "decision_note", length = 1000)
    private String decisionNote;

    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 400000)
    private Map<String, Object> plan;

    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 400000)
    private Map<String, Object> result;
}
