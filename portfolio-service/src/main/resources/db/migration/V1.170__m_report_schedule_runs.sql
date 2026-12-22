-- Theme M (scheduled report sends): one row per REPORT_SCHEDULE per period it was SENT for. The unique index on
-- (schedule_key, period) is the idempotency guarantee: a second tick, a run-now, or a second instance in the same
-- period finds the row and sends nothing (the notice outbox's own dedupe key is the second line of defence).
-- A new table only (no existing row is touched). Twin of the PostgreSQL line (same version, same description).
CREATE TABLE report_schedule_runs (id integer, schedule_key varchar(80) not null, schedule_version integer,
    report_key varchar(120) not null, dataset varchar(60), cadence varchar(20) not null, period varchar(20) not null,
    status varchar(20) not null, row_count integer, recipient_roles varchar(1000), notice_id bigint,
    ran_by varchar(120) not null, created_at timestamp not null, primary key (id));
CREATE UNIQUE INDEX uq_report_schedule_period on report_schedule_runs (schedule_key, period);
CREATE INDEX idx_report_schedule_runs_key on report_schedule_runs (schedule_key);
