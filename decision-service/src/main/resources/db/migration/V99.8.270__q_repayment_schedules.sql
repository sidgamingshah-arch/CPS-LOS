-- BDB week 4 lane a (Theme Q): the repayment schedule of record. Two new append-only tables; no existing row is
-- touched. A version line per (application, facility): DRAFT -> ACTIVE -> SUPERSEDED, or REJECTED; at most one ACTIVE
-- version per facility. Money columns hold values rounded to the currency's minor units. Twin of the PostgreSQL line
-- (same version, same description).
CREATE TABLE repayment_schedules (id integer, application_reference varchar(60) not null,
    facility_ref varchar(60) not null, version_no integer not null, basis varchar(20) not null,
    status varchar(20) not null, method varchar(20) not null, frequency varchar(20) not null,
    principal numeric(22,4) not null, currency varchar(8) not null, annual_rate varchar(40) not null,
    rate_source varchar(80) not null, pricing_id bigint, tenor_months integer not null,
    moratorium_months integer not null, first_due_date date not null, interest_from date not null,
    policy_record_id bigint, policy_version integer, engine_version varchar(40) not null,
    fingerprint varchar(64) not null, base_version_id bigint, amendment_id bigint, proposed_by varchar(120) not null,
    proposed_at timestamp not null, decided_by varchar(120), decided_at timestamp, decision_note varchar(400),
    primary key (id));
CREATE UNIQUE INDEX ux_repayment_schedule_version ON repayment_schedules (application_reference, facility_ref, version_no);
CREATE UNIQUE INDEX ux_repayment_schedule_active ON repayment_schedules (application_reference, facility_ref) WHERE status = 'ACTIVE';
CREATE INDEX idx_repayment_schedule_amendment ON repayment_schedules (amendment_id);
CREATE TABLE repayment_schedule_rows (id integer, schedule_id bigint not null, n integer not null,
    due_date date not null, opening numeric(22,4) not null, principal numeric(22,4) not null,
    interest numeric(22,4) not null, payment numeric(22,4) not null, closing numeric(22,4) not null,
    primary key (id));
CREATE UNIQUE INDEX ux_repayment_schedule_row ON repayment_schedule_rows (schedule_id, n);
