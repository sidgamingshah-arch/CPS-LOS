package com.helix.common.cache;

import com.helix.common.db.DatabaseVendor;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.stereotype.Component;

import javax.sql.DataSource;
import java.lang.reflect.Method;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.Statement;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Properties;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ConcurrentSkipListMap;
import java.util.concurrent.atomic.AtomicLong;

/**
 * Carries a cache invalidate from one instance of a service to its OTHER instances (Theme S F4,
 * docs/DEPLOYMENT-HA-DR.md §7 / §8).
 *
 * <p>Five caches have an invalidate endpoint ({@code …/rbac/cache/invalidate}, {@code …/ai/cache/invalidate},
 * {@code /api/facility-types/cache/invalidate}, {@code /api/governance/llm/cache/invalidate},
 * {@code /api/notifications/template-cache/invalidate}). Behind a load balancer the call reaches ONE task; the others
 * kept serving the stale snapshot until their TTL. With this bus each endpoint does its local invalidate (unchanged)
 * and then {@link #publish(String)}s it; every other instance of the SAME service runs its registered LOCAL handler.</p>
 *
 * <ul>
 *   <li>{@code helix.cache.invalidation.bus} = {@code auto} (default) | {@code off}. On SQLite, with no database, or
 *       {@code off}, the bus is a no-op: {@link #publish} does nothing, nothing listens and {@link #status()} is null
 *       (so no key is added to {@code GET /api/schema/database}).</li>
 *   <li>On PostgreSQL {@code publish(cache)} is {@code pg_notify('helix_cache_invalidate', '<service>|<cache>|<instance>')}
 *       on a pooled connection; a failure is a WARN and never fails the endpoint (its local invalidate already
 *       happened).</li>
 *   <li>One daemon listener per JVM, started after boot (it never blocks it), holds a DEDICATED, non-pooled
 *       connection ({@link DriverManager}, {@code application_name} {@code helix-cache-bus:<service>}), LISTENs, and
 *       reads {@code org.postgresql.PGConnection.getNotifications(int)} reflectively through {@code unwrap}, so
 *       helix-common needs no compile dependency on the driver.</li>
 *   <li>It applies only its own service's notices and ignores its own instance's. A received notice runs the LOCAL
 *       handler only, never the endpoint, so it is never re-published (no ping-pong between two instances).</li>
 *   <li>Repeats coalesce on the TRAILING edge: a notice for a cache applied less than {@code coalesce-ms} ago is
 *       applied once more when that window ends, never dropped — an invalidate always leads to a reload that started
 *       after it.</li>
 *   <li>Every {@code probe-ms} (15 s) it sends {@code SELECT 1} on the listener connection, whose
 *       {@code socketTimeout} is {@code probe-timeout-seconds} (10 s), so a peer that vanished without a reset is
 *       noticed rather than polled forever.</li>
 *   <li>After EVERY successful LISTEN, the first one included, it EXPIRES every registered cache once
 *       ({@code lastResyncAt}): notices sent before it listened (during boot, or a failed first connect) are gone. A
 *       resync runs each cache's registered EXPIRE, never its drop: the next read refreshes, and a refresh that fails
 *       still serves the last copy exactly as a lapsed TTL does. A reconnect is an infrastructure event (a failover, a
 *       blip, a probe timeout), often while config-service cannot answer either, so it must never take away a cache's
 *       stale-on-outage answer (a disabled AI capability stays disabled, a known actor stays authorised, a held
 *       template is still held). A received notice, which echoes an operator's explicit invalidate, runs the cache's
 *       own invalidate unchanged. On any connection loss it reconnects with backoff (WARN, never ERROR) and resyncs
 *       the same way; the backoff returns to its initial value only once the new connection has answered its first
 *       probe (it stayed up one probe interval), so a link that LISTENs and drops again keeps backing off.</li>
 * </ul>
 */
@Component
public class ClusterCacheInvalidation {

