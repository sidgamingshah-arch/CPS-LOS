-- Theme U (review finding F4): the subject a provider was asked ON, when it was ENTERED WITH THE REQUEST (a
-- REQUEST-sourced identifier on the EXTERNAL_DATA_DOMAIN record, e.g. a Bahrain CPR) rather than read from the
-- counterparty master. Only the identifier type(s) and the value MASKED to its last characters (e.g. ******789) are
-- kept; the clear value is never stored. Both columns are nullable and stay NULL for every existing row and for every
-- request asked on the counterparty master's own identifiers (the eight D3 domains always are), so no row changes.
-- risk-service's BUREAU scorecard inputs refuse a bureau record whose subject_identifier_type is set
-- (BUREAU_SUBJECT_NOT_COUNTERPARTY). Twin of the PostgreSQL line (same version, same description):
-- scripts/check_migration_parity.py.
ALTER TABLE external_data_calls ADD COLUMN subject_identifier_type varchar(120);
ALTER TABLE external_data_calls ADD COLUMN subject_masked varchar(120);
ALTER TABLE external_data_records ADD COLUMN subject_identifier_type varchar(120);
ALTER TABLE external_data_records ADD COLUMN subject_masked varchar(120);
