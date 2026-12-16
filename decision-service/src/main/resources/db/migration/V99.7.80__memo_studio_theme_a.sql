-- V99.7.80 — Theme A: credit memo and AI drafting (memo studio, traceability, redline, quarantine,
-- renewal content, bank-format export).
--
-- Version: claimed by the Theme A unit, above every decision-service migration on disk (V99.7.49 here; the
-- integrated branch carries V99.7.52 and parallel work around V99.7.5x / V99.7.70). Flyway runs with
-- out-of-order=false and validate-on-migrate=true, so this must sort above everything a database has applied.
--
-- Shape: one NEW table plus NULLABLE ADD COLUMNs on the populated aicam_memos and proposal_commentary tables.
-- No rebuild, so no index is lost and no rowid mark moves. NULL is the truthful value on every existing row:
-- a memo requested before this release recorded no request type, documents or gap acknowledgement, and an
-- AI CAM narrative imported before it was never held and has no version history (its edits overwrote it).

-- A3: every text an AI CAM narrative has held, the AI draft first. A person's edit APPENDS a MANUAL version
-- with its reason; nothing is overwritten, so the redline of the AI draft against the current text is always
-- computable and each word's author is known.
CREATE TABLE aicam_narrative_versions (
    id integer,
    narrative_id bigint not null,
    memo_id bigint,
    version_no integer not null,
    source varchar(20) not null,
    content clob not null,
    content_sha256 varchar(64) not null,
    author varchar(120) not null,
    author_kind varchar(10) not null,
    reason varchar(2000),
    model_called boolean,
    module_version_no integer,
    flagged_count integer,
    created_at timestamp,
    primary key (id)
);
CREATE INDEX idx_aicam_nv_narrative ON aicam_narrative_versions (narrative_id);

-- A1 / A2 / A4 / A6 on the memo request.
ALTER TABLE aicam_memos ADD COLUMN request_type varchar(40);
ALTER TABLE aicam_memos ADD COLUMN request_type_basis varchar(40);
ALTER TABLE aicam_memos ADD COLUMN relationship varchar(20);
ALTER TABLE aicam_memos ADD COLUMN industry_code varchar(64);
ALTER TABLE aicam_memos ADD COLUMN derivation clob;
ALTER TABLE aicam_memos ADD COLUMN template_version integer;
ALTER TABLE aicam_memos ADD COLUMN template_basis varchar(40);
ALTER TABLE aicam_memos ADD COLUMN documents_json clob;
ALTER TABLE aicam_memos ADD COLUMN proceed_with_gaps boolean;
ALTER TABLE aicam_memos ADD COLUMN gaps_acknowledged_by varchar(120);
ALTER TABLE aicam_memos ADD COLUMN gaps_reason varchar(2000);
ALTER TABLE aicam_memos ADD COLUMN missing_information clob;

-- A4: a narrative that failed a check is HELD (status), with the checks it failed; a named person releases
-- or rewrites it.
ALTER TABLE proposal_commentary ADD COLUMN hold_reasons varchar(8000);
ALTER TABLE proposal_commentary ADD COLUMN released_by varchar(120);
ALTER TABLE proposal_commentary ADD COLUMN released_at timestamp;
ALTER TABLE proposal_commentary ADD COLUMN release_reason varchar(2000);
ALTER TABLE proposal_commentary ADD COLUMN edit_reason varchar(2000);
