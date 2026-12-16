package com.helix.decision.entity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;
import org.hibernate.annotations.CreationTimestamp;
import org.hibernate.annotations.UpdateTimestamp;

import java.time.Instant;

/**
 * A condition precedent on a specific facility within an application. CPs are the
 * explicit list of things that must be {@code CLEARED} (or {@code WAIVED} with an
 * approver) before the <i>first</i> drawdown of that facility can be authorised.
 *
 * <p>Separate from the CAD checklist: CAD captures the post-sanction-pre-disbursement
 * documentation collection, where each item is evidence-gathering — but multiple CAD
 * items may roll up to a single CP (e.g. four documents collectively prove
 * "security perfection"), and CPs may exist that have no CAD evidence at all
 * (e.g. "no material adverse change since sanction"). The pre-disbursement gate
 * checks <b>this</b> register, not CAD directly.</p>
 *
 * <p>The list is seeded at sanction-time from {@code CP_MASTER} (keyed by facility
 * type + jurisdiction with fallback), then maintained manually — credit ops or
 * the RM can add custom items and clear them as evidence arrives.</p>
 */
@Entity
@Table(name = "condition_precedents", indexes = {
        @Index(name = "idx_cp_app_facility", columnList = "applicationReference,facilityRef"),
        @Index(name = "idx_cp_status", columnList = "status")
})
@Getter
@Setter
public class ConditionPrecedent {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 60)
    private String applicationReference;

    /** The facility this CP applies to (the proposed-facility {@code ref}). */
    @Column(nullable = false, length = 60)
    private String facilityRef;

    /** Short stable code from the master, or {@code CUSTOM-N} for custom items. */
    @Column(nullable = false, length = 60)
    private String code;

    @Column(nullable = false, length = 200)
    private String title;

    @Column(length = 600)
    private String description;

    /** Mandatory CPs block drawdown authorisation. Non-mandatory show as advisory. */
    @Column(nullable = false)
    private boolean mandatory = true;

    /**
     * Whether the desk may amend this condition on the deal — the SECOND configuration axis, read
     * from the template's own {@code editable} declaration (default true when undeclared).
     *
     * <p>Separate from {@link #mandatory} on purpose, and the separation is the control: a mandatory
     * condition may still be reworded by the desk if the template permits it, and a non-mandatory
     * one may be frozen. Both axes used to be collapsed — the consumer HARDCODED this to true for
     * every templated condition while config-service's authoring summary tallied the declared value,
     * so one governed record carried two answers and the "non-editable must not be amendable" rule
     * did not exist for any shipped record. This column is the declared value, nothing else.</p>
     */
    @Column(nullable = false)
    private boolean editable = true;

    /**
     * How evidence reaches this condition: {@code PRE_POPULATED} · {@code ON_REQUEST} ·
     * {@code NOT_APPLICABLE}. The template's pre-populate toggle, as declared — never assumed.
     */
    @Column(nullable = false, length = 20)
    private String populateMode = "NOT_APPLICABLE";

    /**
     * The template's authored target to clear, in days from seeding. NULLABLE and deliberately so:
     * a template that declares no target has no target, and a default would be a fabricated figure
     * on a register people manage work from.
     */
    private Integer targetDays;

    /** The template screen this condition was declared under ({@code DEFAULT} for a flat template). */
    @Column(length = 60)
    private String screenKey;

    /** The template section this condition was declared under ({@code DEFAULT} for a flat template). */
    @Column(length = 60)
    private String sectionKey;

    /** OPEN · CLEARED · WAIVED · REJECTED · WITHDRAWN */
    @Column(nullable = false, length = 20)
    private String status = "OPEN";

    /** TEMPLATE (from CP_MASTER) or CUSTOM (added on the deal). */
    @Column(nullable = false, length = 20)
    private String source = "TEMPLATE";

    /**
     * The named human who added a CUSTOM condition, so the withdrawal gate has a maker to compare
     * its checker against. Null for a templated condition — nobody "added" it, config did.
     */
    @Column(length = 80)
    private String addedBy;

    /** Pointer to the CAD checklist item id, document id, covenant, etc. */
    @Column(length = 200)
    private String evidenceRef;

    @Column(length = 80) private String clearedBy;
    private Instant clearedAt;

    @Column(length = 80) private String waivedBy;
    @Column(length = 400) private String waivedReason;
    private Instant waivedAt;

    @Column(length = 80) private String rejectedBy;
    @Column(length = 400) private String rejectedReason;
    private Instant rejectedAt;

    @Column(length = 80) private String withdrawnBy;
    @Column(length = 400) private String withdrawnReason;
    private Instant withdrawnAt;

    /** Last amendment of an {@code editable} condition — who, when, and what they changed. */
    @Column(length = 80) private String amendedBy;
    @Column(length = 400) private String amendedNote;
    private Instant amendedAt;

    @CreationTimestamp
    private Instant createdAt;

    @UpdateTimestamp
    private Instant updatedAt;
}
