-- Org hierarchy I (week U1, lane f): the deal's branch, an ORG_UNIT code at level BRANCH. Nullable (NULL = not stated),
-- so an existing row is unchanged and needs no default. Nothing reads it for routing, pools, lists or scope in U1.
ALTER TABLE loan_applications ADD COLUMN branch_code varchar(32);
