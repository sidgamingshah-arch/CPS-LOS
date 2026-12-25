-- Week U3 (lane d): an Account Aggregator statement landed beside the spread names the AA consent it was fetched under
-- (counterparty-service's register). A nullable column: every existing row (GSTN and pre-consent AA records) reads
-- NULL, unchanged, and its JSON carries no aaConsentRef key.
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
ALTER TABLE external_data_records ADD COLUMN aa_consent_ref varchar(40);
