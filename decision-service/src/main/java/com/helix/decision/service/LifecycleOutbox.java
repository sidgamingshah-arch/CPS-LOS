package com.helix.decision.service;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.common.workflow.WorkflowClient;
import com.helix.common.workflow.WorkflowClient.EvidenceOutcome;
import com.helix.decision.client.ApplicationLifecycleClient;
import com.helix.decision.client.ApplicationLifecycleClient.LifecycleOutcome;
import com.helix.decision.entity.LifecycleOutboxRow;
import com.helix.decision.repo.LifecycleOutboxRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.Executor;

/**
 * The transactional OUTBOX of decision-service's lifecycle emitters (LIFECYCLE-PLAN §12.2). A route / decide / CAD
 * completion / limit release writes one row per downstream post IN ITS OWN TRANSACTION ({@link #ORIGINATION}:
 * origination's {@code /lifecycle} event, route and decide only; {@link #WORKFLOW}: workflow's evidence), so a crash
 * or a failed post between the commit and the post loses nothing.
 *
 * <ul>
 *   <li>After commit {@link LifecycleNotifier} delivers the act's rows at once, the two posts CONCURRENTLY (the
 *       origination post on a virtual thread, the evidence post on the request thread), with the same
 *       {@code X-Helix-Lifecycle} tokens and order as before ({@code application=} then {@code workflow=}); a final
 *       {@code ; outbox=<n> pending} segment is appended only when something is left pending.
 *       {@code helix.decision.lifecycle-outbox.immediate=false} is a TEST switch that leaves the rows for the sweep
 *       (the crash between commit and post).</li>
 *   <li>A scheduled sweep ({@code sweep-interval-ms}, default 30 s) retries due PENDING rows with bounded exponential
 *       backoff. Every row is CLAIMED in a short transaction (its attempt start recorded, its next attempt pushed past
 *       the post's bounded worst case), POSTED with no transaction open (the pool holds one SQLite connection, and
 *       both receivers call back into this service), and MARKED in another short transaction.</li>
 *   <li>A 4xx is PERMANENT: REFUSED, never retried. A 5xx / timeout / refused connection stays PENDING until the
 *       maximum attempts ({@code max-attempts}, default 20), then FAILED. The first failure of a row is stamped
 *       {@code LIFECYCLE_SYNC_FAILED} (the emitters' contract); a sweep's refusal {@code LIFECYCLE_SYNC_REFUSED}; a
 *       late success {@code LIFECYCLE_SYNC_DELIVERED} (with its attempts). Every stamp is SYSTEM.</li>
 *   <li>FAIL-SOFT after the commit: the act has committed, so a DB failure reading, claiming or marking a row is
 *       logged and reported as pending on the header, never a 500. The row stays for the sweep, and both receivers
 *       are idempotent (origination NO_CHANGE / REBASED, workflow ALREADY_EVIDENCED).</li>
 * </ul>
 */
@Service
@EnableScheduling
public class LifecycleOutbox {

    private static final Logger log = LoggerFactory.getLogger(LifecycleOutbox.class);

    public static final String ORIGINATION = "ORIGINATION_LIFECYCLE";
    public static final String WORKFLOW = "WORKFLOW_EVIDENCE";
    static final String SYNC_FAILED = "LIFECYCLE_SYNC_FAILED";
    static final String SYNC_REFUSED = "LIFECYCLE_SYNC_REFUSED";
    /** A DECIDED post origination refused because the application is WITHDRAWN: the cross-service race. */
    static final String DECIDED_ON_WITHDRAWN = "DECISION_ON_WITHDRAWN_APPLICATION";
    static final String SYNC_DELIVERED = "LIFECYCLE_SYNC_DELIVERED";
    static final String SWEPT = "LIFECYCLE_OUTBOX_SWEPT";

    private final LifecycleOutboxRepository rows;
    private final AuditService audit;
    private final TransactionTemplate tx;
    private final ApplicationLifecycleClient origination;
    private final ObjectProvider<WorkflowClient> workflow;
    private final com.helix.common.rbac.ActorDirectory roles;
    private final boolean enabled;
    private final boolean immediate;
    private final int maxAttempts;
    private final long backoffBaseMs;
    private final long backoffMaxMs;
    /** How long a claimed row is held back from another attempt: the longer post's connect + read, plus margin. */
    private final long leaseMs;
    /**
     * How long a FRESH row is held back from the sweep: the mirror call the controller makes between the commit and
     * the immediate attempt (connect + read), plus {@link #leaseMs}.
     */
    private final long firstAttemptGuardMs;
    private final Set<String> sweepRoles;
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

    /** Theme J: the act's lifecycle notices, recorded beside its outbox rows in the same transaction. */
    private LifecycleNotices notices;

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    void setNotices(LifecycleNotices notices) {
        this.notices = notices;
    }

