-- Theme J (notifications wired to the lifecycle): helix-common's lifecycle NOTICE outbox
-- (com.helix.common.notify.LifecycleNotice). A domain act writes one row IN ITS OWN TRANSACTION for each notice it owes
-- (routed / returned / decided / withdrawn / disbursed / closed / written off); after the commit the row is delivered
-- into the ordinary notifications outbox, retried with backoff on a failed enqueue, FAILED only after the maximum.
-- A new table only (no existing row is touched); the same table ships in every service that includes helix-common.
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
CREATE TABLE lifecycle_notices (id integer, event_type varchar(80) not null, subject_type varchar(60) not null,
    subject_ref varchar(120) not null, dedupe_key varchar(200) not null, idempotency_key varchar(400) not null,
    jurisdiction varchar(20), counterparty_ref varchar(120), recipients varchar(1000), vars varchar(8000),
    status varchar(20) not null, attempts integer not null, next_attempt_at timestamp, last_attempt_at timestamp,
    last_error varchar(1000), notification_ids varchar(1000), applicant_outcome varchar(400), recorded_by varchar(120),
    created_at timestamp not null, enqueued_at timestamp, primary key (id));
CREATE UNIQUE INDEX uq_lifecycle_notice_idem on lifecycle_notices (idempotency_key);
CREATE INDEX idx_lifecycle_notice_due on lifecycle_notices (status, next_attempt_at);
CREATE INDEX idx_lifecycle_notice_subject on lifecycle_notices (subject_ref);
