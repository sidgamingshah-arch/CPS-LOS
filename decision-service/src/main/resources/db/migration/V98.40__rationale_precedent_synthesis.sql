-- Historical-rationale retrieval: the ADVISORY synthesis entity.
--
-- WHAT IS AND IS NOT IN THIS MIGRATION
-- Precedent retrieval itself is deterministic, read-only, and adds NO schema at all: it selects over
-- `credit_decisions` and `committee_votes` exactly as they already stand and quotes their rationale
-- columns verbatim. Those two tables are not altered here -- not one column -- so the decision path,
-- the committee path, and every existing assertion over them are byte-identical. The only new state
-- is the advisory synthesis a model may draft over a retrieved set, which is its OWN entity so an
-- advisory narrative can never be mistaken for the decision record it was drafted from.
--
-- VERSION: decision-service's applied floor is V97 (V97__r9g_document_versioning.sql permanently
-- floors this service at 97 -- see CLAUDE.md), and its highest existing version is V98.10. This unit
-- is one of several running in parallel against this service and cannot see the others, so it takes a
-- DOTTED version strictly ABOVE that floor rather than the obvious next integer: `out-of-order` is
-- unset (defaults to false) and `validate-on-migrate` is true, so a version sorting below one a
-- database has already applied is a hard startup failure, and a duplicate version in one service is
-- the same. V98.40 sorts above V98.10 (98 == 98, then 40 > 10) and leaves V98.11..V98.39 and V99+ to
-- the other units.
--
-- NO ALTER, SO NO BACKFILL AND NO REBUILD: this is a CREATE TABLE on a fresh name. It applies
-- identically to an empty database and to one carrying live rows, and it takes nothing with it if it
-- is rolled back by dropping the table.
--
-- advisory boolean NOT NULL has no DDL default on purpose: every row is written by the service, which
-- sets it true, and there are no pre-existing rows to backfill. A default would be a value nothing
-- can ever read.
CREATE TABLE rationale_syntheses (
    id integer,
    application_reference varchar(30) not null,
    precedent_count integer not null,
    candidates_considered integer not null,
    sufficiency varchar(32) not null,
    cited_references varchar(2000),
    synthesis clob not null,
    themes varchar(4000),
    sources varchar(8000),
    advisory boolean not null,
    llm_drafted boolean not null,
    status varchar(16) not null check (status in ('DRAFT','CONFIRMED','REJECTED')),
    drafted_by varchar(255),
    reviewed_by varchar(255),
    reviewed_at timestamp,
    review_note varchar(1000),
    created_at timestamp,
    updated_at timestamp,
    primary key (id)
);

CREATE INDEX idx_rsyn_app on rationale_syntheses (application_reference);
CREATE INDEX idx_rsyn_status on rationale_syntheses (status);
