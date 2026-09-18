-- Rating validity period / auto review on expiry / exception handling (PRD §5).
--
-- Adds ONE new table for the rating-review work item. Nothing on `ratings` is touched: a rating
-- going out of validity must not move its grade, PD or confirmation state, so the derived due
-- date lives here (computed from the rating's own timestamps + the RATING_VALIDITY_POLICY config
-- master at sweep time) and never as a column on the rating itself.
--
-- CREATE TABLE only — no ALTER on a populated table — so this migration is safe on a fresh
-- database (V1 then V102) and on an existing one (V1 stamped by baseline-on-migrate, V102 applied).
-- Column names/types mirror what the SQLite community dialect derives from
-- com.helix.risk.entity.RatingReviewItem: `integer` identity pk, `bigint` for a Long, `float` for
-- a double, `date` for a LocalDate, `timestamp` for an Instant. No column name is a SQLite keyword.

CREATE TABLE rating_review_items (
    id integer,
    rating_id bigint not null unique,
    application_reference varchar(30) not null,
    counterparty_ref varchar(40),
    segment varchar(40),
    grade_snapshot varchar(5),
    pd_snapshot float not null,
    advisory boolean not null,
    anchor_at timestamp,
    validity_months integer not null,
    due_date date not null,
    grace_days integer not null,
    escalation_days integer not null,
    exception_cap_days integer,
    exception_limit integer,
    policy_master_type varchar(80) not null,
    policy_master_key varchar(80) not null,
    policy_master_version integer not null,
    policy_jurisdiction varchar(20),
    policy_rule_id varchar(60),
    status varchar(20) not null,
    raised_as_of date,
    last_swept_at timestamp,
    sweep_count integer not null,
    overdue_at timestamp,
    escalated_at timestamp,
    exception_reason varchar(1000),
    exception_granted_by varchar(120),
    exception_granted_at timestamp,
    exception_until date,
    exception_expired_on date,
    exception_count integer not null,
    completed_by varchar(120),
    completed_at timestamp,
    completion_note varchar(1000),
    created_at timestamp,
    updated_at timestamp,
    primary key (id)
);

CREATE INDEX idx_rrev_app on rating_review_items (application_reference);
CREATE INDEX idx_rrev_cp on rating_review_items (counterparty_ref);
CREATE INDEX idx_rrev_status on rating_review_items (status);
