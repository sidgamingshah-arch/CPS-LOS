package com.helix.common.db;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.context.config.ConfigDataEnvironmentPostProcessor;
import org.springframework.boot.env.EnvironmentPostProcessor;
import org.springframework.core.Ordered;
import org.springframework.core.env.ConfigurableEnvironment;

import java.util.Arrays;
import java.util.Locale;

/**
 * Selects the database profile from ONE environment variable (G1): {@code HELIX_DB}.
 *
 * <ul>
 *   <li>unset, blank or {@code sqlite} — nothing changes: the service runs on its SQLite file under
 *       {@code HELIX_DATA_DIR}, exactly as every service always has (the default for dev, tests and the demo);</li>
 *   <li>{@code postgres} — activates the Spring profile {@code postgres}: the service's own
 *       {@code application-postgres.yml}, which imports helix-common's shared {@code helix-db-postgres.yml}
 *       (datasource from {@code HELIX_DB_URL} / {@code HELIX_DB_USER} / {@code HELIX_DB_PASSWORD}, the service's own
 *       schema, a governed pool size, the Postgres Flyway line {@code db/migration-postgres}, the Postgres dialect);</li>
 *   <li>anything else — the service REFUSES TO START, naming the accepted values. A typo must never fall back to
 *       SQLite silently: a production node that believes it writes to the clustered database while it writes to a
 *       local file is the worst outcome this switch can have.</li>
 * </ul>
 *
 * <p>Activating the profile directly ({@code SPRING_PROFILES_ACTIVE=postgres}) works too; combining it with
 * {@code HELIX_DB=sqlite} is refused for the same reason as a typo.</p>
 *
 * <p>Runs BEFORE {@link ConfigDataEnvironmentPostProcessor}, so the profile is active when the profile-specific
 * configuration files are resolved.</p>
 */
public class DatabaseProfileEnvironmentPostProcessor implements EnvironmentPostProcessor, Ordered {

    public static final String SWITCH = "HELIX_DB";
    public static final String PROFILE = "postgres";

    @Override
    public int getOrder() {
        return ConfigDataEnvironmentPostProcessor.ORDER - 1;
    }

    @Override
    public void postProcessEnvironment(ConfigurableEnvironment environment, SpringApplication application) {
        String raw = environment.getProperty(SWITCH);
        String value = raw == null ? "" : raw.strip().toLowerCase(Locale.ROOT);
        boolean profileAlready = Arrays.stream(environment.getActiveProfiles()).anyMatch(PROFILE::equals)
                || String.valueOf(environment.getProperty("spring.profiles.active", "")).contains(PROFILE);
        switch (value) {
            case "", "sqlite" -> {
                if (profileAlready && value.equals("sqlite")) {
                    throw new IllegalStateException("HELIX_DB=sqlite but the '" + PROFILE + "' Spring profile is active:"
                            + " choose one database (unset the profile, or set HELIX_DB=postgres)");
                }
            }
            case "postgres", "postgresql" -> {
                if (!profileAlready) {
                    environment.addActiveProfile(PROFILE);
                }
            }
            default -> throw new IllegalStateException("HELIX_DB='" + raw + "' is not a database this platform runs on:"
                    + " use 'sqlite' (the default, one file per service) or 'postgres' (the production profile)."
                    + " The service does not start rather than fall back to SQLite.");
        }
    }
}
