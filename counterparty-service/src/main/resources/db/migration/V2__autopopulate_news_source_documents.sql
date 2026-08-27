-- R9-K: auto-populate from source systems, inbound DMS provenance, and the news / adverse-media feed.
--
-- Three NEW tables (no ALTER, so no "ADD COLUMN ... NOT NULL without a default" hazard — a fresh
-- CREATE TABLE has no existing rows to break):
--
--   sourced_profile_fields  one ADVISORY borrower-profile field auto-populated from a source system
--                           (corporate registry / GST-tax / credit bureau) with PER-FIELD provenance.
--                           status = PENDING | ACCEPTED | REJECTED | SUPERSEDED; only ACCEPTED has
--                           ever touched the authoritative counterparties row.
--   news_signals            one news / adverse-media item raised for named-human review. Strictly
--                           separate from screening_hits: nothing here creates, clears or reopens a
--                           screening hit, and nothing here moves a rating, grade or KYC state.
--   source_document_links   provenance + linkage for a document FETCHED from a source system. The
--                           bytes live in the existing helix-common DMS (stored_document + the active
--                           DocumentStore backend); this row only records which source they came from.
--
-- suggested_value / prior_value / headline / summary_text / review_note carry third-party free text
-- that can hold PII, and none of them participates in a query, dedup, join, ordering or index — so
-- they are AES-256-GCM encrypted at rest via EncryptedStringConverter (same pattern as
-- screening_hits.matched_name and covenant_extractions.source_text). The stored value is Base64
-- ciphertext (12-byte IV + plaintext + 16-byte GCM tag, Base64 => ~1.4x the plaintext), so every
-- such column is declared at ~2x the plaintext cap the writing code enforces: suggested_value /
-- prior_value are clipped to 1000 chars (the widest whitelisted profile column) into varchar(2000),
-- headline to 1000 into varchar(2000), review_note to 1000 into varchar(2000), and summary_text is
-- an unbounded clob.
--
-- No new IngestionRecord/ExportBatch schema is needed: the shared ingestion guard stores the
-- SourceSystem as a plain string, so the new NEWS_MEDIA value needs no DDL.

CREATE TABLE sourced_profile_fields (id integer, advisory boolean not null, counterparty_id bigint not null, counterparty_reference varchar(40) not null, created_at timestamp, evidence varchar(400), field_key varchar(60) not null, payload_version varchar(40), prior_value varchar(2000), retrieved_at timestamp, review_note varchar(2000), reviewed_at timestamp, reviewed_by varchar(120), simulated boolean not null, source_reference varchar(120), source_system varchar(40) not null, source_vendor varchar(80), status varchar(16) not null, suggested_by varchar(120), suggested_value varchar(2000), primary key (id));
CREATE TABLE news_signals (id integer, advisory boolean not null, category varchar(40), counterparty_id bigint not null, counterparty_reference varchar(40) not null, created_at timestamp, headline varchar(2000) not null, ingested_by varchar(120), payload_version varchar(40), published_on date, publisher varchar(200), relevance float not null, retrieved_at timestamp, review_note varchar(2000), review_status varchar(30) not null, reviewed_at timestamp, reviewed_by varchar(120), sentiment varchar(20), simulated boolean not null, source_reference varchar(120), source_system varchar(40) not null, source_vendor varchar(80), summary_text clob, url varchar(500), primary key (id));
CREATE TABLE source_document_links (id integer, advisory boolean not null, content_type varchar(160), counterparty_id bigint not null, counterparty_reference varchar(40) not null, created_at timestamp, doc_type varchar(60) not null, filename varchar(260) not null, ingested_by varchar(120), payload_version varchar(40), retrieved_at timestamp, sha256 varchar(64), simulated boolean not null, size_bytes bigint not null, source_reference varchar(120), source_system varchar(40) not null, source_vendor varchar(80), stored_document_id bigint not null, primary key (id));

CREATE INDEX idx_srcfield_cp on sourced_profile_fields (counterparty_id, status);
CREATE INDEX idx_news_cp on news_signals (counterparty_id, review_status);
CREATE INDEX idx_srcdoc_cp on source_document_links (counterparty_id);
