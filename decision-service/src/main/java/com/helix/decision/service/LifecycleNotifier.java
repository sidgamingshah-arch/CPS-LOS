package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.workflow.WorkflowClient;
import com.helix.common.workflow.WorkflowClient.EvidenceOutcome;
import com.helix.decision.client.ApplicationLifecycleClient;
import com.helix.decision.client.ApplicationLifecycleClient.LifecycleOutcome;
import com.helix.decision.entity.CreditDecision;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * THE LIFECYCLE EMITTER (LIFECYCLE-PLAN §4.1). After a route / decide / CAD completion / limit release has
 * COMMITTED, this tells the two owners of derived state THAT the act happened — never what to set:
 * <ul>
 *   <li>origination-service {@code POST /api/applications/{ref}/lifecycle {event, decisionId}} (route and
 *       decide only): origination re-reads this service's decision history and derives the status;</li>
 *   <li>workflow-service {@code POST /api/workflow/instances/{ref}/evidence {act, evidenceRef}}: the engine
 *       re-fetches the act from this service and closes the stage it evidences.</li>
 * </ul>
 * Both are posted as {@value ApplicationLifecycleClient#SERVICE_PRINCIPAL}.
 *
 * <h2>Fail-loud, not fail-rollback</h2>
 * <p>The decision / CAD case is the authority and has already committed; nothing here can roll it back. The
 * controller states the result in the {@code X-Helix-Lifecycle} response header (e.g.
 * {@code application=MOVED:PENDING_APPROVAL; workflow=EVIDENCED:APPROVAL}, or {@code …=FAILED(502 …)} /
 * {@code REFUSED(409 …)}); the JSON body is unchanged. A failure or refusal is also logged at WARN and stamped
 * {@code LIFECYCLE_SYNC_FAILED} on this service's trail (subject Application/ref). A success adds nothing to
 * this trail — the record lives on the owners' trails. Both owners' reconciles heal any gap.</p>
 *
 * <p><b>Never inside a transaction.</b> The origination post makes origination call back into this service's
 * {@code /history}; holding the single SQLite connection across it would deadlock. A caller inside a
 * transaction is a wiring bug: WARN and skip.</p>
 *
 * <p><b>Concurrent, so the wait is the max, not the sum.</b> The two posts do not depend on each other, so they
 * run at the same time (the origination post on a virtual thread, the evidence post on the request thread). With
 * every upstream hung a decide waits for its mirror close and then for the LARGER of the two emitter bounds
 * (origination read 10 s, evidence read 20 s by default), where it used to wait for both in turn. The header
 * keeps its fixed order, {@code application=} then {@code workflow=}, and failures are stamped in that order.</p>
 *
 * <p><b>Kill switch</b> {@code helix.decision.lifecycle-sync.enabled} (default true): false gives the
 * pre-round behaviour (no emission; and {@link DecisionService} drops its WITHDRAWN guard).</p>
 */
@Component
public class LifecycleNotifier {

    private static final Logger log = LoggerFactory.getLogger(LifecycleNotifier.class);

    public static final String HEADER = "X-Helix-Lifecycle";
    static final String SYNC_FAILED = "LIFECYCLE_SYNC_FAILED";

    private final ApplicationLifecycleClient origination;
    private final ObjectProvider<WorkflowClient> workflow;
    private final AuditService audit;
    private final boolean enabled;
    private final com.helix.common.rbac.ActorDirectory roles;
    private final com.helix.decision.client.UpstreamClient upstream;
    private final com.helix.decision.repo.CreditDecisionRepository decisions;
    private final ObjectProvider<com.helix.common.workflow.TaskClient> tasks;
    /**
     * The withdrawn callback's OWN mirror-close client, tighter than the shared TaskClient bean (3 s / 10 s):
     * connect 1 s / read 3 s by default ({@code helix.decision.lifecycle-sync.withdrawn-close-*}). With the
     * re-read's 1 s / 3 s that bounds the callback at 8 s worst case, inside origination's own 15 s wait, so a
     * hung workflow-service is a 502 origination can state, never a timeout it cannot tell from a success.
     * Null when workflow-service is not configured (the shared bean is then absent too).
     */
    private final com.helix.common.workflow.TaskClient withdrawnTasks;

    public LifecycleNotifier(ApplicationLifecycleClient origination, ObjectProvider<WorkflowClient> workflow,
                             AuditService audit,
                             @Value("${helix.decision.lifecycle-sync.enabled:true}") boolean enabled,
                             com.helix.common.rbac.ActorDirectory roles,
                             com.helix.decision.client.UpstreamClient upstream,
                             com.helix.decision.repo.CreditDecisionRepository decisions,
                             ObjectProvider<com.helix.common.workflow.TaskClient> tasks,
                             @Value("${helix.workflow-service.base-url:}") String workflowUrl,
                             @Value("${spring.application.name:helix-service}") String serviceName,
                             @Value("${helix.decision.lifecycle-sync.withdrawn-close-connect-timeout-ms:1000}")
                             int closeConnectMs,
                             @Value("${helix.decision.lifecycle-sync.withdrawn-close-read-timeout-ms:3000}")
                             int closeReadMs,
                             ObjectProvider<AuditService> auditProvider) {
        this.origination = origination;
        this.workflow = workflow;
        this.audit = audit;
        this.enabled = enabled;
        this.roles = roles;
        this.upstream = upstream;
        this.decisions = decisions;
        this.tasks = tasks;
        this.withdrawnTasks = workflowUrl == null || workflowUrl.isBlank() ? null
                : new com.helix.common.workflow.TaskClient(workflowUrl, serviceName, closeConnectMs, closeReadMs,
                auditProvider);
    }

    public boolean enabled() {
        return enabled;
    }

    /** After a route committed: a PENDING_APPROVAL row is ROUTED. Returns the header value, or null. */
    public String onRouted(CreditDecision d) {
        if (d == null || d.getId() == null || !"PENDING_APPROVAL".equals(d.getStatus())) return null;
        return emit(d.getApplicationReference(), "ROUTED", d.getId(), "CREDIT_DECISION_ROUTED",
                "decision:" + d.getId());
    }

    /**
     * After a decide committed: only a DECIDED row is emitted. A committee vote that does not close the round
     * leaves the row PENDING_APPROVAL and is skipped, as {@link DecisionQueueMirror#onDecided} skips it.
     */
    public String onDecided(CreditDecision d) {
        if (d == null || d.getId() == null || !"DECIDED".equals(d.getStatus())) return null;
        return emit(d.getApplicationReference(), "DECIDED", d.getId(), "CREDIT_DECISION_DECIDED",
                "decision:" + d.getId());
    }

    /**
     * After a CAD completion ({@code CAD_COMPLETED}) or limit release ({@code CAD_LIMIT_RELEASED}) committed:
     * workflow evidence only — the status graph has no documentation state.
     */
    public String onCad(Long caseId, String applicationRef, String act) {
        if (caseId == null || applicationRef == null || applicationRef.isBlank()) return null;
        return emit(applicationRef, null, null, act, "cad:" + caseId);
    }

    /**
     * Post the act to both owners and return the {@code X-Helix-Lifecycle} value. {@code event} null means
     * no origination post (the CAD acts).
     */
    private String emit(String ref, String event, Long decisionId, String act, String evidenceRef) {
        if (!enabled || ref == null || ref.isBlank()) return null;
        if (TransactionSynchronizationManager.isActualTransactionActive()) {
            log.warn("lifecycle sync for {} {} skipped: called inside a DB transaction (a wiring bug); both"
                    + " reconciles heal it", ref, act);
            return null;
        }
        // The two owners are INDEPENDENT (origination re-reads the decision history; the engine re-fetches the
        // act from this service) and each post is bounded and fail-loud, so they run CONCURRENTLY: with every
        // upstream hung the wait is the larger of the two bounds, not their sum (review open item 305). The
        // origination post runs on its own virtual thread, the evidence post on this thread; nothing here holds
        // a DB connection (checked above). Both answers are awaited, then stated and stamped in a FIXED order,
        // application= before workflow=, whichever answered first.
        WorkflowClient wf = workflow.getIfAvailable();
        java.util.concurrent.CompletableFuture<LifecycleOutcome> appPost = event == null ? null
                : java.util.concurrent.CompletableFuture.supplyAsync(() -> postOrigination(ref, event, decisionId),
                        ORIGINATION_POSTER);
        EvidenceOutcome ev = wf == null ? null : postEvidence(wf, ref, act, evidenceRef);
        LifecycleOutcome app = appPost == null ? null : awaitOrigination(appPost);

        List<String> parts = new ArrayList<>();
        if (app != null) {
            parts.add("application=" + app.headerValue());
            if (!app.delivered()) {
                stampFailure(ref, "origination-service", act, decisionId, evidenceRef, app.httpStatus(),
                        app.message());
            }
        }
        if (wf == null) {
            parts.add("workflow=NOT_CONFIGURED");
        } else {
            parts.add("workflow=" + workflowHeader(ev));
            if (!ev.delivered()) {
                stampFailure(ref, "workflow-service", act, decisionId, evidenceRef, ev.httpStatus(), ev.message());
            }
        }
        return String.join("; ", parts);
    }

    /**
     * Runs the origination lifecycle post off the request thread. A virtual thread per post: the post blocks on a
     * bounded HTTP call and holds nothing else, so there is no pool to size or drain.
     */
    private static final java.util.concurrent.Executor ORIGINATION_POSTER =
            task -> Thread.ofVirtual().name("lifecycle-sync-origination").start(task);

    /** The origination post as an outcome, never a throw ({@link ApplicationLifecycleClient#post} never throws). */
    private LifecycleOutcome postOrigination(String ref, String event, Long decisionId) {
        try {
            return origination.post(ref, event, decisionId);
        } catch (RuntimeException e) {
            return new LifecycleOutcome(false, 0, null, null, null, "origination-service " + e.getMessage());
        }
    }

    /** The workflow evidence post as an outcome, never a throw. */
    private static EvidenceOutcome postEvidence(WorkflowClient wf, String ref, String act, String evidenceRef) {
        try {
            return wf.evidence(ref, act, evidenceRef, ApplicationLifecycleClient.SERVICE_PRINCIPAL);
        } catch (RuntimeException e) {
            return new EvidenceOutcome(false, 0, null, null, "workflow-service " + e.getMessage(), Map.of());
        }
    }

    /**
     * The origination post's outcome. The post is bounded by its own client, so this wait is too; an interrupt or
     * an unexpected failure of the task is a FAILED outcome naming origination-service, never a throw.
     */
    private static LifecycleOutcome awaitOrigination(java.util.concurrent.CompletableFuture<LifecycleOutcome> post) {
        try {
            return post.get();
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return new LifecycleOutcome(false, 0, null, null, null,
                    "origination-service post was interrupted before it answered");
        } catch (java.util.concurrent.ExecutionException e) {
            Throwable cause = e.getCause() == null ? e : e.getCause();
            return new LifecycleOutcome(false, 0, null, null, null, "origination-service " + cause.getMessage());
        }
    }

    /**
     * The workflow fragment: {@code <outcome>:<currentStageKey>} on success (U2's suggested text — the stage
     * the instance now sits at), else the outcome's own refused / failed text.
     */
    static String workflowHeader(EvidenceOutcome ev) {
        if (ev.delivered() && ev.body() != null && ev.body().get("currentStageKey") != null) {
            return (ev.outcome() == null ? "OK" : ev.outcome()) + ":" + ev.body().get("currentStageKey");
        }
        return ev.headerValue();
    }

    // ============================================================ §4.3 the withdrawn callback (SERVICE-only)

    /** The only principal that may report a withdrawal: origination, which owns the WITHDRAWN status. */
    public static final String WITHDRAWN_CALLER = "system.origination-service";

    /**
     * {@code POST /api/decisions/{ref}/lifecycle/withdrawn} (LIFECYCLE-PLAN §4.3). Origination reports THAT the
     * application was withdrawn; nothing in the body is read (every key is echoed in {@code ignoredFields}).
     * <ol>
     *   <li>the caller must be {@value #WITHDRAWN_CALLER} and resolve as a SERVICE principal — else 403
     *       {@code forbiddenAutonomy};</li>
     *   <li>origination's status is RE-READ ({@code GET /api/applications/{ref}}, outside any transaction): not
     *       WITHDRAWN is 409 {@code APPLICATION_NOT_WITHDRAWN} and nothing is closed; unreadable is 502;</li>
     *   <li>the deal's open approval row ({@code DEC:<id>} of its PENDING_APPROVAL decision) is closed WITHDRAWN
     *       as this service, on behalf of origination's {@code statusAttributedTo}, {@code domainAct
     *       APPLICATION_WITHDRAWN}. The decision row itself is unchanged.</li>
     * </ol>
     * Idempotent: a second call answers {@code ALREADY_CLOSED}. Stamps {@code APPROVAL_MIRROR_WITHDRAWN} when a
     * row is closed now; every refusal is stamped {@code APPROVAL_MIRROR_WITHDRAW_REFUSED}.
     */
    public Map<String, Object> withdrawn(String ref, String caller, Map<String, Object> body) {
        String who = caller == null ? "" : caller.strip();
        List<String> ignored = body == null ? List.of() : List.copyOf(new java.util.TreeSet<>(body.keySet()));
        if (!WITHDRAWN_CALLER.equals(who)) {
            throw refuseWithdrawn(ref, who, "FORBIDDEN", com.helix.common.web.ApiException.forbiddenAutonomy(
                    ("'%s' may not report a withdrawal: the withdrawn callback is a SERVICE act reserved to %s, which"
                            + " owns the WITHDRAWN status").formatted(who.isEmpty() ? "anonymous" : who,
                            WITHDRAWN_CALLER)));
        }
        com.helix.common.actor.PrincipalKind kind;
        try {
            kind = roles.principalKind(who);
        } catch (RuntimeException e) {
            kind = null;
        }
        if (kind != com.helix.common.actor.PrincipalKind.SERVICE) {
            throw refuseWithdrawn(ref, who, "FORBIDDEN", com.helix.common.web.ApiException.forbiddenAutonomy(
                    "'%s' resolves as a %s principal, not a SERVICE: the withdrawn callback is a SERVICE act"
                            .formatted(who, kind == null ? "unresolved" : kind)));
        }
        if (TransactionSynchronizationManager.isActualTransactionActive()) {
            throw new IllegalStateException("the withdrawn callback must run outside a DB transaction");
        }
        // The re-read: origination's status of record, never the caller's word.
        // Bounded tighter than the route guard's read: origination is waiting on this answer.
        com.helix.decision.client.UpstreamClient.LoanApplicationRefDto app = upstream.applicationStrictForCallback(ref);
        if (!"WITHDRAWN".equals(app.status())) {
            throw refuseWithdrawn(ref, who, "APPLICATION_NOT_WITHDRAWN", com.helix.common.web.ApiException.conflict(
                    ("APPLICATION_NOT_WITHDRAWN: origination-service reports %s as %s, not WITHDRAWN — no approval row"
                            + " was closed").formatted(ref, app.status())));
        }
        String onBehalfOf = app.statusAttributedTo() == null || app.statusAttributedTo().isBlank() ? "unrecorded"
                : app.statusAttributedTo();
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationReference", ref);
        out.put("basis", "ORIGINATION_REREAD");
        out.put("applicationStatus", app.status());
        out.put("onBehalfOf", onBehalfOf);
        CreditDecision d = decisions.findFirstByApplicationReferenceOrderByCreatedAtDesc(ref).orElse(null);
        if (d == null || d.getId() == null || !"PENDING_APPROVAL".equals(d.getStatus())) {
            out.put("decisionId", d == null ? null : d.getId());
            out.put("decisionStatus", d == null ? null : d.getStatus());
            out.put("outcome", "NO_OPEN_DECISION");
            out.put("ignoredFields", ignored);
            return out;
        }
        out.put("decisionId", d.getId());
        out.put("decisionStatus", d.getStatus());   // unchanged: the decision row is never touched here
        com.helix.common.workflow.TaskClient client = tasks.getIfAvailable() == null ? null
                : withdrawnTasks != null ? withdrawnTasks : tasks.getIfAvailable();
        if (client == null) {
            out.put("outcome", "NOT_CONFIGURED");
            out.put("ignoredFields", ignored);
            return out;
        }
        com.helix.common.workflow.TaskClient.MirrorOutcome closed = client.closeMirror(
                com.helix.common.workflow.TaskClient.MirrorClose.of(DecisionQueueMirror.DECISION_SUBJECT, ref,
                        DecisionQueueMirror.DECISION_TASK, DecisionQueueMirror.decisionKey(d), onBehalfOf,
                        "APPLICATION_WITHDRAWN", "Application " + ref + " withdrawn — credit decision #" + d.getId()
                                + " stays " + d.getStatus()).withdrawn());
        if (closed.failed()) {
            // TaskClient has stamped QUEUE_MIRROR_CLOSE_FAILED; the caller sees a failure, not a success.
            throw new com.helix.common.web.ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                    "workflow-service did not close approval row " + DecisionQueueMirror.decisionKey(d) + " ("
                            + closed.outcome() + (closed.message() == null ? "" : ": " + closed.message()) + ")");
        }
        out.put("outcome", closed.outcome());
        out.put("closedTaskRefs", closed.closedTaskRefs() == null ? List.of() : closed.closedTaskRefs());
        out.put("ignoredFields", ignored);
        if (!"ALREADY_CLOSED".equals(closed.outcome()) && !"NO_TASK".equals(closed.outcome())) {
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("onBehalfOf", onBehalfOf);
            detail.put("basis", "ORIGINATION_REREAD");
            detail.put("applicationReference", ref);
            detail.put("dedupeKey", DecisionQueueMirror.decisionKey(d));
            detail.put("recordedBy", who);
            detail.put("outcome", closed.outcome());
            audit.engine("APPROVAL_MIRROR_WITHDRAWN", "CreditDecision", String.valueOf(d.getId()),
                    "Approval row %s closed WITHDRAWN: %s was withdrawn by %s (re-read from origination-service); the"
                            .formatted(DecisionQueueMirror.decisionKey(d), ref, onBehalfOf)
                            + " credit decision is unchanged", detail);
        }
        return out;
    }

    private com.helix.common.web.ApiException refuseWithdrawn(String ref, String caller, String code,
                                                            com.helix.common.web.ApiException e) {
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("refusal", code);
        detail.put("caller", caller);
        detail.put("message", e.getMessage());
        try {
            audit.engine("APPROVAL_MIRROR_WITHDRAW_REFUSED", "Application", ref,
                    "Withdrawn callback refused (" + code + ")", detail);
        } catch (RuntimeException ex) {
            log.warn("APPROVAL_MIRROR_WITHDRAW_REFUSED could not be stamped for {} ({})", ref, ex.getMessage());
        }
        return e;
    }

    private void stampFailure(String ref, String target, String act, Long decisionId, String evidenceRef,
                              int httpStatus, String message) {
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("target", target);
        detail.put("act", act);
        detail.put("decisionId", decisionId);
        detail.put("evidenceRef", evidenceRef);
        detail.put("httpStatus", httpStatus == 0 ? 502 : httpStatus);
        detail.put("message", message);
        log.warn("lifecycle sync to {} for {} {} {} failed ({}): {} — the act stands; reconcile heals it",
                target, ref, act, evidenceRef, httpStatus, message);
        try {
            audit.engine(SYNC_FAILED, "Application", ref,
                    "Lifecycle sync to %s failed for %s (%s): %s".formatted(target, act, evidenceRef,
                            message == null ? "HTTP " + httpStatus : message),
                    detail);
        } catch (RuntimeException e) {
            log.warn("{} could not be stamped for {} ({})", SYNC_FAILED, ref, e.getMessage());
        }
    }
}
