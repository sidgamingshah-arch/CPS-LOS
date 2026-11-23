package com.helix.workflow.service;

import com.helix.workflow.entity.WorkItem;
import com.helix.workflow.entity.WorkflowInstance;
import com.helix.workflow.entity.WorkflowStageState;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * WHO OWNS THE DEAL NOW, computed once, server-side, in the service that holds every input (LIFECYCLE-PLAN
 * §5.11, graft 3): the instance, its stages and gates, and every work item of the deal ({@code STAGE_*},
 * {@code DEC:} and {@code CAD:} mirrors). The case view and the case header only QUOTE it.
 *
 * <p>Rules, in order, each with its own basis:</p>
 * <ol>
 *   <li>{@code NOT_TRACKED}: the tracker does not follow the deal's evidence; no owner is chosen.</li>
 *   <li>{@code CLOSED}: the instance has ended.</li>
 *   <li>{@code LIVE_GATE}: a live approval gate on the cursor, always with its tally ({@code gate {mode, quorum,
 *       votesCast, approvals, dissents}}); the open {@code DEC:} row names the owner, else the stage queueKey.</li>
 *   <li>{@code DOMAIN_ROW}: an open domain mirror row for the cursor's role (APPROVAL: CREDIT_DECISION_APPROVAL,
 *       DOCUMENTATION: CAD_DOCUMENTATION).</li>
 *   <li>{@code STAGE_ROW}: an open {@code STAGE_<cursor>} row: its assignee, else its queue.</li>
 *   <li>{@code STAGE_QUEUE}: the cursor stage's declared queueKey, no item open yet.</li>
 *   <li>{@code NONE}: nothing names an owner.</li>
 * </ol>
 */
public final class OwnerVerdict {

    static final String DECISION_TASK = "CREDIT_DECISION_APPROVAL";
    static final String CAD_TASK = "CAD_DOCUMENTATION";
    private static final List<String> OPEN = List.of("OPEN", "ASSIGNED");

    private OwnerVerdict() {
    }

    public static Map<String, Object> compute(WorkflowInstance wf, WorkflowStageState cursor, List<WorkItem> items,
                                              boolean followsEvidence, String gapReason, Map<String, Object> gate) {
        Map<String, Object> o = new LinkedHashMap<>();
        if (cursor != null) {
            o.put("stageKey", cursor.getStageKey());
            o.put("lifecycleRole", cursor.getLifecycleRole());
        }
        if (!followsEvidence) {
            o.put("basis", "NOT_TRACKED");
            o.put("reason", gapReason);
            return o;
        }
        if (!"ACTIVE".equals(wf.getStatus())) {
            o.put("basis", "CLOSED");
            o.put("reason", "the lifecycle is " + wf.getStatus());
            return o;
        }
        if (cursor == null) {
            o.put("basis", "NONE");
            o.put("reason", "the lifecycle has no current stage");
            return o;
        }
        String role = cursor.getLifecycleRole();
        WorkItem dec = open(items, DECISION_TASK, null);
        if (gate != null && cursor.getApprovalQuorum() != null && "IN_PROGRESS".equals(cursor.getStatus())) {
            // A live gate is ALWAYS the verdict, with its tally: the open DEC: row names the owner, else the
            // stage's own approval queue (a mirror-create failure must not drop the gate from the verdict).
            if (dec != null) {
                fill(o, "LIVE_GATE", dec, "from the open approval item (" + dec.getDedupeKey() + ") on a live approval gate");
            } else {
                o.put("basis", "LIVE_GATE");
                o.put("assignee", null);
                o.put("queueKey", cursor.getQueueKey());
                o.put("reason", (cursor.getQueueKey() == null || cursor.getQueueKey().isBlank()
                        ? "stage " + cursor.getStageKey() + " declares no queueKey"
                        : cursor.getQueueKey()) + ", a live approval gate with no open approval item");
            }
            o.put("gate", gate);
            return o;
        }
        WorkItem domain = LifecycleRole.APPROVAL.name().equals(role) ? dec
                : LifecycleRole.DOCUMENTATION.name().equals(role) ? open(items, CAD_TASK, null) : null;
        if (domain != null) {
            fill(o, "DOMAIN_ROW", domain, "from the open " + domain.getTaskType() + " item (" + domain.getDedupeKey() + ")");
            return o;
        }
        WorkItem stageRow = open(items, "STAGE_" + cursor.getStageKey(), "WorkflowInstance");
        if (stageRow != null) {
            fill(o, "STAGE_ROW", stageRow, "from the open stage item " + stageRow.getTaskRef());
            return o;
        }
        if (cursor.getQueueKey() != null && !cursor.getQueueKey().isBlank()) {
            o.put("basis", "STAGE_QUEUE");
            o.put("queueKey", cursor.getQueueKey());
            o.put("reason", cursor.getQueueKey() + ", no item open yet");
            return o;
        }
        o.put("basis", "NONE");
        o.put("reason", "stage " + cursor.getStageKey() + " declares no queueKey and no open item names an owner");
        return o;
    }

    private static WorkItem open(List<WorkItem> items, String taskType, String subjectType) {
        WorkItem found = null;
        for (WorkItem w : items) {
            if (!OPEN.contains(w.getStatus()) || !taskType.equals(w.getTaskType())) continue;
            if (subjectType != null && !subjectType.equals(w.getSubjectType())) continue;
            found = w;   // newest wins (items are oldest first)
        }
        return found;
    }

    private static void fill(Map<String, Object> o, String basis, WorkItem w, String reason) {
        o.put("basis", basis);
        o.put("assignee", w.getAssignee());
        o.put("queueKey", w.getQueueKey());
        o.put("taskRef", w.getTaskRef());
        o.put("taskType", w.getTaskType());
        o.put("subjectType", w.getSubjectType());
        o.put("dedupeKey", w.getDedupeKey());
        o.put("reason", reason);
    }
}
