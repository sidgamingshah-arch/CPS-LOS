-- LIFECYCLE-PLAN §3.4: the WITHDRAWN emitters through a transactional OUTBOX. The withdrawal writes one row per
-- downstream post (target WORKFLOW_EVIDENCE / DECISION_WITHDRAWN) in the SAME transaction as the status, so a
-- crash between the commit and the post can no longer lose the post: after commit it is delivered at once, and a
-- scheduled sweep retries what is left (backoff; a 4xx is PERMANENT -> REFUSED; 5xx / timeout to a maximum ->
-- FAILED). A NEW table: no existing row is touched. NOT NULL columns are always written by the inserting code and
-- carry a DDL default where one is truthful. `status` / `target` are not SQLite keywords. No AUTOINCREMENT.
CREATE TABLE lifecycle_outbox (
    id                  integer,
    application_ref     varchar(30) not null,
    target              varchar(30) not null,
    act                 varchar(40) not null,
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
