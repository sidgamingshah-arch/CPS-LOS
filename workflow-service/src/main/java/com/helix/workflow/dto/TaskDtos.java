package com.helix.workflow.dto;

import com.helix.workflow.entity.WorkItem;

import java.util.List;
import java.util.Map;

/** Request/response shapes for the case-management (task) API. DTOs are records. */
public final class TaskDtos {

    private TaskDtos() {
    }

    /**
     * Create a single task. {@code assignee} explicit overrides pool resolution.
     * {@code autoLapseAfterHours} is OPTIONAL (nullable) — when set, the auto-movement
     * sweep lapses the task after that many hours; when null, nothing changes.
     */
    public record CreateTaskRequest(String subjectType, String subjectRef, String taskType,
                                    String queueKey, String assignee, Integer priority,
                                    Integer slaHours, String dedupeKey, String actorType,
                                    Integer autoLapseAfterHours,
                                    Map<String, Object> payload) {
    }

    /** One sibling of a fan-out. */
    public record FanoutMember(String queueKey, String assignee, Integer priority,
                               Integer slaHours, Map<String, Object> payload) {
    }

    /** Create N sibling tasks under one join group. */
    public record FanoutRequest(String subjectType, String subjectRef, String taskType,
                                String joinPolicy, String actorType, List<FanoutMember> members) {
    }

    public record AssignRequest(String assignee, String reason) {
    }

    public record NoteRequest(String note) {
    }

    /** Result of completing a task, including join-group evaluation when applicable. */
    public record CompleteResult(WorkItem task, String joinGroupId, String joinPolicy,
                                 Integer completedCount, Integer totalCount, Boolean joinGroupSatisfied) {
    }

    /** Result of a send-back: the original (now SENT_BACK) and the freshly opened rework task. */
    public record SendBackResult(WorkItem original, WorkItem rework) {
    }

    /** Result of a fan-out. */
    public record FanoutResult(String joinGroupId, String joinPolicy, int total,
                               boolean satisfied, List<WorkItem> tasks) {
    }

    /**
     * THE SYSTEM-MIRROR CLOSE (queue-closes-on-domain-act). A domain service closes ITS OWN mirror task
     * because the domain act it mirrors has happened — a credit decision DECIDED, a CAD case COMPLETED, a
     * noting / IP note / concession / rating approved. It is not a person completing work in a queue: the
     * caller (X-Actor) must be a SERVICE principal, the task is named by its full mirror identity
     * ({@code subjectType}, {@code subjectRef}, {@code taskType}, {@code dedupeKey}), and
     * {@code onBehalfOf} names who performed the domain act, so the closed row and the audit say both.
     *
     * <p>{@code closeAs} is {@code COMPLETED} (default) or {@code WITHDRAWN} (the domain object was
     * withdrawn, not decided). {@code stagesThrough} optionally names a workflow stage key: every still-open
     * stage-entry row ({@code WORKFLOW_STAGE_ENTRY}) of the same subject whose stage sits at or before it
     * in the deal's lifecycle is closed on the same act (a DECIDED decision means the deal is past
     * {@code APPROVAL}; a COMPLETED CAD case means it is past {@code DOCUMENTATION}) — only when the caller holds
     * a mirror row under the named identity, so a made-up identity sweeps nothing. {@code stagesOpenedBefore}
     * (ISO-8601, optional) bounds that sweep to stage rows opened at or before the domain act, so a
     * reconciliation run long after the act never closes a stage row a later send-back re-opened.</p>
     */
    public record MirrorCloseRequest(String subjectType, String subjectRef, String taskType, String dedupeKey,
                                     String onBehalfOf, String domainAct, String note, String closeAs,
                                     String stagesThrough, String stagesOpenedBefore) {
    }

    /**
     * What a system-mirror close did. {@code outcome}: {@code COMPLETED} / {@code WITHDRAWN} (open rows were
     * closed), {@code ALREADY_CLOSED} (the mirror exists and is terminal — idempotent), {@code NO_TASK} (no
     * mirror under that identity — e.g. it was never created because workflow-service was down at the time).
     */
    public record MirrorCloseResult(String outcome, String completedBy, String onBehalfOf, String domainAct,
                                    List<WorkItem> closed, List<WorkItem> stageRowsClosed) {
    }
}
