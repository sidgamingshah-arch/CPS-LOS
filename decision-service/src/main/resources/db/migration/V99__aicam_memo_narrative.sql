-- V99 — AI CAM writes the credit memo's narrative around CPS's figures of record (module step 4).
--
-- Version: claimed by unit 4. decision-service's highest migration on disk was V98.60
-- (committee_deciding_round) and V97 floors the service at 97. Flyway runs with out-of-order=false and
-- validate-on-migrate=true, so a migration sorting BELOW one a database has applied is a hard startup
-- failure. NOTE for the paused majors: their reserved V98.70 / V98.80 / V98.90 sort below V99, so once
-- V99 is applied anywhere they MUST be renumbered above it (e.g. V99.x) before they merge.
--
-- Shape: one new table plus NULLABLE ADD COLUMNs on the populated proposal_commentary table. No rebuild,
-- so no index is lost and no rowid mark moves. NULL is the truthful value for every existing
-- commentary row: built-in commentary with no module provenance. Every NOT NULL below is on the new
-- table only and carries a DDL default or is always written by the inserting code.

CREATE TABLE aicam_memos (
    id integer,
    application_reference varchar(30) not null,
    status varchar(20) not null default 'DRAFTING',
    requested_by varchar(120) not null,
    requested_at timestamp,
    ready_at timestamp,
    template_key varchar(80) not null,
    module_case_id varchar(64) not null,
    module_run_id varchar(64) not null,
    module_cam_id varchar(64),
    module_run_status varchar(20),
    module_model_identity varchar(120),
    model_called boolean not null default 0,
    advisory boolean not null default 1,
    package_json clob not null,
    package_sha256 varchar(64) not null,
    figures_sha256 varchar(64) not null,
    package_text clob not null,
    package_text_sha256 varchar(64) not null,
    figure_sections clob not null,
    section_plan clob,
    imported_count integer,
    rendered_by_cps_count integer,
    not_imported_count integer,
    flagged_total integer,
    module_gaps clob,
    warnings varchar(8000),
    error varchar(2000),
    closed_by varchar(120),
    closed_at timestamp,
    primary key (id)
);
CREATE INDEX idx_aicam_memos_app ON aicam_memos (application_reference);
CREATE INDEX idx_aicam_memos_module_run ON aicam_memos (module_run_id);

ALTER TABLE proposal_commentary ADD COLUMN source varchar(20);
ALTER TABLE proposal_commentary ADD COLUMN memo_id bigint;
ALTER TABLE proposal_commentary ADD COLUMN module_section_name varchar(200);
ALTER TABLE proposal_commentary ADD COLUMN module_section_order integer;
ALTER TABLE proposal_commentary ADD COLUMN module_content_sha256 varchar(64);
ALTER TABLE proposal_commentary ADD COLUMN tables_withheld integer;
ALTER TABLE proposal_commentary ADD COLUMN package_sha256 varchar(64);
ALTER TABLE proposal_commentary ADD COLUMN figures_sha256 varchar(64);
ALTER TABLE proposal_commentary ADD COLUMN figure_check varchar(20000);
ALTER TABLE proposal_commentary ADD COLUMN flagged_count integer;
ALTER TABLE proposal_commentary ADD COLUMN edited_by varchar(120);
ALTER TABLE proposal_commentary ADD COLUMN edited_at timestamp;
CREATE INDEX idx_pcomm_memo ON proposal_commentary (memo_id);
