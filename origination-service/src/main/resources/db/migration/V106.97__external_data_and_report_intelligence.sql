-- D3 + E2. New tables only; no existing row is touched.
--
-- D3 (external data connector hub): external_data_records holds the two external data domains origination-service
-- keeps beside the spread — GSTN returns and Account Aggregator bank statements — landed from the hub
-- (counterparty-service calls the provider, meters the call and keeps the response bytes as evidence; this service
-- maps and lands them on the canonical Envelope → Connector → IngestionGuard path). CURRENT until a newer answer for
-- the same counterparty and domain SUPERSEDES it (kept).
--
-- E2 (third-party report intelligence), all ADVISORY:
--   third_party_reports      one analysis of one stored report (valuation, legal / title search, stock audit,
--                            inspection, LIE / project monitoring, another lender's sanction letter)
--   report_findings          each finding with its page anchor and verbatim quote; EXTRACTED until a named person
--                            CONFIRMS or REJECTS it (never the person who ran the analysis)
--   report_observations      the stock-audit / inspection observation tracker: OPEN -> RESPONDED -> CLOSED, the
--                            closer never the responder
--   other_lender_exposures   the deal's multiple-banking record: a row exists only because a named person
--                            confirmed a sanction-letter finding into it
CREATE TABLE external_data_records (id integer, counterparty_ref varchar(60) not null, application_ref varchar(60),
    domain varchar(20) not null, provider_code varchar(40) not null, provider_name varchar(200),
    licence_reference varchar(200), result_status varchar(20) not null, record_state varchar(20) not null,
    superseded_by_id bigint, provider_reference varchar(120), as_of date, fetched_at timestamp, fetched_by varchar(120),
    evidence_sha256 varchar(64), evidence_stored_doc_id bigint, evidence_service varchar(40), call_uid varchar(40),
    idempotency_key varchar(200), refresh_days integer, data varchar(60000), summary varchar(8000),
    warnings varchar(4000), created_at timestamp, primary key (id));
CREATE INDEX idx_xdata_record_cp_domain on external_data_records (counterparty_ref, domain);
CREATE INDEX idx_xdata_record_state on external_data_records (record_state);
CREATE TABLE third_party_reports (id integer, application_ref varchar(60) not null, application_id bigint,
    collateral_id bigint, document_id bigint, stored_doc_id bigint not null, file_name varchar(260), sha256 varchar(64),
    report_kind varchar(30) not null, kind_basis varchar(20), issuer varchar(200), report_date date,
    status varchar(20) not null, extraction_method varchar(24), model_drafted boolean default 0 not null,
    page_count integer, text_method varchar(24), signals varchar(4000), prompt_safety varchar(2000),
    finding_count integer default 0 not null, analysed_by varchar(120), analysed_at timestamp,
    advisory boolean default 1 not null, primary key (id));
CREATE INDEX idx_tpr_application on third_party_reports (application_ref);
CREATE INDEX idx_tpr_stored_doc on third_party_reports (stored_doc_id);
CREATE TABLE report_findings (id integer, report_id bigint not null, application_ref varchar(60) not null,
    collateral_id bigint, report_kind varchar(30) not null, category varchar(30) not null, field_key varchar(40) not null,
    label varchar(120), value_text varchar(1000), value_number float, currency varchar(3), unit varchar(20),
    detail varchar(4000), page integer, quote varchar(1000), source varchar(10) not null, status varchar(20) not null,
    reviewed_by varchar(120), reviewed_at timestamp, review_note varchar(500), record_ref varchar(60),
    advisory boolean default 1 not null, created_at timestamp, primary key (id));
CREATE INDEX idx_finding_report on report_findings (report_id);
CREATE INDEX idx_finding_application on report_findings (application_ref);
CREATE TABLE report_observations (id integer, application_ref varchar(60) not null, collateral_id bigint,
    report_id bigint, finding_id bigint, source_kind varchar(30) not null, observation varchar(1000) not null,
    severity varchar(10) not null, page integer, quote varchar(1000), status varchar(20) not null,
    raised_by varchar(120), raised_by_type varchar(10), raised_at timestamp, response varchar(1000),
    responded_by varchar(120), responded_at timestamp, closure_note varchar(1000), closed_by varchar(120),
    closed_at timestamp, returned_count integer default 0 not null, last_return_note varchar(1000), primary key (id));
CREATE INDEX idx_observation_application on report_observations (application_ref);
CREATE TABLE other_lender_exposures (id integer, application_ref varchar(60) not null, counterparty_ref varchar(60),
    lender varchar(200), facility_type varchar(200), sanctioned_amount float, currency varchar(3), sanction_date date,
    security varchar(500), source_report_id bigint, source_finding_id bigint, page integer, quote varchar(1000),
    confirmed_by varchar(120) not null, confirmed_at timestamp, note varchar(500), created_at timestamp,
    primary key (id));
CREATE INDEX idx_ole_application on other_lender_exposures (application_ref);
