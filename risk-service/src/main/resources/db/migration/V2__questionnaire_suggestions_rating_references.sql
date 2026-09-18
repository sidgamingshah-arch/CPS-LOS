-- R9-F: guided dynamic questionnaire — ADVISORY ETB auto-fill suggestions, and the
-- risk-entity MANUAL REFERENCE recorded against a rating.
--
-- Both are NEW tables, so there is no ALTER over populated rows here and therefore no
-- "NOT NULL with no default" hazard. The DDL style deliberately matches V1 (which was
-- generated from the SQLite community dialect): an identity primary key is declared
-- `id integer` with a trailing `primary key (id)` so SQLite treats it as a rowid alias
-- and autoincrement works.
--
-- questionnaire_suggestions is the advisory table the SCORER NEVER READS: an auto-fill
-- proposal lives here until a named human confirms it, at which point the confirmation
-- writes a real row into model_answers (source HUMAN). That separation is what makes the
-- "authoritative grade byte-identical until a human confirms" invariant structural rather
-- than a matter of care.

CREATE TABLE questionnaire_suggestions (id integer, advisory boolean not null, application_reference varchar(30) not null, confidence float not null, created_at timestamp, decided_at timestamp, decided_by varchar(80), decision_note varchar(400), grade_snapshot varchar(5), instance_id bigint not null, item_field_key varchar(60), item_index integer, pd_snapshot float not null, provenance_detail varchar(600), provenance_kind varchar(30) not null, provenance_ref varchar(200), question_key varchar(60) not null, section_key varchar(40) not null, status varchar(16) not null, suggested_value varchar(1000), updated_at timestamp, primary key (id));
CREATE TABLE rating_references (id integer, advisory boolean not null, application_reference varchar(30) not null, created_at timestamp, grade_snapshot varchar(5), justification varchar(2000) not null, model_score_snapshot float not null, pd_snapshot float not null, rating_id bigint, recorded_by varchar(80) not null, reference_as_of date, reference_label varchar(200), reference_source varchar(160), reference_type varchar(40) not null, reference_value varchar(200), status varchar(16) not null, updated_at timestamp, withdrawal_reason varchar(400), withdrawn_at timestamp, withdrawn_by varchar(80), primary key (id));

CREATE INDEX idx_qsuggestion_app on questionnaire_suggestions (application_reference);
CREATE INDEX idx_qsuggestion_instance on questionnaire_suggestions (instance_id);
CREATE INDEX idx_qsuggestion_status on questionnaire_suggestions (status);
CREATE INDEX idx_ratingref_app on rating_references (application_reference);
CREATE INDEX idx_ratingref_status on rating_references (status);
