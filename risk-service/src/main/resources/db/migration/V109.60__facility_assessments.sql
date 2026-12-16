-- Facility assessment engines (roadmap Theme B1-B3). An APPEND-ONLY version chain per deal: every run of
-- POST /api/assessments/{ref}/run writes the next version_no and nothing ever rewrites a figure, an input or a
-- working of an earlier row. The only later writes are the human gate's stamps (confirmed_by / confirmed_at) and
-- the status pointer of the earlier assessment of record (CONFIRMED -> SUPERSEDED, superseded_by_version_no).
--
-- A CREATE TABLE and two indexes and NOTHING ELSE: no existing table is touched, so every pre-existing figure path
-- (rating, capital, pricing, projections) reads exactly the columns it read before.
--
-- Column notes:
--  * pack_id / pack_code / pack_version: the ASSESSMENT_METHOD pack the figures were computed under, PINNED like a
--    rating's calibration. A re-run "of" a version (rerun_of_version_no) resolves that version's pin, never the
--    active pack; pack_resolution says which (ACTIVE / PINNED_RERUN).
--  * spread_version_no / spread_fingerprint: the confirmed spread version the figures were read from and a sha256
--    of the values read; projection_version_no is null when no method read a projection.
--  * inputs / result: the full inputs (with their sources) and the per-facility method, selection reason, workings,
--    assessed limit, variance and policy references, as JSON. result_sha256 lets a reader prove a version unchanged.
--  * total_assessed / total_requested: in the record's single currency (money_basis SINGLE_CURRENCY); NULLABLE —
--    a run where no facility could be assessed states no total rather than 0.
CREATE TABLE facility_assessments (
    id integer,
    application_reference varchar(30) not null,
    version_no integer not null,
    status varchar(20) not null,
    advisory boolean not null,
    jurisdiction varchar(20),
    currency varchar(5) not null,
    money_basis varchar(24) not null,
    pack_id bigint,
    pack_code varchar(100) not null,
    pack_version integer not null,
    pack_illustrative boolean not null,
    pack_resolution varchar(20) not null,
    rerun_of_version_no integer,
    spread_version_no integer not null,
    spread_period_label varchar(20),
    spread_confirmed_by varchar(120),
    spread_fingerprint varchar(64) not null,
    projection_version_no integer,
    facility_count integer not null,
    assessed_count integer not null,
    complete boolean not null,
    total_assessed float,
    total_requested float,
    engine_version varchar(40) not null,
    inputs clob,
    result clob,
    result_sha256 varchar(64) not null,
    note varchar(500),
    run_by varchar(120) not null,
    created_at timestamp,
    confirmed_by varchar(120),
    confirmed_at timestamp,
    superseded_by_version_no integer,
    primary key (id)
);

CREATE INDEX idx_facility_assessment_app on facility_assessments (application_reference, version_no);
CREATE INDEX idx_facility_assessment_status on facility_assessments (application_reference, status);
