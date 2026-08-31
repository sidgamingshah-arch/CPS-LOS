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
import org.hibernate.annotations.CreationTimestamp;
import org.hibernate.annotations.UpdateTimestamp;

import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * A maker-checker segment reclassification of an OBLIGOR (R10-F).
 *
 * <p><b>Why this is a governed workflow and not a field edit.</b> {@code Counterparty.segment} is
 * not a label: config-service's {@code ModelResolveService} selects BOTH the scoring model
 * ({@code MODEL_DEFINITION}) and the financial template ({@code FINANCIAL_TEMPLATE}) from the
 * (jurisdiction, sector, segment) triple, the segment is persisted on risk-service's
 * {@code Rating}, and the {@code BORROWER_PROFILE_POLICY} that gates CDD sign-off resolves per
 * jurisdiction+segment. Editing the segment therefore silently changes which scorecard and which
 * chart of accounts apply to every in-flight deal.</p>
 *
 * <p>So the transition is: a named human PROPOSES (with a reason), a DIFFERENT named human
 * APPROVES, and on approval the platform <b>flags</b> every affected deal for re-rating /
 * re-spreading instead of re-grading anything. The authoritative rating, capital and pricing of
 * record are never touched — a human re-runs them, or explicitly clears the flag.</p>
 */
@Entity
@Table(name = "segment_reclassifications", indexes = {
        @Index(name = "idx_segreclass_cp", columnList = "counterpartyId"),
        @Index(name = "idx_segreclass_ref", columnList = "counterpartyRef"),
        @Index(name = "idx_segreclass_status", columnList = "status")
})
@Getter
@Setter
public class SegmentReclassification {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long counterpartyId;

    @Column(nullable = false, length = 30)
    private String counterpartyRef;

    /** Segment in force when the proposal was raised (null only for a record that never had one). */
    @Column(length = 60)
    private String fromSegment;

    @Column(nullable = false, length = 60)
    private String toSegment;

    @Column(nullable = false, length = 1000)
    private String reason;

    /** PROPOSED | APPROVED | REJECTED. */
    @Column(nullable = false, length = 20)
    private String status = "PROPOSED";

    /** Maker — anchors the maker != checker gate on {@link #decidedBy}. */
    @Column(nullable = false, length = 60)
    private String proposedBy;

    @Column(nullable = false)
    private Instant proposedAt;

    @Column(length = 60)
    private String decidedBy;

    private Instant decidedAt;

    @Column(length = 1000)
    private String decisionNote;

    /**
     * The deal book as read from origination-service at proposal time —
     * {@code {applicationRef: {status, segment, impact}}}. A snapshot, so the proposal record
     * itself says what the approver was shown; the flags raised on approval are re-derived from a
     * FRESH read (a deal can move between propose and approve).
     */
    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 8000)
    private Map<String, Object> affectedDeals = new LinkedHashMap<>();

    /** LIVE when the origination deal book was readable at proposal time, UNAVAILABLE otherwise. */
    @Column(nullable = false, length = 20)
    private String dealBookVisibility = "LIVE";

    /** Number of {@link DealRerateFlag} rows raised when this reclassification was approved. */
    @Column(nullable = false)
    private int flagsRaised;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;

    @UpdateTimestamp
    private Instant updatedAt;
}
