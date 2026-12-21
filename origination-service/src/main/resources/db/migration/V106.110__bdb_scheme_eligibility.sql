-- BDB lane a (Theme K + H.1): the product scheme a deal is originated under, and the append-only eligibility
-- assessments (each run of ELIGIBILITY_POLICY over a deal, and each person's override of a SOFT failure).
-- A nullable column and a new table only. Twin of the PostgreSQL line: scripts/check_migration_parity.py.
ALTER TABLE loan_applications ADD COLUMN scheme varchar(80);
CREATE TABLE eligibility_assessments (id integer, application_reference varchar(60) not null,
    stage varchar(30) not null, policy_key varchar(120), policy_version integer, outcome varchar(30) not null,
    results clob, inputs clob, fingerprint varchar(64), evaluated_by varchar(120) not null, evaluated_at timestamp,
    override_of_id bigint, override_reason varchar(1000), primary key (id));
CREATE INDEX idx_eligibility_ref on eligibility_assessments (application_reference);
