package com.helix.workflow.service;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.web.ApiException;
import com.helix.workflow.client.WorkflowMasterClient;
import com.helix.workflow.client.WorkflowMasterClient.MasterRecordDto;
import com.helix.workflow.dto.TaskDtos.CompleteResult;
import com.helix.workflow.dto.TaskDtos.CreateTaskRequest;
import com.helix.workflow.dto.TaskDtos.FanoutMember;
import com.helix.workflow.dto.TaskDtos.FanoutRequest;
import com.helix.workflow.dto.TaskDtos.FanoutResult;
import com.helix.workflow.dto.TaskDtos.MirrorCloseRequest;
import com.helix.workflow.dto.TaskDtos.MirrorCloseResult;
import com.helix.workflow.dto.TaskDtos.SendBackResult;
import com.helix.workflow.entity.QueueCursor;
import com.helix.workflow.entity.WorkItem;
import com.helix.workflow.entity.WorkItemEvent;
import com.helix.workflow.entity.WorkflowInstance;
import com.helix.workflow.entity.WorkflowStageState;
import com.helix.workflow.repo.QueueCursorRepository;
import com.helix.workflow.repo.WorkItemEventRepository;
import com.helix.workflow.repo.WorkItemRepository;
import com.helix.workflow.repo.WorkflowInstanceRepository;
import com.helix.workflow.repo.WorkflowStageStateRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.TreeMap;
import java.util.concurrent.ThreadLocalRandom;

/**
 * Case-management (task) layer. A task is a <b>mirror</b> over the authoritative
 * domain status machines: it records who must act and the TAT timeline, but it
 * never approves anything and holds no credit figures. Assignment is driven by the
 * {@code ASSIGNMENT_POOL} master (round-robin / least-loaded / manual), skipping
 * members who are out-of-office per the {@code OOO_CALENDAR} master.
 *
 * <p><b>The masters are read BEFORE the transaction, never inside it.</b> Every {@code @Transactional} path
 * here that reads them runs pinned to a snapshot its caller took outside the transaction — the task
 * controller ({@code WorkflowMasterClient.prefetched}) or the engine's own write transaction — so no
 * config-service call is made while the single SQLite connection is held; an unpinned read inside a
 * transaction is refused by the master client (it reads as empty, loudly).</p>
 */
@Service
public class WorkItemService {

    private static final Logger log = LoggerFactory.getLogger(WorkItemService.class);

    private static final List<String> OPEN_STATES = List.of("OPEN", "ASSIGNED");
    // "LAPSED" is a terminal, auto-movement-only status (no task is ever LAPSED today), so adding
    // it here leaves every existing flow byte-identical while blocking re-work on a lapsed task.
    private static final List<String> TERMINAL = List.of("COMPLETED", "WITHDRAWN", "CANCELLED", "SENT_BACK", "LAPSED");

    private final WorkItemRepository items;
    private final WorkItemEventRepository events;
    private final QueueCursorRepository cursors;
    private final WorkflowMasterClient masters;
    private final AuditService audit;

    /** Optional — resolves an actor's directory roles for role-based pool gating. */
    private final ActorDirectory actorDirectory;

    /** Read-only here: the deal's stage order, so a system-mirror close can retire its stage-entry rows. */
    private final WorkflowInstanceRepository instances;
    private final WorkflowStageStateRepository stageStates;

    public WorkItemService(WorkItemRepository items, WorkItemEventRepository events,
                           QueueCursorRepository cursors, WorkflowMasterClient masters,
                           AuditService audit,
                           @Autowired(required = false) ActorDirectory actorDirectory,
                           WorkflowInstanceRepository instances,
                           WorkflowStageStateRepository stageStates) {
        this.items = items;
        this.events = events;
        this.cursors = cursors;
        this.masters = masters;
        this.audit = audit;
        this.actorDirectory = actorDirectory;
        this.instances = instances;
        this.stageStates = stageStates;
    }

    // =============================================================== create

    @Transactional
    public WorkItem create(CreateTaskRequest req, String actor) {
        if (req == null || blank(req.subjectType()) || blank(req.subjectRef()) || blank(req.taskType())) {
            throw ApiException.badRequest("subjectType, subjectRef and taskType are required");
        }
        String dedupe = req.dedupeKey() == null ? "" : req.dedupeKey().trim();
        Optional<WorkItem> existing = items.findFirstBySubjectTypeAndSubjectRefAndTaskTypeAndDedupeKey(
                req.subjectType(), req.subjectRef(), req.taskType(), dedupe);
        if (existing.isPresent()) {
            // Idempotent — re-creating the same logical task returns the existing one.
            return existing.get();
        }

        WorkItem wi = new WorkItem();
        wi.setTaskRef(freshRef());
        wi.setSubjectType(req.subjectType());
        wi.setSubjectRef(req.subjectRef());
        wi.setTaskType(req.taskType());
        wi.setQueueKey(req.queueKey());
        wi.setDedupeKey(dedupe);
        wi.setPriority(req.priority() == null ? 5 : req.priority());
        wi.setCreatedBy(actor);
        wi.setAutoLapseAfterHours(req.autoLapseAfterHours());
        wi.setPayload(req.payload() == null ? Map.of() : req.payload());

        PoolSpec pool = resolvePool(req.queueKey());

        // Resolve assignee: an explicit assignee wins; otherwise the pool strategy decides.
        String assignee = !blank(req.assignee()) ? req.assignee() : assignFromPool(req.queueKey(), pool);
        if (!blank(assignee)) {
            wi.setAssignee(assignee);
            wi.setStatus("ASSIGNED");
        } else {
            wi.setStatus("OPEN");
        }

        Integer sla = req.slaHours() != null ? req.slaHours() : pool.slaHours();
        if (sla != null && sla > 0) {
            wi.setSlaHours(sla);
            wi.setDueAt(Instant.now().plusSeconds(sla * 3600L));
        }

        WorkItem saved = items.save(wi);
        String actorType = normalizeActorType(req.actorType(), actor);
        appendEvent(saved.getTaskRef(), "CREATED", actor, actorType,
                "Task " + saved.getTaskType() + " opened for " + saved.getSubjectRef());
        if (!blank(assignee)) {
            appendEvent(saved.getTaskRef(), "ASSIGNED", actor, actorType, "Auto-assigned to " + assignee);
        }
        stampCreate(actor, actorType, saved);
        return saved;
    }

    // =============================================================== fan-out + join

    @Transactional
    public FanoutResult fanout(FanoutRequest req, String actor) {
        if (req == null || blank(req.subjectType()) || blank(req.subjectRef()) || blank(req.taskType())) {
            throw ApiException.badRequest("subjectType, subjectRef and taskType are required");
        }
        if (req.members() == null || req.members().isEmpty()) {
            throw ApiException.badRequest("fan-out requires at least one member");
        }
        String groupId = "JG-" + rand6();
        String policy = blank(req.joinPolicy()) ? "ALL" : req.joinPolicy().trim().toUpperCase(Locale.ROOT);
        String actorType = normalizeActorType(req.actorType(), actor);

        List<WorkItem> created = new ArrayList<>();
        int idx = 0;
        for (FanoutMember m : req.members()) {
            WorkItem wi = new WorkItem();
            wi.setTaskRef(freshRef());
            wi.setSubjectType(req.subjectType());
            wi.setSubjectRef(req.subjectRef());
            wi.setTaskType(req.taskType());
            wi.setQueueKey(m.queueKey());
            wi.setDedupeKey(groupId + ":" + idx);
            wi.setPriority(m.priority() == null ? 5 : m.priority());
            wi.setJoinGroupId(groupId);
            wi.setJoinPolicy(policy);
            wi.setCreatedBy(actor);
            wi.setPayload(m.payload() == null ? Map.of() : m.payload());

            PoolSpec pool = resolvePool(m.queueKey());
            String assignee = !blank(m.assignee()) ? m.assignee() : assignFromPool(m.queueKey(), pool);
            if (!blank(assignee)) {
                wi.setAssignee(assignee);
                wi.setStatus("ASSIGNED");
            } else {
                wi.setStatus("OPEN");
            }
            Integer sla = m.slaHours() != null ? m.slaHours() : pool.slaHours();
            if (sla != null && sla > 0) {
                wi.setSlaHours(sla);
                wi.setDueAt(Instant.now().plusSeconds(sla * 3600L));
            }
            WorkItem saved = items.save(wi);
            appendEvent(saved.getTaskRef(), "CREATED", actor, actorType,
                    "Fan-out sibling (" + policy + ") for " + saved.getSubjectRef());
            if (!blank(assignee)) {
                appendEvent(saved.getTaskRef(), "ASSIGNED", actor, actorType, "Auto-assigned to " + assignee);
            }
            created.add(saved);
            idx++;
        }
        // ATTRIBUTION (defect fixed): this stamped a NAMED-HUMAN act unconditionally — with the
        // literal "system" as the actor name when X-Actor was blank — while every WorkItemEvent
        // row minted in the loop above carries `actorType`, which TaskController derives
        // server-side and pins to SYSTEM for a system principal. A fan-out driven by a system
        // integration was therefore recorded as a person's act on the one record an examiner
        // reads. The stamp now follows the type those rows carry.
        stampActed(actorType, actor, "TASK_FANOUT", "WorkItemGroup", groupId,
                "Fanned out %d %s task(s) with join %s".formatted(created.size(), req.taskType(), policy),
                Map.of("joinGroupId", groupId, "joinPolicy", policy, "count", created.size(),
                        "subjectRef", req.subjectRef()));
        return new FanoutResult(groupId, policy, created.size(), false, created);
    }

