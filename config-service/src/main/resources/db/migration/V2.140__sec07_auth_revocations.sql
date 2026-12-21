-- Review SEC-07 (2026-12-13): signed-out sessions. One row per token a logout revoked, keyed by its jti (unique),
-- with the token's own expiry so the list the gateway caches holds only what still matters. A new table only.
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
CREATE TABLE auth_revocations (id integer, jti varchar(64) not null, subject varchar(120) not null,
    expires_at timestamp not null, revoked_at timestamp not null, recorded_by varchar(120) not null,
    primary key (id));
CREATE UNIQUE INDEX idx_auth_revocations_jti on auth_revocations (jti);
CREATE INDEX idx_auth_revocations_exp on auth_revocations (expires_at);
