-- Theme Q (core-banking write-back): the CBS delivery outbox. One cbs_deliveries row per (CBS endpoint, export
-- batch idempotency key), pinned at enqueue to the sha256 of the stored envelope; one append-only
-- cbs_delivery_attempts row per post, with the answer's sha256 and the DMS evidence document that holds it.
-- New tables only (no existing row is touched). Twin of the PostgreSQL line (same version, same description).
CREATE TABLE cbs_deliveries (id integer, endpoint_code varchar(40) not null, idempotency_key varchar(160) not null,
    export_batch_id bigint not null, feed varchar(80) not null, as_of varchar(20) not null,
    payload_sha256 varchar(64) not null, status varchar(30) not null, attempts integer default 0 not null,
    next_attempt_at timestamp, last_reason varchar(2000), cbs_reference varchar(200), records_accepted integer,
    records_rejected integer, errors varchar(20000), ack_overdue_at timestamp, requeued_by varchar(120),
    requeue_reason varchar(2000), created_at timestamp not null, updated_at timestamp, primary key (id));
CREATE UNIQUE INDEX uq_cbs_delivery_endpoint_key on cbs_deliveries (endpoint_code, idempotency_key);
CREATE INDEX idx_cbs_delivery_due on cbs_deliveries (status, next_attempt_at);
CREATE TABLE cbs_delivery_attempts (id integer, delivery_id bigint not null, attempt_no integer not null,
    started_at timestamp not null, finished_at timestamp, endpoint_host varchar(255), http_status integer,
    outcome varchar(40) not null, reason varchar(2000), response_sha256 varchar(64), evidence_doc_id bigint,
    primary key (id));
CREATE INDEX idx_cbs_delivery_attempts_delivery on cbs_delivery_attempts (delivery_id);
