-- BDB week 4 lane a (Theme Q A3/A4): the servicing amendment's terms on facility_amendments — three NULLABLE columns
-- (servicing_terms JSON, settlement_quote_id, schedule_version_id); every existing row reads NULL, nothing is
-- backfilled. amendment_type needs no rebuild (SQLite does not enforce varchar length; the twin is text). Twin of the
-- PostgreSQL line (same version, same description).
ALTER TABLE facility_amendments ADD COLUMN servicing_terms clob;
ALTER TABLE facility_amendments ADD COLUMN settlement_quote_id bigint;
ALTER TABLE facility_amendments ADD COLUMN schedule_version_id bigint;
