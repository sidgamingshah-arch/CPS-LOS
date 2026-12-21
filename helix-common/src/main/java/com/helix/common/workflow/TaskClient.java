package com.helix.common.workflow;

import com.helix.common.audit.AuditService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.time.Duration;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Best-effort client to the case-management (task) layer in workflow-service.
 * Domain services CALL this to <b>mirror</b> a task at their existing transition
 * points — the authoritative domain status machines are never driven by it. Every
 * call is wrapped to log-and-skip on failure (mirrors {@link WorkflowClient}); a
 * workflow-service outage can never break the credit lifecycle, and a mirror call
 * NEVER throws into the caller's transaction.
 *
 * <h2>Closing a mirror on the domain act ({@link #closeMirror})</h2>
 * <p>A mirror task used to be closed by {@link #complete} AS THE HUMAN WHO DID THE DOMAIN ACT. When the
 * pool had auto-assigned the task to somebody else (approval.queue is round-robin; the CAD checker is
 * never the cad.queue maker) workflow-service refused that human 403 — rightly: a person may not complete
 * another person's task — and this client logged the refusal and moved on, so the row stayed ASSIGNED
 * forever beside a DECIDED decision. {@link #closeMirror} instead closes the task as THIS SERVICE's own
 * principal ({@code system.<spring.application.name>}, a {@code PrincipalKind.SERVICE}) on the
 * system-mirror path, naming the human in {@code onBehalfOf}. A refusal or an outage is never silent:
 * it is logged at WARN AND stamped into this service's own audit trail as
 * {@value #MIRROR_CLOSE_FAILED} (subject {@code QueueMirror} / the dedupe key), and the outcome is
 * returned to the caller.</p>
 *
 * <p>The bean activates only when {@code helix.workflow-service.base-url} is set —
 * services without the property simply don't get the client wired.</p>
 */
@Component
@ConditionalOnProperty(name = "helix.workflow-service.base-url")
public class TaskClient {

    private static final Logger log = LoggerFactory.getLogger(TaskClient.class);

    /** Audit event a domain service stamps when its mirror could not be closed. */
    public static final String MIRROR_CLOSE_FAILED = "QUEUE_MIRROR_CLOSE_FAILED";
    /** Audit subject type for mirror-close failures (subject id = the dedupe key). */
    public static final String MIRROR_SUBJECT = "QueueMirror";

    private final RestClient client;
    private final String servicePrincipal;
    private final ObjectProvider<AuditService> audit;

    public TaskClient(@Value("${helix.workflow-service.base-url}") String baseUrl,
                      @Value("${spring.application.name:helix-service}") String serviceName,
                      @Value("${helix.workflow-service.connect-timeout-ms:3000}") int connectTimeoutMs,
                      @Value("${helix.workflow-service.read-timeout-ms:10000}") int readTimeoutMs,
                      ObjectProvider<AuditService> audit) {
        // BOUNDED: several mirror calls run while the caller's transaction still holds the service's ONE SQLite
        // connection (inside the transaction, or in afterCommit before the connection is released). With no
        // timeout a hung workflow-service would hold that connection — and so the whole service — indefinitely.
        SimpleClientHttpRequestFactory rf = new SimpleClientHttpRequestFactory();
        rf.setConnectTimeout(Duration.ofMillis(connectTimeoutMs));
        rf.setReadTimeout(Duration.ofMillis(readTimeoutMs));
        this.client = RestClient.builder().baseUrl(baseUrl).requestFactory(rf).build();
        this.servicePrincipal = "system." + (serviceName == null || serviceName.isBlank()
                ? "helix-service" : serviceName.trim());
        this.audit = audit;
    }

    /** This service's own SERVICE principal — the X-Actor its mirror closes are made under. */
    public String servicePrincipal() {
        return servicePrincipal;
    }

    /**
     * Mirror a task for a subject. Idempotent on
     * ({@code subjectType},{@code subjectRef},{@code taskType},{@code dedupeKey}) —
     * re-mirroring the same logical task is a no-op server-side. The payload is stamped
     * {@code mirroredBy = <this service's principal>}, so only this service can later close it on the
     * system-mirror path.
     */
    public void createTask(String subjectType, String subjectRef, String taskType, String queueKey,
                           String assignee, String dedupeKey, Integer slaHours,
                           String actor, Map<String, Object> payload) {
        try {
            Map<String, Object> body = new LinkedHashMap<>();
            body.put("subjectType", subjectType);
            body.put("subjectRef", subjectRef);
            body.put("taskType", taskType);
            body.put("queueKey", queueKey);
            body.put("assignee", assignee);
            body.put("dedupeKey", dedupeKey);
            body.put("slaHours", slaHours);
            body.put("actorType", "SYSTEM");
            Map<String, Object> p = new LinkedHashMap<>(payload == null ? Map.of() : payload);
            p.putIfAbsent("mirroredBy", servicePrincipal);
            body.put("payload", p);
            client.post().uri("/api/tasks")
                    .header("X-Actor", actor == null ? "system" : actor)
                    .body(body)
                    .retrieve().toBodilessEntity();
        } catch (Exception e) {
            log.warn("task mirror skipped for {}/{}/{} ({})",
                    subjectType, subjectRef, taskType, e.getMessage());
        }
    }

    /**
     * Theme J: {@link #createTask} that REPORTS a failure instead of only logging it, so a scheduled caller can stamp
     * the miss on its own trail and retry on the next tick (the mirror is idempotent on its dedupe key). Returns null
     * on success, else the reason.
     */
    public String tryCreateTask(String subjectType, String subjectRef, String taskType, String queueKey,
                                String assignee, String dedupeKey, Integer slaHours,
                                String actor, Map<String, Object> payload) {
        try {
            Map<String, Object> body = new LinkedHashMap<>();
            body.put("subjectType", subjectType);
            body.put("subjectRef", subjectRef);
            body.put("taskType", taskType);
            body.put("queueKey", queueKey);
            body.put("assignee", assignee);
            body.put("dedupeKey", dedupeKey);
            body.put("slaHours", slaHours);
            body.put("actorType", "SYSTEM");
            Map<String, Object> p = new LinkedHashMap<>(payload == null ? Map.of() : payload);
            p.putIfAbsent("mirroredBy", servicePrincipal);
            body.put("payload", p);
            client.post().uri("/api/tasks")
                    .header("X-Actor", actor == null ? "system" : actor)
                    .body(body)
                    .retrieve().toBodilessEntity();
            return null;
        } catch (Exception e) {
            log.warn("task mirror failed for {}/{}/{} ({})", subjectType, subjectRef, taskType, e.getMessage());
            return String.valueOf(e.getMessage());
        }
    }

    /**
     * Fan out N sibling tasks under one join group ({@code ALL} / {@code ANY} /
     * {@code QUORUM:n}). Each member is a map that may carry {@code queueKey},
     * {@code assignee}, {@code priority}, {@code slaHours}, {@code payload}.
     */
    public void fanout(String subjectType, String subjectRef, String taskType, String joinPolicy,
                       List<Map<String, Object>> members, String actor) {
        try {
            Map<String, Object> body = new LinkedHashMap<>();
            body.put("subjectType", subjectType);
            body.put("subjectRef", subjectRef);
            body.put("taskType", taskType);
            body.put("joinPolicy", joinPolicy);
            body.put("actorType", "SYSTEM");
            body.put("members", members == null ? new ArrayList<>() : members);
            client.post().uri("/api/tasks/fanout")
                    .header("X-Actor", actor == null ? "system" : actor)
                    .body(body)
                    .retrieve().toBodilessEntity();
        } catch (Exception e) {
            log.warn("task fan-out skipped for {}/{}/{} ({})",
                    subjectType, subjectRef, taskType, e.getMessage());
        }
    }

    /**
     * Best-effort complete of a task by its {@code TSK-} ref, AS {@code actor} — the person-facing path
     * (assignee / pool supervisor). A domain service closing its own mirror after the domain act must use
     * {@link #closeMirror}: posting the decider here is refused 403 whenever the pool assigned the task to
     * someone else. A refusal is logged at WARN with its status.
     */
    public void complete(String taskRef, String note, String actor) {
        try {
            Map<String, Object> body = new LinkedHashMap<>();
            body.put("note", note);
            client.post().uri("/api/tasks/{r}/complete", taskRef)
                    .header("X-Actor", actor == null ? "system" : actor)
                    .body(body)
                    .retrieve().toBodilessEntity();
        } catch (RestClientResponseException e) {
            log.warn("task complete REFUSED for {} as {} ({} {})", taskRef, actor, e.getStatusCode().value(),
                    shorten(e.getResponseBodyAsString()));
        } catch (Exception e) {
            log.warn("task complete skipped for {} ({})", taskRef, e.getMessage());
        }
    }

    /**
     * The mirror to close and the domain act that closes it. {@code onBehalfOf} is the principal who
     * performed the domain act (the decider, the CAD checker, the approver); {@code closeAs} is
     * {@code COMPLETED} (default) or {@code WITHDRAWN}; {@code stagesThrough} optionally also retires the
     * deal's still-open workflow stage-entry rows at or before that stage — only rows opened at or before
     * {@code stagesOpenedBefore} when that is given (a reconciliation long after the act must not close a
     * stage row a later re-entry opened).
     */
    public record MirrorClose(String subjectType, String subjectRef, String taskType, String dedupeKey,
                              String onBehalfOf, String domainAct, String note, String closeAs,
                              String stagesThrough, java.time.Instant stagesOpenedBefore) {

        public static MirrorClose of(String subjectType, String subjectRef, String taskType, String dedupeKey,
                                     String onBehalfOf, String domainAct, String note) {
            return new MirrorClose(subjectType, subjectRef, taskType, dedupeKey, onBehalfOf, domainAct, note,
                    null, null, null);
        }

        public MirrorClose withdrawn() {
            return new MirrorClose(subjectType, subjectRef, taskType, dedupeKey, onBehalfOf, domainAct, note,
                    "WITHDRAWN", stagesThrough, stagesOpenedBefore);
        }

        public MirrorClose throughStage(String stageKey) {
            return new MirrorClose(subjectType, subjectRef, taskType, dedupeKey, onBehalfOf, domainAct, note,
                    closeAs, stageKey, stagesOpenedBefore);
        }

        public MirrorClose stagesOpenedBefore(java.time.Instant at) {
            return new MirrorClose(subjectType, subjectRef, taskType, dedupeKey, onBehalfOf, domainAct, note,
                    closeAs, stagesThrough, at);
        }
    }

    /**
     * What happened. {@code outcome} is workflow-service's ({@code COMPLETED} / {@code WITHDRAWN} /
     * {@code ALREADY_CLOSED} / {@code NO_TASK}) or this client's {@code REFUSED} (an HTTP error status) /
     * {@code UNREACHABLE} (transport failure). The last two are what {@link #failed()} reports — and what is
     * stamped {@value #MIRROR_CLOSE_FAILED} on this service's audit trail.
     */
    public record MirrorOutcome(String outcome, int httpStatus, String message,
                                List<String> closedTaskRefs, List<String> stageRowsClosed) {
        public boolean failed() {
            return "REFUSED".equals(outcome) || "UNREACHABLE".equals(outcome);
        }
    }

    /**
     * Close THIS service's mirror task because the domain act happened — as this service's SERVICE
     * principal on workflow-service's system-mirror path, naming the human in {@code onBehalfOf}. Never
     * throws. A refusal (HTTP error) or an unreachable workflow-service is logged at WARN and stamped
     * {@value #MIRROR_CLOSE_FAILED} into this service's own audit trail (joining the caller's transaction
     * when there is one), then returned.
     */
    public MirrorOutcome closeMirror(MirrorClose req) {
        MirrorOutcome out = post(req);
        if (out.failed()) {
            stampFailure(req, out);
        }
        return out;
    }

    /**
     * {@link #closeMirror} for a caller INSIDE the transaction that performs the domain act (a noting /
     * IP-note / concession / deviation / rating decision). The close is deferred to {@code afterCommit}: a
     * domain act that rolls back never leaves its queue row closed, and an act that commits closes it before
     * the request returns (afterCommit runs synchronously in the commit). A refusal is logged at WARN at once;
     * its {@value #MIRROR_CLOSE_FAILED} audit line is written on a separate thread in its OWN transaction —
     * the committed transaction can take no more writes, and a nested REQUIRES_NEW would wait for the single
     * SQLite connection the finishing transaction still holds — so it lands a moment after the response.
     * With no transaction synchronization active this is exactly {@link #closeMirror}.
     */
    public void closeMirrorAfterCommit(MirrorClose req) {
        if (req == null) return;
        if (!TransactionSynchronizationManager.isSynchronizationActive()) {
            closeMirror(req);
            return;
        }
        TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
            @Override
            public void afterCommit() {
                MirrorOutcome out = post(req);
                if (out.failed()) {
                    FAILURE_AUDIT.execute(() -> stampFailure(req, out));
                }
            }
        });
    }

    /** One daemon thread: writes a deferred close-failure audit line once the committing request releases the pool. */
    private static final java.util.concurrent.Executor FAILURE_AUDIT =
            java.util.concurrent.Executors.newSingleThreadExecutor(r -> {
                Thread t = new Thread(r, "queue-mirror-failure-audit");
                t.setDaemon(true);
                return t;
            });

    /** The HTTP close itself — never throws, audits nothing; a failure is logged at WARN. */
    @SuppressWarnings("unchecked")
    private MirrorOutcome post(MirrorClose req) {
        if (req == null) return new MirrorOutcome("NO_TASK", 0, "no request", List.of(), List.of());
        MirrorOutcome out;
        try {
            Map<String, Object> body = new LinkedHashMap<>();
            body.put("subjectType", req.subjectType());
            body.put("subjectRef", req.subjectRef());
            body.put("taskType", req.taskType());
            body.put("dedupeKey", req.dedupeKey());
            body.put("onBehalfOf", req.onBehalfOf());
            body.put("domainAct", req.domainAct());
            body.put("note", req.note());
            body.put("closeAs", req.closeAs());
            body.put("stagesThrough", req.stagesThrough());
            body.put("stagesOpenedBefore", req.stagesOpenedBefore() == null ? null : req.stagesOpenedBefore().toString());
            Map<String, Object> res = client.post().uri("/api/tasks/mirror/close")
                    .header("X-Actor", servicePrincipal)
                    .body(body)
                    .retrieve().body(Map.class);
            String outcome = res == null || res.get("outcome") == null ? "UNKNOWN" : String.valueOf(res.get("outcome"));
            out = new MirrorOutcome(outcome, 200, null, refs(res == null ? null : res.get("closed")),
                    refs(res == null ? null : res.get("stageRowsClosed")));
            if ("NO_TASK".equals(outcome)) {
                log.info("queue mirror {} for {}/{}: no task under that identity (nothing to close)",
                        req.dedupeKey(), req.subjectType(), req.subjectRef());
            }
        } catch (RestClientResponseException e) {
            out = new MirrorOutcome("REFUSED", e.getStatusCode().value(), shorten(e.getResponseBodyAsString()),
                    List.of(), List.of());
        } catch (Exception e) {
            out = new MirrorOutcome("UNREACHABLE", 0, shorten(e.getMessage()), List.of(), List.of());
        }
        if (out.failed()) {
            log.warn("queue mirror {} for {}/{} NOT closed after {} by {} — {} {} {}", req.dedupeKey(),
                    req.subjectType(), req.subjectRef(), req.domainAct(), req.onBehalfOf(), out.outcome(),
                    out.httpStatus(), out.message());
        }
        return out;
    }

    private void stampFailure(MirrorClose req, MirrorOutcome out) {
        AuditService a = audit.getIfAvailable();
        if (a == null) return;
        try {
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("outcome", out.outcome());
            detail.put("httpStatus", out.httpStatus());
            detail.put("message", out.message() == null ? "" : out.message());
            detail.put("subjectType", nz(req.subjectType()));
            detail.put("subjectRef", nz(req.subjectRef()));
            detail.put("taskType", nz(req.taskType()));
            detail.put("dedupeKey", nz(req.dedupeKey()));
            detail.put("onBehalfOf", nz(req.onBehalfOf()));
            detail.put("domainAct", nz(req.domainAct()));
            detail.put("principal", servicePrincipal);
            a.engine(MIRROR_CLOSE_FAILED, MIRROR_SUBJECT, nz(req.dedupeKey()),
                    "Queue mirror %s for %s %s was NOT closed after %s by %s: %s%s".formatted(
                            nz(req.taskType()), nz(req.subjectType()), nz(req.subjectRef()), nz(req.domainAct()),
                            nz(req.onBehalfOf()), out.outcome(),
                            out.httpStatus() > 0 ? " (HTTP " + out.httpStatus() + ")" : ""),
                    detail);
        } catch (RuntimeException e) {
            log.warn("could not audit the mirror-close failure for {} ({})", req.dedupeKey(), e.getMessage());
        }
    }

    private static List<String> refs(Object rows) {
        List<String> out = new ArrayList<>();
        if (rows instanceof List<?> l) {
            for (Object o : l) {
                if (o instanceof Map<?, ?> m && m.get("taskRef") != null) out.add(String.valueOf(m.get("taskRef")));
            }
        }
        return out;
    }

    private static String nz(String s) {
        return s == null ? "" : s;
    }

    private static String shorten(String s) {
        if (s == null) return "";
        return s.length() > 400 ? s.substring(0, 400) + "…" : s;
    }
}
