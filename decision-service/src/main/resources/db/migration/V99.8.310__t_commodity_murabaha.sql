-- BDB week 4 lane e (Theme T2): the commodity-broker adapter for a Murabaha. commodity_trades holds one row per
-- purchase of a facility's commodity from a governed COMMODITY_BROKER (unique per reference + facility + trade number,
-- and per broker + the broker's order reference). commodity_trade_steps is the append-only record of each step
-- (ordered, accepted / rejected, purchase confirmed, ownership transferred, a differing confirmation, sold to the
-- customer, cancelled) with who, the server's time, the broker's stated time, the figures and the evidence document;
-- once_key (<trade id>:<step>) makes each one-time step land once. New tables only.
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
CREATE TABLE commodity_trades (id integer, application_reference varchar(60) not null, facility_ref varchar(60) not null,
    trade_no integer not null, broker_code varchar(60) not null, broker_order_ref varchar(120),
    client_order_id varchar(300) not null, commodity varchar(60) not null, amount numeric(24,6) not null,
    currency varchar(8) not null, status varchar(30) not null, created_by varchar(120) not null, note varchar(1000),
    created_at timestamp, updated_at timestamp, primary key (id));
CREATE UNIQUE INDEX ux_commodity_trades_no on commodity_trades (application_reference, facility_ref, trade_no);
CREATE UNIQUE INDEX ux_commodity_trades_broker_order on commodity_trades (broker_code, broker_order_ref);
CREATE TABLE commodity_trade_steps (id integer, trade_id bigint not null, application_reference varchar(60) not null,
    step varchar(40) not null, actor varchar(120) not null, actor_type varchar(20) not null,
    recorded_at timestamp not null, broker_stated_at timestamp, commodity varchar(60), quantity numeric(24,6),
    unit varchar(20), price numeric(24,6), currency varchar(8), certificate_ref varchar(120), owner varchar(200),
    evidence_document_id bigint, evidence_sha256 varchar(64), ingestion_key varchar(200), once_key varchar(80),
    detail varchar(4000), note varchar(1000), primary key (id));
CREATE UNIQUE INDEX ux_commodity_trade_steps_once on commodity_trade_steps (once_key);
CREATE INDEX idx_commodity_trade_steps_trade on commodity_trade_steps (trade_id);