    // =============================================================== claim / assign / complete

    @Transactional
    public WorkItem claim(String taskRef, String actor) {
        WorkItem wi = require(taskRef);
        if (!"OPEN".equals(wi.getStatus())) {
            throw ApiException.conflict("Task " + taskRef + " is not claimable (status " + wi.getStatus() + ")");
        }
        if (blank(actor)) {
            throw ApiException.forbiddenAutonomy("A named actor (X-Actor) is required to claim a task");
        }
        PoolSpec pool = resolvePool(wi.getQueueKey());
        if (!isMember(pool, actor)) {
            throw ApiException.forbiddenAutonomy(
                    "Actor '" + actor + "' is not a member of the '" + wi.getQueueKey()
                    + "' pool and cannot claim this task");
        }
        wi.setAssignee(actor);
        wi.setStatus("ASSIGNED");
        WorkItem saved = items.save(wi);
        appendEvent(taskRef, "CLAIMED", actor, "HUMAN", "Claimed from queue " + wi.getQueueKey());
        audit.human(actor, "TASK_CLAIMED", "WorkItem", taskRef,
                "Claimed " + wi.getTaskType() + " for " + wi.getSubjectRef(), Map.of("queueKey", str(wi.getQueueKey())));
        return saved;
    }

    @Transactional
    public WorkItem assign(String taskRef, String targetAssignee, String reason, String actor) {
        if (blank(reason)) {
            throw ApiException.badRequest("A reason is mandatory to reassign a task");
        }
        WorkItem wi = require(taskRef);
        if (TERMINAL.contains(wi.getStatus())) {
            throw ApiException.conflict("Cannot reassign a " + wi.getStatus() + " task");
        }
        PoolSpec pool = resolvePool(wi.getQueueKey());
        if (!isSupervisor(pool, actor)) {
            throw ApiException.forbiddenAutonomy(
                    "Actor '" + actor + "' is not a supervisor of the '" + wi.getQueueKey()
                    + "' pool and cannot reassign this task");
        }
        wi.setAssignee(blank(targetAssignee) ? null : targetAssignee);
        wi.setStatus(blank(targetAssignee) ? "OPEN" : "ASSIGNED");
        WorkItem saved = items.save(wi);
        appendEvent(taskRef, "REASSIGNED", actor, "HUMAN",
                "Reassigned to " + str(targetAssignee) + " — " + reason);
        audit.human(actor, "TASK_REASSIGNED", "WorkItem", taskRef,
                "Reassigned to %s (%s)".formatted(str(targetAssignee), reason),
                Map.of("assignee", str(targetAssignee), "reason", reason));
        return saved;
    }

    @Transactional
    public CompleteResult complete(String taskRef, String note, String actor) {
        // The task ref may be a random TSK- ref (direct completion) OR a dedupeKey
        // (the TaskClient mirror-complete path — callers pass e.g. "NTG:<ref>"). Resolve
        // the direct ref first, then fall back to the newest still-open WorkItem for that key.
        Optional<WorkItem> direct = items.findByTaskRef(taskRef);
        boolean resolvedByDedupe = direct.isEmpty();
        WorkItem wi = direct.orElseGet(() ->
                items.findFirstByDedupeKeyAndStatusInOrderByIdDesc(taskRef, OPEN_STATES)
                        .orElseThrow(() -> ApiException.notFound("No task: " + taskRef)));
        String ref = wi.getTaskRef();
        if (TERMINAL.contains(wi.getStatus())) {
            throw ApiException.conflict("Task " + ref + " is already " + wi.getStatus());
        }
        PoolSpec pool = resolvePool(wi.getQueueKey());
        boolean isAssignee = !blank(wi.getAssignee()) && wi.getAssignee().equalsIgnoreCase(actor);
        boolean mayComplete = isAssignee || isSupervisor(pool, actor);
        // A mirror task holds no human assignee; when it is resolved via its dedupeKey (the
        // originating SYSTEM/TaskClient mirror-complete path) closing it carries no ownership,
        // so a pool role is not required — but it IS the system-mirror path, so only a SERVICE
        // principal may take it (queue-closes-on-domain-act). It used to admit anybody: a person who
        // was neither a pool member nor a supervisor could close a queue's unassigned work by naming
        // its dedupe key. A CLAIMED task keeps its assignee/supervisor gate. Domain services now close
        // their mirrors through mirrorClose(); this arm remains for an unassigned task named by key.
        // NAMED: PrincipalKind's name rule reads an ABSENT actor as SERVICE, so a request that simply omits
        // X-Actor would otherwise walk through the very arm this gate closes.
        if (!mayComplete && resolvedByDedupe && blank(wi.getAssignee()) && !blank(actor)) {
            mayComplete = principalKindOf(actor) == PrincipalKind.SERVICE;
        }
        if (!mayComplete) {
            throw ApiException.forbiddenAutonomy(
                    "Only the current assignee or a pool supervisor may complete task " + ref
                    + (resolvedByDedupe && blank(wi.getAssignee())
                    ? " (an unassigned mirror task closes by its dedupe key only for a SERVICE principal)" : ""));
        }
        Instant now = Instant.now();
        if (wi.getDueAt() != null && now.isAfter(wi.getDueAt())) {
            wi.setSlaBreached(true);
        }
        wi.setStatus("COMPLETED");
        WorkItem saved = items.save(wi);
        // The dedupe-key arm above is the giveaway: this method KNOWS that path is a SERVICE principal
        // closing a task that holds no human assignee, writes SYSTEM onto the WorkItemEvent row for
        // exactly that case — and used to stamp audit.human for it anyway, naming "system" as the human.
        String completedByType = normalizeActorType(null, actor);
        appendEvent(ref, "COMPLETED", actor, completedByType, note);
        stampActed(completedByType, actor, "TASK_COMPLETED", "WorkItem", ref,
                "Completed " + wi.getTaskType() + " for " + wi.getSubjectRef(),
                Map.of("subjectRef", str(wi.getSubjectRef()), "slaBreached", wi.isSlaBreached()));

        // Join-group evaluation.
        if (!blank(wi.getJoinGroupId())) {
            List<WorkItem> siblings = items.findByJoinGroupIdOrderByIdAsc(wi.getJoinGroupId());
            int completed = (int) siblings.stream().filter(s -> "COMPLETED".equals(s.getStatus())).count();
            int total = siblings.size();
            boolean satisfied = JoinPolicy.satisfied(wi.getJoinPolicy(), completed, total);
            return new CompleteResult(saved, wi.getJoinGroupId(), wi.getJoinPolicy(), completed, total, satisfied);
        }
        return new CompleteResult(saved, null, null, null, null, null);
    }

    // =============================================================== system-mirror close (domain act)

    /** The stage-entry hook's payload marker (WorkflowEngine.fireStageEntryHook). */
    static final String STAGE_ENTRY_SOURCE = "WORKFLOW_STAGE_ENTRY";
    /** Marker written on a row this path closed — what distinguishes it from a person's completion. */
    public static final String SYSTEM_MIRROR_PATH = "SYSTEM_MIRROR";
    private static final List<String> MIRROR_CLOSE_AS = List.of("COMPLETED", "WITHDRAWN");

