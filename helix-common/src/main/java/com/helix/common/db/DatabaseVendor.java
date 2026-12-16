package com.helix.common.db;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.util.Locale;

/**
 * Which database this service runs on (G1), read from the configured JDBC URL — never from a live connection, so
 * asking costs nothing and cannot contend for SQLite's single connection.
 *
 * <p>The distinction matters in exactly one place: whether a check-then-act is ALREADY serialised. On SQLite every
 * service runs one connection (Hikari pool size 1), so one write transaction at a time is the service's write mutex
 * and every invariant enforced by "read, check, insert" inside a transaction holds by construction. On PostgreSQL the
 * pool is larger than one and those sections run concurrently; the guarantees in this package ({@link KeyedLock},
 * {@link ClusterLock}) add the serialisation back there and are deliberate no-ops on SQLite, so SQLite behaviour is
 * byte-identical.</p>
 */
@Component
public class DatabaseVendor {

    public enum Kind { SQLITE, POSTGRES, OTHER, NONE }

    private final Kind kind;
    private final String schema;

    public DatabaseVendor(@Value("${spring.datasource.url:}") String url,
                          @Value("${helix.db.schema:}") String schema) {
        this.kind = classify(url);
        this.schema = schema == null || schema.isBlank() ? null : schema;
    }

    public static Kind classify(String url) {
        String u = url == null ? "" : url.strip().toLowerCase(Locale.ROOT);
        if (u.isEmpty()) return Kind.NONE;
        if (u.startsWith("jdbc:sqlite:")) return Kind.SQLITE;
        if (u.startsWith("jdbc:postgresql:")) return Kind.POSTGRES;
        return Kind.OTHER;
    }

    public Kind kind() {
        return kind;
    }

    public boolean isPostgres() {
        return kind == Kind.POSTGRES;
    }

    public boolean isSqlite() {
        return kind == Kind.SQLITE;
    }

    /** The Postgres schema this service owns (the {@code postgres} profile), else null. */
    public String schema() {
        return schema;
    }
}
