-- G1: limit-service's governed FX table, persisted (it lived in one JVM's memory, so only ONE instance could run and
-- a restart reset it to the seed). fx_rates: one row per currency with its provenance; fx_rate_proposals: the
-- maker-checker moves; fx_day_anchors: the rate each currency's daily band is measured from. New tables only; the
-- seed is written by FxSeeder on first boot, only when fx_rates is empty.
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
CREATE TABLE fx_rates (id integer, currency varchar(3) not null, rate float not null, previous_rate float,
    method varchar(30) not null, refreshed_by varchar(120) not null, refreshed_by_roles varchar(1000),
    refreshed_at timestamp not null, approved_by varchar(120), proposal_id varchar(40), table_version bigint not null,
    primary key (id));
CREATE UNIQUE INDEX uk_fx_rates_currency on fx_rates (currency);
CREATE TABLE fx_rate_proposals (id integer, proposal_ref varchar(40) not null, currency varchar(3) not null,
    proposed_rate float not null, rate_at_proposal float, based_on_version bigint not null, move_pct float,
    reason varchar(2000) not null, proposed_by varchar(120) not null, proposed_by_roles varchar(1000),
    proposed_at timestamp not null, status varchar(20) not null, decided_by varchar(120), decided_at timestamp,
    decision_note varchar(2000), primary key (id));
CREATE UNIQUE INDEX uk_fx_rate_proposals_ref on fx_rate_proposals (proposal_ref);
CREATE INDEX idx_fx_rate_proposals_status on fx_rate_proposals (status);
CREATE TABLE fx_day_anchors (id integer, currency varchar(3) not null, anchor_day date not null,
    anchor_rate float not null, primary key (id));
CREATE UNIQUE INDEX uk_fx_day_anchors_currency on fx_day_anchors (currency);
