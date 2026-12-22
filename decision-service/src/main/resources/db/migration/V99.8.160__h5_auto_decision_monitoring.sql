-- BDB H.5: automated-decision QA sampling and drift alerts. New tables only (no existing row is touched).
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
CREATE TABLE auto_decision_qa_reviews (id integer, decision_id bigint not null, application_reference varchar(60) not null,
    pack_code varchar(120) not null, pack_version integer not null, scheme_code varchar(80), outcome varchar(30) not null,
    sample_score float not null, sample_rate float not null, sampled boolean not null, sample_basis varchar(500),
    status varchar(20) not null, reviewed_by varchar(120), reviewed_at timestamp, review_reason varchar(2000),
    decided_at timestamp, task_dedupe_key varchar(120), task_opened boolean not null, task_error varchar(1000),
    created_at timestamp, primary key (id));
CREATE UNIQUE INDEX ux_auto_qa_decision on auto_decision_qa_reviews (decision_id);
CREATE INDEX idx_auto_qa_ref on auto_decision_qa_reviews (application_reference);
CREATE INDEX idx_auto_qa_status on auto_decision_qa_reviews (status);
CREATE TABLE auto_decision_drift_alerts (id integer, dedupe_key varchar(300) not null, pack_code varchar(120) not null,
    pack_version integer not null, scheme_code varchar(80), metric varchar(60) not null, observed float,
    threshold float, window_start varchar(30), window_end varchar(30), detail clob, raised_by varchar(120),
    created_at timestamp, primary key (id));
CREATE UNIQUE INDEX ux_auto_drift_dedupe on auto_decision_drift_alerts (dedupe_key);
CREATE INDEX idx_auto_drift_pack on auto_decision_drift_alerts (pack_code);
