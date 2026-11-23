-- The lifecycle derived from domain evidence (docs/LIFECYCLE-PLAN.md §5, §8; P0-1b).
--
-- Version: workflow-service's highest migration is V1.10, so this takes V1.20 (the ledger's P0-1b slot),
-- strictly above that floor. out-of-order is false and validate-on-migrate is true, so a version sorting
-- below V1.10 would be a hard startup failure. V1.30 stays free for 4B.
--
-- Shape: NULLABLE ADD COLUMNs only (no DDL default needed; SQLite accepts them on tables that hold rows),
-- plus a DERIVED backfill of lifecycle_role. No table rebuild, so no index is lost. completion_basis,
-- attributed_to and the other evidence columns stay NULL on legacy rows: unknown, which is honest.

ALTER TABLE workflow_stage_states ADD COLUMN lifecycle_role varchar(40);
ALTER TABLE workflow_stage_states ADD COLUMN completion_basis varchar(20);
ALTER TABLE workflow_stage_states ADD COLUMN attributed_to varchar(80);
ALTER TABLE workflow_stage_states ADD COLUMN attributed_to_kind varchar(10);
ALTER TABLE workflow_stage_states ADD COLUMN evidence_kind varchar(40);
ALTER TABLE workflow_stage_states ADD COLUMN evidence_ref varchar(120);
ALTER TABLE workflow_stage_states ADD COLUMN evidenced_at timestamp;
ALTER TABLE workflow_stage_states ADD COLUMN rearmed_at timestamp;
ALTER TABLE workflow_stage_states ADD COLUMN sla_basis varchar(20);

ALTER TABLE workflow_instances ADD COLUMN last_evidence_act varchar(40);
ALTER TABLE workflow_instances ADD COLUMN last_evidence_at timestamp;

-- The role is the stage key wherever the key IS a vocabulary role (every seeded pack's stage keys are).
UPDATE workflow_stage_states SET lifecycle_role = stage_key
 WHERE stage_key IN ('INTAKE', 'KYC_CDD', 'SPREADING', 'SPREAD_CONFIRM', 'RATING', 'CAPITAL_PROJECTION',
                     'PRICING', 'CREDIT_PROPOSAL', 'APPROVAL', 'DOCUMENTATION', 'LIMIT_SETUP_BOOKING',
                     'MONITORING', 'ECL_PROVISIONING', 'RAROC_TRACKING');

-- The built-in fallback lifecycle names two stages differently; it declares their roles in code
-- (DefinitionClient.fallback), and existing fallback instances get the same mapping here — ONLY on
-- fallback instances, so a pack that happens to use the key CAD for something else is not re-labelled.
UPDATE workflow_stage_states SET lifecycle_role = 'DOCUMENTATION'
 WHERE stage_key = 'CAD'
   AND instance_id IN (SELECT id FROM workflow_instances WHERE definition_code = 'fallback_workflow');
UPDATE workflow_stage_states SET lifecycle_role = 'LIMIT_SETUP_BOOKING'
 WHERE stage_key = 'BOOKING'
   AND instance_id IN (SELECT id FROM workflow_instances WHERE definition_code = 'fallback_workflow');
