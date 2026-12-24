-- U2 lane e: the waiver of a governed charge on one facility of a deal. Proposed by one person, approved or rejected by
-- a different one. One new table; no existing row is touched. At most one PROPOSED waiver per (deal, facility, charge
-- code). Twin of the PostgreSQL line (same version, same description).
CREATE TABLE charge_waivers (id integer, application_reference varchar(60) not null, facility_ref varchar(60) not null,
    charge_code varchar(40) not null, schedule_version integer, currency varchar(8), amount numeric(22,4) not null,
    line_fingerprint varchar(80) not null, status varchar(20) not null, proposed_by varchar(120) not null,
    proposed_at timestamp not null, proposal_reason varchar(400) not null, decided_by varchar(120), decided_at timestamp,
    decision_reason varchar(400), primary key (id));
CREATE UNIQUE INDEX ux_charge_waiver_proposed ON charge_waivers (application_reference, facility_ref, charge_code) WHERE status = 'PROPOSED';
CREATE INDEX idx_charge_waiver_application ON charge_waivers (application_reference);
