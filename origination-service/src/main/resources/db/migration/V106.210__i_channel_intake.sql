-- Theme I (W3 lane a): the channel an application came through and the channel intake's own record.
-- loan_applications.source_channel is the CODE_VALUE/CHANNEL code (a person's create may name one; the intake always
-- does), source_external_ref the channel's own application reference (written only by the intake). Both nullable:
-- every existing row stays NULL (read Not stated). One application per (channel, external ref): a unique index.
-- channel_intakes is one row per accepted intake: refs, codes, hashes and verdicts only — never a name, an identifier
-- or the raw payload (no personal data). Twin of the PostgreSQL line (same version, same description):
-- scripts/check_migration_parity.py.
ALTER TABLE loan_applications ADD COLUMN source_channel varchar(40);
ALTER TABLE loan_applications ADD COLUMN source_external_ref varchar(120);
CREATE UNIQUE INDEX uq_application_source_ref ON loan_applications (source_channel, source_external_ref);
CREATE INDEX idx_application_source_channel ON loan_applications (source_channel);
CREATE TABLE channel_intakes (id integer, channel varchar(40) not null, external_ref varchar(120) not null,
    principal varchar(120) not null, payload_sha256 varchar(64) not null, application_ref varchar(60) not null,
    counterparty_ref varchar(60) not null, counterparty_id bigint, match_kind varchar(40) not null,
    possible_duplicates clob, negative_check_hit boolean default 0 not null, documents clob, warnings clob,
    received_at timestamp, primary key (id));
CREATE UNIQUE INDEX uq_channel_intake_ref ON channel_intakes (channel, external_ref);
CREATE INDEX idx_channel_intake_application ON channel_intakes (application_ref);
