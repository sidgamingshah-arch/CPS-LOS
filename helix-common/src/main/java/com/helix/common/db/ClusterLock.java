package com.helix.common.db;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;

import javax.sql.DataSource;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.Duration;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.locks.ReentrantLock;

/**
 * A named mutex that holds across every instance of a service (G1) — for critical sections that are NOT one
 * transaction (they call other services between their reads and their write) and for scheduled sweeps.
 *
 * <h3>Two layers</h3>
 * <ol>
 *   <li>an in-JVM fair {@link ReentrantLock} per name — exactly what the platform used before
 *       ({@code DecisionService.routeLock}, the outbox sweeps' {@code synchronized}); on SQLite this is the whole
 *       lock, so SQLite behaviour is unchanged;</li>
 *   <li>on PostgreSQL, additionally a SESSION-level advisory lock ({@code pg_advisory_lock}) on a connection held
 *       for the section's duration: a second INSTANCE of the service waits for it too. If the holding JVM dies, its
 *       connection drops and PostgreSQL releases the lock — a lease that expires with its holder, with no table and
 *       no clock to trust.</li>
 * </ol>
 *
 * <p>{@link #acquire} waits (bounded); {@link #runIfFree} is the scheduler's form: it runs the task only if no other
 * holder exists right now, else skips this tick — so a sweep runs on ONE instance at a time. SQLite never takes the
 * second connection (its pool is one connection: holding it here would deadlock the service).</p>
 */
@Component
public class ClusterLock {

    private static final Logger log = LoggerFactory.getLogger(ClusterLock.class);
    private static final long POLL_MIN_MS = 25;
    private static final long POLL_MAX_MS = 250;

    private final DatabaseVendor vendor;
    private final ObjectProvider<DataSource> dataSource;
    private final Map<String, ReentrantLock> local = new ConcurrentHashMap<>();
    private final Map<String, Connection> held = new ConcurrentHashMap<>();

    public ClusterLock(DatabaseVendor vendor, ObjectProvider<DataSource> dataSource) {
        this.vendor = vendor;
        this.dataSource = dataSource;
    }

    /** A held lock; close it (try-with-resources) in the thread that acquired it. */
    public interface Held extends AutoCloseable {
        @Override
        void close();
    }

    /**
     * Waits up to {@code wait} for {@code name}; null when it could not be had in time (nothing is held then).
     * Re-entrant in the holding thread.
     */
    public Held acquire(String name, Duration wait) throws InterruptedException {
        long deadline = System.nanoTime() + wait.toNanos();
        ReentrantLock jvm = local.computeIfAbsent(name, n -> new ReentrantLock(true));
        if (!jvm.tryLock(wait.toNanos(), TimeUnit.NANOSECONDS)) {
            return null;
        }
        if (jvm.getHoldCount() > 1 || !vendor.isPostgres()) {
            return () -> release(name, jvm);
        }
        try {
            Connection c = dataSource.getObject().getConnection();
            boolean got = false;
            try {
                long pause = POLL_MIN_MS;
                while (!(got = tryAdvisory(c, name))) {
                    long left = deadline - System.nanoTime();
                    if (left <= 0) break;
                    Thread.sleep(Math.min(pause, Math.max(1, TimeUnit.NANOSECONDS.toMillis(left))));
                    pause = Math.min(POLL_MAX_MS, pause * 2);
                }
            } finally {
                if (!got) closeQuietly(c);
            }
            if (!got) {
                jvm.unlock();
                return null;
            }
            held.put(name, c);
            return () -> release(name, jvm);
        } catch (SQLException e) {
            jvm.unlock();
            throw new IllegalStateException("cluster lock '" + name + "' could not reach the database: "
                    + e.getMessage(), e);
        } catch (InterruptedException | RuntimeException e) {
            jvm.unlock();
            throw e;
        }
    }

    /**
     * Runs {@code task} if {@code name} is free right now in this JVM and (on PostgreSQL) in every other instance;
     * otherwise skips it and returns false. For scheduled sweeps: one instance sweeps, the others skip the tick.
     */
    public boolean runIfFree(String name, Runnable task) {
        ReentrantLock jvm = local.computeIfAbsent(name, n -> new ReentrantLock(true));
        if (!jvm.tryLock()) {
            return false;
        }
        Connection c = null;
        try {
            if (vendor.isPostgres() && jvm.getHoldCount() == 1) {
                c = dataSource.getObject().getConnection();
                if (!tryAdvisory(c, name)) {
                    log.debug("cluster lock '{}' is held by another instance — this tick is skipped", name);
                    return false;
                }
                held.put(name, c);
            }
            task.run();
            return true;
        } catch (SQLException e) {
            log.warn("cluster lock '{}' could not reach the database ({}) — this tick is skipped", name, e.getMessage());
            return false;
        } finally {
            if (c != null && held.remove(name, c)) {
                unlockAdvisory(c, name);
            }
            closeQuietly(c);
            jvm.unlock();
        }
    }

    /** True while this JVM's thread holds {@code name} (diagnostics and tests). */
    public boolean heldByCurrentThread(String name) {
        ReentrantLock jvm = local.get(name);
        return jvm != null && jvm.isHeldByCurrentThread();
    }

    private void release(String name, ReentrantLock jvm) {
        try {
            if (jvm.getHoldCount() == 1) {
                Connection c = held.remove(name);
                if (c != null) {
                    unlockAdvisory(c, name);
                    closeQuietly(c);
                }
            }
        } finally {
            jvm.unlock();
        }
    }

    static long key(String name) {
        // FNV-1a 64-bit: stable across JVMs and instances (String.hashCode is only 32 bits).
        long h = 0xcbf29ce484222325L;
        for (byte b : ("helix.cluster-lock:" + name).getBytes(java.nio.charset.StandardCharsets.UTF_8)) {
            h ^= (b & 0xff);
            h *= 0x100000001b3L;
        }
        return h;
    }

    private static boolean tryAdvisory(Connection c, String name) throws SQLException {
        try (PreparedStatement ps = c.prepareStatement("select pg_try_advisory_lock(?)")) {
            ps.setLong(1, key(name));
            try (ResultSet rs = ps.executeQuery()) {
                return rs.next() && rs.getBoolean(1);
            }
        }
    }

    private static void unlockAdvisory(Connection c, String name) {
        try (PreparedStatement ps = c.prepareStatement("select pg_advisory_unlock(?)")) {
            ps.setLong(1, key(name));
            ps.executeQuery().close();
        } catch (SQLException e) {
            // The connection goes back to the pool only after this; a failed unlock means a broken connection,
            // which Hikari evicts — and PostgreSQL releases a session lock when its session ends.
            log.warn("cluster lock '{}' unlock failed ({}); the session's end releases it", name, e.getMessage());
            try {
                c.abort(Runnable::run);
            } catch (SQLException ignored) {
                // evicted either way
            }
        }
    }

    private static void closeQuietly(Connection c) {
        if (c == null) return;
        try {
            c.close();
        } catch (SQLException ignored) {
            // nothing to do
        }
    }
}
