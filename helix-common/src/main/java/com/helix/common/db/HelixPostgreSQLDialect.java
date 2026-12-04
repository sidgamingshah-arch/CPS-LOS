package com.helix.common.db;

import org.hibernate.boot.model.TypeContributions;
import org.hibernate.dialect.DatabaseVersion;
import org.hibernate.dialect.PostgreSQLDialect;
import org.hibernate.dialect.PostgreSQLSqlAstTranslator;
import org.hibernate.engine.jdbc.dialect.spi.DialectResolutionInfo;
import org.hibernate.engine.spi.SessionFactoryImplementor;
import org.hibernate.query.NullPrecedence;
import org.hibernate.query.SortDirection;
import org.hibernate.service.ServiceRegistry;
import org.hibernate.sql.ast.SqlAstTranslator;
import org.hibernate.sql.ast.SqlAstTranslatorFactory;
import org.hibernate.sql.ast.spi.StandardSqlAstTranslatorFactory;
import org.hibernate.sql.ast.tree.Statement;
import org.hibernate.sql.ast.tree.expression.Expression;
import org.hibernate.sql.exec.spi.JdbcOperation;
import org.hibernate.type.descriptor.jdbc.ClobJdbcType;
import org.hibernate.type.descriptor.jdbc.spi.JdbcTypeRegistry;

import java.sql.Types;

/**
 * The PostgreSQL dialect of the {@code postgres} profile (G1): Hibernate's own {@link PostgreSQLDialect} with the
 * two differences from SQLite that would otherwise change what a screen or an API returns.
 *
 * <h3>1. {@code @Lob} strings are text, not large objects</h3>
 * <p>About sixty entity fields (memo bodies, rationales, JSON payloads behind a converter) are {@code @Lob String}.
 * Hibernate's stock Postgres dialect binds a CLOB through the JDBC LOB API, which on PgJDBC is an {@code oid}
 * large object: written to a separate store, read back by oid, and never part of a plain {@code text} column.
 * The Postgres line declares those columns {@code text} (SQLite's {@code clob} is text), so the CLOB type is bound
 * as a plain string ({@link ClobJdbcType#STRING_BINDING}) — the same value in the same column as on SQLite, with
 * no large-object store to back up, replicate or vacuum.</p>
 *
 * <h3>2. NULL sorts as the smallest value, as on SQLite</h3>
 * <p>SQLite orders NULL before every value ascending and after every value descending; Postgres does the opposite.
 * The platform has dozens of "latest X" reads ({@code findFirstBy…OrderBy…Desc}) over nullable columns, and on
 * Postgres each one would return the row whose column is NULL instead of the latest one — a decision, a rating,
 * a run silently swapped. Every ORDER BY with no explicit precedence is therefore rendered
 * {@code NULLS FIRST} ascending and {@code NULLS LAST} descending. The Postgres line declares its indexes
 * {@code NULLS FIRST}, so both directions stay index-backed.</p>
 *
 * <p>Nothing else differs: identity ids, booleans, timestamps (every mapped timestamp is an {@code Instant}, a
 * {@code timestamptz} column) and the JPQL the services use are standard.</p>
 */
public class HelixPostgreSQLDialect extends PostgreSQLDialect {

    public HelixPostgreSQLDialect() {
        super();
    }

    public HelixPostgreSQLDialect(DialectResolutionInfo info) {
        super(info);
    }

    public HelixPostgreSQLDialect(DatabaseVersion version) {
        super(version);
    }

    @Override
    public void contributeTypes(TypeContributions typeContributions, ServiceRegistry serviceRegistry) {
        super.contributeTypes(typeContributions, serviceRegistry);
        JdbcTypeRegistry registry = typeContributions.getTypeConfiguration().getJdbcTypeRegistry();
        registry.addDescriptor(Types.CLOB, ClobJdbcType.STRING_BINDING);
        registry.addDescriptor(Types.NCLOB, ClobJdbcType.STRING_BINDING);
    }

    @Override
    public SqlAstTranslatorFactory getSqlAstTranslatorFactory() {
        return new StandardSqlAstTranslatorFactory() {
            @Override
            protected <T extends JdbcOperation> SqlAstTranslator<T> buildTranslator(
                    SessionFactoryImplementor sessionFactory, Statement statement) {
                return new SqliteNullOrderTranslator<>(sessionFactory, statement);
            }
        };
    }

    /** Renders an unspecified null precedence the way SQLite orders it (NULL smallest). */
    static final class SqliteNullOrderTranslator<T extends JdbcOperation> extends PostgreSQLSqlAstTranslator<T> {

        SqliteNullOrderTranslator(SessionFactoryImplementor sessionFactory, Statement statement) {
            super(sessionFactory, statement);
        }

        @Override
        protected void visitSortSpecification(Expression sortExpression, SortDirection sortOrder,
                                              NullPrecedence nullPrecedence, boolean ignoreCase) {
            super.visitSortSpecification(sortExpression, sortOrder,
                    sqliteOrder(sortOrder, nullPrecedence), ignoreCase);
        }
    }

    /** NULL is the smallest value: first ascending, last descending — unless the query said otherwise. */
    static NullPrecedence sqliteOrder(SortDirection direction, NullPrecedence requested) {
        if (requested != null && requested != NullPrecedence.NONE) {
            return requested;
        }
        return direction == SortDirection.DESCENDING ? NullPrecedence.LAST : NullPrecedence.FIRST;
    }
}
