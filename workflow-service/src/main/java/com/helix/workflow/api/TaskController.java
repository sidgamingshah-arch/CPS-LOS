package com.helix.workflow.api;

import com.helix.common.rbac.ActorDirectory;
import com.helix.workflow.client.WorkflowMasterClient;
import com.helix.workflow.dto.TaskDtos.AssignRequest;
import com.helix.workflow.dto.TaskDtos.CompleteResult;
import com.helix.workflow.dto.TaskDtos.CreateTaskRequest;
import com.helix.workflow.dto.TaskDtos.FanoutRequest;
import com.helix.workflow.dto.TaskDtos.FanoutResult;
import com.helix.workflow.dto.TaskDtos.MirrorCloseRequest;
import com.helix.workflow.dto.TaskDtos.MirrorCloseResult;
import com.helix.workflow.dto.TaskDtos.NoteRequest;
import com.helix.workflow.dto.TaskDtos.SendBackResult;
import com.helix.workflow.entity.WorkItem;
import com.helix.workflow.entity.WorkItemEvent;
import com.helix.workflow.service.ActorTypeResolver;
import com.helix.workflow.service.DirectoryPin;
import com.helix.workflow.service.WorkItemService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

/**
 * Case-management (task) surface. Gateway routes {@code /workflow/**} → here via
 * StripPrefix=1, so the public path is {@code /workflow/api/tasks/...}. Every write
 * takes {@code X-Actor}; the service stamps audit + appends a WorkItemEvent.
 *
 * <p><b>No HTTP call inside a task transaction.</b> Every task path that reads the case-management masters
 * (the pool's members / supervisors, out-of-office, the reporting line) takes them HERE, before the service's
 * {@code @Transactional} method opens its transaction on the single SQLite connection, and runs it pinned to
 * that snapshot ({@link WorkflowMasterClient#prefetched}): a slow or hung config-service delays only this
 * request, by the master client's bounded timeouts, and never holds the connection another deal's read needs.</p>
 */
@RestController
@RequestMapping("/api/tasks")
public class TaskController {

    private final WorkItemService tasks;
    /**
     * The service's ONE server-side authority on what kind of actor acted. This controller had the
     * right instinct first — its own comment was "never trust the body" — but a second, divergent
     * copy of the rule: {@code derivedActorType} answered SYSTEM only for the literal names
     * "system"/"engine" and HUMAN for everything else, so a {@code system.*} principal was recorded
     * HUMAN on exactly the case paths the sibling controller had just been fixed on, and the
     * AI-agent principal the resolver recognises was recorded HUMAN on every task act — the
     * under-claim that is this defect mirrored. One service deciding the same question two ways is
     * how a trail stops meaning one thing.
     */
    private final ActorTypeResolver actorTypes;

    /** The case-management masters, prefetched before each task transaction (see the class note). */
    private final WorkflowMasterClient masters;

    /** The ACTOR_ROLE directory; null when config-service has no base-url (the bean is conditional). */
    private final ActorDirectory directory;

    public TaskController(WorkItemService tasks, ActorTypeResolver actorTypes, WorkflowMasterClient masters,
                          @Autowired(required = false) ActorDirectory directory) {
        this.tasks = tasks;
        this.actorTypes = actorTypes;
        this.masters = masters;
        this.directory = directory;
    }

    /**
     * The masters this path reads, AND the ACTOR_ROLE directory's answers about the caller (its kind, its roles
     * for a role-based pool), both read before the task transaction opens and replayed inside it (#302).
     */
    private <T> T pinned(String actor, List<String> types, java.util.function.Supplier<T> work) {
        return DirectoryPin.around(directory, actorTypes, actor, () -> masters.prefetched(types, work));
    }

    @PostMapping
    public WorkItem create(@RequestBody CreateTaskRequest body,
                           @RequestHeader(value = "X-Actor", required = false) String actor) {
        // Derive actorType server-side — a request body cannot forge SYSTEM/AI over the
        // public HTTP boundary (the trusted in-process stage-entry mirror keeps its own).
        return pinned(actor, WorkflowMasterClient.ASSIGNMENT_TYPES,
                () -> tasks.create(withDerivedActorType(body, actor), actor));
    }

    @PostMapping("/fanout")
    public FanoutResult fanout(@RequestBody FanoutRequest body,
                               @RequestHeader(value = "X-Actor", required = false) String actor) {
        return pinned(actor, WorkflowMasterClient.ASSIGNMENT_TYPES,
                () -> tasks.fanout(withDerivedActorType(body, actor), actor));
    }

    @GetMapping("/inbox")
    public List<WorkItem> inbox(@RequestParam("assignee") String assignee,
                                @RequestParam(value = "scope", required = false) String scope,
                                @RequestHeader(value = "X-Actor", required = false) String actor) {
        // No scope (or scope=self) is byte-identical to the pre-U9 inbox; scope=team folds in the
        // caller's subordinates resolved from USER_HIERARCHY (best-effort, fail-open to self-only).
        // Own inbox: no master is read. Another's: the supervisor check reads the pools. team: + USER_HIERARCHY.
        boolean team = scope != null && "team".equalsIgnoreCase(scope.trim());
        List<String> types = team ? WorkflowMasterClient.TEAM_TYPES
                : actor != null && actor.equalsIgnoreCase(assignee) ? List.of() : WorkflowMasterClient.POOL_TYPES;
        return pinned(actor, types, () -> tasks.inbox(assignee, actor, scope));
    }

