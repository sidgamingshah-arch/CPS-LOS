-- BDB week 4 lane e (Theme T6): an Islamic facility's contract term, entered from a served document and confirmed by a
-- second person. facility_islamic_terms holds one row per entry (term_key PROFIT_SHARING_RATIO for a Musharaka:
-- bank_share + customer_share, each in (0, 1), summing to 1). A CONFIRMED row is never edited: a change is a new row,
-- and the earlier one is marked SUPERSEDED with superseded_by. Shares and document references only: no personal data.
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
CREATE TABLE facility_islamic_terms (id integer, application_reference varchar(60) not null, facility_id bigint not null,
    facility_ref varchar(60) not null, contract varchar(20) not null, term_key varchar(40) not null,
    bank_share numeric(10,4) not null, customer_share numeric(10,4) not null, source_document_id bigint not null,
    source_sha256 varchar(64), status varchar(20) not null, entered_by varchar(120) not null, entered_at timestamp not null,
    confirmed_by varchar(120), confirmed_at timestamp, superseded_by bigint, note varchar(1000), primary key (id));
CREATE INDEX idx_facility_islamic_terms_facility ON facility_islamic_terms (application_reference, facility_ref);
