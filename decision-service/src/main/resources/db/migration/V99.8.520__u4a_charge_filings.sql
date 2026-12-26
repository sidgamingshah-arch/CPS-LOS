-- U4 lane a: the charge filing outbox. One charge_filings row per filing of one collateral of a decided deal with one
-- registry kind (prepared by one person, approved by another, then queued), pinned to the sha256 of its payload
-- document in the DMS; one append-only charge_filing_attempts row per post, with the answer's sha256 and the DMS
-- evidence document that holds it. The rows hold references, codes, dates and amounts only: the payload and every
-- answer (which can name the chargor) live in the DMS. At most one LIVE filing per (deal, collateral, registry kind,
-- filing kind): live_key is set while the filing is live and NULL once it ended. New tables only (no existing row is
-- touched). Twin of the PostgreSQL line (same version, same description).
CREATE TABLE charge_filings (id integer, reference varchar(36) not null, application_ref varchar(60) not null,
    collateral_id bigint not null, counterparty_ref varchar(60), jurisdiction varchar(40), registry_kind varchar(30) not null,
    filing_kind varchar(20) not null, charge_created_on varchar(20) not null, secured_amount numeric(22,4) not null,
    currency varchar(3) not null, instrument_doc_id bigint not null, instrument_sha256 varchar(64) not null,
    payload_doc_id bigint not null, payload_sha256 varchar(64) not null, facts_fingerprint varchar(64) not null,
    rule_key varchar(60), rule_version integer, due_date varchar(20), deadline_basis varchar(40) not null,
    status varchar(30) not null, live_key varchar(200), endpoint_code varchar(40), attempts integer default 0 not null,
    next_attempt_at timestamp, last_reason varchar(2000), registry_reference varchar(200), registered_on varchar(20),
    error_codes varchar(2000), prepared_by varchar(120) not null, prepared_at timestamp not null, decided_by varchar(120),
    decided_at timestamp, decide_reason varchar(2000), requeued_by varchar(120), requeue_reason varchar(2000),
    task_mirrored_at timestamp, overdue_noticed_at timestamp, created_at timestamp not null, updated_at timestamp,
    primary key (id));
CREATE UNIQUE INDEX uq_charge_filing_reference on charge_filings (reference);
CREATE UNIQUE INDEX uq_charge_filing_live on charge_filings (live_key);
CREATE INDEX idx_charge_filing_due on charge_filings (status, next_attempt_at);
CREATE INDEX idx_charge_filing_app on charge_filings (application_ref);
CREATE TABLE charge_filing_attempts (id integer, filing_id bigint not null, attempt_no integer not null,
    started_at timestamp not null, finished_at timestamp, endpoint_host varchar(255), http_status integer,
    outcome varchar(40) not null, reason varchar(2000), response_sha256 varchar(64), evidence_doc_id bigint,
    primary key (id));
CREATE INDEX idx_charge_filing_attempts_filing on charge_filing_attempts (filing_id);
