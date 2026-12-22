-- BDB week 3 lane e (Theme T): the Sharia-board review of an Islamic deal. sharia_reviews holds one row per convened
-- round (unique on reference + round: two convenings cannot both write round n); it PINS the price of record accepted
-- under D-L2 and a fingerprint of the facilities (id, type, amount, currency, tenor), against which the routing gate
-- reads STALE. sharia_opinions is the projection of the workflow engine's accepted votes on the SHARIA_REVIEW stage
-- (the engine's round is the vote of record), as committee votes are projected. New tables only.
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
CREATE TABLE sharia_reviews (id integer, application_reference varchar(60) not null, round_no integer not null,
    stage_key varchar(40) not null, contract varchar(40) not null, facility_types varchar(400),
    quorum integer not null, convened_by varchar(120) not null, pricing_id bigint not null,
    pricing_accepted_by varchar(120) not null, structure_fingerprint varchar(80) not null,
    entry_stamp bigint, note varchar(1000), created_at timestamp, primary key (id));
CREATE UNIQUE INDEX ux_sharia_reviews_round on sharia_reviews (application_reference, round_no);
CREATE TABLE sharia_opinions (id integer, review_id bigint not null, application_reference varchar(60) not null,
    voter varchar(120) not null, outcome varchar(20) not null, engine_outcome varchar(20) not null,
    rationale varchar(4000) not null, conditions clob, engine_approval_id bigint, cast_at timestamp,
    primary key (id));
CREATE UNIQUE INDEX ux_sharia_opinions_voter on sharia_opinions (review_id, voter);
CREATE INDEX idx_sharia_opinions_ref on sharia_opinions (application_reference);
