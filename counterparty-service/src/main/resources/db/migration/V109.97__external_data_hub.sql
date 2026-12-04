-- D3 (external data connector hub): the call log every provider call is metered from, the records the hub lands
-- for the domains counterparty-service keeps (MCA company master and charges, CIBIL, CRILC, litigation, external
-- ratings, news), and the named-person quota overrides. New tables only; no existing row is touched.
--
-- external_data_calls     one row per ATTEMPT (a fetch tries a domain's providers in their governed order): the
--                         outcome (OK · NO_RECORD · DUPLICATE · NOT_LISTED · NOT_APPROVED · LICENCE_EXPIRED ·
--                         EGRESS_REFUSED · QUOTA_EXHAUSTED · UNAVAILABLE · REJECTED · INVALID_RESPONSE ·
--                         EVIDENCE_QUARANTINED · SUBJECT_INCOMPLETE), whether it was metered (the provider answered
--                         200), the period it counts in, the unit cost and currency at the time, the sha256 of the
--                         exact bytes sent and received, and the DMS document that keeps the response as evidence.
-- external_data_records   one row per landed provider answer; CURRENT until a newer answer for the same counterparty
--                         and domain SUPERSEDES it (kept). A stated absence (NO_RECORD) is a record too: "no case
--                         found" is not the same fact as "not asked".
-- external_data_quota_overrides  extra calls a named person granted a provider for one period, with the reason.
CREATE TABLE external_data_calls (id integer, call_uid varchar(40) not null, chain_uid varchar(40) not null,
    attempt_no integer default 1 not null, counterparty_id bigint, counterparty_ref varchar(60),
    application_ref varchar(60), domain varchar(20) not null, provider_code varchar(40), provider_host varchar(255),
    licence_reference varchar(200), outcome varchar(30) not null, http_status integer, metered boolean default 0 not null,
    period_key varchar(10), quota_limit integer, quota_used_before integer, over_base_quota boolean default 0 not null,
    unit_cost float, currency varchar(3), request_sha256 varchar(64), response_sha256 varchar(64), response_bytes integer,
    evidence_stored_doc_id bigint, idempotency_key varchar(200), landed_in varchar(20), record_id bigint,
    duplicate boolean default 0 not null, requested_by varchar(120), caller_service varchar(60), message varchar(1000),
    started_at timestamp, duration_ms bigint, primary key (id));
CREATE INDEX idx_xdata_call_provider_period on external_data_calls (provider_code, period_key);
CREATE INDEX idx_xdata_call_cp on external_data_calls (counterparty_ref);
CREATE INDEX idx_xdata_call_chain on external_data_calls (chain_uid);
CREATE TABLE external_data_records (id integer, counterparty_id bigint, counterparty_ref varchar(60) not null,
    domain varchar(20) not null, provider_code varchar(40) not null, provider_name varchar(200),
    licence_reference varchar(200), result_status varchar(20) not null, record_state varchar(20) not null,
    superseded_by_id bigint, provider_reference varchar(120), as_of date, fetched_at timestamp, fetched_by varchar(120),
    evidence_sha256 varchar(64), evidence_stored_doc_id bigint, call_uid varchar(40), idempotency_key varchar(200),
    refresh_days integer, data varchar(60000), summary varchar(8000), warnings varchar(4000), created_at timestamp,
    primary key (id));
CREATE INDEX idx_xdata_record_cp_domain on external_data_records (counterparty_ref, domain);
CREATE INDEX idx_xdata_record_state on external_data_records (record_state);
CREATE TABLE external_data_quota_overrides (id integer, provider_code varchar(40) not null, period_key varchar(10) not null,
    extra_calls integer not null, reason varchar(1000) not null, granted_by varchar(120) not null, granted_at timestamp,
    primary key (id));
CREATE INDEX idx_xdata_override_provider_period on external_data_quota_overrides (provider_code, period_key);
