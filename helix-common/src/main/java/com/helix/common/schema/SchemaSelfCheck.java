package com.helix.common.schema;

import jakarta.persistence.EntityManager;
import jakarta.persistence.EntityManagerFactory;
import jakarta.persistence.Table;
import jakarta.persistence.criteria.CriteriaBuilder;
import jakarta.persistence.criteria.CriteriaQuery;
import jakarta.persistence.metamodel.EntityType;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;
import java.util.Set;

/**
 * Startup schema self-check — auto-present in EVERY service (helix-common is on every service's
 * classpath and every {@code @SpringBootApplication} scans {@code com.helix}).
 *
 * <h3>The failure mode this guards</h3>
 * There is no Flyway/Liquibase in this platform: Hibernate {@code ddl-auto=update} is the only
 * migration path. A new entity field of a Java PRIMITIVE type ({@code double}, {@code int},
 * {@code boolean}, …) maps to {@code NOT NULL}, and SQLite REFUSES
 * {@code ALTER TABLE t ADD COLUMN x NOT NULL} with no default once {@code t} already has rows
 * ("Cannot add a NOT NULL column with default value NULL"). On an EMPTY table the same ALTER
 * succeeds — which is exactly why a fresh-stack test never sees it. With
 * {@code hibernate.hbm2ddl.halt_on_error} unset, Hibernate logs that rejection at WARN and
 * <em>startup continues</em>: the service reports healthy and then every insert/select that
 * touches the missing column 500s in production.
 *
 * <h3>Why a probe rather than schema-metadata comparison</h3>
 * On {@link ApplicationReadyEvent} this issues one trivial bounded query per mapped entity
 * ({@code select e from <Entity> e}, max results 1, expressed through the JPA Criteria API so no
 * entity name has to be string-quoted). Deliberate design:
 * <ul>
 *   <li>public JPA API only — no Hibernate internals, no {@code DatabaseMetaData} dialect quirks
 *       (SQLite's {@code getColumns()} is already a known footgun here — see the
 *       {@code hbm2ddl.jdbc_metadata_extraction_strategy: individually} workaround in every
 *       service's {@code application.yml});</li>
 *   <li>it exercises the EXACT runtime path that currently 500s instead of guessing at what the
 *       physical schema ought to look like;</li>
 *   <li>cost is one trivial {@code LIMIT 1} query per entity, once, at startup.</li>
 * </ul>
 *
 * <h3>Safety contract</h3>
 * The check NEVER blocks or fails startup and NEVER writes: probes are read-only, run
 * non-transactionally (so they cannot hold the single SQLite writer connection open — Hikari pool
 * size is 1 per service), strictly sequentially, and every throwable — including one thrown by the
 * check itself — is caught. A genuinely EMPTY table counts as SUCCESS. Only a
 * missing-column / missing-table signature is reported as a failure; anything else is recorded as
 * {@code INCONCLUSIVE} so an unrelated hiccup cannot raise a false alarm. Conversely a sweep that
 * could not reach every entity is reported {@link SchemaHealth#PARTIAL} / {@code ok=false} — "we
 * could not check" is never served as "we checked and it's fine".
 */
@Component
public class SchemaSelfCheck {

    private static final Logger log = LoggerFactory.getLogger(SchemaSelfCheck.class);

    private static final String MISSING_COLUMN = "MISSING_COLUMN";
    private static final String MISSING_TABLE = "MISSING_TABLE";
    private static final String INCONCLUSIVE = "INCONCLUSIVE";

    /**
     * Substrings that mean "the mapping expects a column the physical table does not have".
     * SQLite (the platform's store) is first; the rest keep the check dialect-agnostic should a
     * service ever be pointed at another database. Matched case-insensitively against the whole
     * exception cause-chain message, because the provider wraps the driver error several deep.
     */
    private static final List<String> MISSING_COLUMN_SIGNATURES = List.of(
            "no such column",           // SQLite      — the signature of the defect above
            "unknown column",           // MySQL / MariaDB
            "column not found",         // H2
            "invalid column name",      // Oracle / SQL Server
            "undefined column");        // PostgreSQL (some drivers)

    /**
     * Substrings that mean "the mapping expects a table that is not there at all" — i.e. the
     * CREATE TABLE half of the same {@code ddl-auto=update} failure family. Reported as a failure
     * for the same reason: every query against that entity 500s at runtime. This platform maps no
     * entity onto a database view or {@code @Subselect}, so there is no benign source of it.
     */
    private static final List<String> MISSING_TABLE_SIGNATURES = List.of(
            "no such table",                 // SQLite
            "table not found",               // H2
            "invalid object name",           // SQL Server
            "table or view does not exist"); // Oracle

