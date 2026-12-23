package com.helix.workflow.entity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.time.Instant;

/**
 * One row per (instance, stage). Materialised at instance creation from the
 * pinned WORKFLOW_DEFINITION payload — `key` is a SQLite reserved word, so we
 * name the column {@code stage_key} (matches the existing platform fix for
 * {@code primary}/{@code limit}).
 */
@Entity
@Table(name = "workflow_stage_states", indexes = {
        @Index(name = "idx_wf_stage_instance", columnList = "instanceId,ordinal", unique = true),
        @Index(name = "idx_wf_stage_status", columnList = "status"),
        @Index(name = "idx_wf_stage_sla", columnList = "slaBreached")
})
@Getter
@Setter
public class WorkflowStageState {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long instanceId;

    @Column(nullable = false)
    private int ordinal;

    @Column(name = "stage_key", nullable = false, length = 40)
    private String stageKey;

    @Column(nullable = false, length = 120)
    private String label;

    /** AI autonomy level — A=autonomous, C=consulting, D=decision-gate, — none. */
    @Column(length = 4)
    private String autonomy;

    private boolean aiAllowed;

    /** When true, only a HUMAN actor may complete this stage. */
    private boolean humanGate;

    private int slaHours;

    @Column(nullable = false, length = 20)
    private String status = "PENDING";    // PENDING | IN_PROGRESS | COMPLETE | BLOCKED | SKIPPED

    private Instant enteredAt;
    private Instant completedAt;

    @Column(length = 80)
    private String completedBy;

    /** {@code HUMAN} | {@code AI} | {@code SYSTEM} — must respect {@link #humanGate}/{@link #autonomy}. */
    @Column(length = 10)
    private String completedByType;

    @Column(length = 400)
    private String note;

    /** Computed at {@link #enteredAt} + slaHours. */
    private Instant slaDueAt;

    private boolean slaBreached;

    @Column(length = 400)
    private String blockedReason;

    /**
     * OPTIONAL parallel-stage-group key (pack stage key {@code parallelGroup}). When
     * null (all existing seeded packs) the engine behaves as a strict linear
     * lifecycle. Stages sharing a group are co-entered and the group advances only
     * when its {@link #joinPolicy} is satisfied.
     */
    @Column(name = "parallel_group", length = 40)
    private String parallelGroup;

    /** OPTIONAL join policy for the parallel group — ALL | ANY | QUORUM:n (default ALL). */
    @Column(name = "join_policy", length = 20)
    private String joinPolicy;

    /**
     * OPTIONAL queue key (pack stage key {@code queueKey}). When present, entering
     * this stage auto-creates a case-management WorkItem (best-effort mirror).
     */
    @Column(name = "queue_key", length = 60)
    private String queueKey;

    /**
     * OPTIONAL auto-advance window in hours (pack stage key {@code autoAdvanceAfterHours}).
     * When non-null AND the stage has dwelt past it, the auto-movement sweep completes this
     * stage as SYSTEM and enters the next. NULL for every existing seeded pack, so the engine
     * behaves byte-identically when the key is absent. A human-gated ({@code humanGate=true})
     * or decision-gate ({@code autonomy=D}) stage is NEVER auto-advanced even if it declares
     * the key — a human still owns that transition.
     */
    @Column(name = "auto_advance_after_hours")
    private Integer autoAdvanceAfterHours;

    /**
     * OPTIONAL auto-lapse window in hours (pack stage key {@code autoLapseAfterHours}). When
     * non-null AND the stage has dwelt past it, the auto-movement sweep lapses the WHOLE
     * instance to {@link #autoLapseToStatus}. NULL for every existing seeded pack.
     */
    @Column(name = "auto_lapse_after_hours")
    private Integer autoLapseAfterHours;

    /**
     * OPTIONAL terminal status an auto-lapse moves the instance to (pack stage key
     * {@code autoLapseToStatus}); defaults to {@code LAPSED} at sweep time when null.
     */
    @Column(name = "auto_lapse_to_status", length = 20)
    private String autoLapseToStatus;