    /**
     * Records the act's notice. A failure to BUILD it (its vars from the decision row) never fails the act: it is
     * stamped {@code LIFECYCLE_NOTICE_NOT_BUILT} on the deal's trail, in the act's transaction, so the missing notice
     * is visible and can be raised by hand — never only a log line. A persistence failure is a DataAccessException
     * and is NOT caught here: like the outbox row itself, it fails the act rather than leaving it rollback-only.
     */
    private void notice(String ref, String what, Runnable r) {
        if (notices == null) return;
        try {
            r.run();
        } catch (IllegalStateException | IllegalArgumentException | NullPointerException e) {
            log.warn("lifecycle notice {} for {} could not be built ({}) — the act stands", what, ref, e.getMessage());
            audit.engine("LIFECYCLE_NOTICE_NOT_BUILT", "Application", ref,
                    "The %s notice for %s could not be built: %s".formatted(what, ref, e.getMessage()),
                    Map.of("notice", what, "error", String.valueOf(e.getMessage())));
        }
    }

    private com.helix.common.db.ClusterLock.Held sweepMutex() {
        try {
            com.helix.common.db.ClusterLock.Held h = clusterLock.acquire("decision.lifecycle-outbox.sweep",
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
        if (keyedLock != null) keyedLock.lock("decision.lifecycle-outbox.row", id);
    }


    public LifecycleOutbox(LifecycleOutboxRepository rows, AuditService audit, PlatformTransactionManager txm,
                           ApplicationLifecycleClient origination, ObjectProvider<WorkflowClient> workflow,
                           com.helix.common.rbac.ActorDirectory roles,
                           @Value("${helix.decision.lifecycle-sync.enabled:true}") boolean enabled,
                           @Value("${helix.decision.lifecycle-outbox.immediate:true}") boolean immediate,
                           @Value("${helix.decision.lifecycle-outbox.max-attempts:20}") int maxAttempts,
                           @Value("${helix.decision.lifecycle-outbox.backoff-base-ms:5000}") long backoffBaseMs,
                           @Value("${helix.decision.lifecycle-outbox.backoff-max-ms:600000}") long backoffMaxMs,
                           @Value("${helix.decision.lifecycle-outbox.in-flight-lease-ms:-1}") long leaseMs,
                           @Value("${helix.decision.lifecycle-outbox.first-attempt-guard-ms:-1}") long firstAttemptGuardMs,
                           @Value("${helix.decision.lifecycle-outbox.sweep-roles:CREDIT_OPS}") String sweepRoles,
                           @Value("${helix.decision.lifecycle-sync.origination-connect-timeout-ms:3000}") long origConnectMs,
                           @Value("${helix.decision.lifecycle-sync.origination-read-timeout-ms:10000}") long origReadMs,
                           @Value("${helix.workflow-service.connect-timeout-ms:3000}") long wfConnectMs,
                           @Value("${helix.workflow-service.read-timeout-ms:10000}") long wfReadMs,
                           @Value("${helix.workflow-service.evidence-read-timeout-ms:20000}") long wfEvidenceReadMs) {
        this.rows = rows;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
        this.origination = origination;
        this.workflow = workflow;
        this.roles = roles;
        this.enabled = enabled;
        this.immediate = immediate;
        this.maxAttempts = Math.max(1, maxAttempts);
        this.backoffBaseMs = Math.max(1, backoffBaseMs);
        this.backoffMaxMs = Math.max(this.backoffBaseMs, backoffMaxMs);
        // The LONGER of the two posts' bounded worst cases (connect + read of each), plus margin.
        long longerPost = Math.max(Math.max(0, origConnectMs) + Math.max(0, origReadMs),
                Math.max(0, wfConnectMs) + Math.max(0, wfEvidenceReadMs));
        this.leaseMs = leaseMs >= 0 ? leaseMs : longerPost + 2000L;
        // Between the commit and the immediate attempt the controller makes ONE queue-mirror call (TaskClient: the
        // shared connect + read bounds); the immediate attempt then claims the row itself.
        long mirror = Math.max(0, wfConnectMs) + Math.max(0, wfReadMs);
        this.firstAttemptGuardMs = firstAttemptGuardMs >= 0 ? firstAttemptGuardMs : mirror + this.leaseMs;
        Set<String> r = new LinkedHashSet<>();
        for (String s : (sweepRoles == null ? "" : sweepRoles).split(",")) {
            if (!s.isBlank()) r.add(s.strip().toUpperCase(Locale.ROOT));
        }
        this.sweepRoles = Set.copyOf(r);
    }

    // ================================================================== enqueue (inside the act's transaction)

    /** A route committed: ROUTED to origination, CREDIT_DECISION_ROUTED to workflow. Joins the act's transaction. */
    public void enqueueRouted(com.helix.decision.entity.CreditDecision d) {
        if (d == null || d.getId() == null || !"PENDING_APPROVAL".equals(d.getStatus())) return;
        enqueue(d.getApplicationReference(), "ROUTED", d.getId(), "CREDIT_DECISION_ROUTED", "decision:" + d.getId());
        notice(d.getApplicationReference(), "LIFECYCLE_ROUTED", () -> notices.routed(d));
    }

    /** A decide committed DECIDED: DECIDED to origination, CREDIT_DECISION_DECIDED to workflow. */
    public void enqueueDecided(com.helix.decision.entity.CreditDecision d) {
        if (d == null || d.getId() == null || !"DECIDED".equals(d.getStatus())) return;
        enqueue(d.getApplicationReference(), "DECIDED", d.getId(), "CREDIT_DECISION_DECIDED", "decision:" + d.getId());
        notice(d.getApplicationReference(), "LIFECYCLE_DECIDED", () -> notices.decided(d));
    }

    /**
     * BDB H.4: a person's override / appeal of an AUTOMATED decline committed — workflow evidence only
     * ({@code AUTO_DECISION_REVERSED}, {@code reversal:<id>}: the engine reopens the lifecycle that decline ended). The
     * application's status is not told: it follows the human decision of record, through its own ROUTED / DECIDED rows.
     */
    public void enqueueReversal(Long reversalId, String applicationRef) {
        if (reversalId == null || applicationRef == null || applicationRef.isBlank()) return;
        enqueue(applicationRef, null, null, "AUTO_DECISION_REVERSED", "reversal:" + reversalId);
    }

    /** A reversal's route was refused after its evidence was written: workflow evidence only (the decline stands). */
    public void enqueueReversalFailed(Long reversalId, String applicationRef) {
        if (reversalId == null || applicationRef == null || applicationRef.isBlank()) return;
        enqueue(applicationRef, null, null, REVERSAL_FAILED_ACT, "reversal:" + reversalId);
    }

    /** The workflow act that returns a lifecycle a failed override / appeal had reopened to DECLINED. */
    public static final String REVERSAL_FAILED_ACT = "AUTO_DECISION_REVERSAL_FAILED";

    /**
     * BDB H.4: the WORKFLOW rows of one act of one application that are still PENDING — evidence posts that may yet
     * land in workflow-service. A short read-only transaction; never inside the caller's.
     */
    public List<LifecycleOutboxRow> pendingWorkflowRows(String ref, String act) {
        if (ref == null || ref.isBlank() || act == null) return List.of();
        List<LifecycleOutboxRow> all = tx.execute(s -> rows.findByApplicationRefOrderByIdAsc(ref));
        List<LifecycleOutboxRow> out = new ArrayList<>();
        for (LifecycleOutboxRow r : all == null ? List.<LifecycleOutboxRow>of() : all) {
            if (WORKFLOW.equals(r.getTarget()) && act.equals(r.getAct()) && "PENDING".equals(r.getStatus())) out.add(r);
        }
        return out;
    }

    /**
     * Whether a direct attempt ({@link #deliverPendingNow}) may claim this PENDING row now: it was never attempted, or
     * it is DUE (its backoff passed, or the lease of an attempt that never marked it expired). A row an attempt holds
     * (claimed, lease running) or one waiting out its backoff is not.
     */
    public static boolean claimableNow(LifecycleOutboxRow r, Instant at) {
        return r != null && "PENDING".equals(r.getStatus())
                && (r.getLastAttemptAt() == null || r.getNextAttemptAt() == null || !r.getNextAttemptAt().isAfter(at));
    }

    /**
     * BDB H.4: one attempt at a PENDING row now, for a caller that serialises the row's immediate deliveries itself (an
     * override / appeal under the credit-route lock, which every REVERSAL_FAILED delivery of the deal is made under). The
     * claim is the sweep's own — under the row's act and row locks, only a row {@link #claimableNow} — so it never posts
     * beside an attempt in flight, and the answer is marked exactly as the sweep marks it. Returns the row's status
     * afterwards (PENDING when it was not claimable, could not be claimed, or is still to be delivered). Never inside a
     * transaction; never throws for the post.
     */
    public String deliverPendingNow(LifecycleOutboxRow row) {
        if (!enabled || row == null || row.getId() == null) return null;
        if (TransactionSynchronizationManager.isActualTransactionActive()) {
            throw new IllegalStateException("an outbox row is posted outside any transaction");
        }
        Long id = row.getId();
        Instant at = Instant.now();
        LifecycleOutboxRow claimed;
        try {
            claimed = tx.execute(s -> {
                if (keyedLock != null) {
                    keyedLock.lock("decision.lifecycle-outbox.act", row.getApplicationRef() + "|" + row.getAct() + "|"
                            + row.getEvidenceRef());
                }
                lockRow(id);
                LifecycleOutboxRow cur = rows.findById(id).orElse(null);
                return claimableNow(cur, at) ? claim(cur, at) : null;
            });
        } catch (RuntimeException e) {
            log.warn("lifecycle outbox #{} could not be claimed for a direct attempt ({}) — the sweep retries it", id,
                    e.getMessage());
            return "PENDING";
        }
        if (claimed == null) {
            LifecycleOutboxRow cur = tx.execute(s -> rows.findById(id).orElse(null));
            return cur == null ? "GONE" : cur.getStatus();
        }
        return mark(claimed, post(claimed), claimed.getAttempts() > 0).status();
    }

    /** A CAD completion / limit release committed: workflow evidence only (the status graph has no CAD state). */
    public void enqueueCad(Long caseId, String applicationRef, String act) {
        if (caseId == null || applicationRef == null || applicationRef.isBlank()) return;
        enqueue(applicationRef, null, null, act, "cad:" + caseId);
    }

    private void enqueue(String ref, String event, Long decisionId, String act, String evidenceRef) {
        if (!enabled || ref == null || ref.isBlank()) return;
        if (!TransactionSynchronizationManager.isActualTransactionActive()) {
            throw new IllegalStateException("the lifecycle outbox is written inside the act's own transaction");
        }
        Instant now = Instant.now();
        // An immediate delivery follows the commit, so the sweep is held off past its bounded worst case (it does not
        // race the first attempt); with immediate=false (the crash switch) the row is due at once.
        Instant due = immediate ? now.plusMillis(firstAttemptGuardMs) : now;
        if (event != null) {
            rows.save(row(ref, ORIGINATION, act, event, decisionId, evidenceRef, now, due));
        }
        if (workflow.getIfAvailable() != null) {
            rows.save(row(ref, WORKFLOW, act, null, decisionId, evidenceRef, now, due));
        }
    }

    private static LifecycleOutboxRow row(String ref, String target, String act, String event, Long decisionId,
                                          String evidenceRef, Instant now, Instant due) {
        LifecycleOutboxRow r = new LifecycleOutboxRow();
        r.setApplicationRef(ref);
        r.setTarget(target);
        r.setAct(act);
        r.setEvent(event);
        r.setDecisionId(decisionId);
        r.setEvidenceRef(evidenceRef);
        r.setStatus("PENDING");
        r.setAttempts(0);
        r.setCreatedAt(now);
        r.setNextAttemptAt(due);
        return r;
    }

    // ================================================================== the post-commit delivery

    /**
     * After the act's commit, outside any transaction: the first delivery of the act's rows (unless the immediate
     * switch is off). Returns the {@code X-Helix-Lifecycle} value — {@code application=<token>; workflow=<token>}
     * exactly as before ({@code application=} only for an act origination is told about), plus
     * {@code ; outbox=<n> pending} when something is left pending. Never throws.
     */
    /** Whether workflow-service is configured — i.e. whether {@link #enqueue} writes a WORKFLOW row at all. */
    boolean workflowConfigured() {
        return workflow.getIfAvailable() != null;
    }

    String deliverAct(String ref, String act, String evidenceRef, boolean toOrigination) {
        if (!enabled || ref == null || ref.isBlank()) return null;
        if (TransactionSynchronizationManager.isActualTransactionActive()) {
            log.warn("lifecycle sync for {} {} deferred to the outbox sweep: called inside a DB transaction (a wiring"
                    + " bug); the single SQLite connection would be held across the posts", ref, act);
            return null;
        }
        boolean wfConfigured = workflow.getIfAvailable() != null;
        Instant claimAt = Instant.now();
        Claimed claimed;
        try {
            claimed = tx.execute(s -> claimAct(ref, act, evidenceRef, claimAt));
        } catch (RuntimeException e) {
            // FAIL-SOFT: the act has committed and its rows with it; the sweep delivers them.
            log.warn("lifecycle outbox rows of {} {} {} could not be read ({}) — left for the sweep", ref, act,
                    evidenceRef, e.getMessage());
            String why = "PENDING(outbox not read: " + clean(e.getMessage()) + ")";
            List<String> parts = new ArrayList<>();
            int pending = 0;
            if (toOrigination) {
                parts.add("application=" + why);
                pending++;
            }
            if (wfConfigured) {
                parts.add("workflow=" + why);
                pending++;
            } else {
                parts.add("workflow=NOT_CONFIGURED");
            }
            return String.join("; ", parts) + "; outbox=" + pending + " pending";
        }
        if (claimed == null) claimed = new Claimed(null, null, List.of());

        // The two posts are INDEPENDENT and each is bounded, so they run CONCURRENTLY: with every upstream hung the
        // wait is the larger bound, not the sum. Nothing here holds a DB connection (checked above).
        LifecycleOutboxRow o = claimed.origination();
        LifecycleOutboxRow w = claimed.workflow();
        CompletableFuture<Post> oPost = o == null ? null
                : CompletableFuture.supplyAsync(() -> post(o), ORIGINATION_POSTER);
        Post wPost = w == null ? null : post(w);
        Post oDone = oPost == null ? null : await(oPost);

        // Marked and stamped in a FIXED order, application= before workflow=, whichever answered first.
        List<String> parts = new ArrayList<>();
        int pending = 0;
        String oToken = null;
        if (o != null) {
            Mark m = mark(o, oDone, false);
            oToken = oDone.token();
            if (m.pending()) pending++;
        }
        String wToken = null;
        if (w != null) {
            Mark m = mark(w, wPost, false);
            wToken = wPost.token();
            if (m.pending()) pending++;
        }
        // Rows of this act the immediate attempt did not claim (the sweep's, or immediate=false): their state.
        for (LifecycleOutboxRow r : claimed.others()) {
            String t = stateToken(r);
            if (ORIGINATION.equals(r.getTarget()) && oToken == null) oToken = t;
            if (WORKFLOW.equals(r.getTarget()) && wToken == null) wToken = t;
            if ("PENDING".equals(r.getStatus())) pending++;
        }
        if (toOrigination) {
            parts.add("application=" + (oToken == null ? "NOT_RECORDED" : oToken));
        }
        if (!wfConfigured) {
            parts.add("workflow=NOT_CONFIGURED");
        } else {
            parts.add("workflow=" + (wToken == null ? "NOT_RECORDED" : wToken));
        }
        if (oToken == null && toOrigination || wToken == null && wfConfigured) {
            log.warn("lifecycle outbox holds no row of {} {} {} for every target — nothing was delivered", ref, act,
                    evidenceRef);
        }
        String out = String.join("; ", parts);
        return pending > 0 ? out + "; outbox=" + pending + " pending" : out;
    }

    /** The act's rows: the ones the immediate attempt claims (one per target), and the rest. */
    private record Claimed(LifecycleOutboxRow origination, LifecycleOutboxRow workflow,
                           List<LifecycleOutboxRow> others) {
    }

    /**
     * Inside a short transaction: the act's rows, and — immediate on — the claim of each target's newest unclaimed
     * PENDING row (its attempt start recorded, its next attempt pushed past the post's bounded worst case).
     */
    private Claimed claimAct(String ref, String act, String evidenceRef, Instant now) {
        if (keyedLock != null) keyedLock.lock("decision.lifecycle-outbox.act", ref + "|" + act + "|" + evidenceRef);
        List<LifecycleOutboxRow> all = rows.findByApplicationRefAndActAndEvidenceRefOrderByIdAsc(ref, act, evidenceRef);
        LifecycleOutboxRow o = null;
        LifecycleOutboxRow w = null;
        if (immediate) {
            for (LifecycleOutboxRow r : all) {
                if (!"PENDING".equals(r.getStatus()) || r.getLastAttemptAt() != null) continue;
                if (ORIGINATION.equals(r.getTarget())) o = r;
                else if (WORKFLOW.equals(r.getTarget())) w = r;
            }
        }
        List<LifecycleOutboxRow> others = new ArrayList<>();
        for (LifecycleOutboxRow r : all) {
            if (r != o && r != w) others.add(r);
        }
        // Newest first, so a token for a target comes from its latest row.
        java.util.Collections.reverse(others);
        if (o != null) o = claim(o, now);
        if (w != null) w = claim(w, now);
        return new Claimed(o, w, others);
    }

    private LifecycleOutboxRow claim(LifecycleOutboxRow r, Instant now) {
        r.setLastAttemptAt(now);
        r.setNextAttemptAt(now.plusMillis(leaseMs));
        return rows.save(r);
    }

    private static String stateToken(LifecycleOutboxRow r) {
        return ("PENDING".equals(r.getStatus()) ? "QUEUED" : r.getStatus()) + "(outbox #" + r.getId() + ")";
    }

    /** Runs the origination post off the request thread: a virtual thread per post, nothing to size or drain. */
    private static final Executor ORIGINATION_POSTER =
            task -> Thread.ofVirtual().name("lifecycle-outbox-origination").start(task);

    private static Post await(CompletableFuture<Post> f) {
        try {
            return f.get();
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return Post.failed("origination-service post was interrupted before it answered");
        } catch (java.util.concurrent.ExecutionException e) {
            Throwable c = e.getCause() == null ? e : e.getCause();
            return Post.failed("origination-service " + c.getMessage());
        }
    }

    // ================================================================== one post (never inside a transaction)

    /** One post's answer: delivered / refused (4xx) / failed (anything else), with its header token. */
    record Post(boolean delivered, boolean refused, int httpStatus, String outcome, String message, String token) {
        static Post failed(String message) {
            String m = clean(message);
            return new Post(false, false, 0, null, message, "FAILED(502" + (m.isEmpty() ? "" : " " + m) + ")");
        }
    }

    private Post post(LifecycleOutboxRow r) {
        if (TransactionSynchronizationManager.isActualTransactionActive()) {
            // Never across the single SQLite connection: both receivers call back into this service.
            return Post.failed(upstream(r) + " was not called: the post was attempted inside a DB transaction");
        }
        if (ORIGINATION.equals(r.getTarget())) {
            LifecycleOutcome a;
            try {
                a = origination.post(r.getApplicationRef(), r.getEvent(), r.getDecisionId());
            } catch (RuntimeException e) {
                a = new LifecycleOutcome(false, 0, null, null, null, "origination-service " + e.getMessage());
            }
            String outcome = a.delivered() ? (a.outcome() == null ? "OK" : a.outcome()) + (a.to() == null ? "" : ":" + a.to())
                    : null;
            return new Post(a.delivered(), a.refused(), a.httpStatus(), outcome, a.message(), a.headerValue());
        }
        WorkflowClient wf = workflow.getIfAvailable();
        if (wf == null) {
            return new Post(false, false, 0, null, "the workflow client is not configured", "NOT_CONFIGURED");
        }
        EvidenceOutcome ev;
        try {
            ev = wf.evidence(r.getApplicationRef(), r.getAct(), r.getEvidenceRef(),
                    ApplicationLifecycleClient.SERVICE_PRINCIPAL);
        } catch (RuntimeException e) {
            ev = new EvidenceOutcome(false, 0, null, null, "workflow-service " + e.getMessage(), Map.of());
        }
        String token = LifecycleNotifier.workflowHeader(ev);
        return new Post(ev.delivered(), ev.refused(), ev.httpStatus(), ev.delivered() ? token : null, ev.message(),
                token);
    }

    // ================================================================== mark (short transaction)

    /** The row's state after a mark: {@code pending} when it is still to be delivered (or could not be marked). */
    record Mark(String status, boolean pending) {
    }

    /**
     * Records one attempt's answer in a short transaction (and stamps, in it). {@code late} is a sweep's attempt.
     * Fail-soft: a DB failure is logged and the row reads pending (it stays PENDING for the sweep).
     */
    private Mark mark(LifecycleOutboxRow claimed, Post p, boolean late) {
        Long id = claimed.getId();
        Instant now = Instant.now();
        LifecycleOutboxRow after;
        try {
            after = tx.execute(s -> {
                lockRow(id);
                LifecycleOutboxRow cur = rows.findById(id).orElse(null);
                if (cur == null || !"PENDING".equals(cur.getStatus())) return cur;   // another attempt settled it
                boolean firstEver = cur.getAttempts() == 0;
                cur.setAttempts(cur.getAttempts() + 1);
                cur.setLastHttpStatus(p.httpStatus());
                if (p.delivered()) {
                    cur.setStatus("DELIVERED");
                    cur.setDeliveredAt(now);
                    cur.setOutcome(trim(p.outcome(), 200));
                    cur.setLastError(null);
                    cur.setNextAttemptAt(null);
                    if (late) {
                        stamp(cur, SYNC_DELIVERED, "Lifecycle sync to %s delivered late for %s (%s) after %d attempt(s)"
                                .formatted(upstream(cur), cur.getAct(), cur.getEvidenceRef(), cur.getAttempts()), p);
                    }
                } else if (p.refused()) {
                    cur.setStatus("REFUSED");
                    cur.setLastError(trim(p.message(), 1000));
                    cur.setNextAttemptAt(null);
                    // The first attempt keeps the emitters' contract (LIFECYCLE_SYNC_FAILED) AND states the outbox
                    // outcome (LIFECYCLE_SYNC_REFUSED); a sweep's refusal is LIFECYCLE_SYNC_REFUSED. Either way the row
                    // is REFUSED for good and never retried.
                    String why = "Lifecycle sync to %s refused for %s (%s): %s"
                            .formatted(upstream(cur), cur.getAct(), cur.getEvidenceRef(), said(p));
                    if (!late) stamp(cur, SYNC_FAILED, why, p);
                    stamp(cur, SYNC_REFUSED, why, p);
                    if (decidedOnWithdrawn(cur, p)) {
                        // A withdrawal and a decide raced across the two services and BOTH committed: origination
                        // holds WITHDRAWN while this decision stands DECIDED. Named on the trail as what it is, not
                        // left as reconcile drift; CAD completion and limit release refuse a WITHDRAWN application.
                        stamp(cur, DECIDED_ON_WITHDRAWN, ("Credit decision #%s of %s was DECIDED, but origination"
                                + " holds the application WITHDRAWN: the withdrawal and the decision raced and both"
                                + " committed. The decision cannot take effect — CAD completion and limit release are"
                                + " refused on a withdrawn application. Review it: %s")
                                .formatted(cur.getDecisionId(), cur.getApplicationRef(), said(p)), p);
                    }
                } else {
                    cur.setLastError(trim(p.message(), 1000));
                    if (cur.getAttempts() >= maxAttempts) {
                        cur.setStatus("FAILED");
                        cur.setNextAttemptAt(null);
                        stamp(cur, SYNC_FAILED, "Lifecycle sync to %s failed for %s (%s) after %d attempt(s): %s"
                                .formatted(upstream(cur), cur.getAct(), cur.getEvidenceRef(), cur.getAttempts(),
                                        said(p)), p);
                    } else {
                        cur.setNextAttemptAt(now.plusMillis(backoff(cur.getAttempts())));
                        // The first failure of a row is loud (the emitters' contract); a retry that fails again is
                        // silent until the maximum, so a long outage leaves one line per row, not one per sweep.
                        if (firstEver) {
                            stamp(cur, SYNC_FAILED, "Lifecycle sync to %s failed for %s (%s): %s (queued for retry)"
                                    .formatted(upstream(cur), cur.getAct(), cur.getEvidenceRef(), said(p)), p);
                        }
                    }
                }
                return rows.save(cur);
            });
        } catch (RuntimeException e) {
            log.warn("lifecycle outbox #{} ({} {} -> {}) could not be marked after its post ({}): {} — it stays PENDING"
                    + " and the sweep re-delivers it (the receivers are idempotent)", id, claimed.getApplicationRef(),
                    claimed.getAct(), upstream(claimed), p.token(), e.getMessage());
            return new Mark("PENDING", true);
        }
        if (!p.delivered()) {
            log.warn("lifecycle sync to {} for {} {} {} failed (outbox #{} -> {}): {} {} — the act stands", upstream(claimed),
                    claimed.getApplicationRef(), claimed.getAct(), claimed.getEvidenceRef(), id,
                    after == null ? "gone" : after.getStatus(), p.httpStatus(), p.message());
        }
        String status = after == null ? "GONE" : after.getStatus();
        return new Mark(status, "PENDING".equals(status));
    }

    long backoff(int attempts) {
        long d = backoffBaseMs;
        for (int i = 1; i < attempts && d < backoffMaxMs; i++) d = d * 2;
        return Math.min(d, backoffMaxMs);
    }

    private static String said(Post p) {
        return p.message() == null || p.message().isBlank() ? "HTTP " + p.httpStatus() : p.message();
    }

    /** SYSTEM stamp on the Application trail; joins the caller's (short) transaction. */
    private void stamp(LifecycleOutboxRow r, String event, String summary, Post p) {
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("target", upstream(r));
        d.put("act", r.getAct());
        d.put("decisionId", r.getDecisionId());
        d.put("evidenceRef", r.getEvidenceRef());
        d.put("httpStatus", p.httpStatus() == 0 && !p.delivered() ? 502 : p.httpStatus());
        d.put("message", p.message());
        if (p.outcome() != null) d.put("outcome", p.outcome());
        d.put("outboxId", r.getId());
        d.put("outboxStatus", r.getStatus());
        d.put("attempts", r.getAttempts());
        audit.engine(event, "Application", r.getApplicationRef(), summary, d);
    }

    private static boolean decidedOnWithdrawn(LifecycleOutboxRow r, Post p) {
        return ORIGINATION.equals(r.getTarget()) && "CREDIT_DECISION_DECIDED".equals(r.getAct())
                && p.message() != null && p.message().contains("APPLICATION_WITHDRAWN");
    }

    private static String upstream(LifecycleOutboxRow r) {
        return ORIGINATION.equals(r.getTarget()) ? "origination-service" : "workflow-service";
    }

    private static String trim(String s, int max) {
        if (s == null) return null;
        return s.length() > max ? s.substring(0, max) : s;
    }

    static String clean(String s) {
        String m = s == null ? "" : WorkflowClient.printableAscii(s.replaceAll("[\\r\\n;()]+", " ").strip());
        return m.length() > 160 ? m.substring(0, 160) + "..." : m;
    }

    // ================================================================== the sweep

    /** The scheduled retry sweep (default every 30 s). */
    @Scheduled(fixedDelayString = "${helix.decision.lifecycle-outbox.sweep-interval-ms:30000}",
            initialDelayString = "${helix.decision.lifecycle-outbox.sweep-interval-ms:30000}")
    public void scheduledSweep() {
        if (!enabled) return;
        try {
            Map<String, Object> r = sweep();
            if (((Number) r.get("attempted")).intValue() > 0) log.info("lifecycle outbox sweep: {}", r);
        } catch (RuntimeException e) {
            log.warn("lifecycle outbox sweep failed ({})", e.getMessage());
        }
    }

    /**
     * Retries every DUE PENDING row once. One sweep at a time; never inside a transaction. A target that did not
     * answer at all (a timeout or a refused connection) is not posted to again in the same sweep: its remaining rows
     * stay due for the next one, so a hung receiver costs a sweep one bounded post, not one per row (the scheduler
     * thread is shared).
     */
    public Map<String, Object> sweep() {
        if (TransactionSynchronizationManager.isActualTransactionActive()) {
            throw new IllegalStateException("the lifecycle outbox sweep posts outside any transaction");
        }
        if (!enabled) {
            // The kill switch (helix.decision.lifecycle-sync.enabled=false) stops EVERY lifecycle post, the sweep's too.
            Map<String, Object> off = new LinkedHashMap<>();
            off.put("attempted", 0);
            off.put("note", "lifecycle sync is switched off (helix.decision.lifecycle-sync.enabled=false): nothing is posted");
            return off;
        }
        try (com.helix.common.db.ClusterLock.Held held = sweepMutex()) {
            Instant now = Instant.now();
            List<long[]> due = tx.execute(s -> rows.findByStatusAndNextAttemptAtLessThanEqualOrderByIdAsc("PENDING", now)
                    .stream().map(r -> new long[]{r.getId(), ORIGINATION.equals(r.getTarget()) ? 0 : 1}).toList());
            Map<String, Integer> by = new LinkedHashMap<>();
            for (String k : List.of("DELIVERED", "REFUSED", "FAILED", "PENDING")) by.put(k, 0);
            List<Long> attempted = new ArrayList<>();
            List<Long> deferred = new ArrayList<>();
            boolean[] unanswered = new boolean[2];
            for (long[] d : due == null ? List.<long[]>of() : due) {
                Long id = d[0];
                if (unanswered[(int) d[1]]) {
                    deferred.add(id);   // its receiver did not answer this sweep: left due for the next
                    continue;
                }
                LifecycleOutboxRow claimed;
                try {
                    Instant at = Instant.now();
                    claimed = tx.execute(s -> {
                        lockRow(id);
                        LifecycleOutboxRow cur = rows.findById(id).orElse(null);
                        if (cur == null || !"PENDING".equals(cur.getStatus()) || cur.getNextAttemptAt() == null
                                || cur.getNextAttemptAt().isAfter(at)) {
                            return null;   // settled or claimed since the due read
                        }
                        return claim(cur, at);
                    });
                } catch (RuntimeException e) {
                    log.warn("lifecycle outbox #{} could not be claimed ({}) — the next sweep retries it", id,
                            e.getMessage());
                    continue;
                }
                if (claimed == null) continue;
                Post p = post(claimed);
                Mark m = mark(claimed, p, true);
                attempted.add(id);
                by.merge(m.status(), 1, Integer::sum);
                if (!p.delivered() && p.httpStatus() == 0) unanswered[(int) d[1]] = true;
            }
            Map<String, Object> out = new LinkedHashMap<>();
            out.put("attempted", attempted.size());
            out.put("ids", attempted);
            out.putAll(by);
            out.put("deferred", deferred.size());
            out.put("sweptAt", now.toString());
            return out;
        }
    }

    /**
     * Sweep-now ({@code POST /api/decisions/lifecycle/outbox/sweep}): a SERVICE principal, or a named HUMAN operator
     * holding one of {@code helix.decision.lifecycle-outbox.sweep-roles} (default CREDIT_OPS). Fail CLOSED: an
     * unresolvable kind, an AI agent or a directory outage is 403. The operator is stamped on this service's trail
     * ({@value #SWEPT}: HUMAN for a person, SYSTEM naming the principal for a service) with the sweep's result.
     */
    public Map<String, Object> sweepNow(String rawActor) {
        String actor = rawActor == null ? "" : rawActor.strip();
        if (actor.isEmpty()) {
            throw ApiException.badRequest("X-Actor is required: an outbox sweep is recorded under the name that asked"
                    + " for it");
        }
        PrincipalKind kind = roles.principalKind(actor);   // fail-closed outage: 403
        if (kind != PrincipalKind.SERVICE) {
            if (kind != PrincipalKind.HUMAN) {
                throw ApiException.forbiddenAutonomy(("'%s' resolves as a %s principal: an outbox sweep is run by a"
                        + " SERVICE principal or a named operator").formatted(actor,
                        kind == null ? "unresolved" : kind));
            }
            Set<String> held = roles.rolesFor(actor);
            if (held == null || held.stream().noneMatch(sweepRoles::contains)) {
                throw ApiException.forbiddenAutonomy(("'%s' holds none of the roles an outbox sweep requires (%s)")
                        .formatted(actor, HumanText.list(new ArrayList<>(new TreeSet<>(sweepRoles)))));
            }
        }
        Map<String, Object> out = sweep();
        Map<String, Object> d = new LinkedHashMap<>(out);
        d.put("requestedBy", actor);
        d.put("requestedByKind", kind.name());
        String summary = "Lifecycle outbox sweep run now by %s (%s): %s attempted".formatted(actor, kind,
                out.get("attempted"));
        boolean stamped;
        try {
            tx.executeWithoutResult(s -> {
                if (kind == PrincipalKind.HUMAN) {
                    audit.human(actor, SWEPT, "LifecycleOutbox", "sweep", summary, d);
                } else {
                    audit.engine(SWEPT, "LifecycleOutbox", "sweep", summary, d);
                }
            });
            stamped = true;
        } catch (RuntimeException e) {
            log.warn("{} could not be stamped for {} ({})", SWEPT, actor, e.getMessage());
            stamped = false;
        }
        Map<String, Object> result = new LinkedHashMap<>(out);
        result.put("requestedBy", actor);
        result.put("requestedByKind", kind.name());
        result.put("operatorStamped", stamped);
        log.info("lifecycle outbox sweep-now by {} ({}): {}", actor, kind, out);
        return result;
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
            m.put("event", r.getEvent());
            m.put("decisionId", r.getDecisionId());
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
