-- Roadmap D1: the internal-rating-system adapter (a bank's own rating system of record, e.g. an "ICON"-style system).
--
-- WHAT. Three NEW tables; no existing table is touched, so no index is lost, no rowid high-water mark moves and no
--   existing figure (ratings, capital_results, pricing_results) changes shape:
--   * external_rating_requests — one row per outbound rating request: who sent it, when, the exact payload CPS sent
--     (mapped from its records through the governed INTERNAL_RATING_FIELD_MAP) with its sha256, the system's response
--     with its sha256 and HTTP status, and the outcome (RATED / PENDING / INSUFFICIENT_DATA / REJECTED /
--     SYSTEM_UNAVAILABLE). Written by the request, completed once by its response; never deleted.
--   * external_ratings — one row per INGESTED grade (synchronous response or inbound push, idempotent on
--     (INTERNAL_RATING_SYSTEM, idempotencyKey) through ingestion_records): the system's grade VERBATIM, its
--     master-ladder equivalent (NULL = UNMAPPED, never guessed), the PD / LGD it supplied or the pinned source CPS
--     used, the grade-to-PD map of the RATING_PD_MAP active at ingestion (the calibration pin an override remaps
--     through), the rationale, the system's own approval, and Helix's challenger grade at that moment.
--   * external_rating_authorisations — the maker-checker override / fallback of the external grade of record: kind,
--     reason code + documented reason, proposer, authoriser (never the proposer), and the figures it puts on record.
--
-- SHAPE. Every NOT NULL column carries a DDL default or is always written by the inserting code. No column name is a
--   SQLite keyword.
--
-- VERSION. V109.70 — strictly above risk-service's highest on this base (V109.18); V109.5x / V109.6x are left to
--   parallel units, which still sort below this file and so must reach a database no later than it does.

CREATE TABLE external_rating_requests (
    id                     integer,
    application_reference  varchar(30) not null,
    counterparty_ref       varchar(40),
    jurisdiction           varchar(20),
    system_code            varchar(40) not null,
    request_id             varchar(64) not null,
    status                 varchar(24) not null,
    requested_by           varchar(120) not null,
    requested_at           timestamp,
    endpoint               varchar(400),
    payload_version        varchar(20),
    system_master_version  integer,
    field_map_version      integer,
    payload                clob,
    payload_sha256         varchar(64),
    response               clob,
    response_sha256        varchar(64),
    response_http_status   integer,
    responded_at           timestamp,
    error_text             varchar(1000),
    external_rating_id     bigint,
    primary key (id)
);
CREATE INDEX idx_ext_rating_req_app ON external_rating_requests (application_reference);
CREATE UNIQUE INDEX ux_ext_rating_req_id ON external_rating_requests (request_id);

CREATE TABLE external_ratings (
    id                     integer,
    application_reference  varchar(30) not null,
    counterparty_ref       varchar(40),
    jurisdiction           varchar(20),
    segment                varchar(40),
    system_code            varchar(40) not null,
    request_id             varchar(64),
    external_ref           varchar(120) not null,
    idempotency_key        varchar(200) not null,
    system_grade           varchar(40) not null,
    mapped_grade           varchar(5),
    pd                     float,
    pd_source              varchar(40),
    pd_pack_code           varchar(100),
    pd_pack_version        integer,
    pd_map_snapshot        varchar(2000),
    lgd                    float,
    lgd_source             varchar(40),
    lgd_pack_code          varchar(100),
    lgd_pack_version       integer,
    ead                    float,
    rationale              clob,
    approval_status        varchar(30),
    approved_by            varchar(120),
    rated_at               timestamp,
    model_version          varchar(60),
    vendor                 varchar(80),
    payload_version        varchar(20),
    received_via           varchar(20) not null,
    received_by            varchar(120),
    received_at            timestamp,
    raw_sha256             varchar(64),
    challenger_grade       varchar(5),
    challenger_rating_id   bigint,
    status                 varchar(20) not null default 'CURRENT',
    superseded_at          timestamp,
    primary key (id)
);
CREATE INDEX idx_ext_ratings_app ON external_ratings (application_reference);
CREATE INDEX idx_ext_ratings_cp ON external_ratings (counterparty_ref);

CREATE TABLE external_rating_authorisations (
    id                     integer,
    application_reference  varchar(30) not null,
    counterparty_ref       varchar(40),
    jurisdiction           varchar(20),
    system_code            varchar(40),
    kind                   varchar(20) not null,
    external_rating_id     bigint,
    internal_rating_id     bigint,
    request_id             varchar(64),
    proposed_grade         varchar(5),
    grade                  varchar(5) not null,
    pd                     float not null default 0,
    pd_source              varchar(60),
    lgd                    float not null default 0,
    ead                    float not null default 0,
    reason_code            varchar(60) not null,
    reason                 varchar(2000) not null,
    status                 varchar(20) not null,
    proposed_by            varchar(120) not null,
    proposed_at            timestamp,
    decided_by             varchar(120),
    decided_at             timestamp,
    decision_note          varchar(1000),
    superseded_reason      varchar(400),
    primary key (id)
);
CREATE INDEX idx_ext_rating_auth_app ON external_rating_authorisations (application_reference);