    /** Guard against a pathological self-referencing cause chain. */
    private static final int MAX_CAUSE_DEPTH = 12;

    private static final String REMEDY =
            "LIKELY CAUSE: a NOT NULL column (a Java primitive field: double/int/long/boolean) was "
                    + "added to an entity whose table ALREADY HAS ROWS. SQLite refuses "
                    + "'ALTER TABLE t ADD COLUMN x NOT NULL' with no default on a populated table "
                    + "(\"Cannot add a NOT NULL column with default value NULL\"); Hibernate "
                    + "ddl-auto=update logs that at WARN and startup continues, so the service looks "
                    + "healthy while every read/write of that column fails. "
                    + "REMEDY: add the column by hand with a default "
                    + "(ALTER TABLE <table> ADD COLUMN <col> <type> NOT NULL DEFAULT <value>), or map "
                    + "the field as a NULLABLE boxed type (Double/Integer/Boolean) so ddl-auto=update "
                    + "can add it, or rebuild the affected service database from an empty schema.";

    // ---- classifier self-test ------------------------------------------------------------------
    // The signature tables above are the ONLY thing standing between "schema is broken" and
    // "shrug, INCONCLUSIVE". A refactor that dropped or inverted an entry would silently turn this
    // whole guard into a rubber stamp — and no green-path test could ever notice. So the canonical
    // driver messages this platform actually produces are pinned here and re-classified on every
    // sweep. Captured verbatim from SQLite (the same texts python3's sqlite3 and the org.sqlite
    // JDBC driver surface): a populated-table ALTER rejection leaves "no such column", a failed
    // CREATE leaves "no such table", and a contended single-writer database leaves SQLITE_BUSY —
    // which must stay benign.
    private static final String CANONICAL_MISSING_COLUMN =
            "SQLGrammarException: could not prepare statement <- SQLiteException: [SQLITE_ERROR] "
                    + "SQL error or missing database (no such column: total_tokens)";
    private static final String CANONICAL_MISSING_TABLE =
            "SQLGrammarException: could not prepare statement <- SQLiteException: [SQLITE_ERROR] "
                    + "SQL error or missing database (no such table: llm_usage)";
    private static final String CANONICAL_BENIGN =
            "PersistenceException: JDBC exception <- SQLiteException: [SQLITE_BUSY] "
                    + "The database file is locked (database is locked)";

    private final ObjectProvider<EntityManagerFactory> entityManagerFactory;
    private final String serviceName;

    /**
     * Memoised outcome, written only under the {@code synchronized} publish path.
     * {@code volatile} so the unsynchronised fast-path read in {@link #current()} — and any reader
     * thread — sees the completed value.
     */
    private volatile SchemaHealth result;

    /**
     * True once the {@link ApplicationReadyEvent} sweep has published. A result computed BEFORE
     * ready is provisional (seeding {@code CommandLineRunner}s may still be contending for the
     * single connection) and must not be allowed to suppress the authoritative sweep.
     */
    private volatile boolean sweptAfterReady;

    public SchemaSelfCheck(ObjectProvider<EntityManagerFactory> entityManagerFactory,
                           @Value("${spring.application.name:unknown}") String serviceName) {
        // ObjectProvider, not a hard EntityManagerFactory dependency: helix-common is a shared
        // library, so this bean loads into anything that scans com.helix. A service without JPA
        // must still start — it reports SKIPPED rather than failing context creation.
        this.entityManagerFactory = entityManagerFactory;
        this.serviceName = serviceName == null || serviceName.isBlank() ? "unknown" : serviceName;
        this.result = null;
        this.sweptAfterReady = false;
    }

    /**
     * The authoritative sweep, once the application is up. Deliberately synchronous (the web server
     * is already accepting traffic at this point, so this delays nothing that matters) and LAST
     * among ready-listeners, so any seeding {@code CommandLineRunner} has already had its go at the
     * schema.
     *
     * <p>It OVERWRITES any provisional result that a pre-ready reader forced (the servlet container
     * accepts requests during context refresh, before the runners and before this event — a monitor
     * polling in that window would otherwise memoise a contended, INCONCLUSIVE-laden report for the
     * life of the JVM). Cannot propagate: {@link #sweepAndPublish} swallows everything.</p>
     */
    @EventListener(ApplicationReadyEvent.class)
    @Order(Ordered.LOWEST_PRECEDENCE)
    public synchronized void onApplicationReady() {
        if (sweptAfterReady) {
            return;                       // defensive: the event fires once per context
        }
        sweepAndPublish(true);
    }

