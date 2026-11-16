package com.helix.common.ingest;

import java.util.List;

/**
 * Immutable report of whether the INBOUND idempotency guarantee is enforced by THIS service's
 * physical database — not by application code, and not by a JPA annotation.
 *
 * <p>Why a report exists at all. {@link IngestionRecord} declares
 * {@code @UniqueConstraint(name = "uq_ingest_source_key", columnNames = {"source","idempotencyKey"})}
 * and CLAUDE.md presents the connector contract as "IngestionGuard (idempotent on (source,
 * idempotencyKey))". Hibernate issues no DDL in this platform ({@code ddl-auto: none}; Flyway owns
 * the schema), so for a long while that constraint existed ONLY in metadata: the annotation read
 * like a guarantee and the database enforced nothing. A guarantee a caller is told to rely on
 * should be verifiable BY that caller, so this is read back from the database's own catalogue
 * rather than asserted from the annotation that was already wrong.
 *
 * <p>Read-only: no actor, no audit event, nothing written. The probe runs once at startup and the
 * result is replayed, so repeated reads are stable (identical {@code checkedAt}).
 *
 * @param databaseEnforced true ONLY when the catalogue really holds a UNIQUE, non-partial index
 *                         covering exactly the key pair. Never true on the strength of the
 *                         mapping: {@code indexName} and {@code indexColumns} are the evidence,
 *                         and they are null/empty whenever this is false
 * @param status           {@link #ENFORCED} · {@link #NOT_ENFORCED} · {@link #UNKNOWN} · {@link #SKIPPED}
 * @param service          {@code spring.application.name} of the reporting service
 * @param table            the physical table inspected ({@code ingestion_records})
 * @param indexName        the unique index found, else null
 * @param indexColumns     that index's columns in index order, else empty
 * @param uniqueIndexesInspected how many unique indexes on the table were examined — a
 *                         {@code databaseEnforced=true} with nothing inspected is impossible, so
 *                         this is what makes the answer falsifiable rather than merely assertive
 * @param enforcedBy       {@code DATABASE} · {@code APPLICATION_ONLY} · {@code UNKNOWN}
 * @param declaredConstraint the constraint the JPA mapping declares, for comparison with what the
 *                         catalogue actually holds
 * @param hint             what it means and what to do — null EXACTLY when {@link #ENFORCED}
 * @param checkedAt        ISO-8601 instant the probe ran (stable across repeated reads)
 */
public record IngestionGuarantee(
        boolean databaseEnforced,
        String status,
        String service,
        String table,
        String indexName,
        List<String> indexColumns,
        int uniqueIndexesInspected,
        String enforcedBy,
        String declaredConstraint,
        String hint,
        String checkedAt) {

    /** The database itself refuses a second row for a (source, idempotencyKey) already ingested. */
    public static final String ENFORCED = "ENFORCED";
    /**
     * The table is there and carries NO unique index over the key pair: a concurrent or retried
     * delivery that gets past {@link IngestionGuard}'s read-then-insert will be double-ingested
     * and the database will not stop it. The guarded defect.
     */
    public static final String NOT_ENFORCED = "NOT_ENFORCED";
    /**
     * The catalogue could not be read (a non-SQLite store, or the probe itself failed). Reported
     * as {@code databaseEnforced=false}: "we could not check" must never be served as "we checked
     * and it is fine".
     */
    public static final String UNKNOWN = "UNKNOWN";
    /** No datasource in this context — nothing to inspect. */
    public static final String SKIPPED = "SKIPPED";

    /** The physical table the ingest contract is keyed on. */
    public static final String TABLE = "ingestion_records";

    /** The index name {@link IngestionRecord} declares, and the one this migration creates. */
    public static final String INDEX = "uq_ingest_source_key";

    /** The physical key columns, in the order the declared constraint names them. */
    public static final List<String> KEY_COLUMNS = List.of("source", "idempotency_key");

    /** The mapping's own claim, quoted so a reader can compare it with what was found. */
    public static final String DECLARED =
            INDEX + " UNIQUE (" + String.join(", ", KEY_COLUMNS) + ")";

    public static IngestionGuarantee enforced(String service, String indexName, List<String> columns,
                                              int inspected, String checkedAt) {
        return new IngestionGuarantee(true, ENFORCED, service, TABLE, indexName, List.copyOf(columns),
                inspected, "DATABASE", DECLARED, null, checkedAt);
    }

    public static IngestionGuarantee notEnforced(String service, int inspected, String checkedAt) {
        return new IngestionGuarantee(false, NOT_ENFORCED, service, TABLE, null, List.of(), inspected,
                "APPLICATION_ONLY", DECLARED,
                "No UNIQUE index over (" + String.join(", ", KEY_COLUMNS) + ") on " + TABLE
                        + " — the idempotency guarantee is application-only, so a concurrent or "
                        + "retried delivery can be ingested twice. Apply the "
                        + "ingest_idempotency_unique migration for this service.", checkedAt);
    }

    public static IngestionGuarantee unknown(String service, String why, String checkedAt) {
        return new IngestionGuarantee(false, UNKNOWN, service, TABLE, null, List.of(), 0, "UNKNOWN",
                DECLARED, "Could not read the index catalogue: " + why, checkedAt);
    }

    public static IngestionGuarantee skipped(String service, String why, String checkedAt) {
        return new IngestionGuarantee(false, SKIPPED, service, TABLE, null, List.of(), 0, "UNKNOWN",
                DECLARED, why, checkedAt);
    }
}