    private static final Logger log = LoggerFactory.getLogger(ClusterCacheInvalidation.class);
    public static final String CHANNEL = "helix_cache_invalidate";
    public static final String MODE = "LISTEN_NOTIFY";

    private final boolean active;
    private final String service;
    private final String instance = UUID.randomUUID().toString();
    private final String url;
    private final String user;
    private final String password;
    private final long coalesceMs;
    private final long pollMs;
    private final long backoffMaxMs;
    private final long backoffInitialMs;
    private final long probeMs;
    private final long probeTimeoutSeconds;
    private final ObjectProvider<DataSource> dataSource;

    private final Map<String, Runnable> handlers = new ConcurrentSkipListMap<>();
    private final Map<String, Runnable> expireHandlers = new ConcurrentHashMap<>();
    private final Map<String, AtomicLong> applied = new ConcurrentSkipListMap<>();
    private final Map<String, Long> lastAppliedAt = new ConcurrentHashMap<>();
    private final Map<String, Long> deferredUntil = new ConcurrentHashMap<>();
    private final AtomicLong received = new AtomicLong();
    private final AtomicLong reconnects = new AtomicLong();
    private volatile boolean listening;
    private volatile Instant lastResyncAt;
    private volatile Connection listenerConnection;
    private volatile Thread thread;
    private volatile boolean stopped;

    public ClusterCacheInvalidation(DatabaseVendor vendor, ObjectProvider<DataSource> dataSource,
                                    @Value("${spring.application.name:unknown}") String service,
                                    @Value("${spring.datasource.url:}") String url,
                                    @Value("${spring.datasource.username:}") String user,
                                    @Value("${spring.datasource.password:}") String password,
                                    @Value("${helix.cache.invalidation.bus:auto}") String bus,
                                    @Value("${helix.cache.invalidation.coalesce-ms:1000}") long coalesceMs,
                                    @Value("${helix.cache.invalidation.poll-ms:250}") long pollMs,
                                    @Value("${helix.cache.invalidation.reconnect-initial-ms:1000}") long backoffInitialMs,
                                    @Value("${helix.cache.invalidation.reconnect-max-ms:30000}") long backoffMaxMs,
                                    @Value("${helix.cache.invalidation.probe-ms:15000}") long probeMs,
                                    @Value("${helix.cache.invalidation.probe-timeout-seconds:10}") long probeTimeoutSeconds) {
        String mode = bus == null ? "auto" : bus.strip().toLowerCase(Locale.ROOT);
        if (!mode.equals("auto") && !mode.equals("off")) {
            throw new IllegalStateException("CACHE_INVALIDATION_BUS_INVALID: helix.cache.invalidation.bus is '" + bus
                    + "'; use auto or off.");
        }
        this.active = mode.equals("auto") && vendor.isPostgres();
        this.service = service;
        this.url = url;
        this.user = user;
        this.password = password;
        this.coalesceMs = Math.max(0, coalesceMs);
        this.pollMs = Math.max(50, pollMs);
        this.backoffInitialMs = Math.max(100, backoffInitialMs);
        this.backoffMaxMs = Math.max(this.backoffInitialMs, backoffMaxMs);
        this.dataSource = dataSource;
        this.probeMs = Math.max(1000, probeMs);
        this.probeTimeoutSeconds = Math.max(1, probeTimeoutSeconds);
    }

    /** Whether the bus carries anything on this instance (PostgreSQL and not {@code off}). */
    public boolean active() {
        return active;
    }

    /**
     * Registers one cache's two LOCAL handlers. {@code localInvalidate} (for example {@code directory::invalidate}) runs
     * when a notice arrives: it echoes an operator's explicit invalidate on another instance, so it does what that
     * endpoint did locally. {@code localExpire} runs on a resync after a (re)LISTEN: it must only make the next read
     * refresh while KEEPING the last copy, so that a refresh that fails still serves it (for example
     * {@code directory::expire}); a cache whose invalidate already keeps its copy, or whose failed refresh answers as a
     * lapsed TTL would, may pass the same handler twice. Neither handler may call {@link #publish}: a received notice
     * is applied here, not re-sent.
     */
    public void register(String cache, Runnable localInvalidate, Runnable localExpire) {
        handlers.put(cache, localInvalidate);
        expireHandlers.put(cache, localExpire);
        applied.computeIfAbsent(cache, k -> new AtomicLong());
    }