    /**
     * QUEUE ROWS CLOSE WHEN THE DOMAIN ACT HAPPENS. A domain service closes the mirror task it opened, by
     * its full mirror identity, because the domain act that task stood for has been performed. This is the
     * path {@link #complete} could not serve: a mirror task the pool auto-assigned (approval.queue is
     * ROUND_ROBIN) belongs to a person, so the old mirror-complete — posted as the DECIDER — was refused 403
     * whenever the decider was not that assignee (a committee, another officer, the CAD checker), the client
     * swallowed the refusal, and the row sat ASSIGNED forever beside a DECIDED decision.
     *
     * <h2>Who may call it</h2>
     * <ul>
     *   <li>ONLY a {@link PrincipalKind#SERVICE} principal ({@code system.<service>}, or a principal the
     *       ACTOR_ROLE master declares {@code principalKind: SERVICE}). A HUMAN or an AI_AGENT is refused 403:
     *       a person completes a task through {@link #complete} as its assignee or a pool supervisor, and this
     *       path can never be used to close another person's task on a person's say-so.</li>
     *   <li>A row whose payload records the service that opened it ({@code mirroredBy}, stamped by
     *       TaskClient) may be closed only by THAT service — 403 otherwise, nothing mutated. A legacy row with
     *       no such stamp is matched on its full identity (subjectType + subjectRef + taskType + dedupeKey).</li>
     *   <li>{@code onBehalfOf} — who performed the domain act — is mandatory and is recorded on the row
     *       ({@code completedBy} / {@code onBehalfOf} / {@code domainAct} / {@code completionPath}), on its
     *       timeline event (SYSTEM) and on the audit stamp. The person's own act stays on the domain
     *       service's trail (DECISION_RECORDED, CAD_COMPLETED, ...); this records its queue consequence.</li>
     * </ul>
     *
     * <p>Idempotent: a second close finds nothing open and answers {@code ALREADY_CLOSED}; an identity with no
     * row answers {@code NO_TASK} (200 — absence is information, not a refusal).</p>
     */
    @Transactional
    public MirrorCloseResult mirrorClose(MirrorCloseRequest req, String actor) {
        if (blank(actor)) {
            throw ApiException.forbiddenAutonomy("The system-mirror close needs a NAMED service principal in"
                    + " X-Actor (system.<service>) — a blank actor cannot be recorded as the closer");
        }
        PrincipalKind kind = principalKindOf(actor);
        if (kind != PrincipalKind.SERVICE) {
            throw ApiException.forbiddenAutonomy("The system-mirror close is a domain service closing its own"
                    + " mirror task after the domain act; '" + actor + "' is "
                    + (kind == null ? "an UNRESOLVED principal (directory unavailable)" : "a " + kind + " principal")
                    + ". A person completes a task as its assignee or a pool supervisor via"
                    + " POST /api/tasks/{ref}/complete");
        }
        if (req == null || blank(req.subjectType()) || blank(req.subjectRef()) || blank(req.taskType())
                || blank(req.dedupeKey())) {
            throw ApiException.badRequest("subjectType, subjectRef, taskType and dedupeKey (the mirror's full"
                    + " identity) are required");
        }
        if (blank(req.onBehalfOf())) {
            throw ApiException.badRequest("onBehalfOf — the principal who performed the domain act — is required");
        }
        String closeAs = blank(req.closeAs()) ? "COMPLETED" : req.closeAs().trim().toUpperCase(Locale.ROOT);
        if (!MIRROR_CLOSE_AS.contains(closeAs)) {
            throw ApiException.badRequest("closeAs must be COMPLETED or WITHDRAWN (got " + req.closeAs() + ")");
        }
        String key = req.dedupeKey().trim();
        String reworkPrefix = key + ":rework:";
        // The mirror, and any rework rows a send-back opened under it (same subject + task type).
        List<WorkItem> family = items.findBySubjectTypeAndSubjectRefOrderByIdDesc(req.subjectType(), req.subjectRef())
                .stream()
                .filter(w -> req.taskType().equals(w.getTaskType()))
                .filter(w -> key.equals(w.getDedupeKey())
                        || (w.getDedupeKey() != null && w.getDedupeKey().startsWith(reworkPrefix)))
                .toList();
        List<WorkItem> open = family.stream().filter(w -> OPEN_STATES.contains(w.getStatus())).toList();
        for (WorkItem w : open) {
            Object owner = w.getPayload() == null ? null : w.getPayload().get("mirroredBy");
            if (owner != null && !String.valueOf(owner).isBlank()
                    && !String.valueOf(owner).equalsIgnoreCase(actor)) {
                throw ApiException.forbiddenAutonomy("Task " + w.getTaskRef() + " (" + key + ") is the mirror of '"
                        + owner + "', not of '" + actor + "' — a service closes only its own mirror tasks");
            }
        }
        List<WorkItem> closed = new ArrayList<>();
        for (WorkItem w : open) {
            closed.add(closeAsMirror(w, closeAs, actor, req));
        }
        Instant stagesOpenedBefore = null;
        if (!blank(req.stagesOpenedBefore())) {
            stagesOpenedBefore = parseInstant(req.stagesOpenedBefore().trim());
            if (stagesOpenedBefore == null) {
                throw ApiException.badRequest("stagesOpenedBefore must be an ISO-8601 instant (got "
                        + req.stagesOpenedBefore() + ")");
            }
        }
        // The stage sweep rides ONLY on a mirror this caller actually holds under the named identity (open or
        // already closed; stamped with this caller as mirroredBy, or a legacy row with no stamp). Without one,
        // a service principal could name a made-up identity and retire any deal's stage rows.
        boolean holdsMirror = family.stream().anyMatch(w -> {
            Object owner = w.getPayload() == null ? null : w.getPayload().get("mirroredBy");
            return owner == null || String.valueOf(owner).isBlank() || String.valueOf(owner).equalsIgnoreCase(actor);
        });
        List<WorkItem> stageRows = blank(req.stagesThrough()) || !holdsMirror
                ? List.of() : closeStageRowsThrough(req.subjectRef(), req.stagesThrough().trim(),
                        stagesOpenedBefore, actor, req);
        String outcome = !closed.isEmpty() ? closeAs : (family.isEmpty() ? "NO_TASK" : "ALREADY_CLOSED");
        return new MirrorCloseResult(outcome, actor, req.onBehalfOf(), req.domainAct(), closed, stageRows);
    }

    /**
     * The engine's stage-entry rows for this deal whose stage sits at or before {@code throughStageKey} in the
     * deal's own lifecycle (its instance's stage order). Without an instance — or when the instance has no
     * such stage — only rows of exactly that stage are eligible. Only rows the engine minted
     * ({@code payload.source == WORKFLOW_STAGE_ENTRY}) are touched, and the engine's stage state is NOT
     * moved: the row is the queue's view of the deal; the stage machine stays the engine's. With
     * {@code openedBefore}, a row created after that instant (a later re-entry) is left open.
     */
    private List<WorkItem> closeStageRowsThrough(String subjectRef, String throughStageKey, Instant openedBefore,
                                                 String actor, MirrorCloseRequest req) {
        Set<String> eligible = new java.util.HashSet<>();
        eligible.add(throughStageKey);
        WorkflowInstance wf = instances.findByApplicationReference(subjectRef).orElse(null);
        if (wf != null) {
            List<WorkflowStageState> ordered = stageStates.findByInstanceIdOrderByOrdinalAsc(wf.getId());
            Integer through = ordered.stream().filter(s -> throughStageKey.equals(s.getStageKey()))
                    .map(WorkflowStageState::getOrdinal).findFirst().orElse(null);
            if (through != null) {
                for (WorkflowStageState s : ordered) {
                    if (s.getOrdinal() <= through) eligible.add(s.getStageKey());
                }
            }
        }
        List<WorkItem> out = new ArrayList<>();
        for (WorkItem w : items.findBySubjectTypeAndSubjectRefOrderByIdDesc("WorkflowInstance", subjectRef)) {
            if (!OPEN_STATES.contains(w.getStatus())) continue;
            if (w.getTaskType() == null || !w.getTaskType().startsWith("STAGE_")) continue;
            if (!eligible.contains(w.getTaskType().substring("STAGE_".length()))) continue;
            Object source = w.getPayload() == null ? null : w.getPayload().get("source");
            if (!STAGE_ENTRY_SOURCE.equals(source)) continue;
            if (openedBefore != null && w.getCreatedAt() != null && w.getCreatedAt().isAfter(openedBefore)) continue;
            out.add(closeAsMirror(w, "COMPLETED", actor, req));
        }
        return out;
    }

    /** Marker written on a stage-entry row the ENGINE closed because its stage closed (LIFECYCLE-PLAN §5.5). */
    public static final String ENGINE_STAGE_CLOSED_PATH = "ENGINE_STAGE_CLOSED";
    /** The principal the engine records as the closer of its own stage-entry rows. */
    public static final String ENGINE_PRINCIPAL = "system.workflow-service";

