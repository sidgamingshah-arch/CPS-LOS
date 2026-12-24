-- Week U4 lane d: the user-change register. One row per proposed joiner / mover / leaver change to a person's access
-- (config-service UserAdminService): proposed by a person holding ACCESS_ADMIN with a reason, approved (every record of
-- the person moves in one transaction) or rejected by a DIFFERENT one, or withdrawn by its proposer. change_ref is the
-- numeric id as text, set right after the insert (nullable for that reason). The partial unique index is the database
-- guarantee of at most one PENDING change per person on both lines. A new table only. Not borrower-side personal data.
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
CREATE TABLE user_admin_changes (id integer, change_ref varchar(24), kind varchar(16) not null,
    actor_key varchar(80) not null, username varchar(80), proposed varchar(8000) not null,
    pinned_role_version integer, pinned_hierarchy_version integer, reason varchar(500) not null,
    status varchar(16) not null, proposed_by varchar(120) not null, proposed_at timestamp not null,
    decided_by varchar(120), decided_at timestamp, decision_comment varchar(500), blockers varchar(16000),
    source_item_id bigint, primary key (id));
CREATE UNIQUE INDEX ux_user_admin_change_ref on user_admin_changes (change_ref);
CREATE UNIQUE INDEX ux_user_admin_change_pending on user_admin_changes (actor_key) WHERE status = 'PENDING';
CREATE INDEX idx_user_admin_change_status on user_admin_changes (status, id);
