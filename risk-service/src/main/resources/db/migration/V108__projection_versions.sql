-- Projection version control (R2-A). An APPEND-ONLY chain of captured projection versions per
-- deal: each capture supersedes its predecessor BY POINTER (superseded_by_version_no) rather
-- than overwriting it, so the figure a credit decision was taken on survives every later re-run.
--
-- This migration is a CREATE TABLE and two indexes and NOTHING ELSE. There is deliberately no
-- ALTER of `projections`: the existing view / drivers / sensitivity / confirm / Monte-Carlo
-- behaviour reads and writes exactly the columns V1 gave it, so a deployment that has already
-- applied V1..V107 keeps `projections` byte-identical and the whole of the pre-existing
-- projection path is untouched by the version chain being added beside it. A rebuild of
-- `projections` would also have been the only shape here that a fresh-stack regression could
-- not verify (it applies migrations to empty tables), so avoiding one is not merely tidy.
--
-- Column notes:
--  * superseded_by_version_no is NULLABLE with no DDL default -- the CURRENT version genuinely
--    points at nothing, and 0 would be a version number that does not exist.
--  * supersede_reason / superseded_by / superseded_at are the written reason and the named
--    second human the governance gate requires before a CONFIRMED version may be superseded.
--    They are nullable because a DRAFT predecessor needs neither.
--  * snapshot holds the captured grid (base year + projected years) as JSON. It is a SNAPSHOT,
--    not a cache: the live grid recomputes from whatever the template and drivers say TODAY,
--    and a superseded version must keep showing what it actually said.
CREATE TABLE projection_versions (
    id integer,
    application_reference varchar(30) not null,
    version_no integer not null,
    template_key varchar(80) not null,
    template_version integer not null,
    horizon_years integer not null,
    basis varchar(20) not null,
    advisory boolean not null,
    drivers clob,
    snapshot clob,
    status varchar(20) not null,
    superseded_by_version_no integer,
    supersede_reason varchar(500),
    superseded_by varchar(80),
    superseded_at timestamp,
    confirmed_by varchar(80),
    confirmed_at timestamp,
    created_by varchar(80),
    created_at timestamp,
    updated_at timestamp,
    primary key (id)
);

CREATE INDEX idx_projection_version_app on projection_versions (application_reference, version_no);
CREATE INDEX idx_projection_version_status on projection_versions (application_reference, status);
