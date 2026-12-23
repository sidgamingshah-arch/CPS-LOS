-- BDB week 4 lane a (Theme Q A2): the cancellation of a facility's limit line. One new table, and three nullable
-- columns on limit_nodes stating who closed a line, when, and under which cancellation / facility closure; no existing
-- row's value changes (the new columns are NULL on every line closed before, and on every open line). At most one
-- REQUESTED cancellation per line; a facility closure's door is idempotent on its reference. Twin of the PostgreSQL
-- line (same version, same description).
ALTER TABLE limit_nodes ADD COLUMN closed_at timestamp;
ALTER TABLE limit_nodes ADD COLUMN closed_by varchar(120);
ALTER TABLE limit_nodes ADD COLUMN closure_ref varchar(60);
CREATE TABLE limit_cancellations (id integer, cancellation_ref varchar(40), application_ref varchar(60) not null,
    facility_ref varchar(60) not null, limit_node_id bigint not null, node_reference varchar(30) not null,
    cif varchar(30) not null, status varchar(20) not null, source varchar(30) not null, source_ref varchar(60),
    reason varchar(400) not null, requested_by varchar(120) not null, requested_at timestamp not null,
    decided_by varchar(120), decided_at timestamp, decision_note varchar(400), currency varchar(8),
    sanctioned_amount numeric(22,2), base_amount numeric(22,2), released_reserved numeric(22,2),
    closed_nodes varchar(2000), primary key (id));
CREATE UNIQUE INDEX ux_limit_cancel_open ON limit_cancellations (limit_node_id) WHERE status = 'REQUESTED';
CREATE UNIQUE INDEX ux_limit_cancel_source ON limit_cancellations (source_ref) WHERE source_ref IS NOT NULL;
CREATE INDEX idx_limit_cancel_application ON limit_cancellations (application_ref);