    /** Tells this service's other instances to drop {@code cache}. A no-op when the bus is not active. */
    public void publish(String cache) {
        if (!active) return;
        DataSource ds = dataSource.getIfAvailable();
        if (ds == null) return;
        try (Connection c = ds.getConnection();
             PreparedStatement ps = c.prepareStatement("select pg_notify(?, ?)")) {
            ps.setString(1, CHANNEL);
            ps.setString(2, service + "|" + cache + "|" + instance);
            ps.execute();
            if (!c.getAutoCommit()) c.commit();
        } catch (Exception e) {
            log.warn("Cache invalidation bus: could not tell the other {} instances to drop {} ({}); they follow "
                    + "their TTL.", service, cache, e.getMessage());
        }
    }

    /** What {@code GET /api/schema/database} reports as {@code cacheInvalidation}; null when the bus is not active. */
    public Map<String, Object> status() {
        if (!active) return null;
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("mode", MODE);
        out.put("listening", listening);
        out.put("caches", List.copyOf(handlers.keySet()));
        out.put("received", received.get());
        Map<String, Object> a = new LinkedHashMap<>();
        applied.forEach((k, v) -> a.put(k, v.get()));
        out.put("applied", a);
        out.put("reconnects", reconnects.get());
        out.put("lastResyncAt", lastResyncAt == null ? null : lastResyncAt.toString());
        return out;
    }

    @EventListener(ApplicationReadyEvent.class)
    public void start() {
        if (!active || thread != null) return;
        Thread t = new Thread(this::run, "helix-cache-bus");
        t.setDaemon(true);
        thread = t;
        t.start();
    }

    @jakarta.annotation.PreDestroy
    public void stop() {
        stopped = true;
        Connection c = listenerConnection;
        if (c != null) {
            try {
                c.close();
            } catch (Exception ignored) {
                // closing on shutdown
            }
        }
        Thread t = thread;
        if (t != null) t.interrupt();
    }

    private void run() {
        long backoff = backoffInitialMs;
        boolean connectedBefore = false;
        while (!stopped) {
            try (Connection c = connect()) {
                listenerConnection = c;
                try (Statement s = c.createStatement()) {
                    s.execute("LISTEN " + CHANNEL);
                }
                Class<?> iface = Class.forName("org.postgresql.PGConnection", true, getClass().getClassLoader());
                Object pg = c.unwrap(iface);
                Method get = iface.getMethod("getNotifications", int.class);
                listening = true;
                // Resync after EVERY successful LISTEN, the first included: notices sent before it (while this
                // instance was booting and already serving, or while the first connect was failing) are gone.
                resync();
                if (connectedBefore) {
                    log.info("Cache invalidation bus: {} listening again; every registered cache was expired once "
                            + "(notices sent while it was away are lost; a refresh that fails serves the last copy).",
                            service);
                } else {
                    log.info("Cache invalidation bus: {} instance {} listening on {}.", service, instance, CHANNEL);
                }
                connectedBefore = true;
                // The backoff is reset only once this connection has answered its first probe (it stayed up one
                // probe interval): a link that LISTENs and fails again at once keeps backing off.
                boolean backoffReset = false;
                long nextProbe = System.currentTimeMillis() + probeMs;
                while (!stopped) {
                    Object[] notes = (Object[]) get.invoke(pg, (int) pollMs);
                    if (notes != null) {
                        for (Object n : notes) onNotice(n);
                    }
                    applyDeferred();
                    if (c.isClosed()) throw new java.sql.SQLException("the listener connection closed");
                    if (System.currentTimeMillis() >= nextProbe) {
                        // A read with a timeout never notices a peer that vanished without a reset; a round trip
                        // does (bounded by the connection's socketTimeout), and its failure reconnects + resyncs.
                        try (Statement s = c.createStatement()) {
                            s.execute("SELECT 1");
                        }
                        if (!backoffReset) {
                            backoff = backoffInitialMs;
                            backoffReset = true;
                        }
                        nextProbe = System.currentTimeMillis() + probeMs;
                    }
                }
            } catch (Throwable e) {
                listening = false;
                if (stopped) return;
                Throwable cause = e instanceof java.lang.reflect.InvocationTargetException ite && ite.getCause() != null
                        ? ite.getCause() : e;
                log.warn("Cache invalidation bus: {} lost its listener connection ({}); reconnecting in {} ms. Until "
                        + "then this instance follows its cache TTLs.", service, cause.getMessage(), backoff);
                reconnects.incrementAndGet();
                try {
                    Thread.sleep(backoff);
                } catch (InterruptedException ie) {
                    if (stopped) return;
                }
                backoff = Math.min(backoffMaxMs, backoff * 2);
            } finally {
                listenerConnection = null;
            }
        }
    }

