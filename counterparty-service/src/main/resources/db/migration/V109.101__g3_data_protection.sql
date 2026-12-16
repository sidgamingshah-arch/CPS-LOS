-- G3 (data protection, DPDP Act 2023): the counterparty-service data-protection hub — retention sweeps (a dry run,
-- executed only on a second person's approval) and the data-subject request register (access / correction / erasure,
-- due dates, a named handler) — and helix-common's append-only act log (dp_actions). New tables only.
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
CREATE TABLE dp_retention_sweeps (id integer, reference varchar(40) not null, status varchar(20) not null,
    as_of date not null, due_rows integer default 0 not null, held_rows integer default 0 not null,
    services_not_assessed integer default 0 not null, requested_by varchar(120) not null, requested_at timestamp not null,
    note varchar(1000), decided_by varchar(120), decided_at timestamp, decision_note varchar(1000), plan clob, result clob,
    primary key (id));
CREATE UNIQUE INDEX uq_dp_sweep_ref on dp_retention_sweeps (reference);
CREATE TABLE dp_subject_requests (id integer, reference varchar(40) not null, request_type varchar(20) not null,
    subject_name varchar(200) not null, identifiers varchar(2000), channel varchar(40), details varchar(2000),
    received_on date not null, due_on date not null, status varchar(20) not null, handler varchar(120) not null,
    registered_by varchar(120) not null, registered_at timestamp not null, export_count integer default 0 not null,
    exported_at timestamp, erasure_proposed_by varchar(120), erasure_approved_by varchar(120), erasure_plan clob,
    erasure_result clob, outcome varchar(30), outcome_note varchar(2000), completed_by varchar(120), completed_at timestamp,
    primary key (id));
CREATE UNIQUE INDEX uq_dp_dsr_ref on dp_subject_requests (reference);
CREATE INDEX idx_dp_dsr_status on dp_subject_requests (status);
CREATE TABLE dp_actions (id integer, run_ref varchar(40) not null, mode varchar(20) not null,
    data_category varchar(60) not null, table_name varchar(80) not null, row_id varchar(60) not null,
    action varchar(20) not null, outcome varchar(20) not null, reason varchar(600), executed_by varchar(120) not null,
    on_behalf_of varchar(120) not null, executed_at timestamp not null, primary key (id));
CREATE INDEX idx_dp_actions_run on dp_actions (run_ref);
CREATE INDEX idx_dp_actions_row on dp_actions (table_name, row_id);
