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
 * A data-subject request (G3, DPDP Act 2023 ss.11-13): ACCESS, CORRECTION or ERASURE, with its due date, status and a
 * named handler. An access request is answered with a read-only export across the services; an erasure is assessed
 * per row (refused, with the reason, where a legal or regulatory retention obligation or a legal hold applies), proposed
 * by the handler and executed only on a second person's approval.
 */
@Entity
@Table(name = "dp_subject_requests", indexes = {
        @Index(name = "uq_dp_dsr_ref", columnList = "reference", unique = true),
        @Index(name = "idx_dp_dsr_status", columnList = "status")
})
@Getter
@Setter
public class DataSubjectRequest {

    public static final String RECEIVED = "RECEIVED";
    public static final String IN_PROGRESS = "IN_PROGRESS";
    public static final String ERASURE_PROPOSED = "ERASURE_PROPOSED";
    public static final String ERASURE_EXECUTED = "ERASURE_EXECUTED";
    public static final String COMPLETED = "COMPLETED";

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 40)
    private String reference;

    /** ACCESS | CORRECTION | ERASURE. */
    @Column(name = "request_type", nullable = false, length = 20)
    private String requestType;

    @Column(name = "subject_name", nullable = false, length = 200)
    private String subjectName;

    /** Identifier kind → value (COUNTERPARTY_REF, PAN, NAME, EMAIL, APPLICATION_REF). */
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 2000)
    private Map<String, Object> identifiers;

    @Column(length = 40)
    private String channel;

    @Column(length = 2000)
    private String details;

    @Column(name = "received_on", nullable = false)
    private LocalDate receivedOn;

    @Column(name = "due_on", nullable = false)
    private LocalDate dueOn;

    @Column(nullable = false, length = 20)
    private String status;

    @Column(nullable = false, length = 120)
    private String handler;

    @Column(name = "registered_by", nullable = false, length = 120)
    private String registeredBy;

    @Column(name = "registered_at", nullable = false)
    private Instant registeredAt;

    @Column(name = "export_count", nullable = false)
    private int exportCount;

    @Column(name = "exported_at")
    private Instant exportedAt;

    @Column(name = "erasure_proposed_by", length = 120)
    private String erasureProposedBy;

    @Column(name = "erasure_approved_by", length = 120)
    private String erasureApprovedBy;

    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(name = "erasure_plan", length = 200000)
    private Map<String, Object> erasurePlan;

    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(name = "erasure_result", length = 200000)
    private Map<String, Object> erasureResult;

    /** FULFILLED | PARTIALLY_FULFILLED | REFUSED. */
    @Column(length = 30)
    private String outcome;

    @Column(name = "outcome_note", length = 2000)
    private String outcomeNote;

    @Column(name = "completed_by", length = 120)
    private String completedBy;

    @Column(name = "completed_at")
    private Instant completedAt;
}
