-- R10-F — counterparty lifecycle: segment reclassification + relending to closed obligors.
--
-- Three new tables plus three nullable columns on `counterparties`.
--
-- ADD COLUMN safety (see CLAUDE.md): all three new counterparty columns are NULLABLE and carry no
-- DDL default. SQLite refuses "ADD COLUMN ... NOT NULL" with no default on a table that already
-- holds rows, and there is no truthful default for "who reopened this relationship" on a
-- relationship that was never closed — so nullable is the honest shape, not a workaround.
-- No existing column is relaxed or retyped, so no table rebuild is needed here.

-- Who brought a CLOSED obligor back for new business, when, and why. Written ONLY by the governed
-- reopen transition; mirrors the existing verified_by / verified_at pair.
ALTER TABLE counterparties ADD COLUMN reopened_by varchar(60);
ALTER TABLE counterparties ADD COLUMN reopened_at timestamp;
ALTER TABLE counterparties ADD COLUMN reopen_reason varchar(1000);

-- Maker-checker segment reclassification. `segment` selects the scoring model
-- (MODEL_DEFINITION) and the financial template (FINANCIAL_TEMPLATE) at config-service and is
-- stamped on risk-service's Rating, so moving it is a governed transition, not a field edit.
CREATE TABLE segment_reclassifications (
    id integer,
    counterparty_id bigint not null,
    counterparty_ref varchar(30) not null,
    from_segment varchar(60),
    to_segment varchar(60) not null,
    reason varchar(1000) not null,
    status varchar(20) not null,
    proposed_by varchar(60) not null,
    proposed_at timestamp not null,
    decided_by varchar(60),
    decided_at timestamp,
    decision_note varchar(1000),
    affected_deals clob,
    deal_book_visibility varchar(20) not null,
    flags_raised integer not null,
    created_at timestamp,
    updated_at timestamp,
    primary key (id)
);
CREATE INDEX idx_segreclass_cp on segment_reclassifications (counterparty_id);
CREATE INDEX idx_segreclass_ref on segment_reclassifications (counterparty_ref);
CREATE INDEX idx_segreclass_status on segment_reclassifications (status);

-- A deal whose rating / spreading basis went stale because the obligor's segment moved. This is
-- the ONLY thing a reclassification does to a deal: the authoritative Rating / CapitalResult /
-- PricingResult in risk-service are never touched, and a named human clears the flag after
-- re-running them. Published as a read (GET /api/rerate-flags) for risk/origination to consult.
CREATE TABLE deal_rerate_flags (
    id integer,
    counterparty_id bigint not null,
    counterparty_ref varchar(30) not null,
    application_ref varchar(30) not null,
    application_status varchar(30),
    flag_type varchar(20) not null,
    status varchar(20) not null,
    from_segment varchar(60),
    to_segment varchar(60),
    reason varchar(1000) not null,
    raised_by varchar(60) not null,
    raised_at timestamp not null,
    cleared_by varchar(60),
    cleared_at timestamp,
    clear_note varchar(1000),
    reclassification_id bigint,
    primary key (id)
);
-- Indexed on counterparty_ID, not _ref: every DealRerateFlagRepository read filters on the id
-- (findByCounterpartyIdOrderByIdDesc / findByCounterpartyIdAndStatus). The ref is carried on the
-- row for display and for the audit subject, and is never a query predicate.
CREATE INDEX idx_reflag_cp on deal_rerate_flags (counterparty_id);
CREATE INDEX idx_reflag_app on deal_rerate_flags (application_ref);
CREATE INDEX idx_reflag_status on deal_rerate_flags (status);

-- Domain-shaped lifecycle history behind GET /api/counterparties/{id}/lifecycle. The append-only
-- audit_events table stays the legal record; this carries the BEFORE and AFTER value of the
-- governed attribute explicitly. Closure is NOT written here (CounterpartyService.close owns it) —
-- the history read merges these rows with the closure/creation events read back from the trail.
CREATE TABLE counterparty_lifecycle_events (
    id integer,
    counterparty_id bigint not null,
    counterparty_ref varchar(30) not null,
    event_type varchar(40) not null,
    from_value varchar(60),
    to_value varchar(60),
    reason varchar(1000),
    actor varchar(60) not null,
    actor_type varchar(20) not null,
    occurred_at timestamp not null,
    detail clob,
    primary key (id)
);
CREATE INDEX idx_cplifecycle_cp on counterparty_lifecycle_events (counterparty_id);
CREATE INDEX idx_cplifecycle_ref on counterparty_lifecycle_events (counterparty_ref);
CREATE INDEX idx_cplifecycle_type on counterparty_lifecycle_events (event_type);
