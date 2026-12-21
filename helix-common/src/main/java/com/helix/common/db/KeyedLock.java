package com.helix.common.db;

import com.helix.common.web.ApiException;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.dao.DataAccessException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import java.util.ArrayList;
import java.util.Collection;
import java.util.Comparator;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.SortedSet;
import java.util.TreeSet;
import java.util.concurrent.ConcurrentSkipListSet;

/**
 * Serialises a check-then-act on ONE key, inside the caller's transaction (G1).
 *
 * <h3>Why it exists</h3>
 * <p>On SQLite (Hikari pool size 1) one write transaction at a time is a service's write mutex, so "read whether X
 * exists, refuse or insert it" inside a transaction can never interleave with another request doing the same — the
 * invariant holds by construction, and much of the platform relies on that (one pending ownership transfer per
 * counterparty, one export batch per feed and as-of day, an idempotent replay answering with the first delivery).
 * On PostgreSQL the pool is larger than one and two such transactions DO run at once, both read "absent" and both
 * write.</p>
 *
 * <h3>What it does</h3>
 * <p>{@link #lock} takes a transaction-scoped PostgreSQL advisory lock ({@code pg_advisory_xact_lock}) on
 * (namespace, key): a second transaction for the same key waits until the first COMMITS (or rolls back), and its
 * next read sees what the first wrote — the order SQLite's single connection imposed, for that key only, across every
 * instance of the service (the lock lives in the database, not the JVM). Unrelated keys never wait for each other.
 * The wait is bounded ({@code helix.db.keyed-lock-timeout-ms}, default 30 s); past it the request is a 409
 * {@code BUSY} and nothing is written.</p>
 *
 * <p>On SQLite it is a NO-OP, so SQLite behaviour stays byte-identical. Call it as the FIRST statement of the
 * {@code @Transactional} method, before the read it protects; on PostgreSQL calling it outside a transaction is a
 * programming error (the lock would be released at once) and fails loudly. The database-level backstop — a unique
 * index on both migration lines — stays where the invariant is a uniqueness: this lock makes the second request see
 * the first instead of tripping that index.</p>
 *
 * <h3>Several keys at once: {@link #lockAll}</h3>
 * <p>An operation that reads-then-writes several partitions (limit-service's EOD revaluation over every tree, a
 * utilisation touching a tree, its obligor and a country cap) takes them in ONE call. {@code lockAll} sorts the keys
 * into one GLOBAL order — by the two ints the advisory lock is taken on, {@code (namespace.hashCode(),
 * String.valueOf(key).hashCode())}, compared as signed ints, ties (equal pairs) de-duplicated — and acquires them in
 * that order. Two transactions taking overlapping sets therefore always meet on the lowest shared key first and can
 * never hold one each of two keys the other waits for: no deadlock between {@code lockAll} callers. A transaction may
 * call {@code lock} / {@code lockAll} again for keys it already holds (advisory locks are re-entrant within a
 * session: no wait); taking a NEW key that sorts BELOW one already held breaks the order, is logged as a warning, and
 * if it does deadlock PostgreSQL detects it (40P01) and the loser answers 409 — so take a transaction's whole set in
 * one {@code lockAll} at its start.</p>
 *
 * <p><b>Hash collisions are acceptable.</b> Two different (namespace, key) pairs that hash to the same two ints are
 * the same database lock: they only OVER-serialise (two unrelated requests wait for each other), never under-protect,
 * and the global order treats them as one key.</p>
 *
 * <h3>The namespace registry</h3>
 * <p>Every namespace passed to {@link #lock} is recorded ({@link #namespaces()}, also served on
 * {@code GET /api/schema/database} as {@code keyedLockNamespaces}), and a service declares its namespaces up front
 * with {@link #register}. {@link #lockAll} refuses a namespace nobody registered (an {@code IllegalArgumentException}
 * — a typo in a key map must fail loudly, not silently lock a partition nobody else uses), on SQLite too.</p>
 */
@Component
public class KeyedLock {

    private static final org.slf4j.Logger log = org.slf4j.LoggerFactory.getLogger(KeyedLock.class);

