package com.helix.common.db;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.CommandLineRunner;
import org.springframework.boot.context.event.ApplicationFailedEvent;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.time.Duration;

/**
 * Runs a service's startup runners (the seeders and backfills: config-service's rule-pack / master / user seeders,
 * counterparty-service's created-by backfill, ...) on ONE instance at a time (G1).
 *
 * <p>Every seeder is "insert unless present". On SQLite only one instance can own the file, so two never seed at once.
 * On PostgreSQL two instances of one service booting together would both read "absent" and both insert — a second
 * copy of every seeded rule pack and master. This takes the {@link ClusterLock} {@code <service>.startup} before the
 * first runner (highest precedence) and releases it when the application is ready (or failed) — both events run in the
 * main thread after the last runner — so the second instance seeds after the first has committed, and finds it all
 * present. On SQLite it is an uncontended in-JVM lock: nothing changes.</p>
 */
@Component
@Order(Ordered.HIGHEST_PRECEDENCE)
public class StartupSerialiser implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(StartupSerialiser.class);

    private final ClusterLock clusterLock;
    private final String name;
    private final long waitSeconds;
    private volatile ClusterLock.Held held;

    public StartupSerialiser(ClusterLock clusterLock,
                             @Value("${spring.application.name:service}") String app,
                             @Value("${helix.db.startup-lock-wait-seconds:600}") long waitSeconds) {
        this.clusterLock = clusterLock;
        this.name = app + ".startup";
        this.waitSeconds = waitSeconds;
    }

    @Override
    public void run(String... args) throws Exception {
        ClusterLock.Held h = clusterLock.acquire(name, Duration.ofSeconds(waitSeconds));
        if (h == null) {
            throw new IllegalStateException("another instance has held the startup lock '" + name + "' for over "
                    + waitSeconds + "s; this instance does not seed concurrently with it");
        }
        held = h;
    }

    @EventListener(ApplicationReadyEvent.class)
    @Order(Ordered.HIGHEST_PRECEDENCE)
    public void onReady() {
        release();
    }

    @EventListener(ApplicationFailedEvent.class)
    public void onFailed() {
        release();
    }

    private void release() {
        ClusterLock.Held h = held;
        held = null;
        if (h != null) {
            try {
                h.close();
            } catch (RuntimeException e) {
                log.warn("startup lock '{}' release failed ({}); the session's end releases it", name, e.getMessage());
            }
        }
    }
}
