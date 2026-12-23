-- Theme P (BDB week 4, lane d, P1b): absorbing people already named elsewhere into the individuals register. New table
-- only, so no existing row changes.
--   individual_absorptions  append-only decisions on a candidate (a profile key person or PROMOTER shareholder, an
--                           unlinked PERSON node of the UBO graph, or an origination deal guarantor that is not a
--                           counterparty): OPEN (reopened), LINKED (with the person and role) or DISMISSED. The candidate
--                           is keyed by a keyed HMAC fingerprint of its source's natural key (source_key, 64 hex), never
--                           a name; the dismiss / reopen reason is AES-GCM encrypted by EncryptedStringConverter. The
--                           latest row per (counterparty, source kind, source key) is the candidate's state.
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
CREATE TABLE individual_absorptions (id integer, counterparty_id bigint not null, source_kind varchar(30) not null,
    source_key varchar(64) not null, outcome varchar(12) not null, individual_id bigint, role_id bigint,
    application_ref varchar(60), reason clob, decided_by varchar(120) not null, decided_at timestamp not null,
    primary key (id));
CREATE INDEX idx_individual_absorptions_source on individual_absorptions (counterparty_id, source_kind, source_key);
