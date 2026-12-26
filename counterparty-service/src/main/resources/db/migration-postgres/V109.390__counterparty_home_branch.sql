-- Org hierarchy I (week U1, lane f): the counterparty's home branch, an ORG_UNIT code at level BRANCH. Nullable (NULL =
-- not stated). Twin of the SQLite line (same version, same description): scripts/check_migration_parity.py.
ALTER TABLE counterparties ADD COLUMN home_branch_code text;
