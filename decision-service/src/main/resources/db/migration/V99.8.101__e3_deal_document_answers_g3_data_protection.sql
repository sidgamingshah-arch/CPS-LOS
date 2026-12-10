-- E3 (cross-lingual document AI): every question asked across one deal's documents and its advisory answer —
-- DRAFTED (every sentence cited to a document, page and block), PASSAGES_ONLY or ABSTAINED. New table only.
-- G3 (data protection): helix-common's append-only act log of retention sweeps and erasures (dp_actions).
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
CREATE TABLE deal_document_answers (id integer, application_ref varchar(40) not null, question varchar(1000) not null,
    asked_by varchar(120) not null, asked_at timestamp, mode varchar(20) not null, llm_drafted boolean default 0 not null,
    advisory boolean default 1 not null, result clob, primary key (id));
CREATE INDEX idx_deal_doc_answer_ref on deal_document_answers (application_ref);
CREATE TABLE dp_actions (id integer, run_ref varchar(40) not null, mode varchar(20) not null,
    data_category varchar(60) not null, table_name varchar(80) not null, row_id varchar(60) not null,
    action varchar(20) not null, outcome varchar(20) not null, reason varchar(600), executed_by varchar(120) not null,
    on_behalf_of varchar(120) not null, executed_at timestamp not null, primary key (id));
CREATE INDEX idx_dp_actions_run on dp_actions (run_ref);
CREATE INDEX idx_dp_actions_row on dp_actions (table_name, row_id);
