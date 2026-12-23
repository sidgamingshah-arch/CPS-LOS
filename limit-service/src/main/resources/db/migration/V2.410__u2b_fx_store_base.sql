-- U2 lane b (M7): the FX base a store was built in, recorded once (FxStoreBaseGuard). Until this change the base was the
-- constant INR, so a store that already holds a rate or a base figure was built in INR: the backfill states that fact as
-- ('INR', 'PRE_EXISTING', NULL). A fresh store gets no row here; the guard records the configured base on its first boot
-- (FIRST_BOOT). The tables that hold a rate or a base figure: fx_rates, limit_nodes, utilisations, fi_transactions
-- (base_amount), limit_revaluations (old_base / new_base), limit_eod_runs (revaluation_delta_base), limit_cancellations
-- (base_amount), and country_limits / department_limits (their limits are compared with a base amount).
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
CREATE TABLE fx_store_base (id integer, base_currency varchar(3) not null, base_source varchar(40) not null,
    recorded_at timestamp, primary key (id));
INSERT INTO fx_store_base (base_currency, base_source, recorded_at)
SELECT 'INR', 'PRE_EXISTING', NULL
WHERE EXISTS (SELECT 1 FROM fx_rates) OR EXISTS (SELECT 1 FROM limit_nodes) OR EXISTS (SELECT 1 FROM utilisations)
   OR EXISTS (SELECT 1 FROM fi_transactions) OR EXISTS (SELECT 1 FROM limit_revaluations)
   OR EXISTS (SELECT 1 FROM limit_eod_runs) OR EXISTS (SELECT 1 FROM limit_cancellations)
   OR EXISTS (SELECT 1 FROM country_limits) OR EXISTS (SELECT 1 FROM department_limits);
