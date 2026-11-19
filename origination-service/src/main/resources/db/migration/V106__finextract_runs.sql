-- Step 2 of the module replacement: FinExtract replaces financial-statement extraction.
--
-- VERSION: origination-service's highest migration on disk is V105.10. `out-of-order` is unset (so
-- false) and `validate-on-migrate` is true, so a version sorting below an applied one is a hard
-- startup failure. V106 is strictly above that floor. The review-assessment ledger (docs/
-- REVIEW-ASSESSMENT.md, section (i) #9) had pencilled V106 for a later tranche; that ledger is a plan,
-- not an applied migration, and every later origination migration now numbers above V106.
--
-- ADDS one NEW table, `finextract_runs`: a FinExtract run on a deal's statement and, once a named
-- human adopts it, the batch that drafted the spread (D-A1: one run is one batch). The row holds CPS's
-- own hashed snapshot of the module's figures. Nothing on it is a figure of record: the adoption
-- writes a DRAFT spread through the existing spread builder, and a second human confirms that.
--
-- SQLite notes. A new table only: no existing table is touched or rebuilt, so no index is lost and no
-- rowid high-water mark moves. Every NOT NULL column carries a DDL default or is always written by the
-- inserting code. No column name is a SQLite keyword (`status`, `error`, `snapshot` are free).

CREATE TABLE finextract_runs (
    id                       integer,
    application_reference    varchar(30) not null,
    file_name                varchar(255) not null,
    stored_doc_id            bigint,
    content_sha256           varchar(64),
    module_document_id       varchar(64) not null,
    module_run_id            varchar(160) not null,
    status                   varchar(20) not null default 'RUNNING',
    started_by               varchar(120) not null,
    started_at               timestamp,
    snapshot_at              timestamp,
    module_rulebook          varchar(200),
    module_mapping_strategy  varchar(30),
    model_called             boolean not null default 0,
    advisory                 boolean not null default 1,
    mapped_figure_count      integer,
    unmapped_count           integer,
    snapshot                 clob,
    snapshot_sha256          varchar(64),
    error                    varchar(2000),
    adopted_by               varchar(120),
    adopted_at               timestamp,
    adopted_basis            varchar(20),
    adopted_figure_count     integer,
    spread_version_no        integer,
    rejected_by              varchar(120),
    rejected_at              timestamp,
    decision_note            varchar(500),
    primary key (id)
);

CREATE INDEX idx_finextract_runs_app on finextract_runs (application_reference);
CREATE INDEX idx_finextract_runs_module_run on finextract_runs (module_run_id);
