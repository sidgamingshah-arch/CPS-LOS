-- U4 lane e: a person's consumer-bureau report through the external data hub's personFacts domain.
--   individual_bureau_checks   append-only: one row per bureau report a named person asked for a person on ONE
--                              counterparty, pinning the hub record, call (unique) and evidence it was attributed to, the
--                              identity fingerprint it was taken on (NULL once G3 anonymises the row), the consent record
--                              (key + version) it was asked under, the masked subject the call log holds (never the clear
--                              ID), the record's result status and its facts, copied.
--   external_data_records.subject_kind   nullable: INDIVIDUAL on a person's bureau report (no hub view shows its facts);
--                              NULL on every existing record and every counterparty record, so their JSON is byte-identical.
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
CREATE TABLE individual_bureau_checks (id integer, individual_id bigint not null, individual_ref varchar(40) not null,
    counterparty_id bigint not null, counterparty_ref varchar(40) not null, policy_version integer, id_type varchar(40), domain varchar(60) not null,
    provider_code varchar(80), hub_record_id bigint not null, call_uid varchar(80) not null, evidence_sha256 varchar(64),
    evidence_stored_doc_id bigint, as_of date,
    subject_masked varchar(120), identity_fingerprint varchar(64), consent_key varchar(120), consent_version integer,
    result_status varchar(20) not null, facts varchar(60000), requested_by varchar(120) not null,
    recorded_at timestamp not null, primary key (id));
CREATE INDEX ix_individual_bureau_checks_person on individual_bureau_checks (individual_id, counterparty_id, id);
CREATE UNIQUE INDEX ux_individual_bureau_checks_call on individual_bureau_checks (call_uid);
ALTER TABLE external_data_records ADD COLUMN subject_kind varchar(20);
