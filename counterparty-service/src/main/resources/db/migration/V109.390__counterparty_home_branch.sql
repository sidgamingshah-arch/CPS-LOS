-- Org hierarchy I (week U1, lane f): the counterparty's home branch, an ORG_UNIT code at level BRANCH. Nullable (NULL =
-- not stated), so an existing row is unchanged and needs no default. Nothing reads it for routing, pools or scope in U1.
ALTER TABLE counterparties ADD COLUMN home_branch_code varchar(32);
