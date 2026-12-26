package com.helix.workflow.entity;

import com.helix.common.util.JsonAttributeConverters;
import jakarta.persistence.Column;
import jakarta.persistence.Convert;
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
import java.util.List;

/**
 * One named actor's recorded approval (or dissent) on a <b>multi-actor approval gate</b> — a
 * workflow stage that carries {@code approvalQuorum}. This is the ENGINE's own state: the gate's
 * membership, its segregation of duties and its quorum are evaluated here, by the same machinery
 * that owns stage status, so {@code block} / {@code unblock} / {@code send-back} / {@code withdraw}
 * and the SLA sweep act on a committee exactly as they act on any other stage.
 *
 * <h2>Why {@code entryStamp}</h2>
 * <p>Approvals are scoped to ONE ENTRY of the stage ({@code WorkflowStageState.enteredAt} as epoch
 * millis), not to the stage for all time. A {@code send-back} re-arms the stage with a fresh
 * {@code enteredAt}, so the rework round starts from zero approvals <em>without deleting the
 * earlier ones</em> — the ledger stays append-only and the superseded round remains readable. This
 * is the same entry-discriminator the stage-entry task mirror already uses for its dedupe key.</p>
 *
 * <p>A {@code block} / {@code unblock} does NOT change {@code enteredAt}, so pausing a committee
 * preserves the votes already cast — which is the intended difference between "paused" and
 * "sent back for rework".</p>
 */
@Entity
@Table(name = "workflow_approvals", indexes = {
        @Index(name = "idx_wf_appr_gate", columnList = "instanceId,stage_key,entry_stamp"),
        @Index(name = "idx_wf_appr_voter", columnList = "instanceId,stage_key,entry_stamp,approver", unique = true)
})
@Getter
@Setter
public class WorkflowApproval {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long instanceId;

    /** {@code key} is a SQLite reserved word — same column naming fix as WorkflowStageState. */
    @Column(name = "stage_key", nullable = false, length = 40)
    private String stageKey;

    /** The stage entry this approval belongs to ({@code enteredAt} epoch millis). */
    @Column(name = "entry_stamp", nullable = false)
    private long entryStamp;

    @Column(nullable = false, length = 80)
    private String approver;

    /**
     * {@code HUMAN} | {@code AI} | {@code SYSTEM} — ALWAYS from
     * {@link com.helix.workflow.service.ActorTypeResolver}, never from a request body.
     */
    @Column(name = "approver_type", nullable = false, length = 10)
    private String approverType;

    /**
     * The delegated-authority role the CALLING domain service resolved for this approver, recorded
     * verbatim beside the approval.
     *
     * <p>This is deliberately NOT the same kind of field as {@link #approverType}. The engine owns
     * actorType and derives it from the principal, because WHAT KIND of actor acted is a governance
     * class the engine must decide. Ranking credit authorities is not the engine's competence: the
     * DoA matrix and the {@code ACTOR_ROLE} directory live with the service that routes the deal,
     * which resolves the role server-side (never from its own caller's body) before calling here. So
     * this column is informational provenance only — it is inert in every decision the engine makes:
     * it never affects whether an approval COUNTS (that is {@link #outcome}, mapped by the engine)
     * nor WHO may approve (that is {@link #approverType} plus the gate's SoD, both decided here).</p>
     */
    @Column(name = "approver_role", length = 40)
    private String approverRole;

    /** The domain outcome the caller recorded (e.g. {@code Enums.DecisionOutcome} name). */
    @Column(nullable = false, length = 30)
    private String outcome;

    /** Derived HERE from {@link #outcome} (never taken from the body) — only these count to quorum. */
    private boolean approving;

    @Column(length = 2000)
    private String rationale;

    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 2000)
    private List<String> conditions;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant castAt;

    /**
     * Theme T (T1a, V1.310): the SERVICE principal that recorded this vote on the scholar's behalf, on a stage declared
     * SHARIA_BOARD_VOTE ({@code helix.workflow.sharia-vote.recorders}). Null on every other vote and on every vote cast
     * before V1.310, so a week-3 direct engine vote reads as such.
     */
    @Column(name = "recorded_by", length = 120)
    private String recordedBy;
}
