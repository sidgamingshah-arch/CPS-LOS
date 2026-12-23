-- BDB week 4 lane a (Theme Q A2): the closure of a facility (REPAID; SETTLED and RESTRUCTURED later). One new table;
-- no existing row is touched. At most one REQUESTED / APPROVED closure per facility. Twin of the PostgreSQL line (same
-- version, same description).
CREATE TABLE facility_closures (id integer, closure_ref varchar(40), application_reference varchar(60) not null,
    facility_ref varchar(60) not null, reason varchar(20) not null, status varchar(20) not null,
    settlement_amendment_id bigint, note varchar(400), currency varchar(8), requested_by varchar(120) not null,
    requested_at timestamp not null, decided_by varchar(120), decided_at timestamp, decision_note varchar(400),
    limit_cancellation_ref varchar(40), checks clob, primary key (id));
CREATE UNIQUE INDEX ux_facility_closure_open ON facility_closures (application_reference, facility_ref) WHERE status IN ('REQUESTED', 'APPROVED');
CREATE INDEX idx_facility_closure_application ON facility_closures (application_reference);
