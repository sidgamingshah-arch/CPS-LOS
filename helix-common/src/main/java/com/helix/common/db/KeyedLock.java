package com.helix.common.db;

import com.helix.common.web.ApiException;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.dao.DataAccessException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionSynchronizationManager;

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
 */
@Component
public class KeyedLock {

    private final DatabaseVendor vendor;
    private final ObjectProvider<JdbcTemplate> jdbc;
    private final long timeoutMs;

    public KeyedLock(DatabaseVendor vendor, ObjectProvider<JdbcTemplate> jdbc,
                     @Value("${helix.db.keyed-lock-timeout-ms:30000}") long timeoutMs) {
        this.vendor = vendor;
        this.jdbc = jdbc;
        this.timeoutMs = Math.max(1, timeoutMs);
    }

    /** Blocks until this transaction holds (namespace, key). No-op on SQLite. */
    public void lock(String namespace, Object key) {
        if (!vendor.isPostgres()) {
            return;
        }
        if (!TransactionSynchronizationManager.isActualTransactionActive()) {
            throw new IllegalStateException("KeyedLock(" + namespace + ") taken outside a transaction: the advisory"
                    + " lock would be released at once and protect nothing");
        }
        JdbcTemplate db = jdbc.getObject();
        int ns = namespace.hashCode();
        int k = String.valueOf(key).hashCode();
        try {
            String previous = db.queryForObject("select current_setting('lock_timeout')", String.class);
            db.queryForObject("select set_config('lock_timeout', ?, true)", String.class, timeoutMs + "ms");
            db.query("select pg_advisory_xact_lock(?, ?)", rs -> null, ns, k);
            db.queryForObject("select set_config('lock_timeout', ?, true)", String.class, previous);
        } catch (DataAccessException e) {
            if (lockTimedOut(e)) {
                throw ApiException.conflict(("BUSY: another request on the same %s (%s) has held it for over %d ms;"
                        + " nothing was written — retry").formatted(namespace, key, timeoutMs));
            }
            throw e;
        }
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
