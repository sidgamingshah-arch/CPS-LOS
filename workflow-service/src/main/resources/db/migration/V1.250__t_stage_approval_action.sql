-- BDB week 3 lane e (Theme T): a WORKFLOW_DEFINITION stage may declare an `approval` block {action, minQuorum}, which
-- the engine materialises onto the stage: openApprovalGate refuses a quorum below minQuorum, and recordApproval checks
-- the DECLARED action (SHARIA_BOARD_VOTE for the Sharia-board stage) instead of COMMITTEE_VOTE. Two nullable columns;
-- every existing row reads NULL, which is the engine's behaviour before this migration, byte for byte.
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
ALTER TABLE workflow_stage_states ADD COLUMN approval_action varchar(40);
ALTER TABLE workflow_stage_states ADD COLUMN approval_min_quorum integer;
