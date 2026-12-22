-- BDB week 2 lane a (H.4): override / appeal of an AUTOMATED decline, and the release of the applicant's held notice.
-- credit_decisions gains two nullable links (the human route that supersedes an automated decline names it; the
-- automated row is never edited). New tables only otherwise; a legacy row reads NULL.
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
ALTER TABLE credit_decisions ADD COLUMN supersedes_decision_id bigint;
ALTER TABLE credit_decisions ADD COLUMN auto_reversal_id bigint;
CREATE TABLE auto_decision_reversals (id integer, application_reference varchar(60) not null,
    decision_id bigint not null, kind varchar(20) not null, status varchar(30) not null,
    requested_by varchar(120) not null, requested_outcome varchar(40), reason varchar(2000) not null,
    reason_code varchar(60), pack_code varchar(120), pack_version integer, window_days integer,
    window_ends_at timestamp, required_authority varchar(60), doa_rule varchar(1000), committee_mode boolean,
    qualifying_role varchar(60), doa_evaluation clob, routed_decision_id bigint, failure_reason varchar(1000),
    created_at timestamp, closed_at timestamp, primary key (id));
CREATE INDEX idx_auto_reversals_ref on auto_decision_reversals (application_reference);
CREATE INDEX idx_auto_reversals_decision on auto_decision_reversals (decision_id);
CREATE TABLE applicant_notice_releases (id integer, application_reference varchar(60) not null,
    decision_id bigint not null, released_by varchar(120) not null, reason varchar(2000) not null,
    notice_id bigint, outcome varchar(400), released_at timestamp, primary key (id));
CREATE UNIQUE INDEX ux_applicant_notice_release_decision on applicant_notice_releases (decision_id);
