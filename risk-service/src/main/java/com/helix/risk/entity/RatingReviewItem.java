package com.helix.risk.entity;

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
import java.time.LocalDate;

/**
 * A rating-review work item: one row per <b>confirmed</b> {@link Rating} whose configured
 * validity period has expired (PRD §5 — rating validity period, auto review trigger on
 * expiry, exception handling).
 *
 * <p><b>This entity never carries a figure.</b> It records that a rating is due or overdue
 * for review and who acted on that fact; the rating's {@code modelGrade} / {@code finalGrade}
 * / {@code pd} / {@code lgd} / {@code ead} and its confirmation state are read-only inputs
 * here and are never written by the review workflow. {@code gradeSnapshot} / {@code pdSnapshot}
 * are copies taken for display and for the audit trail — they are advisory context, not a
 * second source of truth. That is why {@link #advisory} is {@code true} for every row.</p>
 *
 * <p>Status ladder, driven entirely by the {@code RATING_VALIDITY_POLICY} config master:
 * {@code DUE} (validity expired) → {@code OVERDUE} (grace window passed) →
 * {@code ESCALATED} (escalation window passed). A named human may defer the item with a
 * time-boxed, reasoned {@code EXCEPTION_GRANTED} (segregation of duties: not the rating's own
 * confirmer); when {@link #exceptionUntil} passes, the next sweep returns the item to
 * {@code OVERDUE}. {@code COMPLETED} is terminal — set by a named human, or by the sweep when a
 * newer confirmed rating supersedes the one under review (the review actually happened).</p>
 *
 * <p>The sweep is idempotent on {@link #ratingId} (unique): a re-run refreshes this row rather
 * than raising a second one.</p>
 */
@Entity
@Table(name = "rating_review_items", indexes = {
        @Index(name = "idx_rrev_app", columnList = "applicationReference"),
        @Index(name = "idx_rrev_cp", columnList = "counterpartyRef"),
        @Index(name = "idx_rrev_status", columnList = "status")
})
@Getter
@Setter
public class RatingReviewItem {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    /** The rating under review — read-only here, and the idempotency key of the sweep. */
    @Column(nullable = false, unique = true)
    private Long ratingId;

    @Column(nullable = false, length = 30)
    private String applicationReference;

    /**
     * The OBLIGOR the reviewed rating belongs to, copied from {@code Rating.counterpartyRef} so the
     * review queue can be read per obligor exactly like {@code RatingHistory}. Nullable for the
     * same reason it is nullable there: a rating row written before that column existed has no
     * truthful obligor to stamp, and absent means "unknown", never "no obligor".
     */
    @Column(length = 40)
    private String counterpartyRef;

    @Column(length = 40)
    private String segment;

    // ---- advisory context copied from the rating (display + audit only; never a source of truth) ----
    @Column(length = 5)
    private String gradeSnapshot;

    @Column(nullable = false)
    private double pdSnapshot;

    /** Never false: a review item is a visible work item, never a credit-consequential figure. */
    @Column(nullable = false)
    private boolean advisory = true;

    // ---- the validity computation (derived, never stored on the rating itself) ----

    /** The rating's own timestamp the validity period runs from (confirmedAt, else createdAt). */
    private Instant anchorAt;

    @Column(nullable = false)
    private int validityMonths;

    /** anchor + validityMonths — the date the rating's validity period expires. */
    @Column(nullable = false)
    private LocalDate dueDate;

    /** Days after {@link #dueDate} before the item becomes OVERDUE (0 = no grace configured). */
    @Column(nullable = false)
    private int graceDays;

    /** Days after the OVERDUE point before the item ESCALATES (0 = escalation not configured). */
    @Column(nullable = false)
    private int escalationDays;

    /** Policy cap on a single deferral, in days; null = the policy configures no cap. */
    private Integer exceptionCapDays;

    /**
     * Policy cap on HOW MANY times this review may be deferred; null = the policy sets no limit.
     * Without it a granter could defer, let the deferral lapse, and defer again forever — the
     * review would never actually happen.
     */
    private Integer exceptionLimit;

    // ---- which config master decided all of the above ----
    @Column(nullable = false, length = 80)
    private String policyMasterType;

    @Column(nullable = false, length = 80)
    private String policyMasterKey;

    @Column(nullable = false)
    private int policyMasterVersion;

    @Column(length = 20)
    private String policyJurisdiction;

    /** The id of the first-match-wins rule inside that record that set the validity period. */
    @Column(length = 60)
    private String policyRuleId;

    // ---- state ----
    @Column(nullable = false, length = 20)
    private String status;             // DUE | OVERDUE | ESCALATED | COMPLETED | EXCEPTION_GRANTED

    private LocalDate raisedAsOf;
    private Instant lastSweptAt;

    @Column(nullable = false)
    private int sweepCount;

    private Instant overdueAt;
    private Instant escalatedAt;

    // ---- exception (deferral) ----
    @Column(length = 1000)
    private String exceptionReason;

    @Column(length = 120)
    private String exceptionGrantedBy;

    private Instant exceptionGrantedAt;

    /** Inclusive last day of the deferral; the first sweep after it returns the item to OVERDUE. */
    private LocalDate exceptionUntil;

    private LocalDate exceptionExpiredOn;

    @Column(nullable = false)
    private int exceptionCount;

    // ---- completion ----
    @Column(length = 120)
    private String completedBy;

    private Instant completedAt;

    @Column(length = 1000)
    private String completionNote;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;

    @UpdateTimestamp
    private Instant updatedAt;
}
