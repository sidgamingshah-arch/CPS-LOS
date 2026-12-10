-- V99.7.49: decision-service's lifecycle emitters through a transactional OUTBOX (LIFECYCLE-PLAN §12.2, item 401).
--
-- A route / decide / CAD completion / limit release used to commit and THEN post origination's lifecycle event and
-- workflow's evidence: a crash or a failed post between the two left the status / tracker lagging until a reconcile.
-- The act now writes one row per downstream post (target ORIGINATION_LIFECYCLE / WORKFLOW_EVIDENCE) in the SAME
-- transaction, so the post is never lost: after commit it is delivered at once, and a scheduled sweep retries what
-- is left (bounded exponential backoff; a 4xx is PERMANENT -> REFUSED; 5xx / timeout to a maximum -> FAILED).
--
-- A NEW table: no existing row of any table is touched. NOT NULL columns are always written by the inserting code
-- and carry a DDL default where one is truthful. No column name is an SQLite keyword. No AUTOINCREMENT.
CREATE TABLE lifecycle_outbox (
    id                  integer,
    application_ref     varchar(30) not null,
    target              varchar(30) not null,
    act                 varchar(40) not null,
    event               varchar(20),
    decision_id         bigint,
    evidence_ref        varchar(80),
    status              varchar(20) not null default 'PENDING',
    attempts            integer not null default 0,
    next_attempt_at     timestamp,
    last_attempt_at     timestamp,
    last_http_status    integer,
    last_error          varchar(1000),
    outcome             varchar(200),
    created_at          timestamp,
    delivered_at        timestamp,
    primary key (id)
);

CREATE INDEX idx_lifecycle_outbox_ref on lifecycle_outbox (application_ref);
CREATE INDEX idx_lifecycle_outbox_due on lifecycle_outbox (status, next_attempt_at);
CREATE INDEX idx_lifecycle_outbox_act on lifecycle_outbox (act, evidence_ref);
