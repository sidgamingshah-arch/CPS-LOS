-- R9-B — append-only rating history, obligor-keyed, plus the corrected notch-movement column.
--
-- Flyway owns the schema (jpa.hibernate.ddl-auto = none, so Hibernate issues NO DDL): the entity
-- change is only half the change, and without this file the columns/table simply do not exist at
-- runtime. DDL style follows V1__baseline_schema.sql (the dialect-generated shapes: `integer`
-- identity primary key, `float` for double, `timestamp` for Instant, `varchar(n)` for sized text).
--
-- SQLite refuses "ALTER TABLE ... ADD COLUMN <x> NOT NULL" with no default on a table that already
-- holds rows, so:
--   * ratings.counterparty_ref is NULLABLE — existing rows have no truthful obligor to back-fill
--     (the deal -> obligor link would have to be re-resolved through origination-service long after
--     the fact), and a fabricated value in a credit-consequential table is worse than a null;
--   * ratings.override_notch_movement is NOT NULL and therefore carries a DDL DEFAULT of 0, which is
--     also its truthful value for a row that was never overridden. A row overridden BEFORE this
--     migration keeps 0 (the movement was never recorded); its legacy, model-relative
--     override_notches is unchanged and still tells that story.


-- 1. Obligor key on the rating row (populated by RiskService.rate() from the credit-inputs snapshot).
ALTER TABLE ratings ADD COLUMN counterparty_ref varchar(40);

-- 2. The CORRECTED signed override movement: from the grade of record immediately before the
--    override to the grade it set, canonical convention (positive = DOWNGRADE), matching
--    portfolio-service GradeLadder.downgradeNotches. The legacy override_notches column is left
--    exactly as it is (inverted sign, measured against the never-updated model grade) so every
--    existing reader — the RATING_BOOK report dimension included — stays byte-compatible.
ALTER TABLE ratings ADD COLUMN override_notch_movement integer DEFAULT 0 NOT NULL;

CREATE INDEX idx_rating_counterparty on ratings (counterparty_ref);


-- 3. The append-only history table: one immutable row per grade-affecting transition.
CREATE TABLE rating_history (
    id integer,
    application_reference varchar(30) not null,
    counterparty_ref varchar(40),
    segment varchar(40) not null,
    jurisdiction varchar(20),
    event_type varchar(20) not null,
    from_grade varchar(5),
    to_grade varchar(5) not null,
    notch_movement integer not null,
    model_grade varchar(5),
    reason_code varchar(60),
    note varchar(500),
    actor varchar(120) not null,
    actor_type varchar(20) not null,
    pd float not null,
    model_score float not null,
    ead float not null,
    rating_id bigint,
    occurred_at timestamp not null,
    primary key (id)
);

CREATE INDEX idx_rating_hist_app on rating_history (application_reference);
CREATE INDEX idx_rating_hist_cp on rating_history (counterparty_ref);
CREATE INDEX idx_rating_hist_at on rating_history (occurred_at);
