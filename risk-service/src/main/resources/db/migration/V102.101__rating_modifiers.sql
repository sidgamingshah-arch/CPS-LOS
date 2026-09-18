-- R10-A — rating modifiers: parent / government / guarantee support uplift and the credit-policy
-- notch up/down. Deterministic (computed from the RATING_MODIFIER_POLICY master + the deal's own
-- captured data) and human-confirmed: a PROPOSED row moves nothing; only a CONFIRMED one moves
-- ratings.final_grade + ratings.pd. ratings.model_grade is never touched by this path.
--
-- VERSION: this unit was assigned V101, but risk-service's applied floor MOVED to V102 while the
-- work was preserved (V102__rating_review.sql landed on the live branch, and the deployed
-- data/risk.db has it applied: flyway_schema_history holds 1, 2, 3, 102). `out-of-order` is unset
-- (false) and `validate-on-migrate` is true, so a V101 sorting BELOW the applied V102 is a HARD
-- STARTUP FAILURE for risk-service, not a warning — it would take the whole regression down. The
-- assigned number is therefore carried as the FRACTIONAL part of a dotted version ABOVE the floor
-- (V102.101), which is exactly the split-parallel-work-above-the-floor case CLAUDE.md documents:
-- it sorts above 102, below 103, and no sibling unit can collide with the .101 slot.
--
-- Flyway owns the schema (jpa.hibernate.ddl-auto = none, so Hibernate issues NO DDL): the entity is
-- only half the change and without this file the table/columns simply do not exist at runtime. DDL
-- style follows V1__baseline_schema.sql (the dialect-generated shapes: `integer` identity primary
-- key so it stays a SQLite rowid alias, `float` for double, `timestamp` for Instant, `varchar(n)`
-- for sized text). No column name is a SQLite keyword.
--
-- SQLite refuses "ALTER TABLE ... ADD COLUMN <x> NOT NULL" without a DDL default on a table that
-- already holds rows, so:
--   * rating_modifiers.cap_applied is NOT NULL and carries DEFAULT 0 — also its truthful value;
--   * both new `ratings` columns are NULLABLE, because neither has a truthful default for the rows
--     that already exist: modifier_notches would be inventing "0 notches were applied and recorded"
--     where nothing was ever recorded, and grade_moved_by would be inventing an accountable human.

CREATE TABLE rating_modifiers (
    id integer,
    application_reference varchar(30) not null,
    rating_id bigint not null,
    kind varchar(24) not null,
    status varchar(12) not null,
    notch_adjustment integer not null,
    requested_notches integer not null,
    cap_applied boolean default 0 not null,
    direction varchar(10) not null,
    grade_before varchar(5) not null,
    grade_after varchar(5) not null,
    model_grade_at_propose varchar(5) not null,
    pd_before float not null,
    pd_after float,
    reason_code varchar(40),
    note varchar(1000),
    credited_parties varchar(2000),
    policy_master_type varchar(40) not null,
    policy_record_key varchar(60) not null,
    policy_jurisdiction varchar(20),
    policy_version integer not null,
    inputs varchar(8000),
    proposed_by varchar(120) not null,
    proposed_at timestamp,
    confirmed_by varchar(120),
    confirmed_at timestamp,
    rejected_by varchar(120),
    rejected_at timestamp,
    decision_note varchar(1000),
    superseded_at timestamp,
    superseded_reason varchar(200),
    primary key (id)
);

CREATE INDEX idx_ratingmod_app on rating_modifiers (application_reference);
CREATE INDEX idx_ratingmod_rating on rating_modifiers (rating_id);
CREATE INDEX idx_ratingmod_status on rating_modifiers (status);

-- Cumulative signed notch adjustment CONFIRMED modifiers have applied to this rating's grade of
-- record (canonical convention: positive = DOWNGRADE). Reset to NULL by a later override, which
-- sets the grade of record absolutely and supersedes every modifier before it.
ALTER TABLE ratings ADD COLUMN modifier_notches integer;

-- The last named human to move the grade of record by ANY path (override or confirmed modifier).
-- The rating-confirm maker-checker gate reads this, so a grade moved by a modifier cannot be signed
-- off by the same human who moved it — the rule an override already had via overridden_by.
ALTER TABLE ratings ADD COLUMN grade_moved_by varchar(120);
