-- V99.8.11 — F1: the policy and circular library with cited answers.
--
-- Version: claimed by the E1 / F1 unit above every decision-service migration on its base (V99.7.85, with parallel
-- work expected at V99.7.90 / V99.7.95); V99.8.10 is this unit's document-integrity tables. Flyway runs with
-- out-of-order=false and validate-on-migrate=true, so both must sort above everything a database has applied.
--
-- Shape: three NEW tables, no existing row touched.
--   policy_library_documents — one row per VERSION of a policy / circular (maker-checker: PENDING_APPROVAL ->
--                              PUBLISHED | REJECTED; a later publish marks earlier versions SUPERSEDED, kept);
--   policy_library_passages  — the retrievable passages of a version (one page, one section each), written once;
--   policy_library_answers   — every question asked and the advisory answer it was given (the trail).
CREATE TABLE policy_library_documents (
    id integer,
    library_key varchar(80) not null,
    version_no integer not null,
    title varchar(300) not null,
    doc_type varchar(24) not null,
    issuer varchar(160),
    document_number varchar(120),
    effective_from date not null,
    effective_to date,
    supersedes_keys varchar(1000),
    applicability_tags varchar(1000),
    policy_item_codes varchar(1000),
    status varchar(24) not null,
    stored_document_id bigint,
    filename varchar(260),
    content_type varchar(160),
    sha256 varchar(64),
    size_bytes bigint,
    page_count integer,
    text_method varchar(24),
    text_note varchar(400),
    passage_count integer,
    injection_suspected boolean default 0 not null,
    change_note varchar(500),
    uploaded_by varchar(120) not null,
    uploaded_at timestamp,
    decided_by varchar(120),
    decided_at timestamp,
    decision_reason varchar(500),
    superseded_by_id bigint,
    superseded_at timestamp,
    primary key (id));
CREATE INDEX idx_policy_doc_key on policy_library_documents (library_key);
CREATE INDEX idx_policy_doc_status on policy_library_documents (status);

CREATE TABLE policy_library_passages (
    id integer,
    document_id bigint not null,
    ordinal integer not null,
    page integer not null,
    section varchar(300),
    text clob not null,
    injection_suspected boolean default 0 not null,
    safety_signals varchar(300),
    primary key (id));
CREATE INDEX idx_policy_passage_doc on policy_library_passages (document_id);

CREATE TABLE policy_library_answers (
    id integer,
    question varchar(1000) not null,
    asked_by varchar(120) not null,
    asked_at timestamp,
    as_of date not null,
    mode varchar(20) not null,
    llm_drafted boolean default 0 not null,
    advisory boolean default 1 not null,
    result clob,
    primary key (id));
CREATE INDEX idx_policy_answer_actor on policy_library_answers (asked_by);
