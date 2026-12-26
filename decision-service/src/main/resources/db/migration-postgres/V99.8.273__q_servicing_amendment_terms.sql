-- BDB week 4 lane a (Theme Q A3/A4): the servicing amendment's terms on facility_amendments — three NULLABLE columns
-- (servicing_terms JSON, settlement_quote_id, schedule_version_id); every existing row reads NULL, nothing is
-- backfilled. Twin of the SQLite line (same version, same description): scripts/check_migration_parity.py.
ALTER TABLE facility_amendments ADD COLUMN servicing_terms text;
ALTER TABLE facility_amendments ADD COLUMN settlement_quote_id bigint;
ALTER TABLE facility_amendments ADD COLUMN schedule_version_id bigint;
