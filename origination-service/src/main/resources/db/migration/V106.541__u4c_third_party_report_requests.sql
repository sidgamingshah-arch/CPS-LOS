-- U4 lane c: a request for a third-party report (valuation, stock audit, inspection) assigned to an agency empanelled on
-- the request date. REQUESTED -> RECEIVED or CANCELLED. At most one REQUESTED request per (deal, subject, report kind):
-- the partial unique index backs the report-request lock. One new table; no existing row is touched. Agency keys and
-- names are institutions: no personal data. Twin of the PostgreSQL line (same version, same description):
-- scripts/check_migration_parity.py.
CREATE TABLE third_party_report_requests (id integer, application_reference varchar(60) not null,
    application_id bigint not null, counterparty_ref varchar(60), collateral_id bigint, subject_key varchar(40) not null,
    report_kind varchar(30) not null, agency_type varchar(40) not null, agency_key varchar(80) not null,
    agency_version integer not null, agency_jurisdiction varchar(40), agency_name varchar(200), request_date date not null,
    panel_basis varchar(4000), rotation_basis varchar(4000), status varchar(20) not null,
    requested_by varchar(120) not null, requested_at timestamp not null, cancelled_by varchar(120), cancelled_at timestamp,
    cancel_reason varchar(1000), report_id bigint, note varchar(1000), primary key (id));
CREATE INDEX idx_tprr_application ON third_party_report_requests (application_reference);
CREATE INDEX idx_tprr_counterparty_agency ON third_party_report_requests (counterparty_ref, agency_key);
CREATE UNIQUE INDEX ux_report_request_open ON third_party_report_requests (application_reference, subject_key, report_kind) WHERE status = 'REQUESTED';
