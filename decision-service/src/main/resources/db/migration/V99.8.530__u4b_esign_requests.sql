-- U4 lane b: e-sign requests for generated documents. esign_requests holds one signing request of one CONFIRMED / ISSUED
-- generated document through an approved ESIGN_PROVIDER: the pinned source (the confirmed html's sha256 and its DMS
-- signing copy), the pinned Signatory ids and their canonical hash, the provider / policy versions, the status and the
-- DMS ids of the evidence and the signed artefact. open_document_key (the generated document id) is set while the
-- request is open and is unique, so one document has one open request; NULL once terminal. esign_steps is append-only,
-- one row per act or answer (request_kind ESIGN; a later e-stamp table's steps would use ESTAMP), unique on
-- (request_kind, request_id, seq). Refs, codes, hashes and timestamps only: no signer name, contact detail or
-- identifier. New tables only.
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
CREATE TABLE esign_requests (id integer, request_ref varchar(40), generated_document_id bigint not null,
    execution_document_id bigint not null, execution_ref varchar(80), template_code varchar(80), source_sha256 varchar(64),
    source_document_id bigint, signer_ids clob, signers_sha256 varchar(64), method varchar(40),
    provider_code varchar(40) not null, provider_version integer, policy_version integer, status varchar(30) not null,
    status_reason varchar(2000), open_document_key varchar(40), envelope_ref varchar(64),
    attempts integer DEFAULT 0 NOT NULL, requested_by varchar(120), requested_at timestamp, claimed_at timestamp,
    sent_at timestamp, completed_at timestamp, signed_document_id bigint, signed_sha256 varchar(64),
    last_evidence_document_id bigint, redelivery_differs boolean DEFAULT 0 NOT NULL, cancelled_by varchar(120),
    cancel_reason varchar(1000), cancelled_at timestamp, applied_by varchar(120), apply_reason varchar(1000),
    applied_at timestamp, created_at timestamp, updated_at timestamp, primary key (id));
CREATE UNIQUE INDEX ux_esign_requests_ref on esign_requests (request_ref);
CREATE UNIQUE INDEX ux_esign_requests_open on esign_requests (open_document_key);
CREATE INDEX idx_esign_requests_document on esign_requests (generated_document_id);
CREATE TABLE esign_steps (id integer, request_kind varchar(10) not null, request_id bigint not null, seq integer not null,
    kind varchar(30) not null, outcome varchar(60), http_status integer, answer_sha256 varchar(64),
    evidence_document_id bigint, actor varchar(120), at timestamp, note varchar(2000), primary key (id));
CREATE UNIQUE INDEX ux_esign_steps_seq on esign_steps (request_kind, request_id, seq);
