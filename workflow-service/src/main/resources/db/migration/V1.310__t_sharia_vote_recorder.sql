-- BDB week 4 lane e (Theme T, T1a): the engine takes a vote on a stage declared SHARIA_BOARD_VOTE only from the listed
-- SERVICE recorder (decision-service), on behalf of a named scholar. The approval row keeps approver = the scholar and
-- records the recorder here. Nullable: every earlier vote reads NULL (a week-3 direct vote, never counted by decision).
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
ALTER TABLE workflow_approvals ADD COLUMN recorded_by varchar(120);
