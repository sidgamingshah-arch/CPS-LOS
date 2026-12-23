-- BDB week 4 lane a (Theme Q A3): the settlement quote. One new append-only table; no existing row is touched. Each
-- quote pins the schedule version, the policy version, the price of record and a ledger fingerprint; money columns
-- hold values rounded to the currency's minor units. Twin of the PostgreSQL line (same version, same description).
CREATE TABLE settlement_quotes (id integer, quote_ref varchar(40), application_reference varchar(60) not null,
    facility_ref varchar(60) not null, currency varchar(8) not null, settlement_date date not null,
    accrual_from date not null, accrual_days integer not null, day_count_basis integer not null,
    annual_rate varchar(40) not null, prepayment_fee_rate varchar(40) not null, principal numeric(22,4) not null,
    accrued_interest numeric(22,4) not null, prepayment_fee numeric(22,4) not null, total numeric(22,4) not null,
    schedule_id bigint not null, schedule_version_no integer not null, policy_record_id bigint,
    policy_version integer, pricing_id bigint, rate_source varchar(80), engine_version varchar(40) not null,
    ledger_fingerprint varchar(64) not null, fingerprint varchar(64) not null, quoted_by varchar(120) not null,
    quoted_at timestamp not null, primary key (id));
CREATE INDEX idx_settlement_quote_facility ON settlement_quotes (application_reference, facility_ref);
