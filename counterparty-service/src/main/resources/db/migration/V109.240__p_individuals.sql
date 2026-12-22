-- Theme P (BDB week 3, lane d): the individuals register — business owners (UBOs), guarantors and key persons. New
-- tables only, so no existing row changes.
--   individuals            one row per identity. The name, national ID, nationality, date of birth and ID expiry are
--                          AES-GCM encrypted by EncryptedStringConverter (never in a predicate, index, order or join);
--                          id_index is a keyed HMAC match index (never a plain hash) and identity_fingerprint a keyed
--                          fingerprint of the identity fields. Both are NULL once a person is anonymised (G3), which
--                          the unique index admits, so an anonymised person can never be matched again.
--   individual_roles       a person's role on a counterparty (UBO / GUARANTOR / KEY_PERSON); ended, never deleted.
--                          One ACTIVE role per (person, counterparty, role, application scope).
--   individual_idv_checks  the per-person ID&V checks (manual document or online through the external-data hub), each
--                          pinning the identity fingerprint it was taken on.
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
CREATE TABLE individuals (id integer, reference varchar(40) not null, full_name clob, id_type varchar(40) not null,
    issuing_country varchar(2) not null, national_id clob, national_id_masked varchar(80), id_index varchar(64),
    nationality clob, date_of_birth clob, id_expiry clob, identity_fingerprint varchar(64),
    created_by varchar(120) not null, created_at timestamp not null, updated_by varchar(120), updated_at timestamp,
    corrections integer default 0 not null, primary key (id));
CREATE UNIQUE INDEX uq_individuals_reference on individuals (reference);
CREATE UNIQUE INDEX uq_individuals_identity on individuals (id_type, issuing_country, id_index);
CREATE TABLE individual_roles (id integer, individual_id bigint not null, individual_ref varchar(40) not null,
    counterparty_id bigint not null, counterparty_ref varchar(60) not null, role varchar(20) not null,
    designation varchar(60), ubo_node_key varchar(60), application_ref varchar(60),
    application_scope varchar(60) default 'ALL' not null, created_by varchar(120) not null, created_at timestamp not null,
    ended_by varchar(120), ended_at timestamp, end_reason clob, primary key (id));
CREATE INDEX idx_individual_roles_person on individual_roles (individual_id);
CREATE INDEX idx_individual_roles_cp on individual_roles (counterparty_id);
CREATE UNIQUE INDEX uq_individual_role_active on individual_roles (individual_id, counterparty_id, role, application_scope)
    WHERE ended_at IS NULL;
CREATE TABLE individual_idv_checks (id integer, individual_id bigint not null, individual_ref varchar(40) not null,
    method varchar(20) not null, status varchar(30) not null, identity_fingerprint varchar(64),
    document_id bigint, document_kind varchar(60), document_sha256 varchar(64), counterparty_id bigint,
    counterparty_ref varchar(60), domain varchar(60), provider_code varchar(120), hub_record_id bigint,
    call_uid varchar(80), evidence_sha256 varchar(64), subject_masked varchar(120), match_result varchar(60),
    expiry_mismatch boolean, facts clob, requested_by varchar(120) not null, recorded_by varchar(120) not null,
    recorded_at timestamp not null, decided_by varchar(120), decided_at timestamp, decision_reason clob,
    valid_until date, primary key (id));
CREATE INDEX idx_individual_idv_person on individual_idv_checks (individual_id);
