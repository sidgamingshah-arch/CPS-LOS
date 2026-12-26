-- BDB week 4 lane a (Theme Q A5): a restructuring facility names the facility of record it takes out. One new table; no
-- existing row is touched. At most one ACTIVE link per facility taken out. Twin of the PostgreSQL line (same version,
-- same description).
CREATE TABLE facility_restructure_links (id integer, application_reference varchar(60) not null,
    facility_ref varchar(60) not null, closes_application_reference varchar(60) not null,
    closes_facility_ref varchar(60) not null, counterparty_ref varchar(60), status varchar(20) not null,
    reason varchar(400) not null, created_by varchar(120) not null, created_at timestamp not null,
    withdrawn_by varchar(120), withdrawn_at timestamp, withdraw_reason varchar(400), primary key (id));
CREATE UNIQUE INDEX ux_restructure_link_active ON facility_restructure_links (closes_application_reference, closes_facility_ref) WHERE status = 'ACTIVE';
CREATE INDEX idx_restructure_link_application ON facility_restructure_links (application_reference);
