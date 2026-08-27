-- R9-G — pre-populated document generation, DMS versioning, per-stage e-mail templates.
--
-- Two NEW tables only; nothing existing is altered, so an already-populated deployment picks
-- these up without touching a single live row (and `generated_documents` keeps its exact shape,
-- which is what leaves the existing doc-gen / print / execution / compare behaviour unchanged).
--
-- DDL style copied from V1__baseline_schema.sql (the entity-derived schema): `id integer` with a
-- table-level `primary key (id)` so SQLite treats it as a rowid alias and IDENTITY generation
-- works. Column types follow the community SQLite dialect's own output.
--
-- Version number is deliberately far from V2: several units in this round add migrations to this
-- service in parallel and Flyway refuses two migrations that share a version.

-- One IMMUTABLE version in a document version chain. Content columns (html, content_sha256,
-- variables, prepopulated_fields, field_sources, clause_order, stored_document_id) are written
-- once at commit and never rewritten; a later generation appends a NEW row and only stamps the
-- supersede pointer (is_current / superseded_*) on the row it replaces. Nothing is ever deleted.
CREATE TABLE document_versions (
    id integer,
    chain_ref varchar(140) not null,
    application_reference varchar(60) not null,
    template_key varchar(60) not null,
    version_no integer not null,
    title varchar(255) not null,
    format varchar(20) not null,
    html clob not null,
    content_sha256 varchar(64) not null,
    size_bytes integer not null,
    stored_document_id bigint,
    source_document_id bigint,
    source_status varchar(16) not null,
    clause_order varchar(4000),
    variables varchar(16000),
    prepopulated_fields varchar(32000),
    field_sources varchar(32000),
    change_summary varchar(1000),
    changed_fields varchar(4000),
    is_current boolean not null,
    superseded_by_version integer,
    superseded_at timestamp,
    superseded_by varchar(120),
    supersede_reason varchar(600),
    superseded_lock_confirmed_by varchar(120),
    generated_by varchar(120),
    generated_at timestamp,
    primary key (id)
);

-- The BUSINESS record of a lifecycle-stage transition. Written by the transition itself, so the
-- stage advance stands whether or not the bound e-mail was delivered; the notification outcome is
-- recorded on the row rather than being the event's only trace.
CREATE TABLE document_stage_events (
    id integer,
    application_reference varchar(60) not null,
    stage varchar(40) not null,
    previous_stage varchar(40),
    template_key varchar(80),
    binding_source varchar(20) not null,
    notification_id bigint,
    notification_status varchar(20),
    notification_transport varchar(20),
    rendered_subject varchar(500),
    failure_reason varchar(500),
    note varchar(600),
    vars varchar(8000),
    actor varchar(120) not null,
    created_at timestamp,
    primary key (id)
);

CREATE INDEX idx_docver_chain on document_versions (chain_ref);
CREATE INDEX idx_docver_app on document_versions (application_reference);
CREATE INDEX idx_docver_current on document_versions (chain_ref, is_current);
-- The append-only ordering guarantee: a chain can never hold two rows at the same version.
CREATE UNIQUE INDEX ux_docver_chain_version on document_versions (chain_ref, version_no);
CREATE INDEX idx_docstage_app on document_stage_events (application_reference);
CREATE INDEX idx_docstage_stage on document_stage_events (stage);
