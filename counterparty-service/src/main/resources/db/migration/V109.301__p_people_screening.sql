-- Theme P (BDB week 4, lane d, P2a): per-person screening through the external data hub's SCREENING_RT_PERSON domain.
--   individual_screenings   append-only: one row per screening a named person asked for a person on ONE counterparty,
--                           pinning the hub record, call and evidence it was attributed to, the identity fingerprint it
--                           was taken on (a correction makes it STALE; NULL once G3 anonymises the row), the masked subject the call log holds (never the
--                           clear name), the result (CLEAR / MATCH) and how many hits landed. The person's screening
--                           state is derived at read time from the latest row and its record's hits.
--   screening_hits.external_record_id  nullable: the hub record a hit landed from (NULL on every existing hit and on
--                           every hit the vendor feed lands, so their JSON is byte-identical).
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
CREATE TABLE individual_screenings (id integer, individual_id bigint not null, individual_ref varchar(40) not null,
    counterparty_id bigint not null, counterparty_ref varchar(40) not null, domain varchar(60) not null,
    provider_code varchar(80), hub_record_id bigint not null, call_uid varchar(80), evidence_sha256 varchar(64),
    subject_masked varchar(120), identity_fingerprint varchar(64), result varchar(12) not null,
    match_count integer not null, outcome varchar(20) not null, requested_by varchar(120) not null,
    recorded_at timestamp not null, primary key (id));
CREATE INDEX idx_individual_screenings_person on individual_screenings (individual_id, counterparty_id);
ALTER TABLE screening_hits ADD COLUMN external_record_id bigint;
CREATE INDEX idx_screening_hits_external_record on screening_hits (external_record_id);
