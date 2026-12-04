package com.helix.common.ingest;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Reads back, from THIS service's own database catalogue, whether the inbound idempotency
 * guarantee is physically enforced — auto-present in every service that includes helix-common
 * (same pattern as {@code SchemaSelfCheck} / {@code AuditController}).
 *
 * <h3>The failure mode this exists for</h3>
 * {@link IngestionRecord} declares a unique constraint on {@code (source, idempotencyKey)} and the
 * platform's connector contract is documented as idempotent on that pair. Hibernate issues NO DDL
 * here ({@code ddl-auto: none}; Flyway owns the schema), so until the
 * {@code ingest_idempotency_unique} migration the constraint existed only in JPA metadata —
 * {@link IngestionGuard}'s read-then-insert was the whole guarantee, and a retried or concurrent
 * delivery that got past it was double-ingested with nothing in the database to refuse the second
 * row. An annotation that READS like a guarantee while the database enforces nothing is precisely
 * what this reports on, so the claim can be checked instead of trusted.
 *
 * <h3>Why the catalogue and not a behavioural probe</h3>
 * Application code refusing a replay proves only that application code refused a replay: with
 * Hikari pool size 1 the guard's read-then-insert serialises and looks correct whether or not the
 * index exists. The only honest evidence that the DATABASE is the arbiter is the database's own
 * index catalogue, so that is what is read — and it is read for real: a {@code databaseEnforced}
 * answer carries the index NAME and its COLUMNS, and a unique index that does not cover exactly the
 * key pair does not count.
 *
 * <h3>Safety contract</h3>
 * Read-only, never blocks or fails startup, never writes, swallows every throwable, and reports
 * {@link IngestionGuarantee#UNKNOWN} rather than a reassuring answer when it could not read the
 * catalogue. Two bounded {@code PRAGMA} reads, once, memoised — so the single SQLite writer
 * connection is held for microseconds and repeated endpoint reads cost nothing.
 */
@Component
public class IngestionGuaranteeCheck {

    private static final Logger log = LoggerFactory.getLogger(IngestionGuaranteeCheck.class);

    private final ObjectProvider<JdbcTemplate> jdbc;
    private final String serviceName;

    /**
     * How many times an INCONCLUSIVE probe may be retried by a later reader. A conclusive answer is
     * memoised for the life of the JVM — the physical schema does not change under a running
     * service — but {@link IngestionGuarantee#UNKNOWN} means "could not read the catalogue", and
     * the most likely cause at startup is contention for the single SQLite connection with a
     * seeding runner. Caching that forever would report "cannot verify" for the life of the process
     * over a few hundred milliseconds of contention, so the next reader gets to try again, a
     * bounded number of times.
     */
    private static final int MAX_INCONCLUSIVE_ATTEMPTS = 3;

    /** Memoised so repeated endpoint reads are byte-stable and cost no database work. */
    private volatile IngestionGuarantee result;

    /** Probes taken so far; only ever advanced while holding this object's monitor. */
    private int attempts;

    /** SQLite (PRAGMA) or PostgreSQL (pg_catalog) — the same verdict from each store's own catalogue (G1). */
    private final boolean postgres;

    public IngestionGuaranteeCheck(ObjectProvider<JdbcTemplate> jdbc,
                                   @Value("${spring.application.name:unknown}") String serviceName,
                                   @Value("${spring.datasource.url:}") String datasourceUrl) {
        // ObjectProvider, not a hard JdbcTemplate dependency: helix-common loads into anything that
        // scans com.helix, and a service with no datasource must still start (it reports SKIPPED).
        this.jdbc = jdbc;
        this.postgres = com.helix.common.db.DatabaseVendor.classify(datasourceUrl)
                == com.helix.common.db.DatabaseVendor.Kind.POSTGRES;
        this.serviceName = serviceName == null || serviceName.isBlank() ? "unknown" : serviceName;
    }

    /**
     * Probes once the application is up — after Flyway has run — and LOGS the outcome, so an
     * unenforced guarantee is loud at boot rather than only visible to whoever asks the endpoint.
     */
    @EventListener(ApplicationReadyEvent.class)
    @Order(Ordered.LOWEST_PRECEDENCE)
    public void onApplicationReady() {
        IngestionGuarantee g = current();
        if (g.databaseEnforced()) {
            log.info("Inbound idempotency guarantee is DATABASE-enforced in {}: {} on {} {}",
                    serviceName, g.indexName(), g.table(), g.indexColumns());
        } else if (IngestionGuarantee.NOT_ENFORCED.equals(g.status())) {
            log.error("Inbound idempotency guarantee is NOT enforced by the database in {}: {}",
                    serviceName, g.hint());
        } else {
            log.warn("Inbound idempotency guarantee could not be verified in {} ({}): {}",
                    serviceName, g.status(), g.hint());
        }
    }

    /**
     * The memoised report — what {@code GET /api/ingest/guarantee} returns. A conclusive answer is
     * byte-stable across reads (identical {@code checkedAt}); an inconclusive one is retried by the
     * next reader up to {@link #MAX_INCONCLUSIVE_ATTEMPTS} times.
     */
    public IngestionGuarantee current() {
        IngestionGuarantee existing = this.result;
        if (existing != null && !IngestionGuarantee.UNKNOWN.equals(existing.status())) {
            return existing;
        }
        return probeOnce();
    }

    /** Serialised so two concurrent readers cannot both hit the single-connection pool. */
    private synchronized IngestionGuarantee probeOnce() {
        IngestionGuarantee existing = this.result;
        boolean conclusive = existing != null && !IngestionGuarantee.UNKNOWN.equals(existing.status());
        if (conclusive || (existing != null && attempts >= MAX_INCONCLUSIVE_ATTEMPTS)) {
            return existing;
        }
        attempts++;
        IngestionGuarantee computed;
        try {
            computed = probe();
        } catch (Throwable t) {
            // This component may never be the reason a service is unhealthy.
            computed = IngestionGuarantee.unknown(serviceName, describe(t), Instant.now().toString());
        }
        this.result = computed;
        return computed;
    }

    private IngestionGuarantee probe() {
        String at = Instant.now().toString();
        JdbcTemplate db = jdbc.getIfAvailable();
        if (db == null) {
            return IngestionGuarantee.skipped(serviceName,
                    "No datasource in this context — there is no ingest table to enforce anything on.", at);
        }
        if (postgres) {
            return probePostgres(db, at);
        }
        List<Map<String, Object>> tables = db.queryForList(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
                IngestionGuarantee.TABLE);
        if (tables.isEmpty()) {
            // Not reported as NOT_ENFORCED: with no table there is no claim to refute, and calling
            // an absent table "unenforced" would be as misleading as calling it enforced.
            return IngestionGuarantee.unknown(serviceName,
                    "table " + IngestionGuarantee.TABLE + " is not present in this database", at);
        }

        List<Map<String, Object>> indexes = db.queryForList(
                "PRAGMA index_list('" + sqlLiteral(IngestionGuarantee.TABLE) + "')");
        int inspected = 0;
        for (Map<String, Object> idx : indexes) {
            if (!truthy(idx.get("unique"))) {
                continue;                       // a non-unique index refuses nothing
            }
            if (truthy(idx.get("partial"))) {
                continue;                       // a PARTIAL unique index only covers some rows
            }
            String name = str(idx.get("name"));
            if (name == null) {
                continue;
            }
            inspected++;
            List<String> columns = indexColumns(db, name);
            if (coversKeyPair(columns)) {
                return IngestionGuarantee.enforced(serviceName, name, columns, inspected, at);
            }
        }
        return IngestionGuarantee.notEnforced(serviceName, inspected, at);
    }

    /**
     * The same probe against PostgreSQL's catalogue, in the service's own schema ({@code current_schema()}): a
     * unique, non-partial index whose columns are exactly the key pair. An expression column reads "?".
     */
    private IngestionGuarantee probePostgres(JdbcTemplate db, String at) {
        Integer present = db.queryForObject("SELECT count(*) FROM pg_class t JOIN pg_namespace n ON n.oid = t.relnamespace"
                + " WHERE t.relname = ? AND n.nspname = current_schema() AND t.relkind = 'r'", Integer.class,
                IngestionGuarantee.TABLE);
        if (present == null || present == 0) {
            return IngestionGuarantee.unknown(serviceName,
                    "table " + IngestionGuarantee.TABLE + " is not present in this database", at);
        }
        List<Map<String, Object>> indexes = db.queryForList(
                "SELECT i.relname AS name, ix.indisunique AS uniq, (ix.indpred IS NOT NULL) AS partial,"
                        + " array_to_string(ARRAY(SELECT coalesce(a.attname::text, '?') FROM unnest(ix.indkey::int2[])"
                        + "   WITH ORDINALITY AS k(attnum, ord) LEFT JOIN pg_attribute a ON a.attrelid = ix.indrelid"
                        + "   AND a.attnum = k.attnum ORDER BY k.ord), ',') AS cols"
                        + " FROM pg_index ix JOIN pg_class t ON t.oid = ix.indrelid JOIN pg_class i ON i.oid = ix.indexrelid"
                        + " JOIN pg_namespace n ON n.oid = t.relnamespace"
                        + " WHERE t.relname = ? AND n.nspname = current_schema() ORDER BY i.relname",
                IngestionGuarantee.TABLE);
        int inspected = 0;
        for (Map<String, Object> idx : indexes) {
            if (!truthy(idx.get("uniq")) || truthy(idx.get("partial"))) {
                continue;
            }
            String name = str(idx.get("name"));
            if (name == null) {
                continue;
            }
            inspected++;
            List<String> columns = List.of(String.valueOf(idx.get("cols")).split(","));
            if (coversKeyPair(columns)) {
                return IngestionGuarantee.enforced(serviceName, name, columns, inspected, at);
            }
        }
        return IngestionGuarantee.notEnforced(serviceName, inspected, at);
    }

    /** The index's columns in index order; an expression index yields a null member, kept as "?". */
    private List<String> indexColumns(JdbcTemplate db, String indexName) {
        List<Map<String, Object>> info = db.queryForList(
                "PRAGMA index_info('" + sqlLiteral(indexName) + "')");
        List<String> columns = new ArrayList<>(info.size());
        for (Map<String, Object> row : info) {
            String column = str(row.get("name"));
            columns.add(column == null ? "?" : column);   // "?" = an expression, not a column
        }
        return columns;
    }

    /**
     * True when the index covers EXACTLY the key pair. A superset index — {@code (source,
     * idempotency_key, id)} — is unique on the triple and would happily admit a second row for the
     * same pair, so it is not accepted; column ORDER within the index is irrelevant to what it
     * refuses, so it is not required.
     */
    private boolean coversKeyPair(List<String> columns) {
        Set<String> found = new LinkedHashSet<>();
        for (String column : columns) {
            found.add(column.toLowerCase(Locale.ROOT));
        }
        Set<String> wanted = new LinkedHashSet<>();
        for (String column : IngestionGuarantee.KEY_COLUMNS) {
            wanted.add(column.toLowerCase(Locale.ROOT));
        }
        return found.equals(wanted);
    }

    /** SQLite reports booleans as 0/1 integers; some drivers box them as Boolean. */
    private static boolean truthy(Object value) {
        if (value instanceof Boolean b) {
            return b;
        }
        if (value instanceof Number n) {
            return n.intValue() != 0;
        }
        return value != null && "1".equals(String.valueOf(value).trim());
    }

    private static String str(Object value) {
        return value == null ? null : String.valueOf(value);
    }

    /** PRAGMA takes no bind parameters, so the one interpolated value is escaped. */
    private static String sqlLiteral(String value) {
        return value.replace("'", "''");
    }

    private static String describe(Throwable t) {
        String message = t.getMessage();
        return t.getClass().getSimpleName() + (message == null ? "" : ": " + message);
    }
}
