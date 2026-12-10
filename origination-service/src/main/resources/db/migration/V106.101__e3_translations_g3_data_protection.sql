-- E3 (cross-lingual document AI): one machine translation per row, ADVISORY — the deal document's blocks with their
-- originals, translations (or why there is none), glossary outcomes, figure checks and a deterministic confidence;
-- verified or rejected by a person other than the requester. New table only; the original document is untouched.
-- G3 (data protection): helix-common's append-only act log of retention sweeps and erasures (dp_actions).
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
CREATE TABLE document_translations (id integer, document_id bigint not null, application_ref varchar(40),
    file_name varchar(260), source_languages varchar(400), target_language varchar(10) not null,
    status varchar(20) not null, review_status varchar(20) not null, model_drafted boolean default 0 not null,
    advisory boolean default 1 not null, label varchar(400), confidence float, blocks_translated integer default 0 not null,
    blocks_total integer default 0 not null, glossary_source varchar(30), content varchar(400000),
    prompt_safety varchar(4000), requested_by varchar(120) not null, requested_at timestamp not null,
    reviewed_by varchar(120), reviewed_at timestamp, review_note varchar(1000), primary key (id));
CREATE INDEX idx_doc_translation_doc on document_translations (document_id);
CREATE INDEX idx_doc_translation_app on document_translations (application_ref);
CREATE TABLE dp_actions (id integer, run_ref varchar(40) not null, mode varchar(20) not null,
    data_category varchar(60) not null, table_name varchar(80) not null, row_id varchar(60) not null,
    action varchar(20) not null, outcome varchar(20) not null, reason varchar(600), executed_by varchar(120) not null,
    on_behalf_of varchar(120) not null, executed_at timestamp not null, primary key (id));
CREATE INDEX idx_dp_actions_run on dp_actions (run_ref);
CREATE INDEX idx_dp_actions_row on dp_actions (table_name, row_id);
