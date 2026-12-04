package com.helix.common.notify;

import com.helix.common.query.QueryService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Configuration;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

/**
 * Recurring notification sweep, automatically present in every service that includes
 * helix-common (disable with {@code helix.notify.sweep-enabled=false}). Jobs, each in
 * its own short transaction (SQLite pool=1 — mirror of the workflow SLA sweep pattern):
 * (a) dispatch SCHEDULED rows whose {@code scheduledFor} has arrived, (b) enqueue
 * auto-reminder rows for reminder-eligible notifications, and (c) release SCHEDULED
 * query/RFI threads whose {@code scheduleAt} has arrived (reusing this one platform sweep
 * rather than adding a competing scheduler for the query lane). Every job is wrapped in
 * try/catch — a sweep failure must never break the app or the scheduler.
 *
 * <p>{@code POST /api/notifications/sweep} triggers the same jobs deterministically for
 * tests/ops without waiting on the timer (and works even when this bean is disabled).</p>
 */
@Component
@ConditionalOnProperty(name = "helix.notify.sweep-enabled", havingValue = "true", matchIfMissing = true)
public class NotificationSweeper {

    private static final Logger log = LoggerFactory.getLogger(NotificationSweeper.class);

    private final NotificationService notifications;
    private final ObjectProvider<QueryService> queries;

    public NotificationSweeper(NotificationService notifications, ObjectProvider<QueryService> queries) {
        this.notifications = notifications;
        this.queries = queries;
    }

    /**
     * G1: with two instances of a service on PostgreSQL, ONE sweeps per tick (a session advisory lock, released if
     * the holder dies) — the other skips that tick, so a due row is dispatched once and a reminder is created once.
     * On SQLite (one instance by construction) it is an in-JVM try-lock around a sweep that never overlapped itself.
     */
    private com.helix.common.db.ClusterLock clusterLock;
    private String lockName = "notification-sweep";

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    void setClusterLock(com.helix.common.db.ClusterLock clusterLock,
                        @org.springframework.beans.factory.annotation.Value("${spring.application.name:service}") String app) {
        this.clusterLock = clusterLock;
        this.lockName = app + ".notification-sweep";
    }

    @Scheduled(fixedDelayString = "${helix.notify.sweep-interval-ms:60000}",
            initialDelayString = "${helix.notify.sweep-initial-delay-ms:30000}")
    public void sweep() {
        if (clusterLock == null) {
            sweepOnce();
            return;
        }
        clusterLock.runIfFree(lockName, this::sweepOnce);
    }

    private void sweepOnce() {
        try {
            int dispatched = notifications.dispatchDueScheduled();
            if (dispatched > 0) log.info("notification sweep dispatched {} scheduled row(s)", dispatched);
        } catch (Exception e) {
            log.warn("notification schedule sweep failed ({})", e.getMessage());
        }
        try {
            int reminders = notifications.sweepReminders();
            if (reminders > 0) log.info("notification sweep created {} reminder(s)", reminders);
        } catch (Exception e) {
            log.warn("notification reminder sweep failed ({})", e.getMessage());
        }
        try {
            QueryService q = queries.getIfAvailable();
            if (q != null) {
                int released = q.dispatchDueScheduled();
                if (released > 0) log.info("notification sweep released {} scheduled query thread(s)", released);
            }
        } catch (Exception e) {
            log.warn("scheduled-query release sweep failed ({})", e.getMessage());
        }
    }

    /**
     * Turns the {@code @Scheduled} method on in services that don't already enable
     * scheduling themselves (workflow-service does; duplicate enablement is harmless).
     */
    @Configuration(proxyBeanMethods = false)
    @EnableScheduling
    @ConditionalOnProperty(name = "helix.notify.sweep-enabled", havingValue = "true", matchIfMissing = true)
    static class SchedulingEnabler {
    }
}
