package com.helix.decision.entity;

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

import java.time.Instant;
import java.util.List;

/**
 * One committee member's vote on a credit decision routed to a COMMITTEE tier (PRD §8).
 *
 * <h2>This is a LOCAL READ-MODEL, not the system of record</h2>
 * <p>The committee's state — membership, segregation of duties, the approval round and the quorum —
 * lives in workflow-service's {@code WorkflowEngine} approval gate. A row here is written only
 * AFTER the engine has accepted the approval, carries {@link #engineApprovalId} pointing at it, and
 * is read by exactly two things: {@code PrecedentRetrievalService}, which needs every committee
 * rationale in the local book in one query rather than one HTTP call per historical decision, and
 * {@code DecisionService.votes(..)} for decisions taken BEFORE the gate moved into the engine
 * (those have no {@code approvalGateStageKey}, and their rows are the only record there is).</p>
 *
 * <p>Nothing in this table is ever consulted to decide whether a vote counts, whether a quorum is
 * met, or whether an actor may vote. If a projection row is ever missing, a precedent quote is
 * missing — a vote is not.</p>
 */
@Entity
@Table(name = "committee_votes", indexes = {
        @Index(name = "idx_vote_decision", columnList = "decisionId"),
        @Index(name = "idx_vote_app", columnList = "applicationReference")
})
@Getter
@Setter
public class CommitteeVote {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 30)
    private String applicationReference;

    @Column(nullable = false)
    private Long decisionId;

    @Column(nullable = false, length = 80)
    private String voter;

    @Column(length = 40)
    private String voterRole;

    @Column(nullable = false, length = 30)
    private String voteOutcome;         // Enums.DecisionOutcome name

    @Lob
    @Column(length = 2000)
    private String rationale;

    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 2000)
    private List<String> conditions;

    /** True for a non-approving vote (DECLINE / REFER) — recorded but not counted toward quorum. */
    private boolean dissent;

    /**
     * The {@code WorkflowApproval} id this row projects, in workflow-service. NULL only for
     * committee votes cast before the gate moved into the engine — i.e. exactly the rows that are
     * their own system of record.
     */
    @Column(name = "engine_approval_id")
    private Long engineApprovalId;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant castAt;
}