    /**
     * ENGINE-OWNED STAGE ROWS CLOSE WHEN THEIR STAGE CLOSES, by any path (graft 4). Closes the open
     * {@code STAGE_<stageKey>} entry rows the engine minted for this deal ({@code payload.source ==
     * WORKFLOW_STAGE_ENTRY}), in the CALLER's transaction (same module, same DB; no REQUIRES_NEW).
     * {@code stageKey == null} closes every open stage-entry row of the deal (an instance that ended).
     *
     * <p>{@code completedBy} is {@value #ENGINE_PRINCIPAL} (SYSTEM), {@code onBehalfOf} the human who acted
     * (or the attributed human; the recorder when none is named). Idempotent with {@link #mirrorClose}:
     * whichever runs second finds nothing open.</p>
     *
     * @param closeAs COMPLETED for a stage that COMPLETED, WITHDRAWN for a skip or an ended instance
     * @return the rows closed (empty when none was open)
     */
    @Transactional
    public List<WorkItem> closeEngineStageRows(String applicationReference, String stageKey, String closeAs,
                                               String onBehalfOf, String domainAct, String stageCompletionBasis) {
        List<WorkItem> out = new ArrayList<>();
        if (blank(applicationReference)) return out;
        String as = MIRROR_CLOSE_AS.contains(closeAs) ? closeAs : "COMPLETED";
        for (WorkItem w : items.findBySubjectTypeAndSubjectRefOrderByIdDesc("WorkflowInstance", applicationReference)) {
            if (!OPEN_STATES.contains(w.getStatus())) continue;
            if (w.getTaskType() == null || !w.getTaskType().startsWith("STAGE_")) continue;
            if (stageKey != null && !w.getTaskType().equals("STAGE_" + stageKey)) continue;
            Object source = w.getPayload() == null ? null : w.getPayload().get("source");
            if (!STAGE_ENTRY_SOURCE.equals(source)) continue;
            out.add(closeAsEngine(w, as, blank(onBehalfOf) ? ENGINE_PRINCIPAL : onBehalfOf, domainAct,
                    stageCompletionBasis));
        }
        return out;
    }

    private WorkItem closeAsEngine(WorkItem wi, String closeAs, String onBehalfOf, String domainAct, String basis) {
        Instant now = Instant.now();
        if (wi.getDueAt() != null && now.isAfter(wi.getDueAt())) {
            wi.setSlaBreached(true);
        }
        String priorStatus = wi.getStatus();
        String priorAssignee = wi.getAssignee();
        boolean completed = "COMPLETED".equals(closeAs);
        wi.setStatus(closeAs);
        Map<String, Object> p = new LinkedHashMap<>(wi.getPayload() == null ? Map.of() : wi.getPayload());
        p.put("completedBy", ENGINE_PRINCIPAL);
        p.put("onBehalfOf", onBehalfOf);
        p.put("domainAct", str(domainAct));
        p.put("completionPath", ENGINE_STAGE_CLOSED_PATH);
        p.put("stageCompletionBasis", str(basis));
        p.put("closedAt", now.toString());
        wi.setPayload(p);
        WorkItem saved = items.save(wi);
        appendEvent(saved.getTaskRef(), closeAs, ENGINE_PRINCIPAL, "SYSTEM",
                "%s with its stage on behalf of %s (%s, %s)".formatted(completed ? "Closed" : "Withdrawn",
                        onBehalfOf, blank(domainAct) ? "stage closed" : domainAct, str(basis)));
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("subjectRef", str(wi.getSubjectRef()));
        detail.put("dedupeKey", str(wi.getDedupeKey()));
        detail.put("completedBy", ENGINE_PRINCIPAL);
        detail.put("onBehalfOf", onBehalfOf);
        detail.put("domainAct", str(domainAct));
        detail.put("completionPath", ENGINE_STAGE_CLOSED_PATH);
        detail.put("stageCompletionBasis", str(basis));
        detail.put("priorStatus", str(priorStatus));
        detail.put("priorAssignee", str(priorAssignee));
        stampActed("SYSTEM", ENGINE_PRINCIPAL, completed ? "TASK_COMPLETED" : "TASK_WITHDRAWN", "WorkItem",
                saved.getTaskRef(), "%s %s for %s: its stage closed (%s), on behalf of %s".formatted(
                        completed ? "Completed" : "Withdrew", wi.getTaskType(), wi.getSubjectRef(), str(basis),
                        onBehalfOf), detail);
        return saved;
    }

    /** Every work item of a deal (stage rows, DEC: and CAD: mirrors), oldest first, for the owner verdict. */
    @Transactional(readOnly = true)
    public List<WorkItem> forDeal(String applicationReference) {
        return items.findBySubjectRefOrderByIdAsc(applicationReference);
    }

    private WorkItem closeAsMirror(WorkItem wi, String closeAs, String actor, MirrorCloseRequest req) {
        Instant now = Instant.now();
        if (wi.getDueAt() != null && now.isAfter(wi.getDueAt())) {
            wi.setSlaBreached(true);
        }
        String priorAssignee = wi.getAssignee();
        String priorStatus = wi.getStatus();
        boolean completed = "COMPLETED".equals(closeAs);
        wi.setStatus(closeAs);
        Map<String, Object> p = new LinkedHashMap<>(wi.getPayload() == null ? Map.of() : wi.getPayload());
        p.put("completedBy", actor);
        p.put("onBehalfOf", req.onBehalfOf());
        p.put("domainAct", str(req.domainAct()));
        p.put("completionPath", SYSTEM_MIRROR_PATH);
        p.put("closedAt", now.toString());
        wi.setPayload(p);
        WorkItem saved = items.save(wi);
        String act = blank(req.domainAct()) ? "the domain act" : req.domainAct();
        appendEvent(saved.getTaskRef(), closeAs, actor, "SYSTEM",
                "%s on behalf of %s (%s)%s".formatted(completed ? "Closed" : "Withdrawn", req.onBehalfOf(), act,
                        blank(req.note()) ? "" : " — " + req.note()));
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("subjectRef", str(wi.getSubjectRef()));
        detail.put("dedupeKey", str(wi.getDedupeKey()));
        detail.put("completedBy", actor);
        detail.put("onBehalfOf", req.onBehalfOf());
        detail.put("domainAct", str(req.domainAct()));
        detail.put("completionPath", SYSTEM_MIRROR_PATH);
        detail.put("priorStatus", str(priorStatus));
        detail.put("priorAssignee", str(priorAssignee));
        detail.put("slaBreached", wi.isSlaBreached());
        stampActed("SYSTEM", actor, completed ? "TASK_COMPLETED" : "TASK_WITHDRAWN", "WorkItem", saved.getTaskRef(),
                "%s %s for %s — %s, closed by %s on behalf of %s".formatted(completed ? "Completed" : "Withdrew",
                        wi.getTaskType(), wi.getSubjectRef(), act, actor, req.onBehalfOf()),
                detail);
        return saved;
    }

    /**
     * The principal's KIND: the system-principal name rule first (no directory read), then the governed
     * ACTOR_ROLE directory. With no directory wired only the name rule can make a service; a fail-open outage
     * answers {@code null} (unknown), which the caller refuses — an outage never mints a SERVICE.
     */
    private PrincipalKind principalKindOf(String actor) {
        PrincipalKind byName = PrincipalKind.byName(actor);
        if (byName != null) return byName;
        if (actorDirectory == null) return PrincipalKind.HUMAN;
        DirectoryPin.Pin pin = DirectoryPin.forActor(actor);
        if (pin != null && pin.principalKind() != null) {
            return pin.principalKind().get();   // read before the engine's write transaction opened (#302)
        }
        return actorDirectory.principalKind(actor);
    }

    // =============================================================== send-back (rework)

