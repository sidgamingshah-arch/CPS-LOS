-- Org hierarchy I (week U1, lane f): the deal's branch, an ORG_UNIT code at level BRANCH. Nullable (NULL = not stated).
-- Twin of the SQLite line (same version, same description): scripts/check_migration_parity.py.
ALTER TABLE loan_applications ADD COLUMN branch_code text;
