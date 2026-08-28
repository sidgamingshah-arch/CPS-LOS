-- R9-H — the advanced collateral journey.
--
-- WHAT THIS MIGRATION DOES, precisely:
--
--  1. REBUILDS `collaterals` so `application_id` is NULLABLE, and adds the obligor-anchor,
--     insurance and climate-risk columns. A collateral could previously exist ONLY inside a
--     LoanApplication (`application_id bigint not null` in V1), which is exactly what blocked an
--     obligor-level asset held before / independently of any single deal. SQLite has no
--     `ALTER TABLE ... ALTER COLUMN`, so relaxing NOT NULL requires the documented
--     create-copy-drop-rename rebuild. Every pre-existing column keeps its V1 name, type and
--     nullability (`application_id` excepted), and every row is copied verbatim — ids included —
--     so existing deal-scoped collateral is byte-identical after the migration and the rowid
--     sequence continues from the same high-water mark.
--
--  2. REBUILDS `collateral_revaluations` so `application_reference` is NULLABLE. The revaluation
--     -> human-apply gate is the SOLE writer of `Collateral.market_value`; an obligor-level
--     holding has no application reference to stamp, and forcing a synthetic one there would
--     corrupt the column's meaning (and the `findByApplicationReference...` reads). Same verbatim
--     copy. `trigger` is a SQLite keyword, so it is double-quoted throughout the rebuild — the
--     stored column name is unchanged.
--
--  3. ADDS three new tables: `collateral_allocations` (one asset allocated across several
--     borrowers / deals, capped server-side at the asset's effective value),
--     `collateral_cash_margins` (cash margin lodged against a derivative exposure, with its own
--     lien/mark treatment) and `collateral_monitoring_items` (the advisory pre/post-disbursement
--     trigger register).
--
-- NOT NULL columns on the NEW tables all carry a DDL default or are populated by the inserting
-- code path; every column added to an EXISTING (populated) table is NULLABLE, so nothing here can
-- hit SQLite's refusal of `ADD COLUMN ... NOT NULL` with no default.


-- ============================================================ 1. collaterals: application_id -> NULLABLE

CREATE TABLE collaterals_r9h (
    -- V1 columns, verbatim except application_id which loses NOT NULL
    id integer,
    application_id bigint,
    collateral_type varchar(40) not null,
    created_at timestamp,
    description varchar(255) not null,
    facility_id bigint,
    haircut float not null,
    instrument_quantity float,
    instrument_ref varchar(60),
    location varchar(255),
    market_value float not null,
    owner varchar(255),
    perfection_date date,
    perfection_status varchar(30) not null,
    updated_at timestamp,
    valuation_date date,
    valuation_source varchar(255),
    -- R9-H: obligor anchor for a holding that exists outside any single deal
    counterparty_ref varchar(40),
    counterparty_name varchar(255),
    jurisdiction varchar(20),
    currency varchar(5),
    -- R9-H: insurance cover on the asset (monitored for expiry)
    insurance_policy_ref varchar(80),
    insurer_name varchar(160),
    insurance_expiry date,
    -- R9-H: climate risk — advisory until a second named human confirms it
    climate_physical_band varchar(40),
    climate_transition_band varchar(40),
    climate_hazard varchar(120),
    climate_source varchar(200),
    climate_band_domain varchar(160),
    climate_as_of date,
    climate_captured_by varchar(120),
    climate_captured_at timestamp,
    climate_confirmed_by varchar(120),
    climate_confirmed_at timestamp,
    primary key (id)
);

INSERT INTO collaterals_r9h (id, application_id, collateral_type, created_at, description, facility_id,
                             haircut, instrument_quantity, instrument_ref, location, market_value, owner,
                             perfection_date, perfection_status, updated_at, valuation_date, valuation_source)
SELECT id, application_id, collateral_type, created_at, description, facility_id,
       haircut, instrument_quantity, instrument_ref, location, market_value, owner,
       perfection_date, perfection_status, updated_at, valuation_date, valuation_source
FROM collaterals;

DROP TABLE collaterals;

ALTER TABLE collaterals_r9h RENAME TO collaterals;

-- Backfill the obligor anchor onto EXISTING deal-scoped rows. Every collateral inside a deal
-- belongs to that deal's obligor; without this, obligor-scoped reads (the 360, the obligor
-- monitoring scan) would silently see only assets created after this migration. Copied from the
-- owning application, so it is derived data, not invented: a row whose application cannot be
-- resolved is left null rather than guessed. Touches only the two columns added above.
UPDATE collaterals
   SET counterparty_ref = (SELECT a.counterparty_ref FROM loan_applications a
                            WHERE a.id = collaterals.application_id),
       counterparty_name = (SELECT a.counterparty_name FROM loan_applications a
                             WHERE a.id = collaterals.application_id)
 WHERE application_id IS NOT NULL;

-- V1 indexes, re-created identically (DROP TABLE took them with it)
CREATE INDEX idx_collateral_app on collaterals (application_id);
CREATE INDEX idx_collateral_facility on collaterals (facility_id);
-- New: obligor-level holdings are read by counterparty
CREATE INDEX idx_collateral_cp on collaterals (counterparty_ref);


-- ============================================================ 2. collateral_revaluations: application_reference -> NULLABLE

