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

import java.time.Instant;

/**
 * BDB H.5 — the QA sampling verdict for ONE automated decision, and its review. Every AUTOMATED decision is considered
 * exactly once (unique on {@code decisionId}): its deterministic score ({@code AutoDecisionQaSampler.score(id)}) against
 * the {@code qaSampleRate} of the pack version that decided it says whether it is sampled. A sampled one opens a review
 * WorkItem for a credit officer, who CONFIRMS it or FLAGS it with a reason. A review moves no decision and no figure.
 *
 * <p>status: NOT_SAMPLED (the score is at or above the rate, or the outcome is not in the pack's {@code qaSampleOutcomes})
 * · OPEN (sampled, awaiting review) · CONFIRMED · FLAGGED.</p>
 */
@Entity
@Table(name = "auto_decision_qa_reviews", indexes = {
        @Index(name = "idx_auto_qa_ref", columnList = "applicationReference"),
        @Index(name = "idx_auto_qa_status", columnList = "status")})
@Getter
@Setter
public class AutoDecisionQaReview {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long decisionId;

    @Column(nullable = false, length = 60)
    private String applicationReference;

    @Column(nullable = false, length = 120)
    private String packCode;

    @Column(nullable = false)
    private Integer packVersion;

    @Column(length = 80)
    private String schemeCode;

    /** The automated outcome: AUTO_DECLINE (AUTO_APPROVE once approvals exist). */
    @Column(nullable = false, length = 30)
    private String outcome;

    /** The decision's deterministic sampling score in [0, 1). */
    @Column(nullable = false)
    private double sampleScore;

    /** The pinned pack version's qaSampleRate. */
    @Column(nullable = false)
    private double sampleRate;

    @Column(nullable = false)
    private boolean sampled;

    /** Why it was or was not sampled, in words. */
    @Column(length = 500)
    private String sampleBasis;

    @Column(nullable = false, length = 20)
    private String status;

    @Column(length = 120)
    private String reviewedBy;

    private Instant reviewedAt;

    @Column(length = 2000)
    private String reviewReason;

    /** The decision's decidedAt, kept so the monitoring periods read one row. */
    private Instant decidedAt;

    /** The review WorkItem: its dedupe key, whether it was opened, and the last error when it was not. */
    @Column(length = 120)
    private String taskDedupeKey;

    @Column(nullable = false)
    private boolean taskOpened;

    @Column(length = 1000)
    private String taskError;

    @CreationTimestamp
    private Instant createdAt;
}