    @Transactional
    public SendBackResult sendBack(String taskRef, String note, String actor) {
        if (blank(actor)) {
            throw ApiException.forbiddenAutonomy("A named actor (X-Actor) is required to send a task back");
        }
        WorkItem wi = require(taskRef);
        if (TERMINAL.contains(wi.getStatus())) {
            throw ApiException.conflict("Cannot send back a " + wi.getStatus() + " task");
        }
        // Authorize like complete(): only the current assignee or a pool supervisor may send back.
        PoolSpec pool = resolvePool(wi.getQueueKey());
        boolean isAssignee = !blank(wi.getAssignee()) && wi.getAssignee().equalsIgnoreCase(actor);
        if (!isAssignee && !isSupervisor(pool, actor)) {
            throw ApiException.forbiddenAutonomy(
                    "Only the current assignee or a pool supervisor may send back task " + taskRef);
        }
        wi.setStatus("SENT_BACK");
        WorkItem original = items.save(wi);
        String sentBackByType = normalizeActorType(null, actor);
        appendEvent(taskRef, "SENT_BACK", actor, sentBackByType, note);

        // Open a REWORK task back to the originator (or the queue if unknown), reworkCycle+1.
        int cycle = wi.getReworkCycle() + 1;
        String originator = originatorOf(taskRef);
        WorkItem rw = new WorkItem();
        rw.setTaskRef(freshRef());
        rw.setSubjectType(wi.getSubjectType());
        rw.setSubjectRef(wi.getSubjectRef());
        rw.setTaskType(wi.getTaskType());
        rw.setQueueKey(wi.getQueueKey());
        rw.setDedupeKey((blank(wi.getDedupeKey()) ? "" : wi.getDedupeKey()) + ":rework:" + cycle);
        rw.setPriority(wi.getPriority());
        rw.setReworkCycle(cycle);
        rw.setCreatedBy(actor);
        Map<String, Object> p = new LinkedHashMap<>(wi.getPayload() == null ? Map.of() : wi.getPayload());
        p.put("rework", true);
        p.put("originTaskRef", wi.getTaskRef());
        p.put("reworkReason", note);
        rw.setPayload(p);
        if (!blank(originator)) {
            rw.setAssignee(originator);
            rw.setStatus("ASSIGNED");
        } else {
            rw.setStatus("OPEN");
        }
        WorkItem rework = items.save(rw);
        appendEvent(rework.getTaskRef(), "CREATED", actor, sentBackByType,
                "Rework cycle " + cycle + " from " + wi.getTaskRef());
        if (!blank(originator)) {
            appendEvent(rework.getTaskRef(), "ASSIGNED", actor, sentBackByType,
                    "Returned to originator " + originator);
        }
        // Three WorkItemEvent rows above carry the derived actorType; the stamp said HUMAN
        // regardless. A system principal that owns the task (its assignee) can reach this path.
        stampActed(sentBackByType, actor, "TASK_SENT_BACK", "WorkItem", taskRef,
                "Sent back %s; opened rework %s (cycle %d)".formatted(wi.getTaskType(), rework.getTaskRef(), cycle),
                Map.of("reworkTaskRef", rework.getTaskRef(), "reworkCycle", cycle, "reason", str(note)));
        return new SendBackResult(original, rework);
    }

    // =============================================================== withdraw

    @Transactional
    public WorkItem withdraw(String taskRef, String note, String actor) {
        if (blank(actor)) {
            throw ApiException.forbiddenAutonomy("A named actor (X-Actor) is required to withdraw a task");
        }
        WorkItem wi = require(taskRef);
        if (TERMINAL.contains(wi.getStatus())) {
            throw ApiException.conflict("Task " + taskRef + " is already " + wi.getStatus());
        }
        // Authorize to the current assignee, the task creator, or a pool supervisor.
        PoolSpec pool = resolvePool(wi.getQueueKey());
        boolean isAssignee = !blank(wi.getAssignee()) && wi.getAssignee().equalsIgnoreCase(actor);
        boolean isCreator = !blank(wi.getCreatedBy()) && wi.getCreatedBy().equalsIgnoreCase(actor);
        if (!isAssignee && !isCreator && !isSupervisor(pool, actor)) {
            throw ApiException.forbiddenAutonomy(
                    "Only the assignee, the task creator, or a pool supervisor may withdraw task " + taskRef);
        }
        wi.setStatus("WITHDRAWN");
        WorkItem saved = items.save(wi);
        // isCreator is the system arm here: a stage-entry / TaskClient mirror has createdBy
        // "system", so the system principal that opened it may withdraw it — and did so as a
        // "HUMAN" on the trail while the event row beside it said SYSTEM.
        String withdrawnByType = normalizeActorType(null, actor);
        appendEvent(taskRef, "WITHDRAWN", actor, withdrawnByType, note);
        stampActed(withdrawnByType, actor, "TASK_WITHDRAWN", "WorkItem", taskRef,
                "Withdrew " + wi.getTaskType() + " for " + wi.getSubjectRef(), Map.of("reason", str(note)));
        return saved;
    }

    // =============================================================== auto-lapse (SYSTEM, config-driven)

    /**
     * Read-only candidate scan for the auto-movement sweep: still-open tasks that explicitly
     * declared an {@code autoLapseAfterHours} window. Tasks that never set the field (every task
     * created today) are excluded, so the sweep is a strict no-op on the existing case book.
     */
    @Transactional(readOnly = true)
    public List<WorkItem> autoLapseCandidates() {
        return items.findByAutoLapseAfterHoursNotNullAndStatusInOrderByIdAsc(OPEN_STATES);
    }

    /**
     * Auto-lapse a single work-item as SYSTEM — its OWN short transaction (this is a distinct
     * bean, so the caller's non-transactional sweep opens a fresh REQUIRED tx; no REQUIRES_NEW,
     * so the single-connection SQLite pool never deadlocks). Idempotent: a task no longer open
     * or whose window has not elapsed is left untouched and {@code false} is returned.
     */
    @Transactional
    public boolean autoLapse(String taskRef, Instant now) {
        WorkItem wi = items.findByTaskRef(taskRef).orElse(null);
        if (wi == null || !OPEN_STATES.contains(wi.getStatus()) || wi.getAutoLapseAfterHours() == null) {
            return false;
        }
        Instant base = wi.getCreatedAt();
        if (base == null) return false;
        Instant deadline = base.plusSeconds(wi.getAutoLapseAfterHours() * 3600L);
        if (!now.isAfter(deadline)) return false;   // window not yet elapsed
        wi.setStatus("LAPSED");
        if (wi.getDueAt() != null && now.isAfter(wi.getDueAt())) {
            wi.setSlaBreached(true);
        }
        items.save(wi);
        appendEvent(taskRef, "AUTO_LAPSED", "system.auto-movement", "SYSTEM",
                "Auto-lapsed after " + wi.getAutoLapseAfterHours() + "h of inactivity");
        audit.engine("TASK_AUTO_LAPSED", "WorkItem", taskRef,
                "Auto-lapsed " + wi.getTaskType() + " for " + wi.getSubjectRef(),
                Map.of("subjectRef", str(wi.getSubjectRef()),
                        "autoLapseAfterHours", wi.getAutoLapseAfterHours()));
        return true;
    }

    // =============================================================== reads

    @Transactional(readOnly = true)
    public WorkItem require(String taskRef) {
        return items.findByTaskRef(taskRef)
                .orElseThrow(() -> ApiException.notFound("No task: " + taskRef));
    }

    /**
     * Inbox read with an optional {@code scope}. {@code null} / blank / {@code self} is
     * byte-identical to {@link #inbox(String, String)} (the pre-U9 behaviour). {@code team}
     * additionally folds in the open work-items of the CALLER's subordinates resolved from the
     * {@code USER_HIERARCHY} master — best-effort and DEFAULT-PERMISSIVE: an unmapped supervisor
     * or a masters outage degrades to self-only. An unrecognised scope is treated as self.
     */
    @Transactional(readOnly = true)
    public List<WorkItem> inbox(String assignee, String actor, String scope) {
        if (!blank(scope) && "team".equalsIgnoreCase(scope.trim())) {
            return teamInbox(assignee, actor);
        }
        return inbox(assignee, actor);   // self / default — unchanged
    }

    /**
     * The caller's own inbox plus the open work-items of every actor who reports to the caller
     * (USER_HIERARCHY.supervisor == caller). The base list reuses {@link #inbox(String, String)}
     * so its authorization (named actor + own-or-supervisor) is unchanged; the team expansion is
     * rooted at the CALLER, so a supervisor only ever sees their own reports' tasks. Fail-open:
     * an empty / unavailable hierarchy leaves the result equal to the caller's own inbox.
     */
    private List<WorkItem> teamInbox(String assignee, String actor) {
        List<WorkItem> base = inbox(assignee, actor);
        List<String> subs;
        try {
            subs = masters.subordinatesOf(actor);
        } catch (Exception e) {
            log.warn("USER_HIERARCHY lookup failed for {} ({}) — team scope degrades to self-only",
                    actor, e.getMessage());
            return base;
        }
        if (subs == null || subs.isEmpty()) {
            return base;   // unmapped supervisor -> self-only (no regression)
        }
        LinkedHashMap<String, WorkItem> merged = new LinkedHashMap<>();
        for (WorkItem wi : base) {
            merged.put(wi.getTaskRef(), wi);
        }
        for (String sub : subs) {
            if (blank(sub) || sub.equalsIgnoreCase(assignee) || sub.equalsIgnoreCase(actor)) {
                continue;
            }
            for (WorkItem wi : items.findByAssigneeIgnoreCaseAndStatusInOrderByPriorityAscIdAsc(sub, OPEN_STATES)) {
                merged.putIfAbsent(wi.getTaskRef(), wi);
            }
        }
        return new ArrayList<>(merged.values());
    }