    /**
     * OPTIONAL multi-actor approval quorum. When non-null this stage is an <b>approval gate</b>:
     * it completes only once {@code approvalQuorum} distinct approving actors have been recorded
     * against the CURRENT entry of the stage (see {@link com.helix.workflow.entity.WorkflowApproval}),
     * and every path that would otherwise complete or skip it refuses until then.
     *
     * <p>NULL for every stage of every seeded pack and for every stage materialised from a pack,
     * so the engine's behaviour is byte-identical wherever a gate was not explicitly opened. The
     * key is NOT readable from the WORKFLOW_DEFINITION payload on purpose: a quorum is a
     * delegated-authority fact resolved per deal (amount x grade x deviation) by the DoA matrix,
     * not a property of the lifecycle template.</p>
     */
    @Column(name = "approval_quorum")
    private Integer approvalQuorum;

    /**
     * OPTIONAL segregation-of-duties exclusion for the approval gate: the one actor who may NOT
     * record an approval on it (the proposer / router of the deal). Null means no exclusion. The
     * "no actor approves twice" half of SoD needs no column — it is the uniqueness of
     * {@code (instance, stage, entryStamp, approver)} in the approval ledger.
     */
    @Column(name = "approval_excluded_actor", length = 80)
    private String approvalExcludedActor;

    /**
     * Theme T (V1.250): the vote action the pack stage's {@code approval.action} DECLARES (COMMITTEE_VOTE /
     * SHARIA_BOARD_VOTE), checked by {@code recordApproval} in place of COMMITTEE_VOTE. NULL for every stage without the
     * block, which keeps the engine byte-identical.
     */
    @Column(name = "approval_action", length = 40)
    private String approvalAction;

    /** Theme T (V1.250): the pack stage's {@code approval.minQuorum}; {@code openApprovalGate} refuses a lower quorum. */
    @Column(name = "approval_min_quorum")
    private Integer approvalMinQuorum;

    // ------------------------------------------------------------------ lifecycle evidence (V1.20)

    /**
     * The stage's {@link com.helix.workflow.service.LifecycleRole} name, set at materialise from the pack
     * stage's declared {@code lifecycleRole} (else the stage key, when it is in the vocabulary). NULL means
     * the stage is not evidence-driven: it is human-advanced exactly as before.
     */
    @Column(name = "lifecycle_role", length = 40)
    private String lifecycleRole;

    /**
     * HOW the stage was closed: MANUAL | GATE | CARRIED | JOIN | SWEEP | EVIDENCED | NOT_RECORDED.
     * NULL on a legacy row (unknown) and on an open stage.
     */
    @Column(name = "completion_basis", length = 20)
    private String completionBasis;

    /**
     * The domain principal the OWNER's record names for the act (spread maker, KYC verifier, rating
     * confirmer, decider, CAD checker). Never copied into {@link #completedBy}, which is the recorder.
     */
    @Column(name = "attributed_to", length = 80)
    private String attributedTo;

    /** HUMAN | AI | SYSTEM, resolved by the engine from {@link #attributedTo}, never by the caller. */
    @Column(name = "attributed_to_kind", length = 10)
    private String attributedToKind;

    /** Which domain act closed it (e.g. CREDIT_DECISION_DECIDED, SPREAD_CONFIRMED). */
    @Column(name = "evidence_kind", length = 40)
    private String evidenceKind;

    /** The owner's record the engine re-fetched (e.g. decision:41, cad:7, counterparty:3). */
    @Column(name = "evidence_ref", length = 120)
    private String evidenceRef;

    /** When the evidence was RECORDED here ({@link #completedAt} is when the act happened). */
    @Column(name = "evidenced_at")
    private Instant evidencedAt;

    /**
     * When a send-back last RE-ARMED this stage. Evidence whose act predates it is STALE_EVIDENCE and cannot
     * close the stage; a stage that was never re-armed has no staleness bound.
     */
    @Column(name = "rearmed_at")
    private Instant rearmedAt;

    /** DECLARED | NO_SLA | GAP_BEHIND_ACT, the basis of {@link #slaDueAt}; NULL on a legacy row. */
    @Column(name = "sla_basis", length = 20)
    private String slaBasis;
}
