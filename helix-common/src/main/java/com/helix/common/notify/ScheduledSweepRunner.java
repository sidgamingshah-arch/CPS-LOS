package com.helix.common.notify;

import com.helix.common.audit.AuditService;
import com.helix.common.db.ClusterLock;
import com.helix.common.web.ApiException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.function.Supplier;

/**
 * Theme J: one way for a service's scheduled sweep (MER, rating review, collateral monitoring) to run ONCE per tick
 * across instances. Each run goes through {@link ClusterLock#runIfFree} under {@code <app>.<sweep>} — exactly the
 * {@link NotificationSweeper} pattern — so with two instances on PostgreSQL one sweeps and the other skips the tick; on
 * SQLite (one instance) it is an in-JVM try-lock, so a run-now that overlaps the timer skips rather than doubles.
 *
 * <p>A run never throws into the scheduler: a failure is logged and stamped {@code SCHEDULED_SWEEP_FAILED} (SYSTEM),
 * the next tick tries again. A completed run is stamped {@code SCHEDULED_SWEEP_RAN} with its counters; a skipped tick
 * is counted in memory only (it did nothing). {@link #status()} reports each sweep's last outcome for this instance.</p>
 */
@Component
public class ScheduledSweepRunner {

    private static final Logger log = LoggerFactory.getLogger(ScheduledSweepRunner.class);

    private final ObjectProvider<ClusterLock> clusterLock;
    private final ObjectProvider<AuditService> audit;
    private final String app;
    private final Map<String, Map<String, Object>> last = new ConcurrentHashMap<>();
    private final Map<String, Integer> skipped = new ConcurrentHashMap<>();
    private final Map<String, Integer> ran = new ConcurrentHashMap<>();

    public ScheduledSweepRunner(ObjectProvider<ClusterLock> clusterLock, ObjectProvider<AuditService> audit,
                                @Value("${spring.application.name:service}") String app) {
        this.clusterLock = clusterLock;
        this.audit = audit;
        this.app = app;
    }

    /**
     * Runs {@code body} under the sweep's cluster lock. Returns the outcome: {@code ran} true with the body's counters,
     * or {@code ran} false ({@code SKIPPED_LOCK_HELD}) when another run holds the lock. {@code holdMs} keeps the lock
     * held after the body for that long — a test arm only, so a second concurrent call can be shown to skip.
     */
    public Map<String, Object> run(String sweep, String trigger, long holdMs, Supplier<Map<String, Object>> body) {
        String lockName = app + "." + sweep;
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("sweep", sweep);
        out.put("lock", lockName);
        out.put("trigger", trigger);
        Runnable task = () -> {
            Instant started = Instant.now();
            try {
                Map<String, Object> counters = body.get();
                out.put("outcome", "RAN");
                out.put("result", counters == null ? Map.of() : counters);
                stamp("SCHEDULED_SWEEP_RAN", sweep, "%s sweep ran (%s)".formatted(sweep, trigger),
                        Map.of("trigger", trigger, "lock", lockName));
            } catch (RuntimeException e) {
                out.put("outcome", "FAILED");
                out.put("error", String.valueOf(e.getMessage()));
                log.warn("{} sweep failed ({})", sweep, e.getMessage());
                stamp("SCHEDULED_SWEEP_FAILED", sweep, "%s sweep failed (%s): %s".formatted(sweep, trigger,
                        e.getMessage()), Map.of("trigger", trigger, "lock", lockName));
            }
            out.put("startedAt", started.toString());
            out.put("finishedAt", Instant.now().toString());
            if (holdMs > 0) {
                try {
                    Thread.sleep(Math.min(holdMs, 30_000L));
                } catch (InterruptedException ie) {
                    Thread.currentThread().interrupt();
                }
            }
        };
        ClusterLock lock = clusterLock.getIfAvailable();
        boolean didRun = lock == null ? runPlain(task) : lock.runIfFree(lockName, task);
        out.put("ran", didRun);
        if (!didRun) {
            out.put("outcome", "SKIPPED_LOCK_HELD");
            skipped.merge(sweep, 1, Integer::sum);
        } else {
            ran.merge(sweep, 1, Integer::sum);
            last.put(sweep, Map.copyOf(withoutNulls(out)));
        }
        return out;
    }

    private static boolean runPlain(Runnable task) {
        task.run();
        return true;
    }

    /** Per-sweep counters and last completed run on THIS instance. */
    public Map<String, Object> status() {
        Map<String, Object> out = new LinkedHashMap<>();
        for (String s : new java.util.TreeSet<>(union())) {
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("runs", ran.getOrDefault(s, 0));
            row.put("skippedTicks", skipped.getOrDefault(s, 0));
            row.put("last", last.get(s));
            out.put(s, row);
        }
        return out;
    }

    private java.util.Set<String> union() {
        java.util.Set<String> s = new java.util.HashSet<>(ran.keySet());
        s.addAll(skipped.keySet());
        return s;
    }

    private static Map<String, Object> withoutNulls(Map<String, Object> m) {
        Map<String, Object> o = new LinkedHashMap<>();
        m.forEach((k, v) -> { if (v != null) o.put(k, v); });
        return o;
    }

    private void stamp(String event, String sweep, String text, Map<String, Object> detail) {
        try {
            AuditService a = audit.getIfAvailable();
            if (a != null) a.engine(event, "ScheduledSweep", app + "." + sweep, text, detail);
        } catch (RuntimeException e) {
            log.warn("could not stamp {} for {} ({})", event, sweep, e.getMessage());
        }
    }

    /** Validates a run-now hold request (test arm only). */
    public static long holdMs(Long requested, boolean testArmsEnabled) {
        if (requested == null || requested <= 0) return 0;
        if (!testArmsEnabled) {
            throw ApiException.badRequest("holdMs is a test arm: set helix.notify.test-enqueue-enabled=true");
        }
        return requested;
    }
}
