package com.helix.decision.entity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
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
 * ONE financial institution inside a {@link IcrCountryReview}: its quoted line, utilisation,
 * rating and expiry, and — after the simultaneous renewal — its OWN proposed outcome and its
 * OWN named-human decision. Per-FI authority is resolved and stored per line, so a bulk
 * renewal can never bypass an individual line's authority band.
 *
 * <p>Every figure here is <b>quoted from a source of record</b>: {@code sanctionedAmount},
 * {@code outstanding}, {@code currency} and {@code expiryDate} come from the FI's limit-tree
 * nodes in limit-service; {@code grade} / {@code pd} / {@code ratingConfirmed} come from
 * risk-service. They are nullable on purpose — when an upstream cannot be read the field
 * stays null and {@link #degraded} carries the reason, because a review that renders 0 for an
 * unreadable limit is worse than one that says it could not read it.</p>
 */
@Entity
@Table(name = "icr_review_lines", indexes = {
        @Index(name = "idx_icrline_review", columnList = "reviewId"),
        @Index(name = "idx_icrline_ref", columnList = "reviewRef"),
        @Index(name = "idx_icrline_cp", columnList = "counterpartyRef")
})
@Getter
@Setter
public class IcrReviewLine {

    /** What the renewal proposes for THIS FI. */
    public enum Outcome {
        RENEW, REPRICE, REDUCE, DECLINE
    }

    /**
     * Per-FI decision state. {@code BLOCKED} is the partial-failure marker: this FI failed its
     * own gate (or its apply failed) and was NOT renewed, while its siblings proceeded.
     */
    public enum OutcomeStatus {
        PENDING, APPROVED, DECLINED, BLOCKED
    }

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long reviewId;

    @Column(nullable = false, length = 20)
    private String reviewRef;

    @Column(nullable = false)
    private int ordinal;

    // ---- identity of the FI (counterparty-service / origination-service) ----

    @Column(nullable = false, length = 30)
    private String counterpartyRef;

    private String counterpartyName;

    @Column(length = 5)
    private String country;

    @Column(length = 40)
    private String segment;

    @Column(nullable = false, length = 30)
    private String applicationReference;   // the FI_ICR-tagged deal

    /**
     * The tagged deal's own status, quoted from origination. A terminal deal (CLOSED / REJECTED /
     * WITHDRAWN / DECLINED) is still SHOWN in the review — the human tagged it, so dropping it
     * silently would hide it — but it can never be renewed.
     */
    @Column(length = 30)
    private String applicationStatus;

    /** The obligor limit node's status (ACTIVE / FROZEN / CLOSED), quoted from limit-service. */
    @Column(length = 20)
    private String limitNodeStatus;

    /** Why this FI is in the review — the existing signals that tagged it, recorded verbatim. */
    @Column(length = 200)
    private String tagSource;

    // ---- QUOTED figures of record (nullable: null means "not readable", never 0) ----

    @Column(length = 10)
    private String grade;                  // rating of record (risk-service)

    private Double pd;

    private Boolean ratingConfirmed;       // approver-confirmed rating of record?

    private Double sanctionedAmount;       // current line (limit-service)

    private Double outstanding;            // current utilisation (limit-service)

    @Column(length = 5)
    private String currency;

    @Column(length = 12)
    private String expiryDate;             // ISO date; null when the line carries no expiry

    @Column(length = 30)
    private String limitNodeRef;           // obligor/facility node the figures were quoted from

    private Long limitNodeId;              // node the renewal extends, when one resolved

    @Column(nullable = false)
    private int limitNodeCount;

    // ---- per-FI proposal + named-human decision ----

    @Enumerated(EnumType.STRING)
    @Column(length = 12)
    private Outcome proposedOutcome;

    private Double proposedAmount;

    private Double proposedRate;

    private Integer proposedTenorMonths;

    @Column(length = 12)
    private String proposedExpiryDate;

    @Column(length = 1000)
    private String proposalNote;

    /** Authority band for THIS FI's proposed amount + grade, from the DOA_MATRIX pack. */
    @Column(length = 30)
    private String requiredAuthority;

    @Column(length = 400)
    private String ruleApplied;

    @Enumerated(EnumType.STRING)
    @Column(nullable = false, length = 12)
    private OutcomeStatus outcomeStatus = OutcomeStatus.PENDING;

    @Column(length = 60)
    private String decidedBy;              // named human accountable for THIS FI

    @Column(length = 30)
    private String deciderRole;

    private Instant decidedAt;

    @Column(length = 1000)
    private String decisionNote;

    /**
     * True when the RENEWAL was pushed to the line of record — i.e. the obligor line's expiry
     * rolled forward. It does NOT claim that a re-price or a reduction has been executed on the
     * limit; anything the sanction instructs but this renewal did not push is named in
     * {@link #outstandingInstruction}, so the trail can never overstate what moved.
     */
    @Column(nullable = false)
    private boolean applied;

    @Column(length = 1000)
    private String applyNote;

    /**
     * What the sanctioned outcome instructs that this renewal did NOT itself apply — a REPRICE /
     * REDUCE amount or rate (executed through the facility-amendment engine, which this artefact
     * deliberately does not re-implement), or a child node expiry that could not be carried
     * forward. Null when the renewal is complete.
     */
    @Column(length = 500)
    private String outstandingInstruction;

    // ---- explicit degradation on the READ path ----

    @Column(nullable = false)
    private boolean degraded;

    @Column(length = 1000)
    private String degradationNote;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;

    @UpdateTimestamp
    private Instant updatedAt;
}
