-- U4 lane c: a governed guarantee scheme's cover on one facility, recorded BESIDE collateral (never a collaterals row).
-- One row per proposal: PROPOSED -> CONFIRMED (a different person) -> SUPERSEDED by a newer confirmed cover, or
-- WITHDRAWN. At most one PROPOSED cover per (deal, facility): the partial unique index backs the guarantee-cover lock.
-- One new table; no existing row is touched. Scheme codes, amounts and document references only: a guarantor is an
-- institution's name, so no personal data. Twin of the PostgreSQL line (same version, same description):
-- scripts/check_migration_parity.py.
CREATE TABLE facility_guarantee_covers (id integer, application_reference varchar(60) not null,
    facility_id bigint not null, facility_ref varchar(60) not null, scheme_code varchar(40) not null,
    scheme_version integer not null, scheme_jurisdiction varchar(40), cover_pct numeric(10,4) not null,
    cap_amount numeric(22,4), cap_currency varchar(3), facility_amount numeric(22,4) not null,
    facility_currency varchar(3) not null, cover_amount numeric(22,4) not null, currency varchar(3) not null,
    eligibility_basis varchar(4000), source_document_id bigint not null, source_sha256 varchar(64),
    status varchar(20) not null, proposed_by varchar(120) not null, proposed_at timestamp not null,
    confirmed_by varchar(120), confirmed_at timestamp, withdrawn_by varchar(120), withdrawn_at timestamp,
    withdraw_reason varchar(1000), superseded_by bigint, note varchar(1000), primary key (id));
CREATE INDEX idx_facility_guarantee_covers_facility ON facility_guarantee_covers (application_reference, facility_ref);
CREATE UNIQUE INDEX ux_guarantee_cover_open ON facility_guarantee_covers (application_reference, facility_ref) WHERE status = 'PROPOSED';