    @Transactional(readOnly = true)
    public List<WorkItem> inbox(String assignee, String actor) {
        if (blank(assignee)) throw ApiException.badRequest("assignee is required");
        if (blank(actor)) {
            throw ApiException.forbiddenAutonomy("A named actor (X-Actor) is required to read an inbox");
        }
        List<WorkItem> mine =
                items.findByAssigneeIgnoreCaseAndStatusInOrderByPriorityAscIdAsc(assignee, OPEN_STATES);
        if (actor.equalsIgnoreCase(assignee)) return mine;   // own inbox
        // Otherwise only a supervisor of a pool owning any of the assignee's open tasks may look.
        boolean supervises = mine.stream()
                .map(WorkItem::getQueueKey)
                .filter(q -> !blank(q))
                .distinct()
                .anyMatch(q -> isSupervisor(resolvePool(q), actor));
        if (!supervises) {
            throw ApiException.forbiddenAutonomy(
                    "Actor '" + actor + "' may not read the inbox of '" + assignee + "'");
        }
        return mine;
    }

    @Transactional(readOnly = true)
    public List<WorkItem> queue(String queueKey, String actor) {
        if (blank(actor)) {
            throw ApiException.forbiddenAutonomy("A named actor (X-Actor) is required to read a queue");
        }
        PoolSpec pool = resolvePool(queueKey);
        if (!isMember(pool, actor) && !isSupervisor(pool, actor)) {
            throw ApiException.forbiddenAutonomy(
                    "Actor '" + actor + "' is not a member or supervisor of the '" + queueKey + "' pool");
        }
        return items.findByQueueKeyAndStatusOrderByPriorityAscIdAsc(queueKey, "OPEN");
    }

    @Transactional(readOnly = true)
    public List<WorkItem> forSubject(String subjectType, String subjectRef) {
        if (blank(subjectRef)) throw ApiException.badRequest("subjectRef is required");
        if (blank(subjectType)) {
            return items.findBySubjectRefOrderByIdAsc(subjectRef);
        }
        return items.findBySubjectTypeAndSubjectRefOrderByIdDesc(subjectType, subjectRef);
    }

    @Transactional(readOnly = true)
    public List<WorkItemEvent> timeline(String taskRef) {
        require(taskRef);
        return events.findByWorkItemRefOrderByIdAsc(taskRef);
    }

