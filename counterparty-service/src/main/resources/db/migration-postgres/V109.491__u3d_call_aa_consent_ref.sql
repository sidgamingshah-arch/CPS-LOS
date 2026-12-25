-- Week U3 (lane d): the hub's call log names the Account Aggregator consent an AA request was made under, so the
-- consent's fetch frequency is counted on the call log itself (every request that left, or may have left, the bank).
-- A nullable column: every existing row reads NULL (no consent), unchanged. Plus the frequency count's index.
-- Twin of the SQLite line (same version, same description): scripts/check_migration_parity.py.
ALTER TABLE external_data_calls ADD COLUMN aa_consent_ref text;
CREATE INDEX idx_xdata_call_aa_consent ON external_data_calls (aa_consent_ref NULLS FIRST, started_at NULLS FIRST);
