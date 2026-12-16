-- The committee / DoA quorum ladder now lives in workflow-service's WorkflowEngine as a multi-actor
-- approval gate on a lifecycle stage. This records WHICH stage hosts a given decision's gate.
--
-- Version: decision-service's highest applied migration is V98.40, so this takes a dotted version
-- STRICTLY ABOVE that floor. out-of-order is false and validate-on-migrate is true, so a version
-- sorting below an applied one is a hard startup failure; the service also carries V97, which
-- permanently burns everything beneath it.
--
-- Shape: one NULLABLE ADD COLUMN — no DDL default is needed (SQLite only refuses ADD COLUMN NOT NULL
-- without a default on a populated table) and no table rebuild, so credit_decisions keeps every
-- existing column and index. NULL is the truthful value for every row already in the table: those
-- decisions were routed before the gate existed, and `votes(..)` reads that null as "this round is
-- in the pre-engine local ledger" rather than inventing a gate that was never opened.

ALTER TABLE credit_decisions ADD COLUMN approval_gate_stage_key varchar(40);

-- committee_votes becomes a local READ-MODEL of the engine's approval round (precedent retrieval
-- needs every committee rationale in the local book in one query, not one HTTP call per historical
-- decision). This points each projected row at the WorkflowApproval it mirrors. NULL marks the rows
-- cast before the gate moved into the engine — the rows that ARE their own system of record.
ALTER TABLE committee_votes ADD COLUMN engine_approval_id bigint;
