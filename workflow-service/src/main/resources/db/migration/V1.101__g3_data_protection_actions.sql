-- G3 (data protection, DPDP Act 2023): helix-common's append-only act log of retention sweeps and erasures
-- (com.helix.common.privacy.DataProtectionAction) — one row per row archived, anonymised or deleted under an approved
-- sweep / data-subject request, or refused at execution with the reason. A new table only (no existing row is
-- touched); the same table ships in every service that includes helix-common. The audit trail is never in scope.
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
CREATE TABLE dp_actions (id integer, run_ref varchar(40) not null, mode varchar(20) not null,
    data_category varchar(60) not null, table_name varchar(80) not null, row_id varchar(60) not null,
    action varchar(20) not null, outcome varchar(20) not null, reason varchar(600), executed_by varchar(120) not null,
    on_behalf_of varchar(120) not null, executed_at timestamp not null, primary key (id));
CREATE INDEX idx_dp_actions_run on dp_actions (run_ref);
CREATE INDEX idx_dp_actions_row on dp_actions (table_name, row_id);