    /**
     * The memoised outcome — what {@code GET /api/schema/health} returns. Repeated reads are
     * byte-stable (same {@code checkedAt}); the sweep itself is not re-run per request.
     */
    public SchemaHealth current() {
        SchemaHealth existing = this.result;
        if (existing != null) {
            return existing;
        }
        return sweepProvisionally();
    }

    /**
     * Covers the narrow race where a caller reaches the endpoint after the servlet container starts
     * accepting but before {@link ApplicationReadyEvent} is published: answer honestly now, and let
     * {@link #onApplicationReady()} replace it with the authoritative sweep. Serialised so two
     * concurrent readers cannot start two sweeps against the single-connection pool.
     */
    private synchronized SchemaHealth sweepProvisionally() {
        SchemaHealth existing = this.result;
        if (existing != null) {
            return existing;
        }
        return sweepAndPublish(false);
    }

    /**
     * Runs one sweep, memoises it and logs the outcome. MUST be called holding this object's
     * monitor. Never throws — this component may not be the reason a service is unhealthy.
     */
    private SchemaHealth sweepAndPublish(boolean afterReady) {
        SchemaHealth computed;
        try {
            computed = sweep();
        } catch (Throwable t) {
            log.warn("schema self-check could not run in {} ({}): {}",
                    serviceName, t.getClass().getSimpleName(), t.getMessage());
            computed = SchemaHealth.skipped(serviceName,
                    "self-check could not run: " + t.getClass().getSimpleName() + ": " + t.getMessage(),
                    classifierSelfTest(), Instant.now().toString());
        }
        this.result = computed;
        if (afterReady) {
            this.sweptAfterReady = true;
        }
        report(computed, afterReady);
        return computed;
    }

    // ------------------------------------------------------------------ the sweep

    private SchemaHealth sweep() {
        String classifierSelfTest = classifierSelfTest();
        EntityManagerFactory emf = this.entityManagerFactory.getIfAvailable();
        if (emf == null) {
            return SchemaHealth.skipped(serviceName, "no EntityManagerFactory in this context (no JPA)",
                    classifierSelfTest, Instant.now().toString());
        }
        Set<EntityType<?>> entityTypes = emf.getMetamodel().getEntities();
        List<EntityType<?>> ordered = new ArrayList<>(entityTypes);
        ordered.sort(Comparator.comparing(EntityType::getName));   // stable, reproducible report

        List<SchemaHealth.EntityProbeFailure> failures = new ArrayList<>();
        List<SchemaHealth.EntityProbeFailure> inconclusive = new ArrayList<>();
        int probed = 0;
        int okCount = 0;

        EntityManager em = null;
        try {
            em = emf.createEntityManager();
            for (EntityType<?> type : ordered) {
                if (em == null) {
                    break;   // could not re-open after a failure; the remainder stays UNKNOWN
                }
                probed++;
                try {
                    probe(em, type.getJavaType());
                    em.clear();          // one row at most, but keep the sweep's footprint flat
                    okCount++;
                } catch (Throwable ex) {
                    SchemaHealth.EntityProbeFailure failure = classify(type, ex);
                    if (INCONCLUSIVE.equals(failure.kind())) {
                        inconclusive.add(failure);
                    } else {
                        failures.add(failure);
                    }
                    // A failed statement can leave the session unusable, so start clean for the
                    // next entity. Read-only and sequential either way — no extra concurrency.
                    em = reopen(em, emf);
                }
            }
        } finally {
            closeQuietly(em);
        }

        // ok requires BOTH no drift AND a complete sweep. An aborted sweep (reopen failed, so the
        // remaining entities were never probed) is PARTIAL/ok=false: reporting it green would
        // recreate the very "looks healthy, is broken" state this guard exists to catch.
        boolean complete = probed == ordered.size();
        boolean clean = failures.isEmpty();
        String status = !clean ? SchemaHealth.SCHEMA_DRIFT : (complete ? SchemaHealth.OK : SchemaHealth.PARTIAL);
        String hint = switch (status) {
            case SchemaHealth.SCHEMA_DRIFT -> REMEDY;
            case SchemaHealth.PARTIAL -> "the sweep could not complete: " + probed + " of " + ordered.size()
                    + " mapped entities were probed and the remainder is UNCHECKED "
                    + "(an EntityManager could not be re-opened after a failed probe — see the log)";
            default -> null;
        };
        return new SchemaHealth(
                clean && complete,
                status,
                serviceName,
                ordered.size(),
                probed,
                okCount,
                failures.size(),
                List.copyOf(failures),
                List.copyOf(inconclusive),
                classifierSelfTest,
                hint,
                Instant.now().toString());
    }

