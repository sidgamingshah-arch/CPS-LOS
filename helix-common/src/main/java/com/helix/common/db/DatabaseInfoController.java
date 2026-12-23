package com.helix.common.db;

import jakarta.persistence.EntityManagerFactory;
import org.hibernate.engine.spi.SessionFactoryImplementor;
import org.hibernate.metamodel.MappingMetamodel;
import org.hibernate.persister.entity.EntityPersister;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.sql.Types;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Read-only facts about the store this service runs on (G1) — auto-exposed in every service, like
 * {@code /api/schema/health}.
 *
 * <ul>
 *   <li>{@code GET /api/schema/database} — vendor, schema, Flyway line, pool bound and the twin-line parity verdict;</li>
 *   <li>{@code GET /api/schema/entity-columns} — ENTITY BY ENTITY, the table and every column the mapping reads and
 *       writes, with its type family and whether the mapping allows NULL. This is the entity view the
 *       schema-equivalence check of {@code scripts/e2e_postgres_profile.py} compares with each store's physical
 *       schema (SQLite's sqlite_master, PostgreSQL's information_schema): the same columns must exist on both, in a
 *       type family the attribute can be read from. {@code SchemaSelfCheck} proves each entity can be SELECTed; this
 *       proves each column is the right kind on both stores.</li>
 * </ul>
 *
 * <p>Nothing here writes, opens a transaction or touches a connection (the metamodel is in memory).</p>
 */
@RestController
@RequestMapping("/api/schema")
public class DatabaseInfoController {

    private final DatabaseVendor vendor;
    private final ObjectProvider<MigrationParity> parity;
    private final ObjectProvider<EntityManagerFactory> emf;
    private final String service;
    private final String flywayLocations;
    private final String poolMax;
    private final ObjectProvider<com.helix.common.cache.ClusterCacheInvalidation> cacheBus;

    public DatabaseInfoController(DatabaseVendor vendor, ObjectProvider<MigrationParity> parity,
                                  ObjectProvider<EntityManagerFactory> emf,
                                  ObjectProvider<com.helix.common.cache.ClusterCacheInvalidation> cacheBus,
                                  @Value("${spring.application.name:unknown}") String service,
                                  @Value("${spring.flyway.locations:}") String flywayLocations,
                                  @Value("${spring.datasource.hikari.maximum-pool-size:}") String poolMax) {
        this.vendor = vendor;
        this.parity = parity;
        this.emf = emf;
        this.service = service;
        this.flywayLocations = flywayLocations;
        this.poolMax = poolMax;
        this.cacheBus = cacheBus;
    }

    @GetMapping("/database")
    public Map<String, Object> database() {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("service", service);
        out.put("vendor", vendor.kind().name());
        out.put("schema", vendor.schema());
        out.put("flywayLocations", flywayLocations);
        out.put("poolMaximum", poolMax.isBlank() ? null : poolMax);
        out.put("concurrencyGuards", vendor.isPostgres() ? "DATABASE_ADVISORY_LOCKS" : "SINGLE_WRITER_CONNECTION");
        out.put("keyedLockNamespaces", List.copyOf(KeyedLock.namespaces()));
        // Theme S F4: the cluster cache-invalidation bus, on PostgreSQL only (no key on SQLite or with the bus off).
        com.helix.common.cache.ClusterCacheInvalidation bus = cacheBus.getIfAvailable();
        Map<String, Object> busStatus = bus == null ? null : bus.status();
        if (busStatus != null) out.put("cacheInvalidation", busStatus);
        MigrationParity p = parity.getIfAvailable();
        if (p != null) {
            MigrationParity.Verdict v = p.current();
            Map<String, Object> pv = new LinkedHashMap<>();
            pv.put("ok", v.ok());
            pv.put("postgresBaseline", v.baseline());
            pv.put("sqliteMigrations", v.sqliteMigrations());
            pv.put("postgresMigrations", v.postgresMigrations());
            pv.put("problems", v.problems());
            out.put("migrationParity", pv);
        }
        return out;
    }

    /** One mapped column of one entity. */
    public record EntityColumn(String table, String column, String family, int jdbcTypeCode, boolean nullable) {
    }

    /** One entity: its name and its columns, in mapping order. */
    public record EntityColumns(String entity, String table, List<EntityColumn> columns) {
    }

    @GetMapping("/entity-columns")
    public List<EntityColumns> entityColumns() {
        EntityManagerFactory f = emf.getIfAvailable();
        if (f == null) return List.of();
        MappingMetamodel mm = f.unwrap(SessionFactoryImplementor.class).getMappingMetamodel();
        List<EntityColumns> out = new ArrayList<>();
        mm.forEachEntityDescriptor(p -> out.add(describe(p)));
        out.sort(Comparator.comparing(EntityColumns::entity));
        return out;
    }

    private static EntityColumns describe(EntityPersister p) {
        List<EntityColumn> cols = new ArrayList<>();
        String table = p instanceof org.hibernate.persister.entity.AbstractEntityPersister a ? a.getTableName() : null;
        org.hibernate.metamodel.mapping.SelectableConsumer add = (i, s) -> {
            if (s.isFormula()) return;
            if (cols.stream().anyMatch(c -> c.column().equals(s.getSelectionExpression())
                    && c.table().equals(s.getContainingTableExpression()))) return;
            int code = s.getJdbcMapping().getJdbcType().getDefaultSqlTypeCode();
            cols.add(new EntityColumn(s.getContainingTableExpression(), s.getSelectionExpression(), family(code), code,
                    s.isNullable()));
        };
        // The identifier first (forEachSelectable walks the attributes), then every mapped attribute column.
        p.getIdentifierMapping().forEachSelectable(add);
        p.forEachSelectable(add);
        return new EntityColumns(p.getEntityName(), table, cols);
    }

    /** The type family of a JDBC / Hibernate SqlTypes code — the same families the twin-line scripts use. */
    static String family(int code) {
        return switch (code) {
            case Types.BIGINT, Types.INTEGER, Types.SMALLINT, Types.TINYINT -> "integer";
            case Types.DOUBLE, Types.FLOAT, Types.REAL -> "float";
            case Types.BOOLEAN, Types.BIT -> "boolean";
            case Types.TIMESTAMP, Types.TIMESTAMP_WITH_TIMEZONE, 3003 /* SqlTypes.TIMESTAMP_UTC */,
                 3004 /* SqlTypes.INSTANT */ -> "timestamp";
            case Types.DATE -> "date";
            case Types.TIME, Types.TIME_WITH_TIMEZONE, 3007 /* SqlTypes.TIME_UTC */ -> "time";
            case Types.NUMERIC, Types.DECIMAL -> "numeric";
            case Types.BINARY, Types.VARBINARY, Types.LONGVARBINARY, Types.BLOB, 4003 /* LONG32VARBINARY */ -> "binary";
            case Types.CHAR, Types.VARCHAR, Types.LONGVARCHAR, Types.CLOB, Types.NCHAR, Types.NVARCHAR,
                 Types.LONGNVARCHAR, Types.NCLOB, 4001 /* LONG32VARCHAR */, 4002 /* LONG32NVARCHAR */,
                 6000 /* SqlTypes.ENUM */, 6001 /* NAMED_ENUM */ -> "text";
            default -> "other:" + code;
        };
    }
}
