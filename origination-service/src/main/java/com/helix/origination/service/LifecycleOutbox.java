package com.helix.origination.service;

import com.helix.common.http.HelixRestClients;
import com.helix.common.audit.AuditService;
import com.helix.common.web.UpstreamErrors;
import com.helix.common.workflow.WorkflowClient;
import com.helix.origination.entity.LifecycleOutboxRow;
import com.helix.origination.repo.LifecycleOutboxRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.NestedExceptionUtils;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * The transactional OUTBOX of origination's WITHDRAWN emitters (LIFECYCLE-PLAN §3.4). The withdrawal writes one
 * row per downstream post ({@link #WORKFLOW}: workflow's APPLICATION_WITHDRAWN evidence; {@link #DECISION}:
 * decision-service's {@code /lifecycle/withdrawn} callback) in the SAME transaction as the status, so a crash
 * between the commit and the post loses nothing.
 *
 * <ul>
 *   <li>After commit the rows are delivered at once ({@code helix.origination.lifecycle-outbox.immediate}, default
 *       true; false is a test switch that leaves them for the sweep), with the same {@code X-Helix-Lifecycle}
 *       tokens as before; {@code ; outbox=<n> pending} is appended only when something is left pending.</li>
 *   <li>A scheduled sweep retries PENDING rows with bounded exponential backoff. Rows are read and marked in short
 *       transactions; every post is made with NO transaction open (the pool holds one SQLite connection).</li>
 *   <li>A 4xx is PERMANENT: REFUSED, never retried. A 5xx / timeout / refused connection stays PENDING until the
 *       maximum attempts, then FAILED (LIFECYCLE_SYNC_FAILED). A late success stamps LIFECYCLE_SYNC_DELIVERED.</li>
 *   <li>The first delivery is FAIL-SOFT, as the emitters were before the outbox: a failure to read or mark a row
 *       (the single SQLite connection busy, an audit insert refused) never turns the committed act into a 500 —
 *       the row is still PENDING in the table, the header says {@code PENDING(outbox #<id>: <reason>)} and the
 *       sweep retries it.</li>
 *   <li>The sweep holds a fresh row back for the first attempt's BOUNDED worst case — the workflow evidence post
 *       ({@code helix.workflow-service.connect-timeout-ms} + {@code evidence-read-timeout-ms}) followed by the
 *       decision callback (3 s connect + {@code helix.origination.lifecycle.withdrawn-read-timeout-seconds}), plus
 *       2 s — so it never re-posts a row whose first attempt is still in flight. A configured
 *       {@code first-attempt-guard-ms} below that bound is a test switch, and is logged as one.</li>
 * </ul>
 * Every stamp is SYSTEM ({@code audit.engine}); the receivers are idempotent (a re-delivery changes nothing).
 */
@Service
@EnableScheduling
public class LifecycleOutbox {

    private static final Logger log = LoggerFactory.getLogger(LifecycleOutbox.class);

    public static final String WORKFLOW = "WORKFLOW_EVIDENCE";
    public static final String DECISION = "DECISION_WITHDRAWN";
    public static final String ACT_WITHDRAWN = "APPLICATION_WITHDRAWN";

    private final LifecycleOutboxRepository rows;
    private final AuditService audit;
    private final TransactionTemplate tx;
    private final WorkflowClient workflow;
    private final RestClient decisionService;
    private final boolean immediate;
    private final int maxAttempts;
    private final long backoffBaseMs;
    private final long backoffMaxMs;
    private final long firstAttemptGuardMs;
    /**
     * G1: the sweep runs on ONE instance at a time across the cluster (on PostgreSQL a session advisory lock, released
     * if the holder dies; on SQLite the in-JVM lock this replaced, unchanged), and each row's read-check-write is
     * serialised per row in the database ({@link #lockRow}), so two instances never both claim or mark one row.
     */
    private com.helix.common.db.ClusterLock clusterLock;
    private com.helix.common.db.KeyedLock keyedLock;

    @org.springframework.beans.factory.annotation.Autowired
    void setConcurrencyGuards(com.helix.common.db.ClusterLock clusterLock, com.helix.common.db.KeyedLock keyedLock) {
        this.clusterLock = clusterLock;
        this.keyedLock = keyedLock;
    }

    private com.helix.common.db.ClusterLock.Held sweepMutex() {
        try {
            com.helix.common.db.ClusterLock.Held h = clusterLock.acquire("origination.lifecycle-outbox.sweep",
                    java.time.Duration.ofMinutes(10));
            if (h == null) throw new IllegalStateException("another lifecycle outbox sweep has run for over 10 minutes");
            return h;
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException("interrupted waiting for the lifecycle outbox sweep", e);
        }
    }

    /** Inside a short transaction: serialise this row's read-check-write with every other instance (PostgreSQL). */
    private void lockRow(Long id) {
        if (keyedLock != null) keyedLock.lock("origination.lifecycle-outbox.row", id);
    }


    /** A row the withdrawal wrote: its id and its target, so a failed first attempt still names its token. */
    public record Queued(Long id, String target) {
    }

    public LifecycleOutbox(LifecycleOutboxRepository rows, AuditService audit, PlatformTransactionManager txm,
                           @Value("${helix.decision-service.base-url:${DECISION_SERVICE_URL:http://localhost:8085}}")
                           String decisionBaseUrl,
                           @Value("${helix.origination.lifecycle.withdrawn-read-timeout-seconds:15}")
                           long withdrawnReadTimeoutSeconds,
                           @Value("${helix.origination.lifecycle-outbox.immediate:true}") boolean immediate,
                           @Value("${helix.origination.lifecycle-outbox.max-attempts:20}") int maxAttempts,
                           @Value("${helix.origination.lifecycle-outbox.backoff-base-ms:5000}") long backoffBaseMs,
                           @Value("${helix.origination.lifecycle-outbox.backoff-max-ms:600000}") long backoffMaxMs,
                           @Value("${helix.origination.lifecycle-outbox.first-attempt-guard-ms:-1}")
                           long firstAttemptGuardMs,
                           // The workflow evidence post's own bounds (WorkflowClient reads the same two keys).
                           @Value("${helix.workflow-service.connect-timeout-ms:3000}") long workflowConnectTimeoutMs,
                           @Value("${helix.workflow-service.evidence-read-timeout-ms:20000}")
                           long workflowEvidenceReadTimeoutMs,
                           @Autowired(required = false) WorkflowClient workflow) {
        this.rows = rows;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
        this.workflow = workflow;
        this.immediate = immediate;
        this.maxAttempts = Math.max(1, maxAttempts);
        this.backoffBaseMs = Math.max(1, backoffBaseMs);
        this.backoffMaxMs = Math.max(this.backoffBaseMs, backoffMaxMs);
        // The sweep must not race the immediate first attempt still in flight: hold a fresh row back for longer than
        // the first attempt can take. Its posts run one after the other, each bounded by ITS OWN connect + read
        // timeout: the workflow evidence post by WorkflowClient's bounds, the decision callback by this class's.
        long workflowBoundMs = workflow == null ? 0L
                : Math.max(1, workflowConnectTimeoutMs) + Math.max(1, workflowEvidenceReadTimeoutMs);
        // The read timeout of the WITHDRAWN callback must outlast the callee's worst case (decision's
        // /lifecycle/withdrawn re-reads the application and closes its queue mirror, bounded there): a shorter wait
        // records a failure for a call that then succeeds, and the two trails disagree about one act.
        HelixRestClients.Spec callback = HelixRestClients.named("origination.lifecycle-decision-callback")
                .jdk(b -> b.version(java.net.http.HttpClient.Version.HTTP_1_1))
                .connectDefault(Duration.ofSeconds(3))
                .legacyRead("helix.origination.lifecycle.withdrawn-read-timeout-seconds",
                        Duration.ofSeconds(withdrawnReadTimeoutSeconds));
        HelixRestClients.Timeouts ct = callback.timeouts();
        long decisionBoundMs = ct.connect().millis() + ct.read().millis();
        long inFlight = workflowBoundMs + decisionBoundMs + 2000L;
        this.firstAttemptGuardMs = firstAttemptGuardMs >= 0 ? firstAttemptGuardMs : Math.max(this.backoffBaseMs, inFlight);
        if (immediate && this.firstAttemptGuardMs < inFlight) {
            log.warn("helix.origination.lifecycle-outbox.first-attempt-guard-ms={} is below the first attempt's bounded "
                    + "worst case ({} ms): the sweep may re-post a row whose first attempt is still in flight (the "
                    + "receivers are idempotent) — a test setting", this.firstAttemptGuardMs, inFlight);
        }
        this.decisionService = callback.build(decisionBaseUrl);
    }

    public boolean workflowConfigured() {
        return workflow != null;
    }

    /**
     * Writes the WITHDRAWN rows. MUST be called inside the withdrawal's own transaction (it joins it), so the rows
     * commit with the status or not at all. Returns the new rows (id + target), for {@link #deliverNow}.
     */
    public List<Queued> enqueueWithdrawn(String ref) {
        if (!TransactionSynchronizationManager.isActualTransactionActive()) {
            throw new IllegalStateException("the lifecycle outbox is written inside the act's own transaction");
        }
        Instant now = Instant.now();
        // An immediate delivery follows the commit, so the sweep is held off past its bounded worst case (it does not
        // race the first attempt); with immediate=false the row is due at once.
        Instant due = immediate ? now.plusMillis(firstAttemptGuardMs) : now;
        List<Queued> ids = new ArrayList<>();
        if (workflow != null) {
            ids.add(new Queued(rows.save(row(ref, WORKFLOW, "application:" + ref, now, due)).getId(), WORKFLOW));
        }
        ids.add(new Queued(rows.save(row(ref, DECISION, null, now, due)).getId(), DECISION));
        return ids;
    }

    private static LifecycleOutboxRow row(String ref, String target, String evidenceRef, Instant now, Instant due) {
        LifecycleOutboxRow r = new LifecycleOutboxRow();
        r.setApplicationRef(ref);
        r.setTarget(target);
        r.setAct(ACT_WITHDRAWN);
        r.setEvidenceRef(evidenceRef);
        r.setStatus("PENDING");
        r.setAttempts(0);
        r.setCreatedAt(now);
        r.setNextAttemptAt(due);
        return r;
    }

    /**
     * After the withdrawal's commit, outside any transaction: the first delivery of each row (unless the immediate
     * switch is off). Returns the X-Helix-Lifecycle value: {@code workflow=<token>; decision=<token>} as before,
     * plus {@code ; outbox=<n> pending} when something is left pending. Never throws: the act has committed.
     */
    public String deliverNow(String ref, List<Queued> ids) {
        if (TransactionSynchronizationManager.isActualTransactionActive()) {
            log.warn("WITHDRAWN sync for {} deferred to the outbox sweep: called inside a transaction (the single "
                    + "SQLite connection would be held across the calls)", ref);
            return "workflow=SKIPPED(in transaction); decision=SKIPPED(in transaction); outbox=" + ids.size()
                    + " pending";
        }
        String wf = workflow == null ? "NOT_CONFIGURED" : null;
        String dec = null;
        int pending = 0;
        for (Queued q : ids) {
            Attempt a;
            try {
                a = immediate ? attempt(q.id(), true) : queued(q.id());
            } catch (RuntimeException e) {
                // Fail-soft, as the emitters were before the outbox: the row could not be read or marked (the one
                // SQLite connection busy, an audit insert refused), but it is still PENDING in the table, so the
                // sweep retries it — and the committed withdrawal is answered 200, stating this, never a 500.
                Throwable cause = NestedExceptionUtils.getMostSpecificCause(e);
                String why = cause.getMessage() == null ? cause.getClass().getSimpleName() : cause.getMessage();
                log.warn("WITHDRAWN delivery of outbox #{} ({} -> {}) could not be recorded; left PENDING for the "
                        + "sweep: {}", q.id(), ref, WORKFLOW.equals(q.target()) ? "workflow-service" : "decision-service",
                        why);
                a = new Attempt(q.target(), "PENDING", "PENDING(outbox #" + q.id() + ": " + clean(why) + ")");
            }
            if (a == null) continue;
            if ("PENDING".equals(a.status())) pending++;
            if (WORKFLOW.equals(a.target())) wf = a.token();
            else if (DECISION.equals(a.target())) dec = a.token();
        }
        String out = "workflow=" + (wf == null ? "NOT_RECORDED" : wf) + "; decision=" + (dec == null ? "NOT_RECORDED" : dec);
        return pending > 0 ? out + "; outbox=" + pending + " pending" : out;
    }

    private Attempt queued(Long id) {
        LifecycleOutboxRow r = tx.execute(s -> rows.findById(id).orElse(null));
        return r == null ? null : new Attempt(r.getTarget(), r.getStatus(), "QUEUED(outbox #" + r.getId() + ")");
    }

    /** One attempt's result: the row's target, its status after the attempt, and the header token. */
    record Attempt(String target, String status, String token) {
    }

    /** One delivery attempt of one row: read (short tx), post (no tx), mark (short tx). */
    Attempt attempt(Long id, boolean first) {
        LifecycleOutboxRow r = tx.execute(s -> rows.findById(id).orElse(null));
        if (r == null) return null;
        if (!"PENDING".equals(r.getStatus())) {
            return new Attempt(r.getTarget(), r.getStatus(), r.getStatus() + "(outbox #" + r.getId() + ")");
        }
        Post p = post(r);
        Instant now = Instant.now();
        LifecycleOutboxRow after = tx.execute(s -> {
            lockRow(id);
            LifecycleOutboxRow cur = rows.findById(id).orElse(null);
            if (cur == null || !"PENDING".equals(cur.getStatus())) return cur;   // another attempt settled it
            cur.setAttempts(cur.getAttempts() + 1);
            cur.setLastAttemptAt(now);
            cur.setLastHttpStatus(p.httpStatus());
            if (p.delivered()) {
                cur.setStatus("DELIVERED");
                cur.setDeliveredAt(now);
                cur.setOutcome(p.outcome());
                cur.setLastError(null);
                cur.setNextAttemptAt(null);
                if (!first) stamp(cur, "LIFECYCLE_SYNC_DELIVERED", "WITHDRAWN delivered late to " + upstream(cur), p);
            } else if (p.refused()) {
                cur.setStatus("REFUSED");
                cur.setLastError(trim(p.message()));
                cur.setNextAttemptAt(null);
                stamp(cur, first ? "LIFECYCLE_SYNC_FAILED" : "LIFECYCLE_SYNC_REFUSED",
                        "WITHDRAWN refused by " + upstream(cur), p);
            } else {
                cur.setLastError(trim(p.message()));
                if (cur.getAttempts() >= maxAttempts) {
                    cur.setStatus("FAILED");
                    cur.setNextAttemptAt(null);
                    stamp(cur, "LIFECYCLE_SYNC_FAILED", "WITHDRAWN could not be delivered to " + upstream(cur), p);
                } else {
                    cur.setNextAttemptAt(now.plusMillis(backoff(cur.getAttempts())));
                    // The first failure is loud (as before the outbox); a retry that fails again is silent until
                    // the maximum, so a long outage leaves one line, not one per sweep.
                    if (first) stamp(cur, "LIFECYCLE_SYNC_FAILED", "WITHDRAWN could not be delivered to "
                            + upstream(cur) + " (queued for retry)", p);
                }
            }
            return rows.save(cur);
        });
        if (after == null) return null;
        if (!p.delivered()) {
            log.warn("LIFECYCLE_SYNC_FAILED {} -> {} (APPLICATION_WITHDRAWN, outbox #{} attempt {} -> {}): {} {}",
                    r.getApplicationRef(), upstream(r), r.getId(), after.getAttempts(), after.getStatus(),
                    p.httpStatus(), p.message());
        }
        return new Attempt(after.getTarget(), after.getStatus(), p.token());
    }

    long backoff(int attempts) {
        long d = backoffBaseMs;
        for (int i = 1; i < attempts && d < backoffMaxMs; i++) d = d * 2;
        return Math.min(d, backoffMaxMs);
    }

    private record Post(boolean delivered, boolean refused, int httpStatus, String outcome, String message,
                        String token) {
    }

    private Post post(LifecycleOutboxRow r) {
        String ref = r.getApplicationRef();
        if (WORKFLOW.equals(r.getTarget())) {
            if (workflow == null) {
                return new Post(false, false, 0, null, "the workflow client is not configured", "NOT_CONFIGURED");
            }
            WorkflowClient.EvidenceOutcome e = workflow.evidence(ref, r.getAct(), r.getEvidenceRef(),
                    ApplicationLifecycleService.SELF);
            return new Post(e.delivered(), e.refused(), e.httpStatus(), e.headerValue(), e.message(), e.headerValue());
        }
        try {
            @SuppressWarnings("unchecked")
            Map<String, Object> answer = decisionService.post().uri("/api/decisions/{ref}/lifecycle/withdrawn", ref)
                    .header("X-Actor", ApplicationLifecycleService.SELF).body(Map.of()).retrieve().body(Map.class);
            Object outcome = answer == null ? null : answer.get("outcome");
            String o = outcome == null ? "OK" : String.valueOf(outcome);
            return new Post(true, false, 200, o, null, o);
        } catch (RestClientResponseException e) {
            String why = UpstreamErrors.reason("decision-service", e);
            int code = e.getStatusCode().value();
            boolean refused = code >= 400 && code < 500;
            // The header token is the one the emitter always answered (REFUSED(<code> ...) for any HTTP answer);
            // the ROW tells the two apart: a 4xx is REFUSED for good, a 5xx stays PENDING for the sweep.
            return new Post(false, refused, code, null, why, "REFUSED(" + code + " " + clean(why) + ")");
        } catch (RuntimeException e) {
            String why = UpstreamErrors.reason("decision-service", e);
            return new Post(false, false, 0, null, why, "FAILED(502 decision-service " + clean(why) + ")");
        }
    }

    private static String upstream(LifecycleOutboxRow r) {
        return WORKFLOW.equals(r.getTarget()) ? "workflow-service" : "decision-service";
    }

    /** SYSTEM stamp on the Application trail; joins the caller's (short) transaction. */
    private void stamp(LifecycleOutboxRow r, String event, String summary, Post p) {
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("target", upstream(r));
        d.put("act", r.getAct());
        d.put("httpStatus", p.httpStatus());
        d.put("message", p.message());
        d.put("outboxId", r.getId());
        d.put("outboxStatus", r.getStatus());
        d.put("attempts", r.getAttempts());
        if (p.outcome() != null) d.put("outcome", p.outcome());
        audit.engine(event, "Application", r.getApplicationRef(), summary, d);
    }

    private static String trim(String s) {
        if (s == null) return null;
        return s.length() > 1000 ? s.substring(0, 1000) : s;
    }

    static String clean(String s) {
        String m = s == null ? "" : WorkflowClient.printableAscii(s.replaceAll("[\\r\\n;]+", " ").strip());
        return m.length() > 160 ? m.substring(0, 160) + "..." : m;
    }

    // ================================================================== the sweep

    /** The scheduled retry sweep (default every 30 s). */
    @Scheduled(fixedDelayString = "${helix.origination.lifecycle-outbox.sweep-interval-ms:30000}",
            initialDelayString = "${helix.origination.lifecycle-outbox.sweep-interval-ms:30000}")
    public void scheduledSweep() {
        try {
            Map<String, Object> r = sweep();
            if (((Number) r.get("attempted")).intValue() > 0) log.info("lifecycle outbox sweep: {}", r);
        } catch (RuntimeException e) {
            log.warn("lifecycle outbox sweep failed ({})", e.getMessage());
        }
    }

    /** Retries every DUE PENDING row once. One sweep at a time; never inside a transaction. */
    public Map<String, Object> sweep() {
        if (TransactionSynchronizationManager.isActualTransactionActive()) {
            throw new IllegalStateException("the lifecycle outbox sweep posts outside any transaction");
        }
        try (com.helix.common.db.ClusterLock.Held held = sweepMutex()) {
            Instant now = Instant.now();
            List<Long> due = tx.execute(s -> rows.findByStatusAndNextAttemptAtLessThanEqualOrderByIdAsc("PENDING", now)
                    .stream().map(LifecycleOutboxRow::getId).toList());
            Map<String, Integer> by = new LinkedHashMap<>();
            for (String k : List.of("DELIVERED", "REFUSED", "FAILED", "PENDING")) by.put(k, 0);
            List<Long> attempted = new ArrayList<>();
            for (Long id : due == null ? List.<Long>of() : due) {
                Attempt a = attempt(id, false);
                if (a == null) continue;
                attempted.add(id);
                by.merge(a.status(), 1, Integer::sum);
            }
            Map<String, Object> out = new LinkedHashMap<>();
            out.put("attempted", attempted.size());
            out.put("ids", attempted);
            out.putAll(by);
            out.put("sweptAt", now.toString());
            return out;
        }
    }

    // ================================================================== the read

    public List<Map<String, Object>> list(String ref, String status) {
        List<LifecycleOutboxRow> all = tx.execute(s -> ref == null || ref.isBlank()
                ? rows.findAllByOrderByIdAsc() : rows.findByApplicationRefOrderByIdAsc(ref.strip()));
        List<Map<String, Object>> out = new ArrayList<>();
        for (LifecycleOutboxRow r : all == null ? List.<LifecycleOutboxRow>of() : all) {
            if (status != null && !status.isBlank() && !status.strip().equalsIgnoreCase(r.getStatus())) continue;
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", r.getId());
            m.put("applicationRef", r.getApplicationRef());
            m.put("target", r.getTarget());
            m.put("act", r.getAct());
            m.put("evidenceRef", r.getEvidenceRef());
            m.put("status", r.getStatus());
            m.put("attempts", r.getAttempts());
            m.put("nextAttemptAt", r.getNextAttemptAt());
            m.put("lastAttemptAt", r.getLastAttemptAt());
            m.put("lastHttpStatus", r.getLastHttpStatus());
            m.put("lastError", r.getLastError());
            m.put("outcome", r.getOutcome());
            m.put("createdAt", r.getCreatedAt());
            m.put("deliveredAt", r.getDeliveredAt());
            out.add(m);
        }
        return out;
    }
}
