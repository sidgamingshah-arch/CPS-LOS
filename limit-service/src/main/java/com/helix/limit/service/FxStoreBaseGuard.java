package com.helix.limit.service;

import com.helix.common.db.KeyedLock;
import com.helix.common.deployment.DeploymentDefaults;
import com.helix.common.deployment.DeploymentDefaultsEnvironmentPostProcessor;
import com.helix.limit.entity.FxStoreBase;
import com.helix.limit.repo.FxStoreBaseRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.SmartInitializingSingleton;
import org.springframework.core.env.ConfigurableEnvironment;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Clock;
import java.util.List;

/**
 * The FX base is fixed per store (U2 lane b, M7). Every base figure limit-service holds — a node's base amount, a
 * utilisation, a revaluation, a cancellation, a country / department limit compared in base — is a number in the base
 * the store was built in. A boot under another {@code helix.deployment.base-currency} would read those numbers as a
 * different currency, so it refuses to start.
 *
 * <p>Runs once all singletons exist (after Flyway, before the server listens and before {@code FxService.run} seeds),
 * in ONE transaction whose first statement is {@code KeyedLock("fx-table", "all")} — the lock every rate write takes —
 * so two instances booting together record one row:</p>
 * <ul>
 *   <li>no record, an empty store: record the configured base, {@code FIRST_BOOT};</li>
 *   <li>no record, rows present: refuse {@code FX_BASE_UNRECORDED} (the migration backfills every store it finds with
 *       rows, so this is a store whose record was removed);</li>
 *   <li>a record with another base: refuse {@code FX_BASE_MISMATCH}, naming both, writing nothing;</li>
 *   <li>more than one record: refuse {@code FX_BASE_RECORD_AMBIGUOUS}, writing nothing.</li>
 * </ul>
 */
@Component
public class FxStoreBaseGuard implements SmartInitializingSingleton {

    private static final Logger log = LoggerFactory.getLogger(FxStoreBaseGuard.class);

    /** Every table that holds a rate or a base figure (the migration's backfill reads the same list). */
    static final List<String> BASE_TABLES = List.of("fx_rates", "limit_nodes", "utilisations", "fi_transactions",
            "limit_revaluations", "limit_eod_runs", "limit_cancellations", "country_limits", "department_limits");

    private final FxStoreBaseRepository records;
    private final JdbcTemplate jdbc;
    private final KeyedLock keyedLock;
    private final TransactionTemplate tx;
    private final ConfigurableEnvironment environment;
    private final Clock clock = Clock.systemUTC();

    public FxStoreBaseGuard(FxStoreBaseRepository records, JdbcTemplate jdbc, KeyedLock keyedLock,
                            PlatformTransactionManager txManager, ConfigurableEnvironment environment) {
        this.records = records;
        this.jdbc = jdbc;
        this.keyedLock = keyedLock;
        this.tx = new TransactionTemplate(txManager);
        this.environment = environment;
    }

    @Override
    public void afterSingletonsInstantiated() {
        String configured = DeploymentDefaults.baseCurrency();
        tx.executeWithoutResult(status -> {
            keyedLock.lock("fx-table", "all");
            List<FxStoreBase> rows = records.findAll();
            if (rows.size() > 1) {
                throw new IllegalStateException("FX_BASE_RECORD_AMBIGUOUS: fx_store_base holds " + rows.size()
                        + " rows (" + rows.stream().map(r -> r.getBaseCurrency() + " " + r.getBaseSource()).toList()
                        + "); a store is built in ONE base currency. Nothing was written; remove the row that is not"
                        + " this store's before starting it");
            }
            if (rows.isEmpty()) {
                String populated = firstPopulatedTable();
                if (populated != null) {
                    throw new IllegalStateException("FX_BASE_UNRECORDED: this store holds rows (" + populated
                            + ") but records no FX base (fx_store_base is empty), so the base its figures are in cannot"
                            + " be stated. Nothing was written; restore the fx_store_base row from the store's backup");
                }
                FxStoreBase r = new FxStoreBase();
                r.setBaseCurrency(configured);
                r.setBaseSource(FxStoreBase.SOURCE_FIRST_BOOT);
                r.setRecordedAt(clock.instant());
                records.save(r);
                log.info("FX store base recorded: {} (FIRST_BOOT)", configured);
                return;
            }
            FxStoreBase r = rows.get(0);
            if (!configured.equals(r.getBaseCurrency())) {
                throw new IllegalStateException("FX_BASE_MISMATCH: this store was built in " + r.getBaseCurrency()
                        + " (fx_store_base, " + r.getBaseSource() + ") but " + DeploymentDefaults.KEY_BASE_CURRENCY
                        + " is " + configured + " (" + DeploymentDefaultsEnvironmentPostProcessor.describeOrigin(
                        environment, DeploymentDefaults.KEY_BASE_CURRENCY) + "). Every base figure in the store is in "
                        + r.getBaseCurrency() + ", so the FX base is fixed for this store. Nothing was written; start it"
                        + " with " + DeploymentDefaults.KEY_BASE_CURRENCY + "=" + r.getBaseCurrency());
            }
        });
    }

    private String firstPopulatedTable() {
        for (String t : BASE_TABLES) {
            List<Integer> one = jdbc.queryForList("SELECT 1 FROM " + t + " LIMIT 1", Integer.class);
            if (!one.isEmpty()) return t;
        }
        return null;
    }

    /** The recorded base, its source and time (the read-only {@code GET /api/limits/eod/fx/base}). */
    public FxStoreBase record() {
        List<FxStoreBase> rows = records.findAll();
        return rows.size() == 1 ? rows.get(0) : null;
    }
}