    /**
     * The probe: {@code select e from <Entity> e} bounded to one row, via the Criteria API so the
     * entity name never has to be interpolated into JPQL. Selecting the root selects every mapped
     * basic column, which is precisely what surfaces a column that failed to migrate. No
     * transaction is opened — the query runs read-only in auto-commit.
     */
    private <T> void probe(EntityManager em, Class<T> javaType) {
        CriteriaBuilder cb = em.getCriteriaBuilder();
        CriteriaQuery<T> query = cb.createQuery(javaType);
        query.select(query.from(javaType));
        em.createQuery(query).setMaxResults(1).getResultList();   // empty result == healthy
    }

    // ------------------------------------------------------------------ classification

    /**
     * Decides whether a failed probe is real schema drift or noise.
     *
     * <p>Reasoning, made explicit because a false alarm here would be worse than no check at all:
     * the ONLY thing a probe lets us assert is "the provider/driver said the column (or table) the
     * mapping names is not there". Everything else a probe can hit — a locked database
     * ({@code SQLITE_BUSY}), a connection timeout, a converter that cannot decode a stored value,
     * an odd mapping the provider rejects at query build time — says nothing about migration and is
     * therefore recorded as {@code INCONCLUSIVE}: visible in the report, but NOT a failure and NOT
     * an alarm. An empty table never reaches this method at all; it returns an empty list and
     * counts as success.</p>
     */
    private SchemaHealth.EntityProbeFailure classify(EntityType<?> type, Throwable ex) {
        String chain = causeChainMessage(ex);
        return new SchemaHealth.EntityProbeFailure(
                type.getName(), type.getJavaType().getName(), declaredTable(type.getJavaType()),
                classifyMessage(chain), chain);
    }

    /** The signature decision, isolated from JPA so it can be exercised on a literal message. */
    static String classifyMessage(String chainMessage) {
        String lower = chainMessage == null ? "" : chainMessage.toLowerCase(Locale.ROOT);
        if (containsAny(lower, MISSING_COLUMN_SIGNATURES) || mentionsMissing(lower, "column")) {
            return MISSING_COLUMN;
        }
        if (containsAny(lower, MISSING_TABLE_SIGNATURES) || mentionsMissing(lower, "relation")) {
            return MISSING_TABLE;
        }
        return INCONCLUSIVE;
    }

    /**
     * Re-classifies the pinned canonical driver messages, so a signature table that stopped
     * recognising this platform's own errors is caught instead of quietly downgrading every real
     * failure to {@code INCONCLUSIVE}. Pure string work — no database, no I/O.
     *
     * @return {@code "OK"}, or a description of which canonical case now misclassifies
     */
    static String classifierSelfTest() {
        List<String> regressions = new ArrayList<>();
        String column = classifyMessage(CANONICAL_MISSING_COLUMN);
        if (!MISSING_COLUMN.equals(column)) {
            regressions.add("canonical SQLite missing-column message classified as " + column);
        }
        String table = classifyMessage(CANONICAL_MISSING_TABLE);
        if (!MISSING_TABLE.equals(table)) {
            regressions.add("canonical SQLite missing-table message classified as " + table);
        }
        String benign = classifyMessage(CANONICAL_BENIGN);
        if (!INCONCLUSIVE.equals(benign)) {
            regressions.add("canonical benign SQLITE_BUSY message classified as " + benign
                    + " (would raise a FALSE alarm)");
        }
        return regressions.isEmpty() ? "OK" : "FAILED: " + String.join("; ", regressions);
    }

    private static boolean containsAny(String haystack, List<String> needles) {
        for (String needle : needles) {
            if (haystack.contains(needle)) {
                return true;
            }
        }
        return false;
    }

    /**
     * PostgreSQL-style phrasing ({@code column "x" does not exist} /
     * {@code relation "t" does not exist}) — matched as a compound rule rather than a bare
     * "does not exist" substring, which on its own is far too loose to be safe.
     */
    private static boolean mentionsMissing(String lower, String noun) {
        return lower.contains(noun) && (lower.contains("does not exist") || lower.contains("doesn't exist"));
    }

