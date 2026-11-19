-- Module step 3a: Auto-scoring answers behind /model/suggest.
--
-- VERSION. risk-service's highest migration on disk is V108.10. `out-of-order` is unset (so false) and
-- `validate-on-migrate` is true, so a version sorting below an applied one is a hard startup failure.
-- V109 is claimed by the parallel unit 3b-risk (PD configuration engine, rating pins); this unit takes
-- V109.10, strictly above it. ORDERING CONSTRAINT: V109 sorts BELOW this file, so V109 must reach every
-- database no later than V109.10 — ship both in the same build, and never start a stack carrying only
-- this migration over a long-lived data directory that will later receive V109 (Flyway would then refuse
-- V109 at startup). The review-assessment ledger (docs/REVIEW-ASSESSMENT.md (i) #9) pencilled V109.10 for
-- plan phase 3c; that phase moves to V109.20 and 3e to V109.30 (recorded there).
--
-- WHAT. ADD-only — no table is rebuilt, so no index is lost and no rowid high-water mark moves:
--   * model_answers.recommendation_origin — AUTOSCORING | BUILT_IN | AUTOSCORING_OVERRIDDEN: which
--     machine proposed the recommendation in a slot (kept through its adoption), or that a named human
--     answered a different value over an Auto-scoring recommendation. Nullable and NOT backfilled: a
--     legacy row's provenance cannot be verified after the fact (a HEURISTIC row is reported BUILT_IN by
--     the reader; a legacy AI row is reported as nothing, never restated).
--   * model_answers.recommendation_run_id — the autoscoring_runs row whose frozen snapshot carries that
--     recommendation's evidence, or its built-in fallback's reason. Nullable.
--   * autoscoring_runs — one row per /model/suggest that consulted (or tried to consult) Auto-scoring:
--     the module's case/run ids, whether ITS run called a model, the fallback reason, and CPS's own
--     frozen snapshot of the answers and citations with its sha256. Written once, never updated.
--
-- model_answers.source now also holds 'AUTOSCORING' (11 characters) against its declared varchar(10).
-- No rebuild is needed: SQLite's TEXT affinity does not enforce a declared length, Hibernate issues no
-- DDL (ddl-auto: none) and validates no width, and SchemaSelfCheck probes column presence only. The
-- entity declares length 12.
--
-- Every NOT NULL column of the new table carries a DDL default or is always written by the inserting
-- code. No column name is a SQLite keyword.

ALTER TABLE model_answers ADD COLUMN recommendation_origin varchar(24);
ALTER TABLE model_answers ADD COLUMN recommendation_run_id bigint;

CREATE TABLE autoscoring_runs (
    id                        integer,
    application_reference     varchar(30) not null,
    instance_id               bigint not null,
    model_key                 varchar(80) not null,
    model_version             integer not null,
    map_record_key            varchar(80),
    map_version               integer,
    map_jurisdiction          varchar(20),
    module_model_code         varchar(40),
    module_case_id            varchar(64),
    module_assessment_run_id  varchar(64),
    module_extraction_run_id  varchar(64),
    assessment_client         varchar(120),
    model_called              boolean not null default 0,
    replayed                  boolean not null default 0,
    status                    varchar(20) not null,
    fallback_reason           varchar(600),
    package_sha256            varchar(64),
    snapshot                  clob,
    snapshot_sha256           varchar(64),
    answered_count            integer not null default 0,
    fallback_count            integer not null default 0,
    recommendations_from_model integer not null default 0,
    requested_by              varchar(80),
    advisory                  boolean not null default 1,
    created_at                timestamp,
    primary key (id)
);

CREATE INDEX idx_autoscoring_runs_app ON autoscoring_runs (application_reference);
CREATE INDEX idx_autoscoring_runs_instance ON autoscoring_runs (instance_id);