    /** TAT / SLA report derived from the event timeline for every task on a subject. */
    @Transactional(readOnly = true)
    public Map<String, Object> tat(String subjectRef) {
        if (blank(subjectRef)) throw ApiException.badRequest("subjectRef is required");
        List<WorkItem> subjectItems = items.findBySubjectRefOrderByIdAsc(subjectRef);
        List<Map<String, Object>> rows = new ArrayList<>();
        long totalMinutes = 0;
        int completed = 0;
        int breached = 0;
        int reworkTotal = 0;
        Instant now = Instant.now();
        for (WorkItem wi : subjectItems) {
            List<WorkItemEvent> tl = events.findByWorkItemRefOrderByIdAsc(wi.getTaskRef());
            Instant createdAt = tl.stream().filter(e -> "CREATED".equals(e.getEvent()))
                    .map(WorkItemEvent::getAt).findFirst().orElse(wi.getCreatedAt());
            Instant completedAt = tl.stream().filter(e -> "COMPLETED".equals(e.getEvent()))
                    .map(WorkItemEvent::getAt).reduce((a, b) -> b).orElse(null);
            boolean isBreached = wi.isSlaBreached()
                    || (wi.getDueAt() != null && completedAt == null && now.isAfter(wi.getDueAt()));
            Long minutes = null;
            if (createdAt != null && completedAt != null) {
                minutes = (completedAt.getEpochSecond() - createdAt.getEpochSecond()) / 60;
                totalMinutes += minutes;
                completed++;
            }
            if (isBreached) breached++;
            reworkTotal += wi.getReworkCycle();
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("taskRef", wi.getTaskRef());
            row.put("taskType", wi.getTaskType());
            row.put("queueKey", wi.getQueueKey());
            row.put("assignee", wi.getAssignee());
            row.put("status", wi.getStatus());
            row.put("reworkCycle", wi.getReworkCycle());
            row.put("createdAt", createdAt);
            row.put("completedAt", completedAt);
            row.put("tatMinutes", minutes);
            row.put("slaHours", wi.getSlaHours());
            row.put("dueAt", wi.getDueAt());
            row.put("slaBreached", isBreached);
            row.put("events", tl.size());
            rows.add(row);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("subjectRef", subjectRef);
        out.put("taskCount", subjectItems.size());
        out.put("completedCount", completed);
        out.put("breachedCount", breached);
        out.put("reworkCycles", reworkTotal);
        out.put("avgTatMinutes", completed == 0 ? null : totalMinutes / completed);
        out.put("tasks", rows);
        return out;
    }

    // =============================================================== TAT / MIS aggregations

    /**
     * Deterministic TAT / MIS report over the whole case book (optionally scoped by
     * {@code queueKey} / {@code taskType} and a created-at window {@code [from,to]}).
     *
     * <p>This is a pure <b>read/report</b> surface: it computes cycle-time, SLA, rework and
     * throughput aggregations from the {@link WorkItem} rows and their {@link WorkItemEvent}
     * bookends — it never writes, never touches an authoritative domain figure, and involves no
     * AI. Cycle time is the span between the task's {@code CREATED} and {@code COMPLETED} events;
     * for a completed item these coincide with the row's {@code createdAt} and {@code updatedAt}
     * (the final save is the completion), so the derivation stays O(n) rather than N+1.</p>
     */
    @Transactional(readOnly = true)
    public Map<String, Object> mis(String queueKey, String taskType, String fromRaw, String toRaw) {
        Instant from = parseInstant(fromRaw);
        Instant to = parseInstant(toRaw);
        Instant now = Instant.now();

        List<WorkItem> scope = new ArrayList<>();
        for (WorkItem wi : items.findAll()) {
            if (!blank(queueKey) && !queueKey.equals(wi.getQueueKey())) continue;
            if (!blank(taskType) && !taskType.equals(wi.getTaskType())) continue;
            Instant created = wi.getCreatedAt();
            if (from != null && (created == null || created.isBefore(from))) continue;
            if (to != null && (created == null || created.isAfter(to))) continue;
            scope.add(wi);
        }

        // Group by queueKey (nulls → "UNQUEUED") and by taskType, in stable key order.
        Map<String, List<WorkItem>> byQueue = new TreeMap<>();
        Map<String, List<WorkItem>> byType = new TreeMap<>();
        Map<String, Integer> reworkDist = new TreeMap<>();
        Map<String, Long> assigneeLoad = new TreeMap<>();
        for (WorkItem wi : scope) {
            byQueue.computeIfAbsent(blank(wi.getQueueKey()) ? "UNQUEUED" : wi.getQueueKey(),
                    k -> new ArrayList<>()).add(wi);
            byType.computeIfAbsent(blank(wi.getTaskType()) ? "UNKNOWN" : wi.getTaskType(),
                    k -> new ArrayList<>()).add(wi);
            reworkDist.merge(String.valueOf(wi.getReworkCycle()), 1, Integer::sum);
            if (isOpen(wi) && !blank(wi.getAssignee())) {
                assigneeLoad.merge(wi.getAssignee(), 1L, Long::sum);
            }
        }

        Map<String, Object> totals = aggregate(scope, now, from, to);

        List<Map<String, Object>> queueRows = new ArrayList<>();
        for (Map.Entry<String, List<WorkItem>> e : byQueue.entrySet()) {
            Map<String, Object> row = aggregate(e.getValue(), now, from, to);
            row.put("queueKey", e.getKey());
            queueRows.add(row);
        }
        List<Map<String, Object>> typeRows = new ArrayList<>();
        for (Map.Entry<String, List<WorkItem>> e : byType.entrySet()) {
            Map<String, Object> row = aggregate(e.getValue(), now, from, to);
            row.put("taskType", e.getKey());
            typeRows.add(row);
        }
        List<Map<String, Object>> reworkRows = new ArrayList<>();
        for (Map.Entry<String, Integer> e : reworkDist.entrySet()) {
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("reworkCycle", Integer.parseInt(e.getKey()));
            row.put("count", e.getValue());
            reworkRows.add(row);
        }
        // Order the rework distribution numerically (TreeMap keys are strings, so "10" < "2").
        reworkRows.sort((a, b) -> Integer.compare((int) a.get("reworkCycle"), (int) b.get("reworkCycle")));
        List<Map<String, Object>> loadRows = new ArrayList<>();
        for (Map.Entry<String, Long> e : assigneeLoad.entrySet()) {
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("assignee", e.getKey());
            row.put("openCount", e.getValue());
            loadRows.add(row);
        }
        loadRows.sort((a, b) -> Long.compare((long) b.get("openCount"), (long) a.get("openCount")));

        Map<String, Object> throughput = new LinkedHashMap<>();
        throughput.put("createdInWindow", totals.get("createdInWindow"));
        throughput.put("completedInWindow", totals.get("completedInWindow"));
        throughput.put("openBacklog", totals.get("openCount"));

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("generatedAt", now);
        Map<String, Object> filter = new LinkedHashMap<>();
        filter.put("queueKey", blank(queueKey) ? null : queueKey);
        filter.put("taskType", blank(taskType) ? null : taskType);
        filter.put("from", from);
        filter.put("to", to);
        out.put("filter", filter);
        out.put("totals", totals);
        out.put("byQueue", queueRows);
        out.put("byTaskType", typeRows);
        out.put("reworkDistribution", reworkRows);
        out.put("throughput", throughput);
        out.put("assigneeLoad", loadRows);
        return out;
    }

    /** Deterministic metric block for a set of work-items (reused for totals + each grouping row). */
    private Map<String, Object> aggregate(List<WorkItem> group, Instant now, Instant from, Instant to) {
        int count = group.size();
        int completed = 0, open = 0, sentBack = 0, withdrawn = 0, breached = 0, openOverdue = 0, reworkTasks = 0;
        List<Double> cycleHours = new ArrayList<>();
        int createdInWindow = 0, completedInWindow = 0;
        for (WorkItem wi : group) {
            String st = wi.getStatus();
            boolean isOpen = isOpen(wi);
            if ("COMPLETED".equals(st)) completed++;
            if (isOpen) open++;
            if ("SENT_BACK".equals(st)) sentBack++;
            if ("WITHDRAWN".equals(st) || "CANCELLED".equals(st)) withdrawn++;
            if (wi.getReworkCycle() > 0) reworkTasks++;

            boolean overdueOpen = wi.getDueAt() != null && isOpen && now.isAfter(wi.getDueAt());
            if (wi.isSlaBreached() || overdueOpen) breached++;
            if (overdueOpen) openOverdue++;

            if ("COMPLETED".equals(st) && wi.getCreatedAt() != null && wi.getUpdatedAt() != null) {
                double hours = (wi.getUpdatedAt().getEpochSecond() - wi.getCreatedAt().getEpochSecond()) / 3600.0;
                if (hours < 0) hours = 0;
                cycleHours.add(hours);
                if (inWindow(wi.getUpdatedAt(), from, to)) completedInWindow++;
            }
            if (inWindow(wi.getCreatedAt(), from, to)) createdInWindow++;
        }

        Map<String, Object> m = new LinkedHashMap<>();
        m.put("count", count);
        m.put("completedCount", completed);
        m.put("openCount", open);
        m.put("sentBackCount", sentBack);
        m.put("withdrawnCount", withdrawn);
        m.put("reworkTaskCount", reworkTasks);
        m.put("breachedCount", breached);
        m.put("breachRate", count == 0 ? null : round((double) breached / count, 4));
        m.put("openOverdueCount", openOverdue);
        m.put("sendBackRate", count == 0 ? null : round((double) sentBack / count, 4));
        m.put("avgCycleHours", cycleHours.isEmpty() ? null
                : round(cycleHours.stream().mapToDouble(Double::doubleValue).sum() / cycleHours.size(), 4));
        m.put("medianCycleHours", median(cycleHours));
        m.put("maxCycleHours", cycleHours.isEmpty() ? null
                : round(cycleHours.stream().mapToDouble(Double::doubleValue).max().orElse(0), 4));
        m.put("createdInWindow", createdInWindow);
        m.put("completedInWindow", completedInWindow);
        return m;
    }

    private boolean isOpen(WorkItem wi) {
        return OPEN_STATES.contains(wi.getStatus());
    }

    private static boolean inWindow(Instant at, Instant from, Instant to) {
        if (at == null) return false;
        if (from != null && at.isBefore(from)) return false;
        if (to != null && at.isAfter(to)) return false;
        return true;
    }

    private static Double median(List<Double> xs) {
        if (xs.isEmpty()) return null;
        List<Double> s = new ArrayList<>(xs);
        Collections.sort(s);
        int n = s.size();
        double m = (n % 2 == 1) ? s.get(n / 2) : (s.get(n / 2 - 1) + s.get(n / 2)) / 2.0;
        return round(m, 4);
    }

    private static double round(double v, int dp) {
        double f = Math.pow(10, dp);
        return Math.round(v * f) / f;
    }

    // =============================================================== assignment internals

    /** Small resolved view of an ASSIGNMENT_POOL record. */
    private record PoolSpec(List<String> members, List<String> roles, List<String> supervisors,
                            List<String> supervisorRoles, String strategy, Integer slaHours) {
        static PoolSpec empty() {
            return new PoolSpec(List.of(), List.of(), List.of(), List.of(), "MANUAL", null);
        }
    }

    @SuppressWarnings("unchecked")
    private PoolSpec resolvePool(String queueKey) {
        Optional<MasterRecordDto> rec = masters.assignmentPool(queueKey);
        if (rec.isEmpty()) return PoolSpec.empty();
        Map<String, Object> p = rec.get().payload();
        if (p == null) return PoolSpec.empty();
        List<String> members = asStringList(p.get("members"));
        List<String> roles = asStringList(p.get("roles"));
        List<String> supervisors = asStringList(p.get("supervisors"));
        List<String> supervisorRoles = asStringList(p.get("supervisorRoles"));
        String strategy = p.get("strategy") == null ? "ROUND_ROBIN"
                : String.valueOf(p.get("strategy")).trim().toUpperCase(Locale.ROOT);
        Integer sla = p.get("slaHours") instanceof Number n ? n.intValue() : null;
        return new PoolSpec(members, roles, supervisors, supervisorRoles, strategy, sla);
    }

    /**
     * Resolve an assignee from the pool per its strategy, skipping OOO members
     * (delegating where a delegate is set). Returns null when nobody can be
     * auto-assigned (MANUAL strategy, empty pool, or everyone OOO) — the task then
     * sits OPEN in the queue.
     */
    private String assignFromPool(String queueKey, PoolSpec pool) {
        List<String> members = pool.members();
        if (blank(queueKey) || members.isEmpty() || "MANUAL".equals(pool.strategy())) {
            return null;
        }
        if ("LEAST_LOADED".equals(pool.strategy())) {
            return leastLoaded(members);
        }
        return roundRobin(queueKey, members);
    }

    private String roundRobin(String queueKey, List<String> members) {
        QueueCursor cursor = cursors.findByQueueKey(queueKey).orElseGet(() -> {
            QueueCursor c = new QueueCursor();
            c.setQueueKey(queueKey);
            c.setLastIndex(-1);
            return c;
        });
        int n = members.size();
        for (int step = 1; step <= n; step++) {
            int idx = Math.floorMod(cursor.getLastIndex() + step, n);
            String candidate = members.get(idx);
            Ooo ooo = oooFor(candidate);
            if (!ooo.ooo()) {
                cursor.setLastIndex(idx);
                cursors.save(cursor);
                return candidate;
            }
            if (!blank(ooo.delegateTo()) && !oooFor(ooo.delegateTo()).ooo()) {
                cursor.setLastIndex(idx);
                cursors.save(cursor);
                return ooo.delegateTo();
            }
            // else this member is OOO with no usable delegate — skip to the next.
        }
        // Everyone OOO with no delegate: advance one slot so we don't stall, leave unassigned.
        cursor.setLastIndex(Math.floorMod(cursor.getLastIndex() + 1, n));
        cursors.save(cursor);
        return null;
    }

    private String leastLoaded(List<String> members) {
        String best = null;
        long bestLoad = Long.MAX_VALUE;
        for (String m : members) {
            Ooo ooo = oooFor(m);
            String candidate = m;
            if (ooo.ooo()) {
                if (!blank(ooo.delegateTo()) && !oooFor(ooo.delegateTo()).ooo()) {
                    candidate = ooo.delegateTo();
                } else {
                    continue;   // skip an OOO member with no usable delegate
                }
            }
            long load = items.countByAssigneeIgnoreCaseAndStatusIn(candidate, OPEN_STATES);
            if (load < bestLoad) {
                bestLoad = load;
                best = candidate;
            }
        }
        return best;
    }

    /** Out-of-office status for an actor, resolved from OOO_CALENDAR. */
    private record Ooo(boolean ooo, String delegateTo) {
        static Ooo notOoo() {
            return new Ooo(false, null);
        }
    }

    private Ooo oooFor(String actor) {
        Optional<MasterRecordDto> rec = masters.ooo(actor);
        if (rec.isEmpty() || rec.get().payload() == null) return Ooo.notOoo();
        Map<String, Object> p = rec.get().payload();
        String delegate = p.get("delegateTo") == null ? null : String.valueOf(p.get("delegateTo"));
        Instant from = parseInstant(p.get("from"));
        Instant to = parseInstant(p.get("to"));
        Instant now = Instant.now();
        boolean active = (from == null || !now.isBefore(from)) && (to == null || !now.isAfter(to));
        return active ? new Ooo(true, delegate) : Ooo.notOoo();
    }

    // =============================================================== membership / supervisor gates

    /**
     * Whether {@code queueKey}'s {@code ASSIGNMENT_POOL} routes work to {@code actor} — as a member
     * or a supervisor, by name or by one of the pool's declared roles. These are EXACTLY the
     * semantics {@link #claim} / {@link #complete} already apply to the stage-entry task a
     * queue-keyed workflow stage mints, so "the routed owner of a stage" means one thing on both
     * surfaces. {@code WorkflowEngine} uses it to admit a stage's routed owner on THAT stage alone.
     * False for a blank queue, a blank actor, or a queue with no ACTIVE pool record.
     */
    public boolean routesTo(String queueKey, String actor) {
        if (blank(queueKey) || blank(actor)) return false;
        PoolSpec pool = resolvePool(queueKey);
        return isMember(pool, actor) || isSupervisor(pool, actor);
    }

    private boolean isMember(PoolSpec pool, String actor) {
        if (blank(actor)) return false;
        if (containsIgnoreCase(pool.members(), actor)) return true;
        // Fall back to directory roles when the pool is role-based.
        if (!pool.roles().isEmpty()) {
            Set<String> held = rolesFor(actor);
            if (held != null && intersectsIgnoreCase(held, pool.roles())) return true;
        }
        return false;
    }

    private boolean isSupervisor(PoolSpec pool, String actor) {
        if (blank(actor)) return false;
        if (containsIgnoreCase(pool.supervisors(), actor)) return true;
        if (!pool.supervisorRoles().isEmpty()) {
            Set<String> held = rolesFor(actor);
            if (held != null && intersectsIgnoreCase(held, pool.supervisorRoles())) return true;
        }
        return false;
    }

    private Set<String> rolesFor(String actor) {
        if (actorDirectory == null) return null;
        try {
            DirectoryPin.Pin pin = DirectoryPin.forActor(actor);
            if (pin != null && pin.roles() != null) {
                return pin.roles().get();   // the engine's write read it before its transaction opened (#302)
            }
            return actorDirectory.rolesFor(actor);
        } catch (Exception e) {
            log.warn("ACTOR_ROLE lookup failed for {} ({}) — treating as no roles", actor, e.getMessage());
            return null;
        }
    }

    // =============================================================== helpers

    private String originatorOf(String taskRef) {
        return events.findByWorkItemRefAndEventOrderByIdAsc(taskRef, "CREATED").stream()
                .map(WorkItemEvent::getActor)
                .filter(a -> !blank(a) && !"system".equalsIgnoreCase(a) && !"engine".equalsIgnoreCase(a))
                .findFirst().orElse(null);
    }

    private void appendEvent(String taskRef, String event, String actor, String actorType, String note) {
        WorkItemEvent e = new WorkItemEvent();
        e.setWorkItemRef(taskRef);
        e.setEvent(event);
        e.setActor(blank(actor) ? "system" : actor);
        e.setActorType(actorType);
        e.setNote(note);
        events.save(e);
    }

    private void stampCreate(String actor, String actorType, WorkItem wi) {
        String summary = "Task %s opened for %s (%s)".formatted(wi.getTaskType(), wi.getSubjectRef(), wi.getStatus());
        Map<String, Object> detail = Map.of("taskRef", wi.getTaskRef(), "queueKey", str(wi.getQueueKey()),
                "assignee", str(wi.getAssignee()), "subjectRef", str(wi.getSubjectRef()));
        // ATTRIBUTION: like WorkflowEngine's stage stamp, this dispatches on a DECLARED actorType,
        // not on any observation of a model — workflow-service has no LlmClient dependency and
        // calls no model anywhere — so it is not the llmDrafted defect and must not be rewritten to
        // audit.advisory(..). The AI arm is in fact currently UNREACHABLE: both callers of
        // WorkItemService.create pin the actorType themselves — TaskController.derivedActorType
        // returns only SYSTEM or HUMAN and deliberately overwrites whatever the request body sent
        // ("a request body cannot forge SYSTEM/AI over the public HTTP boundary"), and
        // WorkflowEngine.fireStageEntryHook hard-codes "SYSTEM". So no path, on any configuration,
        // reaches audit.ai here, and the shipped default cannot manufacture an AI task-creation.
        // The arm is kept rather than deleted precisely so that a future trusted in-process AI
        // caller is attributed explicitly instead of falling into the `default -> engine` arm and
        // being silently recorded as SYSTEM, which is the mis-attribution in the other direction.
        switch (actorType) {
            case "HUMAN" -> audit.human(actor, "TASK_CREATED", "WorkItem", wi.getTaskRef(), summary, detail);
            case "AI" -> audit.ai(actor, "TASK_CREATED", "WorkItem", wi.getTaskRef(), summary, detail);
            default -> audit.engine("TASK_CREATED", "WorkItem", wi.getTaskRef(), summary, detail);
        }
    }

    private String freshRef() {
        for (int i = 0; i < 10; i++) {
            String ref = "TSK-" + rand6();
            if (!items.existsByTaskRef(ref)) return ref;
        }
        return "TSK-" + rand6() + (System.nanoTime() % 100);
    }

    private static String rand6() {
        String alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789";
        StringBuilder sb = new StringBuilder(6);
        for (int i = 0; i < 6; i++) {
            sb.append(alphabet.charAt(ThreadLocalRandom.current().nextInt(alphabet.length())));
        }
        return sb.toString();
    }

    /**
     * Stamp an act under the actorType this method already persisted on its WorkItem / WorkItemEvent
     * rows, so the audit trail cannot contradict them. Four paths here stamped {@code audit.human}
     * unconditionally — recording a named-human act for work a SYSTEM principal performed (a
     * sweep, a stage-entry hook, a TaskClient mirror-complete), each contradicting a SYSTEM
     * actorType written on a row in the same transaction. Under-claiming is the same defect
     * mirrored, so the HUMAN and AI arms are kept rather than collapsing everything to engine.
     *
     * <p>{@code audit.engine} replaces the actor with the literal "engine", so the SYSTEM arm
     * carries the real principal on the detail instead of losing it.</p>
     */
    private void stampActed(String actorType, String actor, String eventType, String subjectType,
                            String subjectId, String summary, Map<String, Object> detail) {
        switch (actorType == null ? "SYSTEM" : actorType) {
            case "HUMAN" -> audit.human(actor, eventType, subjectType, subjectId, summary, detail);
            case "AI" -> audit.ai(actor, eventType, subjectType, subjectId, summary,
                    withPrincipal(detail, actor));
            default -> audit.engine(eventType, subjectType, subjectId, summary,
                    withPrincipal(detail, actor));
        }
    }

    /** Copy of {@code detail} carrying the acting principal (Map.of(..) is immutable + null-hostile). */
    private static Map<String, Object> withPrincipal(Map<String, Object> detail, String actor) {
        Map<String, Object> d = new LinkedHashMap<>();
        if (detail != null) d.putAll(detail);
        d.put("principal", blank(actor) ? "system" : actor);
        return d;
    }

    private String normalizeActorType(String raw, String actor) {
        if (raw != null && !raw.isBlank()) {
            String upper = raw.trim().toUpperCase(Locale.ROOT);
            if ("HUMAN".equals(upper) || "AI".equals(upper) || "SYSTEM".equals(upper)) return upper;
        }
        return (blank(actor) || "system".equalsIgnoreCase(actor) || "engine".equalsIgnoreCase(actor))
                ? "SYSTEM" : "HUMAN";
    }

    @SuppressWarnings("unchecked")
    private static List<String> asStringList(Object o) {
        if (o instanceof List<?> l) {
            List<String> out = new ArrayList<>();
            for (Object item : l) {
                if (item != null) out.add(String.valueOf(item));
            }
            return out;
        }
        return List.of();
    }

    private static boolean containsIgnoreCase(List<String> list, String v) {
        if (list == null || v == null) return false;
        for (String s : list) {
            if (s != null && s.equalsIgnoreCase(v)) return true;
        }
        return false;
    }

    private static boolean intersectsIgnoreCase(Set<String> held, List<String> wanted) {
        for (String w : wanted) {
            for (String h : held) {
                if (w != null && w.equalsIgnoreCase(h)) return true;
            }
        }
        return false;
    }

    private static Instant parseInstant(Object o) {
        if (o == null) return null;
        try {
            return Instant.parse(String.valueOf(o));
        } catch (Exception e) {
            return null;
        }
    }

    private static boolean blank(String s) {
        return s == null || s.isBlank();
    }

    private static String str(String s) {
        return s == null ? "" : s;
    }
}
