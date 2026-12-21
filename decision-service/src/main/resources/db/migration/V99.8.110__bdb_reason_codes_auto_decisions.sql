-- BDB lane a (Theme K + H.3): the governed reason codes a decision records, the automated-decision pins on a
-- credit decision, and the automated-decision evaluations (auto_decisions) and shadow records (auto_decision_shadows).
-- New nullable columns and new tables only; a legacy row reads NULL (no reason code, a person's decision).
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
ALTER TABLE credit_decisions ADD COLUMN reason_codes varchar(2000);
ALTER TABLE credit_decisions ADD COLUMN decided_by_policy varchar(200);
ALTER TABLE credit_decisions ADD COLUMN policy_pack_version integer;
ALTER TABLE credit_decisions ADD COLUMN authorised_by varchar(500);
ALTER TABLE facility_amendments ADD COLUMN reason_code varchar(60);
ALTER TABLE credit_decisions ADD COLUMN pins clob;
CREATE TABLE auto_decisions (id integer, application_reference varchar(60) not null, pack_code varchar(120) not null,
    pack_version integer not null, scheme_code varchar(80), mode varchar(30) not null, outcome varchar(30) not null,
    rule_id varchar(80), reason_codes varchar(2000), refer_reasons clob, inputs clob, pins clob,
    fingerprint varchar(64) not null, decision_id bigint, evaluated_by varchar(120), created_at timestamp,
    primary key (id));
CREATE UNIQUE INDEX ux_auto_decisions_pin on auto_decisions (application_reference, pack_code, pack_version, fingerprint);
CREATE INDEX idx_auto_decisions_ref on auto_decisions (application_reference);
CREATE TABLE auto_decision_shadows (id integer, application_reference varchar(60) not null,
    pack_code varchar(120) not null, pack_version integer not null, scheme_code varchar(80),
    would_be_outcome varchar(30) not null, rule_id varchar(80), reason_codes varchar(2000), refer_reasons clob,
    inputs clob, pins clob, fingerprint varchar(64) not null, routed_decision_id bigint, created_at timestamp,
    primary key (id));
CREATE INDEX idx_auto_shadows_ref on auto_decision_shadows (application_reference);
