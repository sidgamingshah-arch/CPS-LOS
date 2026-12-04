package com.helix.common.db;

import org.flywaydb.core.api.configuration.FluentConfiguration;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.autoconfigure.flyway.FlywayConfigurationCustomizer;
import org.springframework.core.io.Resource;
import org.springframework.core.io.support.PathMatchingResourcePatternResolver;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * The twin rule between a service's two Flyway lines, checked inside the service before Flyway runs (G1).
 *
 * <p>The SQLite line ({@code db/migration}) and the PostgreSQL line ({@code db/migration-postgres}) must describe the
 * same schema: the Postgres line starts with ONE {@code V<b>__postgres_baseline.sql} holding the end shape of SQLite
 * V1..b, and every SQLite migration above b has a Postgres migration of the identical version and description (and
 * vice versa). A migration that lands on one line only would leave the two deployments of one release with different
 * schemas — on the {@code postgres} profile that is a STARTUP FAILURE here, naming the missing twin, before a single
 * statement runs. On SQLite the verdict is logged (WARN) and reported, never fatal: a SQLite node is not the one
 * that would run the missing Postgres migration. {@code scripts/check_migration_parity.py} applies the same rule
 * statically (and also re-renders the baseline from the SQLite line).</p>
 */
@Component
@org.springframework.boot.autoconfigure.condition.ConditionalOnClass(name = "org.flywaydb.core.Flyway")
public class MigrationParity implements FlywayConfigurationCustomizer {

    private static final Logger log = LoggerFactory.getLogger(MigrationParity.class);
    static final String SQLITE_LINE = "db/migration";
    static final String POSTGRES_LINE = "db/migration-postgres";
    static final String BASELINE = "postgres_baseline";
    private static final Pattern NAME = Pattern.compile("^V([0-9]+(?:[._][0-9]+)*)__(.+)\\.sql$");

    /** The verdict: ok, the baseline version, the problems (empty when ok), the counts of each line. */
    public record Verdict(boolean ok, String baseline, List<String> problems, int sqliteMigrations,
                          int postgresMigrations) {
    }

    private final DatabaseVendor vendor;
    private volatile Verdict verdict;

    public MigrationParity(DatabaseVendor vendor) {
        this.vendor = vendor;
    }

    @Override
    public void customize(FluentConfiguration configuration) {
        Verdict v = current();
        if (v.ok()) {
            log.info("Flyway twin lines in parity (baseline V{}, {} SQLite / {} PostgreSQL migrations)", v.baseline(),
                    v.sqliteMigrations(), v.postgresMigrations());
            return;
        }
        String msg = "MIGRATION_PARITY: the SQLite and PostgreSQL Flyway lines of this service differ — "
                + String.join("; ", v.problems());
        if (vendor.isPostgres()) {
            throw new IllegalStateException(msg + ". Every migration needs its twin on the other line, same version"
                    + " and description (scripts/check_migration_parity.py); nothing was migrated.");
        }
        log.warn("{} (reported, not fatal on SQLite)", msg);
    }

    /** The memoised verdict (computed once from the classpath). */
    public Verdict current() {
        Verdict v = verdict;
        if (v == null) {
            v = compute();
            verdict = v;
        }
        return v;
    }

    private record M(String version, String description) {
    }

    Verdict compute() {
        List<M> sqlite;
        List<M> postgres;
        try {
            sqlite = scan(SQLITE_LINE);
            postgres = scan(POSTGRES_LINE);
        } catch (IOException e) {
            return new Verdict(false, null, List.of("the migration lines could not be read: " + e.getMessage()), 0, 0);
        }
        List<String> problems = new ArrayList<>();
        if (sqlite.isEmpty()) {
            return new Verdict(true, null, List.of(), 0, postgres.size());   // a service without a schema
        }
        List<M> baselines = postgres.stream().filter(m -> BASELINE.equals(m.description())).toList();
        if (baselines.size() != 1) {
            problems.add("the PostgreSQL line must start with exactly one V<b>__" + BASELINE + ".sql (found "
                    + baselines.size() + ")");
            return new Verdict(false, null, problems, sqlite.size(), postgres.size());
        }
        String b = baselines.get(0).version();
        Map<String, String> sq = new LinkedHashMap<>();
        for (M m : sqlite) sq.put(m.version(), m.description());
        Map<String, String> pg = new LinkedHashMap<>();
        for (M m : postgres) if (!BASELINE.equals(m.description())) pg.put(m.version(), m.description());
        if (!sq.containsKey(b)) {
            problems.add("the baseline V" + b + " names no SQLite migration");
        }
        if (!postgres.isEmpty() && !postgres.get(0).version().equals(b)) {
            problems.add("V" + postgres.get(0).version() + " sorts below the baseline V" + b + " on the PostgreSQL line");
        }
        for (Map.Entry<String, String> e : sq.entrySet()) {
            if (compareVersions(e.getKey(), b) <= 0) continue;
            String twin = pg.get(e.getKey());
            if (twin == null) {
                problems.add("SQLite V" + e.getKey() + "__" + e.getValue() + " has no PostgreSQL twin");
            } else if (!twin.equals(e.getValue())) {
                problems.add("V" + e.getKey() + " is '" + e.getValue() + "' on SQLite but '" + twin + "' on PostgreSQL");
            }
        }
        for (Map.Entry<String, String> e : pg.entrySet()) {
            if (!sq.containsKey(e.getKey())) {
                problems.add("PostgreSQL V" + e.getKey() + "__" + e.getValue() + " has no SQLite twin");
            } else if (compareVersions(e.getKey(), b) <= 0) {
                problems.add("PostgreSQL V" + e.getKey() + " is at or below the baseline V" + b);
            }
        }
        return new Verdict(problems.isEmpty(), b, List.copyOf(problems), sqlite.size(), postgres.size());
    }

    private static List<M> scan(String line) throws IOException {
        Resource[] found = new PathMatchingResourcePatternResolver(MigrationParity.class.getClassLoader())
                .getResources("classpath*:" + line + "/*.sql");
        List<M> out = new ArrayList<>();
        for (Resource r : found) {
            String name = r.getFilename();
            if (name == null) continue;
            Matcher m = NAME.matcher(name);
            if (m.matches()) out.add(new M(m.group(1), m.group(2)));
        }
        out.sort(Comparator.comparing(M::version, MigrationParity::compareVersions));
        return out;
    }

    /** Flyway's order: numeric, part by part ('1.5' < '1.13' < '2'). */
    static int compareVersions(String a, String b) {
        String[] x = a.split("[._]");
        String[] y = b.split("[._]");
        for (int i = 0; i < Math.max(x.length, y.length); i++) {
            long p = i < x.length ? Long.parseLong(x[i]) : 0;
            long q = i < y.length ? Long.parseLong(y[i]) : 0;
            if (p != q) return Long.compare(p, q);
        }
        return 0;
    }
}
