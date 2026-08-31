-- R10-I: external rating management — several concurrent issuer ratings per obligor plus a
-- provider feed on the canonical inbound contract (PUSH + PULL, simulated provider by default).
--
-- A NEW table only: nothing existing is altered, so no live row is touched and no existing figure
-- can move. Rows are keyed on the counterparty REFERENCE (no column is added to `counterparties`).
--
-- Append-only history: one LIVE row per (counterparty, agency, rating_type, issue_identifier); a
-- new rating from the SAME agency flips the incumbent to SUPERSEDED and records which row replaced
-- it, so the superseded value stays readable verbatim. `issue_identifier` is normalised to '' (never
-- NULL) so an agency's version line is a single comparable value.
--
-- `internal_equivalent_grade` is NULLABLE on purpose: an agency value with no authored
-- EXTERNAL_RATING_EQUIVALENCE entry is recorded as UNMAPPED and must NOT be approximated onto a
-- nearby grade, so there is no truthful default.
CREATE TABLE external_ratings (
    id                         integer,
    counterparty_reference     varchar(40) not null,
    agency_code                varchar(40) not null,
    agency_name                varchar(120),
    agency_scale_value         varchar(40) not null,
    rating_type                varchar(20) not null,
    issue_identifier           varchar(120),
    outlook                    varchar(20),
    rating_action              varchar(20),
    watch_status               varchar(20),
    rating_as_of               date,
    solicited                  boolean not null,
    rating_state               varchar(20) not null,
    superseded_by_id           bigint,
    superseded_at              timestamp,
    equivalence_status         varchar(20) not null,
    internal_equivalent_grade  varchar(10),
    equivalence_notch          integer,
    equivalence_master_ref     varchar(120),
    equivalence_master_version integer,
    acceptance_status          varchar(20) not null,
    accepted_by                varchar(120),
    accepted_at                timestamp,
    acceptance_note            varchar(500),
    source_system              varchar(40) not null,
    source_vendor              varchar(80),
    source_reference           varchar(200),
    payload_version            varchar(40),
    retrieved_at               timestamp,
    observation_as_of          timestamp,
    advisory                   boolean not null,
    vendor_extras              varchar(4000),
    created_at                 timestamp,
    created_by                 varchar(120),
    primary key (id)
);

CREATE INDEX idx_extrating_cp on external_ratings (counterparty_reference);
CREATE INDEX idx_extrating_agency on external_ratings (counterparty_reference, agency_code);
CREATE INDEX idx_extrating_state on external_ratings (counterparty_reference, rating_state);
