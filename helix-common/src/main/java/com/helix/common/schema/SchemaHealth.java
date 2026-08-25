package com.helix.common.schema;

import java.util.List;

/**
 * Immutable outcome of the startup {@link SchemaSelfCheck} for ONE service.
 *
 * <p>Read-only report; it carries no actor, stamps no audit event and mutates nothing. It exists
 * so that a rejected {@code ddl-auto=update} migration cannot masquerade as a healthy boot: the
 * service's own view of "can I actually read every table I map?" is machine-readable.</p>
 *
 * @param ok                 true only when EVERY mapped entity was probed AND every probe either
 *                           returned rows or returned nothing (an EMPTY table is healthy). A sweep
 *                           that could not finish is {@code ok=false} — see {@link #PARTIAL}
 * @param status             {@link #OK} · {@link #SCHEMA_DRIFT} · {@link #PARTIAL} · {@link #SKIPPED}
 * @param service            {@code spring.application.name} of the reporting service
 * @param entitiesMapped     number of entities in the JPA metamodel
 * @param entitiesProbed     number for which a probe query was actually issued
 * @param entitiesOk         number that answered the probe (including with zero rows)
 * @param failureCount       size of {@link #failures()} — convenience for assertions/dashboards
 * @param failures           entities whose physical table is missing the mapped column/table
 * @param inconclusive       entities whose probe failed for an unrelated reason (NOT an alarm);
 *                           {@code entitiesOk + failureCount + inconclusive.size() ==
 *                           entitiesProbed} always holds
 * @param classifierSelfTest {@code OK} when the failure-signature tables still recognise this
 *                           platform's canonical driver messages, else a description of what
 *                           regressed. A code-level invariant, independent of {@code ok}: if this
 *                           is not {@code OK} the guard itself is blind and cannot be trusted
 * @param hint               explanation / operator remedy — null EXACTLY when {@code status} is
 *                           {@link #OK}, non-null for every other status
 * @param checkedAt          ISO-8601 instant the check completed (stable across repeated reads)
 */
public record SchemaHealth(
        boolean ok,
        String status,
        String service,
        int entitiesMapped,
        int entitiesProbed,
        int entitiesOk,
        int failureCount,
        List<EntityProbeFailure> failures,
        List<EntityProbeFailure> inconclusive,
        String classifierSelfTest,
        String hint,
        String checkedAt) {

    /** Every mapped entity was probed and none is missing a column/table. The only healthy status. */
    public static final String OK = "OK";
    /** At least one mapped column/table is absent from the physical schema — the guarded defect. */
    public static final String SCHEMA_DRIFT = "SCHEMA_DRIFT";
    /**
     * The sweep did not reach every mapped entity, so the unprobed remainder is UNKNOWN. Reported
     * as {@code ok=false}: "we could not check" must never be served as "we checked and it's fine",
     * which is the exact masquerade this component exists to prevent.
     */
    public static final String PARTIAL = "PARTIAL";
    /** Nothing to probe (no JPA in this context) or the check could not run at all. */
    public static final String SKIPPED = "SKIPPED";

    /**
     * One entity that did not answer its probe.
     *
     * @param entity      JPA entity name (as used in JPQL)
     * @param entityClass fully-qualified mapped class
     * @param table       {@code @Table(name=…)} when declared, else null (best effort, annotation only)
     * @param kind        {@code MISSING_COLUMN} · {@code MISSING_TABLE} · {@code INCONCLUSIVE}
     * @param message     the driver / provider message chain, verbatim (this is the diagnostic)
     */
    public record EntityProbeFailure(String entity, String entityClass, String table,
                                     String kind, String message) {
    }

    static SchemaHealth skipped(String service, String why, String classifierSelfTest, String checkedAt) {
        // SKIPPED is deliberately ok=true: "this context maps nothing" is not evidence of a broken
        // schema, and this guard must never be the thing that turns a healthy service red. The
        // zero entitiesProbed is what distinguishes it from a real OK — assert on that.
        return new SchemaHealth(true, SKIPPED, service, 0, 0, 0, 0,
                List.of(), List.of(), classifierSelfTest, why, checkedAt);
    }
}