CREATE TABLE collateral_revaluations_r9h (
    id integer,
    alert_severity varchar(255),
    application_reference varchar(30),
    collateral_id bigint not null,
    confirm_status varchar(20) not null,
    created_at timestamp,
    drawn_exposure float not null,
    effective_date date,
    instrument_ref varchar(60),
    ltv_after float not null,
    ltv_before float not null,
    ltv_breached boolean not null,
    ltv_threshold float not null,
    new_market_value float not null,
    note varchar(255),
    observation_as_of date,
    observed_unit varchar(20),
    observed_unit_value float,
    previous_market_value float not null,
    reviewed_at timestamp,
    reviewed_by varchar(255),
    source_payload_version varchar(20),
    source_reference varchar(200),
    source_system varchar(40),
    source_vendor varchar(80),
    "trigger" varchar(30) not null,
    triggered_by varchar(255),
    primary key (id)
);

INSERT INTO collateral_revaluations_r9h (id, alert_severity, application_reference, collateral_id,
                                         confirm_status, created_at, drawn_exposure, effective_date,
                                         instrument_ref, ltv_after, ltv_before, ltv_breached, ltv_threshold,
                                         new_market_value, note, observation_as_of, observed_unit,
                                         observed_unit_value, previous_market_value, reviewed_at, reviewed_by,
                                         source_payload_version, source_reference, source_system, source_vendor,
                                         "trigger", triggered_by)
SELECT id, alert_severity, application_reference, collateral_id,
       confirm_status, created_at, drawn_exposure, effective_date,
       instrument_ref, ltv_after, ltv_before, ltv_breached, ltv_threshold,
       new_market_value, note, observation_as_of, observed_unit,
       observed_unit_value, previous_market_value, reviewed_at, reviewed_by,
       source_payload_version, source_reference, source_system, source_vendor,
       "trigger", triggered_by
FROM collateral_revaluations;

DROP TABLE collateral_revaluations;

ALTER TABLE collateral_revaluations_r9h RENAME TO collateral_revaluations;

CREATE INDEX idx_reval_collateral on collateral_revaluations (collateral_id);


-- ============================================================ 3. allocation register

-- One asset allocated across several borrowers / deals / facilities. The sum of the ACTIVE
-- allocations may never exceed the asset's EFFECTIVE value (market value net of haircut); that
-- cap is enforced server-side in CollateralJourneyService, not by this DDL.
CREATE TABLE collateral_allocations (
    id integer,
    collateral_id bigint not null,
    application_id bigint,
    application_reference varchar(40) not null,
    facility_id bigint,
    facility_reference varchar(40),
    counterparty_ref varchar(40),
    counterparty_name varchar(255),
    allocated_amount float not null,
    currency varchar(10),
    status varchar(20) not null,
    note varchar(400),
    allocated_by varchar(120) not null,
    allocated_at timestamp,
    last_changed_by varchar(120),
    updated_at timestamp,
    released_by varchar(120),
    released_at timestamp,
    revisions integer default 0 not null,
    primary key (id)
);
CREATE INDEX idx_colalloc_collateral on collateral_allocations (collateral_id);
CREATE INDEX idx_colalloc_app on collateral_allocations (application_reference);


-- ============================================================ 4. cash margin for derivatives

-- Cash margin is a distinct collateral SHAPE, not a property record with the fields renamed: it
-- carries the derivative it secures, the CSA it was lodged under, its lien marking and the
-- mark-to-market exposure it is measured against. The LODGED AMOUNT is deliberately NOT stored
-- here — it is the parent collateral's market_value, which moves only through the
-- revalue -> human-apply gate; duplicating it would create a second write path.
CREATE TABLE collateral_cash_margins (
    id integer,
    collateral_id bigint not null,
    margin_type varchar(30) not null,
    derivative_ref varchar(80) not null,
    derivative_product varchar(40),
    csa_reference varchar(80),
    currency varchar(10) not null,
    mark_to_market_exposure float default 0 not null,
    as_of date,
    lien_status varchar(20) not null,
    lien_reference varchar(80),
    lien_marked_by varchar(120),
    lien_marked_at timestamp,
    lien_released_by varchar(120),
    lien_released_at timestamp,
    note varchar(400),
    lodged_by varchar(120) not null,
    created_at timestamp,
    updated_at timestamp,
    primary key (id)
);
CREATE INDEX idx_colmargin_collateral on collateral_cash_margins (collateral_id);


-- ============================================================ 5. monitoring / trigger register

-- Advisory pre/post-disbursement monitoring items. A trigger RAISES A VISIBLE ITEM; it never
-- moves a figure. Thresholds are resolved from the COLLATERAL_MASTER at scan time and stamped
-- onto the row (threshold_source / threshold_value) so the item traces to the config that raised it.
CREATE TABLE collateral_monitoring_items (
    id integer,
    collateral_id bigint not null,
    counterparty_ref varchar(40),
    application_reference varchar(40),
    trigger_type varchar(40) not null,
    phase varchar(24) not null,
    severity varchar(12) not null,
    status varchar(16) not null,
    advisory boolean default 1 not null,
    threshold_source varchar(160),
    threshold_value float,
    observed_value float,
    summary varchar(500) not null,
    detail varchar(3000),
    raised_at timestamp,
    last_seen_at timestamp,
    occurrences integer default 1 not null,
    acknowledged_by varchar(120),
    acknowledged_at timestamp,
    closed_by varchar(120),
    closed_at timestamp,
    close_note varchar(400),
    updated_at timestamp,
    primary key (id)
);
CREATE INDEX idx_colmon_collateral on collateral_monitoring_items (collateral_id);
CREATE INDEX idx_colmon_status on collateral_monitoring_items (status);
CREATE INDEX idx_colmon_cp on collateral_monitoring_items (counterparty_ref);