    /** Every namespace a service in this JVM declared or locked (G1 registry; docs / tests list it). */
    private static final Set<String> NAMESPACES = new ConcurrentSkipListSet<>();

    /** One (namespace, key) to lock; the key is compared through {@code String.valueOf(key)}. */
    public record Key(String namespace, Object key) {
        public Key {
            Objects.requireNonNull(namespace, "namespace");
            Objects.requireNonNull(key, "key");
        }

        /** The first int of the advisory lock. */
        public int namespaceHash() {
            return namespace.hashCode();
        }

        /** The second int of the advisory lock. */
        public int keyHash() {
            return String.valueOf(key).hashCode();
        }

        /**
         * The two ints as one value: the identity of the database lock, and ordered exactly as {@link #GLOBAL_ORDER}
         * (the key hash is offset by 2^31 so its signed order survives as the low 32 bits).
         */
        long lockId() {
            return ((long) namespaceHash() << 32) | ((keyHash() ^ Integer.MIN_VALUE) & 0xffffffffL);
        }

        @Override
        public String toString() {
            return namespace + ":" + key;
        }
    }

    /** The one global acquisition order: by namespace hash, then key hash (signed ints). */
    public static final Comparator<Key> GLOBAL_ORDER =
            Comparator.comparingInt(Key::namespaceHash).thenComparingInt(Key::keyHash);

    /** Declares a namespace (idempotent) and returns it, so a key map can hold it as a constant. */
    public static String register(String namespace) {
        if (namespace == null || namespace.isBlank()) {
            throw new IllegalArgumentException("a KeyedLock namespace must not be blank");
        }
        NAMESPACES.add(namespace);
        return namespace;
    }

    /** The namespaces declared or locked in this JVM, sorted. */
    public static SortedSet<String> namespaces() {
        return new TreeSet<>(NAMESPACES);
    }

    /**
     * {@code keys} in the order {@link #lockAll} takes them: sorted by {@link #GLOBAL_ORDER}, one entry per
     * database lock (pairs with equal hashes — the same lock — collapse to the first).
     */
    public static List<Key> ordered(Collection<Key> keys) {
        Map<Long, Key> byLock = new LinkedHashMap<>();
        keys.stream().sorted(GLOBAL_ORDER.thenComparing(Key::toString))
                .forEach(k -> byLock.putIfAbsent(k.lockId(), k));
        return new ArrayList<>(byLock.values());
    }

    private final DatabaseVendor vendor;
    private final ObjectProvider<JdbcTemplate> jdbc;
    private final long timeoutMs;

    public KeyedLock(DatabaseVendor vendor, ObjectProvider<JdbcTemplate> jdbc,
                     @Value("${helix.db.keyed-lock-timeout-ms:30000}") long timeoutMs) {
        this.vendor = vendor;
        this.jdbc = jdbc;
        this.timeoutMs = Math.max(1, timeoutMs);
    }

    /** Blocks until this transaction holds (namespace, key). No-op on SQLite. Registers the namespace. */
    public void lock(String namespace, Object key) {
        register(namespace);
        acquire(List.of(new Key(namespace, key)));
    }

    /** {@link #lockAll(Collection)} for several keys of ONE namespace. */
    public void lockAll(String namespace, Collection<?> keys) {
        List<Key> ks = new ArrayList<>();
        for (Object k : keys) {
            ks.add(new Key(namespace, k));
        }
        lockAll(ks);
    }

    /**
     * Blocks until this transaction holds every key, taken in the {@link #GLOBAL_ORDER} (see the class comment):
     * overlapping sets taken by two transactions never deadlock. Each namespace must be {@link #register registered}
     * (checked on SQLite too). An empty collection takes nothing. No-op on SQLite.
     */
    public void lockAll(Collection<Key> keys) {
        for (Key k : keys) {
            if (!NAMESPACES.contains(k.namespace())) {
                throw new IllegalArgumentException("KeyedLock namespace '" + k.namespace() + "' is not registered "
                        + "(KeyedLock.register) — known: " + namespaces());
            }
        }
        if (keys.isEmpty()) return;
        acquire(ordered(keys));
    }