    private Connection connect() throws java.sql.SQLException {
        Properties p = new Properties();
        if (user != null && !user.isBlank()) p.setProperty("user", user);
        if (password != null && !password.isEmpty()) p.setProperty("password", password);
        p.setProperty("ApplicationName", "helix-cache-bus:" + service);
        p.setProperty("tcpKeepAlive", "true");
        p.setProperty("connectTimeout", "5");
        p.setProperty("socketTimeout", String.valueOf(Math.max(1, probeTimeoutSeconds)));
        Connection c = DriverManager.getConnection(url, p);
        c.setAutoCommit(true);
        return c;
    }

    private void onNotice(Object n) {
        String payload;
        try {
            payload = (String) Class.forName("org.postgresql.PGNotification", true, getClass().getClassLoader())
                    .getMethod("getParameter").invoke(n);
        } catch (Exception e) {
            return;
        }
        if (payload == null) return;
        String[] parts = payload.split("\\|", -1);
        if (parts.length != 3 || !parts[0].equals(service) || parts[2].equals(instance)) return;
        received.incrementAndGet();
        String cache = parts[1];
        if (!handlers.containsKey(cache)) return;
        long now = System.currentTimeMillis();
        Long last = lastAppliedAt.get(cache);
        if (last != null && now - last < coalesceMs) {
            deferredUntil.putIfAbsent(cache, last + coalesceMs);
            return;
        }
        apply(cache, now, handlers);
    }

    private void applyDeferred() {
        long now = System.currentTimeMillis();
        for (Map.Entry<String, Long> e : deferredUntil.entrySet()) {
            if (e.getValue() <= now && deferredUntil.remove(e.getKey(), e.getValue())) apply(e.getKey(), now, handlers);
        }
    }

    private void apply(String cache, long now, Map<String, Runnable> from) {
        Runnable h = from.get(cache);
        if (h == null) return;
        try {
            h.run();
            lastAppliedAt.put(cache, now);
            applied.computeIfAbsent(cache, k -> new AtomicLong()).incrementAndGet();
        } catch (RuntimeException e) {
            log.warn("Cache invalidation bus: {} could not {} {} ({}); it follows its TTL.", service,
                    from == handlers ? "drop" : "expire", cache, e.getMessage());
        }
    }

    /**
     * Expires (never drops) every registered cache: notices missed while not listening are gone. A notice received
     * but still deferred (coalescing) when the connection was lost is an operator's invalidate: it keeps its drop.
     */
    private void resync() {
        long now = System.currentTimeMillis();
        for (String cache : handlers.keySet()) {
            apply(cache, now, deferredUntil.remove(cache) != null ? handlers : expireHandlers);
        }
        deferredUntil.clear();
        lastResyncAt = Instant.now();
    }
}
