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
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * One row of the counterparty's LIFECYCLE HISTORY — the queryable trail behind
 * {@code GET /api/counterparties/{id}/lifecycle} (R10-F).
 *
 * <p>The append-only {@code audit_events} table is the legal record, but it is a flat event log
 * over every subject in the service. This is the domain-shaped projection of the transitions that
 * change what the platform may do with the relationship: segment reclassification (proposed /
 * approved / rejected) and relending to a closed obligor (reopened). It carries the BEFORE and
 * AFTER value explicitly, so "who moved this obligor from SME to MID_CORPORATE, when and why" is
 * one read rather than an audit-log grep.</p>
 *
 * <p>Closure is NOT written here: {@code CounterpartyService.close} owns that transition and this
 * unit does not modify it. The history read therefore MERGES these rows with the closure/creation
 * events recovered from the audit trail (the same technique {@code CreatedByBackfill} uses to
 * recover a record's creator), so a caller sees one ordered lifecycle regardless of which
 * component performed the transition.</p>
 */
@Entity
@Table(name = "counterparty_lifecycle_events", indexes = {
        @Index(name = "idx_cplifecycle_cp", columnList = "counterpartyId"),
        @Index(name = "idx_cplifecycle_ref", columnList = "counterpartyRef"),
        @Index(name = "idx_cplifecycle_type", columnList = "eventType")
})
@Getter
@Setter
public class CounterpartyLifecycleEvent {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long counterpartyId;

    @Column(nullable = false, length = 30)
    private String counterpartyRef;

    /**
     * SEGMENT_RECLASS_PROPOSED | SEGMENT_RECLASS_APPROVED | SEGMENT_RECLASS_REJECTED |
     * COUNTERPARTY_REOPENED.
     */
    @Column(nullable = false, length = 40)
    private String eventType;

    /** What the governed attribute was before the transition (segment, or lifecycle status). */
    @Column(length = 60)
    private String fromValue;

    /** What it became. */
    @Column(length = 60)
    private String toValue;

    @Column(length = 1000)
    private String reason;

    /** The NAMED human who performed the transition. */
    @Column(nullable = false, length = 60)
    private String actor;

    /** HUMAN for every transition written here — none of these are AI or SYSTEM acts. */
    @Column(nullable = false, length = 20)
    private String actorType = "HUMAN";

    @Column(nullable = false)
    private Instant occurredAt;

    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 4000)
    private Map<String, Object> detail = new LinkedHashMap<>();
}