    /** Flattens the whole cause chain — the driver message is usually several wrappers deep. */
    private static String causeChainMessage(Throwable ex) {
        StringBuilder sb = new StringBuilder();
        Throwable cursor = ex;
        for (int depth = 0; cursor != null && depth < MAX_CAUSE_DEPTH; depth++) {
            if (depth > 0) {
                sb.append(" <- ");
            }
            sb.append(cursor.getClass().getSimpleName()).append(": ").append(cursor.getMessage());
            Throwable next = cursor.getCause();
            if (next == cursor) {
                break;                       // self-referencing chain
            }
            cursor = next;
        }
        return sb.toString();
    }

    /** Best-effort physical table name from the {@code @Table} annotation (never from internals). */
    private static String declaredTable(Class<?> javaType) {
        for (Class<?> c = javaType; c != null && c != Object.class; c = c.getSuperclass()) {
            Table table = c.getAnnotation(Table.class);
            if (table != null && !table.name().isBlank()) {
                return table.name();
            }
        }
        return null;
    }

    // ------------------------------------------------------------------ reporting

    private void report(SchemaHealth health, boolean afterReady) {
        if (!"OK".equals(health.classifierSelfTest())) {
            // A code defect, not a data defect: the guard cannot see what it was built to see.
            log.error("schema self-check [{}]: the failure-signature classifier FAILED its own "
                    + "self-test — real schema drift may be silently downgraded to INCONCLUSIVE. {}",
                    serviceName, health.classifierSelfTest());
        }
        if (health.ok()) {
            String tail = health.inconclusive().isEmpty()
                    ? ""
                    : " (" + health.inconclusive().size() + " inconclusive, not treated as failures: "
                            + summarise(health.inconclusive()) + ")";
            log.info("schema self-check [{}]: {} — {} of {} mapped entities readable{}{}",
                    serviceName, health.status(), health.entitiesOk(), health.entitiesMapped(), tail,
                    afterReady ? "" : " (provisional: taken before the application-ready sweep)");
            return;
        }

        StringBuilder banner = new StringBuilder("\n")
                .append("================================================================================\n")
                .append("  !!  HELIX SCHEMA SELF-CHECK FAILED — ").append(serviceName)
                .append(" [").append(health.status()).append("]  !!\n")
                .append("================================================================================\n");
        if (health.failureCount() > 0) {
            banner.append("  ").append(health.failureCount()).append(" of ").append(health.entitiesMapped())
                    .append(" mapped entities CANNOT BE READ (").append(health.entitiesProbed())
                    .append(" probed). This service is UP but BROKEN:\n")
                    .append("  every request touching the entities below will fail at runtime.\n");
        } else {
            // PARTIAL: nothing is known to be broken, but the sweep did not finish, so the
            // unprobed remainder is UNKNOWN and must not be reported as healthy.
            banner.append("  Only ").append(health.entitiesProbed()).append(" of ")
                    .append(health.entitiesMapped()).append(" mapped entities were checked. The rest is ")
                    .append("UNVERIFIED —\n  this service may be UP but BROKEN.\n");
        }
        banner.append("--------------------------------------------------------------------------------\n");
        for (SchemaHealth.EntityProbeFailure f : health.failures()) {
            banner.append("  * ").append(f.entity())
                    .append(f.table() == null ? "" : " (table " + f.table() + ")")
                    .append(" [").append(f.kind()).append("]\n")
                    .append("      ").append(f.message()).append('\n');
        }
        banner.append("--------------------------------------------------------------------------------\n")
                .append("  ").append(health.hint()).append('\n')
                .append("  Inspect: GET /api/schema/health on this service.\n")
                .append("================================================================================");
        // "{}" placeholder rather than the raw string: a driver message may itself contain braces.
        log.error("{}", banner);
    }

    private static String summarise(List<SchemaHealth.EntityProbeFailure> items) {
        List<String> names = new ArrayList<>();
        for (SchemaHealth.EntityProbeFailure f : items) {
            names.add(f.entity());
        }
        return String.join(", ", names);
    }

    // ------------------------------------------------------------------ EntityManager plumbing

    private EntityManager reopen(EntityManager em, EntityManagerFactory emf) {
        closeQuietly(em);
        try {
            return emf.createEntityManager();
        } catch (Throwable t) {
            log.warn("schema self-check [{}]: could not re-open an EntityManager after a failed probe; "
                    + "the remaining entities were not probed ({})", serviceName, t.getMessage());
            return null;
        }
    }

    private static void closeQuietly(EntityManager em) {
        if (em == null) {
            return;
        }
        try {
            if (em.isOpen()) {
                em.close();
            }
        } catch (Throwable ignored) {
            // closing is best-effort; nothing here may escape into startup
        }
    }
}
