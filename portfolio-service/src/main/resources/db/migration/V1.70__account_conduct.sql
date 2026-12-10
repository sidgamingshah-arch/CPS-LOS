-- Roadmap D2: the core-banking account-conduct feed.
--
-- WHAT. One NEW table; no existing table is touched (no index lost, no rowid high-water mark moved):
--   * account_conduct_values — one row per (obligor, account, period, governed metric) value delivered by the core-
--     banking system through the canonical Envelope -> Connector -> IngestionGuard path (idempotent on
--     (CORE_BANKING, 'ACCOUNT_CONDUCT/' || idempotencyKey) in ingestion_records). The metric's unit is copied from
--     the governed ACCOUNT_CONDUCT_METRIC record at ingestion, so a later edit of the master never re-labels a value
--     already received. A numeric unit carries numeric_value, a CODE unit (an SMA / NPA classification) code_value.
--     A later delivery for the same account, period and metric RESTATES the earlier value: both rows are kept, the
--     earlier one marked RESTATED with the key that restated it.
--
-- SHAPE. Every NOT NULL column carries a DDL default or is always written by the inserting code. No column name is a
--   SQLite keyword.
--
-- VERSION. V1.70 — strictly above portfolio-service's highest on this base (V1.5), dotted to leave room beneath for
--   parallel units.

CREATE TABLE account_conduct_values (
    id                integer,
    counterparty_ref  varchar(40) not null,
    account_ref       varchar(60) not null,
    facility_ref      varchar(60),
    currency          varchar(3),
    period_start      date not null,
    period_end        date not null,
    period_label      varchar(40),
    metric_code       varchar(60) not null,
    unit              varchar(20) not null,
    numeric_value     float,
    code_value        varchar(40),
    ingestion_key     varchar(200) not null,
    vendor            varchar(80),
    payload_version   varchar(20),
    received_by       varchar(120),
    received_at       timestamp,
    status            varchar(20) not null default 'CURRENT',
    restated_at       timestamp,
    restated_by_key   varchar(200),
    primary key (id)
);
CREATE INDEX idx_conduct_cp ON account_conduct_values (counterparty_ref);
CREATE INDEX idx_conduct_account_period ON account_conduct_values (account_ref, period_end);