    @GetMapping("/queue/{key}")
    public List<WorkItem> queue(@PathVariable("key") String queueKey,
                                @RequestHeader(value = "X-Actor", required = false) String actor) {
        return pinned(actor, WorkflowMasterClient.POOL_TYPES, () -> tasks.queue(queueKey, actor));
    }

    /** Server-derived actorType — never the body's. Delegates to the service's single authority. */
    private String derivedActorType(String actor) {
        return actorTypes.derive(actor);
    }

    private CreateTaskRequest withDerivedActorType(CreateTaskRequest b, String actor) {
        if (b == null) return null;
        return new CreateTaskRequest(b.subjectType(), b.subjectRef(), b.taskType(), b.queueKey(),
                b.assignee(), b.priority(), b.slaHours(), b.dedupeKey(), derivedActorType(actor),
                b.autoLapseAfterHours(), b.payload());
    }

    private FanoutRequest withDerivedActorType(FanoutRequest b, String actor) {
        if (b == null) return null;
        return new FanoutRequest(b.subjectType(), b.subjectRef(), b.taskType(),
                b.joinPolicy(), derivedActorType(actor), b.members());
    }

    @GetMapping("/subject")
    public List<WorkItem> subject(@RequestParam(value = "type", required = false) String type,
                                  @RequestParam("ref") String ref) {
        return tasks.forSubject(type, ref);
    }

    @GetMapping("/tat")
    public Map<String, Object> tat(@RequestParam("subjectRef") String subjectRef) {
        return tasks.tat(subjectRef);
    }

    /**
     * Deterministic TAT / MIS aggregations across the case book — cycle time, SLA, rework and
     * throughput, optionally scoped by {@code queueKey} / {@code taskType} and a created-at
     * window ({@code from} / {@code to} as ISO-8601 instants). Read-only report surface.
     */
    @GetMapping("/mis")
    public Map<String, Object> mis(@RequestParam(value = "queueKey", required = false) String queueKey,
                                   @RequestParam(value = "taskType", required = false) String taskType,
                                   @RequestParam(value = "from", required = false) String from,
                                   @RequestParam(value = "to", required = false) String to) {
        return tasks.mis(queueKey, taskType, from, to);
    }

    @GetMapping("/{ref}")
    public WorkItem view(@PathVariable("ref") String taskRef) {
        return tasks.require(taskRef);
    }

    @GetMapping("/{ref}/timeline")
    public List<WorkItemEvent> timeline(@PathVariable("ref") String taskRef) {
        return tasks.timeline(taskRef);
    }

    @PostMapping("/{ref}/claim")
    public WorkItem claim(@PathVariable("ref") String taskRef,
                          @RequestHeader(value = "X-Actor", required = false) String actor) {
        return pinned(actor, WorkflowMasterClient.POOL_TYPES, () -> tasks.claim(taskRef, actor));
    }

    @PostMapping("/{ref}/assign")
    public WorkItem assign(@PathVariable("ref") String taskRef,
                           @RequestBody AssignRequest body,
                           @RequestHeader(value = "X-Actor", required = false) String actor) {
        String reason = body == null ? null : body.reason();
        String assignee = body == null ? null : body.assignee();
        return pinned(actor, WorkflowMasterClient.POOL_TYPES,
                () -> tasks.assign(taskRef, assignee, reason, actor));
    }

    @PostMapping("/{ref}/complete")
    public CompleteResult complete(@PathVariable("ref") String taskRef,
                                   @RequestBody(required = false) NoteRequest body,
                                   @RequestHeader(value = "X-Actor", required = false) String actor) {
        String note = body == null ? null : body.note();
        return pinned(actor, WorkflowMasterClient.POOL_TYPES, () -> tasks.complete(taskRef, note, actor));
    }

    /**
     * The SYSTEM-MIRROR close: a domain service closes its own mirror task because the domain act happened
     * (decision DECIDED, CAD COMPLETED, approval granted). SERVICE principals only — a person is 403 here and
     * completes work through {@code /{ref}/complete} as assignee or pool supervisor. Literal path, matched
     * ahead of {@code /{ref}/complete}.
     */
    @PostMapping("/mirror/close")
    public MirrorCloseResult mirrorClose(@RequestBody(required = false) MirrorCloseRequest body,
                                         @RequestHeader(value = "X-Actor", required = false) String actor) {
        return DirectoryPin.around(directory, actorTypes, actor, () -> tasks.mirrorClose(body, actor));
    }

    @PostMapping("/{ref}/send-back")
    public SendBackResult sendBack(@PathVariable("ref") String taskRef,
                                   @RequestBody(required = false) NoteRequest body,
                                   @RequestHeader(value = "X-Actor", required = false) String actor) {
        String note = body == null ? null : body.note();
        return pinned(actor, WorkflowMasterClient.POOL_TYPES, () -> tasks.sendBack(taskRef, note, actor));
    }

    @PostMapping("/{ref}/withdraw")
    public WorkItem withdraw(@PathVariable("ref") String taskRef,
                             @RequestBody(required = false) NoteRequest body,
                             @RequestHeader(value = "X-Actor", required = false) String actor) {
        String note = body == null ? null : body.note();
        return pinned(actor, WorkflowMasterClient.POOL_TYPES, () -> tasks.withdraw(taskRef, note, actor));
    }
}
