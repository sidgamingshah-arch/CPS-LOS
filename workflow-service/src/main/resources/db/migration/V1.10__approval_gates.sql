-- Multi-actor approval gates in the workflow engine (R3 — committee approval routed through the
-- engine rather than re-implemented as a CommitteeVote quorum in decision-service).
--
-- Version: workflow-service's highest applied migration is V1.5, so this takes a dotted version
-- STRICTLY ABOVE that floor (1.10 > 1.5 — Flyway compares each dotted part numerically). out-of-order
-- is false and validate-on-migrate is true, so a version sorting below V1.5 would be a hard startup
-- failure, and the gap beneath V1.5 is unusable ground rather than a free slot.
--
-- Shape: two ADD COLUMNs (both NULLABLE, so no DDL default is needed and SQLite accepts them on a
-- table that already holds rows) plus one new table. No table REBUILD, so every existing column of
-- workflow_stage_states keeps its exact shape and no index is lost.

ALTER TABLE workflow_stage_states ADD COLUMN approval_quorum integer;
ALTER TABLE workflow_stage_states ADD COLUMN approval_excluded_actor varchar(80);

-- One row per (gate round, approver). NULL approval_quorum on a stage means "no gate", which is
-- every stage of every pack materialised before and after this migration — so the engine's existing
-- behaviour is unchanged until a gate is explicitly opened.
CREATE TABLE workflow_approvals (
    id integer,
    instance_id bigint not null,
    stage_key varchar(40) not null,
    entry_stamp bigint not null,
    approver varchar(80) not null,
    approver_type varchar(10) not null,
    approver_role varchar(40),
    outcome varchar(30) not null,
    approving boolean not null,
    rationale varchar(2000),
    conditions varchar(2000),
    cast_at timestamp,
    primary key (id)
);

CREATE INDEX idx_wf_appr_gate on workflow_approvals (instance_id, stage_key, entry_stamp);
-- The "no actor approves twice in one round" half of segregation of duties is this uniqueness, not
-- a column: the service check races against itself on a retry, the index does not.
CREATE UNIQUE INDEX idx_wf_appr_voter on workflow_approvals (instance_id, stage_key, entry_stamp, approver);
