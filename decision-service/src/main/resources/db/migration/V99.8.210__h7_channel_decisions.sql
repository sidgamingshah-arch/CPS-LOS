-- BDB H.7 (W3 lane a): a channel's instant-decision requests, append-only. Refs and codes only (no personal data).
-- New table only (no existing row is touched). Twin of the PostgreSQL line (same version, same description):
-- scripts/check_migration_parity.py.
CREATE TABLE channel_decisions (id integer, request_id varchar(60) not null, application_reference varchar(60) not null,
    channel varchar(40) not null, external_ref varchar(120), principal varchar(120) not null,
    internal_outcome varchar(30) not null, replayed boolean default 0 not null, decision_id bigint,
    auto_decision_id bigint, missing_items clob, refer_reasons clob, refusal varchar(2000),
    channel_status varchar(30) not null, channel_view clob, latency_ms bigint default 0 not null,
    budget_ms bigint default 0 not null, within_budget boolean default 0 not null, received_at timestamp,
    answered_at timestamp, primary key (id));
CREATE UNIQUE INDEX ux_channel_decision_request ON channel_decisions (request_id);
CREATE INDEX idx_channel_decision_ref ON channel_decisions (application_reference);