    /**
     * True when this transaction took (namespace, key) through this lock — or the service is on SQLite, where the
     * single writer holds everything. For a re-check after the protected rows were read: a key derived from what
     * was read must be one the transaction already holds.
     */
    public boolean holds(String namespace, Object key) {
        if (!vendor.isPostgres()) return true;
        Set<Long> held = heldSet(false);
        return held != null && held.contains(new Key(namespace, key).lockId());
    }

    /**
     * Refuses (409 {@code LOCK_SET_MOVED}) when this transaction does not hold (namespace, key): the rows read under
     * the lock name a partition the transaction did not lock up front (it moved between the identifying read and the
     * lock), so nothing is written and the caller retries. No-op on SQLite.
     */
    public void requireHeld(String namespace, Object key) {
        if (!holds(namespace, key)) {
            throw ApiException.conflict(("LOCK_SET_MOVED: %s %s was not locked by this request (it appeared or "
                    + "moved while the request was taking its locks); nothing was written — retry")
                    .formatted(namespace, key));
        }
    }

    private void acquire(List<Key> ordered) {
        if (!vendor.isPostgres()) {
            return;
        }
        if (!TransactionSynchronizationManager.isActualTransactionActive()) {
            throw new IllegalStateException("KeyedLock(" + ordered + ") taken outside a transaction: the advisory"
                    + " lock would be released at once and protect nothing");
        }
        Set<Long> held = heldSet(true);
        long highest = held == null || held.isEmpty() ? Long.MIN_VALUE : maxOrder(held);
        JdbcTemplate db = jdbc.getObject();
        Key current = null;
        try {
            String previous = db.queryForObject("select current_setting('lock_timeout')", String.class);
            db.queryForObject("select set_config('lock_timeout', ?, true)", String.class, timeoutMs + "ms");
            for (Key k : ordered) {
                current = k;
                long id = k.lockId();
                if (held != null && !held.contains(id) && id < highest) {
                    log.warn("KeyedLock: {} taken after a key that sorts above it — the global order is broken for"
                            + " this transaction (take the whole set in one lockAll at the start)", k);
                }
                db.query("select pg_advisory_xact_lock(?, ?)", rs -> null, k.namespaceHash(), k.keyHash());
                if (held != null) held.add(id);
            }
            db.queryForObject("select set_config('lock_timeout', ?, true)", String.class, previous);
        } catch (DataAccessException e) {
            if (lockTimedOut(e)) {
                throw ApiException.conflict(("BUSY: another request on the same %s (%s) has held it for over %d ms;"
                        + " nothing was written — retry").formatted(current.namespace(), current.key(), timeoutMs));
            }
            throw e;
        }
    }

    /** The highest lock id held: ids compare exactly as {@link #GLOBAL_ORDER} (see {@link Key#lockId}). */
    private static long maxOrder(Set<Long> held) {
        long m = Long.MIN_VALUE;
        for (long id : held) {
            if (id > m) m = id;
        }
        return m;
    }

    /** The lock ids this transaction took, bound to it and dropped when it completes; null without synchronization. */
    @SuppressWarnings("unchecked")
    private Set<Long> heldSet(boolean create) {
        Object bound = TransactionSynchronizationManager.getResource(this);
        if (bound != null) return (Set<Long>) bound;
        if (!create || !TransactionSynchronizationManager.isSynchronizationActive()) return null;
        Set<Long> held = new HashSet<>();
        TransactionSynchronizationManager.bindResource(this, held);
        TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
            @Override
            public void afterCompletion(int status) {
                TransactionSynchronizationManager.unbindResourceIfPossible(KeyedLock.this);
            }
        });
        return held;
    }

    /** True if this transaction would take the database lock (the service runs on PostgreSQL). */
    public boolean enforcing() {
        return vendor.isPostgres();
    }

    static boolean lockTimedOut(Throwable t) {
        for (Throwable c = t; c != null; c = c.getCause()) {
            if (c instanceof java.sql.SQLException s && "55P03".equals(s.getSQLState())) {
                return true;
            }
            if (c.getCause() == c) break;
        }
        return false;
    }
}
